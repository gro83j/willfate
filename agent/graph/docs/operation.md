# Graph operation

## Ports

- HTTP: `http://localhost:7474`
- Bolt: `bolt://localhost:7687`

## Local data directories

```text
./agent\graph\neo4j-data
./agent\graph\neo4j-logs
./agent\graph\neo4j-import
./agent\graph\neo4j-plugins
```

## Docker deployment command

Before running Docker, check Docker's data root. If it is on C: or D:, ask for approval before starting the container.

```powershell
docker info --format '{{.DockerRootDir}}'
```

If the data root is acceptable, start Neo4j with F: mounts:

```powershell
docker run --name destiny-neo4j `
  -p 7474:7474 -p 7687:7687 `
  --env-file ./agent\graph\config\neo4j.env `
  -v ./agent\graph\neo4j-data:/data `
  -v ./agent\graph\neo4j-logs:/logs `
  -v ./agent\graph\neo4j-import:/var/lib/neo4j/import `
  -v ./agent\graph\neo4j-plugins:/plugins `
  neo4j:5-community
```

Then run:

```powershell
python .\studio_agent.py graph-health
python .\studio_agent.py graph-init
python .\studio_agent.py graph-smoke
```

## Memory governance commands

Refresh bounded, deterministic `MemorySummary` nodes for a subject. Use
`--dry-run` first to inspect summary types and source ids without writing:

```powershell
python .\studio_agent.py graph-summary-refresh --subject-id user:primary --dry-run
python .\studio_agent.py graph-summary-refresh --subject-id user:primary
```

Audit sampled `Claim` governance without printing raw claim text by default:

```powershell
python .\studio_agent.py graph-claim-audit --subject-id user:primary --limit 20
```

Only use `--include-text` for local manual review. It returns a short
`text_preview`, not the full claim:

```powershell
python .\studio_agent.py graph-claim-audit --subject-id user:primary --limit 20 --include-text
```

After refreshing summaries, run:

```powershell
python .\studio_agent.py graph-health
```

`graph-health` reports `memory_summary_coverage`. It distinguishes candidate
summary types from source-backed expected summary types. For `user:primary`,
candidate types are:

```text
profile_summary
preference_summary
correction_summary
divination_fact_summary
emotional_pattern_summary
reading_preference_summary
```

Only source-backed types are required for a clean health result. If no
`ReadingPreference` or `LearningGoal` source is connected to `user:primary`,
`reading_preference_summary` is not required and should not be generated as an
empty summary.

## Neo4j Browser health views

The current local target is Neo4j 5 Community. In Neo4j Browser, use these
read-only views before and after governance cleanup. They return counts and
status only; do not add `RETURN n.text`, `Session.question`, `Session.reply`,
`Passage.text`, or other raw content fields to audit screenshots.

Current compatibility view:

```cypher
MATCH (n)
WITH count(n) AS nodes
MATCH ()-[r]->()
RETURN nodes, count(r) AS relationships;
```

```cypher
MATCH (n)
UNWIND labels(n) AS label
RETURN label, count(*) AS count
ORDER BY label;
```

```cypher
MATCH ()-[r]->()
RETURN type(r) AS relationship_type, count(r) AS count
ORDER BY relationship_type;
```

Governance-after-cleanup view:

```cypher
CALL () {
  MATCH (f:Feedback) WHERE NOT (f)--()
  RETURN count(f) AS orphan_feedback
}
CALL () {
  MATCH (f:Feedback) WHERE coalesce(f.subject_id, '') = ''
  RETURN count(f) AS feedback_missing_subject_id
}
CALL () {
  MATCH (b:Book) WHERE NOT (b)--()
  RETURN count(b) AS orphan_book
}
CALL () {
  MATCH (p:Person)-[r:ASKS_ABOUT]->(p)
  RETURN count(r) AS self_asks_about
}
CALL () {
  MATCH (c:Claim)
  WITH properties(c) AS props
  WHERE coalesce(props['claim_type'], '') = '' OR coalesce(props['evidence_status'], '') = ''
  RETURN count(*) AS claim_missing_type_or_evidence_status
}
CALL () {
  MATCH (c:Claim) WHERE NOT (c)-[:SUPPORTED_BY]->(:Evidence)
  RETURN count(c) AS claim_without_evidence
}
CALL () {
  MATCH (m)
  WHERE 'MemorySummary' IN labels(m)
  RETURN count(m) AS memory_summary_count
}
RETURN *;
```

BirthProfile active governance:

```cypher
MATCH (p:Person)-[:HAS_BIRTH_PROFILE]->(b:BirthProfile)
WHERE coalesce(b.status, '') = 'active'
RETURN p.subject_id AS subject_id, count(b) AS active_profiles
ORDER BY active_profiles DESC, subject_id;
```

Vector/fulltext index status:

```cypher
SHOW INDEXES
YIELD name, type, labelsOrTypes, properties, state, populationPercent
WHERE type IN ['VECTOR', 'FULLTEXT']
RETURN name, type, labelsOrTypes, properties, state, populationPercent
ORDER BY type, name;
```

## Neo4j Browser memory views

Use parameterized, bounded views instead of expanding all neighbors from
`user:primary`.

```cypher
:param subject_id => 'user:primary';
```

Primary profile with active and archived BirthProfile records:

```cypher
MATCH path = (:Person {subject_id: $subject_id})-[:HAS_BIRTH_PROFILE]->(b:BirthProfile)
RETURN path
ORDER BY coalesce(b.status, ''), b.birth_profile_id
LIMIT 20;
```

BirthProfile governance table:

```cypher
MATCH (:Person {subject_id: $subject_id})-[:HAS_BIRTH_PROFILE]->(b:BirthProfile)
RETURN b.birth_profile_id AS birth_profile_id,
       labels(b) AS labels,
       b.status AS status,
       b.active_key AS active_key,
       b.birth_date AS birth_date,
       b.birth_time AS birth_time,
       b.true_solar_time AS true_solar_time,
       b.final_hour_pillar AS final_hour_pillar,
       b.birth_place AS birth_place
