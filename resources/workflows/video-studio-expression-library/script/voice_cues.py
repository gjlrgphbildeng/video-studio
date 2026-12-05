#!/usr/bin/env python3
"""Voice-driven performance cues, using the interjection & micro-expression library.

Runs after TTS and before images/render. For each voiced line it builds a
per-frame timeline on four channels (mouth / eyes / brow / head) for the
speaker and for the listening character, in layers:

  1. rhythm      audio envelope -> lip sync; stressed syllables raise brows; nods at sentence ends
  2. emotion     the line's "emotion" field -> a micro-expression at the line start
  3. interjections  语气词 found in the text (哇 / 嗯…… / 哈哈 / 吧？ / 划重点 …) -> their
                 micro-expression, placed where that word is actually spoken on the voice timeline
  4. blinks      in natural pauses, 1.6–4 s apart (both characters)

The listener reacts to the speaker's interjections (library "listener" field),
nods on some stresses and shows its idle expression just before replying.

Library: expression_library.json next to this script, merged with the
workspace override assets/expressions/custom.json (same keys replace, new keys add).

Novel scripts (--annotate-shots): writes `voice_expression` (delivery mood +
the micro-expressions of characters speaking in the shot, as prompt text for
image_gen) and `voice_beats` (stress times for camera punch-ins) into script.json.

Silent placeholder audio (VS_MOCK) gets an envelope synthesised from the text.

Usage:
  python voice_cues.py --script episodes/e001/script.json --audio-dir episodes/e001/audio
  python voice_cues.py --script video/0001/script.json --audio-dir video/0001/audio --annotate-shots
  python voice_cues.py --export-library assets/expressions/library.json
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
from pathlib import Path


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(float(env(name, str(default))))
    except ValueError:
        return default


FPS = env_int("VIDEO_FPS", 25)
FF = env("FFMPEG_BIN", "ffmpeg")
SR = 16000
PUNCT = set("，。！？、；：,.!?;:…～~—\"“”‘’")
SENTENCE_BREAK = set("，。！？；…,.!?;")
LINE_GAP = 0.18  # must match render_novel's GAP between lines of one shot
BUILTIN_LIBRARY = Path(__file__).with_name("expression_library.json")
CHANNELS = ("mouth", "eyes", "brow", "head")


# ---------------------------------------------------------------- library
def load_library(override: Path | None) -> dict:
    lib = json.loads(BUILTIN_LIBRARY.read_text(encoding="utf-8"))
    if override and override.is_file():
        custom = json.loads(override.read_text(encoding="utf-8"))
        lib["micro_expressions"].update(custom.get("micro_expressions", {}))
        lib["emotions"].update(custom.get("emotions", {}))
        for who, spec in custom.get("speakers", {}).items():
            lib["speakers"].setdefault(who, {}).update(spec)
        words = {e["word"] for e in custom.get("interjections", [])}
        lib["interjections"] = custom.get("interjections", []) + [e for e in lib["interjections"] if e["word"] not in words]
    problems = [f"{e['word']}→{e['expression']}" for e in lib["interjections"]
                if e["expression"] not in lib["micro_expressions"]]
    problems += [f"emotion:{k}" for k, v in lib["emotions"].items() if v not in lib["micro_expressions"]]
    if problems:
        raise ValueError(f"表情库引用了不存在的微表情：{problems[:5]}")
    for entry in lib["interjections"]:
        entry["_re"] = re.compile(entry["pattern"])
    return lib


def detect(text: str, lib: dict) -> list[tuple[int, int, dict]]:
    """Find interjections; earlier library entries win overlaps."""
    taken: list[tuple[int, int]] = []
    found = []
    stripped = text.rstrip()
    for entry in lib["interjections"]:
        for m in entry["_re"].finditer(text):
            a, b = m.span()
            if a == b or any(a < y and x < b for x, y in taken):
                continue
            pos = entry.get("position", "any")
            if pos == "start" and not (a == 0 or text[a - 1] in SENTENCE_BREAK or text[:a].strip("“\"‘ ") == ""):
                continue
            if pos == "end" and not (b >= len(stripped) or text[b] in SENTENCE_BREAK or text[b - 1] in SENTENCE_BREAK):
                continue
            taken.append((a, b))
            found.append((a, b, entry))
    return sorted(found, key=lambda x: x[0])


# ---------------------------------------------------------------- envelope
def read_pcm(path: Path) -> array.array:
    proc = subprocess.run([FF, "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                          capture_output=True, check=True)
    samples = array.array("h")
    samples.frombytes(proc.stdout[: len(proc.stdout) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def rms_envelope(samples: array.array, frames: int) -> list[float]:
    hop = SR / FPS
    out = []
    for f in range(frames):
        chunk = samples[int(f * hop): int((f + 1) * hop)]
        out.append(math.sqrt(sum(s * s for s in chunk) / len(chunk)) if chunk else 0.0)
    return out


def synthetic_envelope(text: str, frames: int, seed: str) -> list[float]:
    rng = random.Random(seed)
    chars = [c for c in text if not c.isspace()]
    out = [0.0] * frames
    if not chars:
        return out
    per = frames / len(chars)
    for i, ch in enumerate(chars):
        a, b = int(i * per), max(int(i * per) + 1, int((i + 1) * per))
        if ch in PUNCT:
            continue
        peak = 0.55 + rng.random() * 0.45
        for f in range(a, min(b, frames)):
            out[f] = peak * math.sin(math.pi * (f - a) / max(1, b - a)) ** 0.7
    return out


def normalise(values: list[float]) -> list[float]:
    if not values or max(values) <= 0:
        return values
    ref = sorted(values)[int(len(values) * 0.95)] or max(values)
    if len(values) > 2:
        values = [values[0]] + [(values[i - 1] + 2 * values[i] + values[i + 1]) / 4
                                for i in range(1, len(values) - 1)] + [values[-1]]
    return [min(1.0, v / ref) for v in values]


def mouth_track(envl: list[float]) -> list[int]:
    out, cur, hold = [], 0, 0
    for v in envl:
        target = 0 if v < 0.16 else (1 if v < 0.55 else 2)
        # hold each shape >= 2 frames, but close at once on near-silence (keeps sync tight)
        if target != cur and (hold >= 2 or (target == 0 and v < 0.08)):
            cur, hold = target, 0
        out.append(cur)
        hold += 1
    return out


def runs(mask: list[bool], min_len: int) -> list[tuple[int, int]]:
    res, start = [], None
    for i, m in enumerate(mask + [False]):
        if m and start is None:
            start = i
        elif not m and start is not None:
            if i - start >= min_len:
                res.append((start, i))
            start = None
    return res


def stresses(envl: list[float]) -> list[int]:
    win = max(3, FPS)
    peaks, last = [], -10 * FPS
    for i in range(max(1, int(0.25 * FPS)), len(envl) - 1):
        lo, hi = max(0, i - win // 2), min(len(envl), i + win // 2)
        avg = sum(envl[lo:hi]) / (hi - lo)
        if envl[i] >= envl[i - 1] and envl[i] >= envl[i + 1] and envl[i] > 0.72 and envl[i] > avg * 1.35:
            if i - last >= int(1.5 * FPS):
                peaks.append(i)
                last = i
    return peaks


def blinks(frames: int, pauses: list[tuple[int, int]], rng: random.Random) -> list[tuple[int, int]]:
    """Prefer blinking in pauses; never closer than 1.6 s, never further apart than ~4 s."""
    dur = max(2, round(0.12 * FPS))
    min_gap, max_gap = int(1.6 * FPS), int(4.0 * FPS)
    cands = sorted(a for a, _ in pauses)
    out, last = [], -rng.randint(int(0.5 * FPS), int(2.0 * FPS))
    while True:
        nxt = next((a for a in cands if a >= last + min_gap), None)
        at = nxt if nxt is not None and nxt - last <= max_gap else last + rng.randint(int(2.2 * FPS), int(3.8 * FPS))
        if at >= frames - 1:
            return out
        out.append((at, min(frames, at + dur)))
        last = at


# ---------------------------------------------------------------- timeline
class Track:
    def __init__(self, frames: int):
        self.frames = frames
        self.ch = {c: [0] * frames for c in CHANNELS}
        self.expr_mouth = [-1] * frames

    def put(self, channel: str, a: int, b: int, value: int) -> None:
        target = self.expr_mouth if channel == "mouth" else self.ch[channel]
        for f in range(max(0, a), min(self.frames, b)):
            target[f] = value

    def apply(self, expr: dict, start: int) -> None:
        keys = sorted(expr["keys"], key=lambda k: k["t"])
        end = start + int(expr["duration"] * FPS)
        state: dict[str, int] = {}
        for i, key in enumerate(keys):
            state.update({c: key[c] for c in CHANNELS if c in key})
            a = start + int(key["t"] * FPS)
            b = start + int(keys[i + 1]["t"] * FPS) if i + 1 < len(keys) else end
            for c, v in state.items():
                self.put(c, a, b, v)

    def blink(self, ranges) -> None:
        for a, b in ranges:
            for f in range(a, min(self.frames, b)):
                if self.ch["eyes"][f] not in (1, 3):  # happy eyes are already closed arcs
                    self.ch["eyes"][f] = 1

    def encode(self, lips: list[int] | None, prefix: str = "") -> dict:
        mouth = []
        for f in range(self.frames):
            lip = lips[f] if lips and f < len(lips) else 0
            expr = self.expr_mouth[f]
            mouth.append(lip if lip > 0 else (expr if expr >= 0 else 0))
        out = {f"{prefix}mouth": "".join(map(str, mouth))}
        out.update({f"{prefix}{c}": "".join(map(str, self.ch[c])) for c in ("eyes", "brow", "head")})
        return out


def char_to_frame(index: int, text: str, envl: list[float]) -> int:
    """Map a character position to the frame where it is spoken, using voiced frames."""
    spoken = [i for i, c in enumerate(text) if c not in PUNCT and not c.isspace()]
    voiced = [f for f, v in enumerate(envl) if v >= 0.16] or list(range(len(envl)))
    if not spoken:
        return 0
    rank = sum(1 for i in spoken if i < index)
    return voiced[min(len(voiced) - 1, int(rank / len(spoken) * len(voiced)))]


def line_cues(key: str, line: dict, audio: Path, duration: float, lib: dict, listener: str | None) -> dict:
    frames = max(1, int(math.ceil(duration * FPS)))
    raw = rms_envelope(read_pcm(audio), frames)
    synthetic = max(raw, default=0) < 30  # silent placeholder (|s16| < 30 ~ -60 dBFS)
    text = line["text"].strip()
    envl = normalise(synthetic_envelope(text, frames, key) if synthetic else raw)
    rng = random.Random(int(hashlib.md5(key.encode()).hexdigest(), 16))
    exprs = lib["micro_expressions"]

    lips = mouth_track(envl)
    pauses = runs([v < 0.1 for v in envl], max(2, int(0.18 * FPS)))
    stress = stresses(envl)
    spk, lst = Track(frames), Track(frames)

    # 1. rhythm
    for s in stress:
        spk.put("brow", s, s + int(0.45 * FPS), 1)
    for s in stress[::2]:
        spk.put("head", s, s + int(0.3 * FPS), 1)
    if text.endswith(("。", "！", ".", "!")):
        spk.put("head", frames - int(0.3 * FPS) - 2, frames - 2, 1)
    if text.endswith(("？", "?")):
        spk.put("brow", frames - int(0.6 * FPS), frames, 1)

    # 2. emotion
    emotion = (line.get("emotion") or "").strip()
    for word, name in lib["emotions"].items():
        if word and word in emotion:
            spk.apply(exprs[name], 0)
            break

    # 3. interjections (speaker) and reactions (listener)
    events = []
    for a, _, entry in detect(text, lib):
        start = char_to_frame(a, text, envl)
        if entry.get("position") == "end":
            start = max(0, min(start, frames - int(exprs[entry["expression"]]["duration"] * FPS)))
        expr = exprs[entry["expression"]]
        spk.apply(expr, start)
        events.append({"t": round(start / FPS, 2), "word": entry["word"], "expression": entry["expression"],
                       "label": expr.get("label", "")})
        reaction = expr.get("listener")
        if reaction and reaction in exprs:
            lst.apply(exprs[reaction], start + int(0.25 * FPS))
    for s in stress:
        if rng.random() < 0.4:
            lst.put("head", s + int(0.2 * FPS), s + int(0.5 * FPS), 1)
    idle = lib["speakers"].get(listener or "", {}).get("idle")
    if idle in exprs:
        lst.apply(exprs[idle], max(0, frames - int(0.6 * FPS)))

    # 4. blinks
    spk.blink(blinks(frames, pauses, rng))
    lst.blink(blinks(frames, [], random.Random(key + "listener")))

    voiced = [v for v in envl if v >= 0.16]
    chars = sum(1 for c in text if c not in PUNCT and not c.isspace())
    return {
        "frames": frames,
        "synthetic": synthetic,
        **spk.encode(lips),
        **lst.encode(None, "l_"),
        "events": events,
        "stress": stress,
        "energy": round(sum(voiced) / len(voiced), 3) if voiced else 0.0,
        "dynamics": round(len(stress) / max(duration, 0.1), 3),
        "pace": round(chars / max(duration, 0.1), 2),
        "question": text.endswith(("？", "?")),
        "exclaim": text.endswith(("！", "!")),
    }


# ---------------------------------------------------------------- novel shot mood
def shot_mood(cues: list[dict], lines: list[dict], lib: dict) -> str:
    if not cues:
        return ""
    pace = sum(c["pace"] for c in cues) / len(cues)
    dyn = sum(c["dynamics"] for c in cues) / len(cues)
    questions = sum(c["question"] for c in cues)
    exclaims = sum(c["exclaim"] for c in cues)
    tags = []
    faces = []
    for cue, line in zip(cues, lines):
        if line["speaker"] == "narrator":
            continue
        for ev in cue["events"][:1]:
            faces.append(f"{line['speaker']}{ev['label']}（{lib['micro_expressions'][ev['expression']]['prompt']}）")
    if faces:
        tags.append("；".join(dict.fromkeys(faces)))
    if exclaims and (pace > 4.8 or dyn > 0.45):
        tags.append("情绪激烈，人物表情张力强，眉眼紧绷，动作幅度大")
    elif pace > 5.2:
        tags.append("节奏紧迫，人物神情专注紧张，姿态前倾")
    elif pace < 3.6 and dyn < 0.25:
        tags.append("情绪低沉安静，人物神情凝重克制，目光低垂")
    if questions and not exclaims and not faces:
        tags.append("人物神情疑惑，微微挑眉")
    if not tags and any(l["speaker"] != "narrator" for l in lines):
        tags.append("人物神情自然，正在交谈")
    return "；".join(tags)


def export_library(lib: dict, path: Path) -> None:
    clean = {k: v for k, v in lib.items() if k != "interjections"}
    clean["interjections"] = [{k: v for k, v in e.items() if k != "_re"} for e in lib["interjections"]]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", default="")
    ap.add_argument("--audio-dir", default="")
    ap.add_argument("--annotate-shots", action="store_true",
                    help="novel: write voice_expression / voice_beats back into script.json")
    ap.add_argument("--library-override", default="assets/expressions/custom.json")
    ap.add_argument("--export-library", default="", help="write the merged library to this path and exit")
    args = ap.parse_args()

    try:
        lib = load_library(Path(args.library_override))
    except (ValueError, json.JSONDecodeError, re.error) as exc:
        print(f"<script_out>表情库有误：{exc}</script_out>")
        return 1
    if args.export_library:
        export_library(lib, Path(args.export_library))
        print(f"<script_out>表情库已导出：{len(lib['micro_expressions'])} 种微表情、"
              f"{len(lib['interjections'])} 条语气词 → {args.export_library}</script_out>")
        return 0
    if not args.script or not args.audio_dir:
        print("<script_out>需要 --script 和 --audio-dir</script_out>")
        return 1

    script_path = Path(args.script)
    script = json.loads(script_path.read_text(encoding="utf-8"))
    audio_dir = Path(args.audio_dir)
    timings = json.loads((audio_dir / "timings.json").read_text(encoding="utf-8"))

    if script.get("shots"):
        items = [(f"{s['id']}_{i:02d}", ln) for s in script["shots"] for i, ln in enumerate(s["lines"])]
    else:
        items = [(ln["id"], ln) for ln in script["lines"]]
    others = {"professor": "parrot", "parrot": "professor"}

    cues, missing, synthetic = {}, [], 0
    for key, line in items:
        t = timings.get(key)
        if not t or not Path(t["file"]).exists():
            missing.append(key)
            continue
        c = line_cues(key, line, Path(t["file"]), t["duration"], lib, others.get(line.get("speaker", "")))
        synthetic += c["synthetic"]
        cues[key] = c
    if missing:
        print(f"<script_out>缺少 {len(missing)} 句配音（如 {missing[0]}），请先完成配音节点</script_out>")
        return 1
    (audio_dir / "cues.json").write_text(json.dumps({"fps": FPS, "lines": cues}, ensure_ascii=False), encoding="utf-8")

    moods = 0
    if args.annotate_shots and script.get("shots"):
        for shot in script["shots"]:
            keys = [f"{shot['id']}_{i:02d}" for i in range(len(shot["lines"]))]
            shot["voice_expression"] = shot_mood([cues[k] for k in keys], shot["lines"], lib)
            moods += bool(shot["voice_expression"])
            beats, offset = [], 0.0
            for k in keys:
                beats += [round(offset + f / FPS, 3) for f in cues[k]["stress"]]
                offset += timings[k]["duration"] + LINE_GAP
            shot["voice_beats"] = beats[:8]
        script_path.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")

    events = [e for c in cues.values() for e in c["events"]]
    top = {}
    for e in events:
        top[e["label"]] = top.get(e["label"], 0) + 1
    top_s = "、".join(f"{k}×{v}" for k, v in sorted(top.items(), key=lambda x: -x[1])[:5])
    note = f"（{synthetic} 句为静音占位，口型按文字节奏合成）" if synthetic else ""
    extra = f"，{moods} 个镜头写入表情提示" if args.annotate_shots else ""
    print(f"<script_out>声音驱动表情：{len(cues)} 句，语气词触发 {len(events)} 次"
          f"{'（' + top_s + '）' if top_s else ''}{extra}{note}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
