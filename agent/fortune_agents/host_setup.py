"""Cross-platform installer for WillFate Skills, home shim & MCP configuration.

Supports Claude Code, Codex, Antigravity, WorkBuddy, Cursor, and DSH across
Windows, macOS, and Linux without requiring administrator symlink privileges.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import sys
from typing import Any

from .config import default_home_dir

SKILL_NAMES = ("willfate", "willfate-fortune-router")
SUPPORTED_HOSTS = ("claude", "codex", "antigravity", "workbuddy", "cursor", "dsh")


def host_skill_roots(home: Path | None = None, cwd: Path | None = None, *, workspace_scope: bool = False) -> dict[str, Path]:
    h = Path(home).expanduser() if home is not None else Path.home()
    w = Path(cwd).resolve() if cwd is not None else Path.cwd()
    if workspace_scope:
        return {
            "claude": w / ".claude" / "skills",
            "codex": w / ".agents" / "skills",
            "antigravity": w / ".agent" / "skills",
            "workbuddy": w / ".workbuddy" / "skills",
            "cursor": w / ".cursor" / "skills",
            "dsh": w / ".dsh" / "skills",
        }
    return {
        "claude": h / ".claude" / "skills",
        "codex": h / ".codex" / "skills",
        "antigravity": h / ".gemini" / "antigravity" / "skills",
        "workbuddy": h / ".workbuddy" / "skills",
        "cursor": h / ".cursor" / "skills",
        "dsh": h / ".dsh" / "skills",
    }


def detect_installed_hosts(home: Path | None = None) -> list[str]:
    h = Path(home).expanduser() if home is not None else Path.home()
    probes = {
        "claude": h / ".claude",
        "codex": h / ".codex",
        "antigravity": h / ".gemini" / "antigravity",
        "workbuddy": h / ".workbuddy",
        "cursor": h / ".cursor",
        "dsh": h / ".dsh",
    }
    found = [name for name, path in probes.items() if path.is_dir()]
    return found or ["claude", "codex"]


def install_home_shim(
    *,
    repo_root: Path,
    willfate_home: Path | None = None,
    python_exe: str | None = None,
) -> dict[str, str]:
    wf_home = Path(willfate_home).expanduser() if willfate_home is not None else default_home_dir()
    repo = Path(repo_root).resolve()
    py = python_exe or sys.executable
    cli_path = repo / "willfate_cli.py"

    wf_home.mkdir(parents=True, exist_ok=True)
    bin_dir = wf_home / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)

    meta_path = wf_home / "runtime_paths.json"
    meta = {
        "repo_root": str(repo),
        "agent_root": str(repo / "agent"),
        "cli_path": str(cli_path),
        "python_executable": py,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    py_shim = bin_dir / "willfate_run.py"
    py_shim.write_text(
        "\n".join([
            "#!/usr/bin/env python3",
            "from __future__ import annotations",
            "import json, runpy, sys",
            "from pathlib import Path",
            "",
            "META = Path(__file__).resolve().parents[1] / 'runtime_paths.json'",
            "info = json.loads(META.read_text(encoding='utf-8'))",
            "for key in ('repo_root', 'agent_root'):",
            "    p = info.get(key, '')",
            "    if p and p not in sys.path:",
            "        sys.path.insert(0, p)",
            "sys.argv[0] = info['cli_path']",
            "runpy.run_path(info['cli_path'], run_name='__main__')",
            "",
        ]),
        encoding="utf-8",
    )

    cmd_shim = bin_dir / "willfate.cmd"
    cmd_shim.write_text(f'@echo off\r\n"{py}" "{py_shim}" %*\r\n', encoding="utf-8")

    sh_shim = bin_dir / "willfate"
    sh_shim.write_text(f'#!/usr/bin/env sh\nexec "{py}" "{py_shim}" "$@"\n', encoding="utf-8")
    try:
        sh_shim.chmod(sh_shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass

    return {
        "willfate_home": str(wf_home),
        "runtime_paths": str(meta_path),
        "python_shim": str(py_shim),
        "cmd_shim": str(cmd_shim),
        "sh_shim": str(sh_shim),
    }


def install_skills(
    *,
    repo_root: Path,
    host: str = "auto",
    user_home: Path | None = None,
    cwd: Path | None = None,
    workspace_scope: bool = False,
) -> list[dict[str, Any]]:
    repo = Path(repo_root).resolve()
    skills_src_root = repo / "skills"
    roots = host_skill_roots(user_home, cwd, workspace_scope=workspace_scope)

    if host == "all":
        selected_hosts = list(SUPPORTED_HOSTS)
    elif host == "auto":
        selected_hosts = detect_installed_hosts(user_home)
    else:
        requested = [h.strip().lower() for h in host.split(",") if h.strip()]
        invalid = [h for h in requested if h not in SUPPORTED_HOSTS]
        if invalid:
            raise ValueError(f"未知宿主：{', '.join(invalid)}（可选：{' / '.join(SUPPORTED_HOSTS)} / auto / all）")
        selected_hosts = requested

    installed: list[dict[str, Any]] = []
    for h_name in selected_hosts:
        dest_root = roots[h_name]
        for skill_name in SKILL_NAMES:
            src_dir = skills_src_root / skill_name
            if not src_dir.is_dir():
                raise FileNotFoundError(f"缺少技能源码目录：{src_dir}")
            target_dir = dest_root / skill_name
            existed = target_dir.exists()
            target_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src_dir, target_dir, dirs_exist_ok=True)
            installed.append({
                "host": h_name,
                "skill": skill_name,
                "target": str(target_dir),
                "updated": existed,
            })
    return installed


def build_mcp_snippets(*, repo_root: Path, python_exe: str | None = None) -> dict[str, Any]:
    repo = Path(repo_root).resolve()
    py = python_exe or sys.executable
    cli = str(repo / "willfate_cli.py")
    return {
        "claude_code_cli": f'claude mcp add willfate -- "{py}" "{cli}" mcp',
        "mcp_json": {
            "mcpServers": {
                "willfate": {
                    "command": py,
                    "args": [cli, "mcp"],
                }
            }
        },
        "codex_toml": (
            "[mcp_servers.willfate]\n"
            f'command = {json.dumps(py)}\n'
            f'args = [{json.dumps(cli)}, "mcp"]\n'
        ),
    }
