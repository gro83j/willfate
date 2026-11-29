from __future__ import annotations

import os
import unittest

from graph.adapters.graph_context_builder import GraphContextBuilder
from graph.adapters.subject_router import SubjectRoute


class FakeNeo4jClient:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.parameters: list[dict] = []

    def health(self):
        class Health:
            def to_dict(self) -> dict:
                return {"available": True}

        return Health()

    def run_read(self, cypher: str, parameters: dict | None = None) -> dict:
        self.queries.append(cypher)
        self.parameters.append(parameters or {})
        if "SHOW INDEXES" in cypher:
            return {
                "ok": True,
                "records": [
                    {"name": "claim_memory_embedding_local_v1", "state": "ONLINE", "populationPercent": 100.0},
                    {"name": "memory_topic_embedding_local_v1", "state": "ONLINE", "populationPercent": 100.0},
                ],
            }
        if "MATCH (p:Person" in cypher:
            return {"ok": True, "records": [{"subject_id": "test:zhangsan", "display_name": "Zhang San"}]}
        if "BirthProfile" in cypher:
            return {
                "ok": True,
                "records": [
                    {"birth_profile_id": "b1", "birth_date": "1996-05-18", "birth_time": "08:00", "status": "active"},
                    {"birth_profile_id": "b2", "birth_date": "1991-01-01", "birth_time": "09:00", "status": "active"},
                ],
            }
        if "ASKED_IN" in cypher:
            return {"ok": True, "records": [{"session_id": "s1", "question": "recent work question", "response_mode": "chat"}]}
        if "GENERATED_CLAIM" in cypher:
            return {"ok": True, "records": [{"claim_id": "c1", "text": "lower procrastination weight", "status": "draft"}]}
        if "Feedback" in cypher:
            return {"ok": True, "records": [{"feedback_id": "f1", "text": "do not call it procrastination", "polarity": "negative", "relation": "DISPUTES"}]}
        if "EmotionalState" in cypher:
            return {"ok": True, "records": [{"state_id": "e1", "label": "anxious", "status": "observed", "intensity": 0.7}]}
        if "SUPPORTED_BY" in cypher:
            return {"ok": True, "records": [{"evidence_id": "ev1", "score": 0.82, "book_title": "Psychology", "passage": "evidence passage"}]}
        if "ABOUT_TOPIC" in cypher:
            return {
                "ok": True,
                "records": [
                    {
                        "claim_id": "topic-c1",
                        "topic_key": "reading_zhuangzi",
                        "text": "Zhuangzi topic memory",
                        "claim_type": "preference",
                        "evidence_status": "user_confirmed",
                        "confidence": 0.91,
                    }
                ],
            }
        if "SUMMARIZES_TOPIC" in cypher:
            return {
                "ok": True,
                "records": [
                    {
                        "summary_id": "topic-m1",
                        "topic_key": "reading_zhuangzi",
                        "summary_type": "topic",
                        "text": "Zhuangzi topic summary",
                    }
                ],
            }
        if "claim_memory_embedding_local_v1" in cypher:
            return {
                "ok": True,
                "records": [
                    {
                        "claim_id": "topic-c1",
                        "text": "duplicate vector memory",
                        "claim_type": "preference",
                        "evidence_status": "user_confirmed",
                        "confidence": 0.82,
                        "vector_score": 0.31,
                    },
                    {
                        "claim_id": "vector-c2",
                        "text": "vector-only memory",
                        "claim_type": "preference",
                        "evidence_status": "user_confirmed",
                        "confidence": 0.81,
                        "vector_score": 0.26,
                    },
                ],
            }
        if "memory_topic_embedding_local_v1" in cypher:
            return {
                "ok": True,
                "records": [{"topic_key": "reading_zhuangzi", "title": "Zhuangzi", "vector_score": 0.28}],
            }
        if "MemorySummary" in cypher:
            return {"ok": True, "records": [{"summary_id": "m1", "text": "long term summary"}]}
        if "MATCH (c:Claim {subject_id: $subject_id})" in cypher:
            return {
                "ok": True,
                "records": [
                    {
                        "claim_id": "topic-c1",
                        "text": "duplicate long-term memory",
                        "claim_type": "preference",
                        "evidence_status": "user_confirmed",
                        "confidence": 0.8,
                    },
                    {
                        "claim_id": "long-c2",
                        "text": "ordinary long-term memory",
                        "claim_type": "preference",
                        "evidence_status": "user_confirmed",
                        "confidence": 0.7,
                    },
                ],
            }
        return {"ok": True, "records": []}


