from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from uuid import uuid4


SENSITIVE_KEYS = {
    "prompt",
    "reply",
    "answer",
    "question",
    "content",
    "message",
    "user_message",
    "assistant_reply",
}


@dataclass(frozen=True)
class AuditEvent:
    event_id: str
    occurred_at: str
    event_type: str
    severity: str
    account_id: str | None
    session_id: str | None
    action: str
    allowed: bool
    code: str
    payload: dict[str, object] = field(default_factory=dict)
    prev_hash: str | None = None
    event_hash: str | None = None

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "schema": "destiny_audit_event/v1",
            "event_id": self.event_id,
            "occurred_at": self.occurred_at,
            "event_type": self.event_type,
            "severity": self.severity,
            "account_id": self.account_id,
            "session_id": self.session_id,
            "action": self.action,
            "allowed": self.allowed,
            "code": self.code,
            "payload": self.payload,
            "prev_hash": self.prev_hash,
            "event_hash": self.event_hash,
        }
        return data

    def to_json_line(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


def redact_payload(payload: dict[str, object] | None) -> dict[str, object]:
    redacted: dict[str, object] = {}
    for key, value in (payload or {}).items():
        normalized = key.lower()
        if normalized in SENSITIVE_KEYS:
            text = str(value)
            redacted[key] = {
                "redacted": True,
                "length": len(text),
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
        elif isinstance(value, dict):
            redacted[key] = redact_payload(value)
        elif isinstance(value, (list, tuple)):
            redacted[key] = [
                redact_payload(item) if isinstance(item, dict) else item for item in value
            ]
        else:
            redacted[key] = value
    return redacted


def build_audit_event(
    *,
    event_type: str,
    severity: str,
    action: str,
    allowed: bool,
    code: str,
    account_id: str | None = None,
    session_id: str | None = None,
    payload: dict[str, object] | None = None,
    prev_hash: str | None = None,
    occurred_at: datetime | None = None,
) -> AuditEvent:
    timestamp = (occurred_at or datetime.now(timezone.utc)).isoformat()
    event_id = str(uuid4())
    redacted_payload = redact_payload(payload)
    base = {
        "schema": "destiny_audit_event/v1",
        "event_id": event_id,
        "occurred_at": timestamp,
        "event_type": event_type,
        "severity": severity,
        "account_id": account_id,
        "session_id": session_id,
        "action": action,
        "allowed": allowed,
        "code": code,
        "payload": redacted_payload,
        "prev_hash": prev_hash,
    }
    digest = hashlib.sha256(
        json.dumps(base, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return AuditEvent(
        event_id=event_id,
        occurred_at=timestamp,
        event_type=event_type,
        severity=severity,
        account_id=account_id,
        session_id=session_id,
        action=action,
        allowed=allowed,
        code=code,
        payload=redacted_payload,
        prev_hash=prev_hash,
        event_hash=digest,
    )


class AuditLogger:
    def __init__(self, log_path: str | Path | None = None, *, prev_hash: str | None = None) -> None:
        self.log_path = Path(log_path) if log_path else None
        self.prev_hash = prev_hash

    def record(
        self,
        *,
        event_type: str,
        severity: str,
        action: str,
        allowed: bool,
        code: str,
        account_id: str | None = None,
        session_id: str | None = None,
        payload: dict[str, object] | None = None,
    ) -> AuditEvent:
        event = build_audit_event(
            event_type=event_type,
            severity=severity,
            action=action,
            allowed=allowed,
            code=code,
            account_id=account_id,
            session_id=session_id,
            payload=payload,
            prev_hash=self.prev_hash,
        )
        self.prev_hash = event.event_hash
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(event.to_json_line() + "\n")
        return event
