---
name: image_gen
description: 生成镜头画面、角色定妆图或节目角色素材；OpenAI 兼容图片接口；节目可用内置卡通形象
author: video-studio
version: 0.1.0
---

## 用途
生成镜头画面、角色定妆图或节目角色素材；OpenAI 兼容图片接口；节目可用内置卡通形象

## 类型与参数
- script_type: python
- argv: `--mode shots|portraits|cast|expression-sheet [--script] [--bible] [--cast] [--library] --out-dir DIR [--workers 3] [--builtin] [--builtin-flag 是|否]`
- cast 模式使用内置形象时，额外生成 expressions/ 下每个角色 90 张表情图；expression-sheet 模式渲染仓库预览图
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
写 DIR/*.png；cast 模式不覆盖用户已放置的素材

## 输出
无 WF_VAR

## 副作用与重试
调用付费图片接口；已存在的图片跳过，可安全重试。环境：IMAGE_API_BASE, IMAGE_API_KEY, IMAGE_MODEL, IMAGE_SIZE, VIDEO_WIDTH, VIDEO_HEIGHT, FONT_FILE, VS_MOCK