ORDER BY coalesce(b.status, ''), b.birth_profile_id;
```

Recent session-to-claim flow:

```cypher
MATCH (p:Person {subject_id: $subject_id})-[:ASKED_IN]->(s:Session)
WITH p, s
ORDER BY s.created_at DESC
LIMIT 12
OPTIONAL MATCH path = (p)-[:ASKED_IN]->(s)-[:GENERATED_CLAIM]->(:Claim)
RETURN path
LIMIT 40;
```

Claim evidence chain:

```cypher
MATCH (c:Claim {subject_id: $subject_id})
WITH c
ORDER BY c.created_at DESC
LIMIT 12
OPTIONAL MATCH path = (c)-[:SUPPORTED_BY]->(:Evidence)-[:CITES_PASSAGE]->(:Passage)-[:FROM_BOOK]->(:Book)
RETURN path
LIMIT 80;
```

Claim governance table:

```cypher
MATCH (c:Claim {subject_id: $subject_id})
RETURN c.claim_id AS claim_id,
       c.claim_type AS claim_type,
       c.evidence_status AS evidence_status,
       c.memory_scope AS memory_scope,
       c.weight AS weight,
       c.status AS status,
       c.confidence AS confidence,
       substring(coalesce(c.text, ''), 0, 120) AS text_preview
ORDER BY c.created_at DESC
LIMIT 30;
```

Long-term normalized Claim view:

```cypher
MATCH (c:Claim {subject_id: $subject_id})
WHERE coalesce(c.status, '') = 'active'
  AND (
    coalesce(c.memory_scope, '') = 'long_term'
    OR coalesce(c.source_type, '') = 'claim_normalization_v2'
  )
OPTIONAL MATCH path = (c)-[:DERIVED_FROM|REPLACES]->()
RETURN c, path
ORDER BY coalesce(c.weight, 0.0) DESC, c.updated_at DESC
LIMIT 80;
```

Default prompt-visible normalized Claim view:

```cypher
MATCH (c:Claim {subject_id: $subject_id})
WHERE coalesce(c.status, '') = 'active'
  AND (
    coalesce(c.memory_scope, '') = 'long_term'
    OR coalesce(c.source_type, '') = 'claim_normalization_v2'
  )
WITH c, properties(c) AS props
WITH c, props,
     CASE
       WHEN coalesce(props['prompt_visibility'], '') <> '' THEN props['prompt_visibility']
       WHEN coalesce(props['sensitivity_class'], '') IN ['sensitive', 'highly_sensitive'] THEN 'contextual'
       WHEN coalesce(props['claim_type'], '') IN ['interpretation', 'dream_self_report', 'symbolic_material', 'risk_boundary'] THEN 'contextual'
       ELSE 'default'
     END AS prompt_visibility
WHERE prompt_visibility = 'default'
OPTIONAL MATCH path = (c)-[:DERIVED_FROM|REPLACES]->()
RETURN c, path
ORDER BY coalesce(props['weight'], 0.0) DESC, props['updated_at'] DESC
LIMIT 80;
```

Archived long session-summary Claim review:

```cypher
MATCH (c:Claim {subject_id: $subject_id})
WHERE coalesce(c.memory_scope, '') = 'session_archive'
RETURN c.claim_id AS claim_id,
       c.normalization_status AS normalization_status,
       c.archive_policy AS archive_policy,
       c.evidence_status AS evidence_status,
       c.weight AS weight,
       size(coalesce(c.text, '')) AS text_length,
       substring(coalesce(c.text, ''), 0, 120) AS text_preview
