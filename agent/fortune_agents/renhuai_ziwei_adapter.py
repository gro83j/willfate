from __future__ import annotations

from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from .ziwei_comparator import RENHUAI_SOURCE, blocked_renhuai_snapshot, canonicalize_ziwei_snapshot


RENHUAI_REPO_URL = "https://github.com/Renhuai123/ziwei-doushu"
RENHUAI_PINNED_COMMIT = "3add64931cc10bcb5ab5696df21ac2fb063ba54d"
RENHUAI_LICENSE = "MIT"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RENHUAI_REPO_PATH = PROJECT_ROOT / "external" / "renhuai-ziwei-doushu"
DEFAULT_RENHUAI_NODE_MODULES = PROJECT_ROOT / "external" / "renhuai-node-runtime" / "node_modules"
RUNNER_PATH = PROJECT_ROOT / "adapters" / "renhuai" / "renhuai_ziwei_runner.cjs"

BRANCHES = ["子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥"]


def renhuai_adapter_health() -> dict[str, Any]:
    """Return side-effect-free readiness for the offline Renhuai adapter."""

    enabled = _enabled("DESTINY_RENHUAI_ZIWEI", default=True)
    repo_path = _configured_path("DESTINY_RENHUAI_ZIWEI_PATH", DEFAULT_RENHUAI_REPO_PATH)
    node_modules = _node_modules_path(repo_path)
    node_bin = _node_bin()
    blockers: list[str] = []
    warnings: list[str] = []

    if not enabled:
        blockers.append("DESTINY_RENHUAI_ZIWEI disabled by environment")
    if not repo_path.exists():
        blockers.append(f"Renhuai repository missing: {repo_path}")
    if repo_path.exists() and not (repo_path / "lib" / "ziwei" / "algorithm.ts").exists():
        blockers.append(f"Renhuai algorithm missing: {repo_path / 'lib' / 'ziwei' / 'algorithm.ts'}")
    if not RUNNER_PATH.exists():
        blockers.append(f"Renhuai runner missing: {RUNNER_PATH}")
    if not node_bin:
        blockers.append("node executable not found")
    if not node_modules:
        blockers.append(
            "Renhuai node runtime missing; run scripts/setup_renhuai_adapter.ps1 to install iztro, lunar-javascript, and typescript."
        )
    else:
        missing_deps = [
            dep
            for dep in ("typescript", "iztro", "lunar-javascript")
            if not (node_modules / dep).exists()
        ]
        if missing_deps:
            blockers.append(f"Renhuai node runtime missing dependencies: {', '.join(missing_deps)}")

    actual_commit = _git_commit(repo_path)
    if actual_commit and actual_commit != RENHUAI_PINNED_COMMIT:
        warnings.append(f"Renhuai commit differs from pinned commit: {actual_commit}")
    elif repo_path.exists() and not actual_commit:
        warnings.append("Renhuai repository commit could not be read")

    status = "blocked" if blockers else "runnable"
    return {
        "key": RENHUAI_SOURCE,
        "name": "Renhuai Ziwei Doushu Offline Adapter",
        "kind": "ziwei-offline",
        "protocol": "node-typescript-offline",
        "status": status,
        "method_status": status,
        "ok": status == "runnable",
        "enabled": enabled,
        "configured": repo_path.exists(),
        "repo_path": str(repo_path),
        "node_modules": str(node_modules or ""),
        "runner": str(RUNNER_PATH),
        "node": str(node_bin or ""),
        "repo_url": RENHUAI_REPO_URL,
        "license": RENHUAI_LICENSE,
        "pinned_commit": RENHUAI_PINNED_COMMIT,
        "actual_commit": actual_commit,
        "facts_available": ["generateChart"] if status == "runnable" else [],
        "blockers": blockers,
        "warnings": warnings,
        "provenance": [
            RENHUAI_REPO_URL,
            f"{RENHUAI_REPO_URL}/commit/{RENHUAI_PINNED_COMMIT}",
            f"{RENHUAI_REPO_URL}/blob/main/LICENSE",
        ],
    }


