from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
CLI_PATH = REPO_ROOT / "willfate_cli.py"


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    wf_home = tmp_path / "wf_home"
    user_home = tmp_path / "user_home"
    user_home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["WILLFATE_HOME"] = str(wf_home)
    env["DESTINY_BASE_DIR"] = str(wf_home)
    env["DESTINY_BOOKS_DIR"] = str(wf_home / "books")
    env["DESTINY_MEMORY_DIR"] = str(wf_home / "memory_store")
    env["DESTINY_ACCOUNTS_ROOT"] = str(wf_home / "memory_store" / "accounts")
    env["HOME"] = str(user_home)
    env["USERPROFILE"] = str(user_home)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def test_zero_to_one_coldstart_ingest_warmstart_and_reading_calibration(tmp_path, monkeypatch):
    wf_home = tmp_path / "wf_home"
    monkeypatch.setenv("WILLFATE_HOME", str(wf_home))
    monkeypatch.setenv("DESTINY_BASE_DIR", str(wf_home))
    monkeypatch.setenv("DESTINY_BOOKS_DIR", str(wf_home / "books"))
    monkeypatch.setenv("DESTINY_MEMORY_DIR", str(wf_home / "memory_store"))
    monkeypatch.setenv("DESTINY_ACCOUNTS_ROOT", str(wf_home / "memory_store" / "accounts"))

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    import willfate_cli
    from fortune_agents.unified_mcp import handle_mcp_message

    # 1. Cold start on brand-new user home
    ws_cold = handle_mcp_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "willfate_warmstart", "arguments": {}},
    })
    cold_data = json.loads(ws_cold["result"]["content"][0]["text"])
    assert cold_data["is_cold_start"] is True
    assert cold_data["facts_present"] is False
    assert "首次使用冷启动" in cold_data["content"]

    # 2. User provides synthetic birth & career facts -> ingest
    ingest_res = handle_mcp_message({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "willfate_profile_ingest",
            "arguments": {
                "facts": [
                    {"kind": "stable_fact", "content": "现居西安，从事软件研发，计划明年晋升技术骨干", "tags": "career"},
                    {"kind": "preference", "content": "偏好结构清晰、少术语堆砌的解读风格", "tags": "style"},
                ],
                "ledgerEntries": [
                    {"category": "基础资料", "content": "林知行，男，1996-05-18 14:20 生于西安"},
                ],
                "openQuestions": ["出生分钟待与父母二次确认"],
                "profilePatch": {
                    "name": "林知行",
                    "gender": "男",
                    "birth_place": "西安",
                    "gregorian_birth": "1996-05-18 14:20",
                    "true_solar_time": "14:20",
                    "bazi": "丙子 癸巳 乙卯 癸未",
                },
                "psychologicalProfile": "沟通偏好：先给结论，重视可执行动作。",
            },
        },
    })
    ing_data = json.loads(ingest_res["result"]["content"][0]["text"])
    assert len(ing_data["added"]) == 2

    # 3. Warm start now reflects the user's accumulated profile & open questions
    ws_warm = handle_mcp_message({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "willfate_warmstart", "arguments": {}},
    })
    warm_data = json.loads(ws_warm["result"]["content"][0]["text"])
    assert warm_data["is_cold_start"] is False
    assert warm_data["facts_present"] is True
    assert warm_data["psych_present"] is True
    assert warm_data["pending_count"] == 1
    assert "林知行" in warm_data["content"]

    # 4. Hybrid memory search finds the ingested memory
    srch_res = handle_mcp_message({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "willfate_memory_search", "arguments": {"query": "技术骨干 晋升", "scope": "memory"}},
    })
    srch_data = json.loads(srch_res["result"]["content"][0]["text"])
    assert srch_data["count"] >= 1
    assert any("技术骨干" in h["snippet"] for h in srch_data["hits"])

    # 5. Log reading & post-hoc calibration
    log_res = handle_mcp_message({
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {
            "name": "willfate_reading_log",
            "arguments": {
                "action": "create",
                "topic": "年度事业晋升",
                "question": "明年晋升窗口如何？",
                "chartSources": ["primary_bazi", "primary_ziwei"],
                "conclusion": "下半年官印相生，晋升把握中等偏强。",
                "confidence": "medium",
                "timingWindow": "秋季立秋至寒露前后",
                "checkpoints": ["年中绩效评定结果"],
            },
        },
    })
    log_data = json.loads(log_res["result"]["content"][0]["text"])
    assert log_data["ok"] is True

    cal_res = handle_mcp_message({
        "jsonrpc": "2.0",
        "id": 6,
        "method": "tools/call",
        "params": {
            "name": "willfate_reading_log",
            "arguments": {
                "action": "calibrate",
                "file": log_data["file"],
                "originalJudgment": "秋季立秋至寒露窗口晋升",
                "actualOutcome": "9 月正式通过晋升答辩",
                "reasonForDiff": "窗口吻合",
            },
        },
    })
    assert json.loads(cal_res["result"]["content"][0]["text"])["ok"] is True
    assert willfate_cli.main(["doctor", "--json"]) in (0, 2)


