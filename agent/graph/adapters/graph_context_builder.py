from __future__ import annotations

import os
from typing import Any

from .local_memory_embedding import EMBEDDING_DIM, encode_query
from .neo4j_client import Neo4jClient
from .subject_router import SubjectRoute


class GraphContextBuilder:
    TOPIC_MAX_KEYS = 3
    VECTOR_RECALL_ENV = "DESTINY_GRAPH_VECTOR_RECALL"
    VECTOR_CLAIM_INDEX = "claim_memory_embedding_local_v1"
    VECTOR_TOPIC_INDEX = "memory_topic_embedding_local_v1"
    VECTOR_SOURCE_K = 40
    VECTOR_TOPIC_SOURCE_K = 20
    VECTOR_CLAIM_LIMIT = 4
    VECTOR_TOPIC_LIMIT = 3
    VECTOR_MIN_SCORE = 0.60
    VECTOR_TOPIC_MIN_SCORE = 0.60
    RELEVANCE_TRIGGER_VECTOR_MIN_SCORE = 0.72
    TOPIC_RULES: dict[str, tuple[str, ...]] = {
        "reading_zhuangzi": ("庄子", "南华", "逍遥游", "齐物论", "大宗师", "养生主", "生死", "物化"),
        "reading_classics": ("经典", "道德经", "周易", "内丹", "儒释道", "古书", "原文", "注疏"),
        "birth_profile_core": ("出生", "生日", "生辰", "时辰", "出生地", "真太阳时", "档案", "核心资料"),
        "bazi_ziwei_interpretation": ("八字", "四柱", "命盘", "紫微", "斗数", "大运", "流年", "用神", "格局"),
        "relationship_boundary": ("关系", "边界", "亲密", "分手", "伴侣", "家人", "沟通", "依恋"),
        "finance_risk": ("投资", "财务", "赚钱", "风险", "股票", "交易", "决策", "资产"),
        "life_planning_practice": ("计划", "行动", "练习", "目标", "复盘", "执行", "工作", "职业"),
        "response_style": ("回答方式", "风格", "简洁", "深入", "不要", "以后回答", "说话方式"),
        "local_books_policy": ("书库", "引用", "证据", "原文", "出处", "不要编", "本地书"),
    }

    def __init__(self, client: Neo4jClient | None = None) -> None:
        self.client = client or Neo4jClient()

    def health(self) -> dict:
        return self.client.health().to_dict()

    @staticmethod
    def _clip(text: Any, limit: int = 180) -> str:
        clean = " ".join(str(text or "").replace("\x00", " ").split())
        return clean if len(clean) <= limit else clean[:limit].rstrip() + "..."

    @staticmethod
    def _records(result: dict) -> list[dict]:
        if not isinstance(result, dict) or result.get("skipped"):
            return []
        records = result.get("records", [])
        return records if isinstance(records, list) else []

    @staticmethod
    def _normalize_query(query: Any) -> str:
        return " ".join(str(query or "").replace("\x00", " ").lower().split())

    @classmethod
    def _vector_recall_enabled(cls) -> bool:
        return str(os.getenv(cls.VECTOR_RECALL_ENV, "")).strip().lower() in {"1", "true", "yes", "on"}

    @classmethod
    def topic_keys_for_query(cls, query: str, max_keys: int | None = None) -> list[str]:
        normalized = cls._normalize_query(query)
        if not normalized:
            return []
        limit = cls.TOPIC_MAX_KEYS if max_keys is None else max(0, int(max_keys))
        keys: list[str] = []
        for topic_key, keywords in cls.TOPIC_RULES.items():
            if topic_key not in cls.TOPIC_RULES:
                continue
            if any(keyword.lower() in normalized for keyword in keywords):
                keys.append(topic_key)
            if len(keys) >= limit:
                break
        return keys

    def _read(self, cypher: str, params: dict) -> list[dict]:
        try:
            return self._records(self.client.run_read(cypher, params))
        except Exception:
            return []

    def _vector_index_status(self) -> dict[str, bool]:
        records = self._read(
            """
            SHOW INDEXES
            YIELD name, type, state, populationPercent
            WHERE type = 'VECTOR'
              AND name IN [$claim_index, $topic_index]
            RETURN name,
                   state,
                   populationPercent
            ORDER BY name
            LIMIT 2
            """,
            {"claim_index": self.VECTOR_CLAIM_INDEX, "topic_index": self.VECTOR_TOPIC_INDEX},
        )
        return {
            str(row.get("name") or ""): str(row.get("state") or "").upper() == "ONLINE"
            for row in records
        }

    def recent_context(self, route: SubjectRoute, limit: int = 6, query: str = "") -> dict:
        limit = max(1, int(limit))
        subject_id = str(route.subject_id or "").strip()
        if not subject_id:
            return {
                "ok": True,
                "skipped": True,
                "subject_id": "",
                "warnings": ["missing_subject_id"],
                "sections": {},
                "context": [],
            }

        topic_keys = self.topic_keys_for_query(query)
        params = {
            "subject_id": subject_id,
            "limit": limit,
            "birth_limit": max(2, limit),
            "topic_keys": topic_keys,
            "topic_claim_limit": min(4, limit),
            "topic_summary_limit": min(2, limit),
        }
        sections: dict[str, list[dict]] = {}
        warnings: list[str] = []
        recall_debug = {
            "query_topic_keys": topic_keys,
            "topic_recall_enabled": bool(topic_keys),
            "vector_recall_enabled": False,
            "vector_claim_index_online": False,
            "vector_topic_index_online": False,
            "vector_skipped_reason": "",
        }
        if topic_keys:
            sections["query_topic_keys"] = [{"topic_key": key} for key in topic_keys]

        sections["person"] = self._read(
            """
            MATCH (p:Person {subject_id: $subject_id})
            RETURN p.subject_id AS subject_id,
                   p.display_name AS display_name,
                   coalesce(p.is_test, false) AS is_test,
                   p.source_prefix AS source_prefix,
                   p.updated_at AS updated_at
            ORDER BY p.updated_at DESC
            LIMIT 1
            """,
            params,
        )

        active_birth_profiles = self._read(
            """
            MATCH (:Person {subject_id: $subject_id})-[:HAS_BIRTH_PROFILE]->(b:BirthProfile)
            WHERE coalesce(b.status, '') = 'active'
            RETURN b.birth_profile_id AS birth_profile_id,
                   b.birth_date AS birth_date,
                   b.birth_time AS birth_time,
                   b.gender AS gender,
                   b.birth_place AS birth_place,
                   b.calendar AS calendar,
                   b.confidence AS confidence,
                   b.status AS status,
                   substring(coalesce(b.note, ''), 0, 180) AS note,
                   b.created_at AS created_at
            ORDER BY b.created_at DESC, b.birth_profile_id DESC
            LIMIT $birth_limit
            """,
            params,
        )
        sections["active_birth_profiles"] = active_birth_profiles
        if len(active_birth_profiles) > 1:
            warnings.append(f"active_birth_profile_conflict:{len(active_birth_profiles)}")

        if topic_keys:
            sections["topic_claims"] = self._read(
                """
                MATCH (:Person {subject_id: $subject_id})-[:HAS_MEMORY_TOPIC]->(t:MemoryTopic)
                WHERE t.topic_key IN $topic_keys
                MATCH (c:Claim {subject_id: $subject_id})-[:ABOUT_TOPIC]->(t)
                WHERE coalesce(c.status, '') = 'active'
                  AND (
                    coalesce(c.memory_scope, '') = 'long_term'
                    OR coalesce(c.source_type, '') = 'claim_normalization_v2'
                  )
                WITH c, collect(DISTINCT t.topic_key) AS matched_topic_keys, properties(c) AS props
                WITH c, matched_topic_keys, props,
                     CASE
                       WHEN coalesce(props['prompt_visibility'], '') <> '' THEN props['prompt_visibility']
                       WHEN coalesce(props['sensitivity_class'], '') IN ['sensitive', 'highly_sensitive'] THEN 'contextual'
                       WHEN coalesce(props['claim_type'], '') IN ['interpretation', 'dream_self_report', 'symbolic_material', 'risk_boundary'] THEN 'contextual'
                       ELSE 'default'
                     END AS prompt_visibility
                WHERE prompt_visibility = 'default'
                  AND props['sensitivity_class'] = 'normal'
                  AND coalesce(props['external_export_allowed'], false) = false
                  AND coalesce(props['retention_policy'], '') = 'local_only'
                  AND (
                    coalesce(props['requires_relevance_trigger'], false) = false
                    OR any(topic_key IN matched_topic_keys WHERE topic_key IN $topic_keys)
                  )
                RETURN c.claim_id AS claim_id,
                       matched_topic_keys[0] AS topic_key,
                       matched_topic_keys AS topic_keys,
                       substring(coalesce(c.text, ''), 0, 220) AS text,
                       props['claim_type'] AS claim_type,
                       props['evidence_status'] AS evidence_status,
                       props['sensitivity_class'] AS sensitivity_class,
                       prompt_visibility,
                       props['confidence'] AS confidence,
                       props['weight'] AS weight,
                       props['updated_at'] AS updated_at
                ORDER BY coalesce(props['weight'], 0.0) DESC,
                         props['updated_at'] DESC,
                         c.claim_id DESC
                LIMIT $topic_claim_limit
                """,
                params,
            )

            sections["topic_summaries"] = self._read(
                """
                MATCH (:Person {subject_id: $subject_id})-[:HAS_MEMORY_TOPIC]->(t:MemoryTopic)
                WHERE t.topic_key IN $topic_keys
                MATCH (m:MemorySummary {subject_id: $subject_id})-[:SUMMARIZES_TOPIC]->(t)
                WHERE coalesce(m.status, 'active') = 'active'
                WITH m, collect(DISTINCT t.topic_key) AS matched_topic_keys, properties(m) AS props
                WITH m, matched_topic_keys, props,
                     CASE
                       WHEN coalesce(props['prompt_visibility'], '') <> '' THEN props['prompt_visibility']
                       WHEN coalesce(props['sensitivity_class'], '') IN ['sensitive', 'highly_sensitive'] THEN 'contextual'
                       ELSE 'default'
                     END AS prompt_visibility
                WHERE prompt_visibility = 'default'
                  AND props['sensitivity_class'] = 'normal'
                  AND coalesce(props['external_export_allowed'], false) = false
                  AND coalesce(props['retention_policy'], '') = 'local_only'
                  AND (
                    coalesce(props['requires_relevance_trigger'], false) = false
                    OR any(topic_key IN matched_topic_keys WHERE topic_key IN $topic_keys)
                  )
                RETURN props['summary_id'] AS summary_id,
                       matched_topic_keys[0] AS topic_key,
                       matched_topic_keys AS topic_keys,
                       substring(coalesce(props['text'], props['summary'], ''), 0, 220) AS text,
                       props['summary_type'] AS summary_type,
                       props['status'] AS status,
                       prompt_visibility,
                       props['created_at'] AS created_at,
                       props['updated_at'] AS updated_at
                ORDER BY coalesce(props['updated_at'], props['created_at']) DESC,
                         props['summary_id'] DESC
                LIMIT $topic_summary_limit
                """,
                params,
            )

        if query and self._vector_recall_enabled():
            recall_debug["vector_recall_enabled"] = True
            query_embedding = encode_query(query, dim=EMBEDDING_DIM)
            if not any(query_embedding):
                recall_debug["vector_skipped_reason"] = "empty_query_embedding"
            else:
                vector_status = self._vector_index_status()
                claim_index_online = bool(vector_status.get(self.VECTOR_CLAIM_INDEX))
                topic_index_online = bool(vector_status.get(self.VECTOR_TOPIC_INDEX))
                recall_debug["vector_claim_index_online"] = claim_index_online
                recall_debug["vector_topic_index_online"] = topic_index_online
                vector_params = {
                    **params,
                    "query_embedding": query_embedding,
                    "vector_source_k": self.VECTOR_SOURCE_K,
                    "vector_topic_source_k": self.VECTOR_TOPIC_SOURCE_K,
                    "vector_claim_limit": min(self.VECTOR_CLAIM_LIMIT, limit),
                    "vector_topic_limit": min(self.VECTOR_TOPIC_LIMIT, limit),
                    "vector_min_score": self.VECTOR_MIN_SCORE,
                    "vector_topic_min_score": self.VECTOR_TOPIC_MIN_SCORE,
                    "relevance_trigger_vector_min_score": self.RELEVANCE_TRIGGER_VECTOR_MIN_SCORE,
                }
                skipped_reasons: list[str] = []
                if claim_index_online:
                    sections["vector_claims"] = self._read(
                        """
                        CALL db.index.vector.queryNodes('claim_memory_embedding_local_v1', $vector_source_k, $query_embedding)
                        YIELD node AS c, score
                        WHERE c.subject_id = $subject_id
                          AND score >= $vector_min_score
                          AND coalesce(c.status, '') = 'active'
                          AND (
                            coalesce(c.memory_scope, '') = 'long_term'
                            OR coalesce(c.source_type, '') = 'claim_normalization_v2'
                          )
                          AND c.prompt_visibility = 'default'
                          AND c.sensitivity_class = 'normal'
                          AND coalesce(c.external_export_allowed, false) = false
                          AND coalesce(c.retention_policy, '') = 'local_only'
                          AND (
                            coalesce(c.requires_relevance_trigger, false) = false
                            OR score >= $relevance_trigger_vector_min_score
                          )
                        RETURN c.claim_id AS claim_id,
                               substring(coalesce(c.text, ''), 0, 220) AS text,
                               c.claim_type AS claim_type,
                               c.evidence_status AS evidence_status,
                               c.sensitivity_class AS sensitivity_class,
                               c.prompt_visibility AS prompt_visibility,
                               c.confidence AS confidence,
                               c.weight AS weight,
                               c.updated_at AS updated_at,
                               score AS vector_score
                        ORDER BY score DESC, coalesce(c.weight, 0.0) DESC, c.claim_id DESC
                        LIMIT $vector_claim_limit
                        """,
                        vector_params,
                    )
                else:
                    skipped_reasons.append("claim_index_not_online")
                if topic_index_online:
                    sections["vector_topics"] = self._read(
                        """
                        CALL db.index.vector.queryNodes('memory_topic_embedding_local_v1', $vector_topic_source_k, $query_embedding)
                        YIELD node AS t, score
                        WHERE t.subject_id = $subject_id
                          AND score >= $vector_topic_min_score
                          AND coalesce(t.status, 'active') = 'active'
                        RETURN t.topic_key AS topic_key,
                               t.title AS title,
                               score AS vector_score
                        ORDER BY score DESC, t.topic_key ASC
                        LIMIT $vector_topic_limit
                        """,
                        vector_params,
                    )
                else:
                    skipped_reasons.append("topic_index_not_online")
                recall_debug["vector_skipped_reason"] = ",".join(skipped_reasons)
        elif query:
            recall_debug["vector_skipped_reason"] = "disabled"

        sections["recent_sessions"] = self._read(
            """
            MATCH (:Person {subject_id: $subject_id})-[:ASKED_IN]->(s:Session)
            RETURN s.session_id AS session_id,
                   substring(coalesce(s.question, ''), 0, 180) AS question,
                   substring(coalesce(s.reply, ''), 0, 220) AS reply,
                   s.response_mode AS response_mode,
                   s.agent_mode AS agent_mode,
                   s.created_at AS created_at
            ORDER BY s.created_at DESC, s.session_id DESC
            LIMIT $limit
            """,
            params,
        )

        sections["long_term_claims"] = self._read(
            """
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
              AND props['sensitivity_class'] = 'normal'
              AND coalesce(props['external_export_allowed'], false) = false
              AND coalesce(props['retention_policy'], '') = 'local_only'
              AND coalesce(props['requires_relevance_trigger'], false) = false
            RETURN c.claim_id AS claim_id,
                   substring(coalesce(c.text, ''), 0, 220) AS text,
                   props['claim_type'] AS claim_type,
                   props['evidence_status'] AS evidence_status,
                   props['sensitivity_class'] AS sensitivity_class,
                   prompt_visibility,
                   props['confidence'] AS confidence,
                   props['weight'] AS weight,
                   props['updated_at'] AS updated_at
            ORDER BY coalesce(props['weight'], 0.0) DESC, props['updated_at'] DESC, c.claim_id DESC
            LIMIT $limit
            """,
            params,
        )

        sections["recent_claims"] = self._read(
            """
            MATCH (s:Session)-[:GENERATED_CLAIM]->(c:Claim)
            WHERE c.subject_id = $subject_id
              AND coalesce(c.status, '') <> 'superseded'
              AND coalesce(c.memory_scope, '') <> 'session_archive'
              AND NOT (
                coalesce(c.claim_type, '') = 'temporary_session_summary'
                AND size(coalesce(c.text, '')) >= 420
              )
            RETURN c.claim_id AS claim_id,
                   substring(coalesce(c.text, ''), 0, 220) AS text,
                   c.confidence AS confidence,
                   c.status AS status,
                   c.source_type AS source_type,
                   c.created_at AS created_at,
                   s.session_id AS session_id
            ORDER BY c.created_at DESC, c.claim_id DESC
            LIMIT $limit
            """,
            params,
        )

        sections["feedback"] = self._read(
            """
            WITH $subject_id AS subject_id
            CALL (subject_id) {
              MATCH (f:Feedback {subject_id: subject_id})
              RETURN f
              UNION
              MATCH (f:Feedback)-[:SUPPORTS|DISPUTES]->(:Claim {subject_id: subject_id})
              RETURN f
            }
            WITH DISTINCT f, subject_id
            OPTIONAL MATCH (s:Session {subject_id: subject_id})-[sf]->(f)
            OPTIONAL MATCH (f)-[r:SUPPORTS|DISPUTES]->(c:Claim {subject_id: subject_id})
            WITH f,
                 r,
                 c,
                 [sid IN collect(CASE WHEN type(sf) = 'HAS_FEEDBACK' THEN s.session_id ELSE null END)
                  WHERE sid IS NOT NULL][0] AS session_id
            WHERE coalesce(f.polarity, '') <> 'neutral'
               OR coalesce(f.action, '') <> ''
               OR coalesce(f.intensity, 0.0) > 0.0
            RETURN f.feedback_id AS feedback_id,
                   coalesce(type(r), CASE WHEN session_id IS NULL THEN null ELSE 'SESSION_FEEDBACK' END) AS relation,
                   substring(coalesce(f.text, ''), 0, 180) AS text,
                   f.polarity AS polarity,
                   f.intensity AS intensity,
                   f.label AS label,
                   f.action AS action,
                   f.reason AS reason,
                   c.claim_id AS claim_id,
                   session_id,
                   f.created_at AS created_at
            ORDER BY f.created_at DESC, f.feedback_id DESC
            LIMIT $limit
            """,
            params,
        )

        sections["emotional_states"] = self._read(
            """
            MATCH (:Person {subject_id: $subject_id})-[:EXPRESSED_STATE]->(e:EmotionalState)
            RETURN e.state_id AS state_id,
                   e.label AS label,
                   substring(coalesce(e.text, ''), 0, 180) AS text,
                   e.intensity AS intensity,
                   e.source_type AS source_type,
                   e.status AS status,
                   e.claim_strength AS claim_strength,
                   e.created_at AS created_at
            ORDER BY e.created_at DESC, e.state_id DESC
            LIMIT $limit
            """,
            params,
        )

        sections["evidence"] = self._read(
            """
            MATCH (c:Claim {subject_id: $subject_id})-[:SUPPORTED_BY]->(e:Evidence)-[:CITES_PASSAGE]->(pa:Passage)-[:FROM_BOOK]->(b:Book)
            RETURN c.claim_id AS claim_id,
                   e.evidence_id AS evidence_id,
                   e.score AS score,
                   e.status AS status,
                   substring(coalesce(pa.text, ''), 0, 220) AS passage,
                   properties(pa)['chunk_index'] AS chunk_index,
                   properties(pa)['page'] AS page,
                   properties(pa)['chapter'] AS chapter,
                   b.book_id AS book_id,
                   b.title AS book_title,
                   b.author AS book_author,
                   b.relative_path AS relative_path,
                   e.created_at AS created_at
            ORDER BY e.created_at DESC, e.evidence_id DESC
            LIMIT $limit
            """,
            params,
        )

        sections["summaries"] = self._read(
            """
            MATCH (:Person {subject_id: $subject_id})<-[r]-(m)
            WHERE type(r) = 'SUMMARIZES' AND 'MemorySummary' IN labels(m)
            WITH m, properties(m) AS summary_props
            WHERE coalesce(summary_props['status'], 'active') = 'active'
            WITH m, summary_props,
                 CASE
                   WHEN coalesce(summary_props['prompt_visibility'], '') <> '' THEN summary_props['prompt_visibility']
                   WHEN coalesce(summary_props['sensitivity_class'], '') IN ['sensitive', 'highly_sensitive'] THEN 'contextual'
                   ELSE 'default'
                 END AS prompt_visibility
            WHERE prompt_visibility = 'default'
              AND summary_props['sensitivity_class'] = 'normal'
              AND coalesce(summary_props['external_export_allowed'], false) = false
              AND coalesce(summary_props['retention_policy'], '') = 'local_only'
              AND coalesce(summary_props['requires_relevance_trigger'], false) = false
            RETURN summary_props['summary_id'] AS summary_id,
                   substring(coalesce(summary_props['text'], summary_props['summary'], ''), 0, 220) AS text,
                   summary_props['status'] AS status,
                   prompt_visibility,
                   summary_props['created_at'] AS created_at,
                   summary_props['updated_at'] AS updated_at
            ORDER BY coalesce(summary_props['updated_at'], summary_props['created_at']) DESC, summary_props['summary_id'] DESC
            LIMIT $limit
                """,
            params,
        )
        sections["recall_debug"] = [recall_debug]

        return {
            "ok": True,
            "skipped": False,
            "subject_id": subject_id,
            "warnings": warnings,
            "sections": sections,
            "context": self.format_context(sections, warnings, limit=limit),
        }

    def format_context(self, sections: dict[str, list[dict]], warnings: list[str] | None = None, limit: int = 6) -> list[str]:
        lines: list[str] = []
        for warning in warnings or []:
            lines.append(f"Neo4j warning: {warning}")

        person = (sections.get("person") or [])[:1]
        for row in person:
            name = self._clip(row.get("display_name"), 80)
            subject_id = self._clip(row.get("subject_id"), 80)
            lines.append(f"Person: {name or subject_id} ({subject_id})")

        for row in (sections.get("active_birth_profiles") or [])[:limit]:
            parts = [
                self._clip(row.get("birth_date"), 20),
                self._clip(row.get("birth_time"), 12),
                self._clip(row.get("gender"), 12),
                self._clip(row.get("birth_place"), 40),
            ]
            detail = " ".join(part for part in parts if part)
            lines.append(f"BirthProfile active: {detail}; confidence={row.get('confidence')}")

        seen_claim_ids: set[str] = set()
        for row in (sections.get("topic_summaries") or [])[:limit]:
            text = self._clip(row.get("text"), 180)
            if text:
                topic_key = self._clip(row.get("topic_key"), 60)
                summary_type = self._clip(row.get("summary_type"), 40)
                lines.append(f"TopicSummary[{topic_key}, {summary_type}]: {text}")

        for row in (sections.get("topic_claims") or [])[:limit]:
            text = self._clip(row.get("text"), 170)
            if text:
                claim_id = str(row.get("claim_id") or "")
                if claim_id:
                    seen_claim_ids.add(claim_id)
                topic_key = self._clip(row.get("topic_key"), 60)
                claim_type = self._clip(row.get("claim_type"), 40)
                evidence_status = self._clip(row.get("evidence_status"), 40)
                lines.append(f"TopicClaim[{topic_key}, {claim_type}, {evidence_status}, conf={row.get('confidence')}]: {text}")

        for row in (sections.get("vector_claims") or [])[:limit]:
            claim_id = str(row.get("claim_id") or "")
            if claim_id and claim_id in seen_claim_ids:
                continue
            text = self._clip(row.get("text"), 170)
            if text:
                if claim_id:
                    seen_claim_ids.add(claim_id)
                claim_type = self._clip(row.get("claim_type"), 40)
                evidence_status = self._clip(row.get("evidence_status"), 40)
                score = row.get("vector_score")
                lines.append(f"VectorClaim[{claim_type}, {evidence_status}, score={score}, conf={row.get('confidence')}]: {text}")

        for row in (sections.get("long_term_claims") or [])[:limit]:
            if str(row.get("claim_id") or "") in seen_claim_ids:
                continue
            text = self._clip(row.get("text"), 170)
            if text:
                claim_type = self._clip(row.get("claim_type"), 40)
                evidence_status = self._clip(row.get("evidence_status"), 40)
                lines.append(f"LongTermClaim[{claim_type}, {evidence_status}, conf={row.get('confidence')}]: {text}")

        for row in (sections.get("recent_sessions") or [])[:limit]:
            question = self._clip(row.get("question"), 120)
            mode = self._clip(row.get("response_mode") or row.get("agent_mode"), 40)
            if question:
                lines.append(f"RecentSession[{mode}]: {question}")

        for row in (sections.get("recent_claims") or [])[:limit]:
            text = self._clip(row.get("text"), 160)
            if text:
                lines.append(f"Claim[{row.get('status')}, conf={row.get('confidence')}]: {text}")

        for row in (sections.get("feedback") or [])[:limit]:
            text = self._clip(row.get("text") or row.get("label") or row.get("action"), 140)
            if text:
                lines.append(f"Feedback[{row.get('polarity')}, {row.get('relation')}]: {text}")

        for row in (sections.get("emotional_states") or [])[:limit]:
            label = self._clip(row.get("label"), 80)
            text = self._clip(row.get("text"), 120)
            if label or text:
                lines.append(f"EmotionalState[{row.get('status')}, intensity={row.get('intensity')}]: {label or text}")

        for row in (sections.get("evidence") or [])[:limit]:
            title = self._clip(row.get("book_title"), 80)
            passage = self._clip(row.get("passage"), 160)
            if title or passage:
                lines.append(f"Evidence[{row.get('score')}] {title}: {passage}")

        for row in (sections.get("summaries") or [])[:limit]:
            text = self._clip(row.get("text"), 180)
            if text:
                lines.append(f"MemorySummary: {text}")

        return lines[: max(12, int(limit) * 4)]
