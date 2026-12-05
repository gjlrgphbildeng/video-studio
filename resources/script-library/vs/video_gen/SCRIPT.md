---
name: video_gen
description: 可选：把标记 motion=true 的关键镜头送到任意“提交-轮询”式视频接口
author: video-studio
version: 0.1.0
---

## 用途
可选：把标记 motion=true 的关键镜头送到任意“提交-轮询”式视频接口

## 类型与参数
- script_type: python
- argv: `--script PATH --images-dir DIR --out-dir DIR [--max-shots 4] [--duration 5] [--strict]`
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
写 DIR/{shot}.mp4 与 DIR/state.json

## 输出
无 WF_VAR

## 副作用与重试
付费；任务 ID 先落盘再轮询，重试只续查不重复提交。失败镜头回退为静帧。环境：VIDEO_PROVIDER 及 VIDEO_* 系列
