---
name: check_script
description: 校验并规范化 Agent 输出的 JSON（视觉圣经 / 分镜 / 角色设定 / 节目脚本）
author: video-studio
version: 0.1.0
---

## 用途
校验并规范化 Agent 输出的 JSON（视觉圣经 / 分镜 / 角色设定 / 节目脚本）

## 类型与参数
- script_type: python
- argv: `--kind bible|novel|cast|parrot --input PATH [--out PATH] [--id ID] [--cast assets/cast/cast.json] [--max-chars 32]`
- 工作目录：Workflow 共享 workspace（所有相对路径基于它）

## 读写
读写 --input（原地规范化）

## 输出
无 WF_VAR；script_out 给出镜头数、字数和预计时长

## 副作用与重试
无外部副作用，幂等，可自动重试
