# Destiny Studio Graph V1

This directory contains the Neo4j graph layer for the Destiny Studio Agent.

V1 scope:

- Subject isolation for `user:primary`, `test:zhangsan`, and `test:lisi`.
- Mode routing for chat, mentoring, destiny reading, evidence tracing, graph audit, cleanup, and fallback.
- Claim, Evidence, Passage, Feedback, ResponseStyle, and MemorySummary graph hooks.
- Book vector store adapter placeholders with explicit unavailable fallback.
- Smoke tests for routing, feedback calibration, graph fallback, vector fallback, and cleanup scope.

The graph layer is fail-open. If Neo4j or the book vector store is unavailable, the main `ask` flow must continue and report status instead of fabricating evidence.

Useful commands:

```powershell
cd ./agent
python .\studio_agent.py graph-health
python .\studio_agent.py graph-smoke
python .\studio_agent.py graph-cleanup-test-run --test-run-id test-2026-05-04-zhangsan --dry-run
```

Neo4j service preparation is documented in `docs/operation.md`. Do not start a Docker container if Docker's data root is on C: or D: without explicit approval.

