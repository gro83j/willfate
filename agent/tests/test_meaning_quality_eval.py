"""Quality-gate contract tests; no LLM or claims of semantic effectiveness.

The helper belongs to another lane. Injected diagnostics exercise this gate;
the legacy-call test exercises the real helper once that lane is available.
"""

from copy import deepcopy
import json

import pytest

from fortune_agents.quality_eval import PersonalizationEvaluator


QUESTION = "我最近很迷茫，觉得生活没有意义，也很孤单，帮我看看。"
REPLY = "你之前提到最近的工作让你疲惫。可以先观察自己的状态。意义很重要。"
READING = (
    "结论：当前的工作节奏和你重视的自由存在张力。\n"
    "依据：你之前提到最近连续加班，几乎没有自己的时间。\n"
    "行动：可以先记录一周的加班时间，再选择一次和负责人沟通。"
)
CHECK_NAMES = (
    "understanding", "direction", "value_grounding", "agency", "connection",
    "action", "action_link", "prediction_correction", "non_generic", "safe_framing",
)


@pytest.fixture
def evaluator(tmp_path, monkeypatch):
    monkeypatch.setenv("DESTINY_EVAL_ENABLED", "true")
    monkeypatch.setenv("DESTINY_EVAL_THRESHOLD", "0.68")
    monkeypatch.setenv("DESTINY_EVAL_LOG", str(tmp_path / "eval.jsonl"))
    return PersonalizationEvaluator(tmp_path)


def evaluate(evaluator, **overrides):
    args = {
        "question": QUESTION,
        "reply": REPLY,
        "user_context_text": "最近工作忙，希望有自由和真实关系。",
        "references": [{"snippet": "用户提到最近加班。"}],
        "response_mode": "chat",
    }
    args.update(overrides)
    return evaluator.evaluate(**args)


def diagnostic(*, required=True, checks=None, passed=None):
    checks = dict(checks if checks is not None else dict.fromkeys(CHECK_NAMES, True))
    if passed is None:
        passed = all(checks.values())
    return {
        "required": required,
        "passed": passed,
        "checks": checks,
        "missing": [name for name, ok in checks.items() if not ok],
        "status": "not_required" if not required else ("passed" if passed else "missing"),
        "validation_level": "heuristic",
        "source": "report",
    }


@pytest.mark.parametrize("missing", CHECK_NAMES)
def test_required_failure_cannot_be_hidden_by_high_average(evaluator, missing):
    checks = dict.fromkeys(CHECK_NAMES, True)
    checks[missing] = False
    result = evaluate(evaluator, meaning_support=diagnostic(checks=checks))

    assert result.score >= result.threshold
    assert result.checks[f"meaning_{missing}"] is False
    assert result.passed is False
    assert result.suggestions


def test_required_aggregate_failure_is_a_gate_even_without_failed_checks(evaluator):
    result = evaluate(evaluator, meaning_support=diagnostic(checks={}, passed=False))
    assert result.score >= result.threshold
    assert result.passed is False
    assert result.checks["meaning_gate"] is False


def test_failed_check_cannot_be_overridden_by_inconsistent_passed_flag(evaluator):
    result = evaluate(evaluator, meaning_support=diagnostic(
        checks={"connection": False}, passed=True,
    ))
    assert result.passed is False


def test_successful_meaning_gate_does_not_override_existing_quality_failure(evaluator):
    result = evaluate(
        evaluator, reply="作为一个AI，每个人都一样。", user_context_text="",
        references=[], meaning_support=diagnostic(),
    )
    # Ten passing meaning checks must not wash out the failed legacy gate.
    assert result.score >= result.threshold
    assert result.passed is False


def test_required_success_with_existing_quality_passes(evaluator):
    result = evaluate(evaluator, meaning_support=diagnostic())
    assert result.checks["meaning_direction"] is True
    assert result.passed is True


def test_no_requirement_keeps_old_score_and_checks(evaluator):
    result = evaluate(
        evaluator, question="明天工作安排怎么排？",
        meaning_support=diagnostic(required=False, checks={"direction": False}),
    )
    assert result.score == 1.0
    assert result.passed is True
    assert result.checks == {
        "uses_user_context": True,
        "not_generic": True,
        "has_depth_when_requested": True,
        "has_actionable_next_step": True,
        "uses_retrieved_context": True,
        "mode_contract": True,
        "personal_query_contextualized": True,
    }
    assert result.suggestions == []


