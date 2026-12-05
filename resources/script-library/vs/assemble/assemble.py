#!/usr/bin/env python3
"""Join per-chapter episodes into one long video.

Also writes:
  {out}.srt          merged subtitles with shifted timestamps
  {out}.chapters.txt "00:00 第一章 …" lines for YouTube / Bilibili chapter markers
Optional BGM_FILE is looped under the narration at low volume.

Usage:
  python assemble.py --ids '["0001","0002"]' --pattern video/{id}/episode.mp4 --out output/long.mp4
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


FF = env("FFMPEG_BIN", "ffmpeg")


def ffprobe() -> str:
    sib = Path(FF).with_name(Path(FF).name.replace("ffmpeg", "ffprobe"))
    return str(sib) if sib.parent != Path(".") and sib.exists() else (shutil.which("ffprobe") or "ffprobe")


def duration(path: Path) -> float:
    out = subprocess.run([ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-800:])


def parse_srt(text: str):
    for block in re.split(r"\n\s*\n", text.strip()):
        rows = block.strip().splitlines()
        if len(rows) >= 3 and "-->" in rows[1]:
            a, b = [to_sec(x.strip()) for x in rows[1].split("-->")]
            yield a, b, "\n".join(rows[2:])


def to_sec(ts: str) -> float:
    h, m, rest = ts.replace(".", ",").split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def clock(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", required=True, help="JSON list of chapter/episode ids")
    ap.add_argument("--pattern", default="video/{id}/episode.mp4")
    ap.add_argument("--script-pattern", default="video/{id}/script.json")
    ap.add_argument("--out", default="output/long.mp4")
    ap.add_argument("--bgm-volume", type=float, default=0.10)
    args = ap.parse_args()

    try:
        ids = json.loads(args.ids)
    except json.JSONDecodeError:
        ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    files = [(i, Path(args.pattern.replace("{id}", str(i)))) for i in ids]
    missing = [str(p) for _, p in files if not p.exists()]
    if missing:
        print(f"<script_out>缺少 {len(missing)} 个分集成片，例如 {missing[0]}；请先跑完对应章节</script_out>")
        return 1

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    listing = out.with_suffix(".concat.txt")
    listing.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for _, p in files), encoding="utf-8")
    try:
        joined = out.with_suffix(".joined.mp4")
        run([FF, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-c", "copy", str(joined)])
        bgm = env("BGM_FILE")
        if bgm and Path(bgm).is_file():
            run([FF, "-y", "-loglevel", "error", "-i", str(joined), "-stream_loop", "-1", "-i", bgm,
                 "-filter_complex",
                 f"[1:a]volume={args.bgm_volume},aresample=44100[b];[0:a][b]amix=inputs=2:duration=first:normalize=0[a]",
                 "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                 "-movflags", "+faststart", str(out)])
            joined.unlink()
        else:
            run([FF, "-y", "-loglevel", "error", "-i", str(joined), "-c", "copy", "-movflags", "+faststart", str(out)])
            joined.unlink()
    except Exception as exc:
        print(f"<script_out>合成失败：{str(exc)[:300]}</script_out>")
        return 1

    offset, cues, marks = 0.0, [], []
    for i, path in files:
        title = str(i)
        sp = Path(args.script_pattern.replace("{id}", str(i)))
        if sp.exists():
            title = json.loads(sp.read_text(encoding="utf-8")).get("title") or title
        marks.append(f"{clock(offset)} {title}")
        srt = path.with_suffix(".srt")
        if srt.exists():
            cues += [(a + offset, b + offset, t) for a, b, t in parse_srt(srt.read_text(encoding="utf-8"))]
        offset += duration(path)
    out.with_suffix(".srt").write_text(
        "".join(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{t}\n\n" for n, (a, b, t) in enumerate(cues, 1)), encoding="utf-8")
    out.with_suffix(".chapters.txt").write_text("\n".join(marks) + "\n", encoding="utf-8")
    listing.unlink(missing_ok=True)

    print(f"<WF_VAR>final_video:{out.as_posix()}</WF_VAR>")
    print(f"<script_out>长视频合成完成：{len(files)} 集，共 {offset / 60:.1f} 分钟 → {out}（含字幕与章节时间轴）</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
