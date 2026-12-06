#!/usr/bin/env python3
"""Validate and normalise the JSON produced by Video Studio agents.

Kinds:
  bible        novel visual bible            (meta/visual_bible.json)
  novel        one chapter's shot script     (video/{chapter_id}/script.json)
  cast         professor & parrot cast sheet (assets/cast/cast.json)
  parrot       one explainer episode script  (episodes/{episode_id}/script.json)

The file is rewritten in place (or to --out) in a canonical shape that the
downstream media scripts rely on. Exit code 1 means the agent output is not
usable and the agent node should be retried.

Usage:
  python check_script.py --kind novel --input video/0001/script.json [--max-chars 32]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

DEFAULT_NARRATOR = {"voice": "zh-CN-YunxiNeural", "rate": "+0%", "pitch": "+0Hz", "openai_voice": "onyx"}
DEFAULT_PROFESSOR = {"voice": "zh-CN-YunyangNeural", "rate": "-8%", "pitch": "-6Hz", "openai_voice": "onyx"}
DEFAULT_PARROT = {"voice": "zh-CN-XiaoyiNeural", "rate": "+12%", "pitch": "+25Hz", "openai_voice": "nova"}
CAMERAS = ["push_in", "pan_right", "pull_out", "pan_left", "static"]
SPLIT_PUNCT = "。！？!?；;…"
SOFT_PUNCT = "，,、：:"


class ScriptError(Exception):
    pass


# ---------------------------------------------------------------- helpers
def lenient_json(raw: str):
    text = raw.strip().lstrip("﻿")
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```\s*$", "", text)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start > 0:
        text = text[start:]
    text = text.replace("“", '"').replace("”", '"').replace("＂", '"')
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Trim trailing garbage after the last closing brace.
        end = text.rfind("}")
        if end > 0:
            return json.loads(text[: end + 1])
        raise


def split_text(text: str, max_chars: int) -> list[str]:
    """Split narration into subtitle-sized pieces on punctuation."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    text = text.replace("——", "，")
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch in SPLIT_PUNCT and len(buf) >= max_chars * 0.35:
            pieces.append(buf.strip())
            buf = ""
    if buf.strip():
        pieces.append(buf.strip())
    out: list[str] = []
    for piece in pieces:
        while len(piece) > max_chars:
            cut = -1
            for i in range(min(max_chars, len(piece)) - 1, int(max_chars * 0.4), -1):
                if piece[i] in SOFT_PUNCT + SPLIT_PUNCT:
                    cut = i + 1
                    break
            if cut < 0:
                cut = max_chars
            out.append(piece[:cut].strip())
            piece = piece[cut:].strip()
        if piece:
            out.append(piece)
    return [p for p in out if p.strip("，。、,. ")]


def voice_entry(raw, default: dict) -> dict:
    entry = dict(default)
    if isinstance(raw, str) and raw.strip():
        entry["voice"] = raw.strip()
    elif isinstance(raw, dict):
        for key in ("voice", "rate", "pitch", "openai_voice"):
            if raw.get(key):
                entry[key] = str(raw[key]).strip()
    return entry


def as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def fix_notes(data: dict) -> list[str]:
    """Agents report the hard errors they corrected (and plot suggestions) in fix_notes; keep them."""
    return [str(n).strip() for n in as_list(data.get("fix_notes")) if str(n).strip()][:50]


def with_fixes(summary: str, out: dict) -> str:
    n = len(out.get("fix_notes") or [])
    return f"{summary}，自动修正/建议 {n} 条（见 fix_notes）" if n else summary


# ---------------------------------------------------------------- kinds
def normalise_bible(data: dict) -> tuple[dict, str]:
    if not isinstance(data, dict):
        raise ScriptError("visual bible 必须是 JSON 对象")
    style = str(data.get("style") or "").strip()
    if not style:
        raise ScriptError("缺少 style（全局画风）")
    chars = []
    voices = {"narrator": voice_entry(data.get("narrator"), DEFAULT_NARRATOR)}
    for i, c in enumerate(as_list(data.get("characters"))):
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            continue
        name = str(c["name"]).strip()
        appearance = str(c.get("appearance") or "").strip()
        if not appearance:
            raise ScriptError(f"角色 {name} 缺少 appearance（固定外观）")
        entry = voice_entry(c, DEFAULT_NARRATOR)
        aliases = [str(a).strip() for a in as_list(c.get("aliases")) if str(a).strip()]
        chars.append({
            "name": name,
            "aliases": aliases,
            "appearance": appearance,
            "portrait_prompt": str(c.get("portrait_prompt") or appearance),
            **{k: entry[k] for k in ("voice", "rate", "pitch", "openai_voice")},
        })
        voices[name] = entry
        for alias in aliases:
            voices[alias] = entry
    if not chars:
        raise ScriptError("characters 为空")
    out = {
        "title": str(data.get("title") or "").strip(),
        "style": style,
        "negative": str(data.get("negative") or "画面中不要出现任何文字、字幕、水印、logo").strip(),
        "narrator": voices["narrator"],
        "characters": chars,
        "locations": [l for l in as_list(data.get("locations")) if isinstance(l, dict)],
        "voices": voices,
        "fix_notes": fix_notes(data),
    }
    return out, with_fixes(f"角色 {len(chars)} 个，场景 {len(out['locations'])} 个", out)


