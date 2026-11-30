from __future__ import annotations

"""Ingest user-stated profile facts into the local willfate memory store.

This is the write-back path for real-life facts the user tells the agent
(birth data, residence, occupation, stage goals, communication preferences...).
It deliberately excludes any divination/reading conclusion: those belong in
reading logs and chart caches, never in the canonical personal profile.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fortune_agents.config import load_settings
from fortune_agents.memory_db import MemoryDB
from fortune_agents.memory_extractor import ExtractedMemory, LangMemStyleExtractor
from fortune_agents.retriever import HybridRetriever

FACT_KINDS = {
    "stable_fact",
    "preference",
    "relationship_context",
    "emotional_pattern",
    "trigger",
    "coping_signal",
    "event_summary",
}
TZ = timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def normalize(text: str) -> str:
    return " ".join(str(text or "").split())


def stored_text(content: str) -> str:
    try:
        payload = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return content
    if isinstance(payload, dict) and payload.get("memory"):
        return str(payload["memory"])
    return content


def existing_memory_texts(db: MemoryDB) -> set[str]:
    out: set[str] = set()
    for row in db.all_memories():
        out.add(normalize(stored_text(str(row["content"] or ""))))
    return out


def append_ledger(path: Path, spec: dict, date_str: str, profile_id: str) -> None:
    entries = spec.get("ledger_entries") or []
    questions = spec.get("open_questions") or []
    if not entries and not questions:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# 个人档案事实台账（用户直述）\n\n"
        "> 只记录用户本人陈述的客观事实与计划（出生信息、现居地、职业、阶段目标、沟通偏好等），"
        "不记录命理/占卜测算结论。\n"
        f"> profile: {profile_id}；更新: {date_str}\n\n"
    )
    if path.exists():
        existing = path.read_text(encoding="utf-8")
    else:
        existing = header
    to_add: list[str] = []
    if date_str not in existing:
        to_add.extend(["", f"## {date_str}"])
    for entry in entries:
        if isinstance(entry, str):
            category, content, ref = "", entry.strip(), ""
        else:
            category = str(entry.get("category", "")).strip()
            content = str(entry.get("content", "")).strip()
            ref = str(entry.get("ref", "")).strip()
        if not content:
            continue
        line = f"- [{category}] {content}" if category else f"- {content}"
        if ref:
            line += f"（来源 {ref}）"
        if line not in existing and line not in to_add:
            to_add.append(line)
    for question in questions:
        text = str(question).strip()
        if not text:
            continue
        line = f"- 待补：{text}"
        if line not in existing and line not in to_add:
            to_add.append(line)
    if not to_add:
        return
    text = existing.rstrip() + "\n" + "\n".join(to_add).strip("\n") + "\n"
    path.write_text(text, encoding="utf-8")


def merge_profile_payload(db: MemoryDB, profile_id: str, patch: dict) -> dict:
    payload = db.get_profile(profile_id) or {"profile_id": profile_id}
    for key, value in patch.items():
        current = payload.get(key)
        if isinstance(value, dict) and isinstance(current, dict):
            merged = dict(current)
            merged.update(value)
            payload[key] = merged
        else:
            payload[key] = value
    payload["facts_updated_at"] = now_iso()
    db.upsert_profile(profile_id, payload, source="profile-facts-ingest")
    return payload


def _close_db(db: MemoryDB) -> None:
    if hasattr(db, "close") and callable(db.close):
        db.close()
    elif hasattr(db, "conn"):
        try:
            db.conn.close()
        except Exception:
            pass


def ingest_profile_spec(
    spec: dict[str, Any],
    *,
    profile_id: str = "primary",
    source: str = "user-profile-ingest",
    ledger_path: str | Path | None = None,
    date_str: str = "",
    dry_run: bool = False,
    no_reindex: bool = False,
) -> dict[str, Any]:
    settings = load_settings()
    db = MemoryDB(settings.memory_db_path)
    try:
        db.init_schema()
        retriever = HybridRetriever(settings, db, db)
        existing = existing_memory_texts(db)
        effective_date = date_str.strip() or datetime.now(TZ).date().isoformat()

        added: list[dict[str, Any]] = []
        skipped: list[str] = []
        for item in spec.get("facts") or []:
            content = normalize(item.get("content", ""))
            kind = str(item.get("kind", "stable_fact")).strip() or "stable_fact"
            if kind not in FACT_KINDS:
                raise ValueError(f"unsupported kind: {kind}")
            if not content:
                continue
            if content in existing:
                skipped.append(content)
                continue
            raw_tags = item.get("tags", "")
            tags = ",".join(str(x).strip() for x in raw_tags if str(x).strip()) if isinstance(raw_tags, list) else str(raw_tags or "").strip()
            metadata: dict[str, Any] = {
                "ingested_at": now_iso(),
                "source": "account-profile-ingest",
                "user_stated": True,
                "exclude_from_readings": True,
            }
            ref = str(item.get("ref", "")).strip()
            if ref:
                metadata["ref"] = ref
            payload = LangMemStyleExtractor.serialize_content(
                ExtractedMemory(
                    kind=kind,
                    content=content,
                    tags=tags,
                    importance=int(item.get("importance", 7)),
                    metadata=metadata,
                )
            )
            if dry_run:
                added.append({"kind": kind, "content": content, "dry_run": True})
                continue
            memory_id = retriever.remember(
                content=payload,
                kind=kind,
                source=source,
                tags=tags,
                reindex=False,
            )
            existing.add(content)
            added.append({"id": memory_id, "kind": kind, "content": content})

        result: dict[str, Any] = {
            "db": str(settings.memory_db_path),
            "profile_id": profile_id,
            "dry_run": bool(dry_run),
            "added": added,
            "skipped": skipped,
        }

        if not dry_run:
            rebuilt = None
            if added and not no_reindex:
                rebuilt = retriever.rebuild_memory_vectors()
            safe_id = str(profile_id or "primary").replace(":", "_")
            resolved_ledger = (
                Path(ledger_path).expanduser()
                if ledger_path
                else settings.memory_dir / "profiles" / f"{safe_id}_profile_facts.md"
            )
            append_ledger(resolved_ledger, spec, effective_date, profile_id)

            psych_note = str(spec.get("psychological_profile") or "").strip()
            if psych_note:
                psych_path = settings.memory_dir / "profiles" / f"{safe_id}_psychological_profile.md"
                psych_path.parent.mkdir(parents=True, exist_ok=True)
                psych_path.write_text(psych_note + "\n", encoding="utf-8")
                result["psychological_profile"] = str(psych_path)

            payload_out = None
            patch = spec.get("profile_patch") or {}
            if patch:
                payload_out = merge_profile_payload(db, profile_id, patch)
            result["rebuilt"] = rebuilt
            result["ledger"] = str(resolved_ledger)
            if payload_out is not None:
                result["profile_keys"] = sorted(payload_out.keys())
                result["facts_updated_at"] = payload_out.get("facts_updated_at")
        return result
    finally:
        _close_db(db)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Write user-stated facts into the personal profile")
    parser.add_argument("--facts", required=True, help="JSON file: facts/ledger_entries/profile_patch")
    parser.add_argument("--profile-id", default="primary")
    parser.add_argument("--source", default="user-profile-ingest")
    parser.add_argument("--ledger", default="", help="override ledger markdown path")
    parser.add_argument("--date", default="", help="ledger date label (default: today, Asia/Shanghai)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-reindex", action="store_true")
    args = parser.parse_args()

    spec = json.loads(Path(args.facts).read_text(encoding="utf-8"))
    try:
        result = ingest_profile_spec(
            spec,
            profile_id=args.profile_id,
            source=args.source,
            ledger_path=args.ledger or None,
            date_str=args.date,
            dry_run=args.dry_run,
            no_reindex=args.no_reindex,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
