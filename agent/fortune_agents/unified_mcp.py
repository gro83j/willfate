"""Unified 22-tool stdio MCP server for WillFate.

Combines:
- 16 deterministic Chinese metaphysics & astrology calculation tools (delegated
  to local `taibu-runtime/willfate-mcp.mjs`, with optional `saveAs` chart caching).
- 6 local long-term memory, warmstart, book search & reading calibration tools
  backed by `~/.willfate` (`WILLFATE_HOME`).

Zero third-party Python dependencies required for the MCP protocol layer.
"""
from __future__ import annotations

from contextlib import closing
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any

from .chart_runtime import ChartRuntimeError, resolve_chart_runtime
from .config import default_home_dir, load_settings
from .mcp_client import StdioMcpClient
from .memory_db import MemoryDB
from .memory_extractor import LangMemStyleExtractor
from .reading_ledger import calibrate_reading, ensure_reading_templates, list_readings, log_reading
from .retriever import HybridRetriever

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "willfate", "version": "0.1.0"}

CHART_TOOL_FALLBACK_SPECS: tuple[tuple[str, str, list[str]], ...] = (
    ("bazi", "四柱八字排盘（支持出生地经度换算真太阳时、十神、神煞、藏干）", ["gender", "birthYear", "birthMonth", "birthDay", "birthHour"]),
    ("bazi_dayun", "八字大运、流年、流月与交运节气推算", ["gender", "birthYear", "birthMonth", "birthDay", "birthHour"]),
    ("bazi_pillars_resolve", "已知四柱干支反推候选公历出生时间", ["yearPillar", "monthPillar", "dayPillar", "hourPillar"]),
    ("ziwei", "紫微斗数十二宫本命盘（星曜、四化、庙旺利陷、五行局）", ["gender", "birthYear", "birthMonth", "birthDay", "birthHour"]),
    ("ziwei_horoscope", "紫微斗数大限、流年、流月、流日运限叠盘", ["gender", "birthYear", "birthMonth", "birthDay", "birthHour"]),
    ("ziwei_flying_star", "紫微斗数宫干四化飞星、转宫与立太极查询", ["gender", "birthYear", "birthMonth", "birthDay", "birthHour", "queries"]),
    ("astrology", "西方占星本命盘与指定时刻流运行星触发（含宫位与相位）", ["birthYear", "birthMonth", "birthDay", "birthHour"]),
    ("astrology_advanced", "西方占星次限推运（secondary_progression）与太阳返照盘（solar_return）", ["birthYear", "birthMonth", "birthDay", "birthHour", "latitude", "longitude", "targetDate", "methods"]),
    ("qimen", "时家转盘奇门遁甲排盘（阴阳遁、局数、九宫、八门、九星、八神、格局）", ["year", "month", "day", "hour"]),
    ("liuyao", "六爻纳甲起卦排盘（本卦变卦、六亲六神、月建日辰、动爻空亡）", ["question", "yongShenTargets", "date"]),
    ("meihua", "梅花易数起卦排盘（体用生克、互卦变卦）", ["question", "date"]),
    ("daliuren", "大六壬起课（天地盘、四课、三传、神将、课体）", ["date", "hour"]),
    ("xiaoliuren", "小六壬起课与掌诀推演", ["lunarMonth", "lunarDay", "hour"]),
    ("taiyi", "太乙神数排盘", ["mode", "date"]),
    ("tarot", "塔罗牌阵抽取与牌面结构信息", []),
    ("almanac", "择日万年历与当日干支宜忌神煞", []),
)

CHART_TOOL_NAMES = {name for name, _, _ in CHART_TOOL_FALLBACK_SPECS}

