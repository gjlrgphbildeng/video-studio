---
name: split_chapters
description: 把小说切成逐章文件并输出章节列表；也可导入 bishu-novel 工作区的 story/*/chapter.md
author: video-studio
version: 0.1.0
---

## 用途
把小说切成逐章文件并输出章节列表；也可导入 bishu-novel 工作区的 story/*/chapter.md

## 类型与参数
- script_type: python
- argv: `--input source/novel.txt --out-dir source/chapters [--start 1] [--end 0] [--digest cache/bible_source.md]`
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
读 --input 或 story/；写 source/chapters/NNNN.md 与可选 digest

## 输出
<WF_VAR>chapter_ids:[...]</WF_VAR>

## 副作用与重试
幂等
