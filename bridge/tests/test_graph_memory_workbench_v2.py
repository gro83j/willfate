from __future__ import annotations

import importlib.util
import http.client
import json
import os
from pathlib import Path
import re
import sys
import threading
from urllib import error, request
from urllib.parse import urlparse

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = REPO_ROOT / "server.py"
FRONTEND_PATH = REPO_ROOT / "static" / "index.html"


def _load_server_module():
    spec = importlib.util.spec_from_file_location("mingli_server_under_test", SERVER_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mingli_server = _load_server_module()


def _json_request(base_url: str, path: str, *, method: str = "GET", body: dict | None = None, cookie: str = ""):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw or "{}"), resp.headers
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return exc.code, payload, exc.headers


@pytest.fixture()
def app_server(tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    monkeypatch.setattr(mingli_server, "DATA_ROOT", data_root)
    monkeypatch.setattr(mingli_server, "JOURNAL_PATH", data_root / "journal.json")
    monkeypatch.setattr(mingli_server, "MIGRATED_JOURNAL_BACKUP_PATH", data_root / "journal.migrated-to-001.backup.json")
    monkeypatch.setattr(mingli_server, "AUTH_ROOT", data_root / "auth")
    monkeypatch.setattr(mingli_server, "USERS_PATH", data_root / "auth" / "users.json")
    monkeypatch.setattr(mingli_server, "INITIAL_PASSWORDS_PATH", data_root / "auth" / "initial-passwords.local.json")

    backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=True)
    httpd = mingli_server.create_server("127.0.0.1", 0, backend)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address
    try:
        yield mingli_server, f"http://{host}:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        backend.close()
        thread.join(timeout=3)


def _password_for(server_module, user_id: str) -> str:
    payload = json.loads(server_module.INITIAL_PASSWORDS_PATH.read_text(encoding="utf-8"))
    return str(payload["passwords"][user_id])


def _login(base_url: str, user_id: str, password: str):
    status, payload, headers = _json_request(
        base_url,
        "/api/auth/login",
        method="POST",
        body={"user_id": user_id, "password": password},
    )
    assert status == 200, payload
    assert payload["user"]["subject_id"]
    cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
    assert cookie
    return payload, cookie


