from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest


AGENT_ROOT = Path(__file__).resolve().parents[2] / "agent"
BRIDGE_ROOT = Path(__file__).resolve().parents[1]
for root in (str(AGENT_ROOT), str(BRIDGE_ROOT)):
    if root not in sys.path:
        sys.path.insert(0, root)

from chat_jobs import ChatJobStore, JobManager, JobNotFound, JobWaitTimeout
from fortune_agents.job_queue import ChatJobRequest
from fortune_agents.local_load_gate import LocalLoadGate


STAGES = (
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


class FakeStageTimer:
    def __init__(self) -> None:
        self._events: list[dict[str, object]] = []

    def advance(self, stage: str, warning_code: str | None = None) -> None:
        self._events.append(
            {
                "stage": stage,
                "started_at": "2026-08-30T00:00:00Z",
                "finished_at": "2026-08-30T00:00:00Z",
                "duration_ms": 0,
                "status": "completed",
                "warning_code": warning_code,
            }
        )

    def complete(self) -> None:
        self.advance("completed")

    def cancel(self) -> None:
        self._events.append(
            {
                "stage": self._events[-1]["stage"] if self._events else "accepted",
                "started_at": "2026-08-30T00:00:00Z",
                "finished_at": "2026-08-30T00:00:00Z",
                "duration_ms": 0,
                "status": "cancelled",
                "warning_code": "cancel_requested",
            }
        )

    def fail(self, warning_code: str | None = None) -> None:
        self._events.append(
            {
                "stage": self._events[-1]["stage"] if self._events else "accepted",
                "started_at": "2026-08-30T00:00:00Z",
                "finished_at": "2026-08-30T00:00:00Z",
                "duration_ms": 0,
                "status": "failed",
                "warning_code": warning_code,
            }
        )

    def snapshot(self):
        return tuple(self._events)


def _events() -> tuple[dict[str, object], ...]:
    return tuple(
        {
            "stage": stage,
            "started_at": "2026-08-30T00:00:00Z",
            "finished_at": "2026-08-30T00:00:00Z",
            "duration_ms": 0,
            "status": "completed",
            "warning_code": None,
        }
        for stage in STAGES
    )


def _db_path(root: Path, user_id: str) -> Path:
    return root / "users" / user_id / "runtime" / "chat_jobs.sqlite3"


def _store(root: Path, user_id: str) -> ChatJobStore:
    path = _db_path(root, user_id)
    return ChatJobStore(path, user_id=user_id, account_runtime_dir=path.parent)


def _manager(root: Path, runner, *, autostart: bool = True) -> JobManager:
    return JobManager(
        account_ids=("001", "002"),
        db_path_resolver=lambda user_id: _db_path(root, user_id),
        runner=runner,
        load_gate=LocalLoadGate(owner_id=f"manager-{id(root)}-{time.monotonic_ns()}"),
        timer_factory=FakeStageTimer,
        heartbeat_seconds=0.02,
        lease_seconds=0.15,
        autostart=autostart,
    )


def test_task1_metadata_table_omits_question_prompt_and_reply(tmp_path) -> None:
    store = _store(tmp_path, "001")
    request = ChatJobRequest(message="PRIVATE QUESTION 4f0a", session_id="s1")
    record = store.create(request)
    store.complete(record.job_id, {"reply": "PRIVATE REPLY 9e1b"}, _events())

    with sqlite3.connect(store.db_path) as connection:
        metadata_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(chat_jobs)")
        }
        metadata_bytes = json.dumps(
            connection.execute("SELECT * FROM chat_jobs").fetchall(), ensure_ascii=False
        )
        payload = connection.execute(
            "SELECT request_json, result_json FROM chat_job_payloads WHERE job_id = ?",
            (record.job_id,),
        ).fetchone()

    assert metadata_columns.isdisjoint(
        {"question", "message", "prompt", "reply", "request_json", "result_json"}
    )
    assert "PRIVATE QUESTION 4f0a" not in metadata_bytes
    assert "PRIVATE REPLY 9e1b" not in metadata_bytes
    assert "PRIVATE QUESTION 4f0a" in payload[0]
    assert "PRIVATE REPLY 9e1b" in payload[1]