ORDER BY text_length DESC
LIMIT 30;
```

Feedback correction view:

```cypher
MATCH (f:Feedback {subject_id: $subject_id})
WHERE coalesce(f.polarity, '') <> 'neutral'
   OR NOT coalesce(f.action, '') IN ['', 'none']
   OR NOT coalesce(f.label, '') IN ['', 'none']
OPTIONAL MATCH path1 = (:Session)-[:HAS_FEEDBACK]->(f)
OPTIONAL MATCH path2 = (f)-[:SUPPORTS|DISPUTES]->(:Claim)
RETURN path1, path2
LIMIT 80;
```

MemorySummary view:

```cypher
MATCH (m:MemorySummary {subject_id: $subject_id})
WHERE coalesce(m.status, 'active') = 'active'
OPTIONAL MATCH path = (m)-[:SUMMARIZES|DERIVED_FROM|REPLACES]->()
RETURN m, path
LIMIT 80;
```

MemoryTopic Browser view:

```cypher
MATCH (p:Person {subject_id: $subject_id})-[:HAS_MEMORY_TOPIC]->(t:MemoryTopic)
OPTIONAL MATCH path1 = (p)-[:HAS_MEMORY_TOPIC]->(t)<-[:ABOUT_TOPIC]-(c:Claim)
OPTIONAL MATCH path2 = (t)<-[:SUMMARIZES_TOPIC]-(m:MemorySummary)
RETURN path1, path2
LIMIT 160;
```

MemoryTopic counts without exposing raw text:

```cypher
MATCH (:Person {subject_id: $subject_id})-[:HAS_MEMORY_TOPIC]->(t:MemoryTopic)
OPTIONAL MATCH (c:Claim)-[:ABOUT_TOPIC]->(t)
OPTIONAL MATCH (m:MemorySummary)-[:SUMMARIZES_TOPIC]->(t)
WITH t, count(DISTINCT c) AS claims, count(DISTINCT m) AS summaries,
     collect(DISTINCT c.prompt_visibility) AS claim_visibility
RETURN t.topic_key AS topic,
       claims,
       summaries,
       claim_visibility
ORDER BY t.sort_order;
```

SessionBucket Browser view:

```cypher
MATCH path = (:Person {subject_id: $subject_id})-[:HAS_SESSION_BUCKET]->(:SessionBucket)-[:CONTAINS_SESSION]->(:Session)
RETURN path
LIMIT 120;
```

SessionBucket consistency:

```cypher
MATCH (:Person {subject_id: $subject_id})-[:ASKED_IN]->(s:Session)
OPTIONAL MATCH (b:SessionBucket {subject_id: $subject_id})-[:CONTAINS_SESSION]->(s)
WITH s, count(b) AS bucket_count
WHERE bucket_count <> 1
RETURN count(s) AS sessions_not_in_exactly_one_bucket;
```

ProfilePerspective reference view:

```cypher
MATCH path = (:Person {subject_id: $subject_id})-[:HAS_PROFILE_PERSPECTIVE]->(:ProfilePerspective)-[:DERIVED_FROM]->(:BirthProfile)
RETURN path
LIMIT 40;
```

Local Neo4j memory-vector query for low-risk Claim recall:

```cypher
CALL db.index.vector.queryNodes('claim_memory_embedding_local_v1', 50, $queryEmbedding)
YIELD node AS c, score
WHERE c.subject_id = $subject_id
  AND coalesce(c.status, '') = 'active'
  AND coalesce(c.memory_scope, '') = 'long_term'
  AND coalesce(c.prompt_visibility, '') = 'default'
  AND coalesce(c.sensitivity_class, '') = 'normal'
RETURN c.claim_id AS claim_id,
       c.claim_type AS claim_type,
       substring(coalesce(c.text, ''), 0, 160) AS text_preview,
       score
ORDER BY score DESC
LIMIT 8;
```

Vector leak check:

```cypher
MATCH (n)
WHERE (n:Book OR n:Passage)
  AND any(k IN keys(n) WHERE toLower(k) CONTAINS 'embedding' OR toLower(k) CONTAINS 'vector')
RETURN labels(n) AS labels, count(*) AS count;
```

Governance review items:

```cypher
CALL () {
  MATCH (b:Book)
  WHERE NOT (b)--()
  RETURN collect({
    label: 'Book',
    id: b.book_id,
    cleanup_status: b.cleanup_status,
    ingestion_status: b.ingestion_status,
    review_policy: b.review_policy,
    status: b.status
  }) AS books
}
CALL () {
  MATCH (m:AgentMode)
  WHERE NOT (m)--()
  RETURN collect({
    label: 'AgentMode',
    id: m.name,
    cleanup_status: m.cleanup_status,
    status: m.status
  }) AS modes
}
RETURN books + modes AS review_items;
```

## Fail-open policy

The graph layer must not crash the main chat flow. If Neo4j is unavailable, the adapter returns `available=false` and the main response continues without long-term graph writes.
