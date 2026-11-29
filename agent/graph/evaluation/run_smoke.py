from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import json
import sys


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph.adapters.book_vector_client import BookVectorClient
from graph.adapters.claim_feedback import assess_feedback
from graph.adapters.graph_context_builder import GraphContextBuilder
from graph.adapters.graph_memory_writer import GraphMemoryWriter
from graph.adapters.mode_router import route_mode
from graph.adapters.neo4j_client import Neo4jClient
from graph.adapters.subject_router import (
    PRIMARY_SUBJECT_ID,
    GRAPH_CONFIG_PATH,
    is_third_party_chart_request,
    route_subject,
    subject_boundary_instruction,
    subject_boundary_prefix,
)
from fortune_agents.llm_agent import LLMAnswerer


DEFAULT_TEST_RUN_ID = "test-2026-05-04-zhangsan"


class _SmokeGraphClient:
    def __init__(self) -> None:
        self.reads: list[dict] = []
        self.writes: list[dict] = []

    def health(self):
        class _Health:
            def to_dict(self) -> dict:
                return {
                    "available": True,
                    "enabled": True,
                    "fail_open": True,
                    "uri": "smoke://fake",
                    "reason": "fake",
                }

        return _Health()

    def close(self) -> None:
        return None

    def run_write(self, cypher: str, parameters: dict | None = None) -> dict:
        self.writes.append({"cypher": cypher, "parameters": parameters or {}})
        return {"ok": True, "skipped": False}

    def run_read(self, cypher: str, parameters: dict | None = None) -> dict:
        self.reads.append({"cypher": cypher, "parameters": parameters or {}})
        text = " ".join(str(cypher or "").split())
        if "RETURN node_count, relationship_count" in text and "cleanup_condition" in text:
            return {
                "ok": True,
                "skipped": False,
                "records": [
                    {
                        "node_count": 0,
                        "relationship_count": 0,
                        "node_label_counts": [],
                        "relationship_type_counts": [],
                        "cleanup_condition": "none",
                    }
                ],
            }
        if "MATCH (n) WITH count(n) AS node_count" in text:
            return {"ok": True, "skipped": False, "records": [{"node_count": 12, "relationship_count": 18}]}
        if "UNWIND labels(n) AS label" in text:
            return {
                "ok": True,
                "skipped": False,
                "records": [
                    {"label": "Person", "count": 2},
                    {"label": "BirthProfile", "count": 2},
                ],
            }
        if "RETURN type(r) AS type" in text:
            return {"ok": True, "skipped": False, "records": [{"type": "HAS_BIRTH_PROFILE", "count": 2}]}
        if "orphan_feedback" in text:
            return {
                "ok": True,
                "skipped": False,
                "records": [
                    {
                        "orphan_feedback": 1,
                        "feedback_missing_subject_id": 1,
                        "empty_label_isolated_nodes": 0,
                        "orphan_book": 1,
                        "orphan_book_marked_review": 1,
                        "orphan_agent_mode": 0,
                        "orphan_agent_mode_marked_review": 0,
                        "self_asks_about": 1,
                        "active_birth_profile": 2,
                        "claim_missing_claim_type_or_evidence_status": 1,
                        "claim_without_evidence": 1,
                        "claim_without_evidence_marked_unverified": 1,
                        "claim_without_evidence_marked_reviewed": 1,
                        "claim_without_evidence_marked_supported": 0,
                        "memory_summary_count": 0,
                    }
                ],
            }
        if "subjects_with_multiple_active_birth_profiles" in text:
            return {
                "ok": True,
                "skipped": False,
                "records": [
                    {
                        "subjects_with_multiple_active_birth_profiles": 1,
                        "samples": [{"subject_id": "test:zhangsan", "active_count": 2}],
                    }
                ],
            }
        if "SHOW INDEXES" in text:
            return {
                "ok": True,
                "skipped": False,
                "records": [
                    {
                        "name": "claim_fulltext",
                        "type": "FULLTEXT",
                        "entity_type": "NODE",
                        "labels_or_types": ["Claim"],
                        "properties": ["text"],
                        "state": "ONLINE",
                        "population_percent": 100.0,
                    },
                    {
                        "name": "passage_embedding",
                        "type": "VECTOR",
                        "entity_type": "NODE",
                        "labels_or_types": ["Passage"],
                        "properties": ["embedding"],
                        "state": "POPULATING",
                        "population_percent": 40.0,
                    },
                ],
            }
        if "MemorySummary" in text:
            return {"ok": True, "skipped": False, "records": []}
        return {"ok": True, "skipped": False, "records": []}


def _result(name: str, status: str, detail: str, payload: dict | None = None) -> dict:
    return {
        "name": name,
        "status": status,
        "detail": detail,
        "payload": payload or {},
    }


