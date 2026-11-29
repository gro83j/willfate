# -*- coding: utf-8 -*-
"""willfate 排盘 MCP 命令行助手（任意本地 AI 助手 / CLI 共用）。

用法示例（虚构人物示例）:
  python agent/scripts/mingli_mcp.py --list
  python agent/scripts/mingli_mcp.py --tool bazi --args '{"gender":"male","birthYear":1995,"birthMonth":6,"birthDay":15,"birthHour":12,"birthMinute":0,"birthPlace":"北京","longitude":116.4074,"detailLevel":"full"}'
  python agent/scripts/mingli_mcp.py --tool qimen --args-file args.json --out-name qimen_now
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parents[1]
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from fortune_agents.config import default_home_dir
from fortune_agents.mcp_client import StdioMcpClient

ENTRY = str(AGENT_ROOT / "external" / "taibu-runtime" / "willfate-mcp.mjs")


def _default_charts_dir() -> Path:
    raw = os.getenv("WILLFATE_CHARTS_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return default_home_dir() / "charts"


def _load_args(inline: str | None, args_file: str | None) -> dict:
    if inline:
        return json.loads(inline)
    if args_file:
        return json.loads(Path(args_file).read_text(encoding="utf-8"))
    return {}


def _extract_text(body) -> str:
    if not isinstance(body, dict):
        return ""
    texts = []
    for item in body.get("content") or []:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            texts.append(item["text"])
    structured = body.get("structuredContent")
    if not texts and structured is not None:
        texts.append(json.dumps(structured, ensure_ascii=False, indent=1))
    return "\n".join(texts)


def main() -> int:
    parser = argparse.ArgumentParser(description="willfate taibu MCP chart CLI")
    parser.add_argument("--tool", help="MCP tool name, e.g. bazi/ziwei/qimen/liuyao")
    parser.add_argument("--args", help="JSON object string")
    parser.add_argument("--args-file", help="path to JSON file with arguments")
    parser.add_argument("--out-dir", default=str(_default_charts_dir()))
    parser.add_argument("--out-name", help="default: <yyyymmdd_HHMM>_<tool>")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--list", action="store_true", help="list tools and required args")
    args = parser.parse_args()

    if args.list:
        with StdioMcpClient("node", [ENTRY], timeout=args.timeout) as client:
            payload = client.list_tools()
        tools = (payload.get("result", payload) or {}).get("tools", [])
        print(json.dumps([
            {"name": t.get("name"), "required": (t.get("inputSchema") or {}).get("required", [])}
            for t in tools
        ], ensure_ascii=False, indent=1))
        return 0

    if not args.tool:
        parser.error("--tool is required (or use --list)")
    tool_args = _load_args(args.args, args.args_file)
    out_dir = Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    name = args.out_name or time.strftime("%Y%m%d_%H%M") + "_" + args.tool

    with StdioMcpClient("node", [ENTRY], timeout=args.timeout) as client:
        payload = client.call_tool(args.tool, tool_args)

    body = payload.get("result", payload)
    json_path = out_dir / (name + ".json")
    md_path = out_dir / (name + ".md")
    json_path.write_text(
        json.dumps({"tool": args.tool, "args": tool_args, "raw": payload}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    text = _extract_text(body)
    md_path.write_text(text, encoding="utf-8")
    text_len = len(text)
    print(json.dumps({
        "ok": True,
        "tool": args.tool,
        "chars": text_len,
        "json": str(json_path),
        "md": str(md_path),
        "preview": (text[:120].encode("ascii", "replace").decode("ascii") if text else ""),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
