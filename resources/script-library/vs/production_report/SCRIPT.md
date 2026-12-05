---
name: production_report
description: 汇总生产事实供总制片人验收；把验收意见 JSON 渲染为 Markdown
author: video-studio
version: 0.1.0
---

## 用途
汇总生产事实供总制片人验收；把验收意见 JSON 渲染为 Markdown

## 类型与参数
- script_type: python
- argv: `collect --kind novel|series --plan PATH --out cache/producer/report.md ｜ render --review cache/producer/review.json --out output/producer_review.md`
- 工作目录：Workflow 共享 workspace

## 读写
读 video/、episodes/、output/ 下的产物与 cues；写报告 / 验收意见

## 输出
render 输出 <WF_VAR>producer_verdict:pass|revise|reject</WF_VAR>

## 副作用与重试
本地计算，无外部接口调用；已存在的切条与封面会复用，可安全重试。
