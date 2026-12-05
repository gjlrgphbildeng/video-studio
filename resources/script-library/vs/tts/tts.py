#!/usr/bin/env python3
"""Voice every line of a normalised script; resumable.

Reads a script produced by check_script (novel: shots[].lines[], parrot: lines[])
and a voices file (visual_bible.json or cast.json, key "voices").
Writes one audio file per line plus timings.json:
  {"<line_key>": {"file": "audio/s001_00.mp3", "duration": 2.41}}
Lines whose audio already exists are skipped, so a retry only redoes failures.

Providers (env TTS_PROVIDER): edge (default) | openai. VS_MOCK=true writes
silent placeholders sized to the text so the pipeline can be tested offline.

Usage:
  python tts.py --script video/0001/script.json --voices meta/visual_bible.json --out-dir video/0001/audio
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def env_bool(name: str) -> bool:
    return env(name).lower() in ("1", "true", "yes", "on")


def ffmpeg_bin() -> str:
    return env("FFMPEG_BIN", "ffmpeg")


def ffprobe_bin() -> str:
    ff = ffmpeg_bin()
    sibling = Path(ff).with_name(Path(ff).name.replace("ffmpeg", "ffprobe"))
    if sibling.parent != Path(".") and sibling.exists():
        return str(sibling)
    return shutil.which("ffprobe") or "ffprobe"


def duration_of(path: Path) -> float:
    out = subprocess.run(
        [ffprobe_bin(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return round(float(out.stdout.strip()), 3)


def iter_lines(script: dict):
    if script.get("shots"):
        for shot in script["shots"]:
            for i, line in enumerate(shot.get("lines", [])):
                yield f"{shot['id']}_{i:02d}", line
    else:
        for line in script.get("lines", []):
            yield line["id"], line


# ---------------------------------------------------------------- providers
def tts_mock(text: str, voice: dict, path: Path) -> None:
    seconds = max(0.8, len(text) * 0.22)
    subprocess.run(
        [ffmpeg_bin(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
         "anullsrc=r=44100:cl=mono", "-t", f"{seconds:.2f}", "-c:a", "libmp3lame", "-q:a", "6", str(path)],
        check=True,
    )


def tts_edge(text: str, voice: dict, path: Path) -> None:
    import edge_tts  # declared in requirements.txt

    async def run():
        comm = edge_tts.Communicate(
            text, voice.get("voice", "zh-CN-YunxiNeural"),
            rate=voice.get("rate", "+0%"), pitch=voice.get("pitch", "+0Hz"),
        )
        await comm.save(str(path))

    asyncio.run(run())


def tts_openai(text: str, voice: dict, path: Path) -> None:
    base = env("TTS_API_BASE", "https://api.openai.com/v1").rstrip("/")
    key = env("TTS_API_KEY")
    if not key:
        raise RuntimeError("TTS_PROVIDER=openai 但未配置 TTS_API_KEY")
    body = json.dumps({
        "model": env("TTS_MODEL", "tts-1"),
        "voice": voice.get("openai_voice", "alloy"),
        "input": text,
        "response_format": "mp3",
    }).encode()
    req = urllib.request.Request(
        f"{base}/audio/speech", data=body, method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        path.write_bytes(resp.read())


def synth(text: str, voice: dict, path: Path) -> None:
    if env_bool("VS_MOCK"):
        return tts_mock(text, voice, path)
    provider = env("TTS_PROVIDER", "edge").lower()
    fn = tts_openai if provider == "openai" else tts_edge
    last = None
    for attempt in range(3):
        try:
            tmp = path.with_suffix(".part.mp3")
            fn(text, voice, tmp)
            if tmp.stat().st_size < 200:
                raise RuntimeError("音频为空")
            tmp.replace(path)
            return
        except Exception as exc:  # network hiccups are common; retry
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"配音失败：{last}")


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


def main() -> int:
    if not env_bool("VS_MOCK") and env("TTS_PROVIDER", "edge").lower() != "openai":
        _media_python_or_reexec(("edge_tts",))
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--voices", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()

    script = json.loads(Path(args.script).read_text(encoding="utf-8"))
    voices = json.loads(Path(args.voices).read_text(encoding="utf-8")).get("voices", {})
    fallback = voices.get("narrator") or {"voice": "zh-CN-YunxiNeural"}
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    timings_path = out_dir / "timings.json"
    timings = json.loads(timings_path.read_text(encoding="utf-8")) if timings_path.exists() else {}

    made = skipped = 0
    failures = []
    for key, line in iter_lines(script):
        path = out_dir / f"{key}.mp3"
        text = line["text"]
        if path.exists() and key in timings and timings[key].get("text") == text:
            skipped += 1
            continue
        voice = voices.get(line.get("speaker", "narrator"), fallback)
        try:
            synth(text, voice, path)
            timings[key] = {"file": path.as_posix(), "duration": duration_of(path), "text": text}
            made += 1
        except Exception as exc:
            failures.append(f"{key}: {exc}")
        timings_path.write_text(json.dumps(timings, ensure_ascii=False, indent=1), encoding="utf-8")

    total = sum(v["duration"] for v in timings.values())
    if failures:
        print(f"<script_out>配音失败 {len(failures)} 句（已完成的会保留，重试只补缺）：{failures[0]}</script_out>")
        print("\n".join(failures), file=sys.stderr)
        return 1
    print(f"<WF_VAR>audio_seconds:{total:.1f}</WF_VAR>")
    print(f"<script_out>配音完成：新生成 {made} 句，复用 {skipped} 句，总时长 {total / 60:.1f} 分钟</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