def run_renhuai_ziwei(facts: dict[str, Any], timeout: int = 30) -> dict[str, Any]:
    """Run Renhuai's local TypeScript chart generator and normalize the result."""

    health = renhuai_adapter_health()
    if health.get("status") != "runnable":
        reason = "; ".join(health.get("blockers", [])) or "Renhuai adapter blocked"
        return _blocked_result(reason, health)

    parsed = _extract_birth_parts(str(facts.get("date", "")), str(facts.get("time", "")))
    if not parsed:
        return _blocked_result("missing birth date or time for Renhuai adapter", health)

    year, month, day, hour, minute = parsed
    gender = _normalize_gender(str(facts.get("gender", "")))
    if not gender:
        return _blocked_result("missing gender for Renhuai adapter", health)

    adjusted_date = date(year, month, day)
    late_zi_adjusted = hour == 23
    if late_zi_adjusted:
        adjusted_date += timedelta(days=1)
    branch_index = _time_to_branch(hour, minute)

    request = {
        "year": adjusted_date.year,
        "month": adjusted_date.month,
        "day": adjusted_date.day,
        "hour": branch_index,
        "gender": gender,
        "sourceSolarDate": f"{year:04d}-{month:02d}-{day:02d}",
        "sourceClockTime": f"{hour:02d}:{minute:02d}",
        "solarDate": adjusted_date.isoformat(),
        "timeBranch": BRANCHES[branch_index],
        "lateZiDateAdjusted": late_zi_adjusted,
        "timeRule": "Renhuai/NiHaixia: 23:00-23:59 late-zi uses next solar day; hour passed as branch index.",
    }

    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    node_modules = str(health.get("node_modules") or "")
    if node_modules:
        existing_node_path = env.get("NODE_PATH", "")
        env["NODE_PATH"] = node_modules if not existing_node_path else node_modules + os.pathsep + existing_node_path

    cmd = [
        str(health.get("node") or "node"),
        str(RUNNER_PATH),
        "--repo",
        str(health.get("repo_path") or DEFAULT_RENHUAI_REPO_PATH),
    ]
    try:
        completed = subprocess.run(
            cmd,
            input=json.dumps(request, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=max(5, int(timeout)),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _blocked_result(f"Renhuai adapter timed out after {timeout}s", health, adapter_input=request)
    except Exception as exc:
        return _blocked_result(f"Renhuai adapter failed to start: {exc}", health, adapter_input=request)

    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or f"exit={completed.returncode}"
        return _blocked_result(detail, health, adapter_input=request)

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        return _blocked_result(f"Renhuai adapter returned invalid json: {exc}", health, adapter_input=request)

    snapshot = canonicalize_ziwei_snapshot(RENHUAI_SOURCE, payload, "NiHaiXia/Renhuai-offline")
    warnings = list(snapshot.get("warnings", []))
    if late_zi_adjusted:
        warnings.append("Renhuai late-zi rule adjusted 23:00-23:59 to next solar day")
    snapshot["warnings"] = _dedupe(warnings)
    snapshot["adapter_input"] = request
    snapshot["provenance"] = health.get("provenance", [])
    snapshot["license"] = RENHUAI_LICENSE
    snapshot["commit"] = health.get("actual_commit") or RENHUAI_PINNED_COMMIT

    return {
        "ok": bool(snapshot.get("ok")),
        "status": snapshot.get("status", "empty"),
        "source": RENHUAI_SOURCE,
        "adapter_input": request,
        "snapshot": snapshot,
        "payload": payload,
        "health": health,
        "error": "",
    }


def _blocked_result(
    reason: str,
    health: dict[str, Any],
    adapter_input: dict[str, Any] | None = None,
) -> dict[str, Any]:
    snapshot = blocked_renhuai_snapshot(reason)
    snapshot["provenance"] = health.get("provenance", [])
    if adapter_input:
        snapshot["adapter_input"] = adapter_input
    return {
        "ok": False,
        "status": "blocked",
        "source": RENHUAI_SOURCE,
        "adapter_input": adapter_input or {},
        "snapshot": snapshot,
        "payload": {},
        "health": health,
        "error": reason,
    }


def _configured_path(env_var: str, default: Path) -> Path:
    raw = str(os.getenv(env_var, "")).strip()
    return Path(raw).expanduser() if raw else default


def _node_modules_path(repo_path: Path) -> Path | None:
    explicit = str(os.getenv("DESTINY_RENHUAI_NODE_MODULES", "")).strip()
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.extend([repo_path / "node_modules", DEFAULT_RENHUAI_NODE_MODULES])
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _node_bin() -> str:
    explicit = str(os.getenv("DESTINY_RENHUAI_NODE", "")).strip()
    if explicit:
        return explicit
    return shutil.which("node") or ""


def _git_commit(repo_path: Path) -> str:
    if not repo_path.exists() or not (repo_path / ".git").exists() or not shutil.which("git"):
        return ""
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except Exception:
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def _enabled(env_var: str, default: bool = True) -> bool:
    value = str(os.getenv(env_var, "")).strip().lower()
    if not value:
        return default
    return value not in {"0", "false", "no", "n", "disabled", "off"}


def _extract_birth_parts(date_text: str, time_text: str) -> tuple[int, int, int, int, int] | None:
    date_match = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(date_text or "").strip())
    time_match = re.match(r"^(\d{2}):(\d{2})$", str(time_text or "").strip())
    if not date_match or not time_match:
        return None
    year, month, day = [int(x) for x in date_match.groups()]
    hour, minute = [int(x) for x in time_match.groups()]
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return year, month, day, hour, minute


def _normalize_gender(value: str) -> str:
    text = str(value or "").strip().lower()
    if "女" in text or text in {"female", "f", "woman"}:
        return "female"
    if "男" in text or text in {"male", "m", "man"}:
        return "male"
    return ""


def _time_to_branch(hour: int, minute: int) -> int:
    if hour == 23 or hour == 0:
        return 0
    return min(11, max(0, (hour + 1) // 2))


def _dedupe(items: list[Any]) -> list[Any]:
    seen: set[str] = set()
    result: list[Any] = []
    for item in items:
        marker = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, (dict, list)) else str(item)
        if marker in seen:
            continue
        seen.add(marker)
        result.append(item)
    return result
