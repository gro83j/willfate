from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import importlib.util
import json
import os
from typing import Any


class GraphitiTemporalAdapter:
    """Optional temporal graph bridge with a durable local fallback log."""

    PRIMARY_SUBJECT_ID = "user:primary"

    def __init__(self, memory_dir: Path) -> None:
        self.memory_dir = Path(memory_dir)
        self.enabled = os.getenv("DESTINY_GRAPHITI_ENABLED", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "y",
            "on",
        }
        self.local_log_path = Path(
            os.getenv(
                "DESTINY_GRAPHITI_LOCAL_LOG",
                str(self.memory_dir / "graphiti" / "temporal_events.jsonl"),
            )
        )
        self.local_log_path.parent.mkdir(parents=True, exist_ok=True)
        self._available = importlib.util.find_spec("graphiti_core") is not None
        self._error = ""

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @property
    def available(self) -> bool:
        return self._available

    def health(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "package_available": self.available,
            "used": self.enabled and self.available,
            "local_fallback_log": str(self.local_log_path),
            "last_error": self._error,
            "note": "Graphiti server/client wiring is intentionally optional; local temporal events are always logged.",
        }

    @staticmethod
    def _clip(text: str, limit: int = 1200) -> str:
        value = str(text or "").strip().replace("\r\n", "\n")
        return value if len(value) <= limit else value[:limit].rstrip() + "..."

    @staticmethod
    def _normalize_subject_id(subject_id: str | None) -> str:
        return str(subject_id or "").strip()

    @classmethod
    def _event_visible_to_subject(cls, payload: dict[str, Any], subject_id: str | None) -> bool:
        requested_subject_id = cls._normalize_subject_id(subject_id)
        event_subject_id = cls._normalize_subject_id(payload.get("subject_id"))
        if event_subject_id:
            return event_subject_id == requested_subject_id
        return requested_subject_id in {"", cls.PRIMARY_SUBJECT_ID}

    def log_event(
        self,
        *,
        event_type: str,
        question: str = "",
        reply: str = "",
        subject_id: str | None = None,
        extracted_memory_ids: list[int] | None = None,
        user_context: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "ts": self._now(),
            "event_type": event_type,
            "question": self._clip(question),
            "reply": self._clip(reply),
            "extracted_memory_ids": extracted_memory_ids or [],
            "user_context": user_context or {},
            "metadata": metadata or {},
        }
        normalized_subject_id = self._normalize_subject_id(subject_id)
        if normalized_subject_id:
            payload["subject_id"] = normalized_subject_id
        try:
            with self.local_log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False))
                handle.write("\n")
        except Exception as exc:
            self._error = f"local_log_failed: {type(exc).__name__}: {exc}"
            return {"ok": False, "used": "local-fallback", "error": self._error}

        if not self.enabled:
            return {"ok": True, "used": "local-fallback", "graphiti_enabled": False}
        if not self.available:
            return {
                "ok": True,
                "used": "local-fallback",
                "graphiti_enabled": True,
                "error": "graphiti-core package unavailable",
            }

        # A real Graphiti client requires Neo4j/FalkorDB/LLM configuration. Until those
        # are explicitly provided, the local temporal event log is the safe integration
        # contract and can be replayed into Graphiti later.
        return {
            "ok": True,
            "used": "local-fallback",
            "graphiti_enabled": True,
            "package_available": True,
            "note": "graphiti-core detected; configure graph backend before live ingestion.",
        }

    def recent_context(self, query: str = "", limit: int = 8, subject_id: str | None = None) -> list[str]:
        if not self.local_log_path.exists():
            return []
        try:
            lines = self.local_log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return []
        tokens = [t for t in str(query or "").split() if len(t) >= 2]
        items: list[str] = []
        for line in reversed(lines[-200:]):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not self._event_visible_to_subject(payload, subject_id):
                continue
            text = " ".join(
                [
                    str(payload.get("event_type", "")),
                    str(payload.get("question", "")),
                    str(payload.get("reply", ""))[:360],
                ]
            )
            if tokens and not any(tok in text for tok in tokens):
                continue
            summary = str(payload.get("question") or payload.get("event_type") or "").strip()
            if summary:
                items.append(self._clip(summary, 240))
            if len(items) >= limit:
                break
        return items
