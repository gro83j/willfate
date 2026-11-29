"""Isolated lane: no npm, charts, network or LLM. Real Node lane is opt-in."""
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from fortune_agents import chart_runtime as runtime
from fortune_agents import divination_snapshot as snapshot


def _probe(tmp_path, version="2.6.1"):
    return {
        "versions": {"taibu-mcp": "3.5.0", "taibu-core": "3.5.0", "iztro": version},
        "paths": {"taibu-mcp": str(tmp_path / "node_modules/taibu-mcp/dist/index.js"),
                  "taibu-core": str(tmp_path / "node_modules/taibu-core/dist/mcp/index.js"),
                  "iztro": str(tmp_path / "node_modules/iztro/lib/index.js")},
    }


def test_missing_runtime_never_launches_npx(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Missing local runtime must fail before launching any process")
    monkeypatch.setattr(runtime.subprocess, "run", forbidden)
    with pytest.raises(runtime.ChartRuntimeError, match="ERR_CHART_RUNTIME_MISSING"):
        runtime.resolve_chart_runtime(tmp_path)


@pytest.mark.parametrize("version", ["2.5.8", "2.6.0", "2.6.2"])
def test_actual_wrong_version_rejected_not_relabelled(tmp_path, monkeypatch, version):
    data = _probe(tmp_path, version)
    monkeypatch.setattr(runtime, "inspect_chart_runtime", lambda *a, **k: data)
    with pytest.raises(runtime.ChartRuntimeError, match="ERR_CHART_RUNTIME_VERSION") as error:
        runtime.resolve_chart_runtime(tmp_path)
    assert error.value.engine_versions["iztro"] == version


def test_local_command_uses_probed_entry_and_real_versions(tmp_path, monkeypatch):
    data = _probe(tmp_path)
    monkeypatch.setattr(runtime, "inspect_chart_runtime", lambda *a, **k: data)
    resolved = runtime.resolve_chart_runtime(tmp_path)
    assert resolved.command == "node"
    assert resolved.args == [data["paths"]["taibu-mcp"]]
    assert resolved.engine_versions["iztro"] == "2.6.1"
    assert resolved.engine_versions["taibu-core"] == "3.5.0"


def test_probe_failure_is_explicit(tmp_path, monkeypatch):
    (tmp_path / "node_modules/taibu-mcp").mkdir(parents=True)
    monkeypatch.setattr(runtime.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout="", stderr="Cannot find module iztro"))
    with pytest.raises(runtime.ChartRuntimeError, match="ERR_CHART_RUNTIME_PROBE"):
        runtime.inspect_chart_runtime(tmp_path)


@pytest.mark.parametrize("result", ["{}", "not json", '{"versions": null}'])
def test_malformed_probe_cannot_report_success(tmp_path, monkeypatch, result):
    (tmp_path / "node_modules/taibu-mcp").mkdir(parents=True)
    monkeypatch.setattr(runtime.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=result, stderr=""))
    with pytest.raises(runtime.ChartRuntimeError, match="ERR_CHART_RUNTIME_PROBE"):
        runtime.resolve_chart_runtime(tmp_path)


