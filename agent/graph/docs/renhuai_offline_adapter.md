# Renhuai Offline Adapter

The Renhuai integration is a local, read-only Ziwei chart adapter. It calls the
MIT-licensed `Renhuai123/ziwei-doushu` source clone through a small Node runner
and returns a normalized chart snapshot for comparison against the existing
Iztro MCP output.

It does not download the 518k release samples. It does not ingest external
content into `personal_memory`, `books.db`, or Neo4j.

## Deployment

```powershell
cd ./agent
.\scripts\setup_renhuai_adapter.ps1
```

The script:

- clones `https://github.com/Renhuai123/ziwei-doushu`
- checks out commit `3add64931cc10bcb5ab5696df21ac2fb063ba54d`
- installs a minimal runtime under `external/renhuai-node-runtime`
- installs only `iztro`, `lunar-javascript`, and `typescript`

Optional environment overrides:

- `DESTINY_RENHUAI_ZIWEI=0` disables the adapter.
- `DESTINY_RENHUAI_ZIWEI_PATH` points to a different local source clone.
- `DESTINY_RENHUAI_NODE_MODULES` points to a different minimal Node runtime.
- `DESTINY_RENHUAI_NODE` points to a specific Node executable.

## Checks

```powershell
.\adapters\codex\destiny-codex.ps1 renhuai-health
.\adapters\codex\destiny-codex.ps1 renhuai-profile-chart
.\adapters\codex\destiny-codex.ps1 eval-set
```

When a Ziwei question is verified, `chart_verifier` now runs:

1. Iztro MCP as the primary Ziwei chart source.
2. Renhuai offline adapter as a secondary same-family candidate.
3. `compare_ziwei_snapshots()` to expose field-level matches or conflicts.

If the source clone, Node runtime, or dependencies are missing, the adapter
returns a metadata-only `blocked` snapshot. Blocked snapshots cannot emit chart
facts.
