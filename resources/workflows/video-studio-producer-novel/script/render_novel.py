#!/usr/bin/env python3
"""Render one chapter of a novel into an episode video.

Per shot: still image with a slow camera move (or the generated clip if
clips/{shot}.mp4 exists) + narration/dialogue audio + burned-in subtitles.
A title card opens the episode. Shots are cached in render/ keyed by a hash of
their inputs, so re-running after fixing one shot only re-renders that shot.

Outputs: {out}.mp4 and {out}.srt (same stem)

Usage:
  python render_novel.py --script video/0001/script.json --audio-dir video/0001/audio \
      --images-dir video/0001/images --clips-dir video/0001/clips --out video/0001/episode.mp4
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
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


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(float(env(name, str(default))))
    except ValueError:
        return default


W, H, FPS = env_int("VIDEO_WIDTH", 1920), env_int("VIDEO_HEIGHT", 1080), env_int("VIDEO_FPS", 25)
FF = env("FFMPEG_BIN", "ffmpeg")
LEAD, GAP, TAIL = 0.25, 0.18, 0.45
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
       "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
]


def font(size: int) -> ImageFont.FreeTypeFont:
    for cand in [env("FONT_FILE")] + FONT_CANDIDATES:
        if cand and Path(cand).is_file():
            return ImageFont.truetype(cand, size)
    return ImageFont.load_default(size)


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 失败：{proc.stderr[-800:]}")


# Chinese line-breaking rules: closing punctuation never starts a row (it hangs
# past the margin instead), opening quotes/brackets never end one.
NO_LINE_START = set("，。、；：？！…—）》」』】〉”’,.;:?!)]}%")
NO_LINE_END = set("（《「『【〈“‘([{")


def _greedy(draw: ImageDraw.ImageDraw, text: str, fnt, width: float) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if cur and ch not in NO_LINE_START and draw.textlength(cur + ch, font=fnt) > width:
            carry = ""
            while cur and cur[-1] in NO_LINE_END:
                carry, cur = cur[-1] + carry, cur[:-1]
            if cur:
                lines.append(cur)
            cur = carry + ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, max_w: int) -> list[str]:
    """Wrap a subtitle into as few rows as fit max_w, with the rows balanced in
    length (no short widow row) and the punctuation rules above."""
    lines = _greedy(draw, text, fnt, max_w)
    if len(lines) < 2:
        return lines
    step = max(4.0, draw.textlength("字", font=fnt) / 2)
    width = draw.textlength(text, font=fnt) / len(lines)
    while width < max_w:
        trial = _greedy(draw, text, fnt, width)
        if len(trial) <= len(lines):
            return trial
        width += step
    return lines


def subtitle_png(text: str, path: Path, color=(255, 255, 255)) -> None:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    size = max(20, int(H * 0.052))
    fnt = font(size)
    rows = wrap(d, text, fnt, int(W * 0.86))
    y = int(H * 0.93) - len(rows) * int(size * 1.3)
    for row in rows:
        tw = d.textlength(row, font=fnt)
        d.text(((W - tw) / 2, y), row, font=fnt, fill=color,
               stroke_width=max(2, size // 12), stroke_fill=(0, 0, 0))
        y += int(size * 1.3)
    img.save(path)


def title_card(title: str, bg: Path | None, path: Path) -> None:
    if bg and bg.exists():
        img = Image.open(bg).convert("RGB").resize((W, H)).filter(ImageFilter.GaussianBlur(12))
        img = Image.blend(img, Image.new("RGB", (W, H), (0, 0, 0)), 0.55)
    else:
        img = Image.new("RGB", (W, H), (18, 18, 24))
    d = ImageDraw.Draw(img)
    fnt = font(int(H * 0.085))
    rows = wrap(d, title, fnt, int(W * 0.8))
    y = H / 2 - len(rows) * H * 0.06
    for row in rows:
        tw = d.textlength(row, font=fnt)
        d.text(((W - tw) / 2, y), row, font=fnt, fill=(245, 235, 210))
        y += H * 0.12
    img.save(path)


def beat_punch_enabled() -> bool:
    return os.environ.get("VS_BEAT_PUNCH", "").strip().lower() in ("1", "true", "yes", "on")


def zoompan(camera: str, frames: int, beats: list[float] | None = None) -> str:
    """Slow camera move. With VS_BEAT_PUNCH on, stressed syllables from voice_cues add a
    quick punch-in (gaussian bump); it is off by default because on a still image the
    sudden zoom pulses read as the picture jumping."""
    n = max(frames, 1)
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    z, x, y = {
        "push_in": (f"1+0.14*on/{n}", cx, cy),
        "pull_out": (f"1.14-0.14*on/{n}", cx, cy),
        "pan_right": ("1.12", f"(iw-iw/zoom)*on/{n}", cy),
        "pan_left": ("1.12", f"(iw-iw/zoom)*(1-on/{n})", cy),
        "static": ("1.04", cx, cy),
        "hold": (f"1+0.05*on/{n}", cx, cy),  # continues a clip's last frame (zoom starts at 1)
    }.get(camera, (f"1+0.1*on/{n}", cx, cy))
    width = max(2.0, 0.18 * FPS)
    for t in (beats or [])[:6] if beat_punch_enabled() else []:
        f = int((t + LEAD) * FPS)
        z += f"+0.03*exp(-pow((on-{f})/{width:.1f},2))"
    return (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
            f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={W}x{H}:fps={FPS}")


def clip_seconds(path: Path) -> float:
    probe = Path(FF).with_name(Path(FF).name.replace("ffmpeg", "ffprobe"))
    exe = str(probe) if probe.parent != Path(".") and probe.exists() else (shutil.which("ffprobe") or "ffprobe")
    out = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True)
    try:
        return max(0.1, float(out.stdout.strip()))
    except ValueError:
        raise RuntimeError(f"读不出视频片段时长：{path}")


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def render_shot(shot: dict, timings: dict, image: Path, clip: Path, work: Path) -> tuple[Path, float, list]:
    keys = [f"{shot['id']}_{i:02d}" for i in range(len(shot["lines"]))]
    missing = [k for k in keys if k not in timings]
    if missing:
        raise RuntimeError(f"镜头 {shot['id']} 缺少配音 {missing[0]}，请先运行配音节点")
    durs = [timings[k]["duration"] for k in keys]
    total = LEAD + sum(d + GAP for d in durs) + TAIL
    cues, t = [], LEAD
    for line, d in zip(shot["lines"], durs):
        cues.append((t, t + d, line))
        t += d + GAP

    visual = clip if clip.exists() else image
    if not visual.exists():
        raise RuntimeError(f"镜头 {shot['id']} 缺少图片 {image}")
    sig = hashlib.md5(json.dumps([shot, durs, visual.name, visual.stat().st_mtime, W, H, FPS],
                                 ensure_ascii=False).encode()).hexdigest()[:12]
    out = work / f"{shot['id']}_{sig}.mp4"
    if out.exists():
        return out, total, cues

    cmd = [FF, "-y", "-loglevel", "error"]
    fit = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1"
    if visual.suffix == ".mp4":
        # A generated clip plays once (never looped: a repeated action looks broken). If the
        # shot is longer than the clip, its last frame continues as a still with a slow push-in.
        use = min(clip_seconds(visual), total)
        rest = total - use
        cmd += ["-i", str(visual)]
        if rest > 0.05:
            last = work / f"{shot['id']}_{sig}_last.png"
            # -update 1 without -frames:v keeps overwriting the image, so it ends as the
            # clip's true last frame (seeking 0.25 s back and taking one frame would rewind).
            run([FF, "-y", "-loglevel", "error", "-sseof", "-0.5", "-i", str(visual),
                 "-update", "1", str(last)])
            cmd += ["-framerate", str(FPS), "-i", str(last)]
            vf = (f"[0:v]{fit},trim=duration={use:.3f},setpts=PTS-STARTPTS[vc];"
                  f"[1:v]{zoompan('hold', int(rest * FPS) + 2)},setsar=1[vh];[vc][vh]concat=n=2:v=1:a=0[v0]")
        else:
            vf = f"[0:v]{fit}[v0]"
    else:
        cmd += ["-framerate", str(FPS), "-i", str(visual)]
        vf = f"[0:v]{zoompan(shot.get('camera', 'push_in'), int(total * FPS) + 2, shot.get('voice_beats'))},setsar=1[v0]"
    nv = cmd.count("-i")
    for k in keys:
        cmd += ["-i", timings[k]["file"]]
    subs = []
    for i, (_, _, line) in enumerate(cues):
        png = work / f"{shot['id']}_sub{i:02d}.png"
        color = (255, 255, 255) if line["speaker"] == "narrator" else (255, 232, 150)
        subtitle_png(line["text"], png, color)
        subs.append(png)
        cmd += ["-i", str(png)]

    n = len(keys)
    parts = [vf]
    prev = "v0"
    for i, (start, end, _) in enumerate(cues):
        idx = nv + n + i
        parts.append(f"[{prev}][{idx}:v]overlay=0:0:enable='between(t,{start:.3f},{end:.3f})'[v{i + 1}]")
        prev = f"v{i + 1}"
    for i in range(n):
        parts.append(f"[{nv + i}:a]aresample=44100,aformat=channel_layouts=stereo,apad=pad_dur={GAP}[a{i}]")
    parts.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1,"
                 f"adelay={int(LEAD * 1000)}|{int(LEAD * 1000)},apad[aout]")
    cmd += ["-filter_complex", ";".join(parts), "-map", f"[{prev}]", "-map", "[aout]",
            "-t", f"{total:.3f}", *ENC, str(out)]
    run(cmd)
    for png in subs:
        png.unlink(missing_ok=True)
    return out, total, cues


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--audio-dir", required=True)
    ap.add_argument("--images-dir", required=True)
    ap.add_argument("--clips-dir", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title-seconds", type=float, default=2.5)
    args = ap.parse_args()

    if not shutil.which(FF) and not Path(FF).exists():
        print(f"<script_out>找不到 ffmpeg（{FF}），请安装或在插件设置中填写 FFMPEG_BIN</script_out>")
        return 1
    script = json.loads(Path(args.script).read_text(encoding="utf-8"))
    timings = json.loads((Path(args.audio_dir) / "timings.json").read_text(encoding="utf-8"))
    out = Path(args.out)
    work = out.parent / "render"
    work.mkdir(parents=True, exist_ok=True)
    clips = Path(args.clips_dir) if args.clips_dir else Path("__none__")

    try:
        pieces, srt, clock = [], [], 0.0
        if script.get("title") and args.title_seconds > 0:
            card_png = work / "title.png"
            first = Path(args.images_dir) / f"{script['shots'][0]['id']}.png"
            title_card(script["title"], first, card_png)
            card = work / "title.mp4"
            run([FF, "-y", "-loglevel", "error", "-loop", "1", "-framerate", str(FPS), "-i", str(card_png),
                 "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", f"{args.title_seconds}",
                 "-vf", f"scale={W}:{H},setsar=1,fade=t=in:st=0:d=0.5", *ENC, str(card)])
            pieces.append(card)
            clock += args.title_seconds
        for shot in script["shots"]:
            path, dur, cues = render_shot(
                shot, timings, Path(args.images_dir) / f"{shot['id']}.png", clips / f"{shot['id']}.mp4", work)
            pieces.append(path)
            for start, end, line in cues:
                srt.append((clock + start, clock + end, line["text"]))
            clock += dur
        listing = work / "concat.txt"
        listing.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in pieces), encoding="utf-8")
        tmp = out.with_suffix(".part.mp4")
        run([FF, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-c", "copy", "-movflags", "+faststart", str(tmp)])
        tmp.replace(out)
        out.with_suffix(".srt").write_text(
            "".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{t}\n\n" for i, (a, b, t) in enumerate(srt, 1)),
            encoding="utf-8")
    except Exception as exc:
        print(f"<script_out>渲染失败：{str(exc)[:300]}</script_out>")
        print(str(exc), file=sys.stderr)
        return 1

    print(f"<WF_VAR>episode_file:{out.as_posix()}</WF_VAR>")
    print(f"<script_out>本章成片 {clock / 60:.1f} 分钟，{len(script['shots'])} 个镜头 → {out}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
