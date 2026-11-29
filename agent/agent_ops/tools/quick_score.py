from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


SCHEMA = "willfate.agent_ops.quick_score.v1"


@dataclass
class Check:
    name: str
    passed: bool
    weight: int
    detail: str

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "passed": self.passed,
            "weight": self.weight,
            "detail": self.detail,
        }


def agent_ops_root() -> Path:
    return Path(__file__).resolve().parents[1]


def agent_root() -> Path:
    return agent_ops_root().parent


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(agent_root())).replace("\\", "/")
    except ValueError:
        return str(path)


def check_exists(name: str, path: Path, weight: int, kind: str = "path") -> Check:
    exists = path.exists()
    return Check(name, exists, weight, f"{kind} {rel(path)} {'exists' if exists else 'is missing'}")


def check_contains(name: str, path: Path, markers: list[str], weight: int) -> Check:
    if not path.exists():
        return Check(name, False, weight, f"{rel(path)} is missing")
    text = path.read_text(encoding="utf-8-sig")
    missing = [marker for marker in markers if marker not in text]
    return Check(
        name,
        not missing,
        weight,
        "all markers present" if not missing else "missing: " + ", ".join(missing),
    )


def check_loop_program(path: Path) -> Check:
    markers = ["## Goal", "## Scope", "## Metric", "## Verify", "## Guard", "## Stop"]
    return check_contains(f"loop_program:{path.stem}", path, markers, 8)


def check_no_forbidden_agent_ops_files(root: Path) -> Check:
    forbidden_exts = {".db", ".sqlite", ".sqlite3", ".docx", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}
    forbidden_names = {"AGENTS.md"}
    hits: list[str] = []
    for path in root.rglob("*"):
        if path.is_dir():
            if path.name in {".trellis", ".codex"}:
                hits.append(rel(path))
            continue
        if path.suffix.lower() in forbidden_exts or path.name in forbidden_names:
            hits.append(rel(path))
    return Check(
        "agent_ops_contains_no_forbidden_artifacts",
        not hits,
        10,
        "clean" if not hits else "forbidden: " + ", ".join(hits[:10]),
    )


def static_checks() -> list[Check]:
    root = agent_ops_root()
    base = agent_root()
    checks: list[Check] = []
    checks.append(
        Check(
            "canonical_agent_root",
            str(base).replace("\\", "/").lower().endswith("/willfate/agent"),
            8,
            str(base),
        )
    )
    checks.append(check_exists("agent_ops_root", root, 6, "directory"))
    for directory in ["sources", "wiki", "cheatsheets", "loops/programs", "tools", "reports"]:
        checks.append(check_exists(f"directory:{directory}", root / directory, 4, "directory"))
    for file_path in [
        "README.md",
        "sources/external-projects.md",
        "cheatsheets/willfate-invariants.md",
        "wiki/index.md",
        "wiki/willfate-agent-ops.md",
        "tools/quick_score.py",
        "tools/okf_lint.py",
    ]:
        checks.append(check_exists(f"file:{file_path}", root / file_path, 3, "file"))
    for file_name in ["retrieval-quality.md", "graph-safety.md", "startup-latency.md"]:
        checks.append(check_loop_program(root / "loops" / "programs" / file_name))
    checks.append(
        check_contains(
            "willfate_invariants_cover_core_rules",
            root / "cheatsheets" / "willfate-invariants.md",
            ["user:primary", "Claim", "Evidence", "事实", "推断", "建议", "不确定项", "高风险"],
            10,
        )
    )
    checks.append(
        check_contains(
            "external_projects_cover_required_sources",
            root / "sources" / "external-projects.md",
            ["Karpathy Autoresearch", "Open Knowledge Format", "Trellis", "Kami", "book-to-skill"],
            8,
        )
    )
    checks.append(check_no_forbidden_agent_ops_files(root))
    for test_file in [
        "tests/test_llm_agent_nested_codex.py",
        "tests/test_graph_memory_subject_security.py",
        "tests/test_learning_engine.py",
    ]:
        checks.append(check_exists(f"reference_test:{test_file}", base / test_file, 2, "file"))
    return checks


def run_command(name: str, command: list[str], weight: int, timeout: int = 30) -> Check:
    try:
        completed = subprocess.run(
            command,
            cwd=str(agent_root()),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Check(name, False, weight, f"timed out after {timeout}s")
    detail = (completed.stdout or completed.stderr or "").strip().replace("\n", " ")
    if len(detail) > 240:
        detail = detail[:240] + "..."
    return Check(name, completed.returncode == 0, weight, detail or f"exit={completed.returncode}")


def check_python_syntax(paths: list[Path], weight: int) -> Check:
    failures: list[str] = []
    for path in paths:
        try:
            source = path.read_text(encoding="utf-8-sig")
            compile(source, str(path), "exec")
        except Exception as exc:  # noqa: BLE001 - report syntax and decode failures uniformly.
            failures.append(f"{rel(path)}: {type(exc).__name__}: {exc}")
    return Check(
        "tools_python_syntax",
        not failures,
        weight,
        "syntax ok" if not failures else "; ".join(failures[:3]),
    )


def quick_checks() -> list[Check]:
    root = agent_ops_root()
    checks = static_checks()
    checks.append(
        check_python_syntax(
            [root / "tools" / "quick_score.py", root / "tools" / "okf_lint.py"],
            8,
        )
    )
    checks.append(
        run_command(
            "okf_lint",
            [sys.executable, str(root / "tools" / "okf_lint.py"), "--json"],
            10,
        )
    )
    return checks


def score_checks(checks: list[Check]) -> int:
    total = sum(check.weight for check in checks)
    if total <= 0:
        return 0
    earned = sum(check.weight for check in checks if check.passed)
    return round((earned / total) * 100)


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description="Read-only WillFate agent_ops score.")
    parser.add_argument("--suite", choices=["static", "quick"], default="static")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)

    checks = static_checks() if args.suite == "static" else quick_checks()
    failures = [check.name for check in checks if not check.passed]
    payload = {
        "schema": SCHEMA,
        "suite": args.suite,
        "score": score_checks(checks),
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "checks": [check.to_dict() for check in checks],
        "failures": failures,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"{args.suite}: {payload['score']}/100")
        for check in checks:
            status = "PASS" if check.passed else "FAIL"
            print(f"{status} {check.name} ({check.weight}): {check.detail}")
    return 0 if payload["score"] == 100 else 1


if __name__ == "__main__":
    raise SystemExit(main())
