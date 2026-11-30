"""Structured reading log & post-hoc reality calibration ledger under WILLFATE_HOME/readings."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import shutil
from typing import Any

from .config import default_home_dir

TZ = timezone(timedelta(hours=8))
VALID_CONFIDENCE = {"strong", "medium", "weak", "强", "中", "弱"}


def readings_root(home: Path | None = None) -> Path:
    env_override = os.getenv("WILLFATE_READINGS_DIR", "").strip()
    if env_override and home is None:
        return Path(env_override).expanduser()
    base = Path(home).expanduser() if home is not None else default_home_dir()
    return base / "readings"


def ensure_reading_templates(repo_root: Path | None = None, home: Path | None = None) -> Path:
    r_dir = readings_root(home)
    r_dir.mkdir(parents=True, exist_ok=True)
    if repo_root is not None:
        tpl_dir = Path(repo_root) / "examples" / "readings"
        for fname in ("README.md", "_TEMPLATE.md"):
            src = tpl_dir / fname
            dst = r_dir / fname
            if src.is_file() and not dst.exists():
                shutil.copy2(src, dst)
    return r_dir


def _safe_slug(text: str, max_len: int = 36) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(text or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return (cleaned or "reading")[:max_len]


def _resolve_inside_readings(filename: str, r_dir: Path) -> Path:
    raw = str(filename or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw:
        raise ValueError(f"invalid_reading_filename:{filename!r}")
    if not raw.endswith(".md"):
        raw += ".md"
    target = (r_dir / raw).resolve(strict=False)
    root_resolved = r_dir.resolve(strict=False)
    try:
        target.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError("reading_path_escapes_readings_dir") from exc
    return target


def log_reading(
    *,
    topic: str,
    question: str,
    conclusion: str,
    subject: str = "primary",
    chart_sources: list[str] | None = None,
    confidence: str = "medium",
    timing_window: str = "",
    checkpoints: list[str] | None = None,
    review_date: str = "",
    date_str: str = "",
    home: Path | None = None,
) -> dict[str, Any]:
    conf = str(confidence or "medium").strip().lower()
    if conf not in VALID_CONFIDENCE:
        raise ValueError(f"unsupported_confidence:{confidence!r}")
    r_dir = readings_root(home)
    r_dir.mkdir(parents=True, exist_ok=True)

    today = date_str.strip() or datetime.now(TZ).date().isoformat()
    slug = _safe_slug(topic)
    fname = f"{today}_{slug}.md"
    path = _resolve_inside_readings(fname, r_dir)

    sources = [str(s).strip() for s in (chart_sources or []) if str(s).strip()]
    points = [str(p).strip() for p in (checkpoints or []) if str(p).strip()]
    sources_md = "\n".join(f"- {s}" for s in sources) if sources else "- 未单独列出缓存名"
    points_md = "\n".join(f"- {p}" for p in points) if points else "- 待结合后续现实节点观察"

    lines = [
        f"# {topic.strip()}（{today}）",
        "",
        "## 问",
        question.strip(),
        "",
        "## 主体",
        subject.strip() or "primary",
        "",
        "## 盘面来源",
        sources_md,
        "",
        f"## 核心结论（置信：{conf}）",
        conclusion.strip(),
        "",
        "## 应期窗口",
        timing_window.strip() or "未指定精确窗口（按阶段条件观察）",
        "",
        "## 待验证",
        points_md,
        "",
        "## 复盘日期",
        review_date.strip() or "待定",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return {
        "ok": True,
        "file": path.name,
        "path": str(path),
        "date": today,
        "confidence": conf,
    }


def calibrate_reading(
    *,
    file: str,
    original_judgment: str,
    actual_outcome: str,
    reason_for_diff: str = "",
    date_str: str = "",
    home: Path | None = None,
) -> dict[str, Any]:
    r_dir = readings_root(home)
    path = _resolve_inside_readings(file, r_dir)
    if not path.is_file():
        raise FileNotFoundError(f"reading_not_found:{path.name}")

    today = date_str.strip() or datetime.now(TZ).date().isoformat()
    existing = path.read_text(encoding="utf-8")
    block = "\n".join([
        "",
        f"## 校准（{today}）",
        f"- 原判断：{original_judgment.strip()}",
        f"- 实际：{actual_outcome.strip()}",
        f"- 差异原因：{reason_for_diff.strip() or '记录备查'}",
        "",
    ])
    path.write_text(existing.rstrip() + "\n" + block, encoding="utf-8")
    return {"ok": True, "file": path.name, "path": str(path), "calibrated_at": today}


def list_readings(*, limit: int = 10, home: Path | None = None) -> list[dict[str, Any]]:
    r_dir = readings_root(home)
    if not r_dir.is_dir():
        return []
    excluded = {"README.md", "_TEMPLATE.md", "_ACTION_PLAN_TEMPLATE.md"}
    files = [p for p in r_dir.glob("*.md") if p.name not in excluded]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out: list[dict[str, Any]] = []
    for p in files[: max(1, int(limit))]:
        txt = p.read_text(encoding="utf-8", errors="replace")
        first_line = next((ln.lstrip("# ").strip() for ln in txt.splitlines() if ln.strip()), p.stem)
        out.append({
            "file": p.name,
            "path": str(p),
            "title": first_line,
            "has_calibration": "## 校准" in txt,
            "bytes": p.stat().st_size,
        })
    return out
