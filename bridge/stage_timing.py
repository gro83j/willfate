from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Callable, Literal


STAGE_ORDER = (
    "accepted",
    "warmup_wait",
    "chart",
    "dynamic_charts",
    "retrieval_plan",
    "book_search",
    "memory_search",
    "model",
    "postprocess",
    "persist",
    "completed",
)

StageStatus = Literal["running", "completed", "skipped", "failed", "cancelled"]


@dataclass(frozen=True)
class StageEvent:
    stage: str
    started_at: str
    finished_at: str | None
    duration_ms: int | None
    status: StageStatus
    warning_code: str | None = None

    def to_public_dict(self) -> dict[str, object]:
        return asdict(self)


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class StageTimer:
    def __init__(
        self,
        *,
        monotonic_clock: Callable[[], float] = time.perf_counter,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._monotonic_clock = monotonic_clock
        self._wall_clock = wall_clock or (lambda: datetime.now(timezone.utc))
        self._events: list[StageEvent] = []
        self._current_stage: str | None = "accepted"
        self._current_started_at = _utc_iso(self._wall_clock())
        self._current_started_monotonic = self._monotonic_clock()
        self._terminal = False

    def _duration_ms(self) -> int:
        return max(
            0,
            int(round((self._monotonic_clock() - self._current_started_monotonic) * 1000)),
        )

    def _finish_current(
        self,
        status: StageStatus,
        warning_code: str | None = None,
    ) -> None:
        if self._current_stage is None:
            return
        self._events.append(
            StageEvent(
                stage=self._current_stage,
                started_at=self._current_started_at,
                finished_at=_utc_iso(self._wall_clock()),
                duration_ms=self._duration_ms(),
                status=status,
                warning_code=warning_code,
            )
        )
        self._current_stage = None

    def _append_skipped(self, stage: str) -> None:
        now = _utc_iso(self._wall_clock())
        self._events.append(
            StageEvent(
                stage=stage,
                started_at=now,
                finished_at=now,
                duration_ms=0,
                status="skipped",
                warning_code="not_applicable",
            )
        )

    def advance(self, stage: str, warning_code: str | None = None) -> None:
        if self._terminal:
            raise RuntimeError("stage timer is already terminal")
        if stage not in STAGE_ORDER:
            raise ValueError(f"unknown stage: {stage}")
        if self._current_stage == stage:
            return
        current_index = STAGE_ORDER.index(self._current_stage or self._events[-1].stage)
        target_index = STAGE_ORDER.index(stage)
        if target_index <= current_index:
            raise ValueError("stages must advance in standard order")
        self._finish_current("completed", warning_code)
        for skipped in STAGE_ORDER[current_index + 1 : target_index]:
            self._append_skipped(skipped)
        if stage == "completed":
            now = _utc_iso(self._wall_clock())
            self._events.append(StageEvent("completed", now, now, 0, "completed", None))
            self._terminal = True
            return
        self._current_stage = stage
        self._current_started_at = _utc_iso(self._wall_clock())
        self._current_started_monotonic = self._monotonic_clock()

    def complete(self) -> None:
        if self._terminal:
            return
        current_index = STAGE_ORDER.index(self._current_stage or self._events[-1].stage)
        self._finish_current("completed")
        for skipped in STAGE_ORDER[current_index + 1 : -1]:
            self._append_skipped(skipped)
        now = _utc_iso(self._wall_clock())
        self._events.append(StageEvent("completed", now, now, 0, "completed", None))
        self._terminal = True

    def cancel(self) -> None:
        if self._terminal:
            return
        self._finish_current("cancelled", "cancel_requested")
        self._terminal = True

    def fail(self, warning_code: str | None = None) -> None:
        if self._terminal:
            return
        self._finish_current("failed", warning_code or "stage_failed")
        self._terminal = True

    def snapshot(self) -> tuple[StageEvent, ...]:
        events = list(self._events)
        if self._current_stage is not None:
            events.append(
                StageEvent(
                    stage=self._current_stage,
                    started_at=self._current_started_at,
                    finished_at=None,
                    duration_ms=None,
                    status="running",
                    warning_code=None,
                )
            )
        return tuple(events)
