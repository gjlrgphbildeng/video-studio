---
name: ops_package
description: 市场运营组：校验发布方案，切竖屏切条（带钩子标题）、按平台比例出封面、写发布文案与排期表
author: video-studio
version: 0.1.0
---

## 用途
市场运营组：校验发布方案，切竖屏切条（带钩子标题）、按平台比例出封面、写发布文案与排期表

## 类型与参数
- script_type: python
- argv: `--dir DIR --out-dir DIR`
- 工作目录：Workflow 共享 workspace

## 读写
读 DIR/kit.json、DIR/source.json；写 clips/、covers/、publish_kit.md、publish_kit.json、publish_calendar.csv

## 输出
<WF_VAR>publish_kit:...</WF_VAR>

## 副作用与重试
本地计算，无外部接口调用；已存在的切条与封面会复用，可安全重试。