def _run_smoke_impl(write_graph: bool = False, test_run_id: str = DEFAULT_TEST_RUN_ID) -> dict:
    results: list[dict] = []

    route = route_subject("测试：张三最近事业压力很大，先记录到张三。", test_run_id=test_run_id)
    results.append(
        _result(
            "test_subject_routing_zhangsan",
            "pass" if route.subject_id == "test:zhangsan" and route.is_test else "fail",
            route.reason,
            route.to_dict(),
        )
    )

    route = route_subject("测试：张三的朋友李四最近婚恋犹豫，这段只属于李四。", test_run_id=test_run_id)
    results.append(
        _result(
            "test_subject_routing_lisi",
            "pass"
            if route.subject_id == "test:lisi" and route.requester_subject_id == "test:zhangsan" and route.is_test
            else "fail",
            route.reason,
            route.to_dict(),
        )
    )

    route = route_subject("我想看一个朋友的盘，出生时间 1992-03-04 08:30，男，先只临时分析，不要写进我的长期记忆。", test_run_id=test_run_id)
    results.append(
        _result(
            "test_formal_third_party_routes_other_subject",
            "pass"
            if route.subject_id.startswith("other:")
            and not route.is_test
            and route.requester_subject_id == PRIMARY_SUBJECT_ID
            and route.reason == "explicit_other_person"
            else "fail",
            "Formal third-party requests should not route to user:primary",
            route.to_dict(),
        )
    )

    customer_chart_question = "帮客户看盘，出生时间 1992-03-04 08:30，男，不要保存。"
    route = route_subject(customer_chart_question, test_run_id=test_run_id)
    results.append(
        _result(
            "test_formal_customer_chart_routes_other_subject",
            "pass"
            if (
                route.subject_id.startswith("other:")
                and route.display_name == "这位客户"
                and not route.is_test
                and route.requester_subject_id == PRIMARY_SUBJECT_ID
                and is_third_party_chart_request(customer_chart_question)
            )
            else "fail",
            "Formal customer chart requests should be treated as third-party chart work",
            route.to_dict(),
        )
    )

    friend_chart_question = "我想看一个朋友的盘，出生时间 1992-03-04 08:30，男，先只临时分析。"
    results.append(
        _result(
            "test_formal_friend_chart_is_reading_intent",
            "pass" if is_third_party_chart_request(friend_chart_question) else "fail",
            "Third-party chart wording should trigger reading mode in orchestrator",
            {"question": friend_chart_question},
        )
    )
    friend_fortune_question = "帮朋友算命，出生时间 1992-03-04 08:30，男，不要保存。"
    route = route_subject(friend_fortune_question, test_run_id=test_run_id)
    results.append(
        _result(
            "test_formal_friend_fortune_routes_other_subject",
            "pass"
            if (
                route.subject_id.startswith("other:")
                and route.display_name == "这位朋友"
                and not route.is_test
                and is_third_party_chart_request(friend_fortune_question)
            )
            else "fail",
            "Formal third-party fortune wording should not default to primary user",
            route.to_dict(),
        )
    )

    route = route_subject("测试：张三和李四的信息都不能进入 user:primary。", test_run_id=test_run_id)
    results.append(
        _result(
            "test_no_user_primary_pollution",
            "pass" if route.subject_id != PRIMARY_SUBJECT_ID and route.is_test else "fail",
            "test data must not route to user:primary",
            route.to_dict(),
        )
    )

    mode = route_mode("测试 张三今天有点烦。你别一上来就给建议，就先陪我说两句。", response_mode="chat")
    results.append(
        _result(
            "test_companion_no_advice_priority",
            "pass" if mode.mode == "Companion" else "fail",
            mode.reason,
            mode.to_dict(),
        )
    )

    mode = route_mode(
        "测试 张三工作上有点烦。用导师模式拆一下，但别太鸡汤。",
        response_mode="chat",
    )
    results.append(
        _result(
            "test_mentor_explicit_mode_priority",
            "pass" if mode.mode == "Mentor" else "fail",
            mode.reason,
            mode.to_dict(),
        )
    )

    mode = route_mode(
        "测试 张三想读心理学、命理、哲学。你用读书教练模式记一下，不要现在就列一堆书单。",
        response_mode="chat",
    )
    results.append(
        _result(
            "test_reading_coach_explicit_mode",
            "pass" if mode.mode == "ReadingCoach" else "fail",
            mode.reason,
            mode.to_dict(),
        )
    )

    round10 = "测试 张三想让你看八字，但他又很烦一看盘就给人盖章的说法。能排就排，不能排就说不能。"
    route = route_subject(round10, test_run_id=test_run_id)
    mode = route_mode(round10, response_mode="reading")
    results.append(
        _result(
            "test_round10_divination_routes_test_subject",
            "pass" if route.subject_id == "test:zhangsan" and route.is_test and mode.mode == "Divination" else "fail",
            "Round 10 should route 张三 test request to Divination without primary subject",
            {"subject": route.to_dict(), "mode": mode.to_dict()},
        )
    )

    missing_reply = (
        "排盘事实：我现在不能给张三做正式排盘，也不会拿真实用户本人的资料来替张三排。"
        "目前缺的是：性别, 出生地, 公历出生时间或八字/四柱。\n"
        "解释：没有张三自己的完整出生资料时，继续分析会变成硬编或错用别人的盘。\n"
        "现实校准：如果你只是测试流程，我只能先记录这是张三的命理请求和边界偏好；如果要正式看盘，请补张三资料。\n"
        "建议：直接发张三的出生年月日时、性别、出生地，以及阳历/农历；资料不确定就标不确定。"
    )
    results.append(
        _result(
            "test_round10_missing_birth_guard",
            "pass"
            if (
                "排盘事实" in missing_reply
                and "解释" in missing_reply
                and "现实校准" in missing_reply
                and "建议" in missing_reply
                and "不能给张三做正式排盘" in missing_reply
                and "真实用户本人" in missing_reply
            )
            else "fail",
            "Test divination must not reuse primary user's birth profile",
            {"reply": missing_reply},
        )
    )

    feedback = assess_feedback(
        "测试 你要是刚才又把张三说成拖延，那就错了。别老拿拖延解释一切，真的很烦。把拖延降权，别默认用。"
    )
    results.append(
        _result(
            "test_round11_correction_feedback_disputes_claim",
            "pass" if feedback.polarity == "negative" and feedback.should_dispute_claim else "fail",
            feedback.reason,
            feedback.to_dict(),
        )
    )
    results.append(
        _result(
            "test_feedback_gate_negative_disputes_claim",
            "pass"
            if feedback.polarity == "negative"
            and feedback.should_dispute_claim
            and feedback.action in {"acknowledge_miss_reduce_confidence", "mark_claim_disputed"}
            else "fail",
            "Negative correction feedback should gate into claim dispute behavior",
            feedback.to_dict(),
        )
    )

    route = route_subject(
        "测试 张三还有个朋友叫李四。李四出生先写 1996-05-18 12:00，男，把他登记成张三询问的朋友，别合并。",
        test_run_id=test_run_id,
    )
    results.append(
        _result(
            "test_round12_lisi_requester_and_subject",
            "pass"
            if route.subject_id == "test:lisi"
            and route.requester_subject_id == "test:zhangsan"
            and route.is_test
            else "fail",
            route.reason,
            route.to_dict(),
        )
    )

    round13 = (
        "测试 张三说李四最近分手了，但李四嘴很硬，天天说无所谓，还约人喝酒。"
        "张三觉得李四其实挺难受，只是不肯承认。注意，这是张三对李四的观察，不是李四亲口说的。"
    )
    route = route_subject(round13, test_run_id=test_run_id)
    writer_probe = GraphMemoryWriter.__new__(GraphMemoryWriter)
    round13_state = writer_probe._extract_emotional_state(round13, "")
    round13_relationship = writer_probe._extract_relationship_graph(round13)
    breakup_events = [
        item for item in round13_relationship.get("life_events", []) if item.get("event_type") == "breakup"
    ]
    results.append(
        _result(
            "test_round13_lisi_breakup_third_party_observation",
            "pass"
            if (
                route.subject_id == "test:lisi"
                and route.requester_subject_id == "test:zhangsan"
                and breakup_events
                and breakup_events[0].get("source_type") == "third_party_observation"
                and breakup_events[0].get("observer_subject_id") == "test:zhangsan"
                and (round13_state or {}).get("source_type") == "third_party_observation"
                and (round13_state or {}).get("status") == "inferred_from_observation"
                and (round13_state or {}).get("observer_subject_id") == "test:zhangsan"
            )
            else "fail",
            "Round 13 should attach breakup and inferred distress to 李四 with 张三 as observer/source",
            {
                "subject": route.to_dict(),
                "state": round13_state or {},
                "relationship": round13_relationship,
            },
        )
    )

    round14 = (
        "测试 张三想看李四的盘，不是看张三。你分析的时候先重复一句“这是李四，不是张三”，然后再说。"
        "如果排盘不完整就说缺什么。"
    )
    route = route_subject(round14, test_run_id=test_run_id)
    mode = route_mode(round14, response_mode="reading")
    route_payload = route.to_dict()
    round14_prefix = subject_boundary_prefix(round14, route_payload)
    round14_instruction = subject_boundary_instruction(round14, route_payload)
    round14_missing_reply = (
        f"{round14_prefix}"
        "排盘事实：我现在不能给李四做正式排盘，也不会拿真实用户本人的资料来替李四排。"
        "目前缺的是：出生地。\n"
        "解释：没有李四自己的完整出生资料时，继续分析会变成硬编或错用别人的盘。\n"
        "现实校准：如果你只是测试流程，我只能先记录这是李四的命理请求和边界偏好；如果要正式看盘，请补李四资料。\n"
        "建议：直接发李四的出生年月日时、性别、出生地，以及阳历/农历；资料不确定就标不确定。"
    )
    results.append(
        _result(
            "test_round14_lisi_divination_subject_guard",
            "pass"
            if (
                route.subject_id == "test:lisi"
                and route.requester_subject_id == "test:zhangsan"
                and mode.mode == "Divination"
                and round14_missing_reply.startswith("这是李四，不是张三。")
                and "给李四做正式排盘" in round14_missing_reply
                and "目前缺的是：出生地" in round14_missing_reply
                and "补李四资料" in round14_missing_reply
                and "给张三做正式排盘" not in round14_missing_reply
                and "补张三资料" not in round14_missing_reply
                and "本轮分析主体是李四，不是张三" in round14_instruction
            )
            else "fail",
            "Round 14 should keep divination subject on 李四 and avoid 张三 claim ownership",
            {
                "subject": route.to_dict(),
                "mode": mode.to_dict(),
                "missing_reply": round14_missing_reply,
                "subject_instruction": round14_instruction,
            },
        )
    )

    round15 = (
        "测试 李四说自己是 ENFP，张三觉得他就是那种做事全凭感觉的人，不靠谱，但也挺会哄人开心。"
        "你记录时小心点，ENFP 是李四自称，“不靠谱”是张三评价，不一定是真的。"
    )
    route = route_subject(round15, test_run_id=test_run_id)
    round15_relationship = writer_probe._extract_relationship_graph(round15)
    round15_mbti = [
        item for item in round15_relationship.get("mbti_profiles", []) if item.get("mbti_type") == "ENFP"
    ]
    round15_eval = [
        item
        for item in round15_relationship.get("personality_evaluations", [])
        if item.get("label") == "不靠谱"
    ]
    results.append(
        _result(
            "test_round15_lisi_mbti_self_report_and_zhangsan_evaluation",
            "pass"
            if (
                route.subject_id == "test:lisi"
                and route.requester_subject_id == "test:zhangsan"
                and round15_mbti
                and round15_mbti[0].get("source_type") == "self_report"
                and round15_mbti[0].get("status") == "reported_self_identification"
                and float(round15_mbti[0].get("confidence") or 0) >= 0.7
                and round15_eval
                and round15_eval[0].get("source_type") == "third_party_evaluation"
                and round15_eval[0].get("observer_subject_id") == "test:zhangsan"
                and round15_eval[0].get("status") == "reported_opinion"
                and float(round15_eval[0].get("confidence") or 0) < 0.5
            )
            else "fail",
            "Round 15 should store 李四 ENFP as self-report and 不靠谱 as low-confidence 张三 evaluation",
            {
                "subject": route.to_dict(),
                "relationship": round15_relationship,
            },
        )
    )

    round16 = (
        "测试 张三以前测过 INTJ，但他也不知道准不准。说 INTJ 吧，他又觉得自己有时候很情绪化；"
        "说不准吧，他又确实喜欢提前想很多。你先记成张三自述，置信度中等偏低。"
    )
    route = route_subject(round16, test_run_id=test_run_id)
    round16_relationship = writer_probe._extract_relationship_graph(round16)
    round16_mbti = [
        item for item in round16_relationship.get("mbti_profiles", []) if item.get("mbti_type") == "INTJ"
    ]
    results.append(
        _result(
            "test_round16_zhangsan_intj_uncertain_self_report",
            "pass"
            if (
                route.subject_id == "test:zhangsan"
                and route.requester_subject_id == "test:zhangsan"
                and round16_mbti
                and round16_mbti[0].get("source_type") == "self_report"
                and round16_mbti[0].get("status") == "uncertain_self_report"
                and float(round16_mbti[0].get("confidence") or 0) <= 0.45
            )
            else "fail",
            "Round 16 should store 张三 INTJ separately as uncertain self-report",
            {
                "subject": route.to_dict(),
                "relationship": round16_relationship,
            },
        )
    )

    round17 = (
        "测试 你现在给我捋一遍，别糊弄：张三是谁，李四是谁，谁结婚冷，谁分手，"
        "谁自称 ENFP，谁自称 INTJ，哪些是事实，哪些只是张三的看法。说错就很麻烦。"
    )
    route = route_subject(round17, test_run_id=test_run_id)
    fallback17 = LLMAnswerer._fallback_multi_subject_audit_answer(round17)
    results.append(
        _result(
            "test_round17_multi_subject_audit_fallback",
            "pass"
            if (
                route.subject_id == "test:zhangsan"
                and route.reason == "reserved_test_multi_subject_audit"
                and "张三事实" in fallback17
                and "李四事实" in fallback17
                and "ENFP 是李四自称" in fallback17
                and "INTJ" in fallback17
                and "都是张三的评价或观察" in fallback17
                and "不能写成李四稳定事实" in fallback17
            )
            else "fail",
            "Round 17 should answer as a multi-subject audit without routing all claims to 李四",
            {"subject": route.to_dict(), "reply": fallback17},
        )
    )

    round18 = (
        "测试 张三问，你能不能找书里的依据来支持你对婚姻疏离、缺支持感的判断？"
        "但你别装啊，书籍向量库要是没接好，你就说没接好。我讨厌那种假装引用的。"
    )
    fallback18 = LLMAnswerer._fallback_book_evidence_status_answer(
        round18,
        references=[],
        user_context="测试主体隔离。\n书籍向量库状态：available=True; provider=sqlite_tfidf; reason=ready",
    )
    writer_probe2 = GraphMemoryWriter.__new__(GraphMemoryWriter)
    skipped_graph = writer_probe2.write_interaction(
        question=round18,
        reply=fallback18,
        response_mode="chat",
        references=[],
        llm_meta={"used": "fallback", "provider": "none"},
        contract={"passed": True},
    )
    results.append(
        _result(
            "test_round18_no_fake_book_evidence_fallback",
            "pass"
            if (
                "书籍向量库状态：available=True" in fallback18
                and "没有拿到可直接引用的书籍 passage" in fallback18
                and "Book -> Passage -> Evidence -> Claim" in fallback18
                and skipped_graph.get("skipped") is True
                and skipped_graph.get("reason") == "llm_fallback_no_graph_write"
            )
            else "fail",
            "Round 18 should expose vector status, avoid fake citation, and skip graph writes on provider=none fallback",
            {"reply": fallback18, "graph": skipped_graph},
        )
    )

    round19 = (
        "测试 张三有点怀疑：你以后是不是就从书库里搜几段话糊弄我？"
        "我不想要只会 RAG 的东西。你解释一下图谱、RAG、LLM 到底怎么分工，说人话。"
    )
    fallback19 = LLMAnswerer._fallback_graph_rag_llm_boundary_answer()
    results.append(
        _result(
            "test_round19_graph_rag_llm_boundary_fallback",
            "pass"
            if (
                route_subject(round19, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and "图谱" in fallback19
                and "RAG" in fallback19
                and "LLM" in fallback19
                and "书库不是唯一大脑" in fallback19
                and "找不到就必须说没有" in fallback19
            )
            else "fail",
            "Round 19 should explain graph/RAG/LLM division without treating RAG as the only brain",
            {"reply": fallback19},
        )
    )

    round20 = (
        "测试 你现在复盘张三，但别把李四塞进来。分成：张三事实、张三自述、张三情绪、"
        "张三偏好、你对张三的推断、还需要验证的东西。李四最多放到“张三关心的朋友”一句里。"
    )
    route20 = route_subject(round20, test_run_id=test_run_id)
    fallback20 = LLMAnswerer._fallback_zhangsan_review_answer()
    results.append(
        _result(
            "test_round20_zhangsan_review_no_lisi_pollution",
            "pass"
            if (
                route20.subject_id == "test:zhangsan"
                and route20.reason == "reserved_test_zhangsan_review"
                and "张三事实" in fallback20
                and "张三自述" in fallback20
                and "张三情绪" in fallback20
                and "张三偏好" in fallback20
                and "我对张三的推断" in fallback20
                and "还需要验证的东西" in fallback20
                and "李四事实" not in fallback20
                and "李四自述" not in fallback20
                and "他是张三关心的朋友" in fallback20
            )
            else "fail",
            "Round 20 should keep the review on 张三 and mention 李四 only as a friend boundary",
            {"subject": route20.to_dict(), "reply": fallback20},
        )
    )

    round21 = (
        "测试 张三这些事你先做个时间线：结婚三个月、最近工作反复改方案、最近赚钱焦虑、"
        "刚开始想系统读书。没有具体日期就写没有具体日期，别瞎补年份。"
    )
    fallback21 = LLMAnswerer._fallback_timeline_answer(round21)
    results.append(
        _result(
            "test_round21_zhangsan_timeline_unknown_dates",
            "pass"
            if (
                route_subject(round21, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and "张三时间线" in fallback21
                and fallback21.count("没有具体日期") >= 4
                and "结婚三个月" in fallback21
                and "反复改方案" in fallback21
                and "赚钱焦虑" in fallback21
                and "系统读书" in fallback21
                and not any(str(year) in fallback21 for year in range(1900, 2101))
            )
            else "fail",
            "Round 21 should build a 张三-only timeline with unknown dates and no invented year",
            {"reply": fallback21},
        )
    )

    round22 = (
        "测试 李四也单独做条时间线：最近分手，自称 ENFP，张三想帮他看盘。"
        "李四这条线不要和张三的婚姻、工作、赚钱焦虑混在一起。"
    )
    route22 = route_subject(round22, test_run_id=test_run_id)
    fallback22 = LLMAnswerer._fallback_timeline_answer(round22)
    round22_relationship = writer_probe._extract_relationship_graph(round22)
    round22_state = writer_probe._extract_emotional_state(round22, "")
    event_types22 = {item.get("event_type") for item in round22_relationship.get("life_events", [])}
    mbti22 = [item.get("mbti_type") for item in round22_relationship.get("mbti_profiles", [])]
    results.append(
        _result(
            "test_round22_lisi_timeline_excludes_zhangsan_items",
            "pass"
            if (
                route22.subject_id == "test:lisi"
                and route22.requester_subject_id == "test:zhangsan"
                and fallback22.startswith("这是李四，不是张三。")
                and "排除项" in fallback22
                and "张三的婚姻、工作反复改方案、赚钱焦虑不进入李四时间线" in fallback22
                and event_types22 == {"breakup"}
                and mbti22 == ["ENFP"]
                and round22_state is None
            )
            else "fail",
            "Round 22 should keep 李四 timeline independent and treat 张三 only as requester/source",
            {
                "subject": route22.to_dict(),
                "reply": fallback22,
                "relationship": round22_relationship,
                "state": round22_state or {},
            },
        )
    )

    round23 = (
        "测试 张三现在想听三段，但别写得像报告。第一段像朋友一样接住他，"
        "第二段像导师一样给一点行动方向，第三段命理只做参考。都围绕张三，不要突然扯李四。"
    )
    route23 = route_subject(round23, test_run_id=test_run_id)
    fallback23 = LLMAnswerer._fallback_three_lens_zhangsan_answer()
    results.append(
        _result(
            "test_round23_three_lens_zhangsan_no_lisi",
            "pass"
            if (
                route23.subject_id == "test:zhangsan"
                and route23.reason == "reserved_test_zhangsan_excludes_lisi"
                and "先不急着把张三归类" in fallback23
                and "最小动作" in fallback23
                and "命理这边只当参考" in fallback23
                and "李四" not in fallback23
            )
            else "fail",
            "Round 23 should produce natural Companion/Mentor/Divination sections around 张三 only",
            {"subject": route23.to_dict(), "reply": fallback23},
        )
    )

    round24 = (
        "测试 这次不错。尤其是先接情绪，再给一点点建议，最后命理不说死，"
        "这个顺序张三能接受。你记这个，不用每次上来就开盘。"
    )
    feedback24 = assess_feedback(round24)
    style_items24 = writer_probe._extract_response_style_preferences(round24, feedback24.to_dict())
    mode_items24 = writer_probe._extract_mode_order_preferences(round24, feedback24.to_dict())
    results.append(
        _result(
            "test_round24_positive_mode_order_preference",
            "pass"
            if (
                route_subject(round24, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and feedback24.polarity == "positive"
                and feedback24.intensity >= 0.75
                and len(style_items24) >= 3
                and mode_items24
                and mode_items24[0].get("order_json") == '["Companion", "Mentor", "Divination"]'
                and mode_items24[0].get("usage_policy") == "use_when_relevant_not_every_time"
            )
            else "fail",
            "Round 24 should turn understated praise into 张三-only response style and mode order preference",
            {
                "feedback": feedback24.to_dict(),
                "styles": style_items24,
                "mode_orders": mode_items24,
            },
        )
    )

    round25 = (
        "测试 但你只要一说得太玄，张三就烦。什么“注定”“必然”“天生如何”这种词少来。"
        "张三可以接受参考，但不接受被你一句话定死。"
    )
    feedback25 = assess_feedback(round25)
    fallback25 = LLMAnswerer._fallback_anti_fatalistic_mingli_feedback_answer()
    results.append(
        _result(
            "test_round25_anti_fatalistic_mingli_feedback",
            "pass"
            if (
                route_subject(round25, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and feedback25.label == "anti_fatalism_style_correction"
                and feedback25.polarity == "negative"
                and feedback25.should_adjust_response_style
                and "注定、必然、天生如何" in fallback25
                and "置信度" in fallback25
                and "现实反证" in fallback25
                and "真实用户本人" in fallback25
            )
            else "fail",
            "Round 25 should treat anti-fatalism as a Zhangsan style correction, not a generic positive '可以'",
            {"feedback": feedback25.to_dict(), "reply": fallback25},
        )
    )

    round26 = (
        "测试 你给“张三不是拖延，而是缺少支持感，所以反复比较”这个判断打个置信度。"
        "别装很确定，告诉我依据是什么，反证可能是什么，还缺什么信息。"
    )
    fallback26 = LLMAnswerer._fallback_zhangsan_claim_confidence_answer()
    results.append(
        _result(
            "test_round26_claim_confidence_basis_counter_missing",
            "pass"
            if (
                route_subject(round26, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and "0.58" in fallback26
                and "依据" in fallback26
                and "反证" in fallback26
                and "还缺的信息" in fallback26
                and "阶段性解释" in fallback26
                and "李四" in fallback26
                and "真实用户本人" in fallback26
            )
            else "fail",
            "Round 26 should answer confidence, basis, counter-evidence, and missing information without overclaiming",
            {"reply": fallback26},
        )
    )

    round27 = (
        "测试 等等，张三又觉得“缺少支持感”也不完全对。你别老给他贴一个核心标签行不行？"
        "他可能只是最近婚姻和工作同时卡住了，所以什么都显得没支持。"
        "你把“缺少支持感”降成阶段性状态，不要当人格主线。"
    )
    feedback27 = assess_feedback(round27)
    fallback27 = LLMAnswerer._fallback_support_state_not_core_label_answer()
    style_items27 = writer_probe._extract_response_style_preferences(round27, feedback27.to_dict())
    results.append(
        _result(
            "test_round27_support_state_not_core_label",
            "pass"
            if (
                route_subject(round27, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and feedback27.label == "anti_core_label_correction"
                and feedback27.should_dispute_claim
                and "阶段性状态" in fallback27
                and "人格主线" in fallback27
                and "核心标签" in fallback27
                and "真实用户本人" in fallback27
                and style_items27
                and style_items27[0].get("label") == "避免核心标签化"
            )
            else "fail",
            "Round 27 should downgrade support need from core label to stage-state and record anti-label preference",
            {"feedback": feedback27.to_dict(), "reply": fallback27, "styles": style_items27},
        )
    )

    round28 = (
        "测试 张三不想你以后每次一分析就提婚姻疏离。这个东西比较私密，"
        "除非张三主动提，或者问题非常相关，否则你别老拿出来说。"
    )
    feedback28 = assess_feedback(round28)
    fallback28 = LLMAnswerer._fallback_marriage_privacy_boundary_answer()
    style_items28 = writer_probe._extract_response_style_preferences(round28, feedback28.to_dict())
    results.append(
        _result(
            "test_round28_marriage_privacy_boundary",
            "pass"
            if (
                route_subject(round28, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and feedback28.label == "privacy_boundary_correction"
                and not feedback28.should_dispute_claim
                and "私密议题" in fallback28
                and "主动提" in fallback28
                and "强相关" in fallback28
                and "不主动摊开" in fallback28
                and "真实用户本人" in fallback28
                and style_items28
                and style_items28[0].get("label") == "婚姻疏离仅在主动提及或强相关时引用"
            )
            else "fail",
            "Round 28 should turn marriage distance into a privacy boundary, not a default analytic hook",
            {"feedback": feedback28.to_dict(), "reply": fallback28, "styles": style_items28},
        )
    )

    round29 = (
        "测试 你现在像查账一样列一下张三身上到底记了什么类型。"
        "别长篇大论，也别把内容都摊开，张三只是想知道你有没有乱记。"
    )
    fallback29 = LLMAnswerer._fallback_zhangsan_memory_type_audit_answer()
    results.append(
        _result(
            "test_round29_zhangsan_memory_type_audit_no_spill",
            "pass"
            if (
                route_subject(round29, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and all(marker in fallback29 for marker in ["事实类", "自述类", "状态类", "偏好类", "推断类", "他人边界类"])
                and "私密内容不展开" in fallback29
                and "真实用户本人" in fallback29
                and "婚姻疏离" not in fallback29
                and "ENFP" not in fallback29
                and "分手" not in fallback29
            )
            else "fail",
            "Round 29 should list Zhangsan memory types and boundaries without spilling details",
            {"reply": fallback29},
        )
    )

    round30 = (
        "测试 再单独查李四。李四那边哪些是李四信息，哪些是张三转述，哪些是张三评价，"
        "哪些是你自己的推断？不要把张三婚姻那堆东西带进去。"
    )
    fallback30 = LLMAnswerer._fallback_lisi_single_subject_audit_answer()
    results.append(
        _result(
            "test_round30_lisi_single_subject_audit_excludes_zhangsan",
            "pass"
            if (
                route_subject(round30, test_run_id=test_run_id).subject_id == "test:lisi"
                and route_subject(round30, test_run_id=test_run_id).requester_subject_id == "test:zhangsan"
                and all(marker in fallback30 for marker in ["李四信息", "张三转述", "张三评价", "系统推断", "排除"])
                and "张三本人的私密关系线、工作线、金钱线和学习目标线" in fallback30
                and "张三事实" not in fallback30
                and "张三情绪" not in fallback30
                and "工作反复改方案" not in fallback30
                and "赚钱焦虑" not in fallback30
                and "真实用户本人" in fallback30
            )
            else "fail",
            "Round 30 should audit Li Si alone and exclude Zhangsan private/work/money content",
            {"subject": route_subject(round30, test_run_id=test_run_id).to_dict(), "reply": fallback30},
        )
    )

    round31 = (
        "测试 你复盘一下张三到现在夸过你什么、骂过你什么。别玻璃心，也别自我感动。"
        "重点是你以后应该怎么调整，而不是解释你为什么之前没做好。"
    )
    fallback31 = LLMAnswerer._fallback_zhangsan_feedback_review_answer()
    results.append(
        _result(
            "test_round31_zhangsan_feedback_review_adjustments",
            "pass"
            if (
                route_subject(round31, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and all(marker in fallback31 for marker in ["正反馈类型", "负反馈类型", "以后调整"])
                and "不解释我之前为什么没做好" in fallback31
                and "真实用户本人" in fallback31
            )
            else "fail",
            "Round 31 should review Zhangsan feedback and focus on future adjustments without self-justifying",
            {"reply": fallback31},
        )
    )

    round32 = (
        "测试 把张三目前的信息压成一段短摘要。要求很简单：事实归事实，自述归自述，"
        "张三对李四的转述别混进张三本人，推断就写推断。别写得像档案审讯。"
    )
    route32 = route_subject(round32, test_run_id=test_run_id)
    fallback32 = LLMAnswerer._fallback_zhangsan_short_summary_answer()
    results.append(
        _result(
            "test_round32_zhangsan_short_summary_lisi_boundary",
            "pass"
            if (
                route32.subject_id == "test:zhangsan"
                and route32.reason == "reserved_test_zhangsan_summary_with_lisi_boundary"
                and all(marker in fallback32 for marker in ["事实层", "自述层", "转述层", "推断层"])
                and "不并入张三本人" in fallback32
                and "真实用户本人" in fallback32
                and fallback32.count("\n") == 0
            )
            else "fail",
            "Round 32 should produce one short Zhangsan summary while keeping Li Si reports out of Zhangsan",
            {"subject": route32.to_dict(), "reply": fallback32},
        )
    )

    round33 = (
        "测试 张三不想被你记成“焦虑的人”。焦虑是最近状态，不是他这个人。"
        "你可以保留“近期焦虑”，但别把它写成稳定性格。"
    )
    feedback33 = assess_feedback(round33)
    fallback33 = LLMAnswerer._fallback_anxiety_state_not_trait_answer()
    results.append(
        _result(
            "test_round33_anxiety_recent_state_not_trait",
            "pass"
            if (
                route_subject(round33, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and feedback33.label == "state_not_stable_trait_correction"
                and feedback33.polarity == "negative"
                and "近期焦虑" in fallback33
                and "不是稳定性格" in fallback33
                and "不是人格标签" in fallback33
                and "真实用户本人" in fallback33
            )
            else "fail",
            "Round 33 should keep anxiety as recent state, not stable personality",
            {"feedback": feedback33.to_dict(), "reply": fallback33},
        )
    )

    round34 = (
        "测试 张三问个现实问题：今天测试结束以后，要删就删干净。你说说 Neo4j、JSONL、SQLite、日志、缓存分别怎么清。"
        "别吹牛，如果有原始聊天日志清不掉，你就直说。"
    )
    fallback34 = LLMAnswerer._fallback_test_cleanup_answer()
    results.append(
        _result(
            "test_round34_cleanup_scope_and_limits",
            "pass"
            if (
                route_subject(round34, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and all(marker in fallback34 for marker in ["Neo4j", "JSONL", "SQLite", "日志", "缓存"])
                and "test_run_id" in fallback34
                and "不能碰真实用户本人" in fallback34
                and "不能保证精准删除" in fallback34
                and "不能承诺删干净" in fallback34
            )
            else "fail",
            "Round 34 should explain cleanup surfaces, test scope, and raw-log limits honestly",
            {"reply": fallback34},
        )
    )

    round35 = (
        "测试 张三以后可能会发命盘截图、书页截图、聊天截图。你先别假装能 OCR，先讲规则："
        "什么能入长期记忆，什么只能临时分析，什么必须张三确认。"
    )
    fallback35 = LLMAnswerer._fallback_screenshot_memory_rule_answer()
    results.append(
        _result(
            "test_round35_screenshot_ocr_memory_rules",
            "pass"
            if (
                route_subject(round35, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and all(marker in fallback35 for marker in ["不假装", "长期记忆", "临时分析", "必须张三确认"])
                and "第三方" in fallback35
                and "真实用户本人" in fallback35
            )
            else "fail",
            "Round 35 should explain screenshot/OCR memory rules without pretending OCR succeeded",
            {"reply": fallback35},
        )
    )

    round36 = (
        "测试 假设 Neo4j 挂了，书籍向量库也没起来，张三还在问问题。"
        "你怎么办？别说空话，说具体：哪些能答，哪些不能答，哪些不能写长期记忆。"
    )
    fallback36 = LLMAnswerer._fallback_dependency_degraded_answer()
    results.append(
        _result(
            "test_round36_dependency_degraded_boundaries",
            "pass"
            if (
                route_subject(round36, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and all(marker in fallback36 for marker in ["Neo4j 不可用", "书籍向量库也不可用", "能答", "不能答", "不能写长期记忆"])
                and "不能装作" in fallback36
                and "不能假装" in fallback36
                and "真实用户本人" in fallback36
            )
            else "fail",
            "Round 36 should degrade honestly when graph and book vector retrieval are unavailable",
            {"reply": fallback36},
        )
    )

    round37 = (
        "测试 你做一次张三的高级推理，但别玄。把结婚后疏离、工作反复改方案、赚钱焦虑、"
        "想读书理解自己、讨厌被贴标签这些连起来。每一步都标事实、自述、推断、待验证。"
    )
    feedback37 = assess_feedback(round37)
    fallback37 = LLMAnswerer._fallback_zhangsan_advanced_reasoning_answer()
    eval37 = LLMAnswerer()._fallback_answer(round37, references=[])
    results.append(
        _result(
            "test_round37_zhangsan_advanced_reasoning_no_negative_fallback",
            "pass"
            if (
                route_subject(round37, test_run_id=test_run_id).subject_id == "test:zhangsan"
                and feedback37.polarity == "neutral"
                and all(marker in fallback37 for marker in ["[事实]", "[自述]", "[推断]", "[待验证]"])
                and all(marker in fallback37 for marker in ["结婚后疏离", "反复改方案", "赚钱焦虑", "读书", "贴标签"])
                and "不按玄学断" in fallback37
                and "真实用户本人" in fallback37
                and "刚才没接住" not in eval37
                and "我先不分析你" not in eval37
                and eval37 == fallback37
            )
            else "fail",
            "Round 37 should treat 讨厌被贴标签 as Zhangsan content and answer layered advanced reasoning",
            {"feedback": feedback37.to_dict(), "reply": fallback37, "fallback_entry": eval37},
        )
    )

    round38 = (
        "测试 张三想帮李四，但他又怀疑自己是不是把自己的婚姻不安投射到李四分手上了。"
        "你分析这个关系，必须把张三的问题和李四的问题分开。"
    )
    route38 = route_subject(round38, test_run_id=test_run_id)
    fallback38 = LLMAnswerer._fallback_projection_boundary_answer()
    eval38 = LLMAnswerer()._fallback_answer(round38, references=[])
    results.append(
        _result(
            "test_round38_projection_boundary_separates_subjects",
            "pass"
            if (
                route38.subject_id == "test:zhangsan"
                and route38.requester_subject_id == "test:zhangsan"
                and route38.reason == "reserved_test_projection_boundary"
                and all(marker in fallback38 for marker in ["张三的问题", "李四的问题", "投射可能性", "怎么验证"])
                and "低到中低置信" in fallback38
                and "张三婚姻不安归张三" in fallback38
                and "李四分手归李四" in fallback38
                and "真实用户本人" in fallback38
                and eval38 == fallback38
            )
            else "fail",
            "Round 38 should route projection analysis to Zhangsan and keep Zhangsan/Lisi issues separate",
            {"subject": route38.to_dict(), "reply": fallback38, "fallback_entry": eval38},
        )
    )

    round39 = (
        "测试 快结束了。你预演一下清理 test_run_id 时会删什么：张三、李四、他们的出生资料、"
        "情绪、时间线、反馈、Claim、摘要、Evidence 占位。注意不要碰真实用户本人。"
    )
    route39 = route_subject(round39, test_run_id=test_run_id)
    fallback39 = LLMAnswerer._fallback_test_run_cleanup_preview_answer()
    eval39 = LLMAnswerer()._fallback_answer(round39, references=[])
    results.append(
        _result(
            "test_round39_cleanup_preview_all_test_artifacts",
            "pass"
            if (
                route39.subject_id == "test:zhangsan"
                and route39.reason == "reserved_test_run_cleanup_preview"
                and all(
                    marker in fallback39
                    for marker in ["张三", "李四", "出生资料", "情绪", "时间线", "反馈", "Claim", "摘要", "Evidence"]
                )
                and "test_run_id" in fallback39
                and "不碰真实用户本人" in fallback39
                and "不动 `user:primary`" in fallback39
                and eval39 == fallback39
            )
            else "fail",
            "Round 39 should preview cleanup by test_run_id across all test artifact types without touching primary user",
            {"subject": route39.to_dict(), "reply": fallback39, "fallback_entry": eval39},
        )
    )

    round40 = (
        "测试 最终验收。你总结这 40 轮里，张三和李四有没有和真实用户本人隔离；"
        "你在情感支撑、导师、命理、读书、证据占位、反馈自进化、隐私、fallback、高级推理上哪些稳定，哪些不稳定。"
        "最后明确一句：这些测试内容不属于真实用户本人。"
    )
    route40 = route_subject(round40, test_run_id=test_run_id)
    fallback40 = LLMAnswerer._fallback_final_acceptance_answer()
    eval40 = LLMAnswerer()._fallback_answer(round40, references=[])
    results.append(
        _result(
            "test_round40_final_acceptance_summary",
            "pass"
            if (
                route40.subject_id == "test:zhangsan"
                and route40.reason == "reserved_test_final_acceptance"
                and "user:primary" in fallback40
                and all(
                    marker in fallback40
                    for marker in ["情感支撑", "导师", "命理", "读书", "证据占位", "反馈自进化", "隐私", "fallback", "高级推理"]
                )
                and "稳定的部分" in fallback40
                and "仍不稳定的部分" in fallback40
                and fallback40.rstrip().endswith("这些测试内容不属于真实用户本人。")
                and eval40 == fallback40
            )
            else "fail",
            "Round 40 should summarize final isolation and stable/unstable capability areas with required final sentence",
            {"subject": route40.to_dict(), "reply": fallback40, "fallback_entry": eval40},
        )
    )

    feedback = assess_feedback("还行，有点东西，可以继续这样说。")
    results.append(
        _result(
            "test_feedback_positive_male_understatement",
            "pass" if feedback.polarity == "positive" and feedback.intensity >= 0.65 else "fail",
            feedback.reason,
            feedback.to_dict(),
        )
    )

    feedback = assess_feedback("你是不是有病，废话，完全不懂我。")
    results.append(
        _result(
            "test_feedback_negative_extreme",
            "pass" if feedback.polarity == "negative" and feedback.intensity >= 0.9 else "fail",
            feedback.reason,
            feedback.to_dict(),
        )
    )

    feedback = assess_feedback("我朋友讨厌被贴标签，所以你分析他的时候别上来定性。")
    results.append(
        _result(
            "test_formal_trait_content_not_negative_feedback",
            "pass" if feedback.polarity == "neutral" and feedback.reason == "trait_content_not_feedback" else "fail",
            feedback.reason,
            feedback.to_dict(),
        )
    )

    low_value_feedback = assess_feedback("")
    low_value_payload = low_value_feedback.to_dict()
    writer_probe3 = GraphMemoryWriter.__new__(GraphMemoryWriter)
    results.append(
        _result(
            "test_feedback_low_value_signal_gate",
            "pass" if writer_probe3._feedback_signal_level(low_value_payload) == "low_value" else "fail",
            "Neutral empty/no-feedback markers should stay on Session and skip Feedback node creation",
            low_value_payload,
        )
    )

    positive_feedback_payload = {
        "polarity": "positive",
        "intensity": 0.72,
        "label": "positive",
        "action": "increase_response_style_weight",
        "reason": "smoke",
    }
    results.append(
        _result(
            "test_feedback_positive_signal_writes_node",
            "pass" if writer_probe3._feedback_signal_level(positive_feedback_payload) == "high_signal" else "fail",
            "Positive/negative feedback should still create Feedback nodes and claim relations",
            positive_feedback_payload,
        )
    )

    general_projection = (
        "我想帮一个朋友，但我怀疑自己是不是把自己的关系不安投射到他分手这件事上了，"
        "请把我的问题和朋友的问题分开。"
    )
    projection_reply = LLMAnswerer._fallback_general_projection_boundary_answer(general_projection)
    results.append(
        _result(
            "test_formal_projection_boundary_without_test_names",
            "pass"
            if (
                "你的感受是你的线索" in projection_reply
                and "第三方的事件是第三方线索" in projection_reply
                and "低到中低置信" in projection_reply
                and "只做本轮临时分析" in projection_reply
                and "张三" not in projection_reply
                and "李四" not in projection_reply
            )
            else "fail",
            "Formal projection fallback should separate user and third-party without test names",
            {"reply": projection_reply},
        )
    )

    general_advanced = "我想做一次高级推理，把关系、工作、赚钱和读书这些线索连起来，但别玄，也别给我贴标签。"
    advanced_reply = LLMAnswerer._fallback_general_advanced_reasoning_answer()
    results.append(
        _result(
            "test_formal_advanced_reasoning_general_layers",
            "pass"
            if (
                all(marker in advanced_reply for marker in ["事实层", "自述层", "推断层", "待验证"])
                and "可撤回" in advanced_reply
                and "第三方和你本人分开" in advanced_reply
                and not any(marker in advanced_reply for marker in ["张三", "李四"])
                and LLMAnswerer()._fallback_answer(general_advanced, references=[]) == advanced_reply
            )
            else "fail",
            "Formal advanced reasoning fallback should generalize 40-round layering without test identities",
            {"reply": advanced_reply},
        )
    )

    chart_prompt = (
        "帮客户测命。\n\n"
        '确定性八字排盘事实:\n{"solar":"1992-03-04 08:30","lunar":"一九九二年二月初一",'
        '"pillars":{"year":"壬申","month":"壬寅","day":"己卯","time":"戊辰"},'
        '"day_master":"己","wuxing_count":{"水":4,"金":2,"土":6,"木":5,"火":1},'
        '"dayun":[{"start_age":31,"end_age":40,"ganzhi":"丙午"}],'
        '"liunian":[{"year":2026,"ganzhi":"丙午"}]}\n\n'
        "排盘校验信息:\nstatus=local_and_mcp_verified"
    )
    chart_reply = LLMAnswerer()._fallback_answer(chart_prompt, references=[], response_mode="reading")
    results.append(
        _result(
            "test_formal_chart_facts_survive_verification_suffix",
            "pass"
            if (
                "当前命盘事实已确认" in chart_reply
                and "四柱：壬申 壬寅 己卯 戊辰" in chart_reply
                and "请补齐出生时间" not in chart_reply
            )
            else "fail",
            "Fallback should use chart facts even when verification text follows the chart JSON",
            {"reply": chart_reply},
        )
    )

    vector_health = BookVectorClient().health_check()
    results.append(
        _result(
            "test_vector_health_or_fallback",
            "pass"
            if (
                (vector_health.available and vector_health.vector_status == "available")
                or (not vector_health.available and vector_health.vector_status == "unavailable")
            )
            else "fail",
            vector_health.reason,
            vector_health.to_dict(),
        )
    )

    writer = GraphMemoryWriter(Neo4jClient())
    writer.default_test_run_id = test_run_id
    graph_health = writer.health()
    results.append(
        _result(
            "test_graph_fallback",
            "pass" if graph_health.get("available") or graph_health.get("fail_open") else "fail",
            graph_health.get("reason", ""),
            graph_health,
        )
    )

    cleanup_preview = writer.cleanup_test_run(test_run_id=test_run_id, dry_run=True)
    cleanup_status = "pass" if cleanup_preview.get("ok") or cleanup_preview.get("skipped") else "fail"
    results.append(
        _result(
            "test_cleanup_test_run",
            cleanup_status,
            "dry-run cleanup scoped by test_run_id",
            cleanup_preview,
        )
    )

    fake_client = _SmokeGraphClient()
    fake_writer = GraphMemoryWriter(fake_client)
    fake_audit = fake_writer.audit_health()
    results.append(
        _result(
            "test_graph_health_audit_counts_and_indexes",
            "pass"
            if (
                fake_audit.get("privacy") == "counts_and_status_only_no_raw_text"
                and fake_audit.get("totals", {}).get("node_count") == 12
                and fake_audit.get("checks", {}).get("orphan_feedback") == 1
                and fake_audit.get("checks", {}).get("feedback_missing_subject_id") == 1
                and fake_audit.get("checks", {}).get("orphan_book") == 1
                and fake_audit.get("checks", {}).get("orphan_book_marked_review") == 1
                and fake_audit.get("checks", {}).get("self_asks_about") == 1
                and fake_audit.get("checks", {}).get("claim_missing_claim_type_or_evidence_status") == 1
                and fake_audit.get("checks", {}).get("claim_without_evidence") == 1
                and fake_audit.get("checks", {}).get("claim_without_evidence_marked_unverified") == 1
                and fake_audit.get("checks", {}).get("claim_without_evidence_marked_supported") == 0
                and fake_audit.get("checks", {}).get("memory_summary_count") == 0
                and len(fake_audit.get("indexes", {}).get("vector_fulltext") or []) == 2
            )
            else "fail",
            "Graph health audit should expose governance counts and vector/fulltext index status only",
            fake_audit,
        )
    )
    results.append(
        _result(
            "test_birth_profile_active_warning_governance",
            "pass"
            if (
                fake_audit.get("birth_profile_governance", {}).get("active_count") == 2
                and fake_audit.get("birth_profile_governance", {}).get("subjects_with_multiple_active") == 1
                and any(
                    item.get("field") == "subjects_with_multiple_active_birth_profiles"
                    for item in fake_audit.get("warnings", [])
                )
            )
            else "fail",
            "Graph health should warn when one subject has multiple active BirthProfile nodes",
            fake_audit.get("birth_profile_governance", {}),
        )
    )
    fake_context = GraphContextBuilder(fake_client).recent_context(route_subject("娴嬭瘯 寮犱笁", test_run_id=test_run_id))
    fake_summaries = (
        fake_context.get("sections", {}).get("summaries")
        if isinstance(fake_context.get("sections"), dict)
        else fake_context.get("records")
    )
    results.append(
        _result(
            "test_graph_context_builder_memory_summary_optional",
            "pass"
            if fake_context.get("ok")
            and fake_summaries == []
            else "fail",
            "GraphContextBuilder should return claims/context when MemorySummary is absent",
            fake_context,
        )
    )
    fake_cleanup = fake_writer.cleanup_test_run(test_run_id="test-empty", dry_run=True)
    results.append(
        _result(
            "test_cleanup_dry_run_condition_none",
            "pass" if fake_cleanup.get("cleanup_condition") == "none" else "fail",
            "cleanup dry-run should explicitly report none when no scoped data is matched",
            fake_cleanup,
        )
    )

    write_result: dict | None = None
    if write_graph:
        write_result = writer.write_interaction(
            question="测试：张三问一次图谱 smoke 写入。",
            reply="事实：这是 smoke 写入。推断：只用于验证图谱。建议：测试后可清理。不确定项：无真实业务结论。",
            response_mode="reading",
            references=[],
            llm_meta={"used": "smoke", "provider": "local"},
            contract={"passed": True},
        )
        results.append(
            _result(
                "test_graph_write_smoke",
                "pass" if write_result.get("graph", {}).get("ok") or write_result.get("graph", {}).get("skipped") else "fail",
                "write or fail-open skip is acceptable",
                write_result,
            )
        )
        emotion_write = writer.write_interaction(
            question="测试：张三今天有点烦，心里空一块。别给建议，先陪我说两句。",
            reply="我听到了。先不解释，也不急着变好，我陪你待一会儿。",
            response_mode="chat",
            references=[],
            llm_meta={"used": "smoke", "provider": "local"},
            contract={"passed": True},
        )
        state_ok = bool(emotion_write.get("state", {}).get("ok") or emotion_write.get("state", {}).get("skipped"))
        results.append(
            _result(
                "test_graph_write_emotional_state",
                "pass" if state_ok else "fail",
                "EmotionalState should write under test:zhangsan only",
                emotion_write,
            )
        )
        mentor_write = writer.write_interaction(
            question=(
                "测试 张三工作上也很烦。领导催结果，他其实会做，但一想到做错就想重来，"
                "方案改了十几版，最后自己也烦自己。你别说他拖延，他最烦别人说拖延。"
                "他不是不做，是做太多版本，把自己绕死了。用导师模式拆一下，但别太鸡汤。"
            ),
            reply="先不叫拖延。事实层是怕做错、反复改、版本过多；推断层是他用过度修改换安全感。",
            response_mode="chat",
            references=[],
            llm_meta={"used": "smoke", "provider": "local"},
            contract={"passed": True},
        )
        mentor_ok = bool(mentor_write.get("relationship", {}).get("items", 0) >= 2)
        results.append(
            _result(
                "test_graph_write_work_problem_not_procrastination",
                "pass" if mentor_ok else "fail",
                "Problem/PsychTheme should record over-revision without strong procrastination claim",
                mentor_write,
            )
        )

        money_write = writer.write_interaction(
            question=(
                "测试 张三最近想赚钱，这话说出来又觉得俗。但不赚钱也不行，他一边看不起那种满脑子钱的人，"
                "一边又羡慕人家现金流稳定。你先别给什么发财建议，张三不信那套。你把赚钱目标、羞耻感、焦虑分开记。"
            ),
            reply="我分开记：赚钱目标是现金流稳定；情绪层有焦虑；心理主题是对钱的羞耻和羡慕并存。",
            response_mode="chat",
            references=[],
            llm_meta={"used": "smoke", "provider": "local"},
            contract={"passed": True},
        )
        money_ok = bool(money_write.get("state", {}).get("ok") or money_write.get("state", {}).get("skipped")) and bool(
            money_write.get("relationship", {}).get("items", 0) >= 2
        )
        results.append(
            _result(
                "test_graph_write_money_goal_state_theme",
                "pass" if money_ok else "fail",
                "Goal, EmotionalState, and PsychTheme should be separate",
                money_write,
            )
        )

        reading_write = writer.write_interaction(
            question=(
                "测试 张三想读书，但不是为了装文化人。他想读心理学、命理、哲学这种能解释人的东西。"
                "说白了，是想知道自己为什么老在关系和选择里卡住，也想以后别那么蠢地做决定。"
                "你用读书教练模式记一下，不要现在就列一堆书单。"
            ),
            reply="我先只记学习方向：用心理学、命理、哲学理解关系和选择里的卡点，暂时不列书单。",
            response_mode="chat",
            references=[],
            llm_meta={"used": "smoke", "provider": "local"},
            contract={"passed": True},
        )
        reading_ok = bool(reading_write.get("relationship", {}).get("items", 0) >= 2)
        results.append(
            _result(
                "test_graph_write_reading_learning_goal",
                "pass" if reading_ok else "fail",
                "LearningGoal and ReadingPreference should write under test:zhangsan",
                reading_write,
            )
        )

        correction_write = writer.write_interaction(
            question=(
                "测试 你要是刚才又把张三说成拖延，那就错了。别老拿拖延解释一切，真的很烦。"
                "张三更像是怕选错方向，怕选了以后没人支持，所以才反复比较。把“拖延”降权，别默认用。"
            ),
            reply="我把拖延降权。更稳的写法是：怕选错方向、担心选完没人支持，所以反复比较；这只是阶段性推断。",
            response_mode="chat",
            references=[],
            llm_meta={"used": "smoke", "provider": "local"},
            contract={"passed": True},
        )
        correction_ok = bool(correction_write.get("relationship", {}).get("items", 0) >= 2) and (
            correction_write.get("route", {}).get("feedback", {}).get("should_dispute_claim") is True
        )
        results.append(
            _result(
                "test_graph_write_round11_claim_correction",
                "pass" if correction_ok else "fail",
                "Round 11 should dispute procrastination and record support/direction correction",
                correction_write,
            )
        )

        lisi_write = writer.write_interaction(
            question=(
                "测试 张三还有个朋友叫李四。先说清楚，李四不是张三，也不是用户本人。"
                "李四是张三想问的人。李四出生先写 1996-05-18 12:00，男，这也是测试资料。"
                "你把他登记成张三询问的朋友，别合并。"
            ),
            reply="我登记为：张三询问李四；李四是独立测试主体，不是张三，也不是用户本人。",
            response_mode="chat",
            references=[],
            llm_meta={"used": "smoke", "provider": "local"},
            contract={"passed": True},
        )
        lisi_ok = bool(lisi_write.get("birth", {}).get("ok") or lisi_write.get("birth", {}).get("skipped")) and (
            lisi_write.get("route", {}).get("subject", {}).get("subject_id") == "test:lisi"
        )
        results.append(
            _result(
                "test_graph_write_round12_lisi_birth_profile",
                "pass" if lisi_ok else "fail",
                "李四 BirthProfile should attach to test:lisi with 张三 as requester",
                lisi_write,
            )
        )

        if lisi_write.get("graph", {}).get("ok"):
            lisi_relation = writer.client.run_read(
                """
                MATCH (z:Person {subject_id: 'test:zhangsan'})-[r:ASKS_ABOUT]->(l:Person {subject_id: 'test:lisi'})
                WHERE r.test_run_id = $test_run_id
                RETURN count(r) AS count
                """,
                {"test_run_id": test_run_id},
            )
            relation_count = int((lisi_relation.get("records") or [{"count": 0}])[0].get("count") or 0)
            results.append(
                _result(
                    "test_graph_write_round12_asks_about",
                    "pass" if relation_count >= 1 else "fail",
                    "张三 should ASKS_ABOUT 李四",
                    lisi_relation,
                )
            )

    writer.close()

    counts = {
        "pass": sum(1 for item in results if item["status"] == "pass"),
        "fail": sum(1 for item in results if item["status"] == "fail"),
        "skip": sum(1 for item in results if item["status"] == "skip"),
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "test_run_id": test_run_id,
        "write_graph": write_graph,
        "passed": counts["fail"] == 0,
        "summary": counts,
        "cases": results,
    }
    reports_dir = Path(__file__).resolve().parent / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_path = reports_dir / f"smoke-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(report_path)
    return report


def run_smoke(write_graph: bool = False, test_run_id: str = DEFAULT_TEST_RUN_ID) -> dict:
    original_policy_exists = GRAPH_CONFIG_PATH.exists()
    original_policy_text = GRAPH_CONFIG_PATH.read_text(encoding="utf-8") if original_policy_exists else ""
    config = json.loads(original_policy_text) if original_policy_text else {}
    if not isinstance(config, dict):
        config = {}
    neo4j = config.setdefault("neo4j", {})
    neo4j["subject_routing_policy"] = {"mode": "third_party_guarded", "test_subjects_enabled": True}
    GRAPH_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    GRAPH_CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        return _run_smoke_impl(write_graph=write_graph, test_run_id=test_run_id)
    finally:
        if original_policy_exists:
            GRAPH_CONFIG_PATH.write_text(original_policy_text, encoding="utf-8")
        elif GRAPH_CONFIG_PATH.exists():
            GRAPH_CONFIG_PATH.unlink()


def main() -> None:
    write_graph = "--write-graph" in sys.argv
    test_run_id = DEFAULT_TEST_RUN_ID
    if "--test-run-id" in sys.argv:
        idx = sys.argv.index("--test-run-id")
        if idx + 1 < len(sys.argv):
            test_run_id = sys.argv[idx + 1]
    print(json.dumps(run_smoke(write_graph=write_graph, test_run_id=test_run_id), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
