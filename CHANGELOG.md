# Changelog

All notable changes to **WillFate** are documented in this file.

## [0.1.0] - 2026-11-30

### Added (`main` core branch)
- **Multi-Host Skills (`willfate` + `willfate-fortune-router`)** with one-command installer (`python willfate_cli.py setup`) supporting Claude Code, Codex, Antigravity, WorkBuddy, Cursor, and DSH, plus universal `AGENTS.md` and `CLAUDE.md` workspace guides.
- **Unified 22-Tool Stdio MCP Server (`python willfate_cli.py mcp`)**:
  - **16 deterministic chart calculation tools**: `bazi`, `bazi_dayun`, `bazi_pillars_resolve`, `ziwei`, `ziwei_horoscope`, `ziwei_flying_star`, `astrology`, `astrology_advanced` (secondary progression & solar return), `qimen`, `liuyao`, `meihua`, `daliuren`, `xiaoliuren`, `taiyi`, `almanac`, and `tarot`, with `saveAs` local chart caching.
  - **6 zero-start local memory & calibration tools**: `willfate_doctor`, `willfate_warmstart`, `willfate_profile_get`, `willfate_profile_ingest`, `willfate_memory_search`, and `willfate_reading_log`.
- **Local-First Long-Term Memory Engine (`~/.willfate`)**: dual SQLite FTS5 + sparse TF-IDF vector stores (`personal_memory.db` & `books.db`), cold-start profile onboarding, strict separation between objective facts and divination conclusions, post-hoc reading calibration ledger, and optional fail-open Neo4j graph layer.
- **Comprehensive Zero-PII Test Suite**: 635+ automated unit and chart-runtime integration tests running in an isolated empty environment.

### Added (`web-ui` optional branch)
- Optional local browser workbench (`bridge/server.py`) providing read-only graph memory exploration, daily journaling, personal notes, and reading history views with auto-generated first-boot local credentials.
