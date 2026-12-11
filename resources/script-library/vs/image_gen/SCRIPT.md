---
name: image_gen
description: 生成镜头画面、角色定妆图或节目角色素材；OpenAI 兼容图片接口或 Seedream；镜头可附带定妆图做参考；节目可用内置卡通形象
author: video-studio
version: 0.1.0
---

## 用途
生成镜头画面、角色定妆图或节目角色素材；OpenAI 兼容图片接口或 Seedream；镜头可附带定妆图做参考；节目可用内置卡通形象

## 类型与参数
- script_type: python
- argv: `--mode shots|portraits|cast|expression-sheet [--script] [--bible] [--cast] [--library] --out-dir DIR [--portraits meta/portraits] [--workers 3] [--builtin] [--builtin-flag 是|否]`
- cast 模式使用内置形象时，额外生成 expressions/ 下每个角色 90 张表情图；expression-sheet 模式渲染仓库预览图
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
shots 模式读取 `--portraits` 下的 `NN_角色名.png`（编号与视觉圣经角色顺序一致），作为出场角色的参考图（IMAGE_USE_PORTRAITS 关闭时不读）；镜头的 `location` 与视觉圣经 `locations[].name` 同名时，把该场景的 `look` 加进提示词；该场景写了 `ref`（工作区内一张定稿场景图的路径）时，把它作为最后一张参考图发送，要求建筑结构、左右位置和间距、周围环境与它一致、不照搬其中人物（IMAGE_USE_LOCATION_REFS 关闭时不发）；画面文字按 IMAGE_PROP_TEXT：exact 时把 image_prompt 里「」中的文字（及 props_text）逐字写进画面、其余模糊，出图后 OCR 核对，不对重画至多 IMAGE_TEXT_RETRIES 次，仍不对则保留最接近的一张并报错；同一处文字出现次数多于「」里写的次数（如表格栏目名重复）也算不通过；单个可读汉字也会列入 extra 供人工确认。结果写入 DIR/text_check.json。blur 时一律模糊。
写 DIR/*.png；cast 模式不覆盖用户已放置的素材

## 输出
无 WF_VAR

## 副作用与重试
调用付费图片接口；已存在的图片跳过，可安全重试。环境：IMAGE_PROVIDER, IMAGE_API_BASE, IMAGE_API_KEY, IMAGE_MODEL, IMAGE_SIZE, IMAGE_USE_PORTRAITS, IMAGE_USE_LOCATION_REFS, IMAGE_PROP_TEXT, IMAGE_TEXT_RETRIES, VIDEO_WIDTH, VIDEO_HEIGHT, FONT_FILE, VS_MOCK
