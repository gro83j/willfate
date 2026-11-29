# Graph schema V1

## Nodes

- `Person`: real user, test subjects, or other people explicitly discussed.
- `TestRun`: named test namespace.
- `IdentityAlias`
- `BirthProfile`
- `MBTIProfile`
- `Preference`
- `Boundary`
- `StableTrait`
- `LifeEvent`
- `TimelineEvent`
- `EmotionalState`
- `SupportNeed`
- `PsychTheme`
- `Goal`
- `Problem`
- `Decision`
- `ActionSuggestion`
- `BaziChart`
- `Pillar`
- `GanZhi`
- `DayMaster`
- `TenGod`
- `FiveElement`
- `LuckCycle`
- `AnnualFlow`
- `ChartClaim`
- `LearningGoal`
- `ReadingSession`
- `ReadingPreference`
- `Book`
- `Passage`
- `Evidence`
- `AgentMode`
- `Session`
- `Claim`
- `Feedback`
- `ResponseStyle`
- `MemorySummary`
- `MemoryTopic`
- `SessionBucket`
- `ProfilePerspective`
- `EvalCase`
- `EvalResult`
- `EvolutionLesson`

## Core relationships

- `(TestRun)-[:HAS_TEST_SUBJECT]->(Person)`
- `(Person)-[:ASKS_ABOUT]->(Person)`
- `(Person)-[:HAS_BIRTH_PROFILE]->(BirthProfile)`
- `(Person)-[:HAS_MBTI]->(MBTIProfile)`
- `(Person)-[:EXPERIENCED_EVENT]->(LifeEvent)`
- `(Person)-[:HAS_TIMELINE_EVENT]->(TimelineEvent)`
- `(Person)-[:EXPRESSED_STATE]->(EmotionalState)`
- `(Person)-[:EXPRESSED_NEED]->(SupportNeed)`
- `(Person)-[:HAS_PSYCH_THEME]->(PsychTheme)`
- `(Person)-[:HAS_GOAL]->(Goal)`
- `(Person)-[:HAS_PROBLEM]->(Problem)`
- `(Person)-[:HAS_LEARNING_GOAL]->(LearningGoal)`
- `(Session)-[:GENERATED_CLAIM]->(Claim)`
- `(Feedback)-[:SUPPORTS]->(Claim)`
- `(Feedback)-[:DISPUTES]->(Claim)`
- `(Claim)-[:SUPPORTED_BY]->(Evidence)`
- `(Claim)-[:DERIVED_FROM]->(Claim|BirthProfile)`
- `(Claim)-[:REPLACES]->(Claim)`
- `(Evidence)-[:CITES_PASSAGE]->(Passage)`
- `(Passage)-[:FROM_BOOK]->(Book)`
- `(MemorySummary)-[:SUMMARIZES]->(Person)`
- `(MemorySummary)-[:DERIVED_FROM]->(BirthProfile|Claim|Feedback|EmotionalState|ReadingPreference|LearningGoal|ResponseStyle|ModeOrderPreference)`
- `(MemorySummary)-[:REPLACES]->(MemorySummary)`
- `(Person)-[:HAS_MEMORY_TOPIC]->(MemoryTopic)`
- `(Claim)-[:ABOUT_TOPIC]->(MemoryTopic)`
- `(MemorySummary)-[:SUMMARIZES_TOPIC]->(MemoryTopic)`
- `(Person)-[:HAS_SESSION_BUCKET]->(SessionBucket)`
- `(SessionBucket)-[:CONTAINS_SESSION]->(Session)`
- `(Person)-[:HAS_PROFILE_PERSPECTIVE]->(ProfilePerspective)`
- `(ProfilePerspective)-[:DERIVED_FROM]->(BirthProfile|ProfileArchive)`
- `(ProfilePerspective)-[:USES_BIRTH_PROFILE]->(BirthProfile)` for future canonical profile writes.

## MemorySummary governance

`MemorySummary` is a bounded derived node for prompt recall and Browser views.
It must not replace source nodes. Source-backed active summary types currently
include:

- `profile_summary`
- `preference_summary`
- `correction_summary`
- `divination_fact_summary`
- `emotional_pattern_summary`
- `reading_preference_summary` when `ReadingPreference` or `LearningGoal`
  sources exist.

Expected fields:

```text
summary_id
subject_id
summary_type
text
source_count
confidence
status
version
sensitivity_class
retention_policy
source_ids_json
created_at
updated_at
```

Use `DERIVED_FROM` for provenance and `REPLACES` when a new summary supersedes
an older active summary. Do not create empty summaries just to satisfy coverage.

