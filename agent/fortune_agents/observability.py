from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import importlib.util
import json
import os
from typing import Any


class LangfuseTraceAdapter:
    """Optional Langfuse tracing with JSONL fallback for offline debugging."""

    def __init__(self, memory_dir: Path) -> None:
        self.memory_dir = Path(memory_dir)
        self.enabled = os.getenv("DESTINY_LANGFUSE_ENABLED", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "y",
            "on",
        }
        self.package_available = importlib.util.find_spec("langfuse") is not None
        self.log_path = Path(
            os.getenv(
                "DESTINY_TRACE_LOG",
                str(self.memory_dir / "traces" / "ask_traces.jsonl"),
            )
        )
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._error = ""

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def health(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "package_available": self.package_available,
            "used": self.enabled and self.package_available,
            "local_trace_log": str(self.log_path),
            "last_error": self._error,
        }

    @staticmethod
    def _clip(value: Any, limit: int = 2400) -> Any:
        if isinstance(value, str):
            return value if len(value) <= limit else value[:limit].rstrip() + "..."
        if isinstance(value, list):
            return [LangfuseTraceAdapter._clip(x, limit) for x in value[:20]]
        if isinstance(value, dict):
            return {str(k): LangfuseTraceAdapter._clip(v, limit) for k, v in list(value.items())[:40]}
        return value

    def trace_ask(
        self,
        *,
        question: str,
        response_mode: str,
        references: list[dict[str, Any]],
        user_context: dict[str, Any],
        llm_meta: dict[str, Any],
        quality_eval: dict[str, Any] | None,
        extraction_meta: dict[str, Any] | None,
        graphiti_meta: dict[str, Any] | None,
        reply: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "ts": self._now(),
            "name": "destiny.ask",
            "question": self._clip(question, 1400),
            "response_mode": response_mode,
            "references": self._clip(references, 900),
            "user_context": self._clip(user_context, 1400),
            "llm": llm_meta,
            "quality_eval": quality_eval,
            "extraction": extraction_meta,
            "graphiti": graphiti_meta,
            "reply_preview": self._clip(reply, 1800),
            "metadata": metadata or {},
        }
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False))
            handle.write("\n")

        if not self.enabled:
            return {"ok": True, "used": "local-jsonl", "langfuse_enabled": False}
        if not self.package_available:
            return {
                "ok": True,
                "used": "local-jsonl",
                "langfuse_enabled": True,
                "error": "langfuse package unavailable",
            }

        try:
            from langfuse import Langfuse  # type: ignore

            client = Langfuse()
            trace = client.trace(
                name="destiny.ask",
                input={"question": question, "response_mode": response_mode},
                output={"reply_preview": str(reply or "")[:1800]},
                metadata=payload,
            )
            try:
                client.flush()
            except Exception:
                pass
            return {"ok": True, "used": "langfuse", "trace_id": getattr(trace, "id", "")}
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            return {"ok": True, "used": "local-jsonl", "error": self._error}
