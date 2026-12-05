#!/usr/bin/env python3
"""Render an 'Old Professor & Parrot' explainer episode.

Stage: bg.png + professor.png (left) + parrot.png on a stand (right).
For every line the speaking character bobs while its audio plays; the other
character stays still. Keyword cards ("card") appear on the blackboard and stay
until the next card. Opens with a title card, ends with a "划重点" recap card.
Lines are cached in render/ by an input hash, so fixing one line is cheap.

Outputs: {out}.mp4, {out}.srt and cover.png next to it.

Usage:
  python render_parrot.py --script episodes/e001/script.json --cast-dir assets/cast \
      --audio-dir episodes/e001/audio --out episodes/e001/episode.mp4
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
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

from PIL import Image, ImageDraw, ImageFont


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(float(env(name, str(default))))
    except ValueError:
        return default


W, H, FPS = env_int("VIDEO_WIDTH", 1920), env_int("VIDEO_HEIGHT", 1080), env_int("VIDEO_FPS", 25)
FF = env("FFMPEG_BIN", "ffmpeg")
GAP = 0.22
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
       "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]
PORTRAIT = H > W
LAYOUT_VERSION = 3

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


def wrap(draw, text: str, fnt, max_w: int) -> list[str]:
    rows, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=fnt) > max_w and cur:
            rows.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        rows.append(cur)
    return rows


def fit(img: Image.Image, height: int) -> Image.Image:
    return img.resize((max(1, int(img.width * height / img.height)), height), Image.LANCZOS)


class Stage:
    def __init__(self, cast_dir: Path, cast: dict):
        self.cast = cast
        bg = Image.open(cast_dir / "bg.png").convert("RGBA")
        scale = max(W / bg.width, H / bg.height)
        bg = bg.resize((int(bg.width * scale) + 1, int(bg.height * scale) + 1), Image.LANCZOS)
        self.bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
        prof_h = int(H * (0.46 if PORTRAIT else 0.76))
        parrot_h = int(H * (0.26 if PORTRAIT else 0.42))
        self.prof = fit(Image.open(cast_dir / "professor.png").convert("RGBA"), prof_h)
        self.parrot = fit(Image.open(cast_dir / "parrot.png").convert("RGBA"), parrot_h)
        self.prof_xy = (int(W * (0.02 if PORTRAIT else 0.03)), H - self.prof.height + int(H * 0.02))
        perch_y = int(H * (0.70 if PORTRAIT else 0.64))
        self.parrot_xy = (int(W * (0.95 if PORTRAIT else 0.86)) - self.parrot.width, perch_y - self.parrot.height)
        self.board = (int(W * 0.25), int(H * 0.08), int(W * 0.75), int(H * 0.46)) if not PORTRAIT else \
            (int(W * 0.08), int(H * 0.08), int(W * 0.92), int(H * 0.36))
        self.sig = hashlib.md5(json.dumps(
            [LAYOUT_VERSION, cast, [(cast_dir / n).stat().st_mtime for n in ("bg.png", "professor.png", "parrot.png")]],
            ensure_ascii=False).encode()).hexdigest()[:8]
        self.names = {"professor": cast.get("professor", {}).get("name", "老教授"),
                      "parrot": cast.get("parrot", {}).get("name", "鹦鹉")}
        # Optional expression sheets for voice-driven micro-expressions.
        # Expression sheets: full grid m0-5/e0-4/b0-2 (built-in) or at least the minimal m0-2/e0-1/b0-1.
        self.expr: dict[str, dict[tuple[int, int, int], Path]] = {}
        self.heights = {"professor": prof_h, "parrot": parrot_h}
        for who in ("professor", "parrot"):
            files = {}
            for f in (cast_dir / "expressions").glob(f"{who}_m*_e*_b*.png"):
                m = re.fullmatch(rf"{who}_m(\d)_e(\d)_b(\d)", f.stem)
                if m:
                    files[tuple(int(x) for x in m.groups())] = f
            if all((mm, ee, bb) in files for mm in range(3) for ee in range(2) for bb in range(2)):
                self.expr[who] = files
        self._pose_cache: dict[tuple, Image.Image] = {}
        self.sig += "".join(f"{w}{len(v)}" for w, v in sorted(self.expr.items()))
        self.nod_px = max(2, int(H * 0.012))
        self.shake_px = max(2, int(W * 0.006))

    # nearest available state when a user sheet lacks the extended poses
    FALLBACK = {"mouth": {3: 1, 4: 0, 5: 1}, "eyes": {2: 0, 3: 1, 4: 0}, "brow": {2: 0}}

    def pose(self, who: str, mouth: int, eyes: int, brow: int, head: int = 0) -> tuple[Image.Image, int, int]:
        """Return (sprite, dx, dy) for a pose; head: 1 nod, 2/3 tilt, 4/5 shake, 6 lean back, 7 lower."""
        key = (who, mouth, eyes, brow, head)
        if key not in self._pose_cache:
            files = self.expr.get(who)
            if files:
                m, e, b = mouth, eyes, brow
                if (m, e, b) not in files:
                    m = self.FALLBACK["mouth"].get(m, m)
                if (m, e, b) not in files:
                    e = self.FALLBACK["eyes"].get(e, e)
                if (m, e, b) not in files:
                    b = self.FALLBACK["brow"].get(b, b)
                state = (m, e, b) if (m, e, b) in files else (min(m, 2), min(e, 1), min(b, 1))
                img = fit(Image.open(files[state]).convert("RGBA"), self.heights[who])
            else:
                img = self.sprite(who)[0]
            dx = dy = 0
            if head in (2, 3):
                w0, h0 = img.size
                img = img.rotate(4 if head == 2 else -4, resample=Image.BICUBIC, expand=True,
                                 center=(w0 / 2, h0 * 0.9))
                dx, dy = -(img.width - w0) // 2, -(img.height - h0)
            dy += {1: self.nod_px, 6: -self.nod_px, 7: 2 * self.nod_px}.get(head, 0)
            dx += {4: -self.shake_px, 5: self.shake_px}.get(head, 0)
            self._pose_cache[key] = (img, dx, dy)
        return self._pose_cache[key]

    def sprite(self, who: str) -> tuple[Image.Image, tuple[int, int]]:
        return (self.prof, self.prof_xy) if who == "professor" else (self.parrot, self.parrot_xy)

    def base(self, hide, card: str, subtitle: str, speaker: str | None,
             board_fn=None) -> Image.Image:
        hidden = {hide} if isinstance(hide, str) else set(hide or ())
        img = self.bg.copy()
        d = ImageDraw.Draw(img)
        if board_fn:
            board_fn(d)
        # parrot stand
        px, py = self.parrot_xy
        cx = px + self.parrot.width // 2
        stand_top = py + int(self.parrot.height * 0.82)
        d.rectangle([cx - int(W * 0.006), stand_top, cx + int(W * 0.006), int(H * 0.97)], fill=(96, 62, 36))
        d.ellipse([cx - int(W * 0.05), int(H * 0.95), cx + int(W * 0.05), int(H * 0.99)], fill=(80, 52, 30))
        if card:
            self.draw_card(d, card)
        for who in ("professor", "parrot"):
            if who not in hidden:
                spr, xy = self.sprite(who)
                img.alpha_composite(spr, xy)
        if subtitle:
            self.draw_subtitle(img, subtitle, speaker)
        return img

    def draw_card(self, d: ImageDraw.ImageDraw, card: str, size_hint: float = 0.11) -> None:
        x0, y0, x1, y1 = self.board
        d.rounded_rectangle([x0 + 10, y0 + 10, x1 - 10, y1 - 10], radius=18, fill=(34, 62, 50, 255))
        size = int(min(H * size_hint, (x1 - x0) * 0.85 / max(len(card), 1) * 1.05))
        fnt = font(max(24, size))
        rows = wrap(d, card, fnt, int((x1 - x0) * 0.86))
        line_h = int(fnt.size * 1.25)
        y = (y0 + y1) / 2 - len(rows) * line_h / 2
        for row in rows:
            tw = d.textlength(row, font=fnt)
            d.text(((x0 + x1 - tw) / 2, y), row, font=fnt, fill=(244, 244, 232))
            y += line_h

    def draw_subtitle(self, img: Image.Image, text: str, speaker: str | None) -> None:
        d = ImageDraw.Draw(img)
        size = max(20, int(min(W, H) * 0.05))
        fnt = font(size)
        name = self.names.get(speaker or "", "")
        rows = wrap(d, text, fnt, int(W * 0.84))
        y = int(H * 0.94) - len(rows) * int(size * 1.3)
        color = (255, 255, 255) if speaker == "professor" else (190, 255, 170)
        if name:
            tag = font(int(size * 0.62))
            left = (W - d.textlength(rows[0], font=fnt)) / 2 if rows else W * 0.08
            d.text((left, y - size * 0.95), name, font=tag, fill=color,
                   stroke_width=max(2, size // 16), stroke_fill=(0, 0, 0))
        for row in rows:
            tw = d.textlength(row, font=fnt)
            d.text(((W - tw) / 2, y), row, font=fnt, fill=color,
                   stroke_width=max(2, size // 12), stroke_fill=(0, 0, 0))
            y += int(size * 1.3)

    def big_card(self, title: str, subtitle: str, bullets: list[str] | None = None) -> Image.Image:
        return self.base(None, "", "", None, board_fn=lambda d: self._big_board(d, title, subtitle, bullets))

    def _big_board(self, d: ImageDraw.ImageDraw, title: str, subtitle: str, bullets: list[str] | None) -> None:
        x0, y0, x1, y1 = self.board
        d.rounded_rectangle([x0 + 10, y0 + 10, x1 - 10, y1 - 10], radius=18, fill=(34, 62, 50, 255))
        tf = font(int(H * 0.07))
        rows = wrap(d, title, tf, int((x1 - x0) * 0.86))
        y = y0 + (y1 - y0) * 0.12
        for row in rows:
            tw = d.textlength(row, font=tf)
            d.text(((x0 + x1 - tw) / 2, y), row, font=tf, fill=(255, 236, 160))
            y += tf.size * 1.25
        sf = font(int(H * 0.042))
        for row in ([subtitle] if subtitle else []) + [f"· {b}" for b in (bullets or [])]:
            for r in wrap(d, row, sf, int((x1 - x0) * 0.84)):
                if y + sf.size > y1 - 20:
                    break
                tw = d.textlength(r, font=sf) if not bullets else 0
                x = (x0 + x1 - tw) / 2 if not bullets else x0 + (x1 - x0) * 0.08
                d.text((x, y), r, font=sf, fill=(240, 240, 228))
                y += sf.size * 1.4


def still_clip(img: Image.Image, seconds: float, path: Path) -> None:
    png = path.with_suffix(".png")
    img.convert("RGB").save(png)
    run([FF, "-y", "-loglevel", "error", "-loop", "1", "-framerate", str(FPS), "-i", str(png),
         "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", f"{seconds:.2f}",
         "-vf", "setsar=1,fade=t=in:st=0:d=0.4", *ENC, str(path)])


def expressive_clip(stage: Stage, line: dict, card: str, audio: Path, dur: float, cue: dict, out: Path) -> None:
    """Compose frames from the voice cue timeline (per-frame mouth/eyes/brow/head for the speaker
    and the listener, built by voice_cues from rhythm + interjection micro-expressions).
    Identical consecutive poses are merged into one still segment."""
    who = line["speaker"]
    other = "parrot" if who == "professor" else "professor"
    total = dur + GAP
    frames = int(math.ceil(total * FPS))
    scale = cue.get("fps", FPS) / FPS
    chans = ["mouth", "eyes", "brow", "head", "l_mouth", "l_eyes", "l_brow", "l_head"]

    def at(ch: str, f: int) -> int:
        seq = cue.get(ch, "")
        return int(seq[f]) if f < len(seq) else 0

    states = [tuple(at(c, int(f * scale)) for c in chans) for f in range(frames)]
    # subtitles must stay on top of the characters: draw them on a separate layer
    bg_only = stage.base(("professor", "parrot"), card, "", who)
    subs = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    stage.draw_subtitle(subs, line["text"], who)
    stem = out.with_suffix("")
    cache: dict[tuple, Path] = {}

    def frame_png(state: tuple) -> Path:
        if state not in cache:
            sm, se, sb, sh, lm, le, lb, lh = state
            img = bg_only.copy()
            for name, pose in ((other, stage.pose(other, lm, le, lb, lh)), (who, stage.pose(who, sm, se, sb, sh))):
                sprite, dx, dy = pose
                x, y = stage.sprite(name)[1]
                img.alpha_composite(sprite, (x + dx, y + dy))
            img.alpha_composite(subs)
            path = Path(f"{stem}_p{len(cache):03d}.png")
            img.convert("RGB").save(path)
            cache[state] = path
        return cache[state]

    segments: list[list] = []
    for st in states:
        if segments and segments[-1][0] == st:
            segments[-1][1] += 1
        else:
            segments.append([st, 1])
    listing = Path(f"{stem}_poses.txt")
    rows = [f"file '{frame_png(st).resolve().as_posix()}'\nduration {n / FPS:.4f}\n" for st, n in segments]
    rows.append(f"file '{frame_png(segments[-1][0]).resolve().as_posix()}'\n")
    listing.write_text("".join(rows), encoding="utf-8")
    run([FF, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(audio),
         "-filter_complex", f"[0:v]fps={FPS},setsar=1[v];[1:a]aresample=44100,aformat=channel_layouts=stereo,apad[a]",
         "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}", *ENC, str(out)])
    listing.unlink(missing_ok=True)
    for path in cache.values():
        path.unlink(missing_ok=True)


def line_clip(stage: Stage, line: dict, card: str, audio: Path, dur: float, work: Path,
              cue: dict | None = None) -> Path:
    who = line["speaker"]
    total = dur + GAP
    sig = hashlib.md5(json.dumps([stage.sig, line, card, dur, W, H, FPS, str(audio), cue],
                                 ensure_ascii=False).encode()).hexdigest()[:12]
    out = work / f"{line['id']}_{sig}.mp4"
    if out.exists():
        return out
    if cue and who in stage.expr:
        expressive_clip(stage, line, card, audio, dur, cue, out)
        return out
    base = stage.base(who, card, line["text"], who)
    base_png = work / f"{line['id']}_base.png"
    base.convert("RGB").save(base_png)
    spr, (x, y) = stage.sprite(who)
    spr_png = work / f"{who}_sprite.png"
    if not spr_png.exists():
        spr.save(spr_png)
    speed, amp = (11, H * 0.018) if who == "parrot" else (7, H * 0.010)
    vf = (f"[0:v][1:v]overlay=x={x}:y='{y}-abs(sin(t*{speed}))*{amp:.1f}*lt(t,{dur:.3f})':eval=frame,"
          f"setsar=1[v];[2:a]aresample=44100,aformat=channel_layouts=stereo,apad[a]")
    run([FF, "-y", "-loglevel", "error",
         "-loop", "1", "-framerate", str(FPS), "-i", str(base_png),
         "-loop", "1", "-framerate", str(FPS), "-i", str(spr_png),
         "-i", str(audio),
         "-filter_complex", vf, "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}", *ENC, str(out)])
    base_png.unlink(missing_ok=True)
    return out


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--cast-dir", default="assets/cast")
    ap.add_argument("--audio-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    if not shutil.which(FF) and not Path(FF).exists():
        print(f"<script_out>找不到 ffmpeg（{FF}），请安装或在插件设置中填写 FFMPEG_BIN</script_out>")
        return 1
    cast_dir = Path(args.cast_dir)
    missing = [n for n in ("bg.png", "professor.png", "parrot.png") if not (cast_dir / n).exists()]
    if missing:
        print(f"<script_out>缺少角色素材 {missing}，请先运行 parrot-cast 工作流</script_out>")
        return 1
    script = json.loads(Path(args.script).read_text(encoding="utf-8"))
    cast_path = cast_dir / "cast.json"
    cast = json.loads(cast_path.read_text(encoding="utf-8")) if cast_path.exists() else {}
    timings = json.loads((Path(args.audio_dir) / "timings.json").read_text(encoding="utf-8"))
    cues_path = Path(args.audio_dir) / "cues.json"
    cues = json.loads(cues_path.read_text(encoding="utf-8")) if cues_path.exists() else {"lines": {}}
    out = Path(args.out)
    work = out.parent / "render"
    work.mkdir(parents=True, exist_ok=True)

    try:
        stage = Stage(cast_dir, cast)
        show = cast.get("show_title", "老教授和鹦鹉")
        intro = work / "intro.mp4"
        intro_img = stage.big_card(script["title"], show)
        still_clip(intro_img, 3.0, intro)
        intro_img.convert("RGB").save(out.parent / "cover.png")
        pieces, srt, clock, card = [intro], [], 3.0, ""
        for line in script["lines"]:
            t = timings.get(line["id"])
            if not t:
                raise RuntimeError(f"缺少配音 {line['id']}，请先运行配音节点")
            card = line.get("card") or card
            cue = cues["lines"].get(line["id"])
            if cue:
                cue = {**cue, "fps": cues.get("fps", FPS)}
            pieces.append(line_clip(stage, line, card, Path(t["file"]), t["duration"], work, cue))
            srt.append((clock, clock + t["duration"], line["text"]))
            clock += t["duration"] + GAP
        if script.get("summary_points"):
            outro = work / "outro.mp4"
            still_clip(stage.big_card("划重点", "", script["summary_points"]), 5.0, outro)
            pieces.append(outro)
            clock += 5.0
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
    mode = "声音驱动表情" if cues["lines"] and stage.expr else "跳动动画（无表情素材或未运行声音驱动节点）"
    print(f"<script_out>节目成片 {clock / 60:.1f} 分钟，{len(script['lines'])} 句，{mode} → {out}（封面 cover.png）</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