def normalise_novel(data: dict, max_chars: int, chapter_id: str) -> tuple[dict, str]:
    if not isinstance(data, dict):
        raise ScriptError("分镜脚本必须是 JSON 对象")
    shots_in = as_list(data.get("shots"))
    shots = []
    n_lines = 0
    for i, s in enumerate(shots_in):
        if not isinstance(s, dict):
            continue
        prompt = str(s.get("image_prompt") or s.get("prompt") or "").strip()
        lines = []
        for ln in as_list(s.get("lines")):
            if isinstance(ln, str):
                ln = {"speaker": "narrator", "text": ln}
            if not isinstance(ln, dict):
                continue
            speaker = str(ln.get("speaker") or "narrator").strip() or "narrator"
            if speaker in ("旁白", "narration", "Narrator"):
                speaker = "narrator"
            for piece in split_text(ln.get("text"), max_chars):
                lines.append({"speaker": speaker, "text": piece})
        if not prompt or not lines:
            continue
        camera = str(s.get("camera") or "").strip()
        if camera not in CAMERAS:
            camera = CAMERAS[len(shots) % len(CAMERAS)]
        shots.append({
            "id": f"s{len(shots) + 1:03d}",
            "image_prompt": prompt,
            "characters": [str(c) for c in as_list(s.get("characters"))],
            "location": str(s.get("location") or ""),
            "camera": camera,
            "motion": bool(s.get("motion")),
            "motion_prompt": str(s.get("motion_prompt") or ""),
            "lines": lines,
        })
        n_lines += len(lines)
    if not shots:
        raise ScriptError("没有可用镜头（每个镜头需要 image_prompt 和至少一句 lines）")
    chars = sum(len(l["text"]) for s in shots for l in s["lines"])
    out = {
        "chapter_id": str(data.get("chapter_id") or chapter_id),
        "title": str(data.get("title") or "").strip(),
        "shots": shots,
        "fix_notes": fix_notes(data),
    }
    est = chars / 4.2  # ~4.2 汉字/秒
    return out, with_fixes(f"{len(shots)} 个镜头 / {n_lines} 句 / {chars} 字，预计 {est / 60:.1f} 分钟", out)


def normalise_cast(data: dict) -> tuple[dict, str]:
    if not isinstance(data, dict):
        raise ScriptError("cast 必须是 JSON 对象")
    prof = data.get("professor") or {}
    parrot = data.get("parrot") or {}
    if not isinstance(prof, dict) or not isinstance(parrot, dict):
        raise ScriptError("professor / parrot 必须是对象")
    out = {
        "show_title": str(data.get("show_title") or "老教授和鹦鹉").strip(),
        "professor": {
            "name": str(prof.get("name") or "老教授").strip(),
            "persona": str(prof.get("persona") or "").strip(),
            "image_prompt": str(prof.get("image_prompt") or "").strip(),
            **voice_entry(prof, DEFAULT_PROFESSOR),
        },
        "parrot": {
            "name": str(parrot.get("name") or "鹦鹉").strip(),
            "persona": str(parrot.get("persona") or "").strip(),
            "image_prompt": str(parrot.get("image_prompt") or "").strip(),
            **voice_entry(parrot, DEFAULT_PARROT),
        },
        "background": {"image_prompt": str((data.get("background") or {}).get("image_prompt") or "").strip()},
    }
    out["voices"] = {
        "professor": {k: out["professor"][k] for k in ("voice", "rate", "pitch", "openai_voice")},
        "parrot": {k: out["parrot"][k] for k in ("voice", "rate", "pitch", "openai_voice")},
    }
    out["fix_notes"] = fix_notes(data)
    return out, with_fixes(f"{out['professor']['name']} & {out['parrot']['name']}", out)


