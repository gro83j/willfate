# Cleanup policy

Test data cleanup is scoped by `test_run_id`.

Default test run:

```text
test-2026-05-04-zhangsan
```

Neo4j cleanup:

```cypher
MATCH ()-[r {test_run_id: "test-2026-05-04-zhangsan"}]-()
DELETE r;

MATCH (n {test_run_id: "test-2026-05-04-zhangsan"})
DETACH DELETE n;
```

Command:

```powershell
python .\studio_agent.py graph-cleanup-test-run --test-run-id test-2026-05-04-zhangsan --dry-run
python .\studio_agent.py graph-cleanup-test-run --test-run-id test-2026-05-04-zhangsan
```

The dry-run output includes `cleanup_condition`. `none` means no nodes or
relationships matched the scoped `test_run_id`; do not run the write cleanup
as a substitute for investigation.

Historical cleanup dry-run:

```powershell
python .\studio_agent.py graph-cleanup-test-run --test-run-id <historical-test-run-id> --dry-run
```

For historical data, review the returned label and relationship counts first.
Only run the destructive command when all matched data belongs to that test
namespace.

## Orphan Book policy

Do not directly delete orphan `Book` nodes during graph cleanup. A `Book` can
represent read-only catalog state that temporarily has no `Passage` edge after
partial ingestion or evidence repair. First mark it for review:

```cypher
MATCH (b:Book)
WHERE NOT (b)--()
SET b.cleanup_status = 'marked_orphan_review',
    b.cleanup_reason = 'orphan_book_pending_passage_or_catalog_review',
    b.ingestion_status = 'pending_passage_link',
    b.review_policy = 'retain_catalog_do_not_delete',
    b.updated_at = datetime(),
    b.cleanup_marked_at = coalesce(b.cleanup_marked_at, datetime())
RETURN count(b) AS marked_orphan_books;
```

After review confirms it is test-only or invalid catalog residue, use a
separate scoped cleanup plan. Keep formal book-library cleanup separate from
`test_run_id` cleanup.

## Orphan AgentMode policy

An orphan `AgentMode` is a mode catalog node with no `Session -[:USED_MODE]->`
relationship. If the orphan mode is a known cleanup/test placeholder and has
no relationships, it can be deleted after explicit user confirmation:

```cypher
MATCH (m:AgentMode {name: 'Cleanup'})
WHERE NOT (m)--()
WITH collect(m) AS modes
FOREACH (mode IN modes | DETACH DELETE mode)
RETURN size(modes) AS deleted_orphan_agent_modes;
```

If the mode may be reused later, mark it `status = 'retired'` and keep it out
of Browser views instead of deleting it.

SQLite memories, JSONL logs, and daily session logs are not deleted by this graph cleanup command. If tests write to those stores, cleanup must be handled by separate scoped tools or documented as retained audit logs.
