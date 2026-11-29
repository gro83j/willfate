from __future__ import annotations

from calendar import monthrange
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

import fortune_agents.divination_snapshot as snapshot_module
import fortune_agents.orchestrator as orchestrator_module
from fortune_agents.divination_snapshot import (
    TAIBU_MCP_PACKAGE,
    TAIBU_MCP_VERSION,
    format_snapshot_for_prompt,
)
from fortune_agents.interpretation_contract import InterpretationContract
from fortune_agents.orchestrator import DestinyStudioAgentSystem


def dynamic_coverage_status(question: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    implementation = getattr(snapshot_module, "dynamic_coverage_status", None)
    if not callable(implementation):
        pytest.fail("dynamic_coverage_status is not implemented")
    return implementation(question, snapshot)


def dynamic_repair_failure_metadata(
    question: str,
    snapshot: dict[str, Any],
    *,
    stage: str,
    target_source: str,
) -> dict[str, Any]:
    implementation = getattr(snapshot_module, "dynamic_repair_failure_metadata", None)
    if not callable(implementation):
        pytest.fail("dynamic_repair_failure_metadata is not implemented")
    return implementation(
        question,
        snapshot,
        stage=stage,
        target_source=target_source,
    )


def _snapshot(
    *,
    start: str,
    end: str,
    scan_mode: str,
    expected_samples: int,
    actual_samples: int | None = None,
    ziwei_complete: bool = True,
    astrology_complete: bool = True,
    ziwei_missing: list[str] | None = None,
    astrology_missing: list[str] | None = None,
    ziwei_errors: list[dict[str, str]] | None = None,
    astrology_error: str = "",
) -> dict[str, Any]:
    actual = expected_samples if actual_samples is None else actual_samples
    return {
        "ok": ziwei_complete and astrology_complete,
        "source": "taibu-mcp",
        "engine_versions": {
            "taibu-mcp": TAIBU_MCP_VERSION,
            "package": TAIBU_MCP_PACKAGE,
        },
        "temporal_scope": {
            "timezone": "Asia/Shanghai",
            "query_time": "2026-08-30T12:00:00+08:00",
            "forecast": {
                "explicit": True,
                "start_date": start,
                "end_date": end,
                "scan_mode": scan_mode,
                "sample_count": expected_samples,
                "precise_day_eligible": scan_mode == "daily",
            },
        },
        "tools_requested": ["ziwei_horoscope", "astrology"],
        "tools": {
            "ziwei_horoscope": {
                "ok": ziwei_complete,
                "summary": {"盘面条件": "岁运结合原局"},
                "sample_errors": list(ziwei_errors or []),
            },
            "astrology": {
                "ok": astrology_complete,
                "error": astrology_error,
                "sample_errors": [],
            },
        },
        "coverage": {
            "ziwei_horoscope": {
                "complete": ziwei_complete,
                "missing_fields": list(ziwei_missing or []),
                "sample_count": actual,
            },
            "astrology": {
                "complete": astrology_complete,
                "missing_fields": list(astrology_missing or []),
                "sample_count": actual,
                "baseline_conflicts": [],
            },
            "timing": {
                "precise_window_supported": bool(
                    scan_mode == "daily" and ziwei_complete and astrology_complete
                )
            },
        },
        "auto_repair_attempted": False,
        "auto_repair_succeeded": False,
        "warnings": [],
    }


@pytest.mark.parametrize(
    ("question", "snapshot", "expected_complete", "missing_target_field"),
    [
        (
            "请正式看2026年9月的事业应期",
            _snapshot(
                start="2026-09-01",
                end="2026-09-30",
                scan_mode="daily",
                expected_samples=30,
            ),
            True,
            "",
        ),
        (
            "请看2026年9月28日至10月3日的感情应期",
            _snapshot(
                start="2026-09-28",
                end="2026-10-02",
                scan_mode="daily",
                expected_samples=5,
            ),
            False,
            "target_end",
        ),
        (
            "用西占行运看2026年9月8日",
            _snapshot(
                start="2026-09-08",
                end="2026-09-08",
                scan_mode="daily",
                expected_samples=1,
                astrology_complete=False,
                astrology_missing=["宫位宫头"],
            ),
            False,
            "",
        ),
    ],
)
def test_generic_dynamic_coverage_decides_month_cross_month_and_single_date(
    question: str,
    snapshot: dict[str, Any],
    expected_complete: bool,
    missing_target_field: str,
) -> None:
    status = dynamic_coverage_status(question, snapshot)

    assert status["required"] is True
    assert status["complete"] is expected_complete
    if missing_target_field:
        assert missing_target_field in status["missing_coverage_fields"]["target"]
    if "西占" in question:
        assert "宫位宫头" in status["missing_coverage_fields"]["astrology"]


def test_weekly_scope_requires_weekly_samples_without_claiming_daily_precision() -> None:
    snapshot = _snapshot(
        start="2027-01-01",
        end="2027-12-31",
        scan_mode="weekly",
        expected_samples=53,
    )
    snapshot["coverage"]["timing"]["precise_window_supported"] = False

    status = dynamic_coverage_status("请正式看2027年的事业应期", snapshot)

    assert status["complete"] is True
    assert status["scan_mode"] == "weekly"
    assert status["daily_precision_expected"] is False
    assert status["expected_sample_count"] == 53


def test_dynamic_coverage_rejects_stale_tool_target_arguments() -> None:
    snapshot = _snapshot(
        start="2026-09-08",
        end="2026-09-10",
        scan_mode="daily",
        expected_samples=3,
    )
    snapshot["tools"]["ziwei_horoscope"]["arguments"] = {
        "target_start": "2026-09-08",
        "target_end": "2026-09-09",
        "sample_count": 2,
    }

    status = dynamic_coverage_status(
        "请正式看2026年9月8日至10日的事业应期",
        snapshot,
    )

    assert status["complete"] is False
    assert "tool_target_end" in status["missing_coverage_fields"]["ziwei"]
    assert "tool_sample_count" in status["missing_coverage_fields"]["ziwei"]


def test_preflight_rebuilds_a_stale_target_once(monkeypatch: pytest.MonkeyPatch) -> None:
    stale = _snapshot(
        start="2026-09-08",
        end="2026-09-09",
        scan_mode="daily",
        expected_samples=2,
    )
    repaired = _snapshot(
        start="2026-09-08",
        end="2026-09-10",
        scan_mode="daily",
        expected_samples=3,
    )
    calls: list[dict[str, Any]] = []

    def fake_build(question: str, profile: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        calls.append({"question": question, "profile": profile, **kwargs})
        return deepcopy(stale if len(calls) == 1 else repaired)

    monkeypatch.setattr(orchestrator_module, "build_divination_snapshot", fake_build)

    result = DestinyStudioAgentSystem._preflight_divination_snapshot(
        "请看2026年9月8日至10日的事业应期",
        {"profile_id": "primary"},
    )

    assert len(calls) == 2
    assert all(call["_auto_repair_allowed"] is False for call in calls)
    assert result["auto_repair_attempted"] is True
    assert result["auto_repair_succeeded"] is True
    assert result["dynamic_repair"]["coverage_complete"] is True


def test_preflight_complete_coverage_does_not_rebuild(monkeypatch: pytest.MonkeyPatch) -> None:
    complete = _snapshot(
        start="2026-09-08",
        end="2026-09-10",
        scan_mode="daily",
        expected_samples=3,
    )
    calls = 0

    def fake_build(question: str, profile: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return deepcopy(complete)

    monkeypatch.setattr(orchestrator_module, "build_divination_snapshot", fake_build)

    result = DestinyStudioAgentSystem._preflight_divination_snapshot(
        "请看2026年9月8日至10日的事业应期",
        {},
    )

    assert calls == 1
    assert result["auto_repair_attempted"] is False
    assert result["dynamic_repair"]["coverage_complete"] is True


def test_preflight_rebuilds_relative_target_from_an_old_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    current_start = now.date().replace(day=1)
    current_end = now.date().replace(day=monthrange(now.year, now.month)[1])
    previous_end = current_start - timedelta(days=1)
    previous_start = previous_end.replace(day=1)
    stale = _snapshot(
        start=previous_start.isoformat(),
        end=previous_end.isoformat(),
        scan_mode="daily",
        expected_samples=previous_end.day,
    )
    stale["temporal_scope"]["query_time"] = (
        f"{previous_start.isoformat()}T12:00:00+08:00"
    )
    repaired = _snapshot(
        start=current_start.isoformat(),
        end=current_end.isoformat(),
        scan_mode="daily",
        expected_samples=current_end.day,
    )
    calls = 0

    def fake_build(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return deepcopy(stale if calls == 1 else repaired)

    monkeypatch.setattr(orchestrator_module, "build_divination_snapshot", fake_build)

    result = DestinyStudioAgentSystem._preflight_divination_snapshot(
        "请正式看本月的事业应期",
        {},
    )

    assert calls == 2
    assert result["dynamic_repair"]["target_start"] == current_start.isoformat()
    assert result["dynamic_repair"]["target_end"] == current_end.isoformat()


def _book_references() -> list[dict[str, Any]]:
    return InterpretationContract.assign_book_candidate_ids(
        [
            {
                "type": "book",
                "title": "滴天髓",
                "citation": "滴天髓·岁运章",
                "chunk_index": 8,
                "snippet": "岁运判断须结合原局与动态条件。",
            }
        ]
    )


class _FakeAnswerer:
    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def generate(self, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        self.calls.append(dict(kwargs))
        reply = self.replies[len(self.calls) - 1]
        if kwargs.get('chart_facts') and 'EVIDENCE_USAGE_JSON:' in reply:
            # Keep dynamic-repair tests focused while obeying the new real
            # quote/current-calculation/application contract.
            import json
            body, usage = reply.split('EVIDENCE_USAGE_JSON:', 1)
            data = json.loads(usage)
            for item in data['uses']:
                item.update(quote='岁运判断须结合原局与动态条件', chart_basis='岁运结合原局', application='岁运结合原局方可作条件判断，不代表必然发生')
            reply = body + 'EVIDENCE_USAGE_JSON: ' + json.dumps(data, ensure_ascii=False)
        return reply, {
            "used": "mock",
            "provider": "mock",
            "mode": kwargs.get("response_mode", "reading"),
        }


def _system_with_replies(replies: list[str]) -> DestinyStudioAgentSystem:
    system = object.__new__(DestinyStudioAgentSystem)
    system.answerer = _FakeAnswerer(replies)
    system.interpretation_contract = InterpretationContract()
    return system


def _generation_kwargs(refs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "question": "原始正式解盘提示",
        "references": refs,
        "response_mode": "reading",
    }


@pytest.mark.parametrize(
    "reply",
    [
        "当前没有覆盖逐日紫微。",
        "流月未覆盖。",
        "行运证据缺少。",
        "动态盘需要补排。",
        "因此无法锁定窄窗口。",
    ],
)
def test_post_answer_trigger_requires_explicit_missing_dynamic_combination(reply: str) -> None:
    assert DestinyStudioAgentSystem._model_requests_dynamic_repair(reply) is True


def test_post_answer_trigger_ignores_negated_or_cross_statement_combinations() -> None:
    assert DestinyStudioAgentSystem._model_requests_dynamic_repair("并非没有覆盖流日。") is False
    assert (
        DestinyStudioAgentSystem._model_requests_dynamic_repair(
            "动态盘覆盖完整。没有覆盖的是静态问卷字段。"
        )
        is False
    )


def test_user_question_target_has_priority_over_model_statement_target() -> None:
    repair_question, target_source = DestinyStudioAgentSystem._post_answer_repair_question(
        "请正式解盘2026年9月8日至10日的事业应期",
        "当前未覆盖2026年10月1日至3日的流日。",
    )

    assert target_source == "question"
    assert "2026年9月8日至10日" in repair_question
    assert "2026年10月1日" not in repair_question


def test_post_answer_phrase_rebuilds_once_using_user_target_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refs = _book_references()
    system = _system_with_replies(
        [
            "当前没有覆盖2026年9月8日至10日的逐日紫微，因此无法锁定窄窗口。",
            (
                "动态盘未覆盖流日。修复后判断只能作条件性窗口。\n"
                'EVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"修复后判断只能作条件性窗口。"}]}'
            ),
        ]
    )
    repaired = _snapshot(
        start="2026-09-08",
        end="2026-09-10",
        scan_mode="daily",
        expected_samples=3,
    )
    build_calls: list[str] = []

    def fake_build(question: str, profile: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        build_calls.append(question)
        assert kwargs["_auto_repair_allowed"] is False
        return deepcopy(repaired)

    monkeypatch.setattr(orchestrator_module, "build_divination_snapshot", fake_build)

    result = system._generate_with_dynamic_repair(
        user_question="请正式解盘2026年9月8日至10日这段关系何时推进",
        profile={},
        divination_block=None,
        formal_reading=True,
        generation_kwargs=_generation_kwargs(refs),
        references=refs,
        response_mode="reading",
        fact_only=False,
    )

    assert len(build_calls) == 1
    assert "2026年9月8日至10日" in build_calls[0]
    assert len(system.answerer.calls) == 2
    assert '"dynamic_coverage_complete": true' in system.answerer.calls[1]["question"]
    assert result["dynamic_repair"]["target_source"] == "question"
    assert result["book_evidence"]["passed"] is True
    assert DestinyStudioAgentSystem._model_requests_dynamic_repair(result["reply"]) is False


def test_successful_post_answer_repair_suppresses_failure_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refs = _book_references()
    system = _system_with_replies(
        [
            "当前缺少流月动态盘，无法锁定窄窗口。",
            (
                "修复后可给出条件性判断。\n"
                'EVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"修复后可给出条件性判断。"}]}'
            ),
        ]
    )
    complete = _snapshot(
        start="2026-09-01",
        end="2026-09-30",
        scan_mode="daily",
        expected_samples=30,
    )
    monkeypatch.setattr(
        orchestrator_module,
        "build_divination_snapshot",
        lambda *args, **kwargs: deepcopy(complete),
    )

    result = system._generate_with_dynamic_repair(
        user_question="请正式解盘2026年9月的事业应期",
        profile={},
        divination_block=deepcopy(complete),
        formal_reading=True,
        generation_kwargs=_generation_kwargs(refs),
        references=refs,
        response_mode="reading",
        fact_only=False,
    )
    final_reply = system._finalize_dynamic_repair_reply(
        InterpretationContract.strip_evidence_usage(result["reply"]),
        result["dynamic_repair"],
    )

    # Already complete input is not re-plotted just because prose says missing.
    assert len(system.answerer.calls) == 1
    assert not result["dynamic_repair"].get("attempted")
    assert "排盘失败信息" not in final_reply


def test_failed_post_answer_repair_appends_safe_block_and_support_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refs = _book_references()
    system = _system_with_replies(
        [
            "当前未覆盖流日，无法锁定窄窗口。",
            (
                "请用户输入或重建盘面。只能暂时保持保守判断。\n"
                'EVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"只能暂时保持保守判断。"}]}'
            ),
        ]
    )
    failed = _snapshot(
        start="2026-09-08",
        end="2026-09-10",
        scan_mode="daily",
        expected_samples=3,
        actual_samples=1,
        ziwei_complete=False,
        ziwei_missing=["流日", "全部目标日期快照"],
        ziwei_errors=[{"date": "2026-09-09", "error": "E_ZW_TIMEOUT: request timed out"}],
    )
    failed["coverage"]["astrology"]["sample_count"] = 3
    monkeypatch.setattr(
        orchestrator_module,
        "build_divination_snapshot",
        lambda *args, **kwargs: deepcopy(failed),
    )

    result = system._generate_with_dynamic_repair(
        user_question="请正式解盘2026年9月8日至10日的事业应期",
        profile={},
        divination_block=None,
        formal_reading=True,
        generation_kwargs=_generation_kwargs(refs),
        references=refs,
        response_mode="reading",
        fact_only=False,
    )
    stripped = InterpretationContract.strip_evidence_usage(result["reply"])
    final_reply = system._finalize_dynamic_repair_reply(stripped, result["dynamic_repair"])

    assert len(system.answerer.calls) == 2
    assert result["dynamic_repair"]["attempt_count"] == 1
    assert result["dynamic_repair"]["succeeded"] is False
    assert result["dynamic_repair"]["failure_block"] in final_reply
    assert "排盘失败信息" in final_reply
    assert "输入" not in final_reply
    assert "重建盘面" not in final_reply

    response = DestinyStudioAgentSystem._formal_evidence_failure_response(
        question="正式解盘",
        used_query="正式解盘",
        ocr=None,
        chart=None,
        verification=None,
        divination=failed,
        llm={"used": "mock", "provider": "mock", "mode": "reading"},
        book_evidence={"required": True, "passed": False, "status": "formal_generation_unverified"},
        support={},
        dynamic_repair=result["dynamic_repair"],
    )
    assert response.support["dynamic_repair"]["failure_block"] in response.reply


def test_failure_diagnostics_sanitize_secrets_paths_tracebacks_and_truncate() -> None:
    unsafe_error = (
        "Traceback (most recent call last):\n"
        '  File "X:\\private\\agent\\secret.py", line 9, in call\n'
        "RuntimeError: token=SUPERSECRET api_key=ALSOSECRET "
        + ("very-long-message-" * 30)
    )
    failed = _snapshot(
        start="2026-09-08",
        end="2026-09-10",
        scan_mode="daily",
        expected_samples=3,
        actual_samples=1,
        ziwei_complete=False,
        ziwei_missing=["流日", "全部目标日期快照"],
        ziwei_errors=[{"date": "2026-09-09", "error": unsafe_error}],
    )
    failed["coverage"]["astrology"]["sample_count"] = 3

    metadata = dynamic_repair_failure_metadata(
        "请看2026年9月8日至10日的事业应期",
        failed,
        stage="post_answer",
        target_source="question",
    )

    assert metadata["taibu"] == {
        "package": TAIBU_MCP_PACKAGE,
        "version": TAIBU_MCP_VERSION,
    }
    assert metadata["failed_systems"] == ["Ziwei"]
    assert len(metadata["sample_errors"]) <= 3
    message = metadata["sample_errors"][0]["message"]
    assert len(message) <= 180
    assert "Traceback" not in message
    assert "X:\\private" not in message
    assert "SUPERSECRET" not in message
    assert "ALSOSECRET" not in message
    assert "[redacted]" in message

    prompt_snapshot = deepcopy(failed)
    prompt_snapshot["warnings"] = [unsafe_error]
    prompt_text = format_snapshot_for_prompt(prompt_snapshot)
    assert "Traceback" not in prompt_text
    assert "X:\\private" not in prompt_text
    assert "SUPERSECRET" not in prompt_text
    assert "ALSOSECRET" not in prompt_text


def test_regenerated_answer_still_must_map_a_valid_book_passage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refs = _book_references()
    system = _system_with_replies(
        [
            (
                "当前没有覆盖流日，无法锁定窄窗口。\n"
                'EVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"当前没有覆盖流日，无法锁定窄窗口。"}]}'
            ),
            "修复后给出正式判断，但第二次生成没有后端书证映射。",
            "书证关联自动修复后仍没有有效映射，不能发布。",
            "第二次书证自动修复后仍没有有效映射，不能发布。",
        ]
    )
    complete = _snapshot(
        start="2026-09-08",
        end="2026-09-10",
        scan_mode="daily",
        expected_samples=3,
    )
    monkeypatch.setattr(
        orchestrator_module,
        "build_divination_snapshot",
        lambda *args, **kwargs: deepcopy(complete),
    )

    result = system._generate_with_dynamic_repair(
        user_question="请正式解盘2026年9月8日至10日的事业应期",
        profile={},
        divination_block=None,
        formal_reading=True,
        generation_kwargs=_generation_kwargs(refs),
        references=refs,
        response_mode="reading",
        fact_only=False,
    )

    assert len(system.answerer.calls) == 4
    assert result["book_evidence"]["passed"] is False
    assert result["book_evidence"]["status"] == "formal_generation_unverified"
    assert result["book_evidence"]["used_evidence_ids"] == []
    assert result['book_evidence']['repair']['attempt_count'] == 2
