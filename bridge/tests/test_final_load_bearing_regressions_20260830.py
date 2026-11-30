from __future__ import annotations

import inspect
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest


AGENT_ROOT = Path(__file__).resolve().parents[2] / "agent"
BRIDGE_ROOT = Path(__file__).resolve().parents[1]
for root in (str(AGENT_ROOT), str(BRIDGE_ROOT)):
    if root not in sys.path:
        sys.path.insert(0, root)

from chat_jobs import ChatJobStore, JobManager
from fortune_agents.interpretation_contract import InterpretationContract
from fortune_agents.job_queue import ChatJobRequest
from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.local_load_gate import GIB, GateDecision, HeavyLease, LoadSample, LocalLoadGate
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from server import MingliBackend
from stage_timing import StageTimer


class FakeClock:
    def __init__(self, value: float = 0.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class AggregateProbe:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.calls = 0

    def sample(self) -> LoadSample:
        self.calls += 1
        return LoadSample(self.clock(), 10.0, 16 * GIB, 32 * GIB, 10.0)


class NeverUsedGate:
    def try_acquire(self, *, kind: str, essential: bool):
        raise AssertionError((kind, essential))


class FakeCodexProcess:
    pid = 12345

    def __init__(self) -> None:
        self.killed = False
        self.returncode = None

    def poll(self):
        return 1 if self.killed else None

    def communicate(self, input=None, timeout=None):
        del input
        if self.killed:
            self.returncode = 1
            return "", "cancelled"
        raise subprocess.TimeoutExpired("codex", timeout)


def _candidate_refs() -> list[dict]:
    return InterpretationContract.assign_book_candidate_ids(
        [
            {
                "type": "book",
                "title": "Backend Book",
                "citation": "Backend Citation",
                "chunk_index": 3,
                "snippet": "A current non-empty passage supporting the claim.",
            }
        ]
    )


def test_final_gate_never_shares_an_active_lease_with_a_second_acquisition() -> None:
    gate = LocalLoadGate(owner_id="one-gate")
    first = gate.try_acquire(kind="chat_model", essential=True)
    second = gate.try_acquire(kind="maintenance", essential=True)

    assert isinstance(first, HeavyLease)
    assert isinstance(second, GateDecision)
    assert second.code == "heavy_lane_busy"
    first.close()
    replacement = gate.try_acquire(kind="maintenance", essential=True)
    assert isinstance(replacement, HeavyLease)
    replacement.close()


def test_final_nonessential_gate_refreshes_load_and_rejects_stale_samples() -> None:
    clock = FakeClock()
    probe = AggregateProbe(clock)
    gate = LocalLoadGate(
        owner_id="refresh-gate",
        clock=clock,
        probe=probe,
        max_sample_age_seconds=15,
        protection_enabled=True,  # This test simulates pressure; live default stays disabled.
    )
    for sampled_at in (0.0, 10.0, 20.0):
        clock.value = sampled_at
        gate.observe(LoadSample(sampled_at, 10.0, 16 * GIB, 32 * GIB, 10.0))
    clock.value = 100.0

    decision = gate.try_acquire(kind="startup_warmup", essential=False)
    if isinstance(decision, HeavyLease):
        decision.close()  # A failed assertion must not block later worker tests.

    assert probe.calls == 1
    assert isinstance(decision, GateDecision)
    assert decision.code == "stale_load_samples"


def test_final_cancellation_kills_codex_and_guards_persistence(monkeypatch) -> None:
    process = FakeCodexProcess()
    checks = {"count": 0}

    def cancelled() -> bool:
        checks["count"] += 1
        return checks["count"] >= 2

    monkeypatch.setattr(
        LLMAnswerer,
        "_kill_process_tree",
        staticmethod(lambda proc: setattr(proc, "killed", True)),
    )
    with pytest.raises(InterruptedError):
        LLMAnswerer._communicate_cancellable(
            process,
            input_text="prompt",
            timeout=2,
            cancel_check=cancelled,
        )

    writes: list[str] = []
    with pytest.raises(InterruptedError):
        DestinyStudioAgentSystem._guarded_write(
            lambda: True,
            lambda: writes.append("persisted"),
        )
    assert process.killed is True
    assert writes == []
    assert "cancel_check" in inspect.signature(MingliBackend.ask).parameters
    assert "cancel_check" in inspect.signature(DestinyStudioAgentSystem.ask).parameters
    assert "cancel_check" in inspect.signature(LLMAnswerer.generate).parameters


def test_final_startup_fails_even_unexpired_running_jobs_without_replay(tmp_path) -> None:
    path = tmp_path / "users" / "001" / "runtime" / "chat_jobs.sqlite3"
    store = ChatJobStore(path, user_id="001", account_runtime_dir=path.parent)
    created = store.create(ChatJobRequest(message="private", session_id="s"))
    claimed = store.claim_next("old-process", lease_seconds=3600)
    assert claimed.job_id == created.job_id
    calls: list[str] = []
    manager = JobManager(
        account_ids=("001",),
        db_path_resolver=lambda user_id: path,
        runner=lambda *args: calls.append("ran") or {"reply": "bad"},
        load_gate=NeverUsedGate(),
        timer_factory=StageTimer,
        autostart=False,
    )

    manager.start()
    terminal = manager.wait("001", created.job_id, "s", timeout=1)

    assert terminal.status == "failed"
    assert terminal.error_code == "service_restarted"
    assert terminal.retryable is True
    assert calls == []
    manager.close()


def test_final_formal_classifier_cannot_bypass_evidence_gate() -> None:
    refs = _candidate_refs()
    assert InterpretationContract.is_formal_reading("chat", "请做正式解读", fact_only=False)
    assert InterpretationContract.is_formal_reading("chat", "请做正式解盘", fact_only=False)
    assert InterpretationContract.is_formal_reading("chat", "请做综合解读", fact_only=False)

    evidence = InterpretationContract.validate_book_evidence(
        "没有结构化映射",
        "chat",
        refs,
        question="请做正式解读",
        fact_only=False,
    )
    assert evidence["required"] is True
    assert evidence["passed"] is False


def test_final_evidence_requires_structured_usage_and_backend_attribution() -> None:
    refs = _candidate_refs()
    bare = InterpretationContract.validate_book_evidence(
        "A claim grounded in the current passage. [B1]",
        "reading",
        refs,
        question="正式解盘",
    )
    structured_reply = (
        "A claim grounded in the current passage.\n"
        'EVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"A claim grounded in the current passage.","title":"Fabricated Title"}]}'
    )
    structured = InterpretationContract.validate_book_evidence(
        structured_reply,
        "reading",
        refs,
        question="正式解盘",
    )
    rendered = InterpretationContract.render_backend_attributions(
        InterpretationContract.strip_evidence_usage(structured_reply),
        structured,
    )

    assert bare["passed"] is False
    assert structured["passed"] is True
    assert structured["used_evidence_ids"] == ["B1"]
    assert "Backend Book" in rendered
    assert "Backend Citation" in rendered
    assert "Fabricated Title" not in rendered


def test_final_isolated_account_retrieval_uses_books_without_shared_memory() -> None:
    system = DestinyStudioAgentSystem.__new__(DestinyStudioAgentSystem)
    calls = Counter()

    class BookClient:
        def search(self, query, top_k):
            calls["book"] += 1
            return [
                {
                    "book": {"title": "Shared Book", "source_path": ""},
                    "passage": {"text": "shared passage", "chunk_index": 1},
                    "evidence": {"score": 1.0, "citation": "Shared Citation"},
                }
            ]

    class Retriever:
        def hybrid_search(self, *args, **kwargs):
            calls["memory"] += 1
            raise AssertionError("shared memory retrieval forbidden")

    system.book_vector_client = BookClient()
    system.retriever = Retriever()
    refs = system._retrieve_references_for_request(
        "query",
        effective_top_k=4,
        min_book_hits=1,
        isolated_account=True,
    )

    assert calls == Counter({"book": 1})
    assert len(refs) == 1
    assert refs[0]["type"] == "book"


def test_final_fact_only_requires_explicit_chart_facts_intent() -> None:
    assert DestinyStudioAgentSystem._is_fact_only_request("只看事业，不判断感情") is False
    assert DestinyStudioAgentSystem._is_fact_only_request("只列四柱和排盘事实，不做解读") is True
    assert DestinyStudioAgentSystem._is_fact_only_request("仅显示命盘字段，不分析") is True


def test_final_stage_hook_contract_covers_real_pipeline_boundaries() -> None:
    expected = [
        "chart",
        "dynamic_charts",
        "retrieval_plan",
        "book_search",
        "memory_search",
        "model",
        "postprocess",
        "persist",
    ]
    seen: list[str] = []
    for stage in expected:
        DestinyStudioAgentSystem._emit_stage(
            lambda name, warning: seen.append(name),
            stage,
            cancel_check=lambda: False,
        )

    assert seen == expected
    assert "stage_callback" in inspect.signature(DestinyStudioAgentSystem.ask).parameters
    assert "stage_callback" in inspect.signature(MingliBackend.ask).parameters