def test_task1_result_persists_and_account_or_session_mismatch_is_not_found(tmp_path) -> None:
    first = _store(tmp_path, "001")
    record = first.create(ChatJobRequest(message="secret", session_id="alpha"))
    first.complete(record.job_id, {"reply": "saved"}, _events())
    first.close()

    reopened = _store(tmp_path, "001")
    other = _store(tmp_path, "002")
    assert reopened.get_public(record.job_id, "alpha")["result"] == {"reply": "saved"}
    with pytest.raises(JobNotFound):
        reopened.get_public(record.job_id, "beta")
    with pytest.raises(JobNotFound):
        other.get_public(record.job_id, "alpha")


def test_task1_store_rejects_database_path_outside_account_runtime(tmp_path) -> None:
    runtime = tmp_path / "users" / "001" / "runtime"
    with pytest.raises(ValueError, match="account runtime"):
        ChatJobStore(
            tmp_path / "outside" / "chat_jobs.sqlite3",
            user_id="001",
            account_runtime_dir=runtime,
        )


def test_task1_store_and_manager_submission_are_idempotent_per_account_session(tmp_path) -> None:
    store = _store(tmp_path, "001")
    first = store.create(
        ChatJobRequest(message="first private request", session_id="same"),
        idempotency_key="retry-key",
    )
    duplicate = store.create(
        ChatJobRequest(message="different retry body", session_id="same"),
        idempotency_key="retry-key",
    )
    assert duplicate.job_id == first.job_id
    assert store.load_request(first.job_id).message == "first private request"

    manager = _manager(tmp_path / "manager", lambda *_: {"reply": "unused"}, autostart=False)
    managed_first = manager.submit(
        "001", ChatJobRequest(message="one", session_id="s"), idempotency_key="key"
    )
    managed_duplicate = manager.submit(
        "001", ChatJobRequest(message="two", session_id="s"), idempotency_key="key"
    )
    assert managed_duplicate.job_id == managed_first.job_id
    manager.close()


def test_task1_submit_returns_immediately_and_only_one_runner_is_active(tmp_path) -> None:
    active = 0
    peak = 0
    lock = threading.Lock()

    def runner(user_id, request, stage, cancelled):
        del user_id
        assert cancelled() is False
        stage("model", None)
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.04)
        with lock:
            active -= 1
        return {"reply": request.message}

    manager = _manager(tmp_path, runner)
    before = time.perf_counter()
    jobs = [
        manager.submit("001", ChatJobRequest(message=str(index), session_id="s"))
        for index in range(3)
    ]
    elapsed = time.perf_counter() - before

    assert jobs[0].status == "accepted"
    assert elapsed < 0.5
    terminals = [manager.wait("001", job.job_id, "s", timeout=2) for job in jobs]
    assert [item.status for item in terminals] == ["completed", "completed", "completed"]
    assert peak == 1
    assert manager.get_public("001", jobs[0].job_id, "s")["result"] == {"reply": "0"}
    manager.close()


def test_task1_queued_and_running_cancellation_are_persistent_and_idempotent(tmp_path) -> None:
    calls: list[str] = []
    queued_manager = _manager(
        tmp_path / "queued",
        lambda user_id, request, stage, cancelled: calls.append(request.message)
        or {"reply": "must-not-run"},
        autostart=False,
    )
    queued = queued_manager.submit(
        "001", ChatJobRequest(message="queued", session_id="s")
    )
    first_cancel = queued_manager.cancel("001", queued.job_id, "s")
    second_cancel = queued_manager.cancel("001", queued.job_id, "s")
    queued_manager.start()
    terminal = queued_manager.wait("001", queued.job_id, "s", timeout=1)

    assert first_cancel.status == second_cancel.status == terminal.status == "cancelled"
    assert terminal.cancel_requested is True
    assert calls == []
    queued_manager.close()

    entered = threading.Event()

    def cancellable_runner(user_id, request, stage, cancelled):
        del user_id, request, stage
        entered.set()
        while not cancelled():
            time.sleep(0.005)
        return {"reply": "must not persist"}

    running_manager = _manager(tmp_path / "running", cancellable_runner)
    running = running_manager.submit(
        "001", ChatJobRequest(message="running", session_id="s")
    )
    assert entered.wait(1)
    requested = running_manager.cancel("001", running.job_id, "s")
    running_terminal = running_manager.wait("001", running.job_id, "s", timeout=2)

    assert requested.cancel_requested is True
    assert running_terminal.status == "cancelled"
    assert running_terminal.result_available is False
    assert "result" not in running_manager.get_public("001", running.job_id, "s")
    running_manager.close()


