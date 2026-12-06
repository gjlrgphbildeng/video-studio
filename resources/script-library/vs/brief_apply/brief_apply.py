#!/usr/bin/env python3
"""Executive producer -> departments: validate the producer's plan and hand it down.

--kind novel   plan/brief.json  (novel project brief)
    emits WF_VARs start_chapter, end_chapter, compression, style_hint, max_motion, project_title
--kind series  plan/series.json (explainer series plan)
    writes plan/episodes/{episode_id}.json for every episode,
    emits WF_VARs episode_ids (JSON list), cast_ready (是/否), project_title

Both kinds write the producer's instructions for each department, which the
department workflows inject into their agents (empty files are fine):
    plan/notes_script.md      剧本组
    plan/notes_production.md  视频生产组
    plan/notes_ops.md         市场运营组
and rewrite the plan file in canonical form.

Usage:
  python brief_apply.py --kind novel --input plan/brief.json
  python brief_apply.py --kind series --input plan/series.json --cast-dir assets/cast
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ALIASES = {
    "bilibili": "bilibili", "b站": "bilibili", "哔哩哔哩": "bilibili",
    "douyin": "douyin", "抖音": "douyin",
    "shipinhao": "shipinhao", "视频号": "shipinhao", "微信视频号": "shipinhao",
    "xiaohongshu": "xiaohongshu", "小红书": "xiaohongshu",
    "youtube": "youtube",
    "kuaishou": "kuaishou", "快手": "kuaishou",
}


class PlanError(Exception):
    pass


def lenient_json(raw: str):
    text = raw.strip().lstrip("﻿")
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```\s*$", "", text)
    start = text.find("{")
    if start > 0:
        text = text[start:]
    text = text.replace("“", '"').replace("”", '"')
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    end = text.rfind("}")
    return json.loads(text[: end + 1] if end > 0 else text)


def platforms(raw) -> list[str]:
    out = []
    for p in raw if isinstance(raw, list) else [raw]:
        key = ALIASES.get(str(p or "").strip().lower())
        if key and key not in out:
            out.append(key)
    return out or ["bilibili", "douyin"]


def as_int(value, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(float(str(value).strip()))))
    except (TypeError, ValueError):
        return default


def notes(value) -> str:
    if isinstance(value, list):
        return "\n".join(f"- {v}" for v in value if str(v).strip())
    return str(value or "").strip()


def release_lines(value) -> str:
    """Render brief.release_plan (list of batches, dict or plain text) as bullet lines."""
    if isinstance(value, dict):
        value = [value]
    if isinstance(value, list):
        rows = []
        for b in value:
            if isinstance(b, dict):
                when = b.get("publish_date") or b.get("date") or ""
                what = b.get("chapters") or b.get("episodes") or ""
                batch = f"第{b['batch']}批" if b.get("batch") not in (None, "") else "一批"
                rows.append(f"- {batch}：{what or '—'}，发布日期 {when or '未定'}")
            elif str(b).strip():
                rows.append(f"- {b}")
        return "\n".join(rows)
    return f"- {value}" if str(value or "").strip() else ""


def write_notes(plan: dict, title: str) -> None:
    Path("plan").mkdir(exist_ok=True)
    for key, file, dept in (("notes_for_script", "notes_script.md", "剧本组"),
                            ("notes_for_production", "notes_production.md", "视频生产组"),
                            ("notes_for_ops", "notes_ops.md", "市场运营组")):
        body = notes(plan.get(key))
        if file == "notes_ops.md" and release_lines(plan.get("release_plan")):
            # The ops strategist only sees notes_ops.md, so the approved schedule must travel with it.
            body = (body + "\n\n" if body else "") + ("## 立项已批准的发布排期（必须遵守，不得自行改期）\n\n"
                                                      + release_lines(plan.get("release_plan")))
        Path("plan", file).write_text(f"# 总制片人给{dept}的要求（{title}）\n\n{body or '（无特别要求）'}\n", encoding="utf-8")


def apply_novel(plan: dict) -> tuple[dict, list[str], str]:
    title = str(plan.get("project_title") or "").strip()
    if not title:
        raise PlanError("缺少 project_title")
    start = as_int(plan.get("chapter_start"), 1, 1, 100000)
    end = as_int(plan.get("chapter_end"), 0, 0, 100000)
    if end and end < start:
        raise PlanError(f"chapter_end({end}) 小于 chapter_start({start})")
    compression = str(plan.get("compression") or "标准")
    if compression not in ("精简", "标准", "完整"):
        compression = "标准"
    out = {
        **plan,
        "project_title": title,
        "platforms": platforms(plan.get("platforms")),
        "chapter_start": start,
        "chapter_end": end,
        "compression": compression,
        "style_hint": str(plan.get("style_hint") or "电影感厚涂插画，光影细腻，色调统一"),
        "max_motion": as_int(plan.get("max_motion"), 0, 0, 12),
    }
    write_notes(out, title)
    vars_ = [
        f"<WF_VAR>project_title:{title}</WF_VAR>",
        f"<WF_VAR>start_chapter:{start}</WF_VAR>",
        f"<WF_VAR>end_chapter:{end}</WF_VAR>",
        f"<WF_VAR>compression:{compression}</WF_VAR>",
        f"<WF_VAR>style_hint:{out['style_hint'].replace(chr(10), ' ')}</WF_VAR>",
        f"<WF_VAR>max_motion:{out['max_motion']}</WF_VAR>",
    ]
    rng = f"第{start}–{end}章" if end else f"第{start}章起全部"
    return out, vars_, f"《{title}》立项：{rng}，{compression}改编，动态镜头每章≤{out['max_motion']}，平台 {'/'.join(out['platforms'])}"


def apply_series(plan: dict, cast_dir: Path) -> tuple[dict, list[str], str]:
    title = str(plan.get("series_title") or plan.get("project_title") or "").strip()
    if not title:
        raise PlanError("缺少 series_title")
    episodes = []
    for i, ep in enumerate(plan.get("episodes") or []):
        if not isinstance(ep, dict) or not str(ep.get("topic") or "").strip():
            continue
        eid = re.sub(r"[^A-Za-z0-9_-]", "", str(ep.get("episode_id") or "")) or f"e{len(episodes) + 1:03d}"
        if any(e["episode_id"] == eid for e in episodes):
            eid = f"{eid}_{i + 1}"
        episodes.append({
            "episode_id": eid,
            "topic": str(ep["topic"]).strip(),
            "angle": str(ep.get("angle") or ""),
            "hook": str(ep.get("hook") or ""),
            "target_minutes": as_int(ep.get("target_minutes"), 5, 1, 30),
            "publish_date": str(ep.get("publish_date") or ""),
        })
    if not episodes:
        raise PlanError("episodes 为空（每期需要 topic）")
    out = {**plan, "series_title": title, "platforms": platforms(plan.get("platforms")), "episodes": episodes}
    folder = Path("plan/episodes")
    folder.mkdir(parents=True, exist_ok=True)
    for ep in episodes:
        (folder / f"{ep['episode_id']}.json").write_text(json.dumps(
            {**ep, "series_title": title, "audience": plan.get("audience", "大众")}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    write_notes(out, title)
    ready = all((cast_dir / n).exists() for n in ("cast.json", "bg.png", "professor.png", "parrot.png"))
    vars_ = [
        f"<WF_VAR>project_title:{title}</WF_VAR>",
        f"<WF_VAR>episode_ids:{json.dumps([e['episode_id'] for e in episodes])}</WF_VAR>",
        f"<WF_VAR>cast_ready:{'是' if ready else '否'}</WF_VAR>",
    ]
    return out, vars_, f"《{title}》策划：{len(episodes)} 期（{episodes[0]['topic']} …），角色{'已就绪' if ready else '待定妆'}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", required=True, choices=["novel", "series"])
    ap.add_argument("--input", required=True)
    ap.add_argument("--cast-dir", default="assets/cast")
    args = ap.parse_args()
    src = Path(args.input)
    try:
        plan = lenient_json(src.read_text(encoding="utf-8"))
        if not isinstance(plan, dict):
            raise PlanError("计划必须是 JSON 对象")
        out, vars_, summary = apply_novel(plan) if args.kind == "novel" else apply_series(plan, Path(args.cast_dir))
    except (OSError, json.JSONDecodeError, PlanError) as exc:
        print(f"<script_out>制片计划无效：{exc}</script_out>")
        print(str(exc), file=sys.stderr)
        return 1
    src.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n".join(vars_))
    print(f"<script_out>{summary}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