## Claim governance

Historical `temporary_session_summary` claims preserve the original answer text
as session archive material. Do not overwrite old `Claim.text` during cleanup.
When a long answer-summary contains durable memory, create a new atomic
`Claim` with:

```text
source_type = "claim_normalization_v2"
memory_scope = "long_term"
status = "active"
sensitivity_class = "normal" | "sensitive" | "highly_sensitive"
prompt_visibility = "default" | "contextual" | "private"
retention_policy = "local_only"
external_export_allowed = false
```

Use `DERIVED_FROM` and `REPLACES` from the new claim to the old historical
claim. Old long session claims can be marked:

```text
memory_scope = "session_archive"
archive_policy = "preserve_original_do_not_overwrite"
normalization_status = "normalized_v2" | "needs_split"
```

No-Evidence claims must use a reviewed non-evidence `evidence_status`, such as
`unverified`, `user_confirmed`, `derived_from_historical_claim`, or
`derived_interpretation`. Do not mark a claim `supported_by_evidence` unless it
has a `SUPPORTED_BY -> Evidence` chain.

`GraphContextBuilder` only includes normalized long-term claims with
`prompt_visibility = "default"` in the ordinary prompt context. If
`prompt_visibility` is absent, `sensitive` / `highly_sensitive` claims and
interpretation/risk/dream claims are treated as `contextual` by default and are
not recalled in the ordinary long-term claim section.

The same default visibility rule applies to `MemorySummary`: ordinary prompt
context only includes summaries whose effective `prompt_visibility` is
`"default"`. Sensitive summaries are `contextual` by default.

## MemoryTopic governance

`MemoryTopic` is a Browser/view and retrieval-domain node. It is not an access
control node and must not decide prompt recall by itself.

Expected fields:

```text
topic_id = "user:primary:<topic_key>"
subject_id
topic_key
title
description
sort_order
status
recall_authority = false
retention_policy = "local_only"
external_export_allowed = false
prompt_visibility = "default"
```

Current primary topic keys:

```text
response_style
local_books_policy
reading_zhuangzi
reading_classics
birth_profile_core
bazi_ziwei_interpretation
relationship_boundary
finance_risk
life_planning_practice
```

Recall remains gated by the connected `Claim`:

```text
Claim.prompt_visibility
Claim.sensitivity_class
Claim.requires_relevance_trigger
```

## SessionBucket governance

`SessionBucket` is a Browser/archive helper. Keep the original
`(Person)-[:ASKED_IN]->(Session)` fact relation for compatibility. A primary
session should belong to exactly one bucket at a given granularity.

Current bucket fields:

```text
bucket_id = "user:primary:session:month:YYYY-MM"
subject_id
granularity = "month"
bucket_month
bucket_start
calendar_basis = "Session.created_at_utc_prefix"
status
retention_policy = "local_only"
external_export_allowed = false
```

## ProfilePerspective governance

`ProfilePerspective` separates future profile-view material from canonical birth
facts. `BirthProfile` should store canonical birth facts only. Ziwei, astrology,
historical calibration, and interpretation-specific material should be written as
profile perspectives.

Legacy mixed profile nodes are preserved. Lightweight `ProfilePerspective`
reference nodes may point at legacy `ProfileArchive` sources, but must not copy
sensitive birth/profile fields.

Profile perspectives default to:

```text
prompt_visibility = "private"
sensitivity_class = "highly_sensitive"
requires_relevance_trigger = true
retention_policy = "local_only"
external_export_allowed = false
```

## Local memory vector policy

Neo4j memory vector is a small local trial only. Do not migrate Book or Passage
chunks into Neo4j vectors.

Current policy:

```text
Claim.memory_embedding_local_v1 only for prompt_visibility="default" and sensitivity_class="normal"
MemoryTopic.memory_embedding_local_v1 only embeds generic topic text
MemorySummary is skipped until explicit desensitization
provider = local_hash_char_ngram_v1
external API = not used
```

## BirthProfile active governance

`BirthProfile` keeps historical records. New active writes set
`active_key = subject_id`; any previous active profile for that subject is
marked `status: "superseded"` and has `active_key` cleared. The unique
constraint on `BirthProfile.active_key` allows only one active profile per
subject while preserving old profiles.

All test nodes and relationships must include:

```text
is_test: true
test_run_id: "test-2026-05-04-zhangsan"
source_prefix: "测试"
```

The stable primary subject is always `user:primary`. Test data must not be written to that subject.
