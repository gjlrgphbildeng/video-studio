"""Run both pipelines' scripts end-to-end in VS_MOCK mode (no network, no API keys).

Agent outputs are replaced by fixture JSON. Requires ffmpeg/ffprobe and Pillow.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "resources" / "script-library" / "vs"

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                                reason="ffmpeg not installed")

NOVEL = """第一章 夜雨
天宝三年的秋天，长安下了七日的雨。沈砚站在桥上，等一个不会来的人。

第二章 红伞
阿蘅从屋檐跃下，红伞在雨里打开。“沈公子，你等的人，不会来了。”
"""

BIBLE = {
    "title": "长安夜雨", "style": "电影感厚涂插画，冷色调雨夜",
    "characters": [
        {"name": "沈砚", "aliases": ["沈公子"], "appearance": "二十岁青年书生，青衫束发", "voice": "zh-CN-YunxiNeural"},
        {"name": "阿蘅", "appearance": "十七岁少女，红衣短打，背油纸伞", "voice": "zh-CN-XiaoyiNeural"},
    ],
}


def shot_script(title):
    return "```json\n" + json.dumps({"title": title, "shots": [
        {"image_prompt": "远景，雨夜长安城门", "characters": [], "camera": "push_in",
         "lines": [{"speaker": "旁白", "text": "天宝三年的秋天，长安下了整整七日的雨，城门口的灯笼忽明忽暗。"}]},
        {"image_prompt": "中景，书生撑伞立于桥上", "characters": ["沈砚"], "motion": True,
         "lines": [{"speaker": "沈砚", "text": "再等一刻，就走。"}]},
    ]}, ensure_ascii=False) + "\n```"


CAST = {"show_title": "老教授和鹦鹉", "professor": {"name": "钱教授"}, "parrot": {"name": "豆豆"}}
EPISODE = {"title": "为什么有闰年？", "lines": [
    {"speaker": "鹦鹉", "text": "诶，教授，为什么二月有时候有二十九天？", "card": "闰年", "emotion": "好奇"},
    {"speaker": "教授", "text": "嗯……因为地球绕太阳一圈，大约要三百六十五天又六小时。"},
    {"speaker": "parrot", "text": "划重点！多出来六小时！"},
    {"speaker": "professor", "text": "呵呵，攒四年凑成一天，就加在二月。", "card": "四年一闰"},
], "summary_points": ["一年约365.24天", "四年补一天"]}


def run(ws: Path, name: str, *argv: str) -> str:
    env = {**os.environ, "VS_MOCK": "true", "VIDEO_WIDTH": "640", "VIDEO_HEIGHT": "360", "VIDEO_FPS": "15"}
    proc = subprocess.run([sys.executable, "-I", str(LIB / name / f"{name}.py"), *argv],
                          cwd=ws, env=env, capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, f"{name} failed:\n{proc.stdout}\n{proc.stderr}"
    assert "<script_out>" in proc.stdout
    return proc.stdout


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout)


def test_novel_pipeline(tmp_path: Path):
    ws = tmp_path
    (ws / "source").mkdir()
    (ws / "source/novel.txt").write_text(NOVEL, encoding="utf-8")
    out = run(ws, "split_chapters", "--input", "source/novel.txt", "--out-dir", "source/chapters",
              "--digest", "cache/bible_source.md")
    assert '<WF_VAR>chapter_ids:["0001", "0002"]</WF_VAR>' in out
    assert "沈砚" in (ws / "cache/bible_source.md").read_text(encoding="utf-8")

    (ws / "meta").mkdir()
    (ws / "meta/visual_bible.json").write_text(json.dumps(BIBLE, ensure_ascii=False), encoding="utf-8")
    run(ws, "check_script", "--kind", "bible", "--input", "meta/visual_bible.json")
    assert "沈公子" in json.loads((ws / "meta/visual_bible.json").read_text(encoding="utf-8"))["voices"]

    for cid in ("0001", "0002"):
        d = ws / "video" / cid
        d.mkdir(parents=True)
        (d / "script.json").write_text(shot_script(f"第{cid}章"), encoding="utf-8")
        base = f"video/{cid}"
        run(ws, "check_script", "--kind", "novel", "--input", f"{base}/script.json", "--id", cid)
        run(ws, "tts", "--script", f"{base}/script.json", "--voices", "meta/visual_bible.json", "--out-dir", f"{base}/audio")
        run(ws, "voice_cues", "--script", f"{base}/script.json", "--audio-dir", f"{base}/audio", "--annotate-shots")
        annotated = json.loads((d / "script.json").read_text(encoding="utf-8"))
        assert all("voice_expression" in s and "voice_beats" in s for s in annotated["shots"])
        assert "正在交谈" in annotated["shots"][1]["voice_expression"]  # dialogue shot
        run(ws, "image_gen", "--mode", "shots", "--script", f"{base}/script.json", "--bible", "meta/visual_bible.json",
            "--out-dir", f"{base}/images")
        run(ws, "video_gen", "--script", f"{base}/script.json", "--images-dir", f"{base}/images", "--out-dir", f"{base}/clips")
        run(ws, "render_novel", "--script", f"{base}/script.json", "--audio-dir", f"{base}/audio",
            "--images-dir", f"{base}/images", "--clips-dir", f"{base}/clips", "--out", f"{base}/episode.mp4")
        assert duration(d / "episode.mp4") > 5
        # second run is fully cached
        again = run(ws, "tts", "--script", f"{base}/script.json", "--voices", "meta/visual_bible.json", "--out-dir", f"{base}/audio")
        assert "新生成 0 句" in again

    run(ws, "assemble", "--ids", '["0001","0002"]', "--out", "output/long.mp4")
    total = duration(ws / "output/long.mp4")
    assert total == pytest.approx(duration(ws / "video/0001/episode.mp4") * 2, rel=0.05)
    assert (ws / "output/long.chapters.txt").read_text(encoding="utf-8").startswith("00:00 第0001章")
    assert "再等一刻" in (ws / "output/long.srt").read_text(encoding="utf-8")


def test_parrot_pipeline(tmp_path: Path):
    ws = tmp_path
    cast_dir = ws / "assets/cast"
    cast_dir.mkdir(parents=True)
    (cast_dir / "cast.json").write_text(json.dumps(CAST, ensure_ascii=False), encoding="utf-8")
    run(ws, "check_script", "--kind", "cast", "--input", "assets/cast/cast.json")
    run(ws, "image_gen", "--mode", "cast", "--cast", "assets/cast/cast.json", "--out-dir", "assets/cast",
        "--builtin-flag", "是")
    for name in ("professor.png", "parrot.png", "bg.png"):
        assert (cast_dir / name).is_file()
    assert len(list((cast_dir / "expressions").glob("*.png"))) == 180

    ep = ws / "episodes/e001"
    ep.mkdir(parents=True)
    (ep / "script.json").write_text(json.dumps(EPISODE, ensure_ascii=False), encoding="utf-8")
    out = run(ws, "check_script", "--kind", "parrot", "--input", "episodes/e001/script.json", "--id", "e001",
              "--cast", "assets/cast/cast.json")
    assert "4 句" in out
    run(ws, "tts", "--script", "episodes/e001/script.json", "--voices", "assets/cast/cast.json",
        "--out-dir", "episodes/e001/audio")
    run(ws, "voice_cues", "--script", "episodes/e001/script.json", "--audio-dir", "episodes/e001/audio")
    cues = json.loads((ep / "audio/cues.json").read_text(encoding="utf-8"))["lines"]
    assert set(cues) == {"l001", "l002", "l003", "l004"}
    for c in cues.values():
        assert set(c["mouth"]) >= {"0", "1"}           # lips actually move
        for ch in ("mouth", "eyes", "brow", "head", "l_mouth", "l_eyes", "l_brow", "l_head"):
            assert len(c[ch]) == c["frames"], ch
        assert "1" in c["eyes"] or c["frames"] < 60    # blinks
    assert [e["expression"] for e in cues["l001"]["events"]] == ["curious"]
    assert cues["l002"]["events"][0]["expression"] == "think"
    assert "4" in cues["l002"]["eyes"]                   # half-lidded while thinking
    assert cues["l003"]["events"][0]["expression"] == "emphasize"
    assert "3" in cues["l004"]["l_eyes"] or "3" in cues["l004"]["eyes"]  # chuckle
    out = run(ws, "render_parrot", "--script", "episodes/e001/script.json", "--cast-dir", "assets/cast",
              "--audio-dir", "episodes/e001/audio", "--out", "episodes/e001/episode.mp4")
    assert "声音驱动表情" in out
    assert duration(ep / "episode.mp4") > 8
    assert (ep / "cover.png").is_file()
    assert "划重点" in (ep / "episode.srt").read_text(encoding="utf-8")


def test_voice_cues_on_real_waveform(tmp_path: Path):
    """A tone with gaps (speech-like bursts) must open the mouth on bursts and close it in gaps."""
    audio = tmp_path / "audio"
    audio.mkdir()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=f=220:d=3,volume='if(lt(mod(t,0.5),0.3),1,0)':eval=frame", str(audio / "l001.mp3")],
                   check=True)
    (audio / "timings.json").write_text(json.dumps({"l001": {"file": str(audio / "l001.mp3"), "duration": 3.0,
                                                              "text": "测试"}}), encoding="utf-8")
    (tmp_path / "s.json").write_text(json.dumps({"lines": [{"id": "l001", "speaker": "professor", "text": "测试一下。"}]}),
                                     encoding="utf-8")
    env = {**os.environ, "VIDEO_FPS": "20"}
    subprocess.run([sys.executable, "-I", str(LIB / "voice_cues/voice_cues.py"), "--script", "s.json",
                    "--audio-dir", "audio"], cwd=tmp_path, env=env, check=True, capture_output=True)
    cue = json.loads((audio / "cues.json").read_text(encoding="utf-8"))["lines"]["l001"]
    assert not cue["synthetic"]
    mouth = cue["mouth"]
    # 6 bursts of 0.3 s separated by 0.2 s gaps -> the mouth opens and closes about 6 times
    openings = len(re.findall(r"0+[12]", mouth))
    assert 5 <= openings <= 7, mouth
    assert 0.45 <= sum(c != "0" for c in mouth) / len(mouth) <= 0.8, mouth


def test_check_script_rejects_one_sided_dialogue(tmp_path: Path):
    bad = {"title": "x", "lines": [{"speaker": "professor", "text": f"第{i}句"} for i in range(6)]}
    (tmp_path / "s.json").write_text(json.dumps(bad), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-I", str(LIB / "check_script/check_script.py"), "--kind", "parrot",
                           "--input", "s.json"], cwd=tmp_path, capture_output=True, text=True)
    assert proc.returncode == 1


SERIES = {"series_title": "老教授和鹦鹉", "audience": "大众", "platforms": ["抖音", "B站"],
          "episodes": [{"episode_id": "e001", "topic": "为什么有闰年？", "target_minutes": 2}],
          "notes_for_script": ["鹦鹉开场抛问题"], "notes_for_ops": ["主打抖音切条"], "kpi": {"完播率": "40%"}}
KIT = {"platforms": [{"platform": "douyin", "titles": ["二月为什么有29天？"], "tags": ["科普"], "cover_text": "闰年的秘密"},
                     {"platform": "B站", "titles": ["【老教授和鹦鹉】闰年"], "tags": ["科普"]}],
       "clips": [{"start": "00:03", "end": "00:15", "hook": "多出来的六小时", "platforms": ["douyin"]}],
       "schedule": [{"date": "2026-12-05", "platform": "douyin", "item": "正片"}]}
REVIEW = {"verdict": "pass", "summary": "可以发布", "scores": {"完成度": 5},
          "issues": [], "next_actions": [{"owner": "市场运营组", "action": "按排期发布"}]}


def test_org_chain_series(tmp_path: Path):
    """总制片人 plan -> 剧本组 output -> 生产组 film -> 运营组 kit -> 总制片人 sign-off (agents mocked)."""
    ws = tmp_path
    (ws / "plan").mkdir()
    (ws / "plan/series.json").write_text(json.dumps(SERIES, ensure_ascii=False), encoding="utf-8")
    out = run(ws, "brief_apply", "--kind", "series", "--input", "plan/series.json")
    assert '<WF_VAR>episode_ids:["e001"]</WF_VAR>' in out and "<WF_VAR>cast_ready:否</WF_VAR>" in out
    assert "鹦鹉开场抛问题" in (ws / "plan/notes_script.md").read_text(encoding="utf-8")
    assert json.loads((ws / "plan/episodes/e001.json").read_text(encoding="utf-8"))["topic"] == "为什么有闰年？"

    test_parrot_pipeline(ws)  # 生产组 cast + 剧本组 script + 生产组 film (writes episodes/e001)
    out = run(ws, "brief_apply", "--kind", "series", "--input", "plan/series.json")
    assert "<WF_VAR>cast_ready:是</WF_VAR>" in out

    pub = ws / "episodes/e001/publish"
    run(ws, "ops_digest", "--kind", "episode", "--id", "e001", "--video", "", "--out-dir", "episodes/e001/publish")
    assert "[00:0" in (pub / "digest.md").read_text(encoding="utf-8")
    (pub / "kit.json").write_text(json.dumps(KIT, ensure_ascii=False), encoding="utf-8")
    run(ws, "ops_package", "--dir", "episodes/e001/publish", "--out-dir", "episodes/e001/publish")
    assert len(list((pub / "clips").glob("*.mp4"))) == 1
    assert {p.name for p in (pub / "covers").glob("*.png")} == {"cover_douyin.png", "cover_bilibili.png"}
    kit_md = (pub / "publish_kit.md").read_text(encoding="utf-8")
    assert "二月为什么有29天？" in kit_md and "【老教授和鹦鹉】闰年" in kit_md

    run(ws, "production_report", "collect", "--kind", "series", "--plan", "plan/series.json",
        "--out", "cache/producer/report.md")
    report = (ws / "cache/producer/report.md").read_text(encoding="utf-8")
    assert "| e001 |" in report and "切条 1 条" in report
    (ws / "cache/producer/review.json").write_text(json.dumps(REVIEW, ensure_ascii=False), encoding="utf-8")
    out = run(ws, "production_report", "render", "--review", "cache/producer/review.json",
              "--out", "output/producer_review.md")
    assert "<WF_VAR>producer_verdict:pass</WF_VAR>" in out


def test_brief_apply_novel(tmp_path: Path):
    (tmp_path / "plan").mkdir()
    (tmp_path / "plan/brief.json").write_text("```json\n" + json.dumps({
        "project_title": "长安夜雨", "platforms": ["B站", "小红书", "火星台"], "chapter_start": 1, "chapter_end": 5,
        "compression": "精简", "max_motion": 99, "notes_for_production": "节奏快"}, ensure_ascii=False) + "\n```",
        encoding="utf-8")
    out = run(tmp_path, "brief_apply", "--kind", "novel", "--input", "plan/brief.json")
    assert "<WF_VAR>end_chapter:5</WF_VAR>" in out and "<WF_VAR>max_motion:12</WF_VAR>" in out  # clamped
    plan = json.loads((tmp_path / "plan/brief.json").read_text(encoding="utf-8"))
    assert plan["platforms"] == ["bilibili", "xiaohongshu"]


def test_report_novel_finds_publish_kit(tmp_path: Path):
    """Regression: sub_ops writes the novel kit to output/publish; the report used to look in output/."""
    ws = tmp_path
    (ws / "plan").mkdir()
    (ws / "plan/brief.json").write_text(json.dumps({"project_title": "测试", "platforms": ["bilibili"]},
                                                   ensure_ascii=False), encoding="utf-8")
    pub = ws / "output/publish"
    (pub / "covers").mkdir(parents=True)
    (pub / "covers/cover_bilibili.png").write_bytes(b"png")
    (pub / "publish_kit.json").write_text(json.dumps(
        {"platforms": [{"platform": "bilibili", "name": "B站", "titles": ["第一集"]}]}, ensure_ascii=False),
        encoding="utf-8")
    run(ws, "production_report", "collect", "--kind", "novel", "--plan", "plan/brief.json",
        "--out", "cache/producer/report.md")
    report = (ws / "cache/producer/report.md").read_text(encoding="utf-8")
    assert "output/publish：切条 0 条、封面 1 张" in report.replace("\\", "/")
    assert "未生成（市场运营组未运行或失败）" not in report


def test_brief_apply_passes_release_plan_to_ops(tmp_path: Path):
    """Regression: release_plan never reached the ops strategist, which then invented its own dates."""
    (tmp_path / "plan").mkdir()
    (tmp_path / "plan/brief.json").write_text(json.dumps({
        "project_title": "测试", "platforms": ["bilibili"], "chapter_start": 1, "chapter_end": 1,
        "release_plan": [{"batch": 1, "chapters": "1-1", "publish_date": "2026-12-18"}],
        "notes_for_ops": ["B站单集一次投完"]}, ensure_ascii=False), encoding="utf-8")
    run(tmp_path, "brief_apply", "--kind", "novel", "--input", "plan/brief.json")
    ops = (tmp_path / "plan/notes_ops.md").read_text(encoding="utf-8")
    assert "B站单集一次投完" in ops and "发布日期 2026-12-18" in ops and "不得自行改期" in ops
    (tmp_path / "plan/brief.json").write_text(json.dumps({
        "project_title": "测试", "release_plan": "2026-12-18"}, ensure_ascii=False), encoding="utf-8")
    run(tmp_path, "brief_apply", "--kind", "novel", "--input", "plan/brief.json")
    assert "- 2026-12-18" in (tmp_path / "plan/notes_ops.md").read_text(encoding="utf-8")


def test_fix_notes_survive_and_reach_the_report(tmp_path: Path):
    """Agents report auto-corrections in fix_notes; check_script keeps them and the report lists them."""
    ws = tmp_path
    (ws / "plan").mkdir()
    (ws / "plan/brief.json").write_text(json.dumps({"project_title": "测试",
        "fix_notes": ["platforms：B站 → bilibili（统一取值）"]}, ensure_ascii=False), encoding="utf-8")
    (ws / "meta").mkdir()
    (ws / "meta/visual_bible.json").write_text(json.dumps({
        "style": "写实", "characters": [{"name": "小陆", "appearance": "青年男子，蓝色工装"}],
        "fix_notes": ["小陆：「陆小峰」→「陆晓峰」（与原著一致）"]}, ensure_ascii=False), encoding="utf-8")
    out = run(ws, "check_script", "--kind", "bible", "--input", "meta/visual_bible.json")
    assert "自动修正/建议 1 条" in out
    bible = json.loads((ws / "meta/visual_bible.json").read_text(encoding="utf-8"))
    assert bible["fix_notes"] == ["小陆：「陆小峰」→「陆晓峰」（与原著一致）"]
    (ws / "video/0001").mkdir(parents=True)
    (ws / "video/0001/script.json").write_text(json.dumps({"shots": [
        {"image_prompt": "弄堂口", "camera": "static", "lines": [{"speaker": "narrator", "text": "清晨。"}]}],
        "fix_notes": ["建议：第 3 段可补一句交代动迁背景（未改动）"]}, ensure_ascii=False), encoding="utf-8")
    run(ws, "check_script", "--kind", "novel", "--input", "video/0001/script.json")
    assert json.loads((ws / "video/0001/script.json").read_text(encoding="utf-8"))["fix_notes"]
    run(ws, "production_report", "collect", "--kind", "novel", "--plan", "plan/brief.json",
        "--out", "cache/producer/report.md")
    report = (ws / "cache/producer/report.md").read_text(encoding="utf-8")
    assert "## 自动修正记录（事后报备）" in report
    assert "- 立项：platforms" in report and "- 视觉圣经：小陆" in report and "- 第 0001 章分镜：建议：" in report


def _fake_image_api():
    """Tiny local stand-in for Seedream / OpenAI image endpoints that records every request."""
    import http.server
    import threading
    from io import BytesIO
    from PIL import Image as _Image
    buf = BytesIO()
    _Image.new("RGB", (64, 40), (90, 120, 150)).save(buf, "PNG")
    png_b64 = base64.b64encode(buf.getvalue()).decode()
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append({"path": self.path, "ctype": self.headers["Content-Type"], "body": body})
            out = json.dumps({"data": [{"b64_json": png_b64}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def _shots_workspace(ws: Path):
    from PIL import Image as _Image
    (ws / "meta/portraits").mkdir(parents=True)
    (ws / "meta/visual_bible.json").write_text(json.dumps({
        "style": "写实", "negative": "无文字",
        "characters": [{"name": "周维德", "aliases": ["老周"], "appearance": "六十岁，灰色中山装"},
                       {"name": "陆晓峰", "aliases": ["小陆"], "appearance": "二十四岁，藏青夹克"}],
        "locations": [{"name": "烟纸店", "look": "木板小棚，墙上一部黑色拨盘电话"}]},
        ensure_ascii=False), encoding="utf-8")
    _Image.new("RGB", (1024, 1536), (200, 180, 160)).save(ws / "meta/portraits/01_周维德.png")  # 陆晓峰 has none
    (ws / "video/0001").mkdir(parents=True)
    (ws / "video/0001/script.json").write_text(json.dumps({"shots": [
        {"id": "s001", "image_prompt": "老周在弄堂口", "characters": ["老周"]},
        {"id": "s002", "image_prompt": "小陆在烟纸店", "characters": ["小陆"], "location": "烟纸店"},
        {"id": "s003", "image_prompt": "空弄堂", "characters": []}]}, ensure_ascii=False), encoding="utf-8")


def _run_image_gen(ws: Path, extra_env: dict):
    env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
    env.update({"NO_PROXY": "127.0.0.1,localhost", "VIDEO_WIDTH": "320", "VIDEO_HEIGHT": "180",
                "IMAGE_API_KEY": "test-key", **extra_env})
    env.pop("VS_MOCK", None)
    proc = subprocess.run([sys.executable, "-I", str(LIB / "image_gen/image_gen.py"), "--mode", "shots",
                           "--script", "video/0001/script.json", "--bible", "meta/visual_bible.json",
                           "--out-dir", "video/0001/images", "--workers", "1"],
                          cwd=ws, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(p.name for p in (ws / "video/0001/images").glob("*.png")) == ["s001.png", "s002.png", "s003.png"]


def test_image_gen_seedream_sends_portrait_refs(tmp_path: Path):
    srv, seen = _fake_image_api()
    try:
        _shots_workspace(tmp_path)
        _run_image_gen(tmp_path, {"IMAGE_PROVIDER": "seedream", "IMAGE_MODEL": "seedream-test",
                                  "IMAGE_API_BASE": f"http://127.0.0.1:{srv.server_port}/api/v3"})
    finally:
        srv.shutdown()
    assert len(seen) == 3 and all(r["path"] == "/api/v3/images/generations" for r in seen)
    bodies = {json.loads(r["body"])["prompt"].split("画面：")[1].split("。")[0]: json.loads(r["body"]) for r in seen}
    zhou = bodies["老周在弄堂口"]
    assert zhou["model"] == "seedream-test" and zhou["watermark"] is False and zhou["size"] == "1536x1024"
    # Seedream 5.5 answers HTTP 400 to sequential_image_generation, so it must never be sent
    assert all("sequential_image_generation" not in b for b in bodies.values())
    assert len(zhou["image"]) == 1 and zhou["image"][0].startswith("data:image/jpeg;base64,")
    assert "参考图依次是：周维德" in zhou["prompt"]
    assert "image" not in bodies["小陆在烟纸店"]  # no portrait on disk for 陆晓峰
    assert "场景（烟纸店，地名只是说明，不要写成招牌或任何文字）：木板小棚，墙上一部黑色拨盘电话" in bodies["小陆在烟纸店"]["prompt"]
    assert "场景（" not in zhou["prompt"]  # shot without a location gets no scene line
    assert all("字迹一律模糊不可辨认" in b["prompt"] for b in bodies.values())
    assert "image" not in bodies["空弄堂"] and "参考图" not in bodies["空弄堂"]["prompt"]


def test_image_gen_sends_location_ref_last(tmp_path: Path):
    from PIL import Image as _Image
    _shots_workspace(tmp_path)
    bible_path = tmp_path / "meta/visual_bible.json"
    bible = json.loads(bible_path.read_text(encoding="utf-8"))
    bible["locations"][0]["ref"] = "meta/locations/烟纸店.png"
    bible_path.write_text(json.dumps(bible, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "meta/locations").mkdir()
    _Image.new("RGB", (1536, 1024), (90, 90, 100)).save(tmp_path / "meta/locations/烟纸店.png")
    script_path = tmp_path / "video/0001/script.json"
    script = json.loads(script_path.read_text(encoding="utf-8"))
    script["shots"][1]["characters"] = ["小陆", "老周"]
    script_path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    def bodies(extra):
        srv, seen = _fake_image_api()
        try:
            _run_image_gen(tmp_path, {"IMAGE_PROVIDER": "seedream", "IMAGE_MODEL": "seedream-test",
                                      "IMAGE_API_BASE": f"http://127.0.0.1:{srv.server_port}/api/v3", **extra})
        finally:
            srv.shutdown()
        out = {json.loads(r["body"])["prompt"].split("画面：")[1].split("。")[0]: json.loads(r["body"]) for r in seen}
        for p in (tmp_path / "video/0001/images").glob("*.png"):
            p.unlink()
        return out

    on = bodies({})
    shop = on["小陆在烟纸店"]
    assert len(shop["image"]) == 2  # 周维德's portrait, then the place
    assert "参考图依次是：周维德、场景" in shop["prompt"]
    assert "最后一张是场景参考图（烟纸店）" in shop["prompt"] and "场景参考图里的人物一律不要画进来" in shop["prompt"]
    assert len(on["老周在弄堂口"]["image"]) == 1 and "场景参考图" not in on["老周在弄堂口"]["prompt"]
    off = bodies({"IMAGE_USE_LOCATION_REFS": "false"})
    assert len(off["小陆在烟纸店"]["image"]) == 1 and "场景参考图" not in off["小陆在烟纸店"]["prompt"]


def test_image_gen_openai_uses_edits_only_with_refs(tmp_path: Path):
    srv, seen = _fake_image_api()
    try:
        _shots_workspace(tmp_path)
        _run_image_gen(tmp_path, {"IMAGE_API_BASE": f"http://127.0.0.1:{srv.server_port}/v1"})
    finally:
        srv.shutdown()
    paths = sorted(r["path"] for r in seen)
    assert paths == ["/v1/images/edits", "/v1/images/generations", "/v1/images/generations"]
    edit = next(r for r in seen if r["path"].endswith("/edits"))
    assert edit["ctype"].startswith("multipart/form-data") and b'name="image[]"' in edit["body"]


def test_image_gen_portraits_can_be_switched_off(tmp_path: Path):
    srv, seen = _fake_image_api()
    try:
        _shots_workspace(tmp_path)
        _run_image_gen(tmp_path, {"IMAGE_PROVIDER": "seedream", "IMAGE_MODEL": "seedream-test",
                                  "IMAGE_USE_PORTRAITS": "false",
                                  "IMAGE_API_BASE": f"http://127.0.0.1:{srv.server_port}/api/v3"})
    finally:
        srv.shutdown()
    assert all("image" not in json.loads(r["body"]) for r in seen)


def _text_image_b64(text: str) -> str:
    from io import BytesIO
    from PIL import Image as _Image, ImageDraw as _Draw, ImageFont as _Font
    font_path = next((p for p in [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "C:/Windows/Fonts/msyh.ttc", "/System/Library/Fonts/PingFang.ttc"] if Path(p).is_file()), None)
    if font_path is None:
        pytest.skip("no CJK font for the OCR test")
    img = _Image.new("RGB", (1280, 720), (150, 155, 160))
    d = _Draw.Draw(img)
    d.rectangle((300, 260, 980, 420), fill=(245, 245, 240))
    d.text((340, 290), text, font=_Font.truetype(font_path, 96), fill=(20, 20, 20))
    buf = BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_image_gen_pins_text_and_redraws_until_ocr_matches(tmp_path: Path):
    """IMAGE_PROP_TEXT=exact: 「」 text is pinned in the prompt, OCR finds the wrong number on the first
    picture, the shot is redrawn, and the report records two attempts."""
    pytest.importorskip("rapidocr_onnxruntime")
    import http.server
    import threading
    pictures = [_text_image_b64("宝德里 1964"), _text_image_b64("宝德里 1963")]
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            out = json.dumps({"data": [{"b64_json": pictures[min(len(seen), 2) - 1]}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        (tmp_path / "meta").mkdir()
        (tmp_path / "meta/visual_bible.json").write_text(json.dumps({"style": "写实。", "characters": []},
                                                                    ensure_ascii=False), encoding="utf-8")
        (tmp_path / "video/0001").mkdir(parents=True)
        (tmp_path / "video/0001/script.json").write_text(json.dumps({"shots": [
            {"id": "s033", "image_prompt": "特写，租金簿蓝布书脊上印着「宝德里 1963」", "characters": []}]},
            ensure_ascii=False), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        env.update({"NO_PROXY": "127.0.0.1,localhost", "VIDEO_WIDTH": "1280", "VIDEO_HEIGHT": "720",
                    "IMAGE_API_KEY": "k", "IMAGE_PROVIDER": "seedream", "IMAGE_MODEL": "seedream-test",
                    "IMAGE_API_BASE": f"http://127.0.0.1:{srv.server_port}/api/v3"})
        env.pop("VS_MOCK", None)
        proc = subprocess.run([sys.executable, "-I", str(LIB / "image_gen/image_gen.py"), "--mode", "shots",
                               "--script", "video/0001/script.json", "--bible", "meta/visual_bible.json",
                               "--out-dir", "video/0001/images"], cwd=tmp_path, env=env,
                              capture_output=True, text=True, timeout=300)
    finally:
        srv.shutdown()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(seen) == 2  # first picture said 1964, so it was redrawn once
    prompt = seen[0]["prompt"]
    assert "画面中必须清晰可读的文字只有：「宝德里 1963」" in prompt and "。。" not in prompt
    report = json.loads((tmp_path / "video/0001/images/text_check.json").read_text(encoding="utf-8"))
    assert report["s033"]["status"] == "pass" and report["s033"]["attempts"] == 2
    assert "文字自检：通过 1" in proc.stdout


def test_image_gen_stops_for_a_human_when_text_never_matches(tmp_path: Path):
    pytest.importorskip("rapidocr_onnxruntime")
    import http.server
    import threading
    wrong = _text_image_b64("宝德里 1964")
    calls = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            calls.append(1)
            out = json.dumps({"data": [{"b64_json": wrong}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        (tmp_path / "meta").mkdir()
        (tmp_path / "meta/visual_bible.json").write_text('{"characters": []}', encoding="utf-8")
        (tmp_path / "s.json").write_text(json.dumps({"shots": [
            {"id": "s033", "image_prompt": "书脊印着「宝德里 1963」"}]}, ensure_ascii=False), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        env.update({"NO_PROXY": "127.0.0.1", "VIDEO_WIDTH": "1280", "VIDEO_HEIGHT": "720", "IMAGE_API_KEY": "k",
                    "IMAGE_PROVIDER": "seedream", "IMAGE_MODEL": "m", "IMAGE_TEXT_RETRIES": "1",
                    "IMAGE_API_BASE": f"http://127.0.0.1:{srv.server_port}/api/v3"})
        env.pop("VS_MOCK", None)
        proc = subprocess.run([sys.executable, "-I", str(LIB / "image_gen/image_gen.py"), "--mode", "shots",
                               "--script", "s.json", "--bible", "meta/visual_bible.json", "--out-dir", "img"],
                              cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300)
    finally:
        srv.shutdown()
    assert proc.returncode == 1 and len(calls) == 2  # 1 + IMAGE_TEXT_RETRIES
    assert "文字自检未通过" in proc.stdout and "「宝德里 1963」识别为「宝德里1964」" in proc.stdout
    assert (tmp_path / "img/s033.png").is_file()  # closest picture kept for the human to judge
    assert json.loads((tmp_path / "img/text_check.json").read_text(encoding="utf-8"))["s033"]["status"] == "fail"


def test_text_check_catches_duplicated_labels_and_lone_characters():
    import importlib.util
    spec = importlib.util.spec_from_file_location("image_gen_mod", LIB / "image_gen/image_gen.py")
    mod = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, ["image_gen"]
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    lines = [("住户变动登记", 0.95), ("变动原因", 0.9), ("签字人", 0.9), ("变动原因", 0.9), ("签字人", 0.9), ("拆", 0.97)]
    v = mod.check_text(lines, ["住户变动登记", "变动原因", "签字人"])
    assert v["status"] == "fail"
    assert [i["status"] for i in v["items"]] == ["pass", "fail", "fail", "fail"]
    assert v["items"][1]["read"] == "出现 2 次（应 1 次）"
    assert v["extra"] == ["拆"]  # a lone painted character is stray text
    assert v["items"][-1] == {"text": "（多余文字）", "status": "fail", "read": "拆"}
    # stray digits are only listed; stray Chinese with no pinned text at all still fails
    assert mod.check_text([("66", 0.95)], [])["status"] == "pass"
    assert mod.check_text([("66", 0.95)], [])["extra"] == ["66"]
    assert mod.check_text([("传乎电话棚", 0.9)], [])["status"] == "fail"
    shot = {"image_prompt": "账页上画了两个「正」字：「正」"}
    assert mod.expected_counts(shot) == {"正": 2}
    assert mod.check_text([("正", 0.9), ("正", 0.9)], ["正"], mod.expected_counts(shot))["status"] == "pass"


def test_close_up_gets_blurred_scene_hint_not_full_look():
    import importlib.util
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "resources/script-library/vs/image_gen/image_gen.py"
    spec = importlib.util.spec_from_file_location("ig_close", p)
    ig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ig)
    look = "墙上贴着红章动迁公告"
    wide = ig.scene_line({"location": "弄堂口", "image_prompt": "远景，人群仰头"}, look)
    assert wide == "场景（弄堂口，地名只是说明，不要写成招牌或任何文字）：墙上贴着红章动迁公告"
    close = ig.scene_line({"location": "弄堂口", "image_prompt": "近景，抄本摊开"}, look)
    assert "公告" not in close and "虚化的弄堂口" in close and "本镜是近景" in close
    tight = ig.scene_line({"location": "弄堂口", "image_prompt": "特写，笔尖"}, look)
    assert "本镜是特写" in tight
    assert ig.scene_line({"location": "", "image_prompt": "近景"}, look) == ""


def test_image_gen_redraws_stray_chinese_even_without_pinned_text(tmp_path: Path):
    """A shot with no 「」 text that comes back with a garbled sign is redrawn, not passed."""
    pytest.importorskip("rapidocr_onnxruntime")
    import http.server
    import threading
    pictures = [_text_image_b64("传乎电话棚"), _text_image_b64("")]
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(1)
            out = json.dumps({"data": [{"b64_json": pictures[min(len(seen), 2) - 1]}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        (tmp_path / "meta").mkdir()
        (tmp_path / "meta/visual_bible.json").write_text(json.dumps({"style": "写实。", "characters": []},
                                                                    ensure_ascii=False), encoding="utf-8")
        (tmp_path / "video/0001").mkdir(parents=True)
        (tmp_path / "video/0001/script.json").write_text(json.dumps({"shots": [
            {"id": "s038", "image_prompt": "中景，电话棚前小陆甩手", "characters": []}]},
            ensure_ascii=False), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        env.update({"NO_PROXY": "127.0.0.1,localhost", "VIDEO_WIDTH": "1280", "VIDEO_HEIGHT": "720",
                    "IMAGE_API_KEY": "k", "IMAGE_PROVIDER": "seedream", "IMAGE_MODEL": "seedream-test",
                    "IMAGE_API_BASE": f"http://127.0.0.1:{srv.server_port}/api/v3"})
        env.pop("VS_MOCK", None)
        proc = subprocess.run([sys.executable, "-I", str(LIB / "image_gen/image_gen.py"), "--mode", "shots",
                               "--script", "video/0001/script.json", "--bible", "meta/visual_bible.json",
                               "--out-dir", "video/0001/images"], cwd=tmp_path, env=env,
                              capture_output=True, text=True, timeout=300)
    finally:
        srv.shutdown()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(seen) == 2
    report = json.loads((tmp_path / "video/0001/images/text_check.json").read_text(encoding="utf-8"))
    assert report["s038"]["status"] == "pass" and report["s038"]["attempts"] == 2


def test_render_plays_short_clip_once_then_holds_last_frame(tmp_path: Path):
    """A generated clip shorter than its shot is not looped: it plays once, then its
    last frame continues as a still until the shot's voice-over ends."""
    ws = tmp_path
    d = ws / "video/0001"
    for sub in ("audio", "images", "clips"):
        (d / sub).mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (640, 360), (90, 100, 110)).save(d / "images/s001.png")
    ff = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i"]
    subprocess.run(ff + ["sine=f=300:d=4", "-c:a", "libmp3lame", str(d / "audio/s001_00.mp3")], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex",
                    "color=c=red:s=320x180:r=15:d=0.75[a];color=c=green:s=320x180:r=15:d=0.75[b];[a][b]concat=n=2:v=1",
                    "-pix_fmt", "yuv420p", str(d / "clips/s001.mp4")], check=True)
    (d / "audio/timings.json").write_text(json.dumps(
        {"s001_00": {"file": "video/0001/audio/s001_00.mp3", "duration": 4.0, "text": "测试"}}), encoding="utf-8")
    (d / "script.json").write_text(json.dumps({"shots": [
        {"id": "s001", "image_prompt": "x", "motion": True,
         "lines": [{"speaker": "narrator", "text": "测试"}]}]}, ensure_ascii=False), encoding="utf-8")
    run(ws, "render_novel", "--script", "video/0001/script.json", "--audio-dir", "video/0001/audio",
        "--images-dir", "video/0001/images", "--clips-dir", "video/0001/clips", "--out", "video/0001/episode.mp4")
    assert duration(d / "episode.mp4") == pytest.approx(0.25 + 4.0 + 0.18 + 0.45, abs=0.2)
    assert list((d / "render").glob("s001_*_last.png"))
    # the clip turns red -> green; 3 s in, a loop would be back on red, a held last frame is green
    frame = subprocess.run(["ffmpeg", "-v", "error", "-ss", "3", "-i", str(d / "episode.mp4"), "-frames:v", "1",
                            "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                           capture_output=True, check=True).stdout
    assert frame[1] > 80 and frame[0] < 80


def test_video_gen_runninghub_preset(tmp_path: Path):
    """RunningHub: upload first frame, submit to /openapi/v2/{model}/image-to-video,
    poll POST /openapi/v2/query until SUCCESS, download results[0].url."""
    import http.server
    import threading

    clip_bytes = b"\x00\x00\x00\x18ftypmp42fake-clip"
    seen: dict = {"polls": 0}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj, raw=None):
            data = raw if raw is not None else json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send(None, clip_bytes)

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.setdefault("auth", self.headers.get("Authorization"))
            if self.path == "/openapi/v2/media/upload/binary":
                seen["upload_ct"] = self.headers["Content-Type"]
                seen["upload_jpeg"] = b"\xff\xd8" in body
                self._send({"code": 200, "data": {"download_url": f"http://127.0.0.1:{port}/in/frame.jpg"}})
            elif self.path == "/openapi/v2/rhart-video/sparkvideo-2.0-mini/image-to-video":
                seen["submit"] = json.loads(body)
                self._send({"taskId": "t-1", "status": "RUNNING"})
            elif self.path == "/openapi/v2/query":
                seen["polls"] += 1
                assert json.loads(body) == {"taskId": "t-1"}
                if seen["polls"] < 2:
                    self._send({"taskId": "t-1", "status": "RUNNING"})
                else:
                    self._send({"taskId": "t-1", "status": "SUCCESS", "usage": {"consumeMoney": "0.5"},
                                "results": [{"url": f"http://127.0.0.1:{port}/out/clip.mp4", "outputType": "mp4"}]})

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        from PIL import Image
        (tmp_path / "images").mkdir()
        Image.new("RGB", (640, 360), (90, 100, 110)).save(tmp_path / "images/s001.png")
        (tmp_path / "script.json").write_text(json.dumps({"shots": [
            {"id": "s001", "image_prompt": "x", "motion": True, "motion_prompt": "车动了",
             "lines": [{"speaker": "narrator", "text": "x"}]}]}, ensure_ascii=False), encoding="utf-8")
        env = {**os.environ, "VS_MOCK": "false", "VIDEO_PROVIDER": "runninghub", "VIDEO_API_KEY": "k",
               "VIDEO_API_BASE": f"http://127.0.0.1:{port}", "VIDEO_POLL_SECONDS": "0",
               "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
               # the settings form's generic defaults must not override the preset
               "VIDEO_ID_PATH": "id", "VIDEO_RESULT_PATH": "video_url", "VIDEO_SUBMIT_URL": "",
               "VIDEO_DONE_VALUES": "succeeded,success,completed,succeed,SUCCEEDED,SUCCESS",
               "VIDEO_REQUEST_TEMPLATE": '{"model": "{{model}}", "prompt": "{{prompt}}", '
                                         '"image": "{{image_data_url}}", "duration": {{duration}}}'}
        proc = subprocess.run([sys.executable, "-I", str(LIB / "video_gen/video_gen.py"), "--script", "script.json",
                               "--images-dir", "images", "--out-dir", "clips", "--strict"],
                              cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, proc.stdout + proc.stderr
    finally:
        srv.shutdown()
    assert (tmp_path / "clips/s001.mp4").read_bytes() == clip_bytes
    assert seen["auth"] == "Bearer k" and seen["upload_jpeg"]
    assert seen["submit"] == {"prompt": "车动了", "firstFrameUrl": f"http://127.0.0.1:{port}/in/frame.jpg",
                              "ratio": "16:9", "duration": "5", "resolution": "720p", "generateAudio": False}
    state = json.loads((tmp_path / "clips/state.json").read_text(encoding="utf-8"))
    assert state["s001"]["cost"] == "0.5"


def test_render_hold_starts_from_the_clip_true_last_frame(tmp_path: Path):
    """The still that continues a short clip is its very last frame, so the cut into
    the hold does not jump back in time."""
    d = tmp_path / "video/0001"
    for sub in ("audio", "images", "clips"):
        (d / sub).mkdir(parents=True)
    from PIL import Image
    Image.new("RGB", (640, 360)).save(d / "images/s001.png")
    ff = ["ffmpeg", "-v", "error", "-y"]
    subprocess.run(ff + ["-f", "lavfi", "-i", "sine=f=300:d=4", "-c:a", "libmp3lame",
                         str(d / "audio/s001_00.mp3")], check=True)
    # a clip whose brightness ramps up every frame: any rewind shows as a darker hold
    subprocess.run(ff + ["-f", "lavfi", "-i", "color=c=black:s=320x180:r=15:d=2",
                         "-vf", "format=yuv420p,geq=lum='T*60':cb=128:cr=128", "-pix_fmt", "yuv420p",
                         str(d / "clips/s001.mp4")], check=True)
    (d / "audio/timings.json").write_text(json.dumps(
        {"s001_00": {"file": "video/0001/audio/s001_00.mp3", "duration": 4.0, "text": "x"}}), encoding="utf-8")
    (d / "script.json").write_text(json.dumps({"shots": [
        {"id": "s001", "image_prompt": "x", "lines": [{"speaker": "narrator", "text": "x"}]}]}), encoding="utf-8")
    run(tmp_path, "render_novel", "--script", "video/0001/script.json", "--audio-dir", "video/0001/audio",
        "--images-dir", "video/0001/images", "--clips-dir", "video/0001/clips", "--out", "video/0001/episode.mp4")
    last = next((d / "render").glob("s001_*_last.png"))
    lum = Image.open(last).convert("L").getpixel((160, 90))
    assert lum >= 112, lum  # the clip's final frame (t~1.93 s, ~116), not one 0.25 s earlier (~102)
