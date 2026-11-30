# -*- coding: utf-8 -*-
"""willfate 温启动读档：个人档案 + 解读记录 + 盘面清单 -> 一份 briefing.md

数据默认存放在 ~/.willfate/（可通过 WILLFATE_HOME 或 DESTINY_BASE_DIR 覆盖），
每位用户从零开始积累自己的本地长期记忆与盘面缓存。
"""
from __future__ import annotations

import argparse
import datetime
import os
import sys
from pathlib import Path
from typing import Any

AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from fortune_agents.config import default_home_dir


def resolve_dirs() -> dict[str, Path]:
    ws = default_home_dir()
    memory_dir = Path(os.getenv("DESTINY_MEMORY_DIR", str(ws / "memory_store"))).expanduser()
    profiles = memory_dir / "profiles"

    readings_env = os.getenv("WILLFATE_READINGS_DIR", "").strip()
    if readings_env:
        readings = Path(readings_env).expanduser()
    elif (ws / "readings").exists() or not (ws / "books" / "readings").exists():
        readings = ws / "readings"
    else:
        readings = ws / "books" / "readings"

    charts_env = os.getenv("WILLFATE_CHARTS_DIR", "").strip()
    if charts_env:
        charts = Path(charts_env).expanduser()
    elif (ws / "charts").exists() or not (ws / "books" / "tmp_ctx" / "charts").exists():
        charts = ws / "charts"
    else:
        charts = ws / "books" / "tmp_ctx" / "charts"

    out_dir = ws / "warmstart"
    return {
        "ws": ws,
        "profiles": profiles,
        "readings": readings,
        "charts": charts,
        "out_dir": out_dir,
        "default_out": out_dir / "briefing.md",
        "facts": profiles / "primary_profile_facts.md",
        "psych": profiles / "primary_psychological_profile.md",
    }


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except Exception as e:  # noqa: BLE001
        return f"[[读取失败: {e}]]"


def mtime(path: Path) -> datetime.datetime | None:
    try:
        return datetime.datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return None


