from __future__ import annotations

import importlib.util
import inspect
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib import error, request


REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = REPO_ROOT / "server.py"
FRONTEND_PATH = REPO_ROOT / "static" / "index.html"


def _load_server_module():
    spec = importlib.util.spec_from_file_location("mingli_server_graph_memory_regression", SERVER_PATH)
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
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw or "{}")
            except json.JSONDecodeError:
                payload = {"raw": raw}
            return exc.code, payload, exc.headers
        finally:
            exc.close()


class FakeGraphClient:
    def __init__(self, *, nodes=None, relationships=None, node_records=None):
        self.nodes = list(nodes or [])
        self.relationships = list(relationships or [])
        self.node_records = dict(node_records or {})
        self.reads = []
        self.writes = []
        self.closed = False

    def run_read(self, cypher, parameters=None):
        parameters = parameters or {}
        self.reads.append({"cypher": cypher, "parameters": parameters})
        if "elementId(node) = $node_id" in cypher:
            record = self.node_records.get(parameters.get("node_id"))
            if not record:
                return {"ok": True, "records": []}
            properties = record.get("properties") if isinstance(record.get("properties"), dict) else {}
            if parameters.get("subject_id") and properties.get("subject_id") != parameters.get("subject_id"):
                return {"ok": True, "records": []}
            return {"ok": True, "records": [record]}
        if "RETURN elementId(node) AS node_id" in cypher:
            records = []
            for node in [*self.nodes, *self.node_records.values()]:
                properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
                if parameters.get("subject_id") and properties.get("subject_id") != parameters.get("subject_id"):
                    continue
                records.append(
                    {
                        "node_id": node.get("id"),
                        "labels": node.get("labels") or [],
                        "properties": properties,
                    }
                )
            return {"ok": True, "records": records}
        if "RETURN size(nodes) AS total_nodes" in cypher:
            subject_id = parameters.get("subject_id")
            allowed_labels = set(parameters.get("node_labels") or [])
            excluded_labels = set(parameters.get("excluded_labels") or [])
            nodes = []
            for node in self.nodes:
                labels = set(node.get("labels") or [])
                properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
                if subject_id and properties.get("subject_id") != subject_id:
                    continue
                if allowed_labels and not labels.intersection(allowed_labels):
                    continue
                if labels.intersection(excluded_labels):
                    continue
                nodes.append({"id": node.get("id"), "updated_at": properties.get("user_updated_at") or properties.get("updated_at") or properties.get("created_at") or ""})
            return {
                "ok": True,
                "records": [
                    {
                        "total_nodes": len(nodes),
                        "node_timestamps": nodes,
                        "total_relationships": len(self.relationships),
                        "relationship_timestamps": [
                            {"id": rel.get("id"), "updated_at": rel.get("updated_at") or rel.get("created_at") or ""}
                            for rel in self.relationships
                        ],
                    }
                ],
            }
        if "MATCH (a)-[rel]->(b)" in cypher:
            return {"ok": True, "records": [{"relationships": self.relationships}]}
        return {"ok": True, "records": [{"nodes": self.nodes}]}

    def run_write(self, cypher, parameters=None):
        parameters = parameters or {}
        self.writes.append({"cypher": cypher, "parameters": parameters})
        return {"ok": True, "skipped": False, "counters": {"properties_set": 1}}

    def close(self):
        self.closed = True


def _ctx(user_id: str, subject_id: str, data_root: Path) -> object:
    return mingli_server.UserContext(
        user_id=user_id,
        subject_id=subject_id,
        data_dir=data_root / "users" / user_id,
        journal_path=data_root / "users" / user_id / "journal.json",
    )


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


PUBLIC_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
SENSITIVE_ACTION_KEYS = {"note", "reason", "correction", "text", "summary", "title"}
SECRET_ACTION_VALUES = {
    "SECRET_NOTE_VALUE",
    "SECRET_REASON_VALUE",
    "SECRET_CORRECTION_VALUE",
    "SECRET_TEXT_VALUE",
    "SECRET_SUMMARY_VALUE",
    "SECRET_TITLE_VALUE",
}


def _walk_json(value):
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _audit_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def _assert_no_sensitive_action_payload(testcase: unittest.TestCase, value) -> None:
    leaked_keys = sorted(
        str(key)
        for item in _walk_json(value)
        if isinstance(item, dict)
        for key in item
        if str(key).lower() in SENSITIVE_ACTION_KEYS
    )
    testcase.assertEqual(leaked_keys, [])
    serialized = json.dumps(value, ensure_ascii=False)
    for secret in SECRET_ACTION_VALUES:
        testcase.assertNotIn(secret, serialized)


def _readonly_action_body(action: str) -> dict:
    body = {
        "action": action,
        "node_id": "node-123",
        "edge_id": "edge-123",
        "note": "SECRET_NOTE_VALUE",
        "reason": "SECRET_REASON_VALUE",
        "correction": "SECRET_CORRECTION_VALUE",
        "text": "SECRET_TEXT_VALUE",
        "summary": "SECRET_SUMMARY_VALUE",
        "title": "SECRET_TITLE_VALUE",
        "idempotency_key": f"readonly-{action}",
    }
    if action == "run_cypher":
        body["cypher"] = "MATCH (n) RETURN n"
    return body


