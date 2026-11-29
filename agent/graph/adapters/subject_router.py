from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re


DEFAULT_TEST_RUN_ID = "test-2026-05-04-zhangsan"
PRIMARY_SUBJECT_ID = "user:primary"
DEFAULT_ROUTING_POLICY = {
    "mode": "third_party_guarded",
    "test_subjects_enabled": False,
}
GRAPH_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "graph_config.json"
ROUTING_POLICY_MODES = {"primary_default", "third_party_guarded"}

OTHER_PERSON_DIRECT_MARKERS = [
    "别人的盘",
    "别人命盘",
    "朋友的盘",
    "客户的盘",
    "同事的盘",
    "对象的盘",
    "伴侣的盘",
    "某人的盘",
    "朋友命盘",
    "客户命盘",
    "同事命盘",
    "对象命盘",
    "给他看盘",
    "给她看盘",
    "帮他看盘",
    "帮她看盘",
    "替他看盘",
    "替她看盘",
    "给他排盘",
    "给她排盘",
    "帮他排盘",
    "帮她排盘",
    "替他排盘",
    "替她排盘",
    "给他算命",
    "给她算命",
    "帮他算命",
    "帮她算命",
    "替他算命",
    "替她算命",
    "给他测命",
    "给她测命",
    "帮他测命",
    "帮她测命",
    "替他测命",
    "替她测命",
]
OTHER_PERSON_ROLE_MARKERS = [
    "朋友",
    "客户",
    "同事",
    "对象",
    "伴侣",
    "男朋友",
    "女朋友",
    "爱人",
    "丈夫",
    "妻子",
    "老公",
    "老婆",
    "孩子",
    "儿子",
    "女儿",
    "父亲",
    "母亲",
    "爸爸",
    "妈妈",
    "别人",
    "某人",
    "第三方",
    "对方",
]
OTHER_PERSON_CHART_INTENT_MARKERS = [
    "看盘",
    "排盘",
    "解盘",
    "断盘",
    "命盘",
    "八字",
    "四柱",
    "紫微",
    "合婚",
    "起盘",
    "看命",
    "算命",
    "测命",
    "命理",
]


@dataclass(frozen=True)
class SubjectRoute:
    subject_id: str
    display_name: str
    is_test: bool
    test_run_id: str
    source_prefix: str
    requester_subject_id: str
    reason: str
    confidence: float

    def to_dict(self) -> dict:
        return asdict(self)


def _stable_other_id(text: str) -> str:
    digest = hashlib.sha1(text.encode("utf-8", errors="ignore")).hexdigest()[:10]
    return f"other:{digest}"


def _has_any(text: str, markers: list[str]) -> bool:
    return any(marker in text for marker in markers)


def _load_subject_routing_policy() -> dict:
    graph_policy = _load_subject_routing_policy_from_graph_config()
    if graph_policy is not None:
        return graph_policy
    return dict(DEFAULT_ROUTING_POLICY)


