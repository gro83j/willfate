from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import threading
from typing import Any, Callable, Literal, Mapping, Sequence


class JobState(str, Enum):
    QUEUED = "queued"
    LEASED = "leased"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_STATES = {JobState.QUEUED, JobState.LEASED, JobState.RUNNING, JobState.WAITING}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class JobRecord:
    job_id: str
    user_id: str
    session_id: str
    worker_id: str | None
    lease_expires_at: datetime
    heartbeat_at: datetime
    state: JobState = JobState.QUEUED
    provider: str | None = None
    model: str | None = None
    created_at: datetime = field(default_factory=utc_now)

    def is_expired(self, now: datetime | None = None) -> bool:
        now = now or utc_now()
        return self.state in ACTIVE_STATES and self.lease_expires_at <= now

    def is_stuck(
        self,
        now: datetime | None = None,
        *,
        heartbeat_timeout: timedelta = timedelta(minutes=3),
    ) -> bool:
        now = now or utc_now()
        if self.state not in {JobState.LEASED, JobState.RUNNING, JobState.WAITING}:
            return False
        return self.heartbeat_at + heartbeat_timeout <= now

    def with_heartbeat(self, heartbeat_at: datetime | None = None) -> "JobRecord":
        return JobRecord(
            job_id=self.job_id,
            user_id=self.user_id,
            session_id=self.session_id,
            worker_id=self.worker_id,
            lease_expires_at=self.lease_expires_at,
            heartbeat_at=heartbeat_at or utc_now(),
            state=self.state,
            provider=self.provider,
            model=self.model,
            created_at=self.created_at,
        )


@dataclass(frozen=True)
class ProviderCooldown:
    provider: str
    until: datetime
    reason: str
    started_at: datetime = field(default_factory=utc_now)

    def is_active(self, now: datetime | None = None) -> bool:
        now = now or utc_now()
        return now < self.until


def should_cooldown_provider(
    *,
    consecutive_failures: int,
    last_failure_at: datetime,
    now: datetime | None = None,
    failure_threshold: int = 2,
    window: timedelta = timedelta(minutes=10),
) -> bool:
    now = now or utc_now()
    return consecutive_failures >= failure_threshold and last_failure_at + window >= now


ChatJobStatus = Literal["accepted", "running", "completed", "failed", "cancelled"]


