from __future__ import annotations

from datetime import datetime, timedelta, timezone

from stage_timing import STAGE_ORDER, StageTimer


class FakeMonotonic:
    def __init__(self) -> None:
        self.value = 10.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class BackwardWallClock:
    def __init__(self) -> None:
        self.value = datetime(2026, 8, 30, 8, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        current = self.value
        self.value -= timedelta(seconds=5)
        return current


def test_continuous_stage_timer_uses_monotonic_time_and_fills_standard_order() -> None:
    monotonic = FakeMonotonic()
    timer = StageTimer(monotonic_clock=monotonic, wall_clock=BackwardWallClock())

    monotonic.advance(0.125)
    timer.advance("chart")
    monotonic.advance(0.250)
    timer.complete()

    events = timer.snapshot()
    assert tuple(event.stage for event in events) == STAGE_ORDER
    assert events[0].stage == "accepted"
    assert events[0].duration_ms == 125
    assert events[1].status == "skipped"
    assert events[1].warning_code == "not_applicable"
    assert events[2].duration_ms == 250
    assert all((event.duration_ms or 0) >= 0 for event in events)
    assert events[-1].stage == "completed"
    assert events[-1].status == "completed"
    assert events[-1].duration_ms == 0


def test_continuous_stage_timer_marks_active_stage_cancelled() -> None:
    monotonic = FakeMonotonic()
    timer = StageTimer(monotonic_clock=monotonic, wall_clock=BackwardWallClock())
    timer.advance("model")
    monotonic.advance(0.05)

    timer.cancel()

    events = timer.snapshot()
    model = next(event for event in events if event.stage == "model")
    assert model.status == "cancelled"
    assert model.duration_ms == 50
    assert not any(event.stage == "completed" for event in events)