class GraphMemoryWorkbenchV2RegressionTest(unittest.TestCase):
    def setUp(self) -> None:
        original_init = mingli_server.MingliBackend.__init__
        def tracked_init(backend, *args, **kwargs):
            original_init(backend, *args, **kwargs)
            self.addCleanup(backend.close)
        # Every test-created backend owns a worker. Close it before deleting
        # the shared temporary DB; otherwise Windows retains an open file.
        tracker = patch.object(mingli_server.MingliBackend, '__init__', tracked_init)
        tracker.start()
        self.addCleanup(tracker.stop)

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.data_root = Path(cls._tmp.name) / "data"
        mingli_server.DATA_ROOT = cls.data_root
        mingli_server.JOURNAL_PATH = cls.data_root / "journal.json"
        mingli_server.MIGRATED_JOURNAL_BACKUP_PATH = cls.data_root / "journal.migrated-to-001.backup.json"
        mingli_server.AUTH_ROOT = cls.data_root / "auth"
        mingli_server.USERS_PATH = cls.data_root / "auth" / "users.json"
        mingli_server.INITIAL_PASSWORDS_PATH = cls.data_root / "auth" / "initial-passwords.local.json"

        cls.backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=True)
        cls.httpd = mingli_server.create_server("127.0.0.1", 0, cls.backend)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        host, port = cls.httpd.server_address
        cls.base_url = f"http://{host}:{port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.backend.close()
        cls.thread.join(timeout=3)
        cls._tmp.cleanup()

    def _password_for(self, user_id: str) -> str:
        payload = json.loads(mingli_server.INITIAL_PASSWORDS_PATH.read_text(encoding="utf-8"))
        return str(payload["passwords"][user_id])

    def _login(self, user_id: str, password: str):
        status, payload, headers = _json_request(
            self.base_url,
            "/api/auth/login",
            method="POST",
            body={"user_id": user_id, "password": password},
        )
        self.assertEqual(status, 200, payload)
        cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        self.assertTrue(cookie)
        return payload, cookie

    def _login_against(self, base_url: str, user_id: str, password: str):
        status, payload, headers = _json_request(
            base_url,
            "/api/auth/login",
            method="POST",
            body={"user_id": user_id, "password": password},
        )
        self.assertEqual(status, 200, payload)
        cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        self.assertTrue(cookie)
        return payload, cookie

    def _start_fake_neo4j_server(self, fake_client: FakeGraphClient):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        backend._new_neo4j_client = lambda: fake_client
        httpd = mingli_server.create_server("127.0.0.1", 0, backend)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        host, port = httpd.server_address
        return backend, httpd, thread, f"http://{host}:{port}"

    def _find_backfill_method(self, backend):
        candidates = []
        for name in dir(backend):
            lowered = name.lower()
            if "backfill" in lowered and ("graph" in lowered or "display" in lowered):
                value = getattr(backend, name)
                if callable(value):
                    candidates.append((name, value))
        self.assertTrue(candidates, "Missing graph memory display backfill method")
        candidates.sort(key=lambda item: ("display" not in item[0].lower(), item[0]))
        return candidates[0][1]

    def _call_backfill_dry_run(self, method, fake, ctx):
        kwargs = {}
        for name, parameter in inspect.signature(method).parameters.items():
            if parameter.kind in {inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL}:
                continue
            lowered = name.lower()
            if lowered in {"ctx", "context", "user_context"}:
                kwargs[name] = ctx
            elif lowered == "subject_id":
                kwargs[name] = ctx.subject_id
            elif lowered in {"client", "neo4j_client", "graph_client"}:
                kwargs[name] = fake
            elif lowered in {"dry_run", "dryrun"}:
                kwargs[name] = True
            elif lowered in {"node_ids", "ids"}:
                kwargs[name] = ["node-1"]
            elif lowered in {"limit", "batch_size"}:
                kwargs[name] = 10
            elif parameter.default is inspect.Parameter.empty:
                self.fail(f"Cannot call backfill method with required parameter: {name}")
        return method(**kwargs)

    def test_graph_memory_requires_login(self):
        status, payload, _ = _json_request(self.base_url, "/api/user/graph-memory")

        self.assertEqual(status, 401, payload)

    def test_user_001_graph_memory_subject_id_is_primary(self):
        _, cookie = self._login("001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)

        status, payload, _ = _json_request(self.base_url, "/api/user/graph-memory", cookie=cookie)

        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("subject_id"), "user:primary")
        self.assertIs(payload.get("editable"), False, payload)

    def test_user_002_graph_memory_subject_id_has_no_primary_sqlite_fallback(self):
        _, cookie = self._login("002", self._password_for("002"))

        status, payload, _ = _json_request(self.base_url, "/api/user/graph-memory", cookie=cookie)

        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("subject_id"), "user:002")
        self.assertIs(payload.get("editable"), False, payload)
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("user:primary", serialized)
        self.assertNotIn("sqlite_primary_profile", serialized)
        self.assertNotIn("sqlite:primary:", serialized)
        self.assertNotEqual(payload.get("fallback"), "sqlite_primary_profile")

    def test_graph_memory_public_nodes_have_display_fields_and_readable_titles(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "4:session:05ebbe88260dfe2f:9",
                    "labels": ["Session"],
                    "properties": {
                        "subject_id": "user:primary",
                        "session_id": "session:05ebbe88260dfe2f",
                        "title": "05ebbe88260dfe2f",
                        "created_at": "2026-05-23T00:00:00+00:00",
                    },
                },
                {
                    "id": "summary-1",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "summary": "safe long-term business topic summary",
                        "display_title": "闀挎湡鎽樿 路 浜嬩笟涓婚",
                    },
                },
                {
                    "id": "topic-mojibake",
                    "labels": ["MemoryTopic"],
                    "properties": {
                        "subject_id": "user:primary",
                        "display_title": "喔涏箒喔涏笎喔掂笂喔侧笂 喔佮竸 2026-05-05",
                        "topic": "05ebbe88260dfe2f",
                    },
                },
            ]
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["overview"]})

        self.assertTrue(payload["nodes"])
        for node in payload["nodes"]:
            with self.subTest(node=node.get("id")):
                self.assertIs(node.get("editable"), False, node)
                self.assertIn("display_type", node)
                self.assertIn("display_title", node)
                self.assertIn("display_tags", node)
                self.assertIn("display_summary", node)
                title = str(node.get("display_title") or "")
                self.assertNotRegex(title, r"session:", title)
                self.assertNotRegex(title, r"elementId", title)
                self.assertNotRegex(title, r"^[a-zA-Z0-9:_-]{12,}$", title)
                self.assertNotRegex(title, r"[\u0e00-\u0e7f]{2,}", title)

    def test_graph_memory_public_times_are_second_precision_without_iso_tails(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "summary-time",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "summary": "time formatting summary",
                        "created_at": "2026-05-24T10:15:25.123456+00:00",
                        "updated_at": "2026-05-24T10:16:26.789Z",
                    },
                }
            ]
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["overview"]})

        self.assertEqual(len(payload["nodes"]), 1, payload)
        props = payload["nodes"][0].get("properties") or {}
        for key in ("created_at", "updated_at"):
            with self.subTest(key=key):
                value = str(props.get(key) or "")
                self.assertRegex(value, PUBLIC_TIME_RE)
                self.assertNotIn(".", value)
                self.assertNotIn("T", value)
                self.assertNotIn("Z", value)
                self.assertNotIn("+00:00", value)

    def test_graph_memory_public_nodes_hide_technical_fields_and_clean_visible_text(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "node-public",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "display_title": "BirthProfile user:primary 05ebbe88260dfe2f",
                        "summary": "???? mojibake marker",
                        "text": "ResponseStyle / ModeOrderPreference / claim:05ebbe88260dfe2f",
                        "labels": ["BirthProfile", "ResponseStyle"],
                        "user_tags": ["ResponseStyle", "05ebbe88260dfe2f"],
                    },
                }
            ]
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["overview"]})

        self.assertEqual(len(payload["nodes"]), 1, payload)
        node = payload["nodes"][0]
        properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
        self.assertNotIn("tech", node)
        self.assertNotIn("labels", node)
        self.assertNotIn("label", node)
        self.assertNotIn("labels", properties)
        self.assertTrue(str(node.get("display_summary") or "").strip())
        visible = json.dumps({key: value for key, value in node.items() if key != "id"}, ensure_ascii=False)
        for forbidden in ("user:primary", "BirthProfile", "ResponseStyle", "ModeOrderPreference", "05ebbe88260dfe2f", "????", "mojibake marker"):
            self.assertNotIn(forbidden, visible)
        self.assertIn("命主资料", visible)
        self.assertIn("001 用户", visible)
        self.assertIn("表达风格", visible)

    def test_graph_memory_public_text_rewrites_internal_status_and_governance_terms(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "node-governance",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "summary": "Lightweight reference for legacy mixed BirthProfile perspective; source node remains preserved. active observed stated_learning_goal stated_preference canonical neutral feedback SUPPORTS DISPUTES positive_male_understatement increase_response_style_weight negative_correction mark_claim_disputed claim_type Evidence",
                    },
                }
            ]
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["overview"]})

        self.assertEqual(len(payload["nodes"]), 1, payload)
        visible = json.dumps(payload["nodes"][0], ensure_ascii=False)
        for forbidden in (
            "legacy",
            "active",
            "observed",
            "stated_learning_goal",
            "stated_preference",
            "canonical",
            "SUPPORTS",
            "DISPUTES",
            "positive_male_understatement",
            "increase_response_style_weight",
            "negative_correction",
            "mark_claim_disputed",
            "claim_type",
            "Evidence",
            "Lightweight reference",
            "source node remains preserved",
        ):
            self.assertNotIn(forbidden, visible)
        for expected in (
            "历史",
            "有效",
            "已记录",
            "已记录学习目标",
            "已记录偏好",
            "简要参考说明",
            "原始节点已保留",
            "支持",
            "争议",
            "偏好克制、简洁的表达",
            "提高表达风格权重",
            "存在负向纠错",
            "标记争议记忆条目",
            "记忆条目类型",
            "证据",
        ):
            self.assertIn(expected, visible)

    def test_overview_session_nodes_are_limited(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": f"session-{index}",
                    "labels": ["Session"],
                    "properties": {"subject_id": "user:primary", "title": f"浼氳瘽鎽樿 {index}"},
                }
                for index in range(30)
            ]
            + [
                {
                    "id": "summary-1",
                    "labels": ["MemorySummary"],
                    "properties": {"subject_id": "user:primary", "summary": "闀挎湡鎽樿"},
                }
            ]
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["overview"]})

        session_nodes = [node for node in payload["nodes"] if "Session" in (node.get("labels") or [])]
        self.assertLessEqual(len(session_nodes), 12, payload["nodes"])

    def test_relationship_query_rechecks_both_endpoint_subjects(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {"id": "node-a", "labels": ["MemorySummary"], "properties": {"subject_id": "user:002", "summary": "a"}},
                {"id": "node-b", "labels": ["MemoryTopic"], "properties": {"subject_id": "user:002", "topic": "b"}},
            ],
            relationships=[{"id": "rel-1", "source": "node-a", "target": "node-b", "type": "SUMMARIZES"}],
        )
        backend._new_neo4j_client = lambda: fake

        backend.user_graph_memory(_ctx("002", "user:002", self.data_root), {"view": ["overview"]})

        relationship_reads = [item for item in fake.reads if "MATCH (a)-[rel]->(b)" in item["cypher"]]
        self.assertTrue(relationship_reads, fake.reads)
        cypher = relationship_reads[-1]["cypher"]
        parameters = relationship_reads[-1]["parameters"]
        self.assertIn("a.subject_id = $subject_id", cypher)
        self.assertIn("b.subject_id = $subject_id", cypher)
        self.assertEqual(parameters.get("subject_id"), "user:002")

    def test_graph_memory_stats_are_subject_scoped_and_include_recent_24h_nodes(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        now = mingli_server.datetime.now(mingli_server.timezone.utc)
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "recent-summary",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "summary": "recent",
                        "updated_at": (now - mingli_server.timedelta(hours=2)).isoformat(),
                    },
                },
                {
                    "id": "old-topic",
                    "labels": ["MemoryTopic"],
                    "properties": {
                        "subject_id": "user:primary",
                        "topic": "old",
                        "updated_at": (now - mingli_server.timedelta(days=3)).isoformat(),
                    },
                },
                {
                    "id": "other-user",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:002",
                        "summary": "other user recent",
                        "updated_at": (now - mingli_server.timedelta(hours=1)).isoformat(),
                    },
                },
                {
                    "id": "hidden-claim",
                    "labels": ["Claim"],
                    "properties": {
                        "subject_id": "user:primary",
                        "text": "hidden",
                        "updated_at": (now - mingli_server.timedelta(hours=1)).isoformat(),
                    },
                },
            ],
            relationships=[{"id": "rel-recent", "source": "recent-summary", "target": "old-topic", "type": "SUMMARIZES"}],
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["overview"], "refresh": ["1"]})

        stats = payload.get("stats") or {}
        self.assertTrue(stats.get("available"), stats)
        self.assertEqual(stats.get("view_nodes"), len(payload["nodes"]))
        self.assertEqual(stats.get("total_nodes"), 2, stats)
        self.assertEqual(stats.get("recent_24h_nodes"), 1, stats)
        self.assertIn("as_of", stats)

    def test_graph_memory_layout_v2_node_and_relationship_display_fields(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "person-1",
                    "labels": ["Person"],
                    "properties": {"subject_id": "user:primary", "display_name": "001 鐢ㄦ埛"},
                },
                {
                    "id": "profile-1",
                    "labels": ["BirthProfile"],
                    "properties": {"subject_id": "user:primary", "profile_kind_label": "鍑虹敓璧勬枡"},
                },
                {
                    "id": "summary-1",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "summary": "public summary",
                        "user_tags": ["浜嬩笟"],
                        "updated_at": "2026-05-21T08:00:00+00:00",
                    },
                },
                {
                    "id": "topic-1",
                    "labels": ["MemoryTopic"],
                    "properties": {
                        "subject_id": "user:primary",
                        "topic": "浜嬩笟",
                        "user_tags": ["浜嬩笟"],
                    },
                },
            ],
            relationships=[
                {"id": "rel-anchor", "source": "person-1", "target": "profile-1", "type": "HAS_BIRTH_PROFILE"},
                {"id": "rel-primary", "source": "summary-1", "target": "topic-1", "type": "SUMMARIZES_TOPIC"},
            ],
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["overview"]})

        self.assertEqual(payload.get("layout", {}).get("version"), "archive-clustered-v2")
        self.assertEqual(payload.get("layout", {}).get("canvas_node_limit"), 150)
        self.assertEqual(payload.get("layout", {}).get("canvas_edge_limit"), 350)
        self.assertTrue(payload.get("layout", {}).get("clusters"))
        for node in payload["nodes"]:
            with self.subTest(node=node.get("id")):
                self.assertIn("cluster", node)
                self.assertIn("cluster_label", node)
                self.assertIn("cluster_order", node)
                self.assertIn("display_terms", node)
                self.assertIn("display_month", node)
        rel_by_id = {rel["id"]: rel for rel in payload["relationships"]}
        self.assertEqual(rel_by_id["rel-anchor"].get("display_role"), "anchor")
        self.assertLessEqual(rel_by_id["rel-anchor"].get("display_weight"), 0.25)
        self.assertFalse(rel_by_id["rel-anchor"].get("derived"))
        self.assertEqual(rel_by_id["rel-primary"].get("display_role"), "primary")
        self.assertFalse(rel_by_id["rel-primary"].get("derived"))
        for rel in payload["relationships"]:
            self.assertIn("display_type", rel)
            self.assertIn("display_role", rel)
            self.assertIn("display_weight", rel)
            self.assertIn("derived", rel)

    def test_graph_memory_derived_relationships_use_public_dto_and_do_not_duplicate_real_edges(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "summary-1",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "summary": "safe summary",
                        "user_tags": ["浜嬩笟"],
                        "raw_text": "SECRET_RAW_TERM",
                        "question": "SECRET_QUESTION_TERM",
                        "reply": "SECRET_REPLY_TERM",
                        "content": "SECRET_CONTENT_TERM",
                        "body": "SECRET_BODY_TERM",
                    },
                },
                {
                    "id": "note-1",
                    "labels": ["Note"],
                    "properties": {
                        "subject_id": "user:primary",
                        "title": "safe note",
                        "user_tags": ["浜嬩笟"],
                        "text": "SECRET_TEXT_TERM",
                    },
                },
                {
                    "id": "topic-1",
                    "labels": ["MemoryTopic"],
                    "properties": {
                        "subject_id": "user:primary",
                        "topic": "safe topic",
                        "user_tags": ["浜嬩笟"],
                    },
                },
            ],
            relationships=[
                {"id": "rel-real", "source": "summary-1", "target": "topic-1", "type": "SUMMARIZES_TOPIC"},
            ],
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["overview"]})

        derived = [rel for rel in payload["relationships"] if rel.get("derived")]
        self.assertTrue(derived, payload["relationships"])
        self.assertLessEqual(len(derived), min(120, int(len(payload["nodes"]) * 1.2)))
        real_pairs = {
            tuple(sorted((rel["source"], rel["target"])))
            for rel in payload["relationships"]
            if not rel.get("derived")
        }
        for rel in derived:
            with self.subTest(rel=rel):
                self.assertTrue(str(rel.get("type") or "").startswith("DISPLAY_"))
                self.assertEqual(rel.get("display_role"), "derived")
                self.assertNotIn(tuple(sorted((rel["source"], rel["target"]))), real_pairs)
                self.assertLessEqual(rel.get("display_weight"), 0.72)
        display_terms = json.dumps([node.get("display_terms") for node in payload["nodes"]], ensure_ascii=False)
        derived_payload = json.dumps(derived, ensure_ascii=False)
        for secret in (
            "SECRET_RAW_TERM",
            "SECRET_QUESTION_TERM",
            "SECRET_REPLY_TERM",
            "SECRET_CONTENT_TERM",
            "SECRET_BODY_TERM",
            "SECRET_TEXT_TERM",
        ):
            self.assertNotIn(secret, display_terms)
            self.assertNotIn(secret, derived_payload)
        serialized = json.dumps(payload, ensure_ascii=False)
        for secret in (
            "SECRET_RAW_TERM",
            "SECRET_QUESTION_TERM",
            "SECRET_REPLY_TERM",
            "SECRET_CONTENT_TERM",
            "SECRET_BODY_TERM",
        ):
            self.assertNotIn(secret, serialized)
        self.assertEqual(fake.writes, [])

    def test_include_claims_true_is_rejected(self):
        _, cookie = self._login("001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)

        status, payload, _ = _json_request(self.base_url, "/api/user/graph-memory?include_claims=true", cookie=cookie)

        self.assertEqual(status, 400, payload)

    def test_manual_claim_node_endpoint_is_retired(self):
        _, cookie = self._login("001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)

        status, payload, _ = _json_request(
            self.base_url,
            "/api/user/graph-memory/node",
            method="POST",
            cookie=cookie,
            body={"text": "manual claims must stay retired"},
        )

        self.assertEqual(status, 410, payload)

    def test_graph_memory_actions_are_readonly_403_for_all_action_names(self):
        fake = FakeGraphClient(
            node_records={
                "node-123": {
                    "id": "node-123",
                    "labels": ["MemorySummary"],
                    "properties": {"subject_id": "user:primary", "summary": "existing summary"},
                }
            },
            relationships=[{"id": "edge-123", "source": "node-123", "target": "node-123", "type": "RELATED_TO"}],
        )
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        audit_path = self.data_root / "users" / "001" / "graph-memory-audit.jsonl"
        try:
            _, cookie = self._login_against(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
            for action in (
                "update_note",
                "set_labels",
                "hide_node",
                "hide_edge",
                "archive_node",
                "propose_correction",
                "run_cypher",
                "delete_node",
                "hard_delete",
                "merge_nodes",
                "unknown_action",
            ):
                with self.subTest(action=action):
                    status, payload, _ = _json_request(
                        base_url,
                        "/api/user/graph-memory/actions",
                        method="POST",
                        cookie=cookie,
                        body=_readonly_action_body(action),
                    )
                    self.assertEqual(status, 403, payload)
                    _assert_no_sensitive_action_payload(self, payload)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertEqual(fake.writes, [])
        for record in _audit_records(audit_path):
            _assert_no_sensitive_action_payload(self, record)

    def test_node_text_requires_login(self):
        status, payload, _ = _json_request(self.base_url, "/api/user/graph-memory/node-text?node_id=node-1")

        self.assertEqual(status, 401, payload)

    def test_node_text_cross_subject_node_is_not_readable(self):
        fake = FakeGraphClient(
            node_records={
                "primary-note": {
                    "id": "primary-note",
                    "labels": ["Note"],
                    "properties": {"subject_id": "user:primary", "text": "primary private text"},
                }
            }
        )
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        try:
            _, cookie = self._login_against(base_url, "002", self._password_for("002"))
            status, payload, _ = _json_request(
                base_url,
                "/api/user/graph-memory/node-text?node_id=primary-note",
                cookie=cookie,
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertIn(status, {403, 404}, payload)

    def test_node_text_denylisted_labels_return_403_even_with_raw_fields(self):
        node_records = {}
        for label in ("Claim", "Passage", "Evidence", "Book", "Source"):
            node_records[label.lower()] = {
                "id": label.lower(),
                "labels": [label],
                "properties": {
                    "subject_id": "user:primary",
                    "text": f"{label} raw text",
                    "question": f"{label} raw question",
                    "reply": f"{label} raw reply",
                    "raw_text_available": True,
                    "visibility": "raw_allowed",
                },
            }
        fake = FakeGraphClient(node_records=node_records)
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        try:
            _, cookie = self._login_against(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
            for node_id in sorted(node_records):
                with self.subTest(node_id=node_id):
                    status, payload, _ = _json_request(
                        base_url,
                        f"/api/user/graph-memory/node-text?node_id={node_id}",
                        cookie=cookie,
                    )
                    self.assertEqual(status, 403, payload)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

    def test_node_text_session_returns_current_subject_full_conversation(self):
        fake = FakeGraphClient(
            node_records={
                "session-readable": {
                    "id": "session-readable",
                    "labels": ["Session"],
                    "properties": {
                        "subject_id": "user:primary",
                        "title": "会话摘要 · 2026-05-24",
                        "question": "用户完整问题：我当时具体说了什么？",
                        "reply": "Agent full reply: this is the complete feedback body.",
                        "text": "SHOULD_NOT_WIN_WHEN_QA_EXISTS",
                    },
                }
            }
        )
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        try:
            _, cookie = self._login_against(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
            status, payload, _ = _json_request(
                base_url,
                "/api/user/graph-memory/node-text?node_id=session-readable",
                cookie=cookie,
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("text_kind"), "conversation", payload)
        self.assertEqual(payload.get("content_mode"), "conversation", payload)
        self.assertIn("用户说", payload.get("text") or "")
        self.assertIn("用户完整问题：我当时具体说了什么？", payload.get("text") or "")
        self.assertIn("Agent 回复", payload.get("text") or "")
        self.assertIn("Agent full reply: this is the complete feedback body.", payload.get("text") or "")
        self.assertNotIn("SHOULD_NOT_WIN_WHEN_QA_EXISTS", payload.get("text") or "")

    def test_public_graph_memory_still_does_not_inline_session_question_or_reply(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "session-public",
                    "labels": ["Session"],
                    "properties": {
                        "subject_id": "user:primary",
                        "title": "浼氳瘽鎽樿 路 2026-05-24",
                        "question": "SECRET_INLINE_QUESTION",
                        "reply": "SECRET_INLINE_REPLY",
                    },
                }
            ]
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["sessions"]})
        serialized = json.dumps(payload, ensure_ascii=False)

        self.assertEqual(payload.get("ok"), True, payload)
        self.assertIn("raw_text_available", serialized)
        self.assertNotIn("SECRET_INLINE_QUESTION", serialized)
        self.assertNotIn("SECRET_INLINE_REPLY", serialized)

    def test_public_session_nodes_expose_theme_without_inline_conversation(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "session-theme",
                    "labels": ["Session"],
                    "properties": {
                        "subject_id": "user:primary",
                        "title": "浼氳瘽鎽樿 路 2026-05-24",
                        "question": "我最近很空虚，也想复盘自己的情绪模式。",
                        "reply": "可以从内心状态和自我解析两个角度看。",
                    },
                }
            ]
        )
        backend._new_neo4j_client = lambda: fake

        payload = backend.user_graph_memory(_ctx("001", "user:primary", self.data_root), {"view": ["sessions"]})
        node = payload["nodes"][0]
        serialized = json.dumps(payload, ensure_ascii=False)

        self.assertIn(node.get("display_theme"), {"内心空虚", "自我解析"})
        self.assertIn("display_theme", node.get("properties") or {})
        self.assertNotIn("我最近很空虚", serialized)
        self.assertNotIn("可以从内心状态", serialized)

    def test_user_records_returns_subject_scoped_session_history_with_messages(self):
        fake = FakeGraphClient(
            nodes=[
                {
                    "id": "session-readable",
                    "labels": ["Session"],
                    "properties": {
                        "subject_id": "user:primary",
                        "title": "会话摘要 · 2026-05-24",
                        "question": "用户完整问题",
                        "reply": "Agent 完整回复",
                        "created_at": "2026-05-24T10:15:25.123456+00:00",
                        "updated_at": "2026-05-24T10:16:26.789Z",
                    },
                },
                {
                    "id": "session-other",
                    "labels": ["Session"],
                    "properties": {
                        "subject_id": "user:002",
                        "question": "OTHER_USER_QUESTION",
                        "reply": "OTHER_USER_REPLY",
                    },
                },
            ]
        )
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        try:
            _, cookie = self._login_against(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
            status, payload, _ = _json_request(base_url, "/api/user/records", cookie=cookie)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("subject_id"), "user:primary")
        items = payload.get("items") or []
        self.assertEqual(len(items), 1, payload)
        item = items[0]
        self.assertEqual(item.get("graph_node_id"), "session-readable")
        from datetime import datetime
        expected_local_date = datetime.fromisoformat('2026-05-24T10:16:26.789+00:00').astimezone().strftime('%Y-%m-%d %H:%M:%S')
        self.assertEqual(item.get("date"), expected_local_date)
        self.assertEqual([message.get("role") for message in item.get("messages") or []], ["user", "assistant"])
        self.assertIn("用户完整问题", json.dumps(item, ensure_ascii=False))
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("OTHER_USER_QUESTION", serialized)
        self.assertNotIn("OTHER_USER_REPLY", serialized)

    def test_node_text_feedback_returns_user_feedback_without_session_reply_fields(self):
        forbidden_values = {
            "FORBIDDEN_QUESTION",
            "FORBIDDEN_REPLY",
            "FORBIDDEN_CONTENT",
            "FORBIDDEN_RAW_TEXT",
            "FORBIDDEN_FULL_TEXT",
        }
        fake = FakeGraphClient(
            node_records={
                "feedback-safe": {
                    "id": "feedback-safe",
                    "labels": ["Feedback"],
                    "properties": {
                        "subject_id": "user:primary",
                        "summary": "SAFE_FEEDBACK_SUMMARY",
                        "feedback": "SAFE_FEEDBACK_DETAIL",
                        "description": "SAFE_FEEDBACK_DESCRIPTION",
                        "reason": "SAFE_FEEDBACK_REASON",
                        "note": "SAFE_FEEDBACK_NOTE",
                        "text": "SAFE_FEEDBACK_TEXT",
                        "question": "FORBIDDEN_QUESTION",
                        "reply": "FORBIDDEN_REPLY",
                        "content": "FORBIDDEN_CONTENT",
                        "raw_text": "FORBIDDEN_RAW_TEXT",
                        "full_text": "FORBIDDEN_FULL_TEXT",
                    },
                },
                "feedback-unsafe-only": {
                    "id": "feedback-unsafe-only",
                    "labels": ["Feedback"],
                    "properties": {
                        "subject_id": "user:primary",
                        "question": "FORBIDDEN_QUESTION",
                        "reply": "FORBIDDEN_REPLY",
                        "content": "FORBIDDEN_CONTENT",
                        "raw_text": "FORBIDDEN_RAW_TEXT",
                        "full_text": "FORBIDDEN_FULL_TEXT",
                    },
                },
            }
        )
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        try:
            _, cookie = self._login_against(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
            status, payload, _ = _json_request(
                base_url,
                "/api/user/graph-memory/node-text?node_id=feedback-safe",
                cookie=cookie,
            )
            empty_status, empty_payload, _ = _json_request(
                base_url,
                "/api/user/graph-memory/node-text?node_id=feedback-unsafe-only",
                cookie=cookie,
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("text"), "SAFE_FEEDBACK_DETAIL", payload)
        self.assertEqual(payload.get("content_mode"), "feedback", payload)
        self.assertEqual(payload.get("text_kind"), "feedback", payload)
        serialized = json.dumps(payload, ensure_ascii=False)
        for value in forbidden_values:
            self.assertNotIn(value, serialized)

        self.assertEqual(empty_status, 200, empty_payload)
        self.assertEqual(empty_payload.get("text_status"), "empty", empty_payload)
        empty_serialized = json.dumps(empty_payload, ensure_ascii=False)
        for value in forbidden_values:
            self.assertNotIn(value, empty_serialized)

    def test_node_text_allowlisted_node_returns_truncated_text(self):
        long_text = "鍛界悊鏁寸悊姝ｆ枃" * 1300
        fake = FakeGraphClient(
            node_records={
                "summary-allowed": {
                    "id": "summary-allowed",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "display_title": "闀挎湡鎽樿 路 浜嬩笟",
                        "summary": long_text,
                    },
                }
            }
        )
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        try:
            _, cookie = self._login_against(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
            status, payload, _ = _json_request(
                base_url,
                "/api/user/graph-memory/node-text?node_id=summary-allowed",
                cookie=cookie,
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"), payload)
        self.assertLessEqual(len(str(payload.get("text") or "")), mingli_server.GRAPH_MEMORY_RAW_TEXT_LIMIT)
        self.assertTrue(payload.get("truncated"), payload)
        self.assertEqual(payload.get("text_status"), "ready", payload)
        self.assertEqual(payload.get("content_mode"), "summary", payload)
        self.assertIn("safe_message", payload)
        self.assertNotIn(long_text, json.dumps(payload, ensure_ascii=False))

    def test_node_text_empty_allowlisted_node_returns_safe_fallback(self):
        fake = FakeGraphClient(
            node_records={
                "empty-note": {
                    "id": "empty-note",
                    "labels": ["Note"],
                    "properties": {
                        "subject_id": "user:primary",
                        "text": "",
                        "content": "???? mojibake marker",
                    },
                }
            }
        )
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        try:
            _, cookie = self._login_against(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
            status, payload, _ = _json_request(
                base_url,
                "/api/user/graph-memory/node-text?node_id=empty-note",
                cookie=cookie,
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("text_status"), "empty", payload)
        self.assertEqual(payload.get("content_mode"), "original", payload)
        self.assertTrue(str(payload.get("safe_message") or "").strip(), payload)
        self.assertEqual(payload.get("text"), payload.get("safe_message"), payload)

    def test_node_text_cleans_internal_tokens_from_allowlisted_text(self):
        fake = FakeGraphClient(
            node_records={
                "summary-clean": {
                    "id": "summary-clean",
                    "labels": ["MemorySummary"],
                    "properties": {
                        "subject_id": "user:primary",
                        "summary": "BirthProfile user:primary ResponseStyle ModeOrderPreference 05ebbe88260dfe2f ???? mojibake marker",
                    },
                }
            }
        )
        _, httpd, thread, base_url = self._start_fake_neo4j_server(fake)
        try:
            _, cookie = self._login_against(base_url, "001", mingli_server.DEFAULT_PRIMARY_USER_PASSWORD)
            status, payload, _ = _json_request(
                base_url,
                "/api/user/graph-memory/node-text?node_id=summary-clean",
                cookie=cookie,
            )
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

        self.assertEqual(status, 200, payload)
        serialized = json.dumps(payload, ensure_ascii=False)
        for forbidden in ("BirthProfile", "user:primary", "ResponseStyle", "ModeOrderPreference", "05ebbe88260dfe2f", "????", "mojibake marker"):
            self.assertNotIn(forbidden, serialized)
        self.assertIn("命主资料", serialized)
        self.assertIn("001 用户", serialized)
        self.assertIn("表达风格", serialized)

    def test_graph_memory_action_readonly_rejects_before_node_write_helper(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        ctx = mingli_server.UserContext(
            user_id="002",
            subject_id="user:002",
            data_dir=self.data_root / "users" / "002",
            journal_path=self.data_root / "users" / "002" / "journal.json",
        )

        fake = FakeGraphClient(
            node_records={
                "node-123": {
                    "id": "node-123",
                    "labels": ["MemorySummary"],
                    "properties": {"subject_id": "user:002", "summary": "existing"},
                }
            }
        )
        backend._new_neo4j_client = lambda: fake

        def fail_if_called(*args, **kwargs):
            raise AssertionError("readonly graph_memory_action must not call node write helper")

        backend._apply_graph_memory_node_action = fail_if_called

        with self.assertRaises(mingli_server.ClientError) as raised:
            backend.graph_memory_action(ctx, _readonly_action_body("update_note"))

        self.assertEqual(raised.exception.status, 403)
        self.assertEqual(fake.writes, [])

    def test_backfill_dry_run_is_subject_scoped_and_does_not_write(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        ctx = _ctx("002", "user:002", self.data_root)
        fake = FakeGraphClient(
            node_records={
                "node-1": {
                    "id": "node-1",
                    "labels": ["MemorySummary"],
                    "properties": {"subject_id": "user:002", "summary": "dry run summary"},
                }
            }
        )
        backend._new_neo4j_client = lambda: fake
        method = self._find_backfill_method(backend)
        source = inspect.getsource(method)
        self.assertIn("subject_id", source)
        self.assertIn("dry_run", source)

        self._call_backfill_dry_run(method, fake, ctx)

        self.assertEqual(fake.writes, [])
        operations = [*fake.reads, *fake.writes]
        self.assertTrue(operations, "Backfill dry-run should inspect subject-scoped graph nodes")
        for item in operations:
            self.assertIn("subject_id", item["cypher"])
            self.assertEqual(item["parameters"].get("subject_id"), "user:002")

    def test_backfill_apply_reports_actual_updated_count(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=False)
        backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
        ctx = _ctx("001", "user:primary", self.data_root)

        class FakeClient(FakeGraphClient):
            def run_write(self, cypher, parameters=None):
                self.writes.append({"cypher": cypher, "parameters": parameters or {}})
                return {"ok": True, "records": [{"updated": 0}], "skipped": False, "counters": {"properties_set": 0}}

        fake = FakeClient(
            node_records={
                "node-1": {
                    "id": "node-1",
                    "labels": ["MemorySummary"],
                    "properties": {"subject_id": "user:primary", "summary": "already current"},
                }
            }
        )
        backend._new_neo4j_client = lambda: fake

        result = backend.graph_memory_backfill_display(ctx, dry_run=False, limit=20)

        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["candidate_count"], 1)
        self.assertEqual(result["properties_set"], 0)
        self.assertIn("content_mode", fake.writes[0]["cypher"])
        self.assertEqual(fake.writes[0]["parameters"]["rows"][0]["content_mode"], "summary")

    def test_propose_correction_is_readonly_before_body_validation_and_audit_is_safe(self):
        backend = mingli_server.MingliBackend(Path(os.getenv("DESTINY_PROJECT_ROOT", str(Path(__file__).resolve().parents[2] / "agent"))), mock=True)
        ctx = mingli_server.UserContext(
            user_id="001",
            subject_id="user:primary",
            data_dir=self.data_root / "users" / "001",
            journal_path=self.data_root / "users" / "001" / "journal.json",
        )

        with self.assertRaises(mingli_server.ClientError) as raised:
            backend.graph_memory_action(
                ctx,
                {
                    "action": "propose_correction",
                    "correction": "SECRET_CORRECTION_VALUE",
                    "reason": "SECRET_REASON_VALUE",
                    "text": "SECRET_TEXT_VALUE",
                    "summary": "SECRET_SUMMARY_VALUE",
                    "title": "SECRET_TITLE_VALUE",
                },
            )

        self.assertEqual(raised.exception.status, 403)
        audit_path = self.data_root / "users" / "001" / "graph-memory-audit.jsonl"
        for record in _audit_records(audit_path):
            _assert_no_sensitive_action_payload(self, record)

    def test_frontend_does_not_contain_manual_claim_or_legacy_node_ui(self):
        html = FRONTEND_PATH.read_text(encoding="utf-8")

        self.assertNotIn("Manual Claim", html)
        self.assertNotIn("鎵嬪姩璁板繂", html)
        self.assertNotIn("鏂板鎵嬪姩", html)
        self.assertNotIn('"/api/user/graph-memory/node"', html)
        self.assertNotIn("'/api/user/graph-memory/node'", html)

    def test_frontend_archive_readonly_dom_has_no_graph_memory_action_controls(self):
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
            with self.subTest(token=token):
                self.assertNotIn(token, html)


    def test_frontend_uses_display_contract_instead_of_technical_title_fallbacks(self):
        html = FRONTEND_PATH.read_text(encoding="utf-8")
        title_body = _js_function_body(html, "nodeTitle")
        display_type_body = _js_function_body(html, "nodeDisplayType")
        counts_body = _js_function_body(html, "graphCounts")

        self.assertIn("display_title", title_body)
        self.assertIn("display_type", display_type_body)
        self.assertNotIn("nodeId(node)", title_body)
        self.assertNotIn("nodeLabels(node).join", title_body)
        self.assertIn("nodeDisplayType(node)", counts_body)
        self.assertNotIn("nodeLabels(node)[0]", counts_body)
        self.assertIn("graphSearchForm", html)

    def test_frontend_auto_loads_current_node_text_without_technical_info(self):
        html = FRONTEND_PATH.read_text(encoding="utf-8")
        fetch_body = _js_function_body(html, "fetchGraphNodeText")
        ensure_body = _js_function_body(html, "ensureSelectedGraphNodeText")

        self.assertNotIn("renderNodeTechInfo", html)
        self.assertNotIn("graph-tech-info", html)
        self.assertNotIn("技术信息", html)
        self.assertNotIn("鏌ョ湅姝ｆ枃", html)
        self.assertIn("摘要视图", html)
        self.assertIn("完整对话正文", html)
        self.assertIn("完整对话正文", html)
        self.assertNotIn("默认隐藏核心正文和原始会话全文", html)
        self.assertIn("摘要首句", html)
        self.assertIn("nodeTextCache", html)
        self.assertIn("nodeTextRequestSeq", html)
        self.assertIn("graphNodeTextCacheKey", html)
        self.assertIn("isCurrentGraphNodeTextRequest", html)
        self.assertIn("nodes.length", html)
        self.assertIn("selectedGraphNode()", fetch_body)
        self.assertIn("graphNodeTextCacheKey(id)", fetch_body)
        self.assertIn("nodeTextCache[cacheKey]", fetch_body)
        self.assertIn("nodeRawTextAvailable(node)", ensure_body)
        self.assertIn("fetchGraphNodeText(false)", ensure_body)
        self.assertNotIn("graphMemoryNodes().forEach", fetch_body)
        self.assertNotIn("graphMemoryNodes()", fetch_body)
        self.assertNotIn("graphMemoryNodes()", ensure_body)
        self.assertIsNone(re.search(r"graphMemoryNodes\(\)[\s\S]{0,500}node-text", html))
        self.assertNotIn("slice(0, 36)", html)
        self.assertNotIn("slice(0, 36)", html)

    def test_frontend_sessions_view_uses_theme_workbench_and_records_api(self):
        html = FRONTEND_PATH.read_text(encoding="utf-8")
        archive_body = _js_function_body(html, "renderArchiveGraphPage")
        bind_body = _js_function_body(html, "bindArchiveGraphPage")
        records_body = _js_function_body(html, "loadRecords")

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
            with self.subTest(token=token):
                self.assertIn(token, html)
        self.assertIn("renderSessionThemeWorkbench(nodes)", archive_body)
        self.assertIn("data-session-theme", bind_body)
        self.assertIn("/api/user/records", records_body)

    def test_frontend_archive_uses_clustered_v2_canvas_limits_and_full_lists(self):
        html = FRONTEND_PATH.read_text(encoding="utf-8")
        graph_body = _js_function_body(html, "renderArchiveGraphMap")
        index_body = _js_function_body(html, "renderArchiveNodeIndex")
        edge_body = _js_function_body(html, "renderArchiveEdgeList")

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
            "灞曠ず鍏宠仈",
            "archive-edge-role",
        ):
            with self.subTest(token=token):
                self.assertIn(token, html)

        self.assertIn("visibleGraphNodes(nodes)", graph_body)
        self.assertIn("visibleGraphEdges(edges, visibleNodeIds)", graph_body)
        self.assertNotIn("nodes.slice(", graph_body)
        self.assertNotIn("edges.slice(", graph_body)
        self.assertIn("clusteredGraphNodes(nodes)", index_body)
        self.assertNotIn("slice(0,", index_body)
        self.assertNotIn("edges.slice(", edge_body)


if __name__ == "__main__":
    unittest.main()

