from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
from pathlib import Path
from urllib import error, request


SERVER_PATH = Path(__file__).resolve().parents[1] / "server.py"


def _load_server(monkeypatch):
    monkeypatch.delenv("MINGLI_PUBLIC_MODE", raising=False)
    monkeypatch.delenv("MINGLI_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("MINGLI_PRIMARY_USER_PASSWORD", raising=False)
    spec = importlib.util.spec_from_file_location(
        f"mingli_continuous_jobs_{time.monotonic_ns()}", SERVER_PATH
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _configure_temp_data(server, tmp_path) -> None:
    server.DATA_ROOT = tmp_path / "data"
    server.JOURNAL_PATH = server.DATA_ROOT / "journal.json"
    server.MIGRATED_JOURNAL_BACKUP_PATH = server.DATA_ROOT / "journal.backup.json"
    server.AUTH_ROOT = server.DATA_ROOT / "auth"
    server.USERS_PATH = server.AUTH_ROOT / "users.json"
    server.INITIAL_PASSWORDS_PATH = server.AUTH_ROOT / "initial-passwords.local.json"


def _post(url, payload=None, headers=None):
    raw = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    req = request.Request(
        url,
        data=raw,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    with request.urlopen(req, timeout=5) as response:
        return response.status, response.headers, json.loads(response.read().decode("utf-8"))


def _get(url, headers=None):
    req = request.Request(url, headers=headers or {}, method="GET")
    with request.urlopen(req, timeout=5) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _start(server, tmp_path):
    _configure_temp_data(server, tmp_path)
    backend = server.MingliBackend(tmp_path / "project", mock=True)
    httpd = server.create_server("127.0.0.1", 0, backend)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://{httpd.server_address[0]}:{httpd.server_address[1]}"
    _, login_headers, payload = _post(
        f"{base}/api/auth/login",
        {"user_id": "001", "password": server.PRIMARY_USER_PASSWORD},
    )
    assert payload["ok"] is True
    auth = {"Cookie": login_headers.get("Set-Cookie", "").split(";", 1)[0]}
    return backend, httpd, thread, base, auth


def _stop(backend, httpd, thread) -> None:
    httpd.shutdown()
    httpd.server_close()
    backend.close()
    thread.join(timeout=3)


def _wait_for_terminal(base, auth, job_id, session_id):
    headers = {**auth, "X-WillFate-Chat-Session": session_id}
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        _, payload = _get(f"{base}/api/chat/jobs/{job_id}", headers)
        if payload["status"] in {"completed", "failed", "cancelled"}:
            return payload
        time.sleep(0.02)
    raise AssertionError("job did not reach a terminal state")


def test_continuous_async_job_endpoints_and_legacy_chat_share_one_runner(monkeypatch, tmp_path) -> None:
    server = _load_server(monkeypatch)
    backend, httpd, thread, base, auth = _start(server, tmp_path)
    try:
        health_started = time.perf_counter()
        health_status, health = _get(f"{base}/api/health")
        assert health_status == 200
        assert time.perf_counter() - health_started < 0.2
        assert health["warmup"]["status"] == "idle"

        started = time.perf_counter()
        status, _, accepted = _post(
            f"{base}/api/chat/jobs",
            {"message": "async hello", "session_id": "browser-a", "top_k": 8},
            auth,
        )
        assert status == 202
        # The endpoint must return promptly without waiting for model work.
        # Allow normal scheduler variance while other local research is active.
        assert time.perf_counter() - started < 2.0
        assert accepted["status"] == "accepted"
        assert accepted["session_id"] == "browser-a"

        terminal = _wait_for_terminal(base, auth, accepted["job_id"], "browser-a")
        assert terminal["status"] == "completed"
        assert terminal["result"]["reply"].startswith("This is a local bridge self-test reply")
        assert terminal["stage_events"][-1]["stage"] == "completed"

        legacy_status, _, legacy = _post(
            f"{base}/api/chat",
            {"message": "legacy hello", "session_id": "browser-b"},
            auth,
        )
        assert legacy_status == 200
        assert legacy["reply"].startswith("This is a local bridge self-test reply")
        assert legacy["job_id"]
        assert legacy["stage_events"][-1]["stage"] == "completed"

        try:
            _get(
                f"{base}/api/chat/jobs/{accepted['job_id']}",
                {**auth, "X-WillFate-Chat-Session": "wrong-session"},
            )
        except error.HTTPError as exc:
            assert exc.code == 404
        else:
            raise AssertionError("cross-session lookup unexpectedly succeeded")
    finally:
        _stop(backend, httpd, thread)


def test_continuous_cancel_endpoint_discards_running_result(monkeypatch, tmp_path) -> None:
    server = _load_server(monkeypatch)
    backend, httpd, thread, base, auth = _start(server, tmp_path)
    entered = threading.Event()
    release = threading.Event()

    def slow_ask(*args, **kwargs):
        del args, kwargs
        entered.set()
        release.wait(2)
        return {"reply": "must not persist", "references": []}

    backend.ask = slow_ask
    try:
        _, _, accepted = _post(
            f"{base}/api/chat/jobs",
            {"message": "cancel me", "session_id": "cancel-session"},
            auth,
        )
        assert entered.wait(1)
        cancel_status, _, cancelled = _post(
            f"{base}/api/chat/jobs/{accepted['job_id']}/cancel",
            {},
            {**auth, "X-WillFate-Chat-Session": "cancel-session"},
        )
        assert cancel_status == 202
        assert cancelled["cancel_requested"] is True
        release.set()

        terminal = _wait_for_terminal(
            base, auth, accepted["job_id"], "cancel-session"
        )
        assert terminal["status"] == "cancelled"
        assert "result" not in terminal
    finally:
        release.set()
        _stop(backend, httpd, thread)
