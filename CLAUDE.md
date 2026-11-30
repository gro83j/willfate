# CLAUDE.md — WillFate Workspace Guide

请直接遵循仓库根目录 `AGENTS.md` 中的全部路由与安全准则：

- **用户求测 / 解盘 / 复盘 / 成长陪伴**：
  1. 先按 `skills/willfate/SKILL.md` 执行一次温启动（MCP 调 `willfate_warmstart` 或终端跑 `python willfate_cli.py warmstart`），新用户按冷启动引导从零建立 `~/.willfate/` 本地档案。
  2. 再按 `skills/willfate-fortune-router/SKILL.md` 路由到「算命线」或「能力提升线」；排盘必须使用内置 16 个确定性工具，严禁大模型心算干支或星曜。
- **代码开发与测试**：
  - 核心引擎位于 `agent/fortune_agents/`，统一入口为 `willfate_cli.py`（含 22 工具 stdio MCP Server）。
  - 提交任何代码前确保在空 `WILLFATE_HOME` 环境下 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest agent/tests agent/graph/evaluation` 全绿且零个人数据残留。
