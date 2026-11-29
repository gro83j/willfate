# External Corpus Governance

This document defines the P2-only boundary for external corpus work. It is a
governance placeholder for future offline evaluation and RAG experiments; it
does not authorize downloading, importing, indexing, or persisting any external
dataset.

## Scope

- `fortune_agents/external_corpus_governance.py` provides pure-stdlib manifest
  helpers for external corpus policy checks.
- External corpora must stay in isolated `external/...` namespaces until the
  main agent explicitly integrates and gates them.
- No external corpus may enter `personal_memory`.
- This P2 work must not modify chart verification, orchestration, live
  evaluation, LLM routing, or graph schema files.

The Renhuai offline adapter is handled separately in
`graph/docs/renhuai_offline_adapter.md`. That adapter uses the upstream source
code as an executable chart method. It is not authorization to download or
ingest the 518k sample corpus.

## Corpus Rules

### Renhuai 518k Samples

The Renhuai 518,000-sample corpus is limited to P2 offline evaluation, retrieval
experiments, performance tests, regression checks, and aggregate error analysis.

It must not be used as interpretation truth. It must not be treated as a
canonical answer set, book citation, or evidence source for user-facing destiny
readings. It must not enter `personal_memory`, and it must not be directly
loaded into `books.db` or Neo4j. Any future ingestion proposal needs a separate
manifest, provenance review, license review, and main-agent integration gate.

Default storage policy:

- `may_enter_personal_memory=false`
- `may_enter_books_db=false`
- `may_enter_neo4j=false`
- `storage_namespace=external/renhuai/samples`

### patterns.ts

`patterns.ts` is rule and explanation code. It can inform rule registry design,
coverage comparison, and `supervised_experience` candidates.

It is not book evidence. It should not be imported as classical text, passage
evidence, or citation material. Prefer explicit rule registry or supervised
experience records over book-style ingestion.

### Classics Data

Classical text data can only be used when source provenance and license are
verified. Until then, it remains staged external material and must not be mixed
with user memory. Any later `books.db` or Neo4j route must retain source,
license, release, and passage-level provenance.

### Yuan Design Material

Yuan material has no verified license in this P2 scope. It is design reference
only. It must not be ingested, indexed as evidence, used as truth labels, or
loaded into `personal_memory`, `books.db`, or Neo4j.

## Manifest Contract

Required fields:

- `source_name`
- `source_url`
- `license`
- `source_commit_or_release`
- `corpus_type`
- `storage_namespace`
- `may_enter_personal_memory`
- `may_enter_books_db`
- `may_enter_neo4j`
- `provenance_notes`

Supported `corpus_type` values are `samples`, `patterns`, `classics`, and
`yuan_design`.

`may_enter_personal_memory` must always be `false`. For `samples` and
`yuan_design`, both `may_enter_books_db` and `may_enter_neo4j` must also be
`false`. For `patterns`, `may_enter_books_db` must be `false` because rules are
not book evidence.

## Prompt Summary Use

Before an external corpus is mentioned in a prompt, eval log, or retrieval
experiment, summarize the manifest with `summarize_manifest_for_prompt()`. The
summary should make clear what the corpus may be used for, what it cannot be
used for, and that it cannot enter `personal_memory`.