class GraphContextBuilderTest(unittest.TestCase):
    @staticmethod
    def _route(subject_id: str = "test:zhangsan") -> SubjectRoute:
        return SubjectRoute(
            subject_id=subject_id,
            display_name="Zhang San",
            is_test=True,
            test_run_id="test-run",
            source_prefix="test",
            requester_subject_id=subject_id,
            reason="unit",
            confidence=1.0,
        )

    def test_recent_context_segments_by_subject_with_short_prompt_lines(self) -> None:
        client = FakeNeo4jClient()
        builder = GraphContextBuilder(client)  # type: ignore[arg-type]
        route = self._route()

        result = builder.recent_context(route, limit=1)

        self.assertIn("active_birth_profile_conflict:2", result["warnings"])
        self.assertTrue(any(line.startswith("Person:") for line in result["context"]))
        self.assertTrue(any(line.startswith("Evidence[") for line in result["context"]))
        self.assertGreaterEqual(len(client.queries), 8)
        for cypher in client.queries:
            self.assertIn("ORDER BY", cypher)
            self.assertIn("LIMIT", cypher)
            self.assertNotIn("RETURN p", cypher.replace("p.subject_id", ""))

    def test_topic_keys_for_query_are_bounded_and_allowlisted(self) -> None:
        keys = GraphContextBuilder.topic_keys_for_query("庄子怎么看生死？我这个八字命盘投资风险也要看")

        self.assertLessEqual(len(keys), 3)
        self.assertEqual(keys, ["reading_zhuangzi", "bazi_ziwei_interpretation", "finance_risk"])
        self.assertTrue(set(keys).issubset(set(GraphContextBuilder.TOPIC_RULES)))

    def test_empty_query_keeps_old_behavior_without_topic_queries(self) -> None:
        client = FakeNeo4jClient()
        builder = GraphContextBuilder(client)  # type: ignore[arg-type]
        route = self._route()

        result = builder.recent_context(route, limit=1, query="")

        self.assertNotIn("topic_claims", result["sections"])
        self.assertNotIn("topic_summaries", result["sections"])
        self.assertFalse(any("ABOUT_TOPIC" in cypher for cypher in client.queries))
        self.assertFalse(any("SUMMARIZES_TOPIC" in cypher for cypher in client.queries))

    def test_topic_context_is_formatted_before_long_term_claims_and_deduped(self) -> None:
        client = FakeNeo4jClient()
        builder = GraphContextBuilder(client)  # type: ignore[arg-type]
        route = self._route()

        result = builder.recent_context(route, limit=2, query="庄子怎么看死亡")
        context = result["context"]

        topic_summary_index = next(i for i, line in enumerate(context) if line.startswith("TopicSummary["))
        topic_claim_index = next(i for i, line in enumerate(context) if line.startswith("TopicClaim["))
        long_term_index = next(i for i, line in enumerate(context) if line.startswith("LongTermClaim["))
        self.assertLess(topic_summary_index, long_term_index)
        self.assertLess(topic_claim_index, long_term_index)
        self.assertTrue(any("Zhuangzi topic memory" in line for line in context))
        self.assertFalse(any("duplicate long-term memory" in line for line in context))

    def test_topic_cypher_contains_strict_governance_and_dedupe(self) -> None:
        client = FakeNeo4jClient()
        builder = GraphContextBuilder(client)  # type: ignore[arg-type]
        route = self._route()

        builder.recent_context(route, limit=2, query="庄子怎么看死亡")

        topic_claim_cypher = next(cypher for cypher in client.queries if "ABOUT_TOPIC" in cypher)
        self.assertIn("WITH c, collect(DISTINCT t.topic_key)", topic_claim_cypher)
        self.assertIn("prompt_visibility = 'default'", topic_claim_cypher)
        self.assertIn("props['sensitivity_class'] = 'normal'", topic_claim_cypher)
        self.assertIn("coalesce(props['external_export_allowed'], false) = false", topic_claim_cypher)
        self.assertIn("coalesce(props['retention_policy'], '') = 'local_only'", topic_claim_cypher)
        self.assertIn("coalesce(props['requires_relevance_trigger'], false) = false", topic_claim_cypher)
        self.assertIn("topic_key IN matched_topic_keys WHERE topic_key IN $topic_keys", topic_claim_cypher)

        topic_summary_cypher = next(cypher for cypher in client.queries if "SUMMARIZES_TOPIC" in cypher)
        self.assertIn("MATCH (m:MemorySummary {subject_id: $subject_id})", topic_summary_cypher)
        self.assertIn("prompt_visibility = 'default'", topic_summary_cypher)
        self.assertIn("props['sensitivity_class'] = 'normal'", topic_summary_cypher)

        long_term_cypher = next(
            cypher
            for cypher in client.queries
            if "MATCH (c:Claim {subject_id: $subject_id})" in cypher and "ABOUT_TOPIC" not in cypher
        )
        self.assertIn("props['sensitivity_class'] = 'normal'", long_term_cypher)
        self.assertIn("coalesce(props['external_export_allowed'], false) = false", long_term_cypher)
        self.assertIn("coalesce(props['retention_policy'], '') = 'local_only'", long_term_cypher)
        self.assertIn("coalesce(props['requires_relevance_trigger'], false) = false", long_term_cypher)

    def test_vector_recall_is_disabled_by_default(self) -> None:
        old_value = os.environ.pop(GraphContextBuilder.VECTOR_RECALL_ENV, None)
        try:
            client = FakeNeo4jClient()
            builder = GraphContextBuilder(client)  # type: ignore[arg-type]

            result = builder.recent_context(self._route(), limit=2, query="庄子怎么看死亡")

            self.assertNotIn("vector_claims", result["sections"])
            self.assertNotIn("vector_topics", result["sections"])
            self.assertFalse(any("queryNodes" in cypher for cypher in client.queries))
            self.assertEqual(result["sections"]["recall_debug"][0]["vector_skipped_reason"], "disabled")
        finally:
            if old_value is not None:
                os.environ[GraphContextBuilder.VECTOR_RECALL_ENV] = old_value

    def test_vector_recall_formats_before_long_term_and_dedupes_topic_claims(self) -> None:
        old_value = os.environ.get(GraphContextBuilder.VECTOR_RECALL_ENV)
        os.environ[GraphContextBuilder.VECTOR_RECALL_ENV] = "1"
        try:
            client = FakeNeo4jClient()
            builder = GraphContextBuilder(client)  # type: ignore[arg-type]

            result = builder.recent_context(self._route(), limit=3, query="庄子怎么看死亡")
            context = result["context"]

            vector_index = next(i for i, line in enumerate(context) if line.startswith("VectorClaim["))
            long_term_index = next(i for i, line in enumerate(context) if line.startswith("LongTermClaim["))
            self.assertLess(vector_index, long_term_index)
            self.assertTrue(any("vector-only memory" in line for line in context))
            self.assertFalse(any("duplicate vector memory" in line for line in context))
            self.assertTrue(result["sections"]["recall_debug"][0]["vector_claim_index_online"])
            self.assertTrue(result["sections"]["recall_debug"][0]["vector_topic_index_online"])
        finally:
            if old_value is None:
                os.environ.pop(GraphContextBuilder.VECTOR_RECALL_ENV, None)
            else:
                os.environ[GraphContextBuilder.VECTOR_RECALL_ENV] = old_value

    def test_vector_cypher_contains_score_threshold_and_strict_governance(self) -> None:
        old_value = os.environ.get(GraphContextBuilder.VECTOR_RECALL_ENV)
        os.environ[GraphContextBuilder.VECTOR_RECALL_ENV] = "true"
        try:
            client = FakeNeo4jClient()
            builder = GraphContextBuilder(client)  # type: ignore[arg-type]

            builder.recent_context(self._route(), limit=3, query="投资风险决策")

            vector_claim_cypher = next(cypher for cypher in client.queries if "claim_memory_embedding_local_v1" in cypher)
            self.assertIn("score >= $vector_min_score", vector_claim_cypher)
            self.assertIn("c.prompt_visibility = 'default'", vector_claim_cypher)
            self.assertIn("c.sensitivity_class = 'normal'", vector_claim_cypher)
            self.assertIn("coalesce(c.external_export_allowed, false) = false", vector_claim_cypher)
            self.assertIn("coalesce(c.retention_policy, '') = 'local_only'", vector_claim_cypher)
            self.assertIn("score >= $relevance_trigger_vector_min_score", vector_claim_cypher)
        finally:
            if old_value is None:
                os.environ.pop(GraphContextBuilder.VECTOR_RECALL_ENV, None)
            else:
                os.environ[GraphContextBuilder.VECTOR_RECALL_ENV] = old_value


if __name__ == "__main__":
    unittest.main()
