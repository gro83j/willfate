from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from .config import default_home_dir


TRUE_VALUES = {"1", "true", "yes", "y", "on"}
CODEX_PROVIDERS = {"codex-local", "codex"}
CODEX_ACTIVE_MARKERS = (
    "CODEX_THREAD_ID",
    "CODEX_SESSION_ID",
    "CODEX_CONVERSATION_ID",
    "CODEX_RUN_ID",
    "CODEX_TASK_ID",
    "CODEX_ACTIVE",
    "CODEX_CLI_SESSION",
)
NESTED_CODEX_ALLOW_ENVS = ("MINGLI_ALLOW_NESTED_CODEX", "DESTINY_ALLOW_NESTED_CODEX")


def _env_truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in TRUE_VALUES


def _active_codex_markers() -> dict[str, str]:
    markers: dict[str, str] = {}
    for name in CODEX_ACTIVE_MARKERS:
        value = os.getenv(name, "").strip()
        if value:
            markers[name] = value
    return markers


def llm_nested_risk(provider: str | None = None) -> dict[str, Any]:
    selected_provider = (provider or os.getenv("DESTINY_LLM_PROVIDER", "codex-local")).strip().lower()
    active_markers = _active_codex_markers()
    allowed = any(_env_truthy(name) for name in NESTED_CODEX_ALLOW_ENVS)
    uses_codex = selected_provider in CODEX_PROVIDERS
    blocked = uses_codex and bool(active_markers) and not allowed
    return {
        "provider": selected_provider,
        "codex_provider": uses_codex,
        "codex_active_thread_detected": bool(active_markers),
        "codex_active_markers": sorted(active_markers),
        "codex_nested_allowed": allowed,
        "codex_nested_blocked": blocked,
        "nested_codex_blocked": blocked,
        "codex_nested_allow_envs": list(NESTED_CODEX_ALLOW_ENVS),
        "severity": "error" if blocked else "ok",
    }


def pytest_env_hint() -> dict[str, Any]:
    disabled = _env_truthy("PYTEST_DISABLE_PLUGIN_AUTOLOAD")
    return {
        "pytest_disable_plugin_autoload": os.getenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", ""),
        "plugin_autoload_disabled": disabled,
        "severity": "ok" if disabled else "warning",
        "message": (
            "Project tests should be run with PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "
            "to avoid unrelated global pytest plugins."
        ),
        "python_version": sys.version.split()[0],
    }


def _path_status(env_name: str, default_path: str) -> dict[str, Any]:
    raw = os.getenv(env_name, "").strip()
    path = Path(raw or default_path).expanduser()
    return {
        "env": env_name,
        "path": str(path),
        "exists": path.exists(),
        "status": "placeholder",
        "note": "pure-read doctor helper; main CLI should attach live health and coverage details",
    }


def build_doctor_report() -> dict[str, Any]:
    base = default_home_dir()
    memory_dir = Path(os.getenv("DESTINY_MEMORY_DIR", str(base / "memory_store"))).expanduser()
    llm = llm_nested_risk()
    pytest_hint = pytest_env_hint()
    checks = {
        "llm_nested_risk": llm,
        "pytest_env": pytest_hint,
        "neo4j": {
            "status": "placeholder",
            "uri": os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687"),
            "available": None,
            "note": "main CLI should connect graph-health; this helper does not import Neo4j drivers",
        },
        "book_vectors": _path_status("DESTINY_BOOK_DB_PATH", str(memory_dir / "books.db")),
        "memory_vectors": _path_status("DESTINY_MEMORY_DB_PATH", str(memory_dir / "personal_memory.db")),
    }
    return {
        "schema": "destiny_doctor/v1",
        "ok": not llm["codex_nested_blocked"],
        "severity": "error" if llm["codex_nested_blocked"] else "warning",
        "checks": checks,
    }
