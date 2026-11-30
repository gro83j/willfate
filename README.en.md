# WillFate

[![CI](https://github.com/gro83j/willfate/actions/workflows/ci.yml/badge.svg)]([https://github.com/gro83j/willfate/actions/workflows/ci.yml](https://github.com/gro83j/willfate/actions/workflows/ci.yml))
[![Python](https://img.shields.io/badge/python-%3E%3D3.10-blue.svg)](pyproject.toml)
[![Node](https://img.shields.io/badge/node-%3E%3D20-339933.svg)](agent/external/taibu-runtime/package.json)
[![MCP](https://img.shields.io/badge/MCP-22%20tools-6366f1.svg)](#22-unified-mcp-tools)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> [中文文档](README.md) · [CHANGELOG](CHANGELOG.md) · [Optional Local Web Workbench (`web-ui` branch)](#optional-branch-local-web--graph-memory-workbench-web-ui)

**WillFate** is a **local-first** Chinese metaphysics chart engine, classical corpus retriever, zero-start personal long-term memory, and practical growth companion framework. Connect it to **Claude Code, Codex, Antigravity, WorkBuddy, Cursor, DSH**, or any local AI agent via **Skills + a 22-tool stdio MCP Server + CLI**.

![WillFate Architecture and Dual-Track Workflow](assets/workflow.svg)

---

## Why WillFate?

1. **Zero LLM Chart-Math Hallucination**: LLMs routinely miscalculate solar terms, Four Pillars (BaZi), true solar time, Zi Wei Dou Shu star placements, and astrological house cusps. WillFate delegates all calculations to **16 deterministic local tools** and caches verified charts under `~/.willfate/charts/`.
2. **Zero-Start, 100% Private Local Memory (`~/.willfate/`)**: Ships with **zero pre-populated personal data**. Every user starts from a clean slate: cold-start onboarding builds your profile on first chat, and subsequent sessions run a single warm-start briefing combining your facts ledger, communication preferences, cached charts, and recent reading logs.
3. **Strict Fact-vs-Inference Separation & 4-Step Evidence Chain**:
   - **User-stated objective facts** are indexed in `personal_memory.db` and `primary_profile_facts.md`; **divination conclusions** are logged separately in `~/.willfate/readings/` for post-hoc reality calibration.
   - Dual-track routing cleanly separates the **Metaphysics Reading Track** (`Signal -> Timing Trigger -> Domain -> Narrowest Supported Outcome`) from the **Practical Growth & Companion Track** (actionable habits, anti-procrastination, and weekly reviews).

---

## Quick Start

Requires **Python ≥ 3.10** and **Node.js ≥ 20**.

```bash
git clone https://github.com/gro83j/willfate.git
cd willfate

# 1. Install minimal core Python dependency (SQLite FTS5, sparse TF-IDF & MCP use stdlib)
pip install -r requirements.txt

# 2. Initialize clean ~/.willfate databases & install the 16-tool Node chart runtime
python willfate_cli.py init --install-runtime
python willfate_cli.py doctor

# 3. Install Skills into your AI host(s) (claude / codex / antigravity / workbuddy / cursor / dsh / auto / all)
python willfate_cli.py setup --host auto
```

Register the unified 22-tool MCP server in your AI host:

```bash
# Claude Code one-liner
claude mcp add willfate -- python /abs/path/to/willfate/willfate_cli.py mcp
```

```json
{
  "mcpServers": {
    "willfate": {
      "command": "python",
      "args": ["/abs/path/to/willfate/willfate_cli.py", "mcp"]
    }
  }
}
```

Then open your AI assistant and say `willfate` — your first session guides cold-start profile creation, and every future session picks up right where you left off.

---

## 22 Unified MCP Tools

- **6 Local Memory, Warmstart & Calibration Tools**:
  `willfate_doctor` · `willfate_warmstart` · `willfate_profile_get` · `willfate_profile_ingest` · `willfate_memory_search` · `willfate_reading_log`
- **16 Deterministic Metaphysics & Astrology Tools** (all support `saveAs` local chart caching):
  `bazi` · `bazi_dayun` · `bazi_pillars_resolve` · `ziwei` · `ziwei_horoscope` · `ziwei_flying_star` · `astrology` · `astrology_advanced` · `qimen` · `liuyao` · `meihua` · `daliuren` · `xiaoliuren` · `taiyi` · `almanac` · `tarot`

---

## Bring Your Own Classical Book Corpus

No copyrighted books are bundled in this repository. Drop your own `.txt`, `.md`, `.pdf`, `.epub`, or `.docx` classics into `~/.willfate/books/` (or `$WILLFATE_HOME/books/`) and run:

```bash
python willfate_cli.py ingest-books
```

---

## Optional Branch: Local Web & Graph Memory Workbench (`web-ui`)

The `main` branch stays lightweight for AI-agent workflows. If you also want the standalone local browser UI (interactive graph-memory viewer, daily journal, notes, and reading archive), switch to the `web-ui` branch:

```bash
git fetch origin web-ui
git checkout web-ui
python bridge/server.py
```

---

## Testing & Disclaimer

```bash
cd agent
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 WILLFATE_CHART_RUNTIME_INTEGRATION=1 python -m pytest -q
```

**Disclaimer**: WillFate is designed for cultural exploration, symbolic self-reflection, and personal productivity review. Outputs are probabilistic/symbolic perspectives and **must never replace licensed medical, psychological, legal, or financial advice**.

## License

[MIT License](LICENSE) · Third-party open-source notices in [NOTICE](NOTICE).
