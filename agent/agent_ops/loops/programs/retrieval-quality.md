# Retrieval Quality Loop

## Goal

Improve WillFate retrieval readiness without touching live databases, book files, memory files, or runtime answer code.

## Scope

Allowed:

- `./agent\agent_ops`
- read-only inspection of `./agent\tests`
- read-only inspection of `./agent\fortune_agents`

Forbidden:

- `~/.willfate/memory_store`
- `~/.willfate/books`
- `~/.willfate\bridge`
- live retrieval code outside a separately approved implementation plan

## Metric

Primary metric: `quick_score.score` from:

```powershell
python .\agent_ops\tools\quick_score.py --suite quick --json
```

Higher is better.

## Verify

The verification command must complete without calling `ask`, `chat`, external MCP tools, Neo4j, or `codex-local`.

## Guard

```powershell
python .\agent_ops\tools\okf_lint.py --json
```

Guard must pass before keeping any agent-ops documentation change.

## Stop

Stop when the quick score is 100, or when three consecutive scoped edits fail to improve the score.

