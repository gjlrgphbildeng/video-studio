---
name: voice_cues
description: 声音驱动表情：分析每句配音的音量节奏，生成口型、眨眼、挑眉、点头和听者反应的逐帧时间线；小说线还把语气写成镜头的表情提示与重音节拍
author: video-studio
version: 0.1.0
---

## 用途
放在配音之后、生图/渲染之前。把声音变成表演：

| 线索 | 来源 | 用在哪里 |
|---|---|---|
| 口型 0/1/2 | 逐帧音量包络（带迟滞，防止闪烁） | 节目：教授嘴型 / 鹦鹉喙张合 |
| 眨眼 | 优先放在停顿处，间隔 1.6–4 秒 | 节目：说话者与听者 |
| 挑眉 | 重音（局部能量峰值）、问句末尾、情绪为惊讶/好奇 | 节目：教授眉毛 / 鹦鹉冠羽竖起 |
| 点头 | 隔一个重音一次、陈述句末尾 | 节目：说话者；听者对重音随机回应 |
| voice_expression | 每镜语速、能量、重音密度、问句/感叹句 | 小说：追加到生图提示词（表情与情绪） |
| voice_beats | 每镜重音时刻 | 小说：渲染时镜头轻推（punch-in） |

配音为静音占位（VS_MOCK）时，按文字节奏合成包络，流程照样可演示。

## 语气词·微表情仓库
同目录 `expression_library.json` 为内置仓库，与工作区 `assets/expressions/custom.json` 合并（同名覆盖、新条目追加）。
台词中的语气词按仓库映射为微表情，在该词被说出的帧开始播放；听者按 `listener` 反应。cues.json 每句输出
mouth / eyes / brow / head 与 l_ 前缀的听者通道（逐帧数字串）以及 events 列表。详见插件 docs/expression-library.md。

## 类型与参数
- script_type: python
- argv: `--script PATH --audio-dir DIR [--annotate-shots] [--library-override assets/expressions/custom.json]`
  或 `--export-library PATH`（导出合并后的仓库并退出）
- 环境：VIDEO_FPS, FFMPEG_BIN

## 读写
读 DIR/timings.json 与各句音频；写 DIR/cues.json。`--annotate-shots` 时把 voice_expression / voice_beats 写回 script.json。

## 输出
无 WF_VAR；script_out 汇总眨眼、挑眉次数和写入表情提示的镜头数。

## 副作用与重试
纯本地计算，幂等，可安全重试。

## 自带素材的表情图
节目渲染需要表情图才能做口型：`assets/cast/expressions/{professor|parrot}_m{0-2}_e{0-1}_b{0-1}.png`
（m = 嘴/喙 闭·半开·全开，e = 睁眼·闭眼，b = 常态·挑眉；12 张同尺寸透明 PNG）。
内置形象会自动生成；没有表情图时渲染回退为跳动动画。
