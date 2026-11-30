import importlib.util
import json
import sys
import threading
from pathlib import Path
from urllib import error, request


SERVER_PATH = Path(__file__).resolve().parents[1] / "server.py"


def load_server_module(monkeypatch, name, *, public=False, allow_user_reconnect=False, rate_limit="3"):
    if public:
        monkeypatch.setenv("MINGLI_PUBLIC_MODE", "1")
        monkeypatch.setenv("MINGLI_ADMIN_PASSWORD", "test-admin-password")
        monkeypatch.setenv("MINGLI_PRIMARY_USER_PASSWORD", "test-user-password")
    else:
        monkeypatch.delenv("MINGLI_PUBLIC_MODE", raising=False)
        monkeypatch.delenv("MINGLI_ADMIN_PASSWORD", raising=False)
        monkeypatch.delenv("MINGLI_PRIMARY_USER_PASSWORD", raising=False)
    if allow_user_reconnect:
        monkeypatch.setenv("MINGLI_ALLOW_USER_NEO4J_RECONNECT", "1")
    else:
        monkeypatch.delenv("MINGLI_ALLOW_USER_NEO4J_RECONNECT", raising=False)
    monkeypatch.setenv("MINGLI_NEO4J_RECONNECT_RATE_LIMIT", rate_limit)
    monkeypatch.setenv("MINGLI_NEO4J_RECONNECT_RATE_WINDOW_SECONDS", "300")

    spec = importlib.util.spec_from_file_location(name, SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def configure_temp_data(server, tmp_path):
    server.DATA_ROOT = tmp_path / "data"
    server.JOURNAL_PATH = server.DATA_ROOT / "journal.json"
    server.MIGRATED_JOURNAL_BACKUP_PATH = server.DATA_ROOT / "journal.migrated-to-001.backup.json"
    server.AUTH_ROOT = server.DATA_ROOT / "auth"
    server.USERS_PATH = server.AUTH_ROOT / "users.json"
    server.INITIAL_PASSWORDS_PATH = server.AUTH_ROOT / "initial-passwords.local.json"


def start_mock_server(server, tmp_path):
    configure_temp_data(server, tmp_path)
    backend = server.MingliBackend(tmp_path / "project", mock=True)
    httpd = server.create_server("127.0.0.1", 0, backend)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://{httpd.server_address[0]}:{httpd.server_address[1]}"
    return backend, httpd, thread, base_url


def post_json(url, payload=None, headers=None):
    body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    req = request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    with request.urlopen(req, timeout=5) as resp:
        return resp, json.loads(resp.read().decode("utf-8"))


def login(server, base_url):
    resp, data = post_json(
        f"{base_url}/api/auth/login",
        {"user_id": "001", "password": server.PRIMARY_USER_PASSWORD},
    )
    assert data["ok"] is True
    return {"Cookie": resp.headers.get("Set-Cookie", "").split(";", 1)[0]}


def shutdown_server(backend, httpd, thread):
    httpd.shutdown()
    httpd.server_close()
    backend.close()
    thread.join(timeout=3)


def test_user_neo4j_reconnect_requires_login(monkeypatch, tmp_path):
    server = load_server_module(monkeypatch, "mingli_server_reconnect_unauth")
    backend, httpd, thread, base_url = start_mock_server(server, tmp_path)
    try:
        try:
            post_json(f"{base_url}/api/user/neo4j/reconnect")
        except error.HTTPError as exc:
            assert exc.code == 401
        else:
            raise AssertionError("unauthenticated reconnect unexpectedly succeeded")
    finally:
        shutdown_server(backend, httpd, thread)


def test_user_neo4j_reconnect_starts_fixed_mock_service(monkeypatch, tmp_path):
    server = load_server_module(monkeypatch, "mingli_server_reconnect_ok")
    backend, httpd, thread, base_url = start_mock_server(server, tmp_path)
    try:
        headers = login(server, base_url)
        _, data = post_json(f"{base_url}/api/user/neo4j/reconnect", {"container": "ignored"}, headers)
        assert data["ok"] is True
        assert data["neo4j"] == {"connected": True, "state": "connected"}
        assert data["action"] == "mock-start"
        assert "container" not in data
        assert "health" not in data
    finally:
        shutdown_server(backend, httpd, thread)


def test_user_neo4j_reconnect_public_mode_default_forbidden(monkeypatch, tmp_path):
    server = load_server_module(monkeypatch, "mingli_server_reconnect_public", public=True)
    backend, httpd, thread, base_url = start_mock_server(server, tmp_path)
    try:
        headers = login(server, base_url)
        try:
            post_json(f"{base_url}/api/user/neo4j/reconnect", headers=headers)
        except error.HTTPError as exc:
            assert exc.code == 403
        else:
            raise AssertionError("public-mode reconnect unexpectedly succeeded")
    finally:
        shutdown_server(backend, httpd, thread)


def test_user_neo4j_reconnect_has_independent_rate_limit(monkeypatch, tmp_path):
    server = load_server_module(monkeypatch, "mingli_server_reconnect_limited", rate_limit="1")
    backend, httpd, thread, base_url = start_mock_server(server, tmp_path)
    try:
        headers = login(server, base_url)
        _, first = post_json(f"{base_url}/api/user/neo4j/reconnect", headers=headers)
        assert first["ok"] is True
        try:
            post_json(f"{base_url}/api/user/neo4j/reconnect", headers=headers)
        except error.HTTPError as exc:
            assert exc.code == 429
        else:
            raise AssertionError("second reconnect unexpectedly bypassed rate limit")
    finally:
        shutdown_server(backend, httpd, thread)


def test_reconnect_consumes_only_bounded_json_and_never_executes_invalid_body(monkeypatch, tmp_path):
    server = load_server_module(monkeypatch, 'mingli_reconnect_body_bounds')
    backend, httpd, thread, base_url = start_mock_server(server, tmp_path)
    called=[]
    backend.neo4j_start=lambda: called.append(True)
    try:
        headers=login(server,base_url)
        # Oversized Content-Length must be rejected before waiting for a body.
        for data,extra,expected in [(b'not-json',{},400),(b'',{'Content-Length':'8193'},413)]:
            req=request.Request(f'{base_url}/api/user/neo4j/reconnect',data=data,
                                headers={'Content-Type':'application/json',**headers,**extra},method='POST')
            try:
                request.urlopen(req,timeout=5)
            except error.HTTPError as exc:
                assert exc.code==expected
            else:
                raise AssertionError('invalid reconnect request unexpectedly accepted')
        assert called==[]
    finally:
        shutdown_server(backend,httpd,thread)