class InvalidChatJobRequest(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _body_value(body: Mapping[str, Any], *names: str, default: Any = "") -> Any:
    for name in names:
        if name in body:
            return body[name]
    return default


def _normalized_text(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return value.strip()


@dataclass(frozen=True)
class ChatJobRequest:
    message: str
    session_id: str
    top_k: int = 8
    response_strength: str = "daily"
    model_choice: str = "auto"
    reasoning_effort: str = ""
    composer_mode: str = ""
    force_mode: str = ""
    breakthrough_mode: str = ""

    @classmethod
    def from_body(
        cls,
        body: Mapping[str, Any],
        normalize_session_id: Callable[[Any], str],
        *,
        normalize_response_strength: Callable[[Any], str] = _normalized_text,
        normalize_model_choice: Callable[[Any], str] = _normalized_text,
        normalize_reasoning_effort: Callable[[Any], str] = _normalized_text,
        normalize_composer_mode: Callable[[Any], str] = _normalized_text,
        normalize_force_mode: Callable[[Any], str] = _normalized_text,
        normalize_breakthrough_mode: Callable[[Any], str] = _normalized_text,
        max_message_bytes: int = 64 * 1024,
    ) -> "ChatJobRequest":
        if not isinstance(body, Mapping):
            raise InvalidChatJobRequest("body_invalid", "The request body must be an object.")

        raw_message = _body_value(body, "message", "question", default="")
        if not isinstance(raw_message, str):
            raise InvalidChatJobRequest("message_invalid", "Message must be text.")
        message = raw_message.strip()
        if not message:
            raise InvalidChatJobRequest("message_required", "Message is required.")
        if len(message.encode("utf-8")) > max_message_bytes:
            raise InvalidChatJobRequest("message_too_large", "Message is too large.")

        raw_session = _body_value(body, "session_id", "sessionId", default="")
        try:
            session_id = _normalized_text(normalize_session_id(raw_session))
        except Exception as exc:
            raise InvalidChatJobRequest("session_invalid", "Session is invalid.") from exc
        if not session_id:
            raise InvalidChatJobRequest("session_required", "Session is required.")

        raw_top_k = _body_value(body, "top_k", "topK", default=8)
        try:
            top_k = int(raw_top_k)
        except (TypeError, ValueError):
            top_k = 8
        top_k = min(12, max(2, top_k))

        return cls(
            message=message,
            session_id=session_id,
            top_k=top_k,
            response_strength=normalize_response_strength(
                _body_value(body, "response_strength", "responseStrength", default="daily")
            ),
            model_choice=normalize_model_choice(
                _body_value(body, "model_choice", "modelChoice", default="auto")
            ),
            reasoning_effort=normalize_reasoning_effort(
                _body_value(body, "reasoning_effort", "reasoningEffort", default="")
            ),
            composer_mode=normalize_composer_mode(
                _body_value(body, "composer_mode", "composerMode", default="")
            ),
            force_mode=normalize_force_mode(
                _body_value(body, "force_mode", "forceMode", default="")
            ),
            breakthrough_mode=normalize_breakthrough_mode(
                _body_value(body, "breakthrough_mode", "breakthroughMode", default="")
            ),
        )

    def to_private_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_private_dict(cls, value: Mapping[str, Any]) -> "ChatJobRequest":
        return cls(
            message=str(value["message"]),
            session_id=str(value["session_id"]),
            top_k=int(value.get("top_k", 8)),
            response_strength=str(value.get("response_strength", "daily")),
            model_choice=str(value.get("model_choice", "auto")),
            reasoning_effort=str(value.get("reasoning_effort", "")),
            composer_mode=str(value.get("composer_mode", "")),
            force_mode=str(value.get("force_mode", "")),
            breakthrough_mode=str(value.get("breakthrough_mode", "")),
        )


_PUBLIC_STAGE_FIELDS = (
    "stage",
    "started_at",
    "finished_at",
    "duration_ms",
    "status",
    "warning_code",
)


def _public_stage_event(event: Any) -> dict[str, Any]:
    if hasattr(event, "to_public_dict"):
        raw = event.to_public_dict()
    elif isinstance(event, Mapping):
        raw = event
    elif is_dataclass(event):
        raw = asdict(event)
    else:
        raw = {field_name: getattr(event, field_name, None) for field_name in _PUBLIC_STAGE_FIELDS}
    return {field_name: raw.get(field_name) for field_name in _PUBLIC_STAGE_FIELDS}


@dataclass(frozen=True)
class ChatJobRecord:
    job_id: str
    user_id: str
    session_id: str
    status: ChatJobStatus
    stage: str
    accepted_at: str
    started_at: str | None
    finished_at: str | None
    heartbeat_at: str | None
    cancel_requested: bool
    warning_code: str | None
    error_code: str | None
    public_error: str | None
    http_status: int | None
    retryable: bool
    result_available: bool
    stage_events: Sequence[Any]

    def to_public_dict(self) -> dict[str, Any]:
        public = {
            "job_id": self.job_id,
            "session_id": self.session_id,
            "status": self.status,
            "stage": self.stage,
            "accepted_at": self.accepted_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "heartbeat_at": self.heartbeat_at,
            "cancel_requested": self.cancel_requested,
            "warning_code": self.warning_code,
            "error_code": self.error_code,
            "public_error": self.public_error,
            "http_status": self.http_status,
            "retryable": self.retryable,
            "result_available": self.result_available,
            "stage_events": [_public_stage_event(event) for event in self.stage_events],
        }
        if self.status in {"failed", "cancelled"} and (self.error_code or self.public_error):
            public["error"] = {
                "code": self.error_code,
                "message": self.public_error,
                "http_status": self.http_status,
                "retryable": self.retryable,
            }
        return public


class CancellationToken:
    def __init__(self, persistent_check: Callable[[], bool] | None = None) -> None:
        self._event = threading.Event()
        self._persistent_check = persistent_check

    def cancel(self) -> None:
        self._event.set()

    def is_cancelled(self) -> bool:
        if self._event.is_set():
            return True
        if self._persistent_check is None:
            return False
        try:
            return bool(self._persistent_check())
        except Exception:
            return True

    def __call__(self) -> bool:
        return self.is_cancelled()
