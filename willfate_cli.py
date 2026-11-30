#!/usr/bin/env python3
"""WillFate unified cross-platform CLI (Skill + 22-tool MCP + Local Memory & Charts).

Works across Claude Code, Codex, Antigravity, WorkBuddy, Cursor, DSH, or standalone terminal.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


REPO_ROOT = Path(__file__).resolve().parent
AGENT_ROOT = REPO_ROOT / "agent"
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from fortune_agents.chart_runtime import ChartRuntimeError, RUNTIME_DIR, resolve_chart_runtime
from fortune_agents.config import default_home_dir, load_settings
from fortune_agents.host_setup import SUPPORTED_HOSTS, build_mcp_snippets, install_home_shim, install_skills
from fortune_agents.memory_db import MemoryDB
from fortune_agents.memory_extractor import LangMemStyleExtractor
from fortune_agents.reading_ledger import calibrate_reading, ensure_reading_templates, list_readings, log_reading
from fortune_agents.retriever import HybridRetriever
from fortune_agents.unified_mcp import _sqlite_table_count, run_stdio_server

VERSION = "0.1.0"


def _close_db(db: MemoryDB) -> None:
    if hasattr(db, "close") and callable(db.close):
        db.close()
    elif hasattr(db, "conn"):
        try:
            db.conn.close()
        except Exception:
            pass


def _init_home(*, install_runtime: bool = False) -> dict:
    settings = load_settings()
    charts_dir = Path(os.getenv("WILLFATE_CHARTS_DIR", str(settings.base_dir / "charts"))).expanduser()
    for folder in (
        settings.base_dir,
        settings.books_dir,
        settings.memory_dir,
        settings.memory_dir / "profiles",
        charts_dir,
        settings.base_dir / "warmstart",
    ):
        folder.mkdir(parents=True, exist_ok=True)
    readings_dir = ensure_reading_templates(REPO_ROOT, settings.base_dir)

    for db_path in (settings.memory_db_path, settings.book_db_path):
        db = MemoryDB(db_path)
        try:
            db.init_schema()
        finally:
            _close_db(db)

    shim = install_home_shim(repo_root=REPO_ROOT, willfate_home=settings.base_dir)

    runtime_installed = False
    if install_runtime:
        npm_cmd = shutil.which("npm.cmd") if os.name == "nt" else shutil.which("npm")
        if not npm_cmd:
            raise RuntimeError("未找到 npm：请先安装 Node.js >= 20 后重试 --install-runtime")
        subprocess.run([npm_cmd, "install", "--no-audit", "--no-fund"], cwd=str(RUNTIME_DIR), check=True)
        runtime_installed = True

    try:
        rt = resolve_chart_runtime()
        rt_status = {"ready": True, "versions": rt.engine_versions}
    except ChartRuntimeError as exc:
        rt_status = {"ready": False, "hint": "运行 `python willfate_cli.py init --install-runtime` 安装 16 工具排盘依赖", "detail": str(exc)}

    return {
        "initialized": True,
        "version": VERSION,
        "home": str(settings.base_dir),
        "memory_db": str(settings.memory_db_path),
        "book_db": str(settings.book_db_path),
        "books_dir": str(settings.books_dir),
        "profiles_dir": str(settings.memory_dir / "profiles"),
        "readings_dir": str(readings_dir),
        "charts_dir": str(charts_dir),
        "shim": shim["python_shim"],
        "runtime_installed_now": runtime_installed,
        "chart_runtime": rt_status,
    }


def _cmd_doctor(as_json: bool = False) -> int:
    settings = load_settings()
    node_bin = shutil.which("node")
    node_ver = ""
    if node_bin:
        res = subprocess.run([node_bin, "-v"], capture_output=True, text=True, timeout=10, check=False)
        node_ver = res.stdout.strip()

    try:
        rt = resolve_chart_runtime()
        chart_info = {"ready": True, "versions": rt.engine_versions}
    except Exception as exc:
        chart_info = {"ready": False, "error": str(exc)}

    facts_path = settings.memory_dir / "profiles" / "primary_profile_facts.md"
    shim_path = settings.base_dir / "bin" / "willfate_run.py"
    report = {
        "version": VERSION,
        "python": sys.version.split()[0],
        "node": node_ver or None,
        "willfate_home": str(settings.base_dir),
        "shim_ready": shim_path.is_file(),
        "chart_runtime": chart_info,
        "profile_initialized": facts_path.is_file(),
        "memory_count": _sqlite_table_count(settings.memory_db_path, "memories"),
        "book_chunk_count": _sqlite_table_count(settings.book_db_path, "chunks"),
    }
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        rt_line = (
            f"就绪（taibu-mcp {chart_info['versions']['taibu-mcp']}, iztro {chart_info['versions']['iztro']}）"
            if chart_info["ready"]
            else f"未就绪（请运行 python willfate_cli.py init --install-runtime）"
        )
        print("\n".join([
            f"WillFate v{VERSION} doctor",
            f"  Python       {report['python']}",
            f"  Node.js      {report['node'] or '未找到（需要 Node >= 20）'}",
            f"  排盘引擎     {rt_line}",
            f"  数据根目录   {report['willfate_home']}",
            f"  个人档案     {'已建档' if report['profile_initialized'] else '冷启动（首次对话将引导建档）'}",
            f"  长期记忆条数 {report['memory_count']}",
            f"  古籍书库分块 {report['book_chunk_count']}（可将自备书籍放入 {settings.books_dir} 后运行 ingest-books）",
        ]))
    return 0 if (node_ver and chart_info["ready"]) else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="WillFate — 本地优先的命理排盘、长期记忆与个人成长 AI 框架")
    p.add_argument("-v", "--version", action="store_true", help="打印版本号")
    sub = p.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="初始化 ~/.willfate 空数据库、目录结构与跨目录启动垫片")
    p_init.add_argument("--install-runtime", action="store_true", help="同时为 taibu-runtime 安装 npm 排盘依赖")

    p_setup = sub.add_parser("setup", help="安装 Skill 到 Claude/Codex/Antigravity/WorkBuddy/Cursor/DSH 并打印 MCP 配置")
    p_setup.add_argument("--host", default="auto", help=f"目标宿主：{' / '.join(SUPPORTED_HOSTS)} / auto / all（可逗号分隔）")
    p_setup.add_argument("--workspace", action="store_true", help="安装到当前工作区而非用户全局主目录")
    p_setup.add_argument("--install-runtime", action="store_true", help="若排盘 npm 依赖未安装则一并安装")
    p_setup.add_argument("--json", action="store_true")

    p_doc = sub.add_parser("doctor", help="检查 Python、Node、16 工具排盘引擎与本地记忆库状态")
    p_doc.add_argument("--json", action="store_true")

    p_ws = sub.add_parser("warmstart", help="生成温启动个人简报（~/.willfate/warmstart/briefing.md）")
    p_ws.add_argument("--readings", type=int, default=2)
    p_ws.add_argument("--out", default="")
    p_ws.add_argument("--json", action="store_true")

    p_chart = sub.add_parser("chart", help="调用 16 个确定性术数排盘工具（bazi/ziwei/astrology/qimen/liuyao...）")
    p_chart.add_argument("--list", action="store_true", help="列出全部 16 个排盘工具及必填参数")
    p_chart.add_argument("--tool", help="排盘工具名")
    p_chart.add_argument("--args", help="JSON 参数字符串")
    p_chart.add_argument("--args-file", help="JSON 参数文件路径")
    p_chart.add_argument("--out-name", help="缓存文件名（不含后缀）")
    p_chart.add_argument("--out-dir", default="")

    p_prof = sub.add_parser("profile", help="查看个人档案或回写用户直述的现实事实（show / ingest）")
    p_prof.add_argument("action", nargs="?", choices=["show", "ingest"], default="show")
    p_prof.add_argument("--facts", help="ingest 时的 JSON 文件路径")
    p_prof.add_argument("--profile-id", default="primary")
    p_prof.add_argument("--dry-run", action="store_true")

    p_log = sub.add_parser("log-reading", help="将本次正式解读记录写入 ~/.willfate/readings/ 供后续校准")
    p_log.add_argument("--topic", required=True)
    p_log.add_argument("--question", required=True)
    p_log.add_argument("--conclusion", required=True)
    p_log.add_argument("--subject", default="primary")
    p_log.add_argument("--charts", default="", help="逗号分隔的盘面缓存名或工具名")
    p_log.add_argument("--confidence", default="medium", choices=["strong", "medium", "weak"])
    p_log.add_argument("--window", default="")
    p_log.add_argument("--checkpoints", default="", help="分号或逗号分隔的待验证指标")
    p_log.add_argument("--review-date", default="")

    p_cal = sub.add_parser("calibrate", help="对既有解读记录追加事后现实校准（~/.willfate/readings/）")
    p_cal.add_argument("--file", default="", help="解读记录文件名（与 --list 二选一）")
    p_cal.add_argument("--original", default="")
    p_cal.add_argument("--actual", default="")
    p_cal.add_argument("--reason", default="")
    p_cal.add_argument("--list", action="store_true", help="列出最近解读记录")

    p_srch = sub.add_parser("search", help="混合检索本地长期记忆与自备古籍书库")
    p_srch.add_argument("--query", required=True)
    p_srch.add_argument("--top-k", type=int, default=8)
    p_srch.add_argument("--scope", choices=["all", "memory", "books"], default="all")

    sub.add_parser("ingest-books", help="将 ~/.willfate/books 下的自备书籍分块建立混合检索索引")
    sub.add_parser("mcp", help="以 stdio 启动 22 工具统一 MCP Server（16 排盘 + 6 记忆/温启动/校准）")

    p_studio = sub.add_parser("studio", help="转发高级运维/图谱/评测子命令给 agent/studio_agent.py")
    p_studio.add_argument("studio_args", nargs=argparse.REMAINDER)

    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args_list = list(sys.argv[1:] if argv is None else argv)
    if not args_list or args_list in (["-h"], ["--help"]):
        build_parser().print_help()
        return 0
    if "-v" in args_list or "--version" in args_list:
        print(VERSION)
        return 0

    parser = build_parser()
    args = parser.parse_args(args_list)

    if args.command == "mcp":
        return run_stdio_server()

    if args.command == "init":
        res = _init_home(install_runtime=args.install_runtime)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "setup":
        need_rt = args.install_runtime or not (RUNTIME_DIR / "node_modules" / "taibu-mcp").is_dir()
        init_res = _init_home(install_runtime=args.install_runtime if not need_rt else args.install_runtime)
        installed = install_skills(
            repo_root=REPO_ROOT,
            host=args.host,
            workspace_scope=args.workspace,
        )
        snippets = build_mcp_snippets(repo_root=REPO_ROOT)
        if args.json:
            print(json.dumps({"init": init_res, "skills": installed, "mcp": snippets}, ensure_ascii=False, indent=2))
            return 0
        print(f"已初始化本地私密目录：{init_res['home']}")
        print(f"跨目录运行垫片：{init_res['shim']}")
        print("\n已安装 Skill：")
        for item in installed:
            print(f"  - [{item['host']}] {item['skill']} -> {item['target']}")
        print("\nClaude Code 一行挂载 22 工具 MCP：")
        print(f"  {snippets['claude_code_cli']}")
        print("\nCursor / Antigravity / WorkBuddy / DSH MCP JSON 配置：")
        print(json.dumps(snippets["mcp_json"], ensure_ascii=False, indent=2))
        print("\nCodex (~/.codex/config.toml) MCP 配置：")
        print(snippets["codex_toml"].rstrip())
        if not init_res["chart_runtime"]["ready"]:
            print("\n提示：排盘引擎依赖尚未安装，请执行：python willfate_cli.py init --install-runtime")
        return 0

    if args.command == "doctor":
        return _cmd_doctor(as_json=args.json)

    if args.command == "warmstart":
        _init_home(install_runtime=False)
        from scripts.willfate_warmstart import build_warmstart_briefing
        res = build_warmstart_briefing(readings_limit=args.readings, out_path=args.out or None)
        if args.json:
            print(json.dumps({k: v for k, v in res.items() if k != "content"}, ensure_ascii=False, indent=2))
        else:
            print(f"BRIEFING: {res['briefing_path']}")
            print(f"BYTES: {res['bytes']}")
            print(f"FACTS: {'ok' if res['facts_present'] else 'missing'}")
            print(f"PSYCH: {'ok' if res['psych_present'] else 'missing'}")
            print(f"READINGS: {res['readings_count']}  CHARTS: {res['charts_count']}  PENDING: {res['pending_count']}")
        return 0

    if args.command == "chart":
        from scripts import mingli_mcp
        forwarded: list[str] = []
        if args.list:
            forwarded.append("--list")
        if args.tool:
            forwarded.extend(["--tool", args.tool])
        if args.args:
            forwarded.extend(["--args", args.args])
        if args.args_file:
            forwarded.extend(["--args-file", args.args_file])
        if args.out_name:
            forwarded.extend(["--out-name", args.out_name])
        if args.out_dir:
            forwarded.extend(["--out-dir", args.out_dir])
        old_argv = sys.argv
        try:
            sys.argv = ["mingli_mcp.py", *forwarded]
            return int(mingli_mcp.main() or 0)
        finally:
            sys.argv = old_argv

    if args.command == "profile":
        _init_home(install_runtime=False)
        if args.action == "ingest":
            if not args.facts:
                parser.error("profile ingest 需要 --facts <facts.json>")
            from scripts.account_profile_ingest import ingest_profile_spec
            spec = json.loads(Path(args.facts).read_text(encoding="utf-8"))
            res = ingest_profile_spec(spec, profile_id=args.profile_id, dry_run=args.dry_run)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        settings = load_settings()
        safe_id = args.profile_id.replace(":", "_")
        db = MemoryDB(settings.memory_db_path)
        try:
            db.init_schema()
            prof = db.get_profile(args.profile_id) or {}
        finally:
            _close_db(db)
        facts_md = settings.memory_dir / "profiles" / f"{safe_id}_profile_facts.md"
        print(json.dumps({
            "profile_id": args.profile_id,
            "structured_profile": prof,
            "facts_ledger_path": str(facts_md),
            "facts_ledger_exists": facts_md.is_file(),
        }, ensure_ascii=False, indent=2))
        return 0

    if args.command == "log-reading":
        _init_home(install_runtime=False)
        charts = [s.strip() for s in re.split(r"[,，;；]", args.charts) if s.strip()] if args.charts else []
        pts = [s.strip() for s in re.split(r"[;；,，]", args.checkpoints) if s.strip()] if args.checkpoints else []
        res = log_reading(
            topic=args.topic,
            question=args.question,
            conclusion=args.conclusion,
            subject=args.subject,
            chart_sources=charts,
            confidence=args.confidence,
            timing_window=args.window,
            checkpoints=pts,
            review_date=args.review_date,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "calibrate":
        _init_home(install_runtime=False)
        if args.list:
            print(json.dumps(list_readings(), ensure_ascii=False, indent=2))
            return 0
        if not args.file or not args.original or not args.actual:
            parser.error("calibrate 需要 --file、--original 与 --actual（或使用 --list）")
        res = calibrate_reading(
            file=args.file,
            original_judgment=args.original,
            actual_outcome=args.actual,
            reason_for_diff=args.reason,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.command == "search":
        _init_home(install_runtime=False)
        settings = load_settings()
        book_chunks = _sqlite_table_count(settings.book_db_path, "chunks")
        min_books = 0 if (args.scope == "memory" or book_chunks == 0) else min(3, args.top_k)
        mem_db = MemoryDB(settings.memory_db_path)
        book_db = MemoryDB(settings.book_db_path)
        try:
            mem_db.init_schema()
            book_db.init_schema()
            retriever = HybridRetriever(settings, mem_db, book_db)
            hits = retriever.hybrid_search(args.query, top_k=args.top_k, min_book_hits=min_books)
            out = []
            for h in hits:
                if args.scope == "memory" and h.item_type != "memory":
                    continue
                if args.scope == "books" and h.item_type != "book":
                    continue
                snippet = LangMemStyleExtractor.display_content(h.content) if h.item_type == "memory" else h.content
                out.append({
                    "type": h.item_type,
                    "title": h.title,
                    "citation": h.citation,
                    "score": round(float(h.score), 4),
                    "snippet": str(snippet or "")[:240],
                })
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        finally:
            _close_db(mem_db)
            _close_db(book_db)

    if args.command == "ingest-books":
        _init_home(install_runtime=False)
        from fortune_agents import DestinyStudioAgentSystem
        settings = load_settings()
        system = DestinyStudioAgentSystem(settings)
        try:
            print(json.dumps(system.ingest_books(), ensure_ascii=False, indent=2))
            return 0
        finally:
            system.close()

    if args.command == "studio":
        import studio_agent
        forwarded_studio = [a for a in args.studio_args if a != "--"]
        old_argv = sys.argv
        try:
            sys.argv = ["studio_agent.py", *forwarded_studio]
            studio_agent.main()
            return 0
        finally:
            sys.argv = old_argv

    parser.print_help()
    return 1


if __name__ == "__main__":
    import re
    raise SystemExit(main())
