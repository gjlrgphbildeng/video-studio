#!/usr/bin/env python3
"""Collect hard facts about a finished production for the executive producer's review,
and render the producer's verdict.

  collect  --kind novel|series --plan plan/brief.json|plan/series.json --out cache/producer/report.md
           Per chapter / episode: shot & line counts, duration, images, generated clips,
           interjection-triggered expressions, fact-check notes; final film; publish kit status;
           items the plan asked for that are missing.
  render   --review cache/producer/review.json --out output/producer_review.md
           Renders the producer agent's verdict JSON to Markdown and exits 1 if it is invalid.

Usage:
  python production_report.py collect --kind series --plan plan/series.json --out cache/producer/report.md
  python production_report.py render --review cache/producer/review.json --out output/producer_review.md
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path


def ffprobe() -> str:
    return shutil.which("ffprobe") or "ffprobe"


def duration(path: Path) -> float:
    try:
        out = subprocess.run([ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, check=True)
        return float(out.stdout.strip())
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        return 0.0


def load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def mmss(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


def events_of(audio_dir: Path) -> dict:
    cues = load(audio_dir / "cues.json") or {}
    counts: dict[str, int] = {}
    for c in cues.get("lines", {}).values():
        for e in c.get("events", []):
            counts[e.get("label", "?")] = counts.get(e.get("label", "?"), 0) + 1
    return counts


def ops_section(folders: list[Path]) -> list[str]:
    rows = ["## 运营物料", ""]
    for folder in folders:
        kit = load(folder / "publish_kit.json")
        if not kit:
            rows.append(f"- {folder}：未生成（市场运营组未运行或失败）")
            continue
        clips = list((folder / "clips").glob("*.mp4"))
        covers = list((folder / "covers").glob("*.png"))
        firsts = "；".join(f"{p.get('name', p.get('platform'))}「{(p.get('titles') or ['?'])[0]}」"
                          for p in kit.get("platforms", [])[:4])
        rows.append(f"- {folder}：切条 {len(clips)} 条、封面 {len(covers)} 张；{firsts}")
    return rows + [""]


def fixes_section(sources: list[tuple[str, dict]]) -> list[str]:
    """List what agents auto-corrected (and their plot suggestions) so the reviewer can audit them."""
    rows = ["## 自动修正记录（事后报备）", ""]
    for label, data in sources:
        for note in (data or {}).get("fix_notes") or []:
            rows.append(f"- {label}：{note}")
    if len(rows) == 2:
        rows.append("- 无")
    return rows + [""]


def collect_novel(plan: dict) -> list[str]:
    rows = [f"# 制片验收材料：《{plan.get('project_title', '')}》", "",
            f"- 计划：第{plan.get('chapter_start')}–{plan.get('chapter_end') or '末'}章，{plan.get('compression')}改编，"
            f"平台 {'/'.join(plan.get('platforms', []))}", f"- KPI：{json.dumps(plan.get('kpi', {}), ensure_ascii=False)}", "",
            "## 分章成片", "", "| 章 | 标题 | 镜头 | 台词 | 时长 | 图片 | 动态镜头 | 语气词表情 |", "|---|---|---|---|---|---|---|---|"]
    total, missing = 0.0, []
    chapter_dirs = sorted(p for p in Path("video").glob("*") if p.is_dir()) if Path("video").is_dir() else []
    for d in chapter_dirs:
        script = load(d / "script.json") or {}
        ep = d / "episode.mp4"
        if not ep.exists():
            missing.append(d.name)
            continue
        dur = duration(ep)
        total += dur
        shots = script.get("shots", [])
        ev = events_of(d / "audio")
        rows.append(f"| {d.name} | {script.get('title', '')} | {len(shots)} | {sum(len(s.get('lines', [])) for s in shots)} | "
                    f"{mmss(dur)} | {len(list((d / 'images').glob('*.png')))} | {len(list((d / 'clips').glob('*.mp4')))} | "
                    f"{sum(ev.values())} |")
    final = Path(plan.get("output_path") or "output/novel_long.mp4")
    rows += ["", "## 成片", "", f"- 长视频：{final}（{mmss(duration(final)) if final.exists() else '未生成'}）",
             f"- 分章合计：{mmss(total)}", f"- 缺成片的章节：{'、'.join(missing) or '无'}", ""]
    samples = []
    for d in chapter_dirs[:3]:
        script = load(d / "script.json") or {}
        lines = [l["text"] for s in script.get("shots", [])[:3] for l in s.get("lines", [])][:4]
        if lines:
            samples.append(f"- {d.name}：" + " / ".join(lines))
    rows += ["## 改编样例（前 3 章开头）", ""] + (samples or ["- 无"]) + [""]
    # 运营组（video-studio-ops-kit）在小说线把物料写到 ops_dir=output/publish，与成片同级目录下的 publish/
    fixes = [("立项", plan), ("视觉圣经", load(Path("meta/visual_bible.json")) or {})]
    fixes += [(f"第 {d.name} 章分镜", load(d / "script.json") or {}) for d in chapter_dirs]
    fixes.append(("运营物料", load(final.parent / "publish" / "publish_kit.json") or {}))
    return rows + ops_section([final.parent / "publish"]) + fixes_section(fixes)


def collect_series(plan: dict) -> list[str]:
    rows = [f"# 制片验收材料：《{plan.get('series_title', '')}》", "",
            f"- 受众：{plan.get('audience', '')}；平台 {'/'.join(plan.get('platforms', []))}",
            f"- KPI：{json.dumps(plan.get('kpi', {}), ensure_ascii=False)}", "",
            "## 分期", "", "| 期 | 选题 | 标题 | 台词 | 时长 | 关键词卡 | 语气词表情 | 核查改动 |", "|---|---|---|---|---|---|---|---|"]
    missing, notes = [], []
    for ep in plan.get("episodes", []):
        d = Path("episodes") / ep["episode_id"]
        script = load(d / "script.json") or {}
        video = d / "episode.mp4"
        if not video.exists():
            missing.append(ep["episode_id"])
        lines = script.get("lines", [])
        ev = events_of(d / "audio")
        fixes = script.get("fact_notes") or []
        rows.append(f"| {ep['episode_id']} | {ep['topic']} | {script.get('title', '—')} | {len(lines)} | "
                    f"{mmss(duration(video)) if video.exists() else '未生成'} | {sum(1 for l in lines if l.get('card'))} | "
                    f"{sum(ev.values())} | {len(fixes or [])} |")
        facts = load(d / "facts.json") or {}
        if facts.get("uncertain"):
            notes.append(f"- {ep['episode_id']} 存疑：{'；'.join(map(str, facts['uncertain'][:3]))}")
    rows += ["", f"- 缺成片的期：{'、'.join(missing) or '无'}", "", "## 研究员标注的存疑点", ""] + (notes or ["- 无"]) + [""]
    fixes = [("策划", plan), ("角色设定", load(Path("assets/cast/cast.json")) or {})]
    for ep in plan.get("episodes", []):
        d = Path("episodes") / ep["episode_id"]
        fixes += [(f"{ep['episode_id']} 脚本", load(d / "script.json") or {}),
                  (f"{ep['episode_id']} 运营物料", load(d / "publish" / "publish_kit.json") or {})]
    return rows + ops_section([Path("episodes") / ep["episode_id"] / "publish" for ep in plan.get("episodes", [])]) \
        + fixes_section(fixes)


REQUIRED = ("verdict", "scores", "issues", "next_actions")


def render(review_path: Path, out: Path) -> int:
    raw = review_path.read_text(encoding="utf-8") if review_path.exists() else ""
    text = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", raw.strip())
    try:
        review = json.loads(text[text.find("{"): text.rfind("}") + 1])
        missing = [k for k in REQUIRED if k not in review]
        if missing:
            raise ValueError(f"缺少字段 {missing}")
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"<script_out>制片验收意见无效：{exc}</script_out>")
        return 1
    verdict = {"pass": "通过", "revise": "需返工", "reject": "不通过"}.get(review["verdict"], review["verdict"])
    rows = [f"# 总制片人验收意见：{verdict}", "", review.get("summary", ""), "", "## 评分", ""]
    rows += [f"- {k}：{v}" for k, v in review["scores"].items()]
    issues = [f"- [{i.get('owner', '')}] {i.get('issue', i)}" if isinstance(i, dict) else f"- {i}"
              for i in review["issues"]]
    rows += ["", "## 问题", ""] + (issues or ["- 无"])
    rows += ["", "## 下一步", ""] + [f"- [{a.get('owner', '')}] {a.get('action', a)}" if isinstance(a, dict) else f"- {a}"
                                    for a in review["next_actions"]]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"<WF_VAR>producer_verdict:{review['verdict']}</WF_VAR>")
    print(f"<script_out>总制片人验收：{verdict}，问题 {len(review['issues'])} 条 → {out}</script_out>")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--kind", required=True, choices=["novel", "series"])
    c.add_argument("--plan", required=True)
    c.add_argument("--out", default="cache/producer/report.md")
    r = sub.add_parser("render")
    r.add_argument("--review", required=True)
    r.add_argument("--out", default="output/producer_review.md")
    args = ap.parse_args()

    if args.cmd == "render":
        return render(Path(args.review), Path(args.out))
    plan = load(Path(args.plan))
    if not plan:
        print(f"<script_out>找不到制片计划 {args.plan}</script_out>")
        return 1
    rows = collect_novel(plan) if args.kind == "novel" else collect_series(plan)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"<script_out>验收材料已汇总 → {out}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
