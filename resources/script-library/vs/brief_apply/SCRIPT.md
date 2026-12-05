---
name: brief_apply
description: 总制片人 → 各部门：校验立项/策划 JSON，输出 WF_VAR，写各部门要求与每期策划文件
author: video-studio
version: 0.1.0
---

## 用途
总制片人 → 各部门：校验立项/策划 JSON，输出 WF_VAR，写各部门要求与每期策划文件

## 类型与参数
- script_type: python
- argv: `--kind novel|series --input plan/brief.json|plan/series.json [--cast-dir assets/cast]`
- 工作目录：Workflow 共享 workspace

## 读写
改写计划文件为规范格式；写 plan/notes_script.md、plan/notes_production.md、plan/notes_ops.md；series 另写 plan/episodes/{期号}.json

## 输出
novel：start_chapter、end_chapter、compression、style_hint、max_motion、project_title；series：episode_ids、cast_ready、project_title

## 副作用与重试
本地计算，无外部接口调用；已存在的切条与封面会复用，可安全重试。
