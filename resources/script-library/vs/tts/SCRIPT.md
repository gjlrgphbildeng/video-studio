---
name: tts
description: 逐句配音并记录时长；Edge（默认）或 OpenAI 兼容接口；VS_MOCK 时生成静音占位
author: video-studio
version: 0.1.0
---

## 用途
逐句配音并记录时长；Edge（默认）或 OpenAI 兼容接口；VS_MOCK 时生成静音占位

## 类型与参数
- script_type: python
- argv: `--script PATH --voices visual_bible.json|cast.json --out-dir DIR`
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
写 DIR/*.mp3 与 DIR/timings.json

## 输出
<WF_VAR>audio_seconds:N</WF_VAR>

## 副作用与重试
调用 TTS 服务；已生成的句子跳过，可安全重试。环境：TTS_PROVIDER, TTS_API_BASE, TTS_API_KEY, TTS_MODEL, VS_MOCK, FFMPEG_BIN
