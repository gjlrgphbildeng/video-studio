#!/usr/bin/env python3
"""Marketing group: turn the strategist's plan into ready-to-publish assets.

Reads {dir}/kit.json (strategist agent output) and {dir}/source.json (ops_digest), then:
  - validates and normalises the kit (platforms, titles, tags, clip times clamped to the film)
  - cuts highlight clips; landscape sources are reframed to 9:16 (blurred fill) with a hook title
  - renders covers per platform aspect (16:9 / 3:4 / 9:16) with the cover text
  - writes publish_kit.md (copy-paste ready per platform), publish_kit.json, publish_calendar.csv
Existing clips/covers are reused, so re-running only fills gaps.

Usage:
  python ops_package.py --dir cache/ops/novel --out-dir output
  python ops_package.py --dir episodes/e001/publish --out-dir episodes/e001/publish
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Desktop DeterminFlow runs library scripts inside its frozen backend, which ships
# without Pillow / edge-tts and cannot pip-install them. In that case re-run this
# script with an external Python (setting MEDIA_PYTHON; default `py` on Windows,
# `python3` elsewhere) that has `pip install Pillow edge-tts`. stdout is inherited,
# so <WF_VAR>/<script_out> lines pass through unchanged.
def _media_python_or_reexec(modules: tuple[str, ...]) -> None:
    import importlib.util
    if all(importlib.util.find_spec(m) is not None for m in modules):
        return
    missing = "、".join(m for m in modules if importlib.util.find_spec(m) is None)
    if os.environ.get("VS_MEDIA_REEXEC") == "1":
        print(f"<script_out>外部 Python 缺少 {missing}：请运行 py -m pip install Pillow edge-tts</script_out>", flush=True)
        sys.exit(2)
    exe = (os.environ.get("MEDIA_PYTHON") or "").strip() or ("py" if os.name == "nt" else "python3")
    child_env = dict(os.environ, VS_MEDIA_REEXEC="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    sys.stdout.flush()
    try:
        code = subprocess.run([exe, os.path.abspath(__file__), *sys.argv[1:]], env=child_env).returncode
    except OSError:
        print(f"<script_out>找不到外部 Python（{exe}）：请安装 Python 3 并运行 pip install Pillow edge-tts，"
              f"或在插件设置 MEDIA_PYTHON 中填写 python.exe 的完整路径</script_out>", flush=True)
        code = 2
    sys.exit(code)


_media_python_or_reexec(("PIL",))

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FF = (os.environ.get("FFMPEG_BIN") or "ffmpeg").strip()
NAMES = {"bilibili": "B站", "douyin": "抖音", "shipinhao": "视频号", "xiaohongshu": "小红书",
         "youtube": "YouTube", "kuaishou": "快手"}
ASPECT = {"bilibili": (1920, 1080), "youtube": (1920, 1080), "xiaohongshu": (1080, 1440),
          "douyin": (1080, 1920), "shipinhao": (1080, 1920), "kuaishou": (1080, 1920)}
LONG_FORM = {"bilibili", "youtube"}
FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc",
]


class KitError(Exception):
    pass


def font(size: int):
    for cand in [(os.environ.get("FONT_FILE") or "").strip()] + FONT_CANDIDATES:
        if cand and Path(cand).is_file():
            return ImageFont.truetype(cand, size)
    return ImageFont.load_default(size)


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-600:])


def probe_size(video: Path) -> tuple[int, int]:
    out = subprocess.run([shutil.which("ffprobe") or "ffprobe", "-v", "error", "-select_streams", "v:0",
                          "-show_entries", "stream=width,height", "-of", "csv=p=0", str(video)],
                         capture_output=True, text=True, check=True)
    w, h = out.stdout.strip().split(",")[:2]
    return int(w), int(h)


def seconds(value) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    parts = [float(p) for p in re.findall(r"\d+(?:\.\d+)?", str(value))]
    if not parts:
        raise ValueError(value)
    total = 0.0
    for p in parts[-3:]:
        total = total * 60 + p
    return total


def clock(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


def lenient_json(raw: str):
    text = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", raw.strip().lstrip("\ufeff"))
    text = text[text.find("{"): text.rfind("}") + 1]
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", text))


# ---------------------------------------------------------------- kit
def normalise(kit: dict, dur: float) -> dict:
    plats = []
    for p in kit.get("platforms") or []:
        key = str(p.get("platform", "")).strip().lower()
        key = {v: k for k, v in NAMES.items()}.get(p.get("platform"), key)
        if key not in NAMES:
            continue
        titles = [str(t).strip() for t in p.get("titles") or [] if str(t).strip()][:3]
        if not titles:
            continue
        plats.append({
            "platform": key,
            "name": NAMES[key],
            "titles": titles,
            "description": str(p.get("description") or "").strip(),
            "tags": [str(t).strip().lstrip("#") for t in p.get("tags") or [] if str(t).strip()][:12],
            "cover_text": str(p.get("cover_text") or titles[0])[:14],
            "pinned_comment": str(p.get("pinned_comment") or "").strip(),
            "publish_time": str(p.get("publish_time") or "").strip(),
        })
    if not plats:
        raise KitError("没有可用的平台方案（每个平台至少一个标题）")
    clips = []
    for c in kit.get("clips") or []:
        try:
            a, b = seconds(c.get("start", 0)), seconds(c.get("end", 0))
        except ValueError:
            continue
        a = max(0.0, min(a, dur - 5))
        b = min(dur, max(b, a + 10))
        if b - a > 90:
            b = a + 90
        if b - a < 5:
            continue
        clips.append({"start": round(a, 2), "end": round(b, 2), "hook": str(c.get("hook") or "")[:18],
                      "reason": str(c.get("reason") or ""), "platforms": [p for p in c.get("platforms", []) if p in NAMES]})
    try:
        cover_at = min(max(0.0, seconds(kit.get("cover_frame", dur * 0.3))), max(0.0, dur - 0.5))
    except ValueError:
        cover_at = dur * 0.3
    return {"platforms": plats, "clips": clips[:6], "cover_frame": round(cover_at, 2),
            "schedule": [s for s in kit.get("schedule") or [] if isinstance(s, dict)],
            "risks": [str(r) for r in kit.get("risks") or []],
            "fix_notes": [str(n).strip() for n in kit.get("fix_notes") or [] if str(n).strip()][:50]}


# ---------------------------------------------------------------- assets
def text_layer(w: int, h: int, text: str, y_frac: float, size_frac: float, band: bool) -> Image.Image:
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fnt = font(max(24, int(min(w, h) * size_frac)))
    rows, cur = [], ""
    for ch in text:
        if d.textlength(cur + ch, font=fnt) > w * 0.88 and cur:
            rows.append(cur)
            cur = ch
        else:
            cur += ch
    rows.append(cur)
    line_h = int(fnt.size * 1.25)
    y = int(h * y_frac) - len(rows) * line_h // 2
    if band:
        d.rectangle([0, y - line_h * 0.3, w, y + len(rows) * line_h + line_h * 0.2], fill=(0, 0, 0, 150))
    for row in rows:
        tw = d.textlength(row, font=fnt)
        d.text(((w - tw) / 2, y), row, font=fnt, fill=(255, 226, 90), stroke_width=max(3, fnt.size // 10),
               stroke_fill=(0, 0, 0))
        y += line_h
    return img


def cut_clip(video: Path, clip: dict, idx: int, out_dir: Path, src_size: tuple[int, int]) -> Path:
    slug = hashlib.md5(json.dumps(clip, ensure_ascii=False).encode()).hexdigest()[:6]
    out = out_dir / f"clip{idx:02d}_{slug}.mp4"
    if out.exists():
        return out
    sw, sh = src_size
    vw = 1080 if max(sw, sh) >= 1600 else 720
    vh = vw * 16 // 9
    hook = out_dir / f"clip{idx:02d}_{slug}_hook.png"
    text_layer(vw, vh, clip["hook"], 0.12, 0.075, band=False).save(hook)
    if sw > sh:  # landscape -> vertical with blurred fill
        vf = (f"[0:v]split=2[a][b];[a]scale={vw}:{vh}:force_original_aspect_ratio=increase,crop={vw}:{vh},"
              f"boxblur=20:2,eq=brightness=-0.15[bg];[b]scale={vw}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2[v0];"
              f"[v0][1:v]overlay=0:0,setsar=1[v]")
    else:
        vf = f"[0:v]scale={vw}:{vh}:force_original_aspect_ratio=increase,crop={vw}:{vh}[v0];[v0][1:v]overlay=0:0,setsar=1[v]"
    run([FF, "-y", "-loglevel", "error", "-ss", f"{clip['start']:.2f}", "-t", f"{clip['end'] - clip['start']:.2f}",
         "-i", str(video), "-loop", "1", "-i", str(hook), "-filter_complex", vf, "-map", "[v]", "-map", "0:a?",
         "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)])
    hook.unlink(missing_ok=True)
    return out


def make_cover(frame: Image.Image, platform: dict, out_dir: Path) -> Path:
    w, h = ASPECT[platform["platform"]]
    out = out_dir / f"cover_{platform['platform']}.png"
    if frame.width / frame.height > w / h + 0.05:  # frame wider than target: blurred fill + centred frame
        bg = frame.resize((int(frame.width * h / frame.height), h)).crop((0, 0, w, h)).filter(ImageFilter.GaussianBlur(24))
        fg = frame.resize((w, int(frame.height * w / frame.width)))
        bg.paste(fg, (0, (h - fg.height) // 2))
        img = bg
    else:
        scale = max(w / frame.width, h / frame.height)
        img = frame.resize((int(frame.width * scale) + 1, int(frame.height * scale) + 1))
        img = img.crop(((img.width - w) // 2, (img.height - h) // 2, (img.width - w) // 2 + w, (img.height - h) // 2 + h))
    img = img.convert("RGBA")
    y = 0.80 if platform["platform"] in LONG_FORM else 0.18
    img.alpha_composite(text_layer(w, h, platform["cover_text"], y, 0.12 if w > h else 0.10, band=True))
    img.convert("RGB").save(out, quality=92)
    return out


# ---------------------------------------------------------------- docs
def write_docs(kit: dict, src: dict, out_dir: Path, clips: list[Path], covers: list[Path]) -> None:
    chapters = Path(src["video"]).with_suffix(".chapters.txt")
    marks = chapters.read_text(encoding="utf-8").strip() if chapters.exists() else ""
    rows = [f"# 发布物料：{src['title']}", "", f"- 正片：`{src['video']}`（{clock(src['duration'])}）", ""]
    for p in kit["platforms"]:
        rows += [f"## {p['name']}", "", "**标题备选**", ""] + [f"{i}. {t}" for i, t in enumerate(p["titles"], 1)]
        rows += ["", "**简介**", "", p["description"] or "（无）", ""]
        if marks and p["platform"] in LONG_FORM:
            rows += ["**章节时间轴（贴在简介末尾）**", "", "```", marks, "```", ""]
        rows += [f"**标签**：{' '.join('#' + t for t in p['tags'])}", "",
                 f"**封面字**：{p['cover_text']}（`covers/cover_{p['platform']}.png`）", "",
                 f"**置顶评论**：{p['pinned_comment'] or '（无）'}", "", f"**建议发布时间**：{p['publish_time'] or '—'}", ""]
    if kit["clips"]:
        rows += ["## 切条", "", "| 文件 | 片段 | 钩子标题 | 投放平台 | 理由 |", "|---|---|---|---|---|"]
        for c, path in zip(kit["clips"], clips):
            rows.append(f"| `clips/{path.name}` | {clock(c['start'])}–{clock(c['end'])} | {c['hook']} | "
                        f"{'、'.join(NAMES[p] for p in c['platforms']) or '短视频平台'} | {c['reason']} |")
        rows.append("")
    if kit["schedule"]:
        rows += ["## 排期", "", "| 日期 | 平台 | 内容 |", "|---|---|---|"]
        rows += [f"| {s.get('date', '')} | {NAMES.get(s.get('platform', ''), s.get('platform', ''))} | {s.get('item', '')} |"
                 for s in kit["schedule"]]
        rows.append("")
    if kit["risks"]:
        rows += ["## 发布前检查", ""] + [f"- {r}" for r in kit["risks"]] + [""]
    (out_dir / "publish_kit.md").write_text("\n".join(rows), encoding="utf-8")
    (out_dir / "publish_kit.json").write_text(json.dumps(kit, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "publish_calendar.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["日期", "平台", "内容", "标题"])
        first = {p["platform"]: p["titles"][0] for p in kit["platforms"]}
        for s in kit["schedule"]:
            writer.writerow([s.get("date", ""), NAMES.get(s.get("platform", ""), s.get("platform", "")),
                             s.get("item", ""), first.get(s.get("platform", ""), "")])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True, help="folder with kit.json and source.json")
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()
    folder, out_dir = Path(args.dir), Path(args.out_dir)
    try:
        src = json.loads((folder / "source.json").read_text(encoding="utf-8"))
        kit = normalise(lenient_json((folder / "kit.json").read_text(encoding="utf-8")), src["duration"])
    except (OSError, json.JSONDecodeError, KitError, KeyError) as exc:
        print(f"<script_out>发布方案无效：{exc}</script_out>")
        return 1
    video = Path(src["video"])
    (out_dir / "clips").mkdir(parents=True, exist_ok=True)
    (out_dir / "covers").mkdir(parents=True, exist_ok=True)
    try:
        size = probe_size(video)
        clips = [cut_clip(video, c, i + 1, out_dir / "clips", size) for i, c in enumerate(kit["clips"])]
        # clean art (no burned-in subtitles) makes better covers than a film frame
        clean = Path(src.get("cover_source") or "")
        frame_png = out_dir / "covers" / "_frame.png"
        if clean.is_file():
            frame = Image.open(clean).convert("RGB")
        else:
            run([FF, "-y", "-loglevel", "error", "-ss", f"{kit['cover_frame']:.2f}", "-i", str(video), "-frames:v", "1",
                 str(frame_png)])
            frame = Image.open(frame_png).convert("RGB")
        covers = [make_cover(frame, p, out_dir / "covers") for p in kit["platforms"]]
        frame_png.unlink(missing_ok=True)
    except Exception as exc:
        print(f"<script_out>物料制作失败：{str(exc)[:300]}</script_out>")
        return 1
    write_docs(kit, src, out_dir, clips, covers)
    print(f"<WF_VAR>publish_kit:{(out_dir / 'publish_kit.md').as_posix()}</WF_VAR>")
    print(f"<script_out>发布物料：{len(kit['platforms'])} 个平台方案、{len(clips)} 条切条、{len(covers)} 张封面 → "
          f"{out_dir / 'publish_kit.md'}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
