from __future__ import annotations

import sys
import importlib.util
import time
from pathlib import Path


AGENT_ROOT = Path(__file__).resolve().parents[2] / "agent"
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from fortune_agents.local_load_gate import GateDecision
from warmup import WarmupManager


SERVER_PATH = Path(__file__).resolve().parents[1] / "server.py"


class FakeLease:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class PressureGate:
    healthy_samples_required = 0
    sample_interval_seconds = 0.0

    def try_acquire(self, *, kind: str, essential: bool):
        assert kind == "startup_warmup"
        assert essential is False
        return GateDecision(False, "deferred_resource_pressure", 60, 90.0, 1, 8)


class AllowedGate:
    healthy_samples_required = 0
    sample_interval_seconds = 0.0

    def __init__(self) -> None:
        self.lease = FakeLease()

    def try_acquire(self, *, kind: str, essential: bool):
        assert kind == "startup_warmup"
        assert essential is False
        return self.lease


class MaintenancePressureGate(PressureGate):
    def try_acquire(self, *, kind: str, essential: bool):
        assert kind == "daily_graph_maintenance"
        assert essential is False
        return GateDecision(False, "deferred_resource_pressure", 60, 90.0, 1, 8)


class SamplingGate(AllowedGate):
    healthy_samples_required = 3
    sample_interval_seconds = 0.0

    def __init__(self) -> None:
        super().__init__()
        self.samples = 0

    def record_sample(self) -> None:
        self.samples += 1


class DisabledProtectionGate(AllowedGate):
    protection_enabled = False
    healthy_samples_required = 3
    sample_interval_seconds = 10.0

    def record_sample(self) -> None:
        raise AssertionError("disabled load protection must not sample")


def test_continuous_warmup_defers_without_running_vector_docker_or_model_steps() -> None:
    calls: list[str] = []
    manager = WarmupManager(
        PressureGate(),
        steps=(
            ("schema", lambda: calls.append("schema") or {"ready": True}),
            ("vector_metadata", lambda: calls.append("vector") or {"ready": True}),
            ("model", lambda: calls.append("model") or {"ready": True}),
        ),
        sample_before_admission=False,
    )

    manager.start()
    assert manager.wait(1)
    snapshot = manager.snapshot().to_public_dict()

    assert snapshot["status"] == "deferred"
    assert snapshot["warning_code"] == "deferred_resource_pressure"
    assert snapshot["steps"] == []
    assert calls == []


def test_continuous_warmup_runs_allowlisted_nonbillable_steps_once() -> None:
    calls: list[str] = []
    gate = AllowedGate()
    manager = WarmupManager(
        gate,
        steps=(
            ("job_schema", lambda: calls.append("schema") or {"ready": True, "accounts": 2}),
            ("vector_metadata", lambda: calls.append("metadata") or {"available": True}),
        ),
        sample_before_admission=False,
    )

    manager.start()
    manager.start()
    assert manager.wait(1)
    snapshot = manager.snapshot().to_public_dict()

    assert snapshot["status"] == "ready"
    assert [step["name"] for step in snapshot["steps"]] == [
        "job_schema",
        "vector_metadata",
    ]
    assert calls == ["schema", "metadata"]
    assert gate.lease.closed is True


def test_continuous_warmup_primes_probe_then_collects_three_interval_samples() -> None:
    gate = SamplingGate()
    manager = WarmupManager(gate, steps=(), sample_before_admission=True)

    manager.start()
    assert manager.wait(1)

    assert gate.samples == 4
    assert manager.snapshot().status == "ready"


def test_continuous_warmup_skips_sampling_when_load_protection_is_disabled() -> None:
    manager = WarmupManager(
        DisabledProtectionGate(),
        steps=(("ready", lambda: {"ready": True}),),
        sample_before_admission=True,
    )

    manager.start()
    assert manager.wait(1)

    assert manager.snapshot().status == "ready"


def test_continuous_daily_maintenance_is_skipped_under_resource_pressure() -> None:
    spec = importlib.util.spec_from_file_location(
        f"mingli_warmup_pressure_{time.monotonic_ns()}", SERVER_PATH
    )
    server = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = server
    spec.loader.exec_module(server)
    backend = server.MingliBackend.__new__(server.MingliBackend)
    backend.local_load_gate = MaintenancePressureGate()
    calls: list[str] = []
    backend._run_daily_graph_maintenance_unchecked = lambda: calls.append("maintenance")

    result = backend.run_daily_graph_maintenance()

    assert result["skipped"] is True
    assert result["reason"] == "deferred_resource_pressure"
    assert calls == []
