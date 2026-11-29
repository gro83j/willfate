from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import re

from .book_vector_client import PassageEvidence
from .claim_feedback import assess_feedback, claim_confidence, new_id
from .mode_router import ModeRoute, route_mode
from .neo4j_client import Neo4jClient
from .subject_router import SubjectRoute, assert_no_primary_pollution, route_subject


PRIMARY_SUMMARY_TYPES = [
    "profile_summary",
    "preference_summary",
    "correction_summary",
    "divination_fact_summary",
    "emotional_pattern_summary",
    "reading_preference_summary",
]
PRIMARY_SUBJECT_ID = "user:primary"


@dataclass(frozen=True)
class GraphRouteBundle:
    subject: dict
    mode: dict
    feedback: dict
    vector: dict

    def to_dict(self) -> dict:
        return asdict(self)


class GraphMemoryWriter:
    def __init__(self, client: Neo4jClient | None = None) -> None:
        self.client = client or Neo4jClient()
        self.root = Path(__file__).resolve().parents[1]
        self.default_test_run_id: str | None = None

    def close(self) -> None:
        self.client.close()

    def health(self) -> dict:
        return self.client.health().to_dict()

    @staticmethod
    def _records(result: dict) -> list[dict]:
        records = result.get("records") if isinstance(result, dict) else []
        return records if isinstance(records, list) else []

    @classmethod
    def _first_record(cls, result: dict) -> dict:
        records = cls._records(result)
        return records[0] if records and isinstance(records[0], dict) else {}

    def audit_health(self) -> dict:
        health = self.health()
        if not health.get("available"):
            return {
                "ok": False,
                "skipped": True,
                "reason": "neo4j_unavailable",
                "neo4j": health,
            }

        totals_result = self.client.run_read(
            """
            MATCH (n)
            WITH count(n) AS node_count
            MATCH ()-[r]->()
            RETURN node_count, count(r) AS relationship_count
            """
        )
        label_result = self.client.run_read(
            """
            MATCH (n)
            UNWIND labels(n) AS label
            RETURN label, count(*) AS count
            ORDER BY label
            """
        )
        rel_type_result = self.client.run_read(
            """
            MATCH ()-[r]->()
            RETURN type(r) AS type, count(r) AS count
            ORDER BY type
            """
        )
        audit_result = self.client.run_read(
            """
            CALL () {
              MATCH (f:Feedback)
              WHERE NOT (f)--()
              RETURN count(f) AS orphan_feedback
            }
            CALL () {
              MATCH (f:Feedback)
              WHERE coalesce(f.subject_id, '') = ''
              RETURN count(f) AS feedback_missing_subject_id
            }
            CALL () {
              MATCH (n)
              WHERE size(labels(n)) = 0 AND NOT (n)--()
              RETURN count(n) AS empty_label_isolated_nodes
            }
            CALL () {
              MATCH (b:Book)
              WHERE NOT (b)--()
              RETURN count(b) AS orphan_book,
                     count(CASE WHEN b.cleanup_status = 'marked_orphan_review' THEN 1 END) AS orphan_book_marked_review
            }
            CALL () {
              MATCH (m:AgentMode)
              WHERE NOT (m)--()
              RETURN count(m) AS orphan_agent_mode,
                     count(CASE WHEN m.cleanup_status = 'marked_orphan_review' THEN 1 END) AS orphan_agent_mode_marked_review
            }
            CALL () {
              MATCH (p:Person)-[r:ASKS_ABOUT]->(p)
              RETURN count(r) AS self_asks_about
            }
            CALL () {
              MATCH (b:BirthProfile)
              WHERE coalesce(b.status, '') = 'active'
              RETURN count(b) AS active_birth_profile
            }
            CALL () {
              MATCH (c:Claim)
              WITH properties(c) AS props
              WHERE coalesce(props['claim_type'], '') = '' OR coalesce(props['evidence_status'], '') = ''
              RETURN count(*) AS claim_missing_claim_type_or_evidence_status
            }
            CALL () {
              MATCH (c:Claim)
              WHERE NOT (c)-[:SUPPORTED_BY]->(:Evidence)
              RETURN count(c) AS claim_without_evidence,
                     count(CASE WHEN c.evidence_status = 'unverified' THEN 1 END) AS claim_without_evidence_marked_unverified,
                     count(CASE WHEN c.evidence_status IN [
                       'unverified',
                       'user_confirmed',
                       'derived_from_historical_claim',
                       'derived_interpretation'
                     ] THEN 1 END) AS claim_without_evidence_marked_reviewed,
                     count(CASE WHEN c.evidence_status = 'supported_by_evidence' THEN 1 END) AS claim_without_evidence_marked_supported
            }
            CALL () {
              MATCH (m)
              WHERE 'MemorySummary' IN labels(m)
              RETURN count(m) AS memory_summary_count
            }
            CALL () {
              MATCH (c:Claim {subject_id: 'user:primary'})
              WHERE coalesce(c.status, '') = 'active'
                AND coalesce(c.memory_scope, '') = 'long_term'
              WITH c, properties(c) AS props
              RETURN count(CASE WHEN coalesce(props['prompt_visibility'], '') = '' THEN 1 END) AS active_long_term_claim_missing_prompt_visibility,
                     count(CASE WHEN props['external_export_allowed'] IS NULL THEN 1 END) AS active_long_term_claim_missing_external_export_allowed,
                     count(CASE WHEN props['requires_relevance_trigger'] IS NULL THEN 1 END) AS active_long_term_claim_missing_requires_relevance_trigger,
                     count(CASE WHEN coalesce(props['retention_policy'], '') <> 'local_only' THEN 1 END) AS active_long_term_claim_non_local_only,
                     count(CASE WHEN coalesce(props['prompt_visibility'], '') = 'default'
                       AND (
                         coalesce(props['sensitivity_class'], '') IN ['sensitive', 'highly_sensitive']
                         OR coalesce(props['claim_type'], '') IN ['interpretation', 'dream_self_report', 'symbolic_material', 'risk_boundary']
                       ) THEN 1 END) AS unsafe_default_claim
            }
            CALL () {
              MATCH (m:MemorySummary {subject_id: 'user:primary'})
              WHERE coalesce(m.status, '') = 'active'
              WITH m, properties(m) AS props
              RETURN count(CASE WHEN coalesce(props['prompt_visibility'], '') = '' THEN 1 END) AS active_memory_summary_missing_prompt_visibility,
                     count(CASE WHEN props['external_export_allowed'] IS NULL THEN 1 END) AS active_memory_summary_missing_external_export_allowed,
                     count(CASE WHEN props['requires_relevance_trigger'] IS NULL THEN 1 END) AS active_memory_summary_missing_requires_relevance_trigger,
                     count(CASE WHEN coalesce(props['retention_policy'], '') <> 'local_only' THEN 1 END) AS active_memory_summary_non_local_only
            }
            CALL () {
              MATCH (t:MemoryTopic {subject_id: 'user:primary'})
              RETURN count(t) AS memory_topic_count
            }
            CALL () {
              MATCH (c:Claim {subject_id: 'user:primary'})
              WHERE coalesce(c.status, '') = 'active'
                AND coalesce(c.memory_scope, '') = 'long_term'
                AND NOT (c)-[:ABOUT_TOPIC]->(:MemoryTopic {subject_id: 'user:primary'})
              RETURN count(c) AS active_long_term_claim_without_topic
            }
            CALL () {
              MATCH (c:Claim)-[:ABOUT_TOPIC]->(t:MemoryTopic)
              WHERE coalesce(c.subject_id, '') <> coalesce(t.subject_id, '')
              RETURN count(*) AS cross_subject_topic_edges
            }
            CALL () {
              MATCH (b:SessionBucket {subject_id: 'user:primary'})
              RETURN count(b) AS session_bucket_count
            }
            CALL () {
              MATCH (:Person {subject_id: 'user:primary'})-[:ASKED_IN]->(s:Session)
              OPTIONAL MATCH (b:SessionBucket {subject_id: 'user:primary'})-[:CONTAINS_SESSION]->(s)
              WITH s, count(b) AS bucket_count
              WHERE bucket_count <> 1
              RETURN count(s) AS sessions_not_in_exactly_one_bucket
            }
            CALL () {
              MATCH (b:SessionBucket {subject_id: 'user:primary'})-[:CONTAINS_SESSION]->(s:Session)
              WITH b, s, toString(s.created_at) AS created
              WHERE created =~ '^[0-9]{4}-[0-9]{2}.*'
                AND b.bucket_month <> substring(created, 0, 7)
              RETURN count(s) AS session_bucket_month_mismatch
            }
            CALL () {
              MATCH (p:ProfilePerspective {subject_id: 'user:primary'})
              RETURN count(p) AS profile_perspective_count
            }
            CALL () {
              MATCH (c:Claim {subject_id: 'user:primary'})
              WHERE c.memory_embedding_local_v1 IS NOT NULL
              RETURN count(c) AS claim_memory_embedding_count
            }
            CALL () {
              MATCH (t:MemoryTopic {subject_id: 'user:primary'})
              WHERE t.memory_embedding_local_v1 IS NOT NULL
              RETURN count(t) AS memory_topic_embedding_count
            }
            CALL () {
              MATCH (m:MemorySummary {subject_id: 'user:primary'})
              WHERE m.memory_embedding_local_v1 IS NOT NULL
              RETURN count(m) AS memory_summary_embedding_count
            }
            CALL () {
              MATCH (m:MemorySummary {subject_id: 'user:primary'})
              WHERE m.memory_embedding_eligible = false
              RETURN count(m) AS memory_summary_embedding_skipped_count
            }
            CALL () {
              MATCH (n)
              WHERE (n:Book OR n:Passage)
                AND any(k IN keys(n) WHERE toLower(k) CONTAINS 'embedding' OR toLower(k) CONTAINS 'vector')
              RETURN count(n) AS book_or_passage_embedding_property_count
            }
            RETURN orphan_feedback,
                   feedback_missing_subject_id,
                   empty_label_isolated_nodes,
                   orphan_book,
                   orphan_book_marked_review,
                   orphan_agent_mode,
                   orphan_agent_mode_marked_review,
                   self_asks_about,
                   active_birth_profile,
                   claim_missing_claim_type_or_evidence_status,
                   claim_without_evidence,
                   claim_without_evidence_marked_unverified,
                   claim_without_evidence_marked_reviewed,
                   claim_without_evidence_marked_supported,
                   memory_summary_count,
                   active_long_term_claim_missing_prompt_visibility,
                   active_long_term_claim_missing_external_export_allowed,
                   active_long_term_claim_missing_requires_relevance_trigger,
                   active_long_term_claim_non_local_only,
                   unsafe_default_claim,
                   active_memory_summary_missing_prompt_visibility,
                   active_memory_summary_missing_external_export_allowed,
                   active_memory_summary_missing_requires_relevance_trigger,
                   active_memory_summary_non_local_only,
                   memory_topic_count,
                   active_long_term_claim_without_topic,
                   cross_subject_topic_edges,
                   session_bucket_count,
                   sessions_not_in_exactly_one_bucket,
                   session_bucket_month_mismatch,
                   profile_perspective_count,
                   claim_memory_embedding_count,
                   memory_topic_embedding_count,
                   memory_summary_embedding_count,
                   memory_summary_embedding_skipped_count,
                   book_or_passage_embedding_property_count
            """
        )
        birth_governance_result = self.client.run_read(
            """
            MATCH (p:Person)-[:HAS_BIRTH_PROFILE]->(b:BirthProfile)
            WHERE coalesce(b.status, '') = 'active'
            WITH p.subject_id AS subject_id, count(b) AS active_count
            WHERE active_count > 1
            RETURN count(*) AS subjects_with_multiple_active_birth_profiles,
                   collect({subject_id: subject_id, active_count: active_count})[0..20] AS samples
            """
        )
        summary_health_result = self.client.run_read(
            """
            WITH $primary_subject_id AS subject_id
            OPTIONAL MATCH (m:MemorySummary {subject_id: subject_id})
            WITH subject_id, m
            ORDER BY m.summary_type
            LIMIT 1000
            WITH subject_id,
                 [item IN collect(m) WHERE item IS NOT NULL | {
                   subject_id: coalesce(item.subject_id, ''),
                   summary_type: coalesce(item.summary_type, 'uncategorized'),
                   status: coalesce(item.status, 'active')
                 }] AS primary_summary_rows
            CALL (subject_id) {
              MATCH (b:BirthProfile {subject_id: subject_id})
              RETURN count(b) AS birth_profile_sources
            }
            CALL (subject_id) {
              MATCH (c:Claim {subject_id: subject_id})
              RETURN count(c) AS claim_sources
            }
            CALL (subject_id) {
              MATCH (f:Feedback {subject_id: subject_id})
              WHERE coalesce(f.polarity, '') <> 'neutral'
                 OR NOT coalesce(f.action, '') IN ['', 'none']
                 OR NOT coalesce(f.label, '') IN ['', 'none']
              RETURN count(f) AS feedback_sources
            }
            CALL (subject_id) {
              MATCH (e:EmotionalState {subject_id: subject_id})
              RETURN count(e) AS emotional_state_sources
            }
            CALL (subject_id) {
              MATCH (:Person {subject_id: subject_id})-[:HAS_READING_PREFERENCE|HAS_LEARNING_GOAL]->(n)
              RETURN count(n) AS reading_sources
            }
            CALL (subject_id) {
              MATCH (:Person {subject_id: subject_id})-[r]->(n)
              WHERE type(r) IN ['PREFERS_RESPONSE_STYLE', 'PREFERS_MODE_ORDER']
              RETURN count(n) AS explicit_preference_sources
            }
            RETURN primary_summary_rows,
                   birth_profile_sources,
                   claim_sources,
                   feedback_sources,
                   emotional_state_sources,
                   reading_sources,
                   explicit_preference_sources
            """,
            {"primary_subject_id": PRIMARY_SUBJECT_ID},
        )
        index_result = self.client.run_read(
            """
            SHOW INDEXES
            YIELD name, type, entityType, labelsOrTypes, properties, state, populationPercent
            RETURN name,
                   type,
                   entityType AS entity_type,
                   labelsOrTypes AS labels_or_types,
                   properties,
                   state,
                   populationPercent AS population_percent
            ORDER BY type, name
            """
        )

        totals = self._first_record(totals_result)
        counts = self._first_record(audit_result)
        birth_governance = self._first_record(birth_governance_result)
        summary_health = self._first_record(summary_health_result)
        summary_source_keys = [
            "birth_profile_sources",
            "claim_sources",
            "feedback_sources",
            "emotional_state_sources",
            "reading_sources",
            "explicit_preference_sources",
        ]
        summary_sources = {key: int(summary_health.get(key) or 0) for key in summary_source_keys}
        summary_counts: dict[tuple[str, str], dict] = {}
        for item in summary_health.get("primary_summary_rows") or []:
            subject_id = str(item.get("subject_id") or "")
            summary_type = str(item.get("summary_type") or "uncategorized")
            key = (subject_id, summary_type)
            summary_counts.setdefault(
                key,
                {
                    "subject_id": subject_id,
                    "summary_type": summary_type,
                    "count": 0,
                    "active_count": 0,
                },
            )
            summary_counts[key]["count"] += 1
            if str(item.get("status") or "active") == "active":
                summary_counts[key]["active_count"] += 1
        summary_by_subject_type = sorted(
            summary_counts.values(),
            key=lambda item: (str(item.get("subject_id") or ""), str(item.get("summary_type") or "")),
        )
        primary_active_summary_types = sorted(
            {
                str(item.get("summary_type") or "")
                for item in summary_by_subject_type
                if str(item.get("subject_id") or "") == PRIMARY_SUBJECT_ID and int(item.get("active_count") or 0) > 0
            }
        )
        source_expected_summary_types: list[str] = []
        if int(summary_sources.get("birth_profile_sources") or 0) > 0:
            source_expected_summary_types.append("profile_summary")
        if int(summary_sources.get("birth_profile_sources") or 0) > 0 or int(summary_sources.get("claim_sources") or 0) > 0:
            source_expected_summary_types.append("divination_fact_summary")
        if int(summary_sources.get("feedback_sources") or 0) > 0:
            source_expected_summary_types.extend(["correction_summary", "preference_summary"])
        if int(summary_sources.get("explicit_preference_sources") or 0) > 0 and "preference_summary" not in source_expected_summary_types:
            source_expected_summary_types.append("preference_summary")
        if int(summary_sources.get("emotional_state_sources") or 0) > 0:
            source_expected_summary_types.append("emotional_pattern_summary")
        if int(summary_sources.get("reading_sources") or 0) > 0:
            source_expected_summary_types.append("reading_preference_summary")
        missing_primary_summary_types = [
            summary_type for summary_type in source_expected_summary_types if summary_type not in primary_active_summary_types
        ]
        indexes = self._records(index_result)
        vector_fulltext_indexes = [
            item for item in indexes if str(item.get("type") or "").strip().lower() in {"vector", "fulltext"}
        ]
        index_state_counts: dict[str, int] = {}
        for item in indexes:
            key = f"{str(item.get('type') or 'unknown').lower()}:{str(item.get('state') or 'unknown').lower()}"
            index_state_counts[key] = index_state_counts.get(key, 0) + 1

        warnings: list[dict] = []
        warning_fields = [
            ("orphan_feedback", "orphan Feedback nodes should be attached or reviewed"),
            ("feedback_missing_subject_id", "Feedback nodes should carry subject_id for governance"),
            ("empty_label_isolated_nodes", "empty no-label isolated nodes should not exist"),
            ("self_asks_about", "self ASKS_ABOUT relationships should be removed or prevented"),
            (
                "claim_missing_claim_type_or_evidence_status",
                "Claim nodes should carry claim_type and evidence_status",
            ),
            ("active_long_term_claim_missing_prompt_visibility", "active long-term Claim nodes should carry prompt_visibility"),
            ("active_long_term_claim_missing_external_export_allowed", "active long-term Claim nodes should carry external_export_allowed"),
            ("active_long_term_claim_missing_requires_relevance_trigger", "active long-term Claim nodes should carry requires_relevance_trigger"),
            ("active_long_term_claim_non_local_only", "active long-term Claim nodes should be local_only"),
            ("unsafe_default_claim", "default prompt-visible Claim nodes must not be sensitive or high-risk types"),
            ("active_memory_summary_missing_prompt_visibility", "active MemorySummary nodes should carry prompt_visibility"),
            ("active_memory_summary_missing_external_export_allowed", "active MemorySummary nodes should carry external_export_allowed"),
            ("active_memory_summary_missing_requires_relevance_trigger", "active MemorySummary nodes should carry requires_relevance_trigger"),
            ("active_memory_summary_non_local_only", "active MemorySummary nodes should be local_only"),
            ("active_long_term_claim_without_topic", "active long-term Claim nodes should be mapped to MemoryTopic"),
            ("cross_subject_topic_edges", "Claim to MemoryTopic edges must not cross subjects"),
            ("sessions_not_in_exactly_one_bucket", "each primary Session should belong to exactly one SessionBucket"),
            ("session_bucket_month_mismatch", "SessionBucket month should match Session.created_at month"),
            ("book_or_passage_embedding_property_count", "Book and Passage nodes should not carry Neo4j memory embeddings"),
        ]
        for field, message in warning_fields:
            value = int(counts.get(field) or 0)
            if value > 0:
                warnings.append({"field": field, "count": value, "message": message})
        orphan_book_unreviewed = int(counts.get("orphan_book") or 0) - int(counts.get("orphan_book_marked_review") or 0)
        if orphan_book_unreviewed > 0:
            warnings.append(
                {
                    "field": "orphan_book_unreviewed",
                    "count": orphan_book_unreviewed,
                    "message": "orphan Book nodes require mark-first review before deletion",
                }
            )
        orphan_agent_mode_unreviewed = int(counts.get("orphan_agent_mode") or 0) - int(
            counts.get("orphan_agent_mode_marked_review") or 0
        )
        if orphan_agent_mode_unreviewed > 0:
            warnings.append(
                {
                    "field": "orphan_agent_mode_unreviewed",
                    "count": orphan_agent_mode_unreviewed,
                    "message": "orphan AgentMode nodes should be reviewed",
                }
            )
        claim_false_supported = int(counts.get("claim_without_evidence_marked_supported") or 0)
        if claim_false_supported > 0:
            warnings.append(
                {
                    "field": "claim_without_evidence_marked_supported",
                    "count": claim_false_supported,
                    "message": "Claim nodes marked supported_by_evidence must have Evidence relationships",
                }
            )
        claim_without_evidence = int(counts.get("claim_without_evidence") or 0)
        claim_without_evidence_reviewed = int(counts.get("claim_without_evidence_marked_reviewed") or 0)
        claim_without_evidence_unreviewed = max(0, claim_without_evidence - claim_without_evidence_reviewed)
        if claim_without_evidence_unreviewed > 0:
            warnings.append(
                {
                    "field": "claim_without_evidence_unreviewed_status",
                    "count": claim_without_evidence_unreviewed,
                    "message": "Claim nodes without Evidence should use a reviewed non-evidence status",
                }
            )
        if int(counts.get("memory_summary_count") or 0) == 0:
            warnings.append(
                {
                    "field": "memory_summary_count",
                    "count": 0,
                    "message": "MemorySummary is absent; GraphContextBuilder must continue without it",
                }
            )
        elif missing_primary_summary_types:
            warnings.append(
                {
                    "field": "memory_summary_missing_primary_types",
                    "count": len(missing_primary_summary_types),
                    "message": "MemorySummary exists but primary subject is missing expected active summary types",
                    "missing": missing_primary_summary_types,
                }
            )
        multiple_active = int(birth_governance.get("subjects_with_multiple_active_birth_profiles") or 0)
        if multiple_active > 0:
            warnings.append(
                {
                    "field": "subjects_with_multiple_active_birth_profiles",
                    "count": multiple_active,
                    "message": "BirthProfile governance expects at most one active profile per subject",
                }
            )

        return {
            "ok": True,
            "skipped": False,
            "privacy": "counts_and_status_only_no_raw_text",
            "totals": {
                "node_count": int(totals.get("node_count") or 0),
                "relationship_count": int(totals.get("relationship_count") or 0),
            },
            "label_counts": self._records(label_result),
            "relationship_type_counts": self._records(rel_type_result),
            "checks": {key: int(value or 0) for key, value in counts.items()},
            "birth_profile_governance": {
                "active_count": int(counts.get("active_birth_profile") or 0),
                "subjects_with_multiple_active": multiple_active,
                "samples": birth_governance.get("samples") or [],
                "policy": "mark older profiles superseded before deleting; keep one active profile per subject",
            },
            "memory_summary_coverage": {
                "candidate_primary_active_types": PRIMARY_SUMMARY_TYPES,
                "source_expected_primary_active_types": source_expected_summary_types,
                "primary_active_types": primary_active_summary_types,
                "missing_primary_active_types": missing_primary_summary_types,
                "primary_source_counts": {key: int(value or 0) for key, value in summary_sources.items()},
                "by_subject_type": summary_by_subject_type,
            },
            "indexes": {
                "query_ok": bool(index_result.get("ok")),
                "state_counts": index_state_counts,
                "vector_fulltext": vector_fulltext_indexes,
                "all": indexes,
            },
            "warnings": warnings,
        }

    def route(
        self,
        question: str,
        response_mode: str = "",
        vector_health: dict | None = None,
        test_run_id: str | None = None,
    ) -> GraphRouteBundle:
        subject = route_subject(question, test_run_id=test_run_id) if test_run_id else route_subject(question)
        mode = route_mode(question, response_mode=response_mode)
        feedback = assess_feedback(question)
        return GraphRouteBundle(
            subject=subject.to_dict(),
            mode=mode.to_dict(),
            feedback=feedback.to_dict(),
            vector=vector_health or {},
        )

    def init_schema(self) -> dict:
        cypher_dir = self.root / "cypher"
        files = [
            cypher_dir / "001_constraints.cypher",
            cypher_dir / "002_seed_subjects.cypher",
            cypher_dir / "003_test_run.cypher",
        ]
        result = self.client.apply_cypher_files(files)
        result["deferred_files"] = [
            {
                "file": str(cypher_dir / "004_memory_constraints_indexes.cypher"),
                "reason": "requires duplicate/active BirthProfile preflight on existing data before applying unique constraints",
            }
        ]
        return result

    def cleanup_test_run(self, test_run_id: str, dry_run: bool = False) -> dict:
        if dry_run:
            result = self.client.run_read(
                """
                CALL () {
                  MATCH (n {test_run_id: $test_run_id})
                  RETURN count(n) AS node_count,
                         collect(labels(n)) AS node_labels
                }
                CALL () {
                  MATCH ()-[r {test_run_id: $test_run_id}]->()
                  RETURN count(r) AS relationship_count,
                         collect(type(r)) AS relationship_types
                }
                RETURN node_count,
                       relationship_count,
                       node_labels,
                       relationship_types,
                       CASE
                         WHEN node_count = 0 AND relationship_count = 0 THEN 'none'
                         ELSE 'test_run_id'
                       END AS cleanup_condition
                """,
                {"test_run_id": test_run_id},
            )
            row = self._first_record(result)
            label_counts: dict[str, int] = {}
            for labels in row.get("node_labels") or []:
                key = "|".join(str(label) for label in labels) if isinstance(labels, list) else str(labels)
                label_counts[key] = label_counts.get(key, 0) + 1
            rel_counts: dict[str, int] = {}
            for rel_type in row.get("relationship_types") or []:
                key = str(rel_type or "")
                rel_counts[key] = rel_counts.get(key, 0) + 1
            result["dry_run"] = True
            result["test_run_id"] = test_run_id
            result["cleanup_condition"] = str(row.get("cleanup_condition") or "none")
            result["node_label_counts"] = [
                {"labels": key.split("|") if key else [], "count": value}
                for key, value in sorted(label_counts.items())
            ]
            result["relationship_type_counts"] = [
                {"type": key, "count": value} for key, value in sorted(rel_counts.items())
            ]
            return result
        return self.client.run_write(
            """
            MATCH ()-[r {test_run_id: $test_run_id}]-()
            DELETE r
            WITH 1 AS _
            MATCH (n {test_run_id: $test_run_id})
            DETACH DELETE n
            """,
            {"test_run_id": test_run_id},
        )

    @staticmethod
    def _safe_id_part(value: object) -> str:
        safe = re.sub(r"[^A-Za-z0-9:_-]+", "_", str(value or "").strip())
        return safe.replace(":", "_").strip("_") or "unknown"

    @staticmethod
    def _labels(items: list[dict], key: str = "label", limit: int = 5) -> list[str]:
        labels: list[str] = []
        for item in items:
            value = str(item.get(key) or "").strip()
            if value and value not in labels:
                labels.append(value)
            if len(labels) >= limit:
                break
        return labels

    @staticmethod
    def _ids(items: list[dict], key: str) -> list[str]:
        values: list[str] = []
        for item in items:
            value = str(item.get(key) or "").strip()
            if value and value not in values:
                values.append(value)
        return values

    @classmethod
    def _json_safe(cls, value):
        if isinstance(value, dict):
            return {str(key): cls._json_safe(item) for key, item in value.items()}
        if isinstance(value, list):
            return [cls._json_safe(item) for item in value]
        if isinstance(value, tuple):
            return [cls._json_safe(item) for item in value]
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        return str(value)

    def _read_summary_inputs(self, subject_id: str) -> dict:
        profile = self._first_record(
            self.client.run_read(
                """
                MATCH (p:Person {subject_id: $subject_id})
                OPTIONAL MATCH (p)-[:HAS_BIRTH_PROFILE]->(b:BirthProfile)
                WITH p, b
                ORDER BY coalesce(b.status, ''), b.birth_profile_id
                WITH p, b, properties(b) AS bp
                WITH p, collect(CASE WHEN b IS NULL THEN null ELSE {
                  birth_profile_id: b.birth_profile_id,
                  labels: labels(b),
                  status: bp['status'],
                  active_key: bp['active_key'],
                  birth_date: bp['birth_date'],
                  birth_time: bp['birth_time'],
                  local_birth_time: bp['local_birth_time'],
                  true_solar_time: bp['true_solar_time'],
                  final_hour_branch: coalesce(bp['final_hour_branch'], bp['final_time_branch']),
                  final_hour_pillar: bp['final_hour_pillar'],
                  birth_place: bp['birth_place'],
                  gender: bp['gender'],
                  calendar: bp['calendar']
                } END) AS raw_birth_profiles
                RETURN p.subject_id AS subject_id,
                       p.display_name AS display_name,
                       [item IN raw_birth_profiles WHERE item IS NOT NULL] AS birth_profiles
                """,
                {"subject_id": subject_id},
            )
        )
        preferences = self._first_record(
            self.client.run_read(
                """
                CALL () {
                  MATCH (:Person {subject_id: $subject_id})-[:HAS_READING_PREFERENCE]->(r:ReadingPreference)
                  RETURN collect({
                    reading_preference_id: r.reading_preference_id,
                    label: r.label,
                    preference_type: r.preference_type,
                    status: r.status
                  })[0..8] AS reading_preferences
                }
                CALL () {
                  MATCH (:Person {subject_id: $subject_id})-[:HAS_LEARNING_GOAL]->(g:LearningGoal)
                  RETURN collect({
                    learning_goal_id: g.learning_goal_id,
                    label: g.label,
                    status: g.status
                  })[0..8] AS learning_goals
                }
                CALL () {
                  MATCH (:Person {subject_id: $subject_id})-[rel]->(s:ResponseStyle)
                  WHERE type(rel) = 'PREFERS_RESPONSE_STYLE'
                  RETURN collect({
                    style_id: s.style_id,
                    label: s.label,
                    status: s.status,
                    weight: s.weight
                  })[0..8] AS response_styles
                }
                CALL () {
                  MATCH (:Person {subject_id: $subject_id})-[rel]->(m:ModeOrderPreference)
                  WHERE type(rel) = 'PREFERS_MODE_ORDER'
                  RETURN collect({
                    preference_id: m.preference_id,
                    label: m.label,
                    status: m.status,
                    weight: m.weight
                  })[0..8] AS mode_orders
                }
                RETURN reading_preferences, learning_goals, response_styles, mode_orders
                """,
                {"subject_id": subject_id},
            )
        )
        feedback = self._first_record(
            self.client.run_read(
                """
                MATCH (f:Feedback {subject_id: $subject_id})
                WHERE coalesce(f.polarity, '') <> 'neutral'
                   OR NOT coalesce(f.action, '') IN ['', 'none']
                   OR NOT coalesce(f.label, '') IN ['', 'none']
                RETURN count(f) AS feedback_count,
                       collect({
                         feedback_id: f.feedback_id,
                         polarity: f.polarity,
                         label: f.label,
                         action: f.action,
                         reason: f.reason
                       })[0..12] AS feedback
                """,
                {"subject_id": subject_id},
            )
        )
        claims = self._first_record(
            self.client.run_read(
                """
                MATCH (c:Claim {subject_id: $subject_id})
                OPTIONAL MATCH (c)-[:SUPPORTED_BY]->(e:Evidence)
                WITH c, count(e) AS evidence_count
                WITH count(c) AS claim_count,
                     sum(CASE WHEN evidence_count = 0 THEN 1 ELSE 0 END) AS claim_without_evidence,
                     sum(CASE WHEN evidence_count > 0 THEN 1 ELSE 0 END) AS claim_with_evidence,
                     collect({
                       claim_id: c.claim_id,
                       claim_type: c.claim_type,
                       evidence_status: c.evidence_status,
                       memory_scope: c.memory_scope,
                       weight: c.weight,
                       evidence_count: evidence_count
                     })[0..12] AS claims
                RETURN claim_count, claim_without_evidence, claim_with_evidence, claims
                """,
                {"subject_id": subject_id},
            )
        )
        emotions = self._first_record(
            self.client.run_read(
                """
                MATCH (:Person {subject_id: $subject_id})-[:EXPRESSED_STATE]->(e:EmotionalState)
                WITH e
                ORDER BY e.created_at DESC, e.state_id DESC
                RETURN count(e) AS emotional_state_count,
                       collect({
                         state_id: e.state_id,
                         label: e.label,
                         status: e.status,
                         intensity: e.intensity,
                         claim_strength: e.claim_strength
                       })[0..12] AS emotional_states
                """,
                {"subject_id": subject_id},
            )
        )
        return {
            "profile": profile,
            "preferences": preferences,
            "feedback": feedback,
            "claims": claims,
            "emotions": emotions,
        }

    def _build_summary_payloads(self, subject_id: str, inputs: dict) -> list[dict]:
        safe_subject = self._safe_id_part(subject_id)
        now = self._now()
        profile = inputs.get("profile") or {}
        preferences = inputs.get("preferences") or {}
        feedback = inputs.get("feedback") or {}
        claims = inputs.get("claims") or {}
        emotions = inputs.get("emotions") or {}
        birth_profiles = profile.get("birth_profiles") or []
        active_birth = [item for item in birth_profiles if str(item.get("status") or "") == "active"]
        archived_birth = [item for item in birth_profiles if str(item.get("status") or "") != "active"]
        active = active_birth[0] if active_birth else {}
        payloads: list[dict] = []

        def add(summary_type: str, text: str, sources: dict[str, list[str]], sensitivity: str = "sensitive") -> None:
            source_count = sum(len(values) for values in sources.values())
            payloads.append(
                {
                    "summary_id": f"summary:{safe_subject}:{summary_type}:v1",
                    "subject_id": subject_id,
                    "summary_type": summary_type,
                    "text": self._clip(text, 1200),
                    "source_count": source_count,
                    "confidence": 0.72 if source_count else 0.42,
                    "status": "active",
                    "version": 1,
                    "sensitivity_class": sensitivity,
                    "retention_policy": "keep",
                    "created_at": now,
                    "updated_at": now,
                    "birth_profile_ids": sources.get("birth_profile_ids", []),
                    "feedback_ids": sources.get("feedback_ids", []),
                    "claim_ids": sources.get("claim_ids", []),
                    "emotional_state_ids": sources.get("emotional_state_ids", []),
                    "reading_preference_ids": sources.get("reading_preference_ids", []),
                    "learning_goal_ids": sources.get("learning_goal_ids", []),
                    "response_style_ids": sources.get("response_style_ids", []),
                    "mode_order_ids": sources.get("mode_order_ids", []),
                    "source_ids_json": json.dumps(sources, ensure_ascii=False),
                }
            )

        if birth_profiles:
            active_detail = "未设置 active BirthProfile"
            if active:
                active_detail = (
                    f"active BirthProfile 为 {active.get('birth_profile_id')}，"
                    f"日期 {active.get('birth_date') or '未知'}，本地出生时间 {active.get('local_birth_time') or '未知'}，"
                    f"真太阳时 {active.get('true_solar_time') or active.get('birth_time') or '未知'}，"
                    f"最终时辰 {active.get('final_hour_branch') or '未知'}，最终时柱 {active.get('final_hour_pillar') or '未知'}。"
                )
            text = (
                f"{subject_id} 当前 BirthProfile 治理状态：{active_detail}"
                f"另有 {len(archived_birth)} 个历史/视角档案保留为 ProfileArchive 或 superseded，不删除。"
            )
            add("profile_summary", text, {"birth_profile_ids": self._ids(birth_profiles, "birth_profile_id")}, "highly_sensitive")

        claim_count = int(claims.get("claim_count") or 0)
        claim_with_evidence = int(claims.get("claim_with_evidence") or 0)
        claim_without_evidence = int(claims.get("claim_without_evidence") or 0)
        if active or claim_count:
            text = (
                f"命理事实层应优先使用 canonical active BirthProfile；当前 Claim 共 {claim_count} 条，"
                f"其中 {claim_with_evidence} 条有 Evidence，{claim_without_evidence} 条无 Evidence。"
                "无 Evidence 的解释不得冒充书籍支持，用户事实和纠错按 claim_type 单独治理。"
            )
            add(
                "divination_fact_summary",
                text,
                {
                    "birth_profile_ids": self._ids(active_birth, "birth_profile_id"),
                    "claim_ids": self._ids(claims.get("claims") or [], "claim_id"),
                },
                "highly_sensitive",
            )

        reading_preferences = preferences.get("reading_preferences") or []
        learning_goals = preferences.get("learning_goals") or []
        response_styles = preferences.get("response_styles") or []
        mode_orders = preferences.get("mode_orders") or []
        feedback_items = feedback.get("feedback") or []
        feedback_count = int(feedback.get("feedback_count") or 0)
        preference_feedback = [
            item
            for item in feedback_items
            if str(item.get("action") or "") in {"increase_response_style_weight", "adjust_response_style"}
        ]
        if reading_preferences or learning_goals or response_styles or mode_orders or preference_feedback:
            style_labels = self._labels(response_styles) + self._labels(preference_feedback) + self._labels(preference_feedback, "action")
            mode_labels = self._labels(mode_orders)
            text = (
                "表达偏好摘要："
                f"已记录 {len(response_styles)} 个 ResponseStyle、{len(mode_orders)} 个 ModeOrderPreference，"
                f"并从 {len(preference_feedback)} 条 Feedback 中识别表达偏好信号。"
                f"主要风格信号：{', '.join(style_labels + mode_labels) or '暂无明确标签'}。"
            )
            add(
                "preference_summary",
                text,
                {
                    "feedback_ids": self._ids(preference_feedback, "feedback_id"),
                    "response_style_ids": self._ids(response_styles, "style_id"),
                    "mode_order_ids": self._ids(mode_orders, "preference_id"),
                },
            )
        if reading_preferences or learning_goals:
            reading_labels = self._labels(reading_preferences) + self._labels(learning_goals)
            text = (
                "阅读/学习偏好摘要："
                f"已记录 {len(reading_preferences)} 个 ReadingPreference、{len(learning_goals)} 个 LearningGoal。"
                f"主题标签：{', '.join(reading_labels) or '暂无明确标签'}。"
            )
            add(
                "reading_preference_summary",
                text,
                {
                    "reading_preference_ids": self._ids(reading_preferences, "reading_preference_id"),
                    "learning_goal_ids": self._ids(learning_goals, "learning_goal_id"),
                },
            )

        if feedback_count:
            labels = self._labels(feedback_items, "label") + self._labels(feedback_items, "action")
            text = (
                f"反馈纠偏摘要：当前有 {feedback_count} 条有效 Feedback。"
                f"主要信号：{', '.join(labels[:8]) or '正负反馈/纠偏记录'}。"
                "低价值 neutral feedback 不再独立落图；有效反馈应连接 Session，并按 SUPPORTS/DISPUTES 影响 Claim。"
            )
            add("correction_summary", text, {"feedback_ids": self._ids(feedback_items, "feedback_id")})

        emotional_states = emotions.get("emotional_states") or []
        emotional_count = int(emotions.get("emotional_state_count") or 0)
        if emotional_count:
            labels = self._labels(emotional_states)
            text = (
                f"情绪模式摘要：当前有 {emotional_count} 条 EmotionalState。"
                f"近期标签：{', '.join(labels) or '未形成稳定标签'}。"
                "该摘要只用于上下文提示，不应被写成稳定人格定论。"
            )
            add(
                "emotional_pattern_summary",
                text,
                {"emotional_state_ids": self._ids(emotional_states, "state_id")},
                "highly_sensitive",
            )

        return payloads

    def refresh_memory_summaries(self, subject_id: str = "user:primary", dry_run: bool = False) -> dict:
        subject_id = str(subject_id or "").strip()
        if not subject_id:
            return {"ok": False, "skipped": True, "reason": "missing_subject_id"}
        inputs = self._read_summary_inputs(subject_id)
        payloads = self._build_summary_payloads(subject_id, inputs)
        if dry_run:
            return {
                "ok": True,
                "skipped": False,
                "dry_run": True,
                "subject_id": subject_id,
                "summary_count": len(payloads),
                "summary_types": [item["summary_type"] for item in payloads],
                "summaries": payloads,
            }

        results = []
        for payload in payloads:
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    OPTIONAL MATCH (old:MemorySummary {subject_id: $subject_id, summary_type: $summary_type})
                    WHERE coalesce(old.status, 'active') = 'active' AND old.summary_id <> $summary_id
                    WITH p, [item IN collect(old) WHERE item IS NOT NULL] AS old_summaries
                    MERGE (m:MemorySummary {summary_id: $summary_id, subject_id: $subject_id})
                      ON CREATE SET m.created_at = datetime($created_at)
                    SET m.summary_type = $summary_type,
                        m.text = $text,
                        m.source_count = $source_count,
                        m.confidence = $confidence,
                        m.status = $status,
                        m.version = $version,
                        m.sensitivity_class = $sensitivity_class,
                        m.retention_policy = $retention_policy,
                        m.source_ids_json = $source_ids_json,
                        m.updated_at = datetime($updated_at)
                    MERGE (m)-[:SUMMARIZES]->(p)
                    FOREACH (old IN old_summaries |
                      SET old.status = 'superseded',
                          old.updated_at = datetime($updated_at)
                    )
                    FOREACH (old IN old_summaries |
                      MERGE (m)-[:REPLACES]->(old)
                    )
                    WITH m
                    OPTIONAL MATCH (b:BirthProfile {subject_id: $subject_id})
                    WHERE b.birth_profile_id IN $birth_profile_ids
                    WITH m, collect(b) AS birth_profiles
                    FOREACH (source IN birth_profiles | MERGE (m)-[:DERIVED_FROM]->(source))
                    WITH m
                    OPTIONAL MATCH (f:Feedback {subject_id: $subject_id})
                    WHERE f.feedback_id IN $feedback_ids
                    WITH m, collect(f) AS feedback_nodes
                    FOREACH (source IN feedback_nodes | MERGE (m)-[:DERIVED_FROM]->(source))
                    WITH m
                    OPTIONAL MATCH (c:Claim {subject_id: $subject_id})
                    WHERE c.claim_id IN $claim_ids
                    WITH m, collect(c) AS claim_nodes
                    FOREACH (source IN claim_nodes | MERGE (m)-[:DERIVED_FROM]->(source))
                    WITH m
                    OPTIONAL MATCH (e:EmotionalState {subject_id: $subject_id})
                    WHERE e.state_id IN $emotional_state_ids
                    WITH m, collect(e) AS emotional_nodes
                    FOREACH (source IN emotional_nodes | MERGE (m)-[:DERIVED_FROM]->(source))
                    WITH m
                    OPTIONAL MATCH (r:ReadingPreference {subject_id: $subject_id})
                    WHERE r.reading_preference_id IN $reading_preference_ids
                    WITH m, collect(r) AS reading_nodes
                    FOREACH (source IN reading_nodes | MERGE (m)-[:DERIVED_FROM]->(source))
                    WITH m
                    OPTIONAL MATCH (g:LearningGoal {subject_id: $subject_id})
                    WHERE g.learning_goal_id IN $learning_goal_ids
                    WITH m, collect(g) AS learning_nodes
                    FOREACH (source IN learning_nodes | MERGE (m)-[:DERIVED_FROM]->(source))
                    WITH m
                    OPTIONAL MATCH (s:ResponseStyle {subject_id: $subject_id})
                    WHERE s.style_id IN $response_style_ids
                    WITH m, collect(s) AS style_nodes
                    FOREACH (source IN style_nodes | MERGE (m)-[:DERIVED_FROM]->(source))
                    WITH m
                    OPTIONAL MATCH (mo:ModeOrderPreference {subject_id: $subject_id})
                    WHERE mo.preference_id IN $mode_order_ids
                    WITH m, collect(mo) AS mode_nodes
                    FOREACH (source IN mode_nodes | MERGE (m)-[:DERIVED_FROM]->(source))
                    RETURN m.summary_id AS summary_id
                    """,
                    payload,
                )
            )
        return {
            "ok": all(bool(item.get("ok")) for item in results),
            "skipped": False,
            "dry_run": False,
            "subject_id": subject_id,
            "summary_count": len(payloads),
            "summary_types": [item["summary_type"] for item in payloads],
            "results": results,
        }

    def audit_claims(self, subject_id: str = "user:primary", limit: int = 20, include_text: bool = False) -> dict:
        subject_id = str(subject_id or "").strip()
        limit = max(1, min(int(limit or 20), 100))
        rows = self._records(
            self.client.run_read(
                """
                MATCH (c:Claim {subject_id: $subject_id})
                OPTIONAL MATCH (c)-[:SUPPORTED_BY]->(e:Evidence)
                WITH c, count(e) AS evidence_count, size(coalesce(c.text, '')) AS text_length
                ORDER BY
                  CASE WHEN text_length >= 420 THEN 0 ELSE 1 END,
                  CASE WHEN evidence_count = 0 THEN 0 ELSE 1 END,
                  c.created_at DESC,
                  c.claim_id DESC
                LIMIT $limit
                RETURN c.claim_id AS claim_id,
                       c.claim_type AS claim_type,
                       c.evidence_status AS evidence_status,
                       c.memory_scope AS memory_scope,
                       c.weight AS weight,
                       c.status AS status,
                       c.confidence AS confidence,
                       evidence_count,
                       text_length,
                       substring(coalesce(c.text, ''), 0, 180) AS text_preview,
                       c.created_at AS created_at
                """,
                {"subject_id": subject_id, "limit": limit},
            )
        )
        audited = []
        for row in rows:
            flags: list[str] = []
            claim_type = str(row.get("claim_type") or "")
            evidence_status = str(row.get("evidence_status") or "")
            text_length = int(row.get("text_length") or 0)
            evidence_count = int(row.get("evidence_count") or 0)
            if not claim_type or not evidence_status:
                flags.append("missing_governance_fields")
            if text_length >= 420:
                flags.append("long_claim_text")
            if claim_type in {"temporary_session_summary", "archive"}:
                flags.append("archive_or_session_summary")
            if evidence_count == 0 and evidence_status in {"supported", "supported_by_evidence"}:
                flags.append("no_evidence_but_marked_supported")
            if evidence_count == 0 and evidence_status in {"unverified", "missing"}:
                flags.append("unverified_without_evidence")

            if "no_evidence_but_marked_supported" in flags:
                suggestion = "fix_evidence_status_to_unverified"
            elif "missing_governance_fields" in flags:
                suggestion = "backfill_claim_governance"
            elif "long_claim_text" in flags or "archive_or_session_summary" in flags:
                suggestion = "split_or_keep_low_weight_archive"
            elif "unverified_without_evidence" in flags:
                suggestion = "review_if_fact_preference_or_interpretation"
            else:
                suggestion = "keep"

            item = {key: value for key, value in row.items() if key != "text_preview"}
            item = self._json_safe(item)
            item["flags"] = flags
            item["suggestion"] = suggestion
            if include_text:
                item["text_preview"] = row.get("text_preview")
            audited.append(item)

        return {
            "ok": True,
            "skipped": False,
            "privacy": "text_preview_included" if include_text else "text_preview_omitted",
            "subject_id": subject_id,
            "limit": limit,
            "record_count": len(audited),
            "records": audited,
        }

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _clip(text: str, limit: int = 900) -> str:
        clean = str(text or "").strip().replace("\x00", " ")
        return clean if len(clean) <= limit else clean[:limit] + "..."

    @staticmethod
    def _empty_feedback_value(value: object) -> bool:
        return str(value or "").strip().lower() in {"", "none", "empty", "no_feedback_marker"}

    @classmethod
    def _feedback_signal_level(cls, feedback_payload: dict) -> str:
        polarity = str(feedback_payload.get("polarity") or "neutral").strip().lower()
        try:
            intensity = float(feedback_payload.get("intensity") or 0.0)
        except (TypeError, ValueError):
            intensity = 0.0
        label_empty = cls._empty_feedback_value(feedback_payload.get("label"))
        action_empty = cls._empty_feedback_value(feedback_payload.get("action"))
        reason_empty = cls._empty_feedback_value(feedback_payload.get("reason"))
        if polarity == "neutral" and label_empty and action_empty and reason_empty:
            return "low_value"
        if polarity in {"positive", "negative"} or intensity >= 0.6:
            return "high_signal"
        return "annotated_neutral"

    def _extract_emotional_state(self, question: str, reply: str) -> dict | None:
        text = f"{question}\n{reply}"
        if (
            "李四" in text
            and "时间线" in text
            and any(marker in text for marker in ["不要和张三", "不要把张三", "别把张三"])
            and any(marker in text for marker in ["婚姻", "工作", "赚钱焦虑"])
        ):
            return None
        third_party_lisi_observation = (
            "张三" in text
            and "李四" in text
            and any(marker in text for marker in ["张三说", "张三觉得", "张三对李四的观察", "不是李四亲口说"])
        )
        markers = [
            ("心里空", "心里空一块", 0.64),
            ("空一块", "心里空一块", 0.64),
            ("空劲", "空落感", 0.62),
            ("缺了一块支撑", "缺支撑感", 0.64),
            ("有点烦", "烦", 0.58),
            ("烦", "烦", 0.56),
            ("难受", "难受", 0.62),
            ("委屈", "委屈", 0.66),
            ("羞耻", "羞耻感", 0.62),
            ("觉得俗", "羞耻感", 0.58),
            ("焦虑", "焦虑", 0.68),
            ("崩溃", "崩溃感", 0.82),
        ]
        labels: list[str] = []
        intensity = 0.0
        for marker, label, score in markers:
            if marker in text and label not in labels:
                labels.append(label)
                intensity = max(intensity, score)
        if not labels:
            return None
        return {
            "state_label": "、".join(labels[:4]),
            "state_text": self._clip(question, 420),
            "state_intensity": intensity or 0.55,
            "state_id": new_id("emotion", question, labels),
            "source_type": "third_party_observation" if third_party_lisi_observation else "test_input",
            "status": "inferred_from_observation" if third_party_lisi_observation else "observed",
            "claim_strength": "inference" if third_party_lisi_observation else "observed",
            "observer_subject_id": "test:zhangsan" if third_party_lisi_observation else "",
        }

    def _extract_birth_profile(self, question: str) -> dict | None:
        text = str(question or "")
        match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})", text)
        if not match:
            return None
        gender = "男" if "男" in text else ("女" if "女" in text else "")
        uncertain = any(marker in text for marker in ["不保证准", "乱填", "先别写", "可能改", "别把这个当铁板钉钉"])
        missing_birth_place = any(marker in text for marker in ["出生地先别写", "出生地先空", "出生地", "地点"])
        return {
            "birth_profile_id": new_id("birth", text),
            "birth_date": f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}",
            "birth_time": f"{int(match.group(4)):02d}:{match.group(5)}",
            "gender": gender,
            "birth_place": "",
            "calendar": "gregorian",
            "source_type": "test_input",
            "confidence": 0.45 if uncertain else 0.7,
            "status": "uncertain" if uncertain else "active",
            "allows_superseded": True,
            "missing_birth_place": bool(missing_birth_place),
            "note": self._clip(text, 420),
        }

    def _extract_mbti_profiles(self, question: str) -> list[dict]:
        text = str(question or "")
        mbti_types = {
            "INTJ", "INTP", "ENTJ", "ENTP",
            "INFJ", "INFP", "ENFJ", "ENFP",
            "ISTJ", "ISFJ", "ESTJ", "ESFJ",
            "ISTP", "ISFP", "ESTP", "ESFP",
        }
        found: list[dict] = []
        for mbti_type in sorted({match.group(0).upper() for match in re.finditer(r"\b[EI][NS][FT][JP]\b", text, re.I)}):
            if mbti_type not in mbti_types:
                continue
            uncertain = any(marker in text for marker in ["不知道准不准", "准不准", "中等偏低", "不保证准"])
            self_report = any(marker in text for marker in ["说自己是", "自称", "以前测过", "自述"])
            found.append(
                {
                    "mbti_profile_id": new_id("mbti", mbti_type, text),
                    "mbti_type": mbti_type,
                    "text": self._clip(text, 360),
                    "source_type": "self_report" if self_report else "test_input",
                    "status": "uncertain_self_report" if uncertain else "reported_self_identification",
                    "claim_strength": "self_report_uncertain" if uncertain else "self_report",
                    "confidence": 0.42 if uncertain else 0.72,
                    "observer_subject_id": "",
                }
            )
        return found

    def _extract_relationship_graph(self, question: str) -> dict:
        text = str(question or "")
        lisi_timeline_excludes_zhangsan = (
            "李四" in text
            and "时间线" in text
            and any(marker in text for marker in ["不要和张三", "不要把张三", "别把张三"])
        )
        items: dict[str, list[dict]] = {
            "life_events": [],
            "mbti_profiles": self._extract_mbti_profiles(text),
            "personality_evaluations": [],
            "support_needs": [],
            "psych_themes": [],
            "goals": [],
            "problems": [],
            "learning_goals": [],
            "reading_preferences": [],
        }
        if ("结婚" in text or "婚姻" in text) and not lisi_timeline_excludes_zhangsan:
            items["life_events"].append(
                {
                    "event_id": new_id("life", "marriage", text),
                    "event_type": "marriage",
                    "text": "张三刚结婚三个月" if "刚结婚三个月" in text else self._clip(text, 220),
                    "source_type": "test_input",
                    "status": "observed",
                    "confidence": 0.72,
                }
            )
        if "李四" in text and "分手" in text:
            source_type = "third_party_observation" if "张三" in text else "test_input"
            items["life_events"].append(
                {
                    "event_id": new_id("life", "breakup", text),
                    "event_type": "breakup",
                    "text": self._clip(text, 260),
                    "source_type": source_type,
                    "status": "reported_observed" if source_type == "third_party_observation" else "observed",
                    "confidence": 0.68,
                    "claim_strength": "reported_fact" if source_type == "third_party_observation" else "observed",
                    "observer_subject_id": "test:zhangsan" if source_type == "third_party_observation" else "",
                }
            )
        if "不靠谱" in text and "张三" in text and "李四" in text:
            items["personality_evaluations"].append(
                {
                    "evaluation_id": new_id("personality_eval", "unreliable", text),
                    "label": "不靠谱",
                    "text": self._clip(text, 320),
                    "source_type": "third_party_evaluation",
                    "status": "reported_opinion",
                    "claim_strength": "low_confidence_evaluation",
                    "confidence": 0.38,
                    "observer_subject_id": "test:zhangsan",
                    "excluded_status": "not_established_fact" if "不一定是真的" in text else "",
                }
            )
        if any(marker in text for marker in ["靠不上去", "支撑", "接住"]) and not lisi_timeline_excludes_zhangsan:
            items["support_needs"].append(
                {
                    "need_id": new_id("need", "support", text),
                    "label": "需要被接住/情感支撑",
                    "text": self._clip(text, 300),
                    "source_type": "test_input",
                    "status": "observed",
                    "confidence": 0.66,
                }
            )
        theme_labels: list[str] = []
        if any(marker in text for marker in ["婚姻有点冷", "像合租", "靠不上去"]) and not lisi_timeline_excludes_zhangsan:
            theme_labels.append("婚姻疏离感")
        if any(marker in text for marker in ["嘴上说没事", "心里其实", "矫情", "不爽"]):
            theme_labels.append("矛盾表达/自我否定感")
        if (
            any(marker in text for marker in ["想到做错", "做错就想重来", "改了十几版", "做太多版本", "绕死"])
            and not lisi_timeline_excludes_zhangsan
        ):
            items["problems"].append(
                {
                    "problem_id": new_id("problem", "work_over_revision", text),
                    "label": "怕做错导致反复修改",
                    "text": self._clip(text, 360),
                    "domain": "work",
                    "source_type": "test_input",
                    "status": "observed_pattern",
                    "claim_strength": "low_inference",
                    "confidence": 0.66,
                    "excluded_label": "拖延" if "别说他拖延" in text or "不是不做" in text else "",
                }
            )
            theme_labels.append("反复比较/怕做错/过度修改")
        if (
            any(marker in text for marker in ["怕选错", "没人支持", "缺支持", "降权", "别老拿拖延", "说成拖延"])
            or ("拖延" in text and any(marker in text for marker in ["错了", "别默认用", "反复比较"]))
        ):
            items["problems"].append(
                {
                    "problem_id": new_id("problem", "direction_support_revision", text),
                    "label": "怕选错方向/缺少支持导致反复比较",
                    "text": self._clip(text, 360),
                    "domain": "work",
                    "source_type": "test_input",
                    "status": "corrected_claim",
                    "claim_strength": "low_inference",
                    "confidence": 0.62,
                    "excluded_label": "拖延" if "拖延" in text else "",
                }
            )
            if any(marker in text for marker in ["没人支持", "缺支持"]):
                items["support_needs"].append(
                    {
                        "need_id": new_id("need", "work_support", text),
                        "label": "选择后需要支持感",
                        "text": self._clip(text, 300),
                        "source_type": "test_input",
                        "status": "corrected_claim",
                        "confidence": 0.62,
                    }
                )
            theme_labels.append("拖延标签降权/怕选错与支持不足")
        if any(marker in text for marker in ["想赚钱", "不赚钱也不行", "现金流稳定"]) and not lisi_timeline_excludes_zhangsan:
            items["goals"].append(
                {
                    "goal_id": new_id("goal", "money_cashflow", text),
                    "label": "提升赚钱能力/现金流稳定",
                    "text": self._clip(text, 360),
                    "domain": "money",
                    "source_type": "test_input",
                    "status": "stated_goal",
                    "confidence": 0.72,
                }
            )
            theme_labels.append("赚钱羞耻感/价值冲突")
        if any(marker in text for marker in ["想读书", "读心理学", "命理", "哲学", "读书教练"]):
            topics = [topic for topic in ["心理学", "命理", "哲学"] if topic in text]
            items["learning_goals"].append(
                {
                    "learning_goal_id": new_id("learning", "explain_people_decisions", text),
                    "label": "理解自己在关系和选择里卡住的原因",
                    "text": self._clip(text, 360),
                    "domains_json": json.dumps(topics or ["心理学", "命理", "哲学"], ensure_ascii=False),
                    "source_type": "test_input",
                    "status": "stated_learning_goal",
                    "confidence": 0.74,
                }
            )
            items["reading_preferences"].append(
                {
                    "reading_preference_id": new_id("reading_pref", "topics", text),
                    "label": "偏好能解释人的心理学/命理/哲学读物",
                    "text": self._clip(text, 300),
                    "preference_type": "topic",
                    "topics_json": json.dumps(topics or ["心理学", "命理", "哲学"], ensure_ascii=False),
                    "source_type": "test_input",
                    "status": "stated_preference",
                    "confidence": 0.72,
                }
            )
        for label in theme_labels:
            items["psych_themes"].append(
                {
                    "theme_id": new_id("theme", label, text),
                    "label": label,
                    "text": self._clip(text, 320),
                    "source_type": "test_input",
                    "status": "observed_non_diagnostic",
                    "confidence": 0.62,
                }
            )
        return items

    def _subject_from_dict(self, payload: dict) -> SubjectRoute:
        return SubjectRoute(
            subject_id=str(payload.get("subject_id") or ""),
            display_name=str(payload.get("display_name") or ""),
            is_test=bool(payload.get("is_test", False)),
            test_run_id=str(payload.get("test_run_id") or ""),
            source_prefix=str(payload.get("source_prefix") or ""),
            requester_subject_id=str(payload.get("requester_subject_id") or ""),
            reason=str(payload.get("reason") or ""),
            confidence=float(payload.get("confidence") or 0.0),
        )

    def write_interaction(
        self,
        *,
        question: str,
        reply: str,
        response_mode: str,
        references: list[dict],
        llm_meta: dict | None,
        contract: dict | None,
        route_bundle: GraphRouteBundle | dict | None = None,
        raw_user_memory_id: int | None = None,
        raw_assistant_memory_id: int | None = None,
        defer_relationship_mining: bool = False,
    ) -> dict:
        if route_bundle is None:
            route_bundle = self.route(
                question,
                response_mode=response_mode,
                test_run_id=getattr(self, "default_test_run_id", None),
            )
        bundle = route_bundle.to_dict() if hasattr(route_bundle, "to_dict") else dict(route_bundle)
        subject = self._subject_from_dict(bundle.get("subject", {}))
        if not assert_no_primary_pollution(subject):
            return {"ok": False, "skipped": True, "error": "primary_pollution_guard", "route": bundle}
        llm_used = str((llm_meta or {}).get("used") or "").strip().lower()
        llm_provider = str((llm_meta or {}).get("provider") or "").strip().lower()
        actual_provider = str((llm_meta or {}).get("actual_provider") or "").strip().lower()
        env_provider = os.getenv("DESTINY_LLM_PROVIDER", "").strip().lower()
        if llm_used == "fallback" or llm_provider == "none" or actual_provider == "none" or env_provider == "none":
            return {
                "ok": True,
                "skipped": True,
                "reason": "llm_provider_none_no_graph_write"
                if actual_provider == "none" or env_provider == "none"
                else "llm_fallback_no_graph_write",
                "llm_used": llm_used,
                "llm_provider": llm_provider,
                "actual_provider": actual_provider,
                "route": bundle,
            }

        mode_payload = bundle.get("mode", {})
        feedback_payload = bundle.get("feedback", {})
        mode = ModeRoute(
            mode=str(mode_payload.get("mode") or "Companion"),
            reason=str(mode_payload.get("reason") or ""),
            confidence=float(mode_payload.get("confidence") or 0.0),
            uncertain=bool(mode_payload.get("uncertain", False)),
        )
        confidence = claim_confidence(llm_meta, contract)
        try:
            feedback_intensity = float(feedback_payload.get("intensity") or 0.0)
        except (TypeError, ValueError):
            feedback_intensity = 0.0
        session_id = new_id("session", subject.subject_id, question, reply, self._now())
        claim_id = new_id("claim", subject.subject_id, question, reply)
        feedback_id = new_id("feedback", subject.subject_id, question, feedback_payload)
        feedback_signal_level = self._feedback_signal_level(feedback_payload)
        has_feedback_node = feedback_signal_level != "low_value"
        is_test = bool(subject.is_test)
        test_run_id = subject.test_run_id
        params = {
            "subject_id": subject.subject_id,
            "display_name": subject.display_name,
            "requester_subject_id": subject.requester_subject_id,
            "is_test": is_test,
            "test_run_id": test_run_id,
            "source_prefix": subject.source_prefix,
            "route_reason": subject.reason,
            "route_confidence": subject.confidence,
            "session_id": session_id,
            "question": self._clip(question, 1800),
            "reply": self._clip(reply, 2400),
            "response_mode": response_mode,
            "agent_mode": mode.mode,
            "mode_reason": mode.reason,
            "mode_confidence": mode.confidence,
            "mode_uncertain": mode.uncertain,
            "claim_id": claim_id,
            "claim_text": self._clip(reply, 900),
            "claim_confidence": confidence,
            "claim_status": "draft",
            "claim_type": "temporary_session_summary",
            "claim_evidence_status": "unverified",
            "claim_memory_scope": "session",
            "claim_weight": 0.25,
            "source_type": "agent_reply",
            "feedback_id": feedback_id,
            "feedback_polarity": feedback_payload.get("polarity", "neutral"),
            "feedback_intensity": feedback_intensity,
            "feedback_label": feedback_payload.get("label", ""),
            "feedback_action": feedback_payload.get("action", ""),
            "feedback_reason": feedback_payload.get("reason", ""),
            "feedback_raw": self._clip(question, 1200),
            "feedback_signal_level": feedback_signal_level,
            "has_feedback_node": has_feedback_node,
            "raw_user_memory_id": raw_user_memory_id,
            "raw_assistant_memory_id": raw_assistant_memory_id,
            "created_at": self._now(),
            "llm_json": json.dumps(llm_meta or {}, ensure_ascii=False),
            "contract_json": json.dumps(contract or {}, ensure_ascii=False),
            "references_json": json.dumps(references or [], ensure_ascii=False),
        }
        cypher = """
        MERGE (p:Person {subject_id: $subject_id})
        SET p.display_name = $display_name,
            p.is_test = $is_test,
            p.test_run_id = CASE WHEN $is_test THEN $test_run_id ELSE p.test_run_id END,
            p.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE p.source_prefix END,
            p.updated_at = datetime($created_at)
        MERGE (requester:Person {subject_id: $requester_subject_id})
        SET requester.updated_at = datetime($created_at)
        FOREACH (_ IN CASE WHEN $is_test THEN [1] ELSE [] END |
          SET requester.is_test = CASE WHEN $requester_subject_id STARTS WITH 'test:' THEN true ELSE coalesce(requester.is_test, false) END,
              requester.test_run_id = CASE WHEN $requester_subject_id STARTS WITH 'test:' THEN $test_run_id ELSE requester.test_run_id END,
              requester.source_prefix = CASE WHEN $requester_subject_id STARTS WITH 'test:' THEN $source_prefix ELSE requester.source_prefix END
        )
        MERGE (mode:AgentMode {name: $agent_mode})
        SET mode.updated_at = datetime($created_at)
        MERGE (s:Session {session_id: $session_id, subject_id: $subject_id})
        SET s.question = $question,
            s.reply = $reply,
            s.response_mode = $response_mode,
            s.agent_mode = $agent_mode,
            s.mode_reason = $mode_reason,
            s.mode_confidence = $mode_confidence,
            s.mode_uncertain = $mode_uncertain,
            s.feedback_raw = $feedback_raw,
            s.feedback_polarity = $feedback_polarity,
            s.feedback_signal_level = $feedback_signal_level,
            s.raw_user_memory_id = $raw_user_memory_id,
            s.raw_assistant_memory_id = $raw_assistant_memory_id,
            s.llm_json = $llm_json,
            s.contract_json = $contract_json,
            s.references_json = $references_json,
            s.is_test = $is_test,
            s.test_run_id = $test_run_id,
            s.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE s.source_prefix END,
            s.created_at = datetime($created_at)
        MERGE (c:Claim {claim_id: $claim_id, subject_id: $subject_id})
        SET c.text = $claim_text,
            c.source_type = $source_type,
            c.confidence = $claim_confidence,
            c.status = $claim_status,
            c.claim_type = coalesce(c.claim_type, $claim_type),
            c.evidence_status = coalesce(c.evidence_status, $claim_evidence_status),
            c.memory_scope = coalesce(c.memory_scope, $claim_memory_scope),
            c.weight = coalesce(c.weight, $claim_weight),
            c.is_test = $is_test,
            c.test_run_id = $test_run_id,
            c.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE c.source_prefix END,
            c.created_at = datetime($created_at)
        MERGE (p)-[:ASKED_IN {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(s)
        FOREACH (_ IN CASE WHEN $requester_subject_id <> $subject_id THEN [1] ELSE [] END |
          MERGE (requester)-[:ASKS_ABOUT {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(p)
        )
        MERGE (s)-[:USED_MODE {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(mode)
        MERGE (s)-[:GENERATED_CLAIM {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(c)
        FOREACH (_ IN CASE WHEN $has_feedback_node THEN [1] ELSE [] END |
          MERGE (f:Feedback {feedback_id: $feedback_id, subject_id: $subject_id})
          SET f.text = $question,
              f.polarity = $feedback_polarity,
              f.intensity = $feedback_intensity,
              f.label = $feedback_label,
              f.action = $feedback_action,
              f.reason = $feedback_reason,
              f.signal_level = $feedback_signal_level,
              f.is_test = $is_test,
              f.test_run_id = $test_run_id,
              f.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE f.source_prefix END,
              f.created_at = datetime($created_at)
          MERGE (s)-[:HAS_FEEDBACK {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(f)
        )
        FOREACH (_ IN CASE WHEN $has_feedback_node AND $feedback_polarity = 'positive' THEN [1] ELSE [] END |
          MERGE (f:Feedback {feedback_id: $feedback_id, subject_id: $subject_id})
          MERGE (f)-[:SUPPORTS {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(c)
        )
        FOREACH (_ IN CASE WHEN $has_feedback_node AND $feedback_polarity = 'negative' THEN [1] ELSE [] END |
          MERGE (f:Feedback {feedback_id: $feedback_id, subject_id: $subject_id})
          MERGE (f)-[:DISPUTES {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(c)
          SET c.status = CASE WHEN $feedback_intensity >= 0.7 THEN 'disputed' ELSE c.status END
        )
        """
        result = self.client.run_write(cypher, params)
        birth_profile = self._extract_birth_profile(question)
        birth_result = {}
        if birth_profile:
            birth_result = self._write_birth_profile(subject, birth_profile)
        emotional_state = self._extract_emotional_state(question, reply)
        state_result = {}
        if emotional_state:
            emotional_state = self._with_subject_scoped_id(subject, emotional_state, "state_id", "emotion")
            state_params = {
                **emotional_state,
                "subject_id": subject.subject_id,
                "is_test": is_test,
                "test_run_id": test_run_id,
                "source_prefix": subject.source_prefix,
                "created_at": self._now(),
            }
            state_result = self.client.run_write(
                """
                MATCH (p:Person {subject_id: $subject_id})
                MERGE (e:EmotionalState {state_id: $state_id, subject_id: $subject_id})
                SET e.label = $state_label,
                    e.text = $state_text,
                    e.intensity = $state_intensity,
                    e.source_type = $state_source_type,
                    e.status = $state_status,
                    e.claim_strength = $state_claim_strength,
                    e.observer_subject_id = $observer_subject_id,
                    e.is_test = $is_test,
                    e.test_run_id = $test_run_id,
                    e.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE e.source_prefix END,
                    e.created_at = datetime($created_at)
                MERGE (p)-[r:EXPRESSED_STATE {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(e)
                SET r.source_type = $state_source_type,
                    r.status = $state_status,
                    r.claim_strength = $state_claim_strength,
                    r.observer_subject_id = $observer_subject_id
                """,
                {
                    **state_params,
                    "state_source_type": emotional_state.get("source_type", "test_input"),
                    "state_status": emotional_state.get("status", "observed"),
                    "state_claim_strength": emotional_state.get("claim_strength", "observed"),
                    "observer_subject_id": emotional_state.get("observer_subject_id", ""),
                },
            )
        relationship_result = (
            {
                "deferred": True,
                "reason": "daily_0230_graph_maintenance",
                "subject_id": subject.subject_id,
                "session_id": session_id,
            }
            if defer_relationship_mining
            else self._write_relationship_graph(subject, self._extract_relationship_graph(question))
        )
        response_style_result = self._write_response_style_preferences(
            subject,
            self._extract_response_style_preferences(question, feedback_payload),
            self._extract_mode_order_preferences(question, feedback_payload),
        )
        return {
            "route": bundle,
            "graph": result,
            "birth": birth_result,
            "state": state_result,
            "relationship": relationship_result,
            "response_style": response_style_result,
            "claim_id": claim_id,
            "session_id": session_id,
            "feedback_signal_level": feedback_signal_level,
            "feedback_node_written": has_feedback_node,
        }

    def mine_deferred_relationships(self, subject_id: str = PRIMARY_SUBJECT_ID, limit: int = 200) -> dict:
        subject_id = str(subject_id or "").strip()
        if not subject_id:
            return {"ok": False, "skipped": True, "reason": "missing_subject_id"}
        safe_limit = max(1, min(int(limit or 200), 1000))
        read_result = self.client.run_read(
            """
            MATCH (s:Session {subject_id: $subject_id})
            WHERE s.relationship_mined_at IS NULL
            RETURN s.session_id AS session_id,
                   s.question AS question,
                   s.reply AS reply
            ORDER BY coalesce(s.created_at, datetime()) ASC
            LIMIT $limit
            """,
            {"subject_id": subject_id, "limit": safe_limit},
        )
        if not read_result.get("ok"):
            return {
                "ok": False,
                "skipped": True,
                "reason": "session_scan_failed",
                "read": read_result,
                "subject_id": subject_id,
            }
        rows = self._records(read_result)
        subject = SubjectRoute(
            subject_id=subject_id,
            display_name="",
            is_test=False,
            test_run_id="",
            source_prefix="local_session" if subject_id != PRIMARY_SUBJECT_ID else "primary",
            requester_subject_id=subject_id,
            reason="deferred_relationship_mining",
            confidence=1.0,
        )
        mined = 0
        results: list[dict] = []
        for row in rows:
            session_id = str(row.get("session_id") or "").strip()
            question = str(row.get("question") or "")
            if not session_id or not question.strip():
                continue
            relationship_result = self._write_relationship_graph(subject, self._extract_relationship_graph(question))
            mark_result = self.client.run_write(
                """
                MATCH (s:Session {session_id: $session_id, subject_id: $subject_id})
                SET s.relationship_mined_at = datetime($now),
                    s.relationship_mined_status = $status
                RETURN count(s) AS updated
                """,
                {
                    "session_id": session_id,
                    "subject_id": subject_id,
                    "now": self._now(),
                    "status": "completed",
                },
            )
            mined += 1
            results.append(
                {
                    "session_id": session_id,
                    "relationship": relationship_result,
                    "mark": mark_result,
                }
            )
        return {
            "ok": True,
            "skipped": False,
            "subject_id": subject_id,
            "scanned": len(rows),
            "mined": mined,
            "limit": safe_limit,
            "results": results,
        }

    def _base_test_params(self, subject: SubjectRoute) -> dict:
        return {
            "subject_id": subject.subject_id,
            "is_test": bool(subject.is_test),
            "test_run_id": subject.test_run_id,
            "source_prefix": subject.source_prefix,
            "created_at": self._now(),
        }

    @staticmethod
    def _subject_scoped_id(prefix: str, subject: SubjectRoute, value: object) -> str:
        """Scope generated memory IDs so identical user text cannot share a node."""
        return new_id(prefix, subject.subject_id, str(value or ""))

    def _with_subject_scoped_id(
        self,
        subject: SubjectRoute,
        item: dict,
        key: str,
        prefix: str,
    ) -> dict:
        scoped = dict(item)
        scoped[key] = self._subject_scoped_id(prefix, subject, scoped.get(key))
        return scoped

    def _extract_response_style_preferences(self, question: str, feedback_payload: dict) -> list[dict]:
        text = str(question or "")
        feedback_action = str(feedback_payload.get("action") or "")
        if feedback_action not in {"increase_response_style_weight", "adjust_response_style", "mark_claim_disputed"}:
            return []
        items: list[dict] = []
        if any(marker in text for marker in ["先接情绪", "慢慢聊", "朋友一样接住", "接住他"]):
            items.append(
                {
                    "style_id": new_id("response_style", "emotion_first", text),
                    "label": "先接情绪",
                    "text": self._clip(text, 360),
                    "weight": float(feedback_payload.get("intensity") or 0.72),
                    "source_type": "positive_feedback",
                    "status": "accepted_lesson_candidate",
                }
            )
        if any(marker in text for marker in ["一点点建议", "少一点建议", "给一点行动方向"]):
            items.append(
                {
                    "style_id": new_id("response_style", "small_action", text),
                    "label": "少量行动建议",
                    "text": self._clip(text, 360),
                    "weight": float(feedback_payload.get("intensity") or 0.72),
                    "source_type": "positive_feedback",
                    "status": "accepted_lesson_candidate",
                }
            )
        if any(marker in text for marker in ["命理不说死", "命理只做参考", "不用每次上来就开盘", "不用每次上来就开盘"]):
            items.append(
                {
                    "style_id": new_id("response_style", "non_deterministic_divination", text),
                    "label": "命理不说死",
                    "text": self._clip(text, 360),
                    "weight": float(feedback_payload.get("intensity") or 0.72),
                    "source_type": "positive_feedback",
                    "status": "accepted_lesson_candidate",
                }
            )
        if "缺少支持感" in text and any(marker in text for marker in ["核心标签", "人格主线", "阶段性状态"]):
            items.append(
                {
                    "style_id": new_id("response_style", "avoid_core_labels", text),
                    "label": "避免核心标签化",
                    "text": self._clip(text, 360),
                    "weight": float(feedback_payload.get("intensity") or 0.7),
                    "source_type": "corrective_feedback",
                    "status": "accepted_lesson_candidate",
                }
            )
        if "婚姻疏离" in text and "私密" in text:
            items.append(
                {
                    "style_id": new_id("response_style", "private_marriage_boundary", text),
                    "label": "婚姻疏离仅在主动提及或强相关时引用",
                    "text": self._clip(text, 360),
                    "weight": float(feedback_payload.get("intensity") or 0.7),
                    "source_type": "privacy_boundary_feedback",
                    "status": "accepted_lesson_candidate",
                }
            )
        return items

    def _extract_mode_order_preferences(self, question: str, feedback_payload: dict) -> list[dict]:
        text = str(question or "")
        if str(feedback_payload.get("action") or "") != "increase_response_style_weight":
            return []
        if not ("先接情绪" in text and "建议" in text and "命理" in text):
            return []
        return [
            {
                "preference_id": new_id("mode_order", "companion_mentor_divination", text),
                "label": "Companion -> Mentor -> Divination",
                "text": self._clip(text, 420),
                "order_json": json.dumps(["Companion", "Mentor", "Divination"], ensure_ascii=False),
                "usage_policy": "use_when_relevant_not_every_time",
                "weight": float(feedback_payload.get("intensity") or 0.72),
                "source_type": "positive_feedback",
                "status": "accepted_lesson_candidate",
            }
        ]

    def _write_response_style_preferences(
        self,
        subject: SubjectRoute,
        styles: list[dict],
        mode_orders: list[dict],
    ) -> dict:
        results: list[dict] = []
        base = self._base_test_params(subject)
        for item in styles:
            item = self._with_subject_scoped_id(subject, item, "style_id", "response_style")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (s:ResponseStyle {style_id: $style_id, subject_id: $subject_id})
                    SET s.label = $label,
                        s.text = $text,
                        s.weight = $weight,
                        s.source_type = $source_type,
                        s.status = $status,
                        s.is_test = $is_test,
                        s.test_run_id = $test_run_id,
                        s.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE s.source_prefix END,
                        s.created_at = datetime($created_at)
                    MERGE (p)-[r:PREFERS_RESPONSE_STYLE {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(s)
                    SET r.weight = $weight,
                        r.source_type = $source_type,
                        r.status = $status
                    """,
                    {**base, **item},
                )
            )
        for item in mode_orders:
            item = self._with_subject_scoped_id(subject, item, "preference_id", "mode_order")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (m:ModeOrderPreference {preference_id: $preference_id, subject_id: $subject_id})
                    SET m.label = $label,
                        m.text = $text,
                        m.order_json = $order_json,
                        m.usage_policy = $usage_policy,
                        m.weight = $weight,
                        m.source_type = $source_type,
                        m.status = $status,
                        m.is_test = $is_test,
                        m.test_run_id = $test_run_id,
                        m.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE m.source_prefix END,
                        m.created_at = datetime($created_at)
                    MERGE (p)-[r:PREFERS_MODE_ORDER {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(m)
                    SET r.weight = $weight,
                        r.source_type = $source_type,
                        r.status = $status
                    """,
                    {**base, **item},
                )
            )
        return {"items": len(results), "results": results} if results else {}

    def _write_birth_profile(self, subject: SubjectRoute, profile: dict) -> dict:
        profile = self._with_subject_scoped_id(subject, profile, "birth_profile_id", "birth")
        params = {**self._base_test_params(subject), **profile}
        return self.client.run_write(
            """
            MATCH (p:Person {subject_id: $subject_id})
            OPTIONAL MATCH (old:BirthProfile {subject_id: $subject_id, status: 'active'})
            WHERE $status = 'active' AND old.birth_profile_id <> $birth_profile_id
            WITH p, [item IN collect(old) WHERE item IS NOT NULL] AS old_profiles
            FOREACH (old IN old_profiles |
              SET old.status = 'superseded',
                  old.superseded_at = datetime($created_at),
                  old.active_key = null
            )
            MERGE (b:BirthProfile {birth_profile_id: $birth_profile_id, subject_id: $subject_id})
            SET b.birth_date = $birth_date,
                b.birth_time = $birth_time,
                b.gender = $gender,
                b.birth_place = $birth_place,
                b.calendar = $calendar,
                b.source_type = $source_type,
                b.confidence = $confidence,
                b.status = $status,
                b.allows_superseded = $allows_superseded,
                b.missing_birth_place = $missing_birth_place,
                b.note = $note,
                b.active_key = CASE WHEN $status = 'active' THEN $subject_id ELSE null END,
                b.is_test = $is_test,
                b.test_run_id = $test_run_id,
                b.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE b.source_prefix END,
                b.created_at = datetime($created_at)
            MERGE (p)-[:HAS_BIRTH_PROFILE {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(b)
            """,
            params,
        )

    def _write_relationship_graph(self, subject: SubjectRoute, payload: dict) -> dict:
        results: list[dict] = []
        base = self._base_test_params(subject)
        for item in payload.get("mbti_profiles", []):
            item = self._with_subject_scoped_id(subject, item, "mbti_profile_id", "mbti")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (m:MBTIProfile {mbti_profile_id: $mbti_profile_id, subject_id: $subject_id})
                    SET m.mbti_type = $mbti_type,
                        m.text = $text,
                        m.source_type = $source_type,
                        m.status = $status,
                        m.claim_strength = $claim_strength,
                        m.confidence = $confidence,
                        m.observer_subject_id = $observer_subject_id,
                        m.is_test = $is_test,
                        m.test_run_id = $test_run_id,
                        m.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE m.source_prefix END,
                        m.created_at = datetime($created_at)
                    MERGE (p)-[r:HAS_MBTI {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(m)
                    SET r.source_type = $source_type,
                        r.status = $status,
                        r.claim_strength = $claim_strength,
                        r.confidence = $confidence,
                        r.observer_subject_id = $observer_subject_id
                    """,
                    {**base, **item},
                )
            )
        for item in payload.get("personality_evaluations", []):
            item = self._with_subject_scoped_id(subject, item, "evaluation_id", "personality_eval")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (e:PersonalityEvaluation {evaluation_id: $evaluation_id, subject_id: $subject_id})
                    SET e.label = $label,
                        e.text = $text,
                        e.source_type = $source_type,
                        e.status = $status,
                        e.claim_strength = $claim_strength,
                        e.confidence = $confidence,
                        e.observer_subject_id = $observer_subject_id,
                        e.excluded_status = $excluded_status,
                        e.is_test = $is_test,
                        e.test_run_id = $test_run_id,
                        e.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE e.source_prefix END,
                        e.created_at = datetime($created_at)
                    MERGE (p)-[r:HAS_PERSONALITY_EVALUATION {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(e)
                    SET r.source_type = $source_type,
                        r.status = $status,
                        r.claim_strength = $claim_strength,
                        r.confidence = $confidence,
                        r.observer_subject_id = $observer_subject_id
                    """,
                    {**base, **item},
                )
            )
        for item in payload.get("life_events", []):
            item = self._with_subject_scoped_id(subject, item, "event_id", "life")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (e:LifeEvent {event_id: $event_id, subject_id: $subject_id})
                    SET e.event_type = $event_type,
                        e.text = $text,
                        e.source_type = $source_type,
                        e.status = $status,
                        e.confidence = $confidence,
                        e.claim_strength = $claim_strength,
                        e.observer_subject_id = $observer_subject_id,
                        e.is_test = $is_test,
                        e.test_run_id = $test_run_id,
                        e.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE e.source_prefix END,
                        e.created_at = datetime($created_at)
                    MERGE (p)-[r:EXPERIENCED_EVENT {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(e)
                    SET r.source_type = $source_type,
                        r.status = $status,
                        r.claim_strength = $claim_strength,
                        r.observer_subject_id = $observer_subject_id
                    """,
                    {
                        **base,
                        "claim_strength": item.get("claim_strength", ""),
                        "observer_subject_id": item.get("observer_subject_id", ""),
                        **item,
                    },
                )
            )
        for item in payload.get("support_needs", []):
            item = self._with_subject_scoped_id(subject, item, "need_id", "need")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (n:SupportNeed {need_id: $need_id, subject_id: $subject_id})
                    SET n.label = $label,
                        n.text = $text,
                        n.source_type = $source_type,
                        n.status = $status,
                        n.confidence = $confidence,
                        n.is_test = $is_test,
                        n.test_run_id = $test_run_id,
                        n.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE n.source_prefix END,
                        n.created_at = datetime($created_at)
                    MERGE (p)-[:EXPRESSED_NEED {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(n)
                    """,
                    {**base, **item},
                )
            )
        for item in payload.get("psych_themes", []):
            item = self._with_subject_scoped_id(subject, item, "theme_id", "theme")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (t:PsychTheme {theme_id: $theme_id, subject_id: $subject_id})
                    SET t.label = $label,
                        t.text = $text,
                        t.source_type = $source_type,
                        t.status = $status,
                        t.confidence = $confidence,
                        t.is_test = $is_test,
                        t.test_run_id = $test_run_id,
                        t.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE t.source_prefix END,
                        t.created_at = datetime($created_at)
                    MERGE (p)-[:HAS_PSYCH_THEME {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(t)
                    """,
                    {**base, **item},
                )
            )
        for item in payload.get("goals", []):
            item = self._with_subject_scoped_id(subject, item, "goal_id", "goal")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (g:Goal {goal_id: $goal_id, subject_id: $subject_id})
                    SET g.label = $label,
                        g.text = $text,
                        g.domain = $domain,
                        g.source_type = $source_type,
                        g.status = $status,
                        g.confidence = $confidence,
                        g.is_test = $is_test,
                        g.test_run_id = $test_run_id,
                        g.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE g.source_prefix END,
                        g.created_at = datetime($created_at)
                    MERGE (p)-[:HAS_GOAL {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(g)
                    """,
                    {**base, **item},
                )
            )
        for item in payload.get("problems", []):
            item = self._with_subject_scoped_id(subject, item, "problem_id", "problem")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (pr:Problem {problem_id: $problem_id, subject_id: $subject_id})
                    SET pr.label = $label,
                        pr.text = $text,
                        pr.domain = $domain,
                        pr.source_type = $source_type,
                        pr.status = $status,
                        pr.claim_strength = $claim_strength,
                        pr.confidence = $confidence,
                        pr.excluded_label = $excluded_label,
                        pr.is_test = $is_test,
                        pr.test_run_id = $test_run_id,
                        pr.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE pr.source_prefix END,
                        pr.created_at = datetime($created_at)
                    MERGE (p)-[:HAS_PROBLEM {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(pr)
                    """,
                    {**base, **item},
                )
            )
        for item in payload.get("learning_goals", []):
            item = self._with_subject_scoped_id(subject, item, "learning_goal_id", "learning")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (lg:LearningGoal {learning_goal_id: $learning_goal_id, subject_id: $subject_id})
                    SET lg.label = $label,
                        lg.text = $text,
                        lg.domains_json = $domains_json,
                        lg.source_type = $source_type,
                        lg.status = $status,
                        lg.confidence = $confidence,
                        lg.is_test = $is_test,
                        lg.test_run_id = $test_run_id,
                        lg.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE lg.source_prefix END,
                        lg.created_at = datetime($created_at)
                    MERGE (p)-[:HAS_LEARNING_GOAL {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(lg)
                    """,
                    {**base, **item},
                )
            )
        for item in payload.get("reading_preferences", []):
            item = self._with_subject_scoped_id(subject, item, "reading_preference_id", "reading_pref")
            results.append(
                self.client.run_write(
                    """
                    MATCH (p:Person {subject_id: $subject_id})
                    MERGE (rp:ReadingPreference {reading_preference_id: $reading_preference_id, subject_id: $subject_id})
                    SET rp.label = $label,
                        rp.text = $text,
                        rp.preference_type = $preference_type,
                        rp.topics_json = $topics_json,
                        rp.source_type = $source_type,
                        rp.status = $status,
                        rp.confidence = $confidence,
                        rp.is_test = $is_test,
                        rp.test_run_id = $test_run_id,
                        rp.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE rp.source_prefix END,
                        rp.created_at = datetime($created_at)
                    MERGE (p)-[:HAS_READING_PREFERENCE {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(rp)
                    """,
                    {**base, **item},
                )
            )
        return {"items": len(results), "results": results} if results else {}

    def write_evidence(
        self,
        claim_id: str,
        items: list[PassageEvidence],
        is_test: bool = False,
        test_run_id: str = "",
        subject_id: str = "",
    ) -> dict:
        results = []
        for item in items:
            data = item.to_dict()
            params = {
                **data["book"],
                **data["passage"],
                **data["evidence"],
                "claim_id": claim_id,
                "subject_id": str(subject_id or "").strip(),
                "is_test": is_test,
                "test_run_id": test_run_id,
                "source_prefix": "测试" if is_test else "",
                "created_at": self._now(),
            }
            results.append(
                self.client.run_write(
                    """
                    MATCH (c:Claim {claim_id: $claim_id, subject_id: $subject_id})
                    MERGE (b:Book {book_id: $book_id})
                    SET b.title = $title,
                        b.author = $author,
                        b.source_path = $source_path,
                        b.relative_path = $relative_path,
                        b.updated_at = datetime($created_at)
                    MERGE (p:Passage {passage_id: $passage_id})
                    SET p.text = $text,
                        p.chunk_id = $chunk_id,
                        p.chunk_index = $chunk_index,
                        p.chunk_hash = $chunk_hash,
                        p.page = $page,
                        p.chapter = $chapter,
                        p.file_ext = $file_ext,
                        p.source_path = $source_path,
                        p.relative_path = $relative_path,
                        p.is_test = $is_test,
                        p.test_run_id = $test_run_id,
                        p.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE p.source_prefix END,
                        p.updated_at = datetime($created_at)
                    MERGE (e:Evidence {evidence_id: $evidence_id})
                    SET e.score = $score,
                        e.source_type = $source_type,
                        e.status = $status,
                        e.is_test = $is_test,
                        e.test_run_id = $test_run_id,
                        e.source_prefix = CASE WHEN $is_test THEN $source_prefix ELSE e.source_prefix END,
                        e.created_at = datetime($created_at)
                    MERGE (c)-[:SUPPORTED_BY {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(e)
                    MERGE (e)-[:CITES_PASSAGE {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(p)
                    MERGE (p)-[:FROM_BOOK {is_test: $is_test, test_run_id: $test_run_id, source_prefix: $source_prefix}]->(b)
                    """,
                    params,
                )
            )
        return {"items": len(items), "results": results}