def test_task1_running_job_heartbeat_and_expired_restart_reconciliation(tmp_path) -> None:
    entered = threading.Event()
    release = threading.Event()

    def runner(user_id, request, stage, cancelled):
        del user_id, request, stage, cancelled
        entered.set()
        release.wait(1)
        return {"reply": "done"}

    manager = _manager(tmp_path / "heartbeat", runner)
    job = manager.submit("001", ChatJobRequest(message="heartbeat", session_id="s"))
    assert entered.wait(1)
    first = manager.get("001", job.job_id, "s")
    deadline = time.monotonic() + 1.0
    second = first
    while second.heartbeat_at <= first.heartbeat_at and time.monotonic() < deadline:
        time.sleep(0.01)
        second = manager.get("001", job.job_id, "s")
    assert second.heartbeat_at > first.heartbeat_at
    release.set()
    assert manager.wait("001", job.job_id, "s", timeout=2).status == "completed"
    manager.close()

    stale_root = tmp_path / "stale"
    stale_store = _store(stale_root, "001")
    stale = stale_store.create(ChatJobRequest(message="stale", session_id="s"))
    claimed = stale_store.claim_next("dead-owner", lease_seconds=0.01)
    assert claimed.job_id == stale.job_id
    time.sleep(0.03)

    restarted = _manager(stale_root, lambda *_: {"reply": "must-not-repeat"}, autostart=False)
    restarted.start()
    reconciled = restarted.wait("001", stale.job_id, "s", timeout=1)
    assert reconciled.status == "failed"
    assert reconciled.error_code == "service_restarted"
    assert reconciled.retryable is True
    restarted.close()


def test_task1_lookup_fails_closed_and_wait_timeout_contains_no_private_data(tmp_path) -> None:
    manager = _manager(tmp_path, lambda *_: {"reply": "unused"}, autostart=False)
    job = manager.submit("001", ChatJobRequest(message="PRIVATE", session_id="alpha"))

    with pytest.raises(JobNotFound):
        manager.get_public("002", job.job_id, "alpha")
    with pytest.raises(JobNotFound):
        manager.cancel("001", job.job_id, "wrong-session")
    with pytest.raises(JobWaitTimeout) as captured:
        manager.wait("001", job.job_id, "alpha", timeout=0.01)

    assert captured.value.job_id == job.job_id
    assert "PRIVATE" not in str(captured.value)
    manager.close()


def test_task1_runner_exception_is_sanitized_before_metadata_persistence(tmp_path) -> None:
    def runner(*args):
        del args
        raise RuntimeError("PRIVATE PROMPT AND LOCAL PATH private-sentinel-no-local-path")

    manager = _manager(tmp_path, runner)
    job = manager.submit("001", ChatJobRequest(message="PRIVATE QUESTION", session_id="s"))
    terminal = manager.wait("001", job.job_id, "s", timeout=2)
    public = manager.get_public("001", job.job_id, "s")

    assert terminal.status == "failed"
    assert terminal.error_code == "job_execution_failed"
    assert "PRIVATE" not in json.dumps(public, ensure_ascii=False)
    assert "private-sentinel-no-local-path" not in json.dumps(public, ensure_ascii=False)
    manager.close()
