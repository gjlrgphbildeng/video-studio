#!/usr/bin/env python3
"""Generate still images for Video Studio; resumable.

Modes
  shots     one image per shot of a novel script (video/{id}/script.json)
            prompt = bible.style + appearance of characters in shot + shot prompt
  portraits one reference portrait per character of the visual bible
  cast      professor.png / parrot.png (transparent) + bg.png for the explainer show.
            Files the user already placed in --out-dir are kept untouched.
            Without IMAGE_API_KEY (or with VS_MOCK) a built-in flat-vector cast is drawn.

Image API: OpenAI-compatible POST {IMAGE_API_BASE}/images/generations.
Existing images are skipped, so retrying the node only fills the gaps.

Usage:
  python image_gen.py --mode shots --script video/0001/script.json --bible meta/visual_bible.json --out-dir video/0001/images
  python image_gen.py --mode cast --cast assets/cast/cast.json --out-dir assets/cast
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import os
import re
import sys
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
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


def env_bool(name: str) -> bool:
    return env(name).lower() in ("1", "true", "yes", "on")


def env_int(name: str, default: int) -> int:
    try:
        return int(float(env(name, str(default))))
    except ValueError:
        return default


W, H = env_int("VIDEO_WIDTH", 1920), env_int("VIDEO_HEIGHT", 1080)

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
]


def font(size: int) -> ImageFont.FreeTypeFont:
    for cand in [env("FONT_FILE")] + FONT_CANDIDATES:
        if cand and Path(cand).is_file():
            return ImageFont.truetype(cand, size)
    return ImageFont.load_default(size)


# ---------------------------------------------------------------- API
OPENAI_BASE = "https://api.openai.com/v1"
SEEDREAM_BASE = "https://ark.ap-southeast.bytepluses.com/api/v3"
MAX_REFS = 10  # Seedream 5.x accepts up to 10 reference images per request


def image_provider() -> str:
    p = env("IMAGE_PROVIDER", "openai").lower()
    return p if p in ("openai", "seedream") else "openai"


def ref_jpeg(path: Path, max_side: int = 1024) -> bytes:
    """Downscale a reference portrait so requests stay small (portraits are often 2–3 MB PNGs)."""
    img = Image.open(path).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _image_from_response(data: dict) -> Image.Image:
    item = (data.get("data") or [{}])[0]
    if item.get("b64_json"):
        raw = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        with urllib.request.urlopen(item["url"], timeout=300) as r:
            raw = r.read()
    else:
        raise RuntimeError(f"响应中没有图片：{str(data)[:200]}")
    return Image.open(io.BytesIO(raw)).convert("RGBA")


def _post(req: urllib.request.Request) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:800]
        err = RuntimeError(f"HTTP {exc.code}：{body}")
        err.retryable = exc.code == 429 or exc.code >= 500  # type: ignore[attr-defined]
        raise err from None


def _json_request(url: str, key: str, payload: dict) -> urllib.request.Request:
    return urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})


def _multipart_request(url: str, key: str, fields: dict, files: list[tuple[str, str, bytes]]) -> urllib.request.Request:
    boundary = "vs" + hashlib.md5(os.urandom(16)).hexdigest()
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, filename, data in files:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                     f"Content-Type: image/jpeg\r\n\r\n".encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return urllib.request.Request(
        url, data=b"".join(parts), method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={boundary}"})


def api_generate(prompt: str, size: str | None = None, refs: list[Path] | None = None) -> Image.Image:
    """Generate one image. refs: character portraits to keep faces/costumes consistent (optional)."""
    key = env("IMAGE_API_KEY")
    if not key:
        raise RuntimeError("未配置 IMAGE_API_KEY（或开启 VS_MOCK 演示模式）")
    provider = image_provider()
    base = env("IMAGE_API_BASE", OPENAI_BASE).rstrip("/")
    model = env("IMAGE_MODEL", "gpt-image-1")
    size = size or env("IMAGE_SIZE", "1536x1024")
    refs = [p for p in (refs or []) if p.is_file()][:MAX_REFS]
    if provider == "seedream":
        if base == OPENAI_BASE:
            base = SEEDREAM_BASE
        if model.startswith(("gpt-image", "dall-e")):
            raise RuntimeError("IMAGE_PROVIDER=seedream 时，请在 IMAGE_MODEL 填 BytePlus 控制台里的 Seedream 模型 ID")
        # Only parameters every Seedream version accepts: 5.5 rejects sequential_image_generation,
        # and single-image output is already the default.
        payload = {"model": model, "prompt": prompt[:3800], "size": size, "response_format": "b64_json",
                   "watermark": False}
        if refs:
            payload["image"] = ["data:image/jpeg;base64," + base64.b64encode(ref_jpeg(p)).decode() for p in refs]
        make = lambda: _json_request(f"{base}/images/generations", key, payload)  # noqa: E731
    elif refs:
        jpegs = [(f"image[]", f"ref{i + 1}.jpg", ref_jpeg(p)) for i, p in enumerate(refs)]
        fields = {"model": model, "prompt": prompt[:3800], "size": size, "n": "1"}
        make = lambda: _multipart_request(f"{base}/images/edits", key, fields, jpegs)  # noqa: E731
    else:
        payload = {"model": model, "prompt": prompt[:3800], "size": size, "n": 1}
        make = lambda: _json_request(f"{base}/images/generations", key, payload)  # noqa: E731
    last = None
    for attempt in range(3):
        try:
            return _image_from_response(_post(make()))
        except Exception as exc:
            last = exc
            if getattr(exc, "retryable", True) is False:
                break
            time.sleep(4 * (attempt + 1))
    raise RuntimeError(f"图片生成失败：{last}")


def cover(img: Image.Image, w: int, h: int) -> Image.Image:
    scale = max(w / img.width, h / img.height)
    img = img.resize((math.ceil(img.width * scale), math.ceil(img.height * scale)), Image.LANCZOS)
    left, top = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((left, top, left + w, top + h))


def chroma_key(img: Image.Image) -> Image.Image:
    """Make the flat background of a generated character transparent."""
    img = img.convert("RGBA")
    px = img.load()
    corners = [px[2, 2], px[img.width - 3, 2], px[2, img.height - 3], px[img.width - 3, img.height - 3]]
    key = tuple(sorted(c[i] for c in corners)[1] for i in range(3))
    alpha = Image.new("L", img.size, 255)
    ap = alpha.load()
    for y in range(img.height):
        for x in range(img.width):
            r, g, b, _ = px[x, y]
            d = abs(r - key[0]) + abs(g - key[1]) + abs(b - key[2])
            ap[x, y] = 0 if d < 60 else (255 if d > 120 else int((d - 60) * 255 / 60))
    img.putalpha(alpha.filter(ImageFilter.MinFilter(3)))
    bbox = img.getbbox()
    return img.crop(bbox) if bbox else img


# ---------------------------------------------------------------- built-in art
def palette(seed: str):
    h = hashlib.md5(seed.encode()).digest()
    a = (40 + h[0] % 90, 40 + h[1] % 90, 70 + h[2] % 120)
    b = (150 + h[3] % 100, 110 + h[4] % 110, 80 + h[5] % 120)
    return a, b


def mock_scene(prompt: str, label: str, w: int, h: int) -> Image.Image:
    top, bottom = palette(prompt)
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3)))
    seed = int(hashlib.md5(prompt.encode()).hexdigest(), 16)
    d.ellipse([w * 0.68, h * 0.12, w * 0.68 + h * 0.18, h * 0.30], fill=(255, 236, 190))
    for layer in range(3):
        pts = [(0, h)]
        for k in range(9):
            x = w * k / 8
            y = h * (0.55 + 0.12 * layer) - ((seed >> (k * 3 + layer)) % 7) * h * 0.025
            pts.append((x, y))
        pts.append((w, h))
        shade = tuple(max(0, int(c * (0.55 - 0.13 * layer))) for c in bottom)
        d.polygon(pts, fill=shade)
    d.text((w * 0.04, h * 0.05), label, font=font(int(h * 0.04)), fill=(255, 255, 255))
    return img


def draw_professor(scale: float = 1.0, mouth: int = 0, eyes: int = 0, brow: int = 0) -> Image.Image:
    """Channel codes follow expression_library.json:
    mouth 0 closed / 1 half / 2 open / 3 smile / 4 frown / 5 "oh"; eyes 0 open / 1 closed / 2 wide / 3 happy / 4 half;
    brow 0 neutral / 1 raised / 2 furrowed."""
    w, h = int(760 * scale), int(1040 * scale)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = lambda v: int(v * scale)  # noqa: E731
    skin, hair, tweed, tweed_d = (244, 206, 170), (238, 238, 232), (138, 98, 64), (104, 72, 46)
    ink = (60, 45, 30)
    # body
    d.rounded_rectangle([s(90), s(560), s(670), s(1040)], radius=s(150), fill=tweed)
    d.polygon([(s(380), s(600)), (s(250), s(560)), (s(380), s(860))], fill=tweed_d)
    d.polygon([(s(380), s(600)), (s(510), s(560)), (s(380), s(860))], fill=tweed_d)
    d.polygon([(s(300), s(570)), (s(460), s(570)), (s(380), s(760))], fill=(250, 250, 246))
    d.polygon([(s(330), s(600)), (s(380), s(625)), (s(330), s(650))], fill=(176, 40, 48))
    d.polygon([(s(430), s(600)), (s(380), s(625)), (s(430), s(650))], fill=(176, 40, 48))
    d.ellipse([s(366), s(610), s(394), s(640)], fill=(150, 30, 40))
    for y in (790, 870, 950):
        d.ellipse([s(372), s(y), s(388), s(y + 16)], fill=(70, 50, 34))
    d.rectangle([s(520), s(700), s(600), s(712)], fill=(240, 240, 235))  # pocket square line
    # neck & head
    d.rectangle([s(335), s(500), s(425), s(580)], fill=skin)
    d.ellipse([s(205), s(150), s(555), s(560)], fill=skin)
    d.ellipse([s(180), s(320), s(240), s(410)], fill=skin)
    d.ellipse([s(520), s(320), s(580), s(410)], fill=skin)
    # hair tufts (bald top)
    for cx, cy in ((215, 280), (235, 230), (545, 280), (525, 230), (205, 330), (555, 330)):
        d.ellipse([s(cx - 45), s(cy - 40), s(cx + 45), s(cy + 40)], fill=hair)
    # eyebrows: raised = higher and arched
    if brow == 1:
        d.line([(s(282), s(290)), (s(312), s(270)), (s(348), s(278))], fill=hair, width=s(16), joint="curve")
        d.line([(s(412), s(278)), (s(448), s(270)), (s(478), s(290))], fill=hair, width=s(16), joint="curve")
    elif brow == 2:
        d.line([(s(285), s(296)), (s(348), s(314))], fill=hair, width=s(17))
        d.line([(s(412), s(314)), (s(475), s(296))], fill=hair, width=s(17))
    else:
        d.line([(s(285), s(305)), (s(345), s(295))], fill=hair, width=s(16))
        d.line([(s(415), s(295)), (s(475), s(305))], fill=hair, width=s(16))
    # glasses + eyes
    for cx in (315, 445):
        d.ellipse([s(cx - 52), s(318), s(cx + 52), s(418)], outline=ink, width=s(9))
        if eyes == 1:
            d.arc([s(cx - 20), s(352), s(cx + 20), s(384)], 20, 160, fill=(40, 30, 25), width=s(6))
        elif eyes == 3:
            d.arc([s(cx - 20), s(360), s(cx + 20), s(392)], 200, 340, fill=(40, 30, 25), width=s(7))
        elif eyes == 2:
            d.ellipse([s(cx - 24), s(345), s(cx + 24), s(391)], fill=(255, 255, 255), outline=(40, 30, 25), width=s(3))
            d.ellipse([s(cx - 10), s(358), s(cx + 10), s(378)], fill=(40, 30, 25))
        else:
            d.ellipse([s(cx - 13), s(355), s(cx + 13), s(381)], fill=(40, 30, 25))
            d.ellipse([s(cx - 5), s(358), s(cx + 3), s(366)], fill=(255, 255, 255))
            if eyes == 4:  # heavy lid over the top half
                d.chord([s(cx - 20), s(346), s(cx + 20), s(390)], 180, 360, fill=skin)
                d.line([(s(cx - 20), s(368)), (s(cx + 20), s(368))], fill=(40, 30, 25), width=s(5))
    d.line([(s(367), s(365)), (s(393), s(365))], fill=ink, width=s(8))
    # nose, cheeks
    d.ellipse([s(357), s(395), s(403), s(450)], fill=(232, 182, 146))
    d.ellipse([s(255), s(420), s(305), s(460)], fill=(246, 180, 160))
    d.ellipse([s(455), s(420), s(505), s(460)], fill=(246, 180, 160))
    # mouth (drawn before the mustache so the mustache overlaps its top edge)
    if mouth == 0:
        d.arc([s(335), s(455), s(425), s(525)], 20, 160, fill=(150, 70, 60), width=s(8))
    elif mouth == 3:  # open grin
        d.chord([s(332), s(452), s(428), s(532)], 0, 180, fill=(110, 40, 40))
        d.ellipse([s(360), s(500), s(400), s(528)], fill=(214, 110, 110))
    elif mouth == 4:  # frown
        d.arc([s(345), s(492), s(415), s(540)], 205, 335, fill=(150, 70, 60), width=s(8))
    elif mouth == 5:  # "oh"
        d.ellipse([s(364), s(474), s(396), s(512)], fill=(110, 40, 40))
    else:
        top, bottom = (470, 505) if mouth == 1 else (466, 528)
        half = 26 if mouth == 1 else 32
        d.ellipse([s(380 - half), s(top), s(380 + half), s(bottom)], fill=(110, 40, 40))
        if mouth == 2:
            d.ellipse([s(362), s(506), s(398), s(526)], fill=(214, 110, 110))
    d.chord([s(290), s(430), s(380), s(500)], 180, 360, fill=hair)
    d.chord([s(380), s(430), s(470), s(500)], 180, 360, fill=hair)
    return img


def draw_parrot(scale: float = 1.0, mouth: int = 0, eyes: int = 0, brow: int = 0) -> Image.Image:
    """Same channel codes as draw_professor; mouth = beak opening, brow 1 = crest raised, brow 2 = crest flat + frown ridge."""
    w, h = int(560 * scale), int(720 * scale)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = lambda v: int(v * scale)  # noqa: E731
    green, green_d, yellow, red = (60, 170, 80), (34, 120, 60), (250, 210, 70), (220, 60, 50)
    # tail
    d.polygon([(s(250), s(520)), (s(330), s(520)), (s(330), s(700)), (s(285), s(715))], fill=(40, 110, 200))
    d.polygon([(s(300), s(520)), (s(360), s(520)), (s(380), s(690)), (s(345), s(700))], fill=red)
    # perch
    d.rounded_rectangle([s(40), s(560), s(520), s(600)], radius=s(20), fill=(126, 84, 50))
    # body
    d.ellipse([s(150), s(250), s(420), s(590)], fill=green)
    d.ellipse([s(205), s(330), s(370), s(570)], fill=yellow)
    d.ellipse([s(300), s(300), s(440), s(540)], fill=green_d)  # wing
    for i in range(4):
        d.arc([s(310), s(330 + i * 45), s(430), s(420 + i * 45)], 20, 160, fill=(28, 96, 50), width=s(6))
    # crest (raised = three feathers standing up)
    if brow == 1:
        for (x0, x1, tip_x, tip_y) in ((185, 235, 190, 10), (225, 275, 250, 0), (265, 315, 310, 15)):
            d.polygon([(s(x0), s(110)), (s(x1), s(110)), (s(tip_x), s(tip_y))], fill=red)
    d.ellipse([s(150), s(80), s(380), s(320)], fill=green)
    d.ellipse([s(170), s(60 - 12 * (brow == 1) + 18 * (brow == 2)), s(330), s(170)], fill=red)
    # eye
    d.ellipse([s(195), s(150), s(285), s(240)], fill=(255, 255, 255))
    if eyes == 1:
        d.arc([s(215), s(178), s(268), s(215)], 20, 160, fill=(25, 25, 25), width=s(7))
    elif eyes == 3:
        d.arc([s(215), s(186), s(268), s(222)], 200, 340, fill=(25, 25, 25), width=s(8))
    elif eyes == 2:
        d.ellipse([s(186), s(140), s(294), s(250)], fill=(255, 255, 255))
        d.ellipse([s(230), s(180), s(258), s(208)], fill=(25, 25, 25))
        d.ellipse([s(236), s(185), s(245), s(194)], fill=(255, 255, 255))
    else:
        d.ellipse([s(222), s(172), s(264), s(214)], fill=(25, 25, 25))
        d.ellipse([s(232), s(180), s(246), s(194)], fill=(255, 255, 255))
        if eyes == 4:
            d.chord([s(195), s(150), s(285), s(240)], 180, 360, fill=green)
            d.line([(s(197), s(195)), (s(283), s(195))], fill=(25, 25, 25), width=s(5))
    if brow == 2:
        d.line([(s(196), s(140)), (s(282), s(166))], fill=(28, 96, 50), width=s(12))
    # beak: upper mandible fixed, lower mandible drops with `mouth`
    drop = {0: 0, 1: 16, 2: 34, 3: 12, 4: 0, 5: 24}.get(mouth, 0)
    if drop:
        d.polygon([(s(165), s(232)), (s(102), s(246)), (s(112), s(250 + drop)), (s(165), s(252 + drop))],
                  fill=(120, 40, 40))
    d.polygon([(s(168), s(238 + drop)), (s(110), s(248 + drop)), (s(150), s(285 + drop)), (s(172), s(270 + drop))],
              fill=(240, 150, 40))
    d.polygon([(s(168), s(172)), (s(120), s(178)), (s(78), s(214)), (s(92), s(256)), (s(170), s(240))],
              fill=(255, 190, 60))
    d.polygon([(s(78), s(214)), (s(88), s(244)), (s(92), s(256)), (s(104), s(236))], fill=(80, 60, 40))
    if mouth == 3:  # tongue peeks out when grinning
        d.ellipse([s(120), s(244), s(150), s(258)], fill=(230, 120, 120))
    # cheek & scarf
    blush = 10 if mouth == 3 or eyes == 3 else 0
    d.ellipse([s(270 - blush), s(215 - blush), s(320 + blush), s(255 + blush)], fill=(255, 150, 140))
    d.rounded_rectangle([s(175), s(285), s(380), s(325)], radius=s(18), fill=(70, 120, 220))
    d.polygon([(s(330), s(310)), (s(385), s(390)), (s(345), s(400)), (s(310), s(320))], fill=(70, 120, 220))
    # feet
    for x in (225, 300):
        d.ellipse([s(x), s(565), s(x + 45), s(600)], fill=(150, 150, 150))
    return img


def write_expressions(out: Path, who: str) -> int:
    """Expression sheet used by render_parrot for voice-driven micro-expressions:
    expressions/{who}_m{0-5}_e{0-4}_b{0-2}.png (90 poses, all the same canvas size)."""
    draw = draw_professor if who == "professor" else draw_parrot
    folder = out / "expressions"
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for m in range(6):
        for e in range(5):
            for b in range(3):
                path = folder / f"{who}_m{m}_e{e}_b{b}.png"
                if not path.exists():
                    draw(mouth=m, eyes=e, brow=b).save(path)
                    n += 1
    return n


def draw_study(w: int, h: int) -> Image.Image:
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / h
        d.line([(0, y), (w, y)], fill=(int(236 - 30 * t), int(222 - 34 * t), int(196 - 40 * t)))
    floor = int(h * 0.78)
    d.rectangle([0, floor, w, h], fill=(150, 104, 66))
    for x in range(0, w, max(60, w // 14)):
        d.line([(x, floor), (x - w * 0.05, h)], fill=(128, 88, 56), width=3)
    # bookshelves on both sides
    for x0 in (int(w * 0.02), int(w * 0.80)):
        x1 = x0 + int(w * 0.18)
        d.rectangle([x0, int(h * 0.12), x1, floor], fill=(110, 72, 44))
        for row in range(5):
            y1 = int(h * 0.16 + row * (floor - h * 0.16) / 5)
            y2 = int(y1 + (floor - h * 0.16) / 5) - 10
            x = x0 + 10
            k = 0
            while x < x1 - 20:
                bw = 16 + (k * 7 + row * 5) % 22
                color = [(176, 52, 48), (52, 92, 150), (214, 170, 64), (60, 120, 80), (120, 70, 130)][(k + row) % 5]
                top = y1 + 10 + (k * 13 + row) % 26
                d.rectangle([x, top, x + bw, y2], fill=color)
                x += bw + 3
                k += 1
            d.rectangle([x0, y2, x1, y2 + 10], fill=(84, 54, 32))
    # chalkboard
    bx0, by0, bx1, by1 = int(w * 0.25), int(h * 0.08), int(w * 0.75), int(h * 0.46)
    d.rectangle([bx0 - 14, by0 - 14, bx1 + 14, by1 + 14], fill=(120, 80, 46))
    d.rectangle([bx0, by0, bx1, by1], fill=(40, 70, 56))
    # desk lamp glow
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([w * 0.3, h * 0.45, w * 0.7, h * 1.1], fill=(255, 230, 170, 40))
    img = Image.alpha_composite(img.convert("RGBA"), glow.filter(ImageFilter.GaussianBlur(60)))
    return img.convert("RGB")


# ---------------------------------------------------------------- modes
# ---------------------------------------------------------------- on-screen text
# Image models invent wrong characters on documents, signs and blackboards. Two modes (IMAGE_PROP_TEXT):
#   exact (default): text the shot needs is pinned word for word (「…」 in image_prompt or shot.props_text),
#                    everything else must be unreadable; each picture is OCR-checked and redrawn when wrong.
#   blur:            all writing unreadable, no OCR.
BLUR_RULE = "画面里出现的纸张、表格、印章、招牌、公告、黑板上的字迹一律模糊不可辨认，不要写出任何可读的文字"
QUOTED = re.compile(r"[「“]([^」”]{1,40})[」”]")
TEXT_REPORT: dict[str, dict] = {}
_OCR_LOCK = threading.Lock()
_OCR = {}


def prop_text_mode() -> str:
    return "blur" if env("IMAGE_PROP_TEXT", "exact").lower() == "blur" else "exact"


def _asked(shot: dict) -> list[str]:
    found = [str(x.get("text") if isinstance(x, dict) else x).strip() for x in shot.get("props_text") or []]
    found += [m.strip() for m in QUOTED.findall(str(shot.get("image_prompt", "")))]
    return [x for x in found if x]


def required_texts(shot: dict) -> list[str]:
    return list(dict.fromkeys(_asked(shot)))


def expected_counts(shot: dict) -> dict[str, int]:
    """How many times each pinned text may appear: as often as it is quoted (normally once)."""
    counts: dict[str, int] = {}
    for x in _asked(shot):
        counts[x] = counts.get(x, 0) + 1
    return counts


def text_rule(required: list[str]) -> str:
    if prop_text_mode() == "blur" or not required:
        return BLUR_RULE
    pinned = "、".join(f"「{x}」" for x in required)
    return (f"画面中必须清晰可读的文字只有：{pinned}。逐字照写，字形端正清楚，不得增字、漏字、改字或换成别的字；"
            "除此之外，纸张、表格、印章、招牌、公告、黑板上的其他字迹一律模糊不可辨认")


def _norm(s: str) -> str:
    s = "".join(chr(ord(c) - 0xFEE0) if "０" <= c <= "９" or "Ａ" <= c <= "ｚ" else c for c in s)
    return re.sub(r"[\s，。、·:：;；,.\-—_~'\"“”‘’「」《》()（）]", "", s).upper()


def _alnum(s: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", _norm(s))


def ocr_lines(img: Image.Image) -> list[tuple[str, float]] | None:
    """Text found in the picture, or None when no OCR engine is installed (pip install rapidocr_onnxruntime)."""
    with _OCR_LOCK:
        if "engine" not in _OCR:
            try:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore
                _OCR["engine"] = RapidOCR()
            except Exception:
                _OCR["engine"] = None
        engine = _OCR["engine"]
        if engine is None:
            return None
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG")
        result, _ = engine(buf.getvalue())
    return [(str(r[1]), float(r[2])) for r in (result or [])]


def _occurrences(lines: list[tuple[str, float]], text: str) -> int:
    r = _norm(text)
    return sum(_norm(t).count(r) for t, _ in lines) if r else 0


CJK = re.compile(r"[\u4e00-\u9fff]")


def check_text(lines: list[tuple[str, float]], required: list[str], expected: dict[str, int] | None = None) -> dict:
    """pass: every pinned text read back exactly; near: OCR misread a few characters but digits/letters match;
    fail: something pinned is missing or different. Extra legible text is listed for a human to look at."""
    import difflib
    whole = _norm("".join(t for t, _ in lines))
    items, worst = [], "pass"
    for req in required:
        r = _norm(req)
        if r and r in whole:
            state, seen = "pass", req
        else:
            best, seen = 0.0, ""
            for i in range(max(1, len(whole) - len(r) + 1)):
                window = whole[i:i + len(r)]
                ratio = difflib.SequenceMatcher(None, r, window).ratio()
                if ratio > best:
                    best, seen = ratio, window
            digits_ok = (not _alnum(req)) or _alnum(req) in _alnum("".join(t for t, _ in lines))
            state = "near" if digits_ok and best >= (0.75 if _alnum(req) else 0.8) else "fail"
        times = _occurrences(lines, req)
        allowed = (expected or {}).get(req, 1)
        if state != "fail" and times > allowed:  # e.g. the same form label printed twice
            state, seen = "fail", f"出现 {times} 次（应 {allowed} 次）"
        items.append({"text": req, "status": state, "read": seen})
        worst = "fail" if "fail" in (worst, state) else ("near" if "near" in (worst, state) else "pass")
    def related(line: str, req: str) -> bool:
        a, b = _norm(line), _norm(req)
        return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= 0.6

    def legible(line: str, conf: float) -> bool:
        n = _norm(line)  # a lone big character (a painted 拆) needs higher confidence than a phrase
        return (len(n) >= 2 and conf >= 0.8) or (len(n) == 1 and "\u4e00" <= n <= "\u9fff" and conf >= 0.9)

    extra = [t for t, conf in lines if legible(t, conf) and not any(related(t, r) for r in required)]
    # stray Chinese (a garbled sign, a fake notice, a lone painted character) is visible to every viewer,
    # so it fails and is redrawn; stray digits/latin (door numbers, texture noise) are only listed
    stray = [t for t in extra if CJK.search(t)]
    if stray:
        items.append({"text": "（多余文字）", "status": "fail", "read": "、".join(stray)})
        worst = "fail"
    return {"status": worst, "items": items, "extra": extra}


def portrait_refs(bible: dict, folder: Path) -> tuple[dict[str, str], dict[str, Path]]:
    """Map every name/alias to its canonical name, and canonical names to meta/portraits/NN_name.(png|jpg)."""
    canon, refs = {}, {}
    for i, c in enumerate(bible.get("characters", [])):
        for n in [c["name"]] + c.get("aliases", []):
            canon[n] = c["name"]
        for ext in (".png", ".jpg", ".jpeg"):
            p = folder / f"{i + 1:02d}_{c['name']}{ext}"
            if p.is_file():
                refs[c["name"]] = p
                break
    return canon, refs


def location_refs(bible: dict) -> dict[str, Path]:
    """locations[].ref: one approved picture of the place (relative to the workspace), sent with
    every shot set there so the layout, spacing and surroundings stay the same between shots."""
    refs = {}
    for l in bible.get("locations", []):
        if isinstance(l, dict) and l.get("name") and l.get("ref"):
            p = Path(str(l["ref"]))
            if p.is_file():
                refs[str(l["name"]).strip()] = p
    return refs


CLOSE_UP = re.compile(r"^\s*(大特写|特写|近景)")


def scene_line(shot, look: str) -> str:
    """Full location look for wide shots; close-ups only get a blurred hint, so
    the look cannot pull the frame wide or paint its signs and slogans in."""
    name = str(shot.get("location") or "").strip()
    if not name or not look:
        return ""
    m = CLOSE_UP.match(str(shot.get("image_prompt") or ""))
    if m:
        return (f"背景是虚化的{name}（地名只是说明，不要写成招牌），只看得出大致色调和轮廓，看不清任何细节；"
                f"本镜是{m.group(1)}，主体占满画面，不要拉成全景，背景里不要出现墙上大字、标语、告示或任何字迹")
    return f"场景（{name}，地名只是说明，不要写成招牌或任何文字）：{look}"


def mode_shots(args) -> tuple[int, int, list[str]]:
    script = json.loads(Path(args.script).read_text(encoding="utf-8"))
    bible = json.loads(Path(args.bible).read_text(encoding="utf-8")) if args.bible else {}
    looks = {}
    for c in bible.get("characters", []):
        for n in [c["name"]] + c.get("aliases", []):
            looks[n] = f"{c['name']}：{c['appearance']}"
    places = {str(l.get("name", "")).strip(): str(l.get("look", "")).strip()
              for l in bible.get("locations", []) if isinstance(l, dict) and l.get("name")}
    use_refs = env("IMAGE_USE_PORTRAITS", "true").lower() not in ("0", "false", "no", "off")
    canon, portraits = portrait_refs(bible, Path(args.portraits)) if use_refs else ({}, {})
    use_place_refs = env("IMAGE_USE_LOCATION_REFS", "true").lower() not in ("0", "false", "no", "off")
    place_refs = location_refs(bible) if use_place_refs else {}
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    jobs = []
    for shot in script["shots"]:
        path = out / f"{shot['id']}.png"
        if path.exists():
            continue
        cast = "；".join(dict.fromkeys(looks[c] for c in shot.get("characters", []) if c in looks))
        loc = str(shot.get("location") or "").strip()
        place_ref = place_refs.get(loc)
        names = [n for n in dict.fromkeys(canon[c] for c in shot.get("characters", []) if c in canon)
                 if n in portraits][:MAX_REFS - (1 if place_ref else 0)]
        refs = [portraits[n] for n in names] + ([place_ref] if place_ref else [])
        place = places.get(loc, "")
        required = required_texts(shot)
        prompt = "。".join(p.strip().rstrip("。") for p in [
            bible.get("style", ""),
            f"人物设定（保持一致）：{cast}" if cast else "",
            (f"参考图依次是：{'、'.join(names + (['场景'] if place_ref else []))}。人物的脸、发型和服装与对应参考图保持一致；"
             "人物参考图只决定人物外貌，构图、场景、动作和表情按下面的画面描述，不要照搬人物参考图的背景和姿势") if names else "",
            (f"{'最后一张是' if names else '参考图是'}场景参考图（{loc}）：建筑结构、各部分的左右位置和间距、地面、"
             "周围房屋和弄堂走向都和它保持一致，像同一个地方换了机位；景别和角度按下面的画面描述；"
             "场景参考图里的人物一律不要画进来，画面里只出现下面描述的人物") if place_ref else "",
            scene_line(shot, place),
            f"画面：{shot['image_prompt']}",
            f"表情与情绪（依据配音语气）：{shot['voice_expression']}" if shot.get("voice_expression") else "",
            bible.get("negative", "画面中不要出现任何文字、字幕、水印"),
            text_rule(required),
        ] if p and p.strip().rstrip("。"))
        jobs.append((shot["id"], prompt, path, refs, required, expected_counts(shot)))
    return run_jobs(jobs, args.workers)


def mode_portraits(args) -> tuple[int, int, list[str]]:
    bible = json.loads(Path(args.bible).read_text(encoding="utf-8"))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    jobs = []
    for i, c in enumerate(bible["characters"]):
        path = out / f"{i + 1:02d}_{c['name']}.png"
        if not path.exists():
            prompt = f"{bible['style']}。角色设定立绘，单人，半身，正面，干净背景。{c['portrait_prompt']}。{bible.get('negative', '')}"
            jobs.append((c["name"], prompt, path))
    return run_jobs(jobs, args.workers)


def run_jobs(jobs, workers: int) -> tuple[int, int, list[str]]:
    failures: list[str] = []
    mock = env_bool("VS_MOCK")

    check = not mock and prop_text_mode() == "exact"
    retries = max(0, env_int("IMAGE_TEXT_RETRIES", 2))
    rank = {"pass": 2, "near": 1, "fail": 0}

    def score(v):
        return (rank[v["status"]], -len(v.get("extra", [])))

    def one(job):
        label, prompt, path, *rest = job
        refs = rest[0] if rest else None
        required = rest[1] if len(rest) > 1 else []
        expected = rest[2] if len(rest) > 2 else {}
        verdict = None
        try:
            if mock:
                img = mock_scene(prompt, label, W, H)
            else:
                img, verdict = None, None
                for attempt in range(1 + (retries if check else 0)):
                    cand = cover(api_generate(prompt, refs=refs), W, H)
                    if not check:
                        img = cand
                        break
                    lines = ocr_lines(cand)
                    if lines is None:  # no OCR engine: keep the picture, say it was not checked
                        img, verdict = cand, {"status": "unchecked", "items": [], "extra": []}
                        break
                    v = check_text(lines, required, expected)
                    v["attempts"] = attempt + 1
                    if img is None or score(v) > score(verdict):
                        img, verdict = cand, v
                    if v["status"] != "fail":
                        break
                if verdict is not None:
                    TEXT_REPORT[label] = {"required": required, **verdict}
            tmp = path.with_suffix(".part.png")
            img.convert("RGB").save(tmp)
            tmp.replace(path)
            if verdict is not None and verdict["status"] == "fail":
                bad = "；".join(f"「{i['text']}」识别为「{i['read']}」" for i in verdict["items"] if i["status"] == "fail")
                failures.append(f"{label}: 文字自检未通过（已重画 {verdict['attempts'] - 1} 次，保留最接近的一张）：{bad}。"
                                f"确认可用就直接重试本节点；不可用就删掉 {path.name} 再重试")
        except Exception as exc:
            failures.append(f"{label}: {exc}")

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        list(pool.map(one, jobs))
    return len(jobs) - len(failures), 0, failures


def mode_cast(args) -> tuple[int, int, list[str]]:
    cast = json.loads(Path(args.cast).read_text(encoding="utf-8")) if args.cast and Path(args.cast).is_file() else {}
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    builtin = env_bool("VS_MOCK") or not env("IMAGE_API_KEY") or args.builtin
    made, kept, failures = 0, 0, []
    key_bg = "，纯绿色背景（#00FF00），单个角色全身居中，无阴影，无其他物体，无文字"
    specs = [
        ("professor.png", lambda: draw_professor(),
         lambda: chroma_key(api_generate(cast["professor"]["image_prompt"] + key_bg, "1024x1536"))),
        ("parrot.png", lambda: draw_parrot(),
         lambda: chroma_key(api_generate(cast["parrot"]["image_prompt"] + key_bg, "1024x1024"))),
        ("bg.png", lambda: draw_study(W, H),
         lambda: cover(api_generate(cast["background"]["image_prompt"] + "，画面中央上方留出一块空白黑板区域，无人物，无文字"), W, H)),
    ]
    source_path = out / "art_source.json"
    source = json.loads(source_path.read_text(encoding="utf-8")) if source_path.exists() else {}
    for name, draw_fn, api_fn in specs:
        path = out / name
        who = name[:-4]
        if path.exists():
            source.setdefault(who, "user")
            kept += 1
            continue
        try:
            needs_prompt = name != "bg.png" and not (cast.get(who, {}) or {}).get("image_prompt")
            use_builtin = builtin or needs_prompt
            img = draw_fn() if use_builtin else api_fn()
            img.save(path)
            source[who] = "builtin" if use_builtin else "api"
            made += 1
        except Exception as exc:
            failures.append(f"{name}: {exc}")
    # voice-driven micro-expressions need an expression sheet; it can only be drawn for built-in art.
    # For your own art, add expressions/{who}_m{0-2}_e{0-1}_b{0-1}.png yourself (same canvas size).
    for who in ("professor", "parrot"):
        if source.get(who) == "builtin":
            made += write_expressions(out, who)
    source_path.write_text(json.dumps(source, ensure_ascii=False, indent=1), encoding="utf-8")
    return made, kept, failures


def mode_expression_sheet(args) -> tuple[int, int, list[str]]:
    """Contact sheet of the micro-expression library (built-in cast), with trigger words."""
    lib = json.loads(Path(args.library).read_text(encoding="utf-8"))
    exprs = lib["micro_expressions"]
    words: dict[str, list[str]] = {}
    for e in lib["interjections"]:
        words.setdefault(e["expression"], []).append(e["word"])
    cols, cell_w, cell_h = 4, 520, 360
    rows = math.ceil(len(exprs) / cols)
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h + 90), (246, 240, 228))
    d = ImageDraw.Draw(sheet)
    d.text((30, 24), "语气词 · 微表情仓库", font=font(44), fill=(60, 45, 30))
    tiny, small = font(24), font(30)
    for i, (name, ex) in enumerate(exprs.items()):
        x0, y0 = (i % cols) * cell_w, 90 + (i // cols) * cell_h
        state = {}
        keys = sorted(ex["keys"], key=lambda k: k["t"])
        for k in keys[: max(1, (len(keys) + 1) // 2)]:
            state.update({c: k[c] for c in ("mouth", "eyes", "brow", "head") if c in k})
        d.rounded_rectangle([x0 + 10, y0 + 10, x0 + cell_w - 10, y0 + cell_h - 10], radius=18, fill=(255, 252, 245))
        tilt = {2: 5, 3: -5}.get(state.get("head", 0), 0)
        for j, fn in enumerate((draw_professor, draw_parrot)):
            face = fn(mouth=state.get("mouth", 0), eyes=state.get("eyes", 0), brow=state.get("brow", 0))
            face = face.crop((0, 0, face.width, int(face.height * 0.56)))
            face.thumbnail((210, 210))
            if tilt:
                face = face.rotate(tilt, resample=Image.BICUBIC, expand=True)
            sheet.paste(face, (x0 + 30 + j * 240, y0 + 60), face)
        d.text((x0 + 30, y0 + 18), f"{ex.get('label', name)}  {name}", font=small, fill=(60, 45, 30))
        trig = "、".join(words.get(name, [])[:6]) or "（情绪/反应触发）"
        d.text((x0 + 30, y0 + cell_h - 82), f"语气词：{trig}"[:26], font=tiny, fill=(120, 80, 50))
        d.text((x0 + 30, y0 + cell_h - 50), ex.get("prompt", "")[:20], font=tiny, fill=(110, 110, 110))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sheet.save(out / "expression_library.png")
    return 1, 0, []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=["shots", "portraits", "cast", "expression-sheet"])
    ap.add_argument("--library", default="assets/expressions/library.json", help="expression-sheet: merged library")
    ap.add_argument("--script", default="")
    ap.add_argument("--bible", default="")
    ap.add_argument("--cast", default="")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--portraits", default="meta/portraits", help="shots: reference portraits NN_name.png")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--builtin", action="store_true", help="cast: always use the built-in drawings")
    ap.add_argument("--builtin-flag", default="", help="cast: '是'/'yes'/'true' behaves like --builtin")
    args = ap.parse_args()
    if args.builtin_flag.strip().lower() in ("是", "yes", "true", "1", "内置"):
        args.builtin = True

    fn = {"shots": mode_shots, "portraits": mode_portraits, "cast": mode_cast,
          "expression-sheet": mode_expression_sheet}[args.mode]
    made, kept, failures = fn(args)
    text_note = ""
    if TEXT_REPORT:
        report_path = Path(args.out_dir) / "text_check.json"
        try:
            merged = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
        except ValueError:
            merged = {}
        merged.update(TEXT_REPORT)
        report_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        count = {s: sum(1 for v in TEXT_REPORT.values() if v["status"] == s) for s in ("pass", "near", "fail", "unchecked")}
        extra = sum(1 for v in TEXT_REPORT.values() if v.get("extra"))
        text_note = (f"；文字自检：通过 {count['pass']}，疑似（OCR 没读全，请人工看一眼）{count['near']}，"
                     f"未通过 {count['fail']}，未自检 {count['unchecked']}，含多余可读文字 {extra} 张 → {report_path}")
        if count["unchecked"]:
            text_note += "（未安装 rapidocr_onnxruntime，未能自检）"
    if failures:
        print(f"<script_out>图片失败 {len(failures)} 张（成功的已保存，重试只补缺）：{failures[0]}{text_note}</script_out>")
        print("\n".join(failures), file=sys.stderr)
        return 1
    extra = f"，保留用户已有素材 {kept} 张" if kept else ""
    print(f"<script_out>{args.mode} 图片完成：新生成 {made} 张{extra} → {args.out_dir}{text_note}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