def _http_request_with_headers(base_url: str, path: str, *, method: str, headers: dict[str, str], body: bytes = b""):
    parsed = urlparse(base_url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return resp.status, payload, resp.getheaders()
    finally:
        conn.close()


def _walk_json(value):
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _js_function_body(source: str, name: str) -> str:
    marker = f"function {name}("
    start = source.find(marker)
    if start < 0:
        raise AssertionError(f"Missing JavaScript function: {name}")
    brace = source.find("{", start)
    depth = 0
    for index in range(brace, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[brace + 1 : index]
    raise AssertionError(f"Could not parse JavaScript function body: {name}")


def _labels(node: dict) -> set[str]:
    labels = node.get("labels") or []
    if isinstance(labels, str):
        labels = [labels]
    label = node.get("label")
    if label:
        labels = [*labels, label]
    return {str(item) for item in labels}


def _audit_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def _assert_no_sensitive_action_payload(value):
    forbidden_keys = {"note", "reason", "correction", "text", "summary", "title"}
    leaked_keys = sorted(
        str(key)
        for item in _walk_json(value)
        if isinstance(item, dict)
        for key in item
        if str(key).lower() in forbidden_keys
    )
    assert leaked_keys == []


def test_graph_memory_requires_login_for_graph_and_views(app_server):
    _, base_url = app_server

    for path in ("/api/user/graph-memory", "/api/user/graph-memory/views"):
        status, payload, _ = _json_request(base_url, path)
        assert status == 401, (path, status, payload)


def test_login_subject_mapping_for_legacy_and_secondary_users(app_server):
    server_module, base_url = app_server

    login_001, _ = _login(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
    login_002, _ = _login(base_url, "002", _password_for(server_module, "002"))

    assert login_001["user"]["subject_id"] == "user:primary"
    assert login_002["user"]["subject_id"] == "user:002"


def test_chat_endpoint_forwards_breakthrough_mode_without_mode_regression(app_server, monkeypatch):
    server_module, base_url = app_server
    _, cookie = _login(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
    captured = {}

    def fake_ask(self, ctx, question, **kwargs):
        captured.update({"ctx": ctx, "question": question, **kwargs})
        return {
            "question": question,
            "reply": "ok",
            "model_choice": kwargs.get("model_choice"),
            "breakthrough_mode": kwargs.get("breakthrough_mode"),
            "support": {
                "force_mode": kwargs.get("force_mode"),
                "breakthrough_mode": kwargs.get("breakthrough_mode"),
            },
        }

    monkeypatch.setattr(server_module.MingliBackend, "ask", fake_ask)

    status, payload, _ = _json_request(
        base_url,
        "/api/chat",
        method="POST",
        cookie=cookie,
        body={
            "message": "Help me test my assumptions.",
            "session_id": "breakthrough-test",
            "composer_mode": "chat",
            "force_mode": "chat",
            "model_choice": "deepseek-v4-pro",
            "breakthrough_mode": "blindspot",
        },
    )

    assert status == 200, payload
    assert captured["question"] == "Help me test my assumptions."
    assert captured["force_mode"] == "chat"
    assert captured["model_choice"] == "deepseek-v4-pro"
    assert captured["breakthrough_mode"] == "blindspot"
    assert payload["breakthrough_mode"] == "blindspot"
    assert payload["support"]["breakthrough_mode"] == "blindspot"
    assert payload["session_mode"]["mode"] == "chat"


def test_invalid_content_length_is_rejected_before_body_read(app_server):
    _, base_url = app_server

    status, payload, _ = _http_request_with_headers(
        base_url,
        "/api/auth/login",
        method="POST",
        headers={"Content-Type": "application/json", "Content-Length": "not-an-int"},
    )

    assert status == 400, payload
    assert payload.get("ok") is False


def test_journal_ignores_user_supplied_path_and_subject_fields(app_server, tmp_path):
    server_module, base_url = app_server
    _, cookie = _login(base_url, "002", _password_for(server_module, "002"))
    outside = tmp_path / "outside-write.json"
    user_001_journal = server_module.DATA_ROOT / "users" / "001" / "journal.json"
    user_001_before = user_001_journal.read_text(encoding="utf-8") if user_001_journal.exists() else ""

    status, payload, _ = _json_request(
        base_url,
        "/api/user/journal",
        method="POST",
        cookie=cookie,
        body={
            "title": "scoped journal",
            "content": "must stay in user 002 journal",
            "mood": "neutral",
            "journal_date": "2026-05-28",
            "user_tags": ["security"],
            "quote_policy": "never",
            "path": str(outside),
            "filename": "../../001/journal.json",
            "subject_id": "user:primary",
            "user_id": "001",
        },
    )

    assert status == 400, payload
    assert not outside.exists()
    assert (user_001_journal.read_text(encoding="utf-8") if user_001_journal.exists() else "") == user_001_before

    allowed_status, allowed_payload, _ = _json_request(
        base_url,
        "/api/user/journal",
        method="POST",
        cookie=cookie,
        body={"title": "scoped journal", "content": "must stay in user 002 journal"},
    )
    assert allowed_status == 200, allowed_payload
    user_002_journal = server_module.DATA_ROOT / "users" / "002" / "journal.json"
    assert user_002_journal.exists()
    assert "must stay in user 002 journal" in user_002_journal.read_text(encoding="utf-8")


def test_authenticated_views_endpoint_exposes_fixed_v2_views(app_server):
    _, base_url = app_server
    _, cookie = _login(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)

    status, payload, _ = _json_request(base_url, "/api/user/graph-memory/views", cookie=cookie)

    assert status == 200, payload
    assert payload.get("ok") is True
    view_ids = {str(view.get("id")) for view in payload.get("views", []) if isinstance(view, dict)}
    assert {"overview", "profile", "astrology", "sessions", "journal"}.issubset(view_ids)


def test_secondary_graph_memory_does_not_leak_primary_or_claim_payloads(app_server):
    server_module, base_url = app_server
    _, cookie = _login(base_url, "002", _password_for(server_module, "002"))

    status, payload, _ = _json_request(base_url, "/api/user/graph-memory", cookie=cookie)

    assert status == 200, payload
    assert payload.get("editable") is False
    assert payload.get("subject_id") == "user:002"
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "user:primary" not in serialized
    assert "sqlite:primary:" not in serialized

    nodes = payload.get("nodes") or []
    assert all("Claim" not in _labels(node) for node in nodes if isinstance(node, dict))

    forbidden_public_keys = {"question", "reply", "content"}
    leaked_keys = sorted(
        key
        for item in _walk_json(payload)
        if isinstance(item, dict)
        for key in item
        if str(key).lower() in forbidden_public_keys
    )
    assert leaked_keys == []

    passage_text_fields = {"text", "content", "quote", "raw_text", "passage_text", "source_text", "full_text"}
    for node in nodes:
        if not isinstance(node, dict) or "Passage" not in _labels(node):
            continue
        properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
        leaked = {key: properties.get(key) for key in passage_text_fields if str(properties.get(key) or "").strip()}
        assert leaked == {}


def test_graph_memory_endpoint_is_readonly_for_primary_archive(app_server):
    _, base_url = app_server
    _, cookie = _login(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)

    status, payload, _ = _json_request(base_url, "/api/user/graph-memory", cookie=cookie)

    assert status == 200, payload
    assert payload.get("editable") is False
    for node in payload.get("nodes") or []:
        if isinstance(node, dict):
            assert node.get("editable") is False


def test_legacy_manual_claim_node_endpoint_is_disabled(app_server):
    _, base_url = app_server
    _, cookie = _login(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)

    create_status, create_payload, _ = _json_request(
        base_url,
        "/api/user/graph-memory/node",
        method="POST",
        cookie=cookie,
        body={"text": "this legacy Claim writer must stay disabled"},
    )
    update_status, update_payload, _ = _json_request(
        base_url,
        "/api/user/graph-memory/node",
        method="PATCH",
        cookie=cookie,
        body={"id": "user:primary:manual-claim:test", "text": "this legacy Claim editor must stay disabled"},
    )

    assert create_status == 410, (create_status, create_payload)
    assert update_status == 410, (update_status, update_payload)
    assert create_status != 503, create_payload
    assert update_status != 503, update_payload


def test_graph_memory_actions_are_readonly_403_and_do_not_echo_sensitive_fields(app_server):
    server_module, base_url = app_server
    _, cookie = _login(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
    audit_path = server_module.DATA_ROOT / "users" / "001" / "graph-memory-audit.jsonl"
    secret_values = {
        "SECRET_NOTE_VALUE",
        "SECRET_REASON_VALUE",
        "SECRET_CORRECTION_VALUE",
        "SECRET_TEXT_VALUE",
        "SECRET_SUMMARY_VALUE",
        "SECRET_TITLE_VALUE",
    }

    for action in (
        "update_note",
        "set_labels",
        "hide_node",
        "hide_edge",
        "archive_node",
        "propose_correction",
        "hard_delete",
        "merge_nodes",
        "create_manual_relation",
        "run_cypher",
        "unknown_action",
    ):
        body = {
            "action": action,
            "node_id": "test-node",
            "edge_id": "test-edge",
            "note": "SECRET_NOTE_VALUE",
            "reason": "SECRET_REASON_VALUE",
            "correction": "SECRET_CORRECTION_VALUE",
            "text": "SECRET_TEXT_VALUE",
            "summary": "SECRET_SUMMARY_VALUE",
            "title": "SECRET_TITLE_VALUE",
            "idempotency_key": f"test-{action}",
        }
        if action == "run_cypher":
            body["cypher"] = "MATCH (n) RETURN n"
        status, payload, _ = _json_request(
            base_url,
            "/api/user/graph-memory/actions",
            method="POST",
            cookie=cookie,
            body=body,
        )
        assert status == 403, (action, status, payload)
        _assert_no_sensitive_action_payload(payload)
        serialized = json.dumps(payload, ensure_ascii=False)
        for secret in secret_values:
            assert secret not in serialized

    for record in _audit_records(audit_path):
        _assert_no_sensitive_action_payload(record)
        serialized = json.dumps(record, ensure_ascii=False)
        for secret in secret_values:
            assert secret not in serialized


def test_frontend_has_no_manual_claim_editor_or_legacy_node_call():
    html = FRONTEND_PATH.read_text(encoding="utf-8")

    assert "Manual Claim" not in html
    assert "manualClaimForm" not in html
    assert '"/api/user/graph-memory/node"' not in html
    assert "'/api/user/graph-memory/node'" not in html


def test_frontend_archive_readonly_dom_has_no_graph_memory_action_controls():
    html = FRONTEND_PATH.read_text(encoding="utf-8")

    forbidden = [
        "ARCHIVE_GRAPH_ACTIONS",
        "renderGraphActionForm",
        "submitGraphAction",
        "graphActionForm",
        "data-action-mode",
        "/api/user/graph-memory/actions",
        'id="graphActionForm"',
        'name="note"',
        'name="reason"',
        'name="correction"',
        'type="submit" ${archiveGraphState.saving',
    ]
    for token in forbidden:
        assert token not in html


def test_frontend_archive_text_loading_is_current_node_only():
    html = FRONTEND_PATH.read_text(encoding="utf-8")

    assert "renderNodeTechInfo" not in html
    assert "graph-tech-info" not in html
    assert "技术信息" not in html
    assert "鏌ョ湅姝ｆ枃" not in html
    assert "ensureSelectedGraphNodeText" in html
    assert "graphNodeTextCacheKey" in html
    assert "nodeTextCache" in html
    assert "nodeTextRequestSeq" in html
    assert "isCurrentGraphNodeTextRequest" in html
    assert "摘要视图" in html
    assert "完整对话正文" in html
    assert "完整对话" in html
    assert "用户反馈" in html
    assert "完整对话正文" in html
    assert "默认隐藏核心正文和原始会话全文" not in html
    assert "摘要首句" in html
    assert "nodes.length" in html
    assert "fetchGraphNodeText(false)" in html
    assert "graphMemoryNodes().forEach" not in html
    assert not re.search(r"graphMemoryNodes\(\)[\s\S]{0,500}node-text", html)
    assert "slice(0, 36)" not in html
    assert "slice(0, 36)" not in html


def test_frontend_sessions_theme_workbench_and_records_loader_are_present():
    html = FRONTEND_PATH.read_text(encoding="utf-8")

    for token in (
        "activeSessionTheme",
        "nodeDisplayTheme",
        "sessionThemeGroups",
        "renderSessionThemeWorkbench",
        "session-theme-card",
        "is-sunk",
        "sessionSurfaceRise",
        "sessionNodeRise",
        "data-session-theme",
        "loadRecords",
        "/api/user/records",
        "renderRecordsLoadState",
    ):
        assert token in html

    archive_body = _js_function_body(html, "renderArchiveGraphPage")
    bind_body = _js_function_body(html, "bindArchiveGraphPage")
    records_body = _js_function_body(html, "loadRecords")
    assert "renderSessionThemeWorkbench(nodes)" in archive_body
    assert "data-session-theme" in bind_body
    assert "/api/user/records" in records_body


def test_frontend_has_fortune_composer_mode_entry_and_backend_override():
    html = FRONTEND_PATH.read_text(encoding="utf-8")

    for token in (
        'data-composer-mode="fortune"',
        "开始算命",
        'composer_mode: state.composerMode === "fortune" ? "fortune" : "chat"',
        'force_mode: state.composerMode === "fortune" ? "reading" : ""',
        "applySessionModeUpdate(result.session_mode || {})",
    ):
        assert token in html


def test_frontend_has_blindspot_breakthrough_toggle_and_payload():
    html = FRONTEND_PATH.read_text(encoding="utf-8")

    for token in (
        "BREAKTHROUGH_MODES",
        "breakthroughMode",
        'data-breakthrough-mode="blindspot"',
        "盲区追问",
        'breakthrough_mode: state.breakthroughMode === "blindspot" ? "blindspot" : ""',
    ):
        assert token in html


def test_frontend_archive_uses_clustered_v2_canvas_limits_and_full_lists():
    html = FRONTEND_PATH.read_text(encoding="utf-8")

    for token in (
        "nodeCluster(node)",
        "nodeClusterLabel(node)",
        "edgeDisplayRole(edge)",
        "edgeDisplayWeight(edge)",
        "edgeIsDerived(edge)",
        "clusteredGraphNodes(nodes)",
        "visibleGraphNodes(nodes)",
        "visibleGraphEdges(edges, visibleNodeIds)",
        "ARCHIVE_GRAPH_CANVAS_NODE_LIMIT = 150",
        "ARCHIVE_GRAPH_CANVAS_EDGE_LIMIT = 350",
        "ARCHIVE_GRAPH_LAYOUT_WIDTH = 1600",
        "ARCHIVE_GRAPH_LAYOUT_HEIGHT = 980",
        "archive-graph-map",
        "archive-node-index",
        "graph-edge-stack",
        "archive-edge-role",
    ):
        assert token in html

    map_body = _js_function_body(html, "renderArchiveGraphMap")
    index_body = _js_function_body(html, "renderArchiveNodeIndex")
    edge_body = _js_function_body(html, "renderArchiveEdgeList")
    assert "visibleGraphNodes(nodes)" in map_body
    assert "visibleGraphEdges(edges, visibleNodeIds)" in map_body
    assert "nodes.slice(" not in map_body
    assert "edges.slice(" not in map_body
    assert "clusteredGraphNodes(nodes)" in index_body
    assert "slice(0," not in index_body
    assert "edges.slice(" not in edge_body

