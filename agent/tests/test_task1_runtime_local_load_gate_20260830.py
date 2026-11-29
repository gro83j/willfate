from __future__ import annotations

import subprocess
import threading

from fortune_agents.local_load_gate import GIB, GateDecision, HeavyLease, LoadSample, LocalLoadGate


class FakeClock:
    def __init__(self, value: float = 0.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FakeProbe:
    def __init__(self, sample: LoadSample) -> None:
        self.sample_value = sample
        self.calls = 0

    def sample(self) -> LoadSample:
        self.calls += 1
        return self.sample_value


class RefreshingProbe:
    def __init__(self, clock: FakeClock, cpu: float = 10.0, available_gib: float = 16.0) -> None:
        self.clock = clock
        self.cpu = cpu
        self.available_gib = available_gib
        self.calls = 0

    def sample(self) -> LoadSample:
        self.calls += 1
        return _sample(self.clock, self.cpu, self.available_gib)


def _sample(clock: FakeClock, cpu: float, available_gib: float, *, window: float = 10.0) -> LoadSample:
    return LoadSample(clock(), cpu, int(available_gib * GIB), 32 * GIB, window)


def test_machine_load_protection_is_disabled_by_default() -> None:
    clock = FakeClock()
    probe = FakeProbe(_sample(clock, 99.0, 1))
    gate = LocalLoadGate(clock=clock, probe=probe)

    lease = gate.try_acquire(kind="warmup", essential=False)

    assert isinstance(lease, HeavyLease)
    assert probe.calls == 0
    lease.close()


def test_task1_nonessential_gate_requires_three_healthy_30_second_samples() -> None:
    clock = FakeClock()
    gate = LocalLoadGate(
        clock=clock,
        probe=RefreshingProbe(clock),
        protection_enabled=True,
    )

    gate.observe(_sample(clock, 20.0, 12))
    clock.advance(10)

    blocked = gate.try_acquire(kind="warmup", essential=False)
    assert isinstance(blocked, GateDecision)
    assert blocked.allowed is False
    assert blocked.code == "insufficient_healthy_samples"

    gate.observe(_sample(clock, 25.0, 12))
    clock.advance(10)
    lease = gate.try_acquire(kind="warmup", essential=False)
    assert isinstance(lease, HeavyLease)
    lease.close()


def test_task1_pressure_uses_aggregate_cpu_and_free_memory_then_cools_down() -> None:
    clock = FakeClock()
    gate = LocalLoadGate(
        clock=clock,
        probe=RefreshingProbe(clock),
        defer_seconds=60,
        protection_enabled=True,
    )

    gate.observe(_sample(clock, 80.0, 4))
    blocked = gate.try_acquire(kind="warmup", essential=False)
    assert blocked.code == "deferred_resource_pressure"
    assert blocked.retry_after_seconds >= 60
    assert blocked.required_memory_bytes == 8 * GIB

    for _ in range(3):
        clock.advance(10)
        gate.observe(_sample(clock, 10.0, 16))
    still_blocked = gate.try_acquire(kind="warmup", essential=False)
    assert still_blocked.code == "deferred_resource_pressure"

    for _ in range(3):
        clock.advance(10)
        gate.observe(_sample(clock, 10.0, 16))
    lease = gate.try_acquire(kind="warmup", essential=False)
    assert isinstance(lease, HeavyLease)
    lease.close()


def test_task1_one_process_wide_heavy_lane_never_shares_active_lease() -> None:
    first_gate = LocalLoadGate(owner_id="owner-one")
    second_gate = LocalLoadGate(owner_id="owner-two")

    first = first_gate.try_acquire(kind="chat_model", essential=True)
    duplicate = first_gate.try_acquire(kind="chat_model", essential=True)
    blocked = second_gate.try_acquire(kind="chat_model", essential=True)

    assert isinstance(first, HeavyLease)
    assert isinstance(duplicate, GateDecision)
    assert duplicate.code == "heavy_lane_busy"
    assert isinstance(blocked, GateDecision)
    assert blocked.code == "heavy_lane_busy"

    first.close()
    first.close()
    second = second_gate.try_acquire(kind="chat_model", essential=True)
    assert isinstance(second, HeavyLease)
    second.close()


def test_task1_gate_never_inspects_or_mutates_processes(monkeypatch) -> None:
    def forbidden(*args, **kwargs):
        del args, kwargs
        raise AssertionError("process inspection or mutation is forbidden")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    clock = FakeClock()
    probe = FakeProbe(_sample(clock, 99.0, 1))
    gate = LocalLoadGate(clock=clock, probe=probe)

    recorded = gate.record_sample()
    lease = gate.try_acquire(kind="chat_model", essential=True)

    assert recorded.cpu_percent == 99.0
    assert probe.calls == 1
    assert isinstance(lease, HeavyLease)
    lease.close()


def test_task1_process_wide_lane_rejects_parallel_threads() -> None:
    gate = LocalLoadGate(owner_id="thread-owner")
    held = threading.Event()
    release = threading.Event()
    outcome: list[object] = []

    def holder() -> None:
        lease = gate.try_acquire(kind="chat_model", essential=True)
        outcome.append(lease)
        held.set()
        release.wait(1)
        assert isinstance(lease, HeavyLease)
        lease.close()

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(1)
    blocked = LocalLoadGate(owner_id="other-thread").try_acquire(
        kind="chat_model", essential=True
    )
    release.set()
    thread.join(1)

    assert isinstance(outcome[0], HeavyLease)
    assert blocked.code == "heavy_lane_busy"
