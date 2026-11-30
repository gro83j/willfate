from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Literal

from fortune_agents.local_load_gate import GateDecision


WarmupStatus = Literal["idle", "running", "ready", "degraded", "failed", "deferred"]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _safe_details(value: Any) -> dict[str, object]:
    if not isinstance(value, dict):
        return {}
    details: dict[str, object] = {}
    for key, item in value.items():
        safe_key = str(key).strip()[:80]
        if not safe_key or isinstance(item, (dict, list, tuple, set)):
            continue
        if item is None or isinstance(item, (bool, int, float)):
            details[safe_key] = item
        elif isinstance(item, str):
            details[safe_key] = item[:160]
    return details


@dataclass(frozen=True)
class WarmupSnapshot:
    status: WarmupStatus
    started_at: str | None
    finished_at: str | None
    updated_at: str
    warning_code: str | None
    next_retry_at: str | None
    steps: tuple[dict[str, object], ...]

    def to_public_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "updated_at": self.updated_at,
            "warning_code": self.warning_code,
            "next_retry_at": self.next_retry_at,
            "steps": [dict(step) for step in self.steps],
        }


class WarmupManager:
    def __init__(
        self,
        load_gate,
        *,
        steps: Iterable[tuple[str, Callable[[], dict[str, object] | None]]],
        sample_before_admission: bool = True,
    ) -> None:
        self._load_gate = load_gate
        self._steps = tuple((str(name), callback) for name, callback in steps)
        self._sample_before_admission = sample_before_admission
        now = _now_iso()
        self._snapshot = WarmupSnapshot("idle", None, None, now, None, None, ())
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> WarmupSnapshot:
        with self._lock:
            return self._snapshot

    def _set_snapshot(self, snapshot: WarmupSnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(
                target=self._run,
                name="willfate-startup-warmup",
                daemon=True,
            )
            self._thread.start()

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    def _run(self) -> None:
        started_at = _now_iso()
        self._set_snapshot(WarmupSnapshot("running", started_at, None, started_at, None, None, ()))
        lease = None
        step_reports: list[dict[str, object]] = []
        degraded = False
        try:
            if self._sample_before_admission and getattr(
                self._load_gate, "protection_enabled", True
            ):
                count = max(1, int(getattr(self._load_gate, "healthy_samples_required", 3)))
                interval = max(0.0, float(getattr(self._load_gate, "sample_interval_seconds", 10.0)))
                prime_probe = getattr(self._load_gate, "prime_probe", None)
                if callable(prime_probe):
                    prime_probe()
                else:
                    self._load_gate.record_sample()
                for _ in range(count):
                    if self._stop.wait(interval):
                        return
                    self._load_gate.record_sample()
            admission = self._load_gate.try_acquire(kind="startup_warmup", essential=False)
            if isinstance(admission, GateDecision):
                finished_at = _now_iso()
                retry_at = (
                    datetime.now(timezone.utc)
                    + timedelta(seconds=max(0, admission.retry_after_seconds))
                ).isoformat(timespec="seconds").replace("+00:00", "Z")
                self._set_snapshot(
                    WarmupSnapshot(
                        "deferred",
                        started_at,
                        finished_at,
                        finished_at,
                        admission.code,
                        retry_at,
                        (),
                    )
                )
                return
            lease = admission
            for name, callback in self._steps:
                try:
                    details = _safe_details(callback() or {})
                    step_reports.append({"name": name, "status": "ready", **details})
                except Exception:
                    degraded = True
                    step_reports.append({"name": name, "status": "failed", "warning_code": "step_failed"})
            finished_at = _now_iso()
            self._set_snapshot(
                WarmupSnapshot(
                    "degraded" if degraded else "ready",
                    started_at,
                    finished_at,
                    finished_at,
                    "step_failed" if degraded else None,
                    None,
                    tuple(step_reports),
                )
            )
        except Exception:
            finished_at = _now_iso()
            self._set_snapshot(
                WarmupSnapshot(
                    "failed",
                    started_at,
                    finished_at,
                    finished_at,
                    "warmup_failed",
                    None,
                    tuple(step_reports),
                )
            )
        finally:
            if lease is not None:
                try:
                    lease.close()
                except Exception:
                    pass
            self._done.set()

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
