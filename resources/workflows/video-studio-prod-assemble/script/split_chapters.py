#!/usr/bin/env python3
"""Split a novel into per-chapter files and emit the chapter id list.

Sources, in priority order:
  1. --input FILE (txt/md). Chapters are detected by headings such as
     "第12章 …", "第十二回", "Chapter 12" or Markdown "# …".
  2. A bishu-novel workspace: story/{NNNN}/chapter.md
  3. Existing files in --out-dir (re-run after a manual edit)

Writes {out-dir}/{NNNN}.md and prints:
  <WF_VAR>chapter_ids:["0001","0002"]</WF_VAR>

Usage:
  python split_chapters.py --input source/novel.txt --out-dir source/chapters --start 1 --end 0
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HEADING = re.compile(
    r"^\s*(?:#{1,3}\s*)?(?:第[0-9零〇一二三四五六七八九十百千两]+[章回节卷]|chapter\s+\d+|序章|楔子|尾声|番外)[^\n]{0,40}$",
    re.IGNORECASE | re.MULTILINE,
)


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def split_novel(text: str) -> list[tuple[str, str]]:
    text = text.replace("\r\n", "\n")
    marks = list(HEADING.finditer(text))
    if not marks:
        # No headings: chunk by ~3000 chars on paragraph boundaries.
        chunks, buf = [], ""
        for para in text.split("\n"):
            buf += para + "\n"
            if len(buf) >= 3000:
                chunks.append(buf)
                buf = ""
        if buf.strip():
            chunks.append(buf)
        return [(f"第{i + 1}部分", c.strip()) for i, c in enumerate(chunks)]
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        title = m.group(0).strip().lstrip("#").strip()
        body = text[m.end():end].strip()
        if body:
            out.append((title, body))
    return out


def write_digest(path: Path, out_dir: Path, ids: list[str], limit: int) -> None:
    """bishu-novel setting docs (if any) + the opening chapters, capped at `limit` chars."""
    parts = []
    for doc in ("meta/world_foundation.md", "meta/character_profiles.md", "meta/style_profile.md"):
        if Path(doc).is_file():
            parts.append(f"==== {doc} ====\n" + Path(doc).read_text(encoding="utf-8")[: limit // 4])
    budget = limit - sum(len(p) for p in parts)
    for cid in ids:
        if budget <= 0:
            break
        text = (out_dir / f"{cid}.md").read_text(encoding="utf-8")[:budget]
        parts.append(f"==== 正文 {cid} ====\n{text}")
        budget -= len(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n\n".join(parts), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="source/novel.txt")
    ap.add_argument("--out-dir", default="source/chapters")
    ap.add_argument("--start", type=int, default=1, help="first chapter number (1-based)")
    ap.add_argument("--end", type=int, default=0, help="last chapter number, 0 = all")
    ap.add_argument("--digest", default="", help="also write a bounded excerpt for the visual director")
    ap.add_argument("--digest-chars", type=int, default=30000)
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    src = Path(args.input)
    source_desc = ""

    if src.is_file():
        chapters = split_novel(read_text(src))
        for i, (title, body) in enumerate(chapters, 1):
            target = out_dir / f"{i:04d}.md"
            content = f"# {title}\n\n{body}\n"
            if not target.exists() or target.read_text(encoding="utf-8") != content:
                target.write_text(content, encoding="utf-8")
        source_desc = f"{src} 切分出 {len(chapters)} 章"
    else:
        bishu = sorted(Path("story").glob("*/chapter.md")) if Path("story").is_dir() else []
        if bishu:
            for path in bishu:
                num = re.sub(r"\D", "", path.parent.name) or "0"
                target = out_dir / f"{int(num):04d}.md"
                target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            source_desc = f"从 bishu-novel 工作区导入 {len(bishu)} 章"
        else:
            source_desc = f"沿用 {out_dir} 中已有章节"

    ids = sorted(p.stem for p in out_dir.glob("*.md") if p.stem.isdigit())
    ids = [i for i in ids if int(i) >= args.start and (args.end <= 0 or int(i) <= args.end)]
    if not ids:
        print("<script_out>没有找到任何章节：请把小说放到 source/novel.txt，或在 bishu-novel 工作区运行</script_out>")
        print("no chapters found", file=sys.stderr)
        return 1
    if args.digest:
        write_digest(Path(args.digest), out_dir, ids, args.digest_chars)
    print(f"<WF_VAR>chapter_ids:{json.dumps(ids)}</WF_VAR>")
    print(f"<script_out>{source_desc}；本次处理 {len(ids)} 章：{ids[0]}–{ids[-1]}</script_out>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
