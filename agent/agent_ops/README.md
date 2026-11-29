# WillFate Agent Ops

This directory is the only write zone for the current WillFate capability-upgrade work.

## Allowed Write Zone

All new artifacts for this phase must stay under:

```text
./agent\agent_ops
```

Allowed subdirectories:

- `sources/`: short research summaries and source maps. Do not store full article copies.
- `wiki/`: OKF-lite / LLM-wiki style project knowledge.
- `cheatsheets/`: hard constraints, routing tables, and invariant checklists.
- `loops/`: autoresearch-style goals, metrics, guards, and stop conditions.
- `tools/`: read-only scoring and linting scripts.
- `reports/`: generated audit reports. Reports must not contain private records.

## Forbidden Write Zones

Do not write from this phase into:

- `~/.willfate\bridge`
- `~/.willfate/memory_store`
- `~/.willfate/books`
- `./agent\fortune_agents`
- `./agent\graph`
- compatibility paths such as `./bridge`, `./agent`, or `~/.willfate`
- global Codex skills or global agent configuration

## Privacy Boundary

Never copy raw birth data, private family samples, personal DOCX content, relationship image prompts, raw chat logs, admin notes, payment data, risk records, database rows, or graph database contents into this directory.

Sources in `sources/` should be summarized as reusable methods, not archived as full text.

## Validation

Run these from `./agent`:

```powershell
python .\agent_ops\tools\quick_score.py --suite static --json
python .\agent_ops\tools\quick_score.py --suite quick --json
python .\agent_ops\tools\okf_lint.py --json
```

The tools are read-only. They do not initialize `DestinyStudioAgentSystem`, do not call `ask` or `chat`, and do not start `codex-local`.

