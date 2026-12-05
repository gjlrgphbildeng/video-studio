#!/usr/bin/env python3
"""Prepare what the marketing strategist needs to see, without the whole film.

  --kind novel    final long video (output/novel_long.mp4 + .srt + .chapters.txt) and plan/brief.json
  --kind episode  one explainer episode (episodes/{id}/episode.mp4 + script.json + .srt)

Writes:
  {out-dir}/digest.md   title, duration, chapter marks, timestamped subtitles (capped)
  {out-dir}/source.json video path, duration, kind, title -> read by ops_package

Usage:
  python ops_digest.py --kind novel --video output/novel_long.mp4 --out-dir cache/ops/novel
  python ops_digest.py --kind episode --id e001 --out-dir episodes/e001/publish
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path


def duration(path: Path) -> float:
    out = subprocess.run([shutil.which("ffprobe") or "ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def clock(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


def srt_lines(path: Path, limit: int) -> list[str]:
    if not path.exists():
        return []
    rows, size = [], 0
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8").strip()):
        parts = block.strip().splitlines()
        if len(parts) >= 3 and "-->" in parts[1]:
            h, m, rest = parts[1].split("-->")[0].strip().replace(".", ",").split(":")
            sec = int(h) * 3600 + int(m) * 60 + int(rest.split(",")[0])
            row = f"[{clock(sec)}] {' '.join(parts[2:])}"
            size += len(row)
            if size > limit:
                rows.append("……（字幕过长，已截断）")
                break
            rows.append(row)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", required=True, choices=["novel", "episode"])
    ap.add_argument("--video", default="")
    ap.add_argument("--id", default="")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--max-chars", type=int, default=24000)
    args = ap.parse_args()

    if args.kind == "novel":
        video = Path(args.video or "output/novel_long.mp4")
        plan = load(Path("plan/brief.json")) or {}
        title = plan.get("project_title") or "小说视频"
        intro = [f"- 一句话卖点：{plan.get('logline', '')}", f"- 受众：{plan.get('audience', '')}"]
        chapters = video.with_suffix(".chapters.txt")
        marks = chapters.read_text(encoding="utf-8").strip().splitlines() if chapters.exists() else []
        shots = sorted(Path("video").glob("*/images/s*.png")) if Path("video").is_dir() else []
        cover_source = shots[len(shots) // 3].as_posix() if shots else ""
    else:
        d = Path("episodes") / args.id
        video = Path(args.video or d / "episode.mp4")
        script = load(d / "script.json") or {}
        series = load(Path("plan/series.json")) or {}
        title = script.get("title") or args.id
        intro = [f"- 节目：{series.get('series_title', '老教授和鹦鹉')}", f"- 本期要点：{'；'.join(script.get('summary_points', []))}",
                 f"- 受众：{series.get('audience', '')}"]
        marks = []
        cover_source = (d / "cover.png").as_posix() if (d / "cover.png").exists() else ""
    if not video.exists():
        print(f"<script_out>找不到成片 {video}，请先完成视频生产</script_out>")
        return 1
    dur = duration(video)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = [f"# {title}", "", f"- 时长：{clock(dur)}（{dur:.0f} 秒）", *intro, ""]
    if marks:
        rows += ["## 章节时间轴", "", *marks, ""]
    rows += ["## 字幕（带时间戳）", "", *srt_lines(video.with_suffix(".srt"), args.max_chars)]
    (out / "digest.md").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (out / "source.json").write_text(json.dumps({"kind": args.kind, "title": title, "video": video.as_posix(),
                                                 "duration": round(dur, 2), "id": args.id,
                                                 "cover_source": cover_source}, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    print(f"<script_out>运营素材摘要：《{title}》{clock(dur)} → {out / 'digest.md'}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