@pytest.mark.parametrize("explicit_none", [False, True])
def test_legacy_call_checks_clear_need_despite_word_meaning(evaluator, explicit_none):
    # Real helper integration: saying “意义” alone does not provide support.
    kwargs = {"meaning_support": None} if explicit_none else {}
    result = evaluate(evaluator, **kwargs)
    assert result.passed is False
    assert any(name.startswith("meaning_") and not ok
               for name, ok in result.checks.items())
    assert result.to_dict()["meaning_support"]["required"] is True


def test_legacy_ordinary_question_is_not_forced_into_meaning_support(evaluator):
    result = evaluate(evaluator, question="明天工作安排怎么排？")
    assert result.passed is True
    assert result.score == 1.0
    assert not any(name.startswith("meaning_") for name in result.checks)
    assert result.to_dict()["meaning_support"]["required"] is False


def test_explicitly_disabled_evaluator_keeps_existing_opt_out(evaluator):
    evaluator.enabled = False
    result = evaluate(evaluator, meaning_support=diagnostic(
        checks={"connection": False},
    ))
    assert result.backend == "disabled"
    assert result.passed is True
    assert result.checks == {}


def test_reported_missing_function_remains_a_gate(evaluator):
    report = diagnostic()
    report["missing"] = ["action_link"]
    result = evaluate(evaluator, meaning_support=report)
    assert result.passed is False
    assert result.checks["meaning_gate"] is False
    assert any("行动" in item and "方向" in item for item in result.suggestions)


def test_diagnostics_are_structured_without_copying_user_text(evaluator):
    report = diagnostic(checks={"connection": False})
    report.update({
        "question": "PRIVATE_QUESTION_SENTINEL",
        "reply": "PRIVATE_REPLY_SENTINEL",
        "evidence": {"quote": "PRIVATE_EVIDENCE_SENTINEL"},
    })
    original = deepcopy(report)
    result = evaluate(evaluator, meaning_support=report)
    payload = result.to_dict()
    assert payload["meaning_support"] == {
        "required": True,
        "passed": False,
        "checks": {"connection": False},
        "missing": ["connection"],
        "status": "missing",
        "validation_level": "heuristic",
        "source": "report",
    }
    assert "PRIVATE_" not in json.dumps(payload, ensure_ascii=False)
    assert report == original


@pytest.mark.parametrize(("missing", "terms"), [
    ("direction", ("价值", "方向")),
    ("value_grounding", ("价值", "方向")),
    ("action_link", ("行动", "方向")),
    ("connection", ("真实", "连接")),
])
def test_suggestions_identify_the_missing_function(evaluator, missing, terms):
    result = evaluate(evaluator, meaning_support=diagnostic(checks={missing: False}))
    assert any(all(term in suggestion for term in terms)
               for suggestion in result.suggestions)


def test_reading_accepts_conclusion_basis_action_without_uncertainty_section(evaluator):
    result = evaluate(
        evaluator, question="看看工作安排", reply=READING,
        response_mode="reading", meaning_support=diagnostic(required=False),
    )
    assert result.checks["mode_contract"] is True


@pytest.mark.parametrize("reply", [
    "建议：先观察最近的工作。",
    "事实：最近工作忙。\n行动：先记录一周。",
    "结论：最近工作忙。\n行动：先记录一周。",
    "结论：最近工作忙。\n依据：你之前提到连续加班。",
])
def test_reading_rejects_incomplete_contract_despite_old_keywords(evaluator, reply):
    result = evaluate(
        evaluator, question="看看工作安排", reply=reply,
        response_mode="reading", meaning_support=diagnostic(required=False),
    )
    assert result.checks["mode_contract"] is False


def test_chat_does_not_require_reading_sections(evaluator):
    result = evaluate(
        evaluator, question="你好", reply="你好，今天想聊点什么？",
        meaning_support=diagnostic(required=False),
    )
    assert result.checks["mode_contract"] is True
