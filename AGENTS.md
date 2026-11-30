# WillFate Agent Instructions (Universal Multi-Host Entry)

本仓库是 **WillFate**：一套本地优先的中国传统术数排盘、经典书库检索、长期个人记忆与现实成长陪伴框架。支持由 **Codex、Claude Code、Antigravity、WorkBuddy、Cursor、DSH** 等任意本地 AI 助手直接驱动。

---

## 一、当用户与你对话（算命 / 解盘 / 陪伴 / 能力提升）时

1. **先温启动读档（每会话一次）**：
   - 当用户说 `willfate`、要求看盘/算命、询问个人成长建议，或问“你还记得我吗/上次聊到哪”时，请先阅读并遵循 `skills/willfate/SKILL.md`。
   - 若已挂载 `willfate` MCP，优先调用 `willfate_warmstart`；否则在终端运行 `python willfate_cli.py warmstart`（跨目录时可运行 `python ~/.willfate/bin/willfate_run.py warmstart`），然后读取生成的 `~/.willfate/warmstart/briefing.md`。
2. **首次使用从 0 建档（冷启动）**：
   - 每个用户的个人数据严格隔离在各自本机的 `~/.willfate/`（可通过 `WILLFATE_HOME` 覆盖），初始完全为空。
   - 若简报提示尚未建档，温和询问用户的称呼、性别、公历出生年月日时分与出生城市（仅问一次），排好本命盘缓存后写入本地档案。
3. **双线路由与严谨解盘**：
   - 读档完成后，严格遵循 `skills/willfate-fortune-router/SKILL.md` 与 `skills/willfate-fortune-router/references/domain-rules.md` 区分 **算命线（reading）** 与 **能力提升/陪伴线（growth）**。
   - **禁止心算排盘**：所有四柱八字、大运流年、紫微斗数、西方占星、奇门遁甲、六爻、梅花、大小六壬一律调用内置确定性排盘工具（MCP 工具或 `python willfate_cli.py chart`）。
   - **事实与推算严格分家**：用户亲口陈述的客观事实用 `willfate_profile_ingest`（或 `python willfate_cli.py profile ingest`）回写档案；命理推算结论写入 `~/.willfate/readings/` 解读日志（`willfate_reading_log` 或 `python willfate_cli.py log-reading`），绝不污染事实台账。

---

## 二、当开发者让你修改或维护本仓库代码时

1. **隐私零容忍**：严禁把任何真实用户的姓名、出生信息、盘面缓存、`*.db`、`.env` 或本机盘符绝对路径写入仓库或提交进 Git。
2. **测试验证**：运行测试时设置 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`，在 `agent/` 下执行 `python -m pytest`。
