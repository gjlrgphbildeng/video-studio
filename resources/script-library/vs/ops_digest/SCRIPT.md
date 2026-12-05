---
name: ops_digest
description: 市场运营组：为发布策划整理成片摘要（标题、时长、章节时间轴、带时间戳字幕）
author: video-studio
version: 0.1.0
---

## 用途
市场运营组：为发布策划整理成片摘要（标题、时长、章节时间轴、带时间戳字幕）

## 类型与参数
- script_type: python
- argv: `--kind novel|episode [--id 期号] [--video PATH] --out-dir DIR`
- 工作目录：Workflow 共享 workspace

## 读写
读成片、srt、chapters、plan；写 DIR/digest.md 与 DIR/source.json（含封面素材路径）

## 输出
无 WF_VAR

## 副作用与重试
本地计算，无外部接口调用；已存在的切条与封面会复用，可安全重试。