WILLFATE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "willfate_doctor",
        "description": "自检 WillFate 运行环境：Python、16 工具排盘运行时版本、本地数据目录（~/.willfate）、个人档案与书库条数",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "willfate_warmstart",
        "description": "初始化本地数据目录并生成温启动简报（含当下干支锚点、个人事实档案、沟通偏好、已缓存盘面、历史解读记录；首次使用自动标记冷启动）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "readingsLimit": {"type": "number", "description": "附带最近几条解读复盘记录，默认 2"},
            },
        },
    },
    {
        "name": "willfate_profile_get",
        "description": "读取本地人物档案 JSON、事实台账 Markdown 与沟通偏好画像",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profileId": {"type": "string", "description": "默认 primary；第三方主体用 other:<代号>"},
            },
        },
    },
    {
        "name": "willfate_profile_ingest",
        "description": "将用户直述的客观现实事实写入本地长期记忆库与事实台账（严禁写入命理推算结论）",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profileId": {"type": "string", "description": "默认 primary"},
                "facts": {
                    "type": "array",
                    "description": "记忆条目数组：[{ kind: 'stable_fact|preference|relationship_context|emotional_pattern|trigger|coping_signal|event_summary', content, tags?, importance? }]",
                    "items": {"type": "object"},
                },
                "ledgerEntries": {
                    "type": "array",
                    "description": "写入 primary_profile_facts.md 的台账行：[{ category, content }]",
                    "items": {"type": "object"},
                },
                "openQuestions": {
                    "type": "array",
                    "description": "待后续核实的客观问题列表",
                    "items": {"type": "string"},
                },
                "profilePatch": {
                    "type": "object",
                    "description": "结构化基础资料更新（如 name, gender, birth_place, gregorian_birth, true_solar_time, bazi）",
                },
                "psychologicalProfile": {
                    "type": "string",
                    "description": "可选：更新沟通风格与心理假设备忘（Markdown 正文）",
                },
            },
        },
    },
    {
        "name": "willfate_memory_search",
        "description": "在本地个人长期记忆库（personal_memory.db）与用户自备古籍书库（books.db）中执行 FTS5 + 稀疏向量混合检索",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索问题或术数关键词"},
                "topK": {"type": "number", "description": "返回条数，默认 8"},
                "scope": {"type": "string", "enum": ["all", "memory", "books"], "description": "检索范围，默认 all"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "willfate_reading_log",
        "description": "管理本地解读校准日志（~/.willfate/readings/）：记录正式解读结论与应期窗口，或在现实发生后追加校准复盘",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "calibrate", "list"], "description": "默认 create"},
                "topic": {"type": "string", "description": "create 时的主题简称（如 2027事业窗口）"},
                "question": {"type": "string", "description": "create 时的用户原问题摘要"},
                "subject": {"type": "string", "description": "create 时的主体（primary 或 other:*）"},
                "chartSources": {"type": "array", "items": {"type": "string"}, "description": "引用的盘面缓存名或工具"},
                "conclusion": {"type": "string", "description": "核心结论正文"},
                "confidence": {"type": "string", "enum": ["strong", "medium", "weak"], "description": "证据等级，默认 medium"},
                "timingWindow": {"type": "string", "description": "应期窗口与成立条件"},
                "checkpoints": {"type": "array", "items": {"type": "string"}, "description": "可观察的待验证指标"},
                "reviewDate": {"type": "string", "description": "建议复盘日期 YYYY-MM-DD"},
                "file": {"type": "string", "description": "calibrate 时的目标日志文件名"},
                "originalJudgment": {"type": "string", "description": "calibrate 时的原判断"},
                "actualOutcome": {"type": "string", "description": "calibrate 时的现实结果"},
                "reasonForDiff": {"type": "string", "description": "calibrate 时的差异归因"},
                "limit": {"type": "number", "description": "list 时的返回数量，默认 10"},
            },
        },
    },
]


