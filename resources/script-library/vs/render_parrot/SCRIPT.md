---
name: render_parrot
description: 渲染《老教授和鹦鹉》单集：说话者跳动、黑板关键词卡、片头与“划重点”片尾
author: video-studio
version: 0.1.0
---

## 用途
渲染《老教授和鹦鹉》单集：说话者跳动、黑板关键词卡、片头与“划重点”片尾

## 类型与参数
- script_type: python
- argv: `--script PATH --cast-dir assets/cast --audio-dir DIR --out episodes/ID/episode.mp4`
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
写 episode.mp4 / episode.srt / cover.png 与 render/ 缓存

## 输出
<WF_VAR>episode_file:...</WF_VAR>

## 副作用与重试
本地计算；可安全重试。需要 ffmpeg