def fmt_time(dt: datetime.datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else "?"


def now_ganzhi(now: datetime.datetime) -> str | None:
    try:
        from lunar_python import Solar
        solar = Solar.fromYmdHms(now.year, now.month, now.day, now.hour, now.minute, 0)
        lunar = solar.getLunar()
        ec = lunar.getEightChar()
        return f"{ec.getYear()} {ec.getMonth()} {ec.getDay()} {ec.getTime()}"
    except Exception:  # noqa: BLE001
        return None


def reading_files(readings_dir: Path, n: int) -> list[Path]:
    if not readings_dir.is_dir():
        return []
    excluded = {"README.md", "_TEMPLATE.md", "_ACTION_PLAN_TEMPLATE.md"}
    files = [p for p in readings_dir.glob("*.md") if p.name not in excluded]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[: max(0, int(n))]


def chart_files(charts_dir: Path) -> list[Path]:
    if not charts_dir.is_dir():
        return []
    excluded = {"recast_report.md"}
    files = [
        p for p in charts_dir.glob("*.md")
        if p.name not in excluded and not p.name.startswith("verify_")
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def pending_lines(facts_text: str | None) -> list[str]:
    if not facts_text:
        return []
    out: list[str] = []
    for line in facts_text.splitlines():
        s = line.strip()
        if s.startswith("- 待补"):
            item = s.lstrip("- ").strip()
            if item.startswith("待补："):
                item = item[len("待补："):].strip()
            if item and item not in out:
                out.append(item)
    return out


def build_warmstart_briefing(*, readings_limit: int = 2, out_path: str | Path | None = None) -> dict[str, Any]:
    dirs = resolve_dirs()
    target = Path(out_path).expanduser() if out_path else dirs["default_out"]

    now = datetime.datetime.now()
    facts = read_text(dirs["facts"])
    psych = read_text(dirs["psych"])
    readings = reading_files(dirs["readings"], readings_limit)
    charts = chart_files(dirs["charts"])
    pending = pending_lines(facts)
    gz = now_ganzhi(now)

    lines: list[str] = []
    add = lines.append
    add("# willfate 温启动简报")
    add("")
    add(
        f"> 生成时间: {now.strftime('%Y-%m-%d %H:%M:%S')}  |  数据根目录: {dirs['ws']}  |  "
        f"档案: {'有' if facts else '缺'}（{fmt_time(mtime(dirs['facts']))}）  |  "
        f"画像: {'有' if psych else '缺'}（{fmt_time(mtime(dirs['psych']))}）"
    )
    add("")
    add("## 0. 时间锚点")
    add(f"- 现在: {now.strftime('%Y-%m-%d %H:%M')}（Asia/Shanghai）")
    if gz:
        add(f"- 当下四柱: {gz}")
    add("- 节气换月换年以 taibu/lunar 为准，跨节气边界先核历法再下结论。")
    add("")

    add("## 1. 个人档案（用户直述事实，不含测算结论）")
    add("")
    if facts:
        add(facts.strip())
    else:
        add(
            "（首次使用冷启动：本地尚未建立个人档案。请温和询问用户的称呼、性别、"
            "公历出生年月日时分与出生地，排本命盘核验后写入本地长期记忆。）"
        )
    add("")

    add("## 2. 心理画像与沟通偏好（假设，非诊断）")
    add("")
    if psych:
        add(psych.strip())
    else:
        add("（暂无画像记录，随后续对话反馈逐步积累。）")
    add("")

    add(f"## 3. 解读记录（最新 {len(readings)} 条）")
    add("")
    if not readings:
        add("（暂无历史解读记录。）")
    for p in readings:
        add(f"### {p.name}  (mtime {fmt_time(mtime(p))})")
        add("")
        txt = read_text(p) or ""
        body = [ln for ln in txt.splitlines() if not ln.strip().startswith("# ")]
        add("\n".join(body[:80]).strip() if body else txt[:1500])
        add("")

    add("## 4. 盘面缓存清单（已排过的本命盘直接复用，不必重排）")
    add("")
    if charts:
        for p in charts:
            st = p.stat()
            add(f"- {p.name}  ({st.st_size} bytes, {fmt_time(mtime(p))})")
    else:
        add("（无缓存盘面）")
    add("")

    add("## 5. 未决问题（去重）")
    add("")
    if pending:
        for s in pending:
            add("- " + s)
    else:
        add("（无）")
    add("")

    add("## 6. 使用规则（给本地 AI 助手）")
    add("")
    add("- 本简报只读；若已有档案，输出简短个人简报后问 1 个问题即可开始；若无档案，引导完成首次建档。")
    add("- 算命/成长话题按 willfate-fortune-router 规范执行。")
    add("- 用户直述新现实事实 → 当轮调用 willfate_profile_ingest 或 profile ingest 回写；测算结论一律不入个人档案。")
    add("- 档案与用户新说法冲突时以用户为准，确认后更新档案。")
    add("- 心理画像仅作表达参考假设，不做诊断；每轮最多追问 1 个关键问题。")
    add("")

    content = "\n".join(lines)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    size = target.stat().st_size
    return {
        "briefing_path": str(target),
        "bytes": size,
        "home": str(dirs["ws"]),
        "is_cold_start": facts is None,
        "facts_present": bool(facts),
        "psych_present": bool(psych),
        "current_ganzhi": gz or "",
        "readings_count": len(readings),
        "charts_count": len(charts),
        "pending_count": len(pending),
        "charts": [p.stem for p in charts],
        "readings": [p.name for p in readings],
        "pending": pending,
        "content": content,
    }


def main() -> int:
    dirs = resolve_dirs()
    ap = argparse.ArgumentParser(description="Build local willfate warmstart briefing")
    ap.add_argument("--out", default=str(dirs["default_out"]))
    ap.add_argument("--readings", type=int, default=2)
    args = ap.parse_args()

    res = build_warmstart_briefing(readings_limit=args.readings, out_path=args.out)
    print(f"BRIEFING: {res['briefing_path']}")
    print(f"BYTES: {res['bytes']}")
    print(f"FACTS: {'ok' if res['facts_present'] else 'missing'}")
    print(f"PSYCH: {'ok' if res['psych_present'] else 'missing'}")
    print(f"READINGS: {res['readings_count']}  CHARTS: {res['charts_count']}  PENDING: {res['pending_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