def _agent_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _charts_dir() -> Path:
    raw = os.getenv("WILLFATE_CHARTS_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return default_home_dir() / "charts"


def _safe_chart_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", str(name or "").strip()).strip("_")
    return (cleaned or "chart")[:48]


def _sqlite_table_count(db_path: Path, table: str) -> int:
    if not db_path.is_file():
        return 0
    try:
        with closing(sqlite3.connect(str(db_path))) as conn:
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            return int(row[0]) if row else 0
    except Exception:
        return 0


def _close_db(db: MemoryDB) -> None:
    if hasattr(db, "close") and callable(db.close):
        db.close()
    elif hasattr(db, "conn"):
        try:
            db.conn.close()
        except Exception:
            pass


def _augment_chart_tool_schema(tool_def: dict[str, Any]) -> dict[str, Any]:
    copied = json.loads(json.dumps(tool_def))
    schema = copied.setdefault("inputSchema", {"type": "object", "properties": {}})
    props = schema.setdefault("properties", {})
    props.setdefault(
        "saveAs",
        {
            "type": "string",
            "description": "可选：将该盘面自动缓存到 ~/.willfate/charts/<saveAs>.json 与 .md（如 primary_bazi）",
        },
    )
    return copied


def _fallback_chart_tools() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for name, desc, req in CHART_TOOL_FALLBACK_SPECS:
        props: dict[str, Any] = {k: {} for k in req}
        props["saveAs"] = {
            "type": "string",
            "description": "可选：将该盘面自动缓存到 ~/.willfate/charts/<saveAs>.json 与 .md",
        }
        out.append({
            "name": name,
            "description": desc,
            "inputSchema": {"type": "object", "properties": props, "required": req},
        })
    return out


class ChartBridgeSession:
    """Lazy, reusable stdio bridge to local `taibu-runtime/willfate-mcp.mjs`."""

    def __init__(self) -> None:
        self._client: StdioMcpClient | None = None
        self._cached_tools: list[dict[str, Any]] | None = None

    def _ensure_client(self) -> StdioMcpClient:
        if self._client is not None and self._client.proc is not None and self._client.proc.poll() is None:
            return self._client
        self.close()
        rt = resolve_chart_runtime()
        client = StdioMcpClient(rt.command, rt.args, timeout=60)
        client.__enter__()
        self._client = client
        return client

    def list_tools(self) -> list[dict[str, Any]]:
        if self._cached_tools is not None:
            return self._cached_tools
        try:
            client = self._ensure_client()
            payload = client.list_tools()
            raw_tools = (payload.get("result", payload) or {}).get("tools", [])
            if raw_tools:
                self._cached_tools = [_augment_chart_tool_schema(t) for t in raw_tools]
                return self._cached_tools
        except Exception:
            pass
        return _fallback_chart_tools()

    def call_chart_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        call_args = dict(arguments or {})
        save_as = str(call_args.pop("saveAs", "") or "").strip()
        try:
            client = self._ensure_client()
        except ChartRuntimeError as exc:
            raise RuntimeError(
                f"{exc} — 请先在仓库根目录运行 `python willfate_cli.py init --install-runtime` 安装排盘依赖。"
            ) from exc

        payload = client.call_tool(name, call_args)
        result = payload.get("result", payload)
        if save_as and isinstance(result, dict):
            c_dir = _charts_dir()
            c_dir.mkdir(parents=True, exist_ok=True)
            safe = _safe_chart_name(save_as)
            json_path = c_dir / f"{safe}.json"
            md_path = c_dir / f"{safe}.md"
            json_path.write_text(
                json.dumps({"tool": name, "args": call_args, "savedAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "raw": payload}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            texts = [
                item["text"]
                for item in (result.get("content") or [])
                if isinstance(item, dict) and isinstance(item.get("text"), str)
            ]
            if not texts and result.get("structuredContent") is not None:
                texts.append(json.dumps(result["structuredContent"], ensure_ascii=False, indent=2))
            md_path.write_text("\n".join(texts), encoding="utf-8")
            content_list = list(result.get("content") or [])
            content_list.append({
                "type": "text",
                "text": f"\n[WillFate 已缓存盘面: {md_path}]",
            })
            result = {**result, "content": content_list}
        return result if isinstance(result, dict) else {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None


def _ensure_home_initialized() -> dict[str, str]:
    settings = load_settings()
    for folder in (
        settings.base_dir,
        settings.books_dir,
        settings.memory_dir,
        settings.memory_dir / "profiles",
        _charts_dir(),
    ):
        folder.mkdir(parents=True, exist_ok=True)
    ensure_reading_templates(_repo_root(), settings.base_dir)
    for db_path in (settings.memory_db_path, settings.book_db_path):
        db = MemoryDB(db_path)
        try:
            db.init_schema()
        finally:
            _close_db(db)
    return {
        "home": str(settings.base_dir),
        "memory_db": str(settings.memory_db_path),
        "book_db": str(settings.book_db_path),
        "books_dir": str(settings.books_dir),
    }


def _handle_native_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    agent_dir = _agent_root()
    if str(agent_dir) not in sys.path:
        sys.path.insert(0, str(agent_dir))

    if name == "willfate_doctor":
        settings = load_settings()
        try:
            rt = resolve_chart_runtime()
            chart_rt = {"ready": True, "versions": rt.engine_versions}
        except Exception as exc:
            chart_rt = {"ready": False, "error": str(exc)}
        facts_file = settings.memory_dir / "profiles" / "primary_profile_facts.md"
        return {
            "python": sys.version.split()[0],
            "willfateHome": str(settings.base_dir),
            "chartRuntime": chart_rt,
            "profileInitialized": facts_file.is_file(),
            "memoryCount": _sqlite_table_count(settings.memory_db_path, "memories"),
            "bookChunkCount": _sqlite_table_count(settings.book_db_path, "chunks"),
            "booksDir": str(settings.books_dir),
            "chartsDir": str(_charts_dir()),
        }

    if name == "willfate_warmstart":
        _ensure_home_initialized()
        from scripts.willfate_warmstart import build_warmstart_briefing
        limit = int(args.get("readingsLimit", 2))
        return build_warmstart_briefing(readings_limit=limit)

    if name == "willfate_profile_get":
        _ensure_home_initialized()
        settings = load_settings()
        profile_id = str(args.get("profileId") or "primary").strip() or "primary"
        safe_id = profile_id.replace(":", "_")
        db = MemoryDB(settings.memory_db_path)
        try:
            db.init_schema()
            structured = db.get_profile(profile_id) or {}
        finally:
            _close_db(db)
        facts_path = settings.memory_dir / "profiles" / f"{safe_id}_profile_facts.md"
        psych_path = settings.memory_dir / "profiles" / f"{safe_id}_psychological_profile.md"
        return {
            "profileId": profile_id,
            "structuredProfile": structured,
            "factsLedger": facts_path.read_text(encoding="utf-8") if facts_path.is_file() else "",
            "psychologicalProfile": psych_path.read_text(encoding="utf-8") if psych_path.is_file() else "",
        }

    if name == "willfate_profile_ingest":
        _ensure_home_initialized()
        from scripts.account_profile_ingest import ingest_profile_spec
        profile_id = str(args.get("profileId") or "primary").strip() or "primary"
        spec = {
            "facts": args.get("facts") or [],
            "ledger_entries": args.get("ledgerEntries") or [],
            "open_questions": args.get("openQuestions") or [],
            "profile_patch": args.get("profilePatch") or {},
            "psychological_profile": args.get("psychologicalProfile") or "",
        }
        return ingest_profile_spec(spec, profile_id=profile_id)

    if name == "willfate_memory_search":
        _ensure_home_initialized()
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("query 不能为空")
        top_k = max(1, min(30, int(args.get("topK", 8))))
        scope = str(args.get("scope") or "all").strip().lower()
        settings = load_settings()
        book_chunks = _sqlite_table_count(settings.book_db_path, "chunks")
        min_books = 0 if (scope == "memory" or book_chunks == 0) else min(3, top_k)

        mem_db = MemoryDB(settings.memory_db_path)
        book_db = MemoryDB(settings.book_db_path)
        try:
            mem_db.init_schema()
            book_db.init_schema()
            retriever = HybridRetriever(settings, mem_db, book_db)
            hits = retriever.hybrid_search(query, top_k=top_k, min_book_hits=min_books)
            items = []
            for h in hits:
                if scope == "memory" and h.item_type != "memory":
                    continue
                if scope == "books" and h.item_type != "book":
                    continue
                snippet = (
                    LangMemStyleExtractor.display_content(h.content)
                    if h.item_type == "memory"
                    else h.content
                )
                items.append({
                    "type": h.item_type,
                    "title": h.title,
                    "citation": h.citation,
                    "source": h.source,
                    "score": round(float(h.score), 4),
                    "snippet": str(snippet or "")[:400],
                })
            return {
                "query": query,
                "scope": scope,
                "bookCorpusAvailable": book_chunks > 0,
                "count": len(items),
                "hits": items,
            }
        finally:
            _close_db(mem_db)
            _close_db(book_db)

    if name == "willfate_reading_log":
        _ensure_home_initialized()
        action = str(args.get("action") or "create").strip().lower()
        if action == "list":
            items = list_readings(limit=int(args.get("limit", 10)))
            return {"count": len(items), "readings": items}
        if action == "calibrate":
            return calibrate_reading(
                file=str(args.get("file") or ""),
                original_judgment=str(args.get("originalJudgment") or ""),
                actual_outcome=str(args.get("actualOutcome") or ""),
                reason_for_diff=str(args.get("reasonForDiff") or ""),
            )
        return log_reading(
            topic=str(args.get("topic") or "正式解读"),
            question=str(args.get("question") or ""),
            subject=str(args.get("subject") or "primary"),
            chart_sources=args.get("chartSources") or [],
            conclusion=str(args.get("conclusion") or ""),
            confidence=str(args.get("confidence") or "medium"),
            timing_window=str(args.get("timingWindow") or ""),
            checkpoints=args.get("checkpoints") or [],
            review_date=str(args.get("reviewDate") or ""),
        )

    raise KeyError(name)


def _envelope(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error_envelope(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle_mcp_message(msg: dict[str, Any], bridge: ChartBridgeSession | None = None) -> dict[str, Any] | None:
    own_bridge = bridge is None
    active_bridge = bridge or ChartBridgeSession()
    try:
        msg_id = msg.get("id")
        method = msg.get("method")
        if method == "initialize":
            return _envelope(msg_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            })
        if method == "notifications/initialized":
            return None
        if method == "ping":
            return _envelope(msg_id, {})
        if method == "tools/list":
            tools = [*WILLFATE_TOOLS, *active_bridge.list_tools()]
            return _envelope(msg_id, {"tools": tools})
        if method == "tools/call":
            params = msg.get("params") or {}
            name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            native_names = {t["name"] for t in WILLFATE_TOOLS}
            if name not in native_names and name not in CHART_TOOL_NAMES:
                return _error_envelope(msg_id, -32602, f"未知工具：{name}")
            try:
                if name in native_names:
                    payload = _handle_native_tool(name, arguments)
                    return _envelope(msg_id, {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                    })
                chart_result = active_bridge.call_chart_tool(name, arguments)
                return _envelope(msg_id, chart_result)
            except Exception as exc:
                return _envelope(msg_id, {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                })
        return _error_envelope(msg_id, -32601, f"Method not found: {method}")
    finally:
        if own_bridge:
            active_bridge.close()


def run_stdio_server() -> int:
    in_stream = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    out_stream = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True)
    # Redirect stray print/log calls during tool execution to stderr so stdout stays pure JSON-RPC.
    orig_stdout = sys.stdout
    sys.stdout = sys.stderr
    bridge = ChartBridgeSession()
    try:
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                out_stream.write(json.dumps(_error_envelope(None, -32700, "Parse error"), ensure_ascii=False) + "\n")
                out_stream.flush()
                continue
            resp = handle_mcp_message(msg, bridge=bridge)
            if resp is not None:
                out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out_stream.flush()
    finally:
        bridge.close()
        sys.stdout = orig_stdout
    return 0
