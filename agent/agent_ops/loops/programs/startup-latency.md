# Startup Latency Loop

## Goal

Prepare a future path for short-loop scoring that does not pay the cost of initializing the full `DestinyStudioAgentSystem`.

## Scope

Allowed:

- `./agent\agent_ops\tools`
- `./agent\agent_ops\reports`

Read-only:

- `./agent\studio_agent.py`
- `./agent\fortune_agents`

Forbidden:

- live command dispatch changes
- bridge changes
- memory or book writes

## Metric

Primary metric: `duration_ms` from:

```powershell
python .\agent_ops\tools\quick_score.py --suite quick --json
```

Lower is better, with a hard ceiling of 30000 ms for this phase.

## Verify

The quick score command must return JSON and must not import `fortune_agents.orchestrator`.

## Guard

`quick_score.py` and `okf_lint.py` must pass the read-only syntax check inside:

```powershell
python .\agent_ops\tools\quick_score.py --suite quick --json
```

## Stop

Stop once quick scoring is stable under 30 seconds and returns a nonzero score.