def test_failure_metadata_does_not_invent_runtime_version():
    metadata = snapshot.dynamic_repair_failure_metadata("明年的应期", {},
        stage="preflight", target_source="question",
        moment=datetime(2026, 9, 16, 12, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert metadata["taibu"] == {"package": "unknown", "version": "unknown"}


def test_snapshot_runtime_failure_does_not_claim_upgrade_or_touch_birth(monkeypatch):
    profile = {"gender": "女", "gregorian_birth": "2000年8月16日 03:00"}
    before = deepcopy(profile)
    def unavailable():
        raise runtime.ChartRuntimeError("ERR_CHART_RUNTIME_MISSING: install local runtime")
    monkeypatch.setattr(snapshot, "resolve_chart_runtime", unavailable)
    monkeypatch.setattr(snapshot, "StdioMcpClient", lambda *a, **k: pytest.fail("No fallback"))
    result = snapshot.build_divination_snapshot("奇门", profile,
        moment=datetime(2026, 9, 16, 12, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert result["ok"] is False
    assert result["engine_versions"] == {}
    assert any("ERR_CHART_RUNTIME_MISSING" in item.get("error", "")
               for item in result["tools"].values())
    assert profile == before


def test_snapshot_reports_resolved_versions_and_launches_local_command(tmp_path, monkeypatch):
    data = _probe(tmp_path)
    monkeypatch.setattr(runtime, "inspect_chart_runtime", lambda *a, **k: data)
    resolved = runtime.resolve_chart_runtime(tmp_path)
    monkeypatch.setattr(snapshot, "resolve_chart_runtime", lambda: resolved)
    calls = []
    class Client:
        def __init__(self, command, args, **kwargs):
            calls.append((command, args))
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
    monkeypatch.setattr(snapshot, "StdioMcpClient", Client)
    monkeypatch.setattr(snapshot, "_call_tool_raw", lambda *a: ({}, ""))
    result = snapshot.build_divination_snapshot("奇门", moment=datetime(
        2026, 9, 16, 12, tzinfo=ZoneInfo("Asia/Shanghai")))
    assert calls == [("node", resolved.args)]
    assert result["engine_versions"] == resolved.engine_versions


@pytest.mark.skipif(os.getenv("WILLFATE_CHART_RUNTIME_INTEGRATION") != "1",
                    reason="Main-agent-only installed runtime lane")
def test_installed_runtime_and_anonymous_iztro_regressions():
    resolved = runtime.resolve_chart_runtime()
    result = subprocess.run(["node", str(Path(__file__).with_name("chart_runtime_compare.cjs")),
        resolved.paths["iztro"], resolved.paths["taibu-core"]],
        capture_output=True, text=True, encoding="utf-8", timeout=60, check=True)
    report = json.loads(result.stdout)
    assert report["version"] == "2.6.1"
    assert all(report["checks"].values()), report


@pytest.mark.skipif(os.getenv("WILLFATE_CHART_RUNTIME_INTEGRATION") != "1",
                    reason="Main-agent-only real MCP smoke lane")
def test_local_mcp_handshake_and_anonymous_chart():
    resolved = runtime.resolve_chart_runtime()
    class ObservedClient(snapshot.StdioMcpClient):
        def initialize(self):
            payload = super().initialize()
            self.server_info = payload["result"]["serverInfo"]
            return payload
    with ObservedClient(resolved.command, resolved.args, timeout=90) as client:
        assert client.server_info["version"] == resolved.engine_versions["taibu-mcp"]
        data, error = snapshot._call_tool_raw(client, "ziwei_horoscope", {
            "gender": "female", "birthYear": 2000, "birthMonth": 8, "birthDay": 16,
            "birthHour": 3, "birthMinute": 0, "calendarType": "solar",
            "targetDate": "2025-03-26", "detailLevel": "full",
        })
    assert not error, error
    assert isinstance(data, dict) and data


@pytest.mark.skipif(os.getenv("WILLFATE_CHART_RUNTIME_INTEGRATION") != "1",
                    reason="Main-agent-only Node resolution lane")
def test_node_probe_detects_core_nested_old_iztro(tmp_path):
    # No npm install: a tiny filesystem fixture exposes wrong top-level-only probes.
    modules = tmp_path / "node_modules"
    files = {
        "taibu-mcp/package.json": {"name": "taibu-mcp", "version": "3.5.0",
                                   "bin": {"taibu-mcp": "dist/index.js"}},
        "taibu-core/package.json": {"name": "taibu-core", "version": "3.5.0",
                                    "exports": {"./mcp": "./dist/mcp/index.js"}},
        "iztro/package.json": {"name": "iztro", "version": "2.6.1", "main": "index.js"},
        "taibu-core/node_modules/iztro/package.json": {
            "name": "iztro", "version": "2.5.8", "main": "index.js"},
    }
    for name, data in files.items():
        file = modules / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(data), encoding="utf-8")
    for name in ["taibu-mcp/dist/index.js", "taibu-core/dist/mcp/index.js",
                 "taibu-core/dist/domains/ziwei/shared.js", "iztro/index.js",
                 "taibu-core/node_modules/iztro/index.js"]:
        file = modules / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("throw new Error('Probe must never execute chart code');", encoding="utf-8")
    observed = runtime.inspect_chart_runtime(tmp_path)
    assert observed["versions"]["iztro"] == "2.5.8"
    assert Path(observed["paths"]["iztro"]) == modules / "taibu-core/node_modules/iztro/index.js"
    with pytest.raises(runtime.ChartRuntimeError, match="actual=2.5.8"):
        runtime.resolve_chart_runtime(tmp_path)