def test_reading_ledger_rejects_path_traversal(tmp_path):
    from fortune_agents.reading_ledger import calibrate_reading
    with pytest.raises(ValueError):
        calibrate_reading(
            file="../outside.md",
            original_judgment="a",
            actual_outcome="b",
            home=tmp_path,
        )


def test_multi_host_setup_installs_all_6_hosts_and_working_shim(tmp_path):
    env = _isolated_env(tmp_path)
    res = subprocess.run(
        [sys.executable, str(CLI_PATH), "setup", "--host", "all", "--json"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=True,
    )
    payload = json.loads(res.stdout)
    assert len(payload["skills"]) == 12  # 6 hosts * 2 skills
    user_home = Path(env["HOME"])
    expected_dirs = [
        user_home / ".claude" / "skills" / "willfate" / "SKILL.md",
        user_home / ".codex" / "skills" / "willfate-fortune-router" / "SKILL.md",
        user_home / ".gemini" / "antigravity" / "skills" / "willfate" / "SKILL.md",
        user_home / ".workbuddy" / "skills" / "willfate-fortune-router" / "SKILL.md",
        user_home / ".cursor" / "skills" / "willfate" / "SKILL.md",
        user_home / ".dsh" / "skills" / "willfate-fortune-router" / "references" / "domain-rules.md",
    ]
    for path in expected_dirs:
        assert path.is_file(), f"Missing installed skill file: {path}"

    # Verify cross-directory shim works when cwd is an unrelated empty folder
    shim = Path(payload["init"]["shim"])
    assert shim.is_file()
    outside_cwd = tmp_path / "outside_dir"
    outside_cwd.mkdir()
    shim_run = subprocess.run(
        [sys.executable, str(shim), "--version"],
        cwd=str(outside_cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=True,
    )
    assert shim_run.stdout.strip() == "0.1.0"


def test_unified_mcp_stdio_server_lists_22_tools_and_caches_chart(tmp_path):
    env = _isolated_env(tmp_path)
    proc = subprocess.Popen(
        [sys.executable, str(CLI_PATH), "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ]
        if os.getenv("WILLFATE_CHART_RUNTIME_INTEGRATION") == "1":
            reqs.append({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "bazi",
                    "arguments": {
                        "gender": "male",
                        "birthYear": 1996,
                        "birthMonth": 5,
                        "birthDay": 18,
                        "birthHour": 14,
                        "birthMinute": 20,
                        "birthPlace": "西安",
                        "longitude": 108.9398,
                        "saveAs": "primary_bazi",
                    },
                },
            })

        for r in reqs:
            proc.stdin.write((json.dumps(r, ensure_ascii=False) + "\n").encode("utf-8"))
        proc.stdin.flush()
        proc.stdin.close()

        out_lines = [
            json.loads(line.decode("utf-8"))
            for line in proc.stdout.read().splitlines()
            if line.strip()
        ]
        proc.wait(timeout=30)

        init_resp = next(x for x in out_lines if x.get("id") == 1)
        assert init_resp["result"]["protocolVersion"] == "2024-11-05"

        list_resp = next(x for x in out_lines if x.get("id") == 2)
        tools = list_resp["result"]["tools"]
        assert len(tools) == 22
        tool_names = {t["name"] for t in tools}
        for must_have in ("willfate_warmstart", "willfate_profile_ingest", "willfate_memory_search", "willfate_reading_log", "bazi", "ziwei", "qimen", "astrology_advanced"):
            assert must_have in tool_names

        if os.getenv("WILLFATE_CHART_RUNTIME_INTEGRATION") == "1":
            bazi_resp = next(x for x in out_lines if x.get("id") == 3)
            assert not bazi_resp["result"].get("isError")
            cached_md = Path(env["WILLFATE_HOME"]) / "charts" / "primary_bazi.md"
            cached_json = Path(env["WILLFATE_HOME"]) / "charts" / "primary_bazi.json"
            assert cached_md.is_file() and cached_json.is_file()
    finally:
        if proc.poll() is None:
            proc.kill()