SPEAKER_MAP = {
    "professor": "professor", "教授": "professor", "老教授": "professor", "prof": "professor",
    "parrot": "parrot", "鹦鹉": "parrot", "bird": "parrot",
}


def normalise_parrot(data: dict, max_chars: int, episode_id: str, cast: dict | None) -> tuple[dict, str]:
    if not isinstance(data, dict):
        raise ScriptError("节目脚本必须是 JSON 对象")
    names = {}
    if cast:
        names[cast.get("professor", {}).get("name", "")] = "professor"
        names[cast.get("parrot", {}).get("name", "")] = "parrot"
    lines = []
    for ln in as_list(data.get("lines")):
        if not isinstance(ln, dict):
            continue
        raw = str(ln.get("speaker") or "").strip()
        speaker = SPEAKER_MAP.get(raw.lower(), SPEAKER_MAP.get(raw, names.get(raw)))
        if speaker is None:
            continue
        card = str(ln.get("card") or "").strip()[:24]
        for j, piece in enumerate(split_text(ln.get("text"), max_chars)):
            lines.append({
                "id": f"l{len(lines) + 1:03d}",
                "speaker": speaker,
                "text": piece,
                "emotion": str(ln.get("emotion") or ""),
                "card": card if j == 0 else "",
            })
    if len(lines) < 4:
        raise ScriptError("对白少于 4 句，或 speaker 不是 professor/parrot")
    speakers = {l["speaker"] for l in lines}
    if speakers != {"professor", "parrot"}:
        raise ScriptError("对白必须同时包含 professor 和 parrot")
    chars = sum(len(l["text"]) for l in lines)
    out = {
        "episode_id": str(data.get("episode_id") or episode_id),
        "title": str(data.get("title") or "").strip() or "世事知识",
        "lines": lines,
        "summary_points": [str(p) for p in as_list(data.get("summary_points"))][:6],
        "sources_note": str(data.get("sources_note") or ""),
        "fact_notes": [str(n) for n in as_list(data.get("fact_notes"))],
        "fix_notes": fix_notes(data),
    }
    return out, with_fixes(f"{len(lines)} 句 / {chars} 字，预计 {chars / 4.2 / 60:.1f} 分钟", out)


# ---------------------------------------------------------------- main
def check_cast_against_source(bible: dict, source: Path) -> None:
    """Reject a cast the visual director invented: every character (by name or an
    alias) must occur in the novel material it was given."""
    text = source.read_text(encoding="utf-8") if source.is_file() else ""
    if not text.strip():
        raise ScriptError(f"小说资料为空（{source}）：视觉总监没有拿到原著，拒绝凭空设定角色")
    missing = [c["name"] for c in bible["characters"]
               if not any(n and n in text for n in [c["name"], *c.get("aliases", [])])]
    if missing:
        raise ScriptError("以下角色在原著资料中找不到，可能是凭空编造：" + "、".join(missing))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", required=True, choices=["bible", "novel", "cast", "parrot"])
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--max-chars", type=int, default=32)
    ap.add_argument("--id", default="", help="chapter_id / episode_id fallback")
    ap.add_argument("--cast", default="", help="cast.json, used by --kind parrot to map names")
    ap.add_argument("--source", default="", help="--kind bible: source excerpt every character must appear in")
    args = ap.parse_args()

    src = Path(args.input)
    if not src.is_file():
        print(f"<script_out>找不到 {src}</script_out>")
        print(f"missing input: {src}", file=sys.stderr)
        return 1
    try:
        data = lenient_json(src.read_text(encoding="utf-8"))
        if args.kind == "bible":
            out, summary = normalise_bible(data)
            if args.source:
                check_cast_against_source(out, Path(args.source))
        elif args.kind == "novel":
            out, summary = normalise_novel(data, args.max_chars, args.id)
        elif args.kind == "cast":
            out, summary = normalise_cast(data)
        else:
            cast = None
            if args.cast and Path(args.cast).is_file():
                cast = json.loads(Path(args.cast).read_text(encoding="utf-8"))
            out, summary = normalise_parrot(data, args.max_chars, args.id, cast)
    except (json.JSONDecodeError, ScriptError) as exc:
        print(f"<script_out>{args.kind} 校验失败：{exc}</script_out>")
        print(f"invalid {args.kind}: {exc}", file=sys.stderr)
        return 1

    dst = Path(args.out) if args.out else src
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"<script_out>{args.kind} 通过：{summary} → {dst}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
