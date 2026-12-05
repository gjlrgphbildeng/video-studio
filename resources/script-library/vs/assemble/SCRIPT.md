---
name: assemble
description: 把分章成片拼成长视频，输出合并字幕和章节时间轴，可选垫背景音乐
author: video-studio
version: 0.1.0
---

## 用途
把分章成片拼成长视频，输出合并字幕和章节时间轴，可选垫背景音乐

## 类型与参数
- script_type: python
- argv: `--ids '["0001","0002"]' --pattern video/{id}/episode.mp4 [--script-pattern ...] --out output/long.mp4`
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
写 out.mp4 / out.srt / out.chapters.txt

## 输出
<WF_VAR>final_video:...</WF_VAR>

## 副作用与重试
本地计算；可安全重试。环境：BGM_FILE, FFMPEG_BIN
