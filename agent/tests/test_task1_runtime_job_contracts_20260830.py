from __future__ import annotations

from dataclasses import dataclass

import pytest

from fortune_agents.job_queue import (
    CancellationToken,
    ChatJobRecord,
    ChatJobRequest,
    InvalidChatJobRequest,
)


@dataclass(frozen=True)
class ExampleStageEvent:
    stage: str
    started_at: str
    finished_at: str | None
    duration_ms: int | None
    status: str
    warning_code: str | None = None


def test_task1_chat_request_normalizes_only_allowlisted_fields_and_aliases() -> None:
    seen: dict[str, str] = {}

    def normalizer(name: str):
        def normalize(value: object) -> str:
            seen[name] = str(value)
            return f"normalized-{name}"

        return normalize

    request = ChatJobRequest.from_body(
        {
            "question": "  private question  ",
            "sessionId": " browser-session ",
            "topK": 999,
            "responseStrength": " daily ",
            "modelChoice": "model-input",
            "reasoningEffort": "effort-input",
            "composerMode": "composer-input",
            "forceMode": "force-input",
            "breakthroughMode": "breakthrough-input",
            "user_id": "attacker-selected-account",
            "path": "C:/private",
            "environment": {"SECRET": "value"},
        },
        lambda value: str(value).strip().lower(),
        normalize_model_choice=normalizer("model"),
        normalize_reasoning_effort=normalizer("effort"),
        normalize_composer_mode=normalizer("composer"),
        normalize_force_mode=normalizer("force"),
        normalize_breakthrough_mode=normalizer("breakthrough"),
    )

    assert request == ChatJobRequest(
        message="private question",
        session_id="browser-session",
        top_k=12,
        response_strength="daily",
        model_choice="normalized-model",
        reasoning_effort="normalized-effort",
        composer_mode="normalized-composer",
        force_mode="normalized-force",
        breakthrough_mode="normalized-breakthrough",
    )
    assert set(request.to_private_dict()) == {
        "message",
        "session_id",
        "top_k",
        "response_strength",
        "model_choice",
        "reasoning_effort",
        "composer_mode",
        "force_mode",
        "breakthrough_mode",
    }
    assert seen == {
        "model": "model-input",
        "effort": "effort-input",
        "composer": "composer-input",
        "force": "force-input",
        "breakthrough": "breakthrough-input",
    }


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"message": "   ", "session_id": "s"}, "message_required"),
        ({"message": "x", "session_id": ""}, "session_required"),
        ({"message": "x" * (64 * 1024 + 1), "session_id": "s"}, "message_too_large"),
        ({"message": 123, "session_id": "s"}, "message_invalid"),
    ],
)
def test_task1_chat_request_rejects_invalid_or_oversized_messages(body, code) -> None:
    with pytest.raises(InvalidChatJobRequest) as captured:
        ChatJobRequest.from_body(body, lambda value: str(value).strip())
    assert captured.value.code == code


def test_task1_chat_record_public_serializer_excludes_account_and_private_payloads() -> None:
    event = ExampleStageEvent(
        stage="accepted",
        started_at="2026-08-30T00:00:00Z",
        finished_at="2026-08-30T00:00:00Z",
        duration_ms=0,
        status="completed",
    )
    record = ChatJobRecord(
        job_id="job-1",
        user_id="001",
        session_id="session-a",
        status="completed",
        stage="completed",
        accepted_at="2026-08-30T00:00:00Z",
        started_at="2026-08-30T00:00:01Z",
        finished_at="2026-08-30T00:00:02Z",
        heartbeat_at="2026-08-30T00:00:02Z",
        cancel_requested=False,
        warning_code=None,
        error_code=None,
        public_error=None,
        http_status=200,
        retryable=False,
        result_available=True,
        stage_events=(event,),
    )

    public = record.to_public_dict()
    serialized = repr(public)

    assert public["job_id"] == "job-1"
    assert public["stage_events"] == [
        {
            "stage": "accepted",
            "started_at": "2026-08-30T00:00:00Z",
            "finished_at": "2026-08-30T00:00:00Z",
            "duration_ms": 0,
            "status": "completed",
            "warning_code": None,
        }
    ]
    assert "user_id" not in public
    assert "owner_id" not in public
    assert "request_json" not in public
    assert "result_json" not in public
    assert "PRIVATE QUESTION" not in serialized
    assert "PRIVATE REPLY" not in serialized


def test_task1_cancellation_token_combines_local_event_and_persistent_flag() -> None:
    persisted = {"cancelled": False}
    token = CancellationToken(lambda: persisted["cancelled"])

    assert token.is_cancelled() is False
    persisted["cancelled"] = True
    assert token() is True

    persisted["cancelled"] = False
    token.cancel()
    token.cancel()
    assert token.is_cancelled() is True
