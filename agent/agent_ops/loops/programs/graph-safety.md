# Graph Safety Loop

## Goal

Make graph-memory safety expectations explicit enough that future agents preserve subject isolation and Claim/Evidence governance.

## Scope

Allowed:

- `./agent\agent_ops\cheatsheets`
- `./agent\agent_ops\wiki`
- `./agent\agent_ops\reports`

Read-only:

- `./agent\graph`
- `./agent\tests`

Forbidden:

- Neo4j data and logs
- `~/.willfate/memory_store`
- `./agent\fortune_agents`

## Metric

Primary metric: all graph-safety checks inside `quick_score.py --suite static` must pass.

Higher is better.

## Verify

```powershell
python .\agent_ops\tools\quick_score.py --suite static --json
```

## Guard

`agent_ops` must not contain raw birth data, private family samples, DOCX contents, database files, or graph exports.

## Stop

Stop when all graph-safety invariants and privacy checks pass.