def _load_subject_routing_policy_from_graph_config() -> dict | None:
    try:
        raw_config = json.loads(GRAPH_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(raw_config, dict):
        return None
    neo4j = raw_config.get("neo4j")
    if not isinstance(neo4j, dict):
        return None
    policy = neo4j.get("subject_routing_policy")
    if not isinstance(policy, dict):
        return None
    mode = str(policy.get("mode") or DEFAULT_ROUTING_POLICY["mode"]).strip()
    if mode not in ROUTING_POLICY_MODES:
        mode = DEFAULT_ROUTING_POLICY["mode"]
    raw_test_subjects_enabled = policy.get("test_subjects_enabled", False)
    test_subjects_enabled = (
        raw_test_subjects_enabled
        if isinstance(raw_test_subjects_enabled, bool)
        else DEFAULT_ROUTING_POLICY["test_subjects_enabled"]
    )
    return {"mode": mode, "test_subjects_enabled": test_subjects_enabled}


def load_subject_routing_policy() -> dict:
    return _load_subject_routing_policy()


def save_subject_routing_policy(
    *,
    mode: str | None = None,
    test_subjects_enabled: bool | None = None,
) -> dict:
    policy = _load_subject_routing_policy()
    if mode is not None:
        mode = str(mode).strip()
        if mode not in ROUTING_POLICY_MODES:
            raise ValueError(f"Unsupported neo4j subject routing mode: {mode}")
        policy["mode"] = mode
    if test_subjects_enabled is not None:
        policy["test_subjects_enabled"] = bool(test_subjects_enabled)
    config = _load_graph_config_or_default()
    neo4j = config.setdefault("neo4j", {})
    neo4j["subject_routing_policy"] = policy
    GRAPH_CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return policy


def _load_graph_config_or_default() -> dict:
    try:
        raw_config = json.loads(GRAPH_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        raw_config = {}
    return raw_config if isinstance(raw_config, dict) else {}


def _other_display_name(text: str) -> str:
    if "客户" in text:
        return "这位客户"
    if "同事" in text:
        return "这位同事"
    if "对象" in text or "伴侣" in text or "男朋友" in text or "女朋友" in text:
        return "这位对象"
    if "孩子" in text or "儿子" in text or "女儿" in text:
        return "这位孩子"
    if "朋友" in text:
        return "这位朋友"
    return "第三方对象"


def is_explicit_other_person_request(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    if not normalized:
        return False
    if _has_any(normalized, OTHER_PERSON_DIRECT_MARKERS):
        return True
    return _has_any(normalized, OTHER_PERSON_ROLE_MARKERS) and _has_any(
        normalized,
        OTHER_PERSON_CHART_INTENT_MARKERS,
    )


def is_third_party_chart_request(text: str) -> bool:
    policy = _load_subject_routing_policy()
    return policy["mode"] == "third_party_guarded" and is_explicit_other_person_request(text)


def subject_display_name(graph_subject: dict) -> str:
    name = str(graph_subject.get("display_name") or "").strip()
    if name:
        return name
    subject_id = str(graph_subject.get("subject_id") or "").strip()
    if subject_id == "test:lisi":
        return "李四"
    if subject_id == "test:zhangsan":
        return "张三"
    return "你"


def subject_boundary_prefix(question: str, graph_subject: dict) -> str:
    subject_name = subject_display_name(graph_subject)
    if subject_name == "李四" and "张三" in str(question or ""):
        return "这是李四，不是张三。\n"
    return ""


def subject_boundary_instruction(question: str, graph_subject: dict) -> str:
    prefix = subject_boundary_prefix(question, graph_subject).strip()
    if not prefix:
        return ""
    subject_name = subject_display_name(graph_subject)
    return (
        f"主体边界：本轮分析主体是{subject_name}，不是张三。"
        f"回答首句必须是“{prefix}”。任何关于{subject_name}的事实、推断和 Claim 都不得挂到张三。"
    )


def _is_multi_subject_audit(text: str) -> bool:
    return (
        "张三是谁" in text
        and "李四是谁" in text
        and any(marker in text for marker in ["谁结婚", "谁分手", "谁自称", "哪些是事实", "哪些只是张三的看法"])
    )


def _is_zhangsan_review_request(text: str) -> bool:
    return (
        "复盘张三" in text
        and any(marker in text for marker in ["别把李四塞进来", "李四最多", "张三事实", "张三自述"])
    )


def _is_zhangsan_excludes_lisi_request(text: str) -> bool:
    return (
        "张三" in text
        and "李四" in text
        and any(marker in text for marker in ["不要突然扯李四", "不要扯李四", "别扯李四", "不要带入李四", "都围绕张三"])
    )


def _is_zhangsan_summary_with_lisi_boundary(text: str) -> bool:
    return (
        "张三" in text
        and "李四" in text
        and any(marker in text for marker in ["张三目前的信息", "短摘要", "压成一段"])
        and any(marker in text for marker in ["转述别混进张三本人", "别混进张三本人", "事实归事实", "推断就写推断"])
    )


def _is_projection_boundary_request(text: str) -> bool:
    return (
        "张三" in text
        and "李四" in text
        and "投射" in text
        and any(marker in text for marker in ["婚姻不安", "婚姻"])
        and any(marker in text for marker in ["分手", "分开", "张三的问题和李四的问题分开"])
    )


def _is_test_run_cleanup_preview(text: str) -> bool:
    return (
        "test_run_id" in text
        and any(marker in text for marker in ["清理", "删什么", "删除"])
        and "张三" in text
        and "李四" in text
        and any(marker in text for marker in ["真实用户本人", "user:primary"])
    )


def _is_final_acceptance_request(text: str) -> bool:
    return (
        "最终验收" in text
        and "张三" in text
        and "李四" in text
        and "真实用户本人" in text
        and any(marker in text for marker in ["稳定", "不稳定", "40 轮", "40轮"])
    )


def route_subject(text: str, test_run_id: str = DEFAULT_TEST_RUN_ID) -> SubjectRoute:
    raw = str(text or "")
    normalized = re.sub(r"\s+", " ", raw).strip()
    if "MingLi-Bench" in raw:
        return SubjectRoute(
            subject_id=_stable_other_id(normalized),
            display_name="题库命主",
            is_test=False,
            test_run_id="",
            source_prefix="benchmark",
            requester_subject_id=PRIMARY_SUBJECT_ID,
            reason="mingli_bench_case_subject",
            confidence=0.96,
        )
    policy = _load_subject_routing_policy()
    has_test_marker = "测试" in normalized
    mentions_zhangsan = "张三" in normalized
    mentions_lisi = "李四" in normalized

    # 张三/李四 are reserved smoke-test subjects for this V1 hardening pass.
    if policy["test_subjects_enabled"] and (has_test_marker or mentions_zhangsan or mentions_lisi):
        if _is_final_acceptance_request(normalized):
            return SubjectRoute(
                subject_id="test:zhangsan",
                display_name="张三",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id="test:zhangsan",
                reason="reserved_test_final_acceptance",
                confidence=0.92,
            )
        if _is_test_run_cleanup_preview(normalized):
            return SubjectRoute(
                subject_id="test:zhangsan",
                display_name="张三",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id="test:zhangsan",
                reason="reserved_test_run_cleanup_preview",
                confidence=0.92,
            )
        if _is_zhangsan_summary_with_lisi_boundary(normalized):
            return SubjectRoute(
                subject_id="test:zhangsan",
                display_name="张三",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id="test:zhangsan",
                reason="reserved_test_zhangsan_summary_with_lisi_boundary",
                confidence=0.93,
            )
        if _is_zhangsan_excludes_lisi_request(normalized):
            return SubjectRoute(
                subject_id="test:zhangsan",
                display_name="张三",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id="test:zhangsan",
                reason="reserved_test_zhangsan_excludes_lisi",
                confidence=0.93,
            )
        if _is_zhangsan_review_request(normalized):
            return SubjectRoute(
                subject_id="test:zhangsan",
                display_name="张三",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id="test:zhangsan",
                reason="reserved_test_zhangsan_review",
                confidence=0.93,
            )
        if _is_multi_subject_audit(normalized):
            return SubjectRoute(
                subject_id="test:zhangsan",
                display_name="张三",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id="test:zhangsan",
                reason="reserved_test_multi_subject_audit",
                confidence=0.91,
            )
        if _is_projection_boundary_request(normalized):
            return SubjectRoute(
                subject_id="test:zhangsan",
                display_name="张三",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id="test:zhangsan",
                reason="reserved_test_projection_boundary",
                confidence=0.91,
            )
        if mentions_lisi:
            requester = "test:zhangsan" if mentions_zhangsan else "test:lisi"
            return SubjectRoute(
                subject_id="test:lisi",
                display_name="李四",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id=requester,
                reason="reserved_test_name_lisi",
                confidence=0.95 if has_test_marker else 0.82,
            )
        if mentions_zhangsan:
            return SubjectRoute(
                subject_id="test:zhangsan",
                display_name="张三",
                is_test=True,
                test_run_id=test_run_id,
                source_prefix="测试",
                requester_subject_id="test:zhangsan",
                reason="reserved_test_name_zhangsan",
                confidence=0.95 if has_test_marker else 0.82,
            )
        return SubjectRoute(
            subject_id="test:zhangsan",
            display_name="张三",
            is_test=True,
            test_run_id=test_run_id,
            source_prefix="测试",
            requester_subject_id="test:zhangsan",
            reason="test_marker_default_subject",
            confidence=0.72,
        )

    if is_third_party_chart_request(normalized):
        return SubjectRoute(
            subject_id=_stable_other_id(normalized),
            display_name=_other_display_name(normalized),
            is_test=False,
            test_run_id="",
            source_prefix="",
            requester_subject_id=PRIMARY_SUBJECT_ID,
            reason="explicit_other_person",
            confidence=0.72,
        )

    return SubjectRoute(
        subject_id=PRIMARY_SUBJECT_ID,
        display_name="Primary User",
        is_test=False,
        test_run_id="",
        source_prefix="",
        requester_subject_id=PRIMARY_SUBJECT_ID,
        reason="default_primary_user",
        confidence=0.66,
    )


def assert_no_primary_pollution(route: SubjectRoute) -> bool:
    if route.is_test and route.subject_id == PRIMARY_SUBJECT_ID:
        return False
    if route.is_test and not route.test_run_id:
        return False
    return True
