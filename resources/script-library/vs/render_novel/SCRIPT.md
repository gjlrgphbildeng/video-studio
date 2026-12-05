---
name: render_novel
description: 把一章渲染为成片：静帧运镜或视频片段 + 配音 + 硬字幕 + 片头标题卡
author: video-studio
version: 0.1.0
---

## 用途
把一章渲染为成片：静帧运镜或视频片段 + 配音 + 硬字幕 + 片头标题卡

## 类型与参数
- script_type: python
- argv: `--script PATH --audio-dir DIR --images-dir DIR [--clips-dir DIR] --out video/NNNN/episode.mp4`
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
写 episode.mp4 / episode.srt 与 render/ 缓存

## 输出
<WF_VAR>episode_file:...</WF_VAR>

## 副作用与重试
本地计算；按输入哈希缓存镜头，可安全重试。需要 ffmpeg
