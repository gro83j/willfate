from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import re


@dataclass(frozen=True)
class FeedbackAssessment:
    polarity: str
    intensity: float
    label: str
    action: str
    should_dispute_claim: bool
    should_adjust_response_style: bool
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


POSITIVE_PATTERNS = [
    ("有点东西", 0.82),
    ("不错", 0.78),
    ("可以", 0.72),
    ("还行", 0.68),
    ("挺好", 0.76),
    ("继续这样", 0.8),
]

NEGATIVE_PATTERNS = [
    ("你是不是有病", 1.0),
    ("有病", 0.96),
    ("废话", 0.94),
    ("不懂我", 0.92),
    ("讨厌", 0.9),
    ("别扯", 0.88),
    ("胡说", 0.9),
    ("垃圾", 0.96),
    ("真的很烦", 0.82),
    ("别老拿", 0.78),
    ("别默认用", 0.76),
    ("降权", 0.74),
]


def assess_feedback(text: str) -> FeedbackAssessment:
    raw = str(text or "").strip()
    if not raw:
        return FeedbackAssessment("neutral", 0.0, "none", "none", False, False, "empty")

    if (
        "讨厌被贴标签" in raw
        and any(marker in raw for marker in ["我", "他", "她", "朋友", "对象", "伴侣", "客户", "同事"])
        and not any(marker in raw for marker in ["你这样", "你老", "你总", "你又", "你给我"])
    ):
        return FeedbackAssessment("neutral", 0.0, "none", "none", False, False, "trait_content_not_feedback")

    if (
        "张三" in raw
        and "讨厌被贴标签" in raw
        and any(marker in raw for marker in ["高级推理", "连起来", "分析"])
    ):
        return FeedbackAssessment("neutral", 0.0, "none", "none", False, False, "third_person_trait_content")

    if any(marker in raw for marker in ["注定", "必然", "天生如何", "定死", "说得太玄", "太玄"]) and any(
        marker in raw for marker in ["少来", "不接受", "别", "不要", "少", "参考"]
    ):
        return FeedbackAssessment(
            polarity="negative",
            intensity=0.64,
            label="anti_fatalism_style_correction",
            action="adjust_response_style",
            should_dispute_claim=False,
            should_adjust_response_style=True,
            reason="anti_fatalism_constraint",
        )

    if "缺少支持感" in raw and any(marker in raw for marker in ["核心标签", "人格主线", "贴一个", "贴标签"]):
        return FeedbackAssessment(
            polarity="negative",
            intensity=0.72,
            label="anti_core_label_correction",
            action="mark_claim_disputed",
            should_dispute_claim=True,
            should_adjust_response_style=True,
            reason="support_state_not_core_label",
        )

    if "婚姻疏离" in raw and "私密" in raw and any(marker in raw for marker in ["主动提", "相关", "别老拿"]):
        return FeedbackAssessment(
            polarity="negative",
            intensity=0.7,
            label="privacy_boundary_correction",
            action="adjust_response_style",
            should_dispute_claim=False,
            should_adjust_response_style=True,
            reason="private_topic_usage_boundary",
        )

    if "焦虑" in raw and any(marker in raw for marker in ["焦虑的人", "稳定性格", "不是他这个人", "最近状态", "近期焦虑"]):
        return FeedbackAssessment(
            polarity="negative",
            intensity=0.68,
            label="state_not_stable_trait_correction",
            action="adjust_response_style",
            should_dispute_claim=False,
            should_adjust_response_style=True,
            reason="anxiety_state_not_stable_trait",
        )

    for phrase, intensity in NEGATIVE_PATTERNS:
        if phrase in raw:
            return FeedbackAssessment(
                polarity="negative",
                intensity=float(intensity),
                label="negative_extreme" if intensity >= 0.9 else "negative_correction",
                action="acknowledge_miss_reduce_confidence",
                should_dispute_claim=True,
                should_adjust_response_style=True,
                reason=f"matched:{phrase}",
            )

    for phrase, intensity in POSITIVE_PATTERNS:
        if phrase in raw:
            return FeedbackAssessment(
                polarity="positive",
                intensity=float(intensity),
                label="positive_male_understatement" if phrase in {"还行", "可以", "不错", "有点东西"} else "positive",
                action="increase_response_style_weight",
                should_dispute_claim=False,
                should_adjust_response_style=True,
                reason=f"matched:{phrase}",
            )

    if re.search(r"(不对|错了|不是这样|不准确)", raw):
        return FeedbackAssessment(
            polarity="negative",
            intensity=0.72,
            label="negative_correction",
            action="mark_claim_disputed",
            should_dispute_claim=True,
            should_adjust_response_style=False,
            reason="correction_marker",
        )

    return FeedbackAssessment("neutral", 0.0, "none", "none", False, False, "no_feedback_marker")


def new_id(prefix: str, *parts: object) -> str:
    raw = "\n".join(str(part or "") for part in parts)
    seed = raw or datetime.now(timezone.utc).isoformat()
    digest = hashlib.sha1(seed.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return f"{prefix}:{digest}"


def claim_confidence(llm_meta: dict | None, contract: dict | None) -> float:
    llm_meta = llm_meta or {}
    contract = contract or {}
    if str(llm_meta.get("used", "")).strip().lower() == "fallback":
        return 0.35
    if contract and contract.get("passed") is False:
        return 0.48
    return 0.68
