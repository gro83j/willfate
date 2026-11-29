from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fortune_agents.memory_db import MemoryDB
from fortune_agents.memory_extractor import LangMemStyleExtractor
from fortune_agents.retriever import HybridRetriever
from fortune_agents.config import load_settings


EXTRACTED_KINDS = {
    "stable_fact",
    "emotional_pattern",
    "preference",
    "event_summary",
    "relationship_context",
    "trigger",
    "coping_signal",
}


def strip_prefix(kind: str, content: str) -> str:
    text = (content or "").strip()
    if kind == "session_user" and "用户问题:" in text:
        return text.split("用户问题:", 1)[1].strip()
    if kind.startswith("session_assistant") and "助手回复:" in text:
        return text.split("助手回复:", 1)[1].strip()
    return text


def existing_fingerprints(db: MemoryDB) -> set[str]:
    out: set[str] = set()
    for row in db.all_memories():
        if str(row["kind"] or "") not in EXTRACTED_KINDS:
            continue
        try:
            payload = json.loads(str(row["content"] or ""))
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            fp = str((payload.get("metadata") or {}).get("fingerprint", "")).strip()
            if fp:
                out.add(fp)
    return out


def iter_pairs(db: MemoryDB) -> list[tuple[int, int, str, str]]:
    rows = db.all_memories()
    pairs: list[tuple[int, int, str, str]] = []
    pending_user: tuple[int, str] | None = None
    for row in rows:
        kind = str(row["kind"] or "").strip()
        content = strip_prefix(kind, str(row["content"] or ""))
        if not content:
            continue
        if kind == "session_user":
            pending_user = (int(row["id"]), content)
            continue
        if kind.startswith("session_assistant") and pending_user:
            pairs.append((pending_user[0], int(row["id"]), pending_user[1], content))
            pending_user = None
    return pairs


def backfill(db_path: Path, limit: int = 0, rebuild_index: bool = True) -> dict:
    settings = load_settings()
    db = MemoryDB(db_path)
    db.init_schema()
    try:
        extractor = LangMemStyleExtractor(existing_fingerprints(db))
        retriever = HybridRetriever(settings, db, db)
        pairs = iter_pairs(db)
        if limit > 0:
            pairs = pairs[-limit:]
        stored_ids: list[int] = []
        for raw_user_id, raw_assistant_id, question, reply in pairs:
            items = extractor.extract(question=question, reply=reply, response_mode="chat")
            for item in items:
                metadata = dict(item.metadata or {})
                metadata.update(
                    {
                        "raw_user_memory_id": raw_user_id,
                        "raw_assistant_memory_id": raw_assistant_id,
                        "response_mode": "chat",
                        "backfilled": True,
                    }
                )
                memory_id = retriever.remember(
                    content=LangMemStyleExtractor.serialize_content(
                        type(item)(
                            kind=item.kind,
                            content=item.content,
                            tags=item.tags,
                            importance=item.importance,
                            metadata=metadata,
                        )
                    ),
                    kind=item.kind,
                    source="langmem-backfill",
                    tags=item.tags,
                    reindex=False,
                )
                stored_ids.append(memory_id)
        index_report = retriever.rebuild_memory_vectors() if rebuild_index else {}
        return {
            "db_path": str(db_path),
            "pairs_seen": len(pairs),
            "stored_count": len(stored_ids),
            "stored_memory_ids": stored_ids,
            "index": index_report,
        }
    finally:
        db.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Backfill extracted personal memories from raw session turns.")
    default_db = Path(os.getenv("WILLFATE_HOME", str(Path.home() / ".willfate"))) / "memory_store" / "personal_memory.db"
    parser.add_argument("--db", default=str(default_db))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--no-rebuild-index", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    report = backfill(Path(args.db), limit=args.limit, rebuild_index=not args.no_rebuild_index)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
