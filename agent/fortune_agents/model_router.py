from __future__ import annotations

from dataclasses import dataclass, field


GPT_56_TERRA_MODEL = "gpt-5.6-terra"
DEEPSEEK_V4_PRO_MODEL = "deepseek-v4-pro"
GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD = 600_000
DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD = 400_000

HIGH_RISK_TASK_TYPES = {
    "formal_reading",
    "final_destiny_judgement",
    "complex_psychology",
    "philosophy_integration",
    "crisis_sensitive",
}
DEEPSEEK_ASSIST_TASK_TYPES = {
    "retrieval_rewrite",
    "summary",
    "draft",
    "preprocess",
    "structured_progress",
    "handoff_digest",
    "simple_chat",
}
COMPLEXITY_HIGH = {"high", "deep", "complex"}
RISK_HIGH = {"high", "critical"}


@dataclass(frozen=True)
class ModelRoute:
    primary_model: str
    support_models: tuple[str, ...] = field(default_factory=tuple)
    route_kind: str = "normal"
    action: str = "run"
    can_degrade_to_deepseek_final: bool = False
    fallback_behavior: str = "none"
    user_level_limit_applied: bool = False
    task_cost_estimate_applied: bool = False
    handoff_token_threshold: int = GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD
    notes: tuple[str, ...] = field(default_factory=tuple)


def handoff_threshold_for_model(model: str) -> int:
    normalized = model.strip().lower()
    if normalized == GPT_56_TERRA_MODEL:
        return GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD
    if normalized == DEEPSEEK_V4_PRO_MODEL:
        return DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD
    raise ValueError(f"unsupported_model:{model!r}")


def route_task(
    *,
    prompt: str = "",
    task_type: str = "normal_chat",
    complexity: str = "normal",
    risk_level: str = "normal",
    gpt_available: bool = True,
    deepseek_available: bool = True,
) -> ModelRoute:
    task_type = task_type.strip().lower()
    complexity = complexity.strip().lower()
    risk_level = risk_level.strip().lower()
    deep_task = _is_deep_task(prompt=prompt, task_type=task_type, complexity=complexity)
    high_risk = risk_level in RISK_HIGH or task_type in HIGH_RISK_TASK_TYPES
    assist_task = task_type in DEEPSEEK_ASSIST_TASK_TYPES and not high_risk and not deep_task

    if high_risk:
        return _gpt_route(
            route_kind="high_risk_final_judgement",
            gpt_available=gpt_available,
            deepseek_available=deepseek_available,
            notes=(
                "GPT-5.6 Terra owns final judgement for high-risk destiny, psychology, and philosophy tasks.",
                "DeepSeek may prepare context but cannot replace GPT-5.6 Terra as final judge.",
            ),
        )

    if deep_task:
        return _gpt_route(
            route_kind="deep_complex_dialogue",
            gpt_available=gpt_available,
            deepseek_available=deepseek_available,
            notes=(
                "Complex or deep dialogue must not fall back to a brief answer.",
                "If GPT-5.6 Terra is slow, return structured progress, queue, or later continuation.",
            ),
        )

    if assist_task and deepseek_available:
        return ModelRoute(
            primary_model=DEEPSEEK_V4_PRO_MODEL,
            support_models=(GPT_56_TERRA_MODEL,),
            route_kind="deepseek_assist",
            action="run",
            can_degrade_to_deepseek_final=False,
            fallback_behavior="escalate_to_gpt_for_final_if_needed",
            handoff_token_threshold=DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD,
            notes=(
                "DeepSeek v4 pro handles preprocessing, rewriting, summaries, drafts, and transition work.",
                "No user-level usage limit or task-level cost estimate is applied.",
            ),
        )

    if deepseek_available and complexity in {"low", "simple"} and task_type == "simple_chat":
        return ModelRoute(
            primary_model=DEEPSEEK_V4_PRO_MODEL,
            support_models=(),
            route_kind="low_reasoning_chat",
            action="run",
            can_degrade_to_deepseek_final=True,
            fallback_behavior="normal_chat_only",
            handoff_token_threshold=DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD,
            notes=("Low-reasoning chat may use DeepSeek when it does not affect formal conclusions.",),
        )

    return _gpt_route(
        route_kind="default_gpt_primary",
        gpt_available=gpt_available,
        deepseek_available=deepseek_available,
        notes=("GPT-5.6 Terra remains the default owner for user-visible integrated answers.",),
    )


def _gpt_route(
    *,
    route_kind: str,
    gpt_available: bool,
    deepseek_available: bool,
    notes: tuple[str, ...],
) -> ModelRoute:
    if gpt_available:
        return ModelRoute(
            primary_model=GPT_56_TERRA_MODEL,
            support_models=(DEEPSEEK_V4_PRO_MODEL,) if deepseek_available else (),
            route_kind=route_kind,
            action="run",
            can_degrade_to_deepseek_final=False,
            fallback_behavior="structured_progress_only",
            handoff_token_threshold=GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD,
            notes=notes + ("Time and turn counts are soft signals only, not hard handoff limits.",),
        )
    return ModelRoute(
        primary_model=GPT_56_TERRA_MODEL,
        support_models=(DEEPSEEK_V4_PRO_MODEL,) if deepseek_available else (),
        route_kind=route_kind,
        action="queue_or_continue",
        can_degrade_to_deepseek_final=False,
        fallback_behavior="progress_handoff",
        handoff_token_threshold=GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD,
        notes=notes
        + (
            "GPT-5.6 Terra unavailable: keep the task queued or provide structured progress without a final brief answer.",
        ),
    )


def _is_deep_task(*, prompt: str, task_type: str, complexity: str) -> bool:
    if complexity in COMPLEXITY_HIGH:
        return True
    if task_type in {"deep_dialogue", "formal_reading", "complex_question", "long_context"}:
        return True
    markers = ("深度", "复杂", "长期", "正式解盘", "心理", "哲学", "整合", "复盘")
    return any(marker in prompt for marker in markers)
