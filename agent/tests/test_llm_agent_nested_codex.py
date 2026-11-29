from __future__ import annotations

from pathlib import Path

import pytest

from fortune_agents.doctor import build_doctor_report, llm_nested_risk
from fortune_agents.llm_agent import LLMAnswerer


def _clear_codex_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [
        "CODEX_THREAD_ID",
        "CODEX_SESSION_ID",
        "CODEX_CONVERSATION_ID",
        "CODEX_RUN_ID",
        "CODEX_TASK_ID",
        "CODEX_ACTIVE",
        "CODEX_CLI_SESSION",
        "MINGLI_ALLOW_NESTED_CODEX",
        "DESTINY_ALLOW_NESTED_CODEX",
    ]:
        monkeypatch.delenv(name, raising=False)


def _answerer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> LLMAnswerer:
    monkeypatch.setenv("DESTINY_LLM_PROVIDER", "codex-local")
    monkeypatch.setenv("DESTINY_CODEX_WORKDIR", str(tmp_path))
    return LLMAnswerer()


def test_llm_health_reports_nested_codex_risk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _clear_codex_env(monkeypatch)
    monkeypatch.setenv("CODEX_THREAD_ID", "thread-123")
    answerer = _answerer(monkeypatch, tmp_path)

    health = answerer.health()

    assert health["codex_active_thread_detected"] is True
    assert health["codex_nested_allowed"] is False
    assert health["codex_nested_blocked"] is True
    assert health["codex_active_markers"] == ["CODEX_THREAD_ID"]


def test_generate_falls_back_without_launching_codex_when_nested_blocked(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _clear_codex_env(monkeypatch)
    monkeypatch.setenv("CODEX_THREAD_ID", "thread-123")
    answerer = _answerer(monkeypatch, tmp_path)

    def fail_if_called(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("nested codex guard did not stop _call_codex_local")

    monkeypatch.setattr(answerer, "_call_codex_local", fail_if_called)

    text, meta = answerer.generate("请简单回答当前状态", [])

    assert text
    assert meta["used"] == "fallback"
    assert meta["provider"] == "codex-local"
    assert meta["codex_nested_blocked"] is True
    assert "nested_codex_blocked" in meta["error"]
    assert answerer.last_error == meta["error"]


def test_nested_codex_can_be_explicitly_allowed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _clear_codex_env(monkeypatch)
    monkeypatch.setenv("CODEX_THREAD_ID", "thread-123")
    monkeypatch.setenv("MINGLI_ALLOW_NESTED_CODEX", "true")
    answerer = _answerer(monkeypatch, tmp_path)

    health = answerer.health()

    assert health["codex_active_thread_detected"] is True
    assert health["codex_nested_allowed"] is True
    assert health["codex_nested_blocked"] is False


def test_generate_uses_per_request_codex_model_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _clear_codex_env(monkeypatch)
    monkeypatch.setenv("DESTINY_CODEX_MODEL", "gpt-5.5")
    monkeypatch.setenv("DESTINY_CODEX_FALLBACK_MODEL", "gpt-5.5")
    answerer = _answerer(monkeypatch, tmp_path)
    called: dict[str, str] = {}

    def fake_codex_call(*args, **kwargs):  # type: ignore[no-untyped-def]
        called["model"] = str(kwargs.get("model") or "")
        return "ok"

    monkeypatch.setattr(answerer, "_call_codex_local", fake_codex_call)

    text, meta = answerer.generate("normal chat", [], model_override="deepseek-v4-pro")

    assert text == "ok"
    assert called["model"] == "deepseek-v4-pro"
    assert meta["used"] == "codex-local"
    assert meta["model"] == "deepseek-v4-pro"
    assert meta["model_override"] == "deepseek-v4-pro"
    assert meta["tried_models"] == ["deepseek-v4-pro"]


def test_doctor_helper_exposes_nested_risk_without_heavy_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_codex_env(monkeypatch)
    monkeypatch.setenv("DESTINY_LLM_PROVIDER", "codex")
    monkeypatch.setenv("CODEX_THREAD_ID", "thread-123")

    risk = llm_nested_risk()
    report = build_doctor_report()

    assert risk["nested_codex_blocked"] is True
    assert report["schema"] == "destiny_doctor/v1"
    assert report["checks"]["llm_nested_risk"]["codex_nested_blocked"] is True
    assert "neo4j" in report["checks"]
    assert "book_vectors" in report["checks"]
    assert "memory_vectors" in report["checks"]
