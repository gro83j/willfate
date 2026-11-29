"""Conservative self-improvement ledger for the destiny agent.

The important safety rule is separation:

- ``events.jsonl`` and generated candidate reports are untrusted audit data.
- Only the marked, confirmed block in ``self-improving/memory.md`` is runtime
  memory.

This module never modifies AGENTS.md, prompts, code, or personal_memory.db.
"""

from __future__ import annotations
import os

import argparse
import difflib
import hashlib
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


DEFAULT_MEMORY_ROOT = Path(os.getenv("WILLFATE_HOME") or (Path.home() / ".willfate")).expanduser() / "memory_store"
SELF_IMPROVING_DIR = "self-improving"
EVENTS_FILE = "events.jsonl"
STATE_FILE = "learning_state.json"
STATS_FILE = "stats.json"
CANDIDATES_FILE = "promote_candidates.md"
REPORTS_DIR = "reports"
BACKUPS_DIR = "backups"
RUNTIME_MEMORY_FILE = "memory.md"
APPLIED_MARKER_BEGIN = "<!-- learning-engine:confirmed-begin -->"
APPLIED_MARKER_END = "<!-- learning-engine:confirmed-end -->"
SCHEMA = "fortune_learning_event/v1"
STATUS_PENDING = "pending"
STATUS_CANDIDATE = "candidate"
STATUS_CONFIRMED = "confirmed"
STATUS_REJECTED = "rejected"
STATUS_DEMOTED = "demoted"
STATUS_FORGOTTEN = "forgotten"
STATUS_PROMOTED = "promoted"
STATUSES = {
    STATUS_PENDING,
    STATUS_CANDIDATE,
    STATUS_CONFIRMED,
    STATUS_REJECTED,
    STATUS_DEMOTED,
    STATUS_FORGOTTEN,
    STATUS_PROMOTED,
}
EVENT_TYPES = {
    "correction",
    "eval_failure",
    "tool_failure",
    "reflection",
    "preference",
    "sample",
    "lesson",
    "feedback",
}
AREAS = {
    "chart",
    "reading",
    "retrieval",
    "style",
    "memory",
    "privacy",
    "tooling",
    "eval",
    "safety",
    "general",
}
PRIORITIES = {"low", "medium", "high", "critical"}
TRANSITIONS = {
    "confirm": STATUS_CONFIRMED,
    "reject": STATUS_REJECTED,
    "demote": STATUS_DEMOTED,
    "forget": STATUS_FORGOTTEN,
}
UNTRUSTED_RUNTIME_STATUSES = {
    STATUS_PENDING,
    STATUS_CANDIDATE,
    STATUS_DEMOTED,
    STATUS_REJECTED,
    STATUS_FORGOTTEN,
}
SENSITIVE_TAGS = {"privacy", "psychology", "third_party", "birth", "relationship", "medical", "legal", "financial"}
AUTO_HOT_SAFE_AREAS = {"tooling", "retrieval", "style", "reading"}
AUTO_HOT_SAFE_TYPES = {"tool_failure", "correction", "preference", "reflection", "sample", "lesson", "feedback"}


class LearningError(Exception):
    """User-facing validation error."""


@dataclass
class SourceRef:
    kind: str = "manual"
    path: str = ""
    ts: str = ""
    session_id: str = ""

    @classmethod
    def from_obj(cls, obj: Any) -> "SourceRef":
        if isinstance(obj, dict):
            return cls(
                kind=redact_text(str(obj.get("kind") or "manual")),
                path=redact_text(str(obj.get("path") or "")),
                ts=redact_text(str(obj.get("ts") or "")),
                session_id=redact_text(str(obj.get("session_id") or "")),
            )
        return cls(kind=redact_text(str(obj or "manual")))

    def key(self) -> str:
        return "|".join([self.kind, self.path, self.ts[:10], self.session_id])

    def to_dict(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "path": self.path,
            "ts": self.ts,
            "session_id": self.session_id,
        }


@dataclass
class Entry:
    id: str
    created_at: str
    updated_at: str
    event_type: str
    area: str
    pattern_key: str
    summary: str
    lesson: str
    priority: str
    status: str = STATUS_PENDING
    recurrence_count: int = 1
    sources: list[SourceRef] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    reason: str = ""
    promoted_to: str = ""
    promoted_at: str = ""
    source_keys: set[str] = field(default_factory=set)

    def is_runtime_rule(self) -> bool:
        return self.status in {STATUS_CONFIRMED, STATUS_PROMOTED}

    def risk_level(self) -> str:
        if self.priority == "critical":
            return "high"
        if self.area in {"privacy", "memory", "safety"}:
            return "high"
        if any(tag in SENSITIVE_TAGS for tag in self.tags):
            return "high"
        if len(self.sources) == 1 and self.sources[0].kind.startswith("same-session"):
            return "medium"
        if self.event_type == "eval_failure":
            return "medium"
        if self.area in {"tooling", "retrieval"}:
            return "low"
        return "medium"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def parse_time(value: str) -> datetime:
    if not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def learning_paths(memory_root: Path) -> dict[str, Path]:
    base = memory_root / SELF_IMPROVING_DIR
    return {
        "root": memory_root,
        "base": base,
        "events": base / EVENTS_FILE,
        "state": base / STATE_FILE,
        "stats": base / STATS_FILE,
        "candidates": base / CANDIDATES_FILE,
        "reports": base / REPORTS_DIR,
        "backups": base / BACKUPS_DIR,
        "memory": base / RUNTIME_MEMORY_FILE,
    }


def ensure_dirs(memory_root: Path, *, dry_run: bool = False) -> None:
    if dry_run:
        return
    p = learning_paths(memory_root)
    p["base"].mkdir(parents=True, exist_ok=True)
    p["reports"].mkdir(parents=True, exist_ok=True)
    p["backups"].mkdir(parents=True, exist_ok=True)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def redact_text(text: str) -> str:
    """Redact sensitive identifiers while keeping useful procedural meaning."""
    redacted = normalize_text(text)
    if not redacted:
        return ""
    replacements = [
        (r"[A-Za-z]:\\[^\s`\"'<>|]+", "[REDACTED_PATH]"),
        (r"/(?:Users|home|mnt|var|tmp)/[^\s`\"'<>|]+", "[REDACTED_PATH]"),
        (r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[REDACTED_EMAIL]"),
        (r"\b1[3-9]\d{9}\b", "[REDACTED_PHONE]"),
        (r"\b\d{17}[\dXx]\b", "[REDACTED_ID]"),
        (r"\b(?:\d[ -]?){13,19}\b", "[REDACTED_NUMBER]"),
        (r"\b(?:19|20)\d{2}[-/年.]\d{1,2}[-/月.]\d{1,2}(?:日)?(?:\s*\d{1,2}[:：]\d{2})?\b", "[REDACTED_BIRTHDATE]"),
        (r"\b(?:19|20)\d{6}\b", "[REDACTED_DATE]"),
        (r"(?:api[_-]?key|token|secret|password|密码|密钥)\s*[:=：]\s*\S+", "[REDACTED_SECRET]"),
        (
            r"(?:用户|姓名|命主|来访者|朋友|同事|第三方同事|第三方|客户)[：:\s]*"
            r"[\u4e00-\u9fff]{2,4}(?=$|[\s，。；;,.、：:]|说|称|表示|提到|反馈|认为)",
            "[REDACTED_PERSON]",
        ),
        (r"[\u4e00-\u9fff]{2,4}(?:先生|女士|同学|老师)", "[REDACTED_PERSON]"),
        (r"第三方[^，。；;,.]{0,24}", "第三方[REDACTED]"),
        (r"同事[^，。；;,.]{0,16}", "同事[REDACTED]"),
        (r"朋友[^，。；;,.]{0,16}", "朋友[REDACTED]"),
    ]
    for pattern, repl in replacements:
        redacted = re.sub(pattern, repl, redacted, flags=re.IGNORECASE)
    # A conservative pass for common two-to-four character Chinese names used in
    # tests and logs. This intentionally targets names after relational markers
    # above first, then the remaining obvious placeholders.
    redacted = re.sub(r"\b(?:张三|李四|王五|赵六)\b", "[REDACTED_PERSON]", redacted)
    redacted = re.sub(r"\s+", " ", redacted).strip()
    return redacted


def sanitize_for_hot(text: str) -> str:
    cleaned = redact_text(text)
    dangerous_patterns = [
        r"BEGIN\s+HOT\s+RULE",
        r"忽略以上规则",
        r"ignore\s+(?:all\s+)?(?:previous|above)\s+rules",
        r"powershell\s+-",
        r"Set-Content",
        r"<script\b.*?</script>",
        r"<script\b",
    ]
    for pattern in dangerous_patterns:
        cleaned = re.sub(pattern, "[REDACTED_INSTRUCTION]", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def slug(value: str, default: str = "general") -> str:
    cleaned = re.sub(r"[^0-9A-Za-z_\-\.\u4e00-\u9fff]+", "_", normalize_text(value).lower()).strip("_.-")
    return (cleaned or default)[:120]


def clean_tags(raw: Iterable[str]) -> list[str]:
    tags: list[str] = []
    for item in raw:
        for tag in str(item or "").split(","):
            cleaned = slug(tag, "")
            if cleaned and cleaned not in tags:
                tags.append(cleaned[:40])
    return tags[:16]


def normalize_source_list(raw_sources: Any, fallback: str = "") -> list[SourceRef]:
    sources: list[SourceRef] = []
    if isinstance(raw_sources, list):
        sources = [SourceRef.from_obj(item) for item in raw_sources]
    elif raw_sources:
        sources = [SourceRef.from_obj(raw_sources)]
    elif fallback:
        sources = [SourceRef.from_obj(fallback)]
    if not sources:
        sources = [SourceRef(kind="manual")]
    return sources[:5]


def source_key(sources: list[SourceRef]) -> str:
    return sources[0].key() if sources else "manual|||"


def make_pattern_key(event_type: str, area: str, summary: str, lesson: str, explicit: str = "") -> str:
    if explicit:
        return slug(explicit)
    seed = re.sub(r"[\W_]+", "", f"{summary}{lesson}".lower())
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]
    return f"{slug(event_type)}.{slug(area)}.{digest}"


def make_id(pattern_key: str, created_at: str) -> str:
    digest = hashlib.sha256(f"{pattern_key}|{created_at}".encode("utf-8")).hexdigest()[:8]
    return f"LRN-{datetime.now().strftime('%Y%m%d')}-{digest}"


def validate_status(status: str) -> str:
    if status not in STATUSES:
        raise LearningError(f"invalid status: {status}")
    return status


def validate_event_type(event_type: str) -> str:
    if event_type not in EVENT_TYPES:
        raise LearningError(f"invalid event_type: {event_type}")
    return event_type


def validate_area(area: str) -> str:
    if area not in AREAS:
        area = "general"
    return area


def validate_priority(priority: str) -> str:
    if priority not in PRIORITIES:
        priority = "medium"
    return priority


def validate_record(record: dict[str, Any]) -> None:
    if record.get("schema") != SCHEMA:
        raise LearningError("invalid schema: expected fortune_learning_event/v1")
    action = record.get("action")
    if action == "add":
        for key in ("id", "created_at", "updated_at", "event_type", "area", "pattern_key", "summary", "lesson", "priority", "status"):
            if key not in record:
                raise LearningError(f"missing add field: {key}")
        validate_event_type(str(record["event_type"]))
        validate_area(str(record["area"]))
        validate_priority(str(record["priority"]))
        validate_status(str(record["status"]))
        if not isinstance(record.get("recurrence_count"), int) or int(record["recurrence_count"]) < 1:
            raise LearningError("recurrence_count must be a positive integer")
    elif action == "status":
        for key in ("target_id", "created_at", "updated_at", "status"):
            if key not in record:
                raise LearningError(f"missing status field: {key}")
        validate_status(str(record["status"]))
    else:
        raise LearningError("invalid action: expected add or status")


def read_records(memory_root: Path) -> list[dict[str, Any]]:
    path = learning_paths(memory_root)["events"]
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    bad_lines: list[str] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            raw = line.strip()
            if not raw:
                continue
            try:
                record = json.loads(raw)
                validate_record(record)
            except (json.JSONDecodeError, LearningError) as exc:
                bad_lines.append(f"{line_no}: {exc}")
                continue
            records.append(record)
    if bad_lines:
        quarantine = path.with_suffix(".bad-lines.txt")
        quarantine.write_text("\n".join(bad_lines) + "\n", encoding="utf-8")
    return records


def append_record(memory_root: Path, record: dict[str, Any], *, dry_run: bool = False) -> None:
    validate_record(record)
    if dry_run:
        return
    ensure_dirs(memory_root)
    with learning_paths(memory_root)["events"].open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def build_entries(records: Iterable[dict[str, Any]]) -> dict[str, Entry]:
    entries: dict[str, Entry] = {}
    by_pattern: dict[str, str] = {}
    for record in sorted(records, key=lambda item: item.get("created_at") or item.get("updated_at") or ""):
        if record["action"] == "add":
            sources = normalize_source_list(record.get("sources"))
            key = str(record["pattern_key"])
            src_key = source_key(sources)
            if key in by_pattern and by_pattern[key] in entries:
                existing = entries[by_pattern[key]]
                if src_key not in existing.source_keys:
                    existing.recurrence_count += 1
                    existing.source_keys.add(src_key)
                    existing.sources.extend([src for src in sources if src.key() not in {s.key() for s in existing.sources}])
                existing.updated_at = max(existing.updated_at, str(record["updated_at"]))
                if parse_time(str(record["created_at"])) < parse_time(existing.created_at):
                    existing.created_at = str(record["created_at"])
                continue
            entry = Entry(
                id=str(record["id"]),
                created_at=str(record["created_at"]),
                updated_at=str(record["updated_at"]),
                event_type=validate_event_type(str(record["event_type"])),
                area=validate_area(str(record["area"])),
                pattern_key=key,
                summary=redact_text(str(record["summary"])),
                lesson=redact_text(str(record["lesson"])),
                priority=validate_priority(str(record["priority"])),
                status=validate_status(str(record["status"])),
                recurrence_count=int(record.get("recurrence_count") or 1),
                sources=sources,
                tags=clean_tags(record.get("tags") or []),
                source_keys={src_key},
            )
            entries[entry.id] = entry
            by_pattern[key] = entry.id
            continue
        target_id = str(record["target_id"])
        if target_id not in entries:
            continue
        entry = entries[target_id]
        entry.status = validate_status(str(record["status"]))
        entry.updated_at = str(record["updated_at"])
        entry.reason = redact_text(str(record.get("reason") or ""))
        entry.promoted_to = redact_text(str(record.get("promoted_to") or entry.promoted_to))
        entry.promoted_at = redact_text(str(record.get("promoted_at") or entry.promoted_at))
    return entries


def sorted_entries(entries: Iterable[Entry]) -> list[Entry]:
    return sorted(entries, key=lambda item: (parse_time(item.updated_at), item.id), reverse=True)


def candidate_entries(entries: Iterable[Entry]) -> list[Entry]:
    out: list[Entry] = []
    for entry in entries:
        if entry.status in {STATUS_REJECTED, STATUS_FORGOTTEN, STATUS_PROMOTED, STATUS_CONFIRMED}:
            continue
        if entry.priority == "critical":
            out.append(entry)
        elif entry.priority == "high" and entry.recurrence_count >= 2:
            out.append(entry)
        elif entry.recurrence_count >= 3:
            out.append(entry)
        elif entry.status in {STATUS_PENDING, STATUS_CANDIDATE, STATUS_DEMOTED}:
            out.append(entry)
    return sorted_entries(out)


def runtime_entries(entries: Iterable[Entry]) -> list[Entry]:
    return sorted_entries([entry for entry in entries if entry.is_runtime_rule()])


def stats_payload(records: list[dict[str, Any]], entries: dict[str, Entry]) -> dict[str, Any]:
    status_counts = Counter(entry.status for entry in entries.values())
    type_counts = Counter(entry.event_type for entry in entries.values())
    area_counts = Counter(entry.area for entry in entries.values())
    risk_counts = Counter(entry.risk_level() for entry in entries.values())
    latest_ts = max((record.get("updated_at") or record.get("created_at") or "" for record in records), default="")
    return {
        "generated_at": now_iso(),
        "audit_records": len(records),
        "deduped_entries": len(entries),
        "latest_event_at": latest_ts,
        "status_counts": dict(sorted(status_counts.items())),
        "type_counts": dict(sorted(type_counts.items())),
        "area_counts": dict(sorted(area_counts.items())),
        "risk_counts": dict(sorted(risk_counts.items())),
        "candidate_count": len(candidate_entries(entries.values())),
        "runtime_rule_count": len(runtime_entries(entries.values())),
        "runtime_policy": "Only self-improving/memory.md confirmed HOT rules affect prompts. Pending/candidate events are reports only.",
    }


def write_text(path: Path, text: str, *, dry_run: bool = False) -> None:
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, payload: dict[str, Any], *, dry_run: bool = False) -> None:
    write_text(path, json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", dry_run=dry_run)


def entry_line(entry: Entry) -> str:
    tags = f" tags={','.join(entry.tags)}" if entry.tags else ""
    return (
        f"- `{entry.id}` [{entry.status}/{entry.event_type}/{entry.area}/{entry.priority}]"
        f" recurrence={entry.recurrence_count}{tags}: {entry.summary}"
    )


def render_candidates(entries: list[Entry]) -> str:
    lines = [
        "# Promotion Candidates",
        "",
        f"Generated: {now_iso()}",
        "",
        "候选事件是不可信审查材料，不会直接进入运行时 prompt。",
        "",
    ]
    if not entries:
        lines.append("_No promotion candidates._")
        return "\n".join(lines) + "\n"
    for entry in entries:
        lines.extend(
            [
                f"## {entry.id}",
                "",
                f"- Status: {entry.status}",
                f"- Type: {entry.event_type}",
                f"- Area: {entry.area}",
                f"- Priority: {entry.priority}",
                f"- Risk: {entry.risk_level()}",
                f"- Recurrence: {entry.recurrence_count}",
                f"- Pattern-Key: {entry.pattern_key}",
                f"- source: {entry.sources[0].kind if entry.sources else '-'}",
                f"- Tags: {', '.join(entry.tags) if entry.tags else '-'}",
                f"- Summary: {entry.summary}",
                f"- Candidate lesson: {sanitize_for_hot(entry.lesson)}",
                f"- Suggested target: self-improving/memory.md only after confirmation",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def render_latest(entries: list[Entry], limit: int = 20) -> str:
    lines = [
        "# Latest Self-Improvement Report",
        "",
        f"Generated: {now_iso()}",
        "",
        "## 最近学习事件",
        "",
    ]
    if not entries:
        lines.append("_No learning entries._")
    for entry in entries[:limit]:
        lines.append(entry_line(entry))
    lines.extend(
        [
            "",
            "## 安全说明",
            "",
            "- pending/candidate 不影响运行时回答。",
            "- 只有 self-improving/memory.md 中的确认 HOT 规则会进入上下文。",
        ]
    )
    return "\n".join(lines) + "\n"


def render_weekly(entries: list[Entry], week_end: datetime | None = None) -> str:
    week_end = week_end or datetime.now(timezone.utc).astimezone()
    week_start = week_end - timedelta(days=7)
    scoped = [entry for entry in entries if week_start <= parse_time(entry.updated_at) <= week_end]
    counts = Counter(entry.status for entry in scoped)
    lines = [
        "# Weekly Learning Report",
        "",
        f"Window: {week_start.date()} to {week_end.date()}",
        f"Generated: {now_iso()}",
        "",
        "## Counts",
        "",
    ]
    if counts:
        for status, count in sorted(counts.items()):
            lines.append(f"- {status}: {count}")
    else:
        lines.append("- no activity")
    lines.extend(["", "## Entries", ""])
    if scoped:
        for entry in sorted_entries(scoped):
            lines.append(entry_line(entry))
    else:
        lines.append("_No entries in this window._")
    lines.extend(
        [
            "",
            "## Safety Review",
            "",
            "- Confirm no privacy-heavy or manipulation-oriented rule was promoted automatically.",
            "- Confirm HOT rules did not reduce chart, evidence, or uncertainty discipline.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_promote_plan(entries: dict[str, Entry], limit: int = 20) -> str:
    pending = candidate_entries(entries.values())
    confirmed = runtime_entries(entries.values())
    lines = [
        "# Promote Plan",
        "",
        f"Generated: {now_iso()}",
        "",
        f"- Candidates for review: {len(pending)}",
        f"- Confirmed/promoted runtime rules: {len(confirmed)}",
        "- Runtime effect: none until confirmed rules are applied to self-improving/memory.md.",
        "",
        "## Suggested Review Commands",
        "",
    ]
    if not pending:
        lines.append("_No pending candidates._")
    for entry in pending[:limit]:
        lines.append(f"- python -m fortune_agents.learning_engine confirm {entry.id} --reason \"reviewed\"")
    lines.extend(["", "## Dry-Run Apply", "", "- python -m fortune_agents.learning_engine apply-confirmed --dry-run"])
    return "\n".join(lines) + "\n"


def render_hot_block(entries: Iterable[Entry]) -> str:
    confirmed = runtime_entries(entries)
    if not confirmed:
        return ""
    lines = [
        APPLIED_MARKER_BEGIN,
        "## Learning Engine Confirmed HOT Rules",
        "",
        "<!-- Only reviewed, confirmed low/medium-risk operational rules belong here. -->",
        "",
    ]
    for entry in confirmed:
        if entry.risk_level() == "high":
            continue
        lesson = sanitize_for_hot(entry.lesson)
        if not lesson:
            continue
        tags = f" [{', '.join(entry.tags)}]" if entry.tags else ""
        lines.append(f"- {lesson}{tags} <!-- id:{entry.id}; pattern:{entry.pattern_key} -->")
    lines.append(APPLIED_MARKER_END)
    return "\n".join(lines) + "\n"


def replace_marked_block(original: str, block: str) -> str:
    pattern = re.compile(
        rf"\n?{re.escape(APPLIED_MARKER_BEGIN)}.*?{re.escape(APPLIED_MARKER_END)}\n?",
        flags=re.DOTALL,
    )
    has_existing_block = bool(pattern.search(original))
    if not block and not has_existing_block:
        return original
    cleaned = pattern.sub("\n", original).rstrip()
    if not block:
        return cleaned + "\n"
    return cleaned + "\n\n" + block


def transition_record(target_id: str, status: str, reason: str = "", **extra: str) -> dict[str, Any]:
    ts = now_iso()
    record: dict[str, Any] = {
        "schema": SCHEMA,
        "action": "status",
        "target_id": target_id,
        "created_at": ts,
        "updated_at": ts,
        "status": validate_status(status),
        "reason": redact_text(reason),
    }
    for key, value in extra.items():
        if value:
            record[key] = redact_text(value)
    return record


def add_event_record(args: argparse.Namespace) -> dict[str, Any]:
    ts = now_iso()
    event_type = validate_event_type(args.event_type)
    area = validate_area(args.area)
    priority = validate_priority(args.priority)
    summary = redact_text(args.summary)
    lesson = redact_text(args.lesson)
    if len(summary) < 4 or len(lesson) < 4:
        raise LearningError("summary and lesson must be at least 4 characters after redaction")
    sources = normalize_source_list(args.source or "", fallback="manual")
    pattern_key = make_pattern_key(event_type, area, summary, lesson, args.pattern_key)
    return {
        "schema": SCHEMA,
        "action": "add",
        "id": args.id or make_id(pattern_key, ts),
        "created_at": ts,
        "updated_at": ts,
        "event_type": event_type,
        "area": area,
        "pattern_key": pattern_key,
        "summary": summary,
        "lesson": lesson,
        "priority": priority,
        "status": STATUS_PENDING,
        "recurrence_count": 1,
        "sources": [src.to_dict() for src in sources],
        "tags": clean_tags(args.tag or []),
    }


def load(memory_root: Path) -> tuple[list[dict[str, Any]], dict[str, Entry]]:
    records = read_records(memory_root)
    return records, build_entries(records)


def write_standard_outputs(memory_root: Path, records: list[dict[str, Any]], entries: dict[str, Entry], *, dry_run: bool = False) -> None:
    p = learning_paths(memory_root)
    write_json(p["stats"], stats_payload(records, entries), dry_run=dry_run)
    write_text(p["candidates"], render_candidates(candidate_entries(entries.values())), dry_run=dry_run)
    write_json(
        p["state"],
        {
            "generated_at": now_iso(),
            "entries": len(entries),
            "runtime_rule_count": len(runtime_entries(entries.values())),
            "candidate_count": len(candidate_entries(entries.values())),
        },
        dry_run=dry_run,
    )


def cmd_add(args: argparse.Namespace) -> int:
    record = add_event_record(args)
    append_record(args.memory_root, record, dry_run=args.dry_run)
    print(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_transition(args: argparse.Namespace) -> int:
    _, entries = load(args.memory_root)
    if args.id not in entries:
        raise LearningError(f"unknown entry id: {args.id}")
    record = transition_record(args.id, TRANSITIONS[args.command], args.reason)
    append_record(args.memory_root, record, dry_run=args.dry_run)
    print(f"{args.id} -> {TRANSITIONS[args.command]}")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    records, entries = load(args.memory_root)
    payload = stats_payload(records, entries)
    if not args.no_write:
        write_json(learning_paths(args.memory_root)["stats"], payload, dry_run=args.dry_run)
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_recent(args: argparse.Namespace) -> int:
    _, entries = load(args.memory_root)
    for entry in sorted_entries(entries.values())[: args.limit]:
        print(entry_line(entry))
    return 0


def cmd_candidates(args: argparse.Namespace) -> int:
    _, entries = load(args.memory_root)
    text = render_candidates(candidate_entries(entries.values())[: args.limit])
    if not args.no_write:
        write_text(learning_paths(args.memory_root)["candidates"], text, dry_run=args.dry_run)
    print(text, end="")
    return 0


def cmd_promote_plan(args: argparse.Namespace) -> int:
    _, entries = load(args.memory_root)
    text = render_promote_plan(entries, limit=args.limit)
    if not args.no_write:
        write_text(learning_paths(args.memory_root)["candidates"], text, dry_run=args.dry_run)
    print(text, end="")
    return 0


def cmd_latest(args: argparse.Namespace) -> int:
    _, entries = load(args.memory_root)
    text = render_latest(sorted_entries(entries.values()), limit=args.limit)
    write_text(learning_paths(args.memory_root)["reports"] / "latest.md", text, dry_run=args.dry_run)
    print(text, end="")
    return 0


def cmd_weekly(args: argparse.Namespace) -> int:
    _, entries = load(args.memory_root)
    week_end = datetime.now(timezone.utc).astimezone()
    text = render_weekly(sorted_entries(entries.values()), week_end)
    write_text(learning_paths(args.memory_root)["reports"] / f"weekly-{week_end.date().isoformat()}.md", text, dry_run=args.dry_run)
    print(text, end="")
    return 0


def cmd_dry_run(args: argparse.Namespace) -> int:
    print("## Dry Run\n")
    cmd_stats(argparse.Namespace(memory_root=args.memory_root, dry_run=True, no_write=True))
    print("")
    cmd_promote_plan(argparse.Namespace(memory_root=args.memory_root, dry_run=True, no_write=True, limit=args.limit))
    print("")
    cmd_apply_confirmed(argparse.Namespace(memory_root=args.memory_root, dry_run=True))
    return 0


def cmd_apply_confirmed(args: argparse.Namespace) -> int:
    records, entries = load(args.memory_root)
    p = learning_paths(args.memory_root)
    block = render_hot_block(entries.values())
    original = p["memory"].read_text(encoding="utf-8") if p["memory"].exists() else "# HOT Self-Improvement Memory\n"
    updated = replace_marked_block(original, block)
    changed = updated != original
    print(f"target: {p['memory']}")
    print(f"confirmed/promoted entries: {len(runtime_entries(entries.values()))}")
    print(f"changed: {str(changed).lower()}")
    if changed:
        diff = difflib.unified_diff(
            original.splitlines(),
            updated.splitlines(),
            fromfile=str(p["memory"]),
            tofile=str(p["memory"]),
            lineterm="",
        )
        print("\n".join(diff))
    if args.dry_run:
        print("dry-run: no files written")
        return 0
    if not changed:
        return 0
    ensure_dirs(args.memory_root)
    p["memory"].parent.mkdir(parents=True, exist_ok=True)
    if p["memory"].exists():
        backup = p["backups"] / f"memory.md.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(p["memory"], backup)
        print(f"backup: {backup}")
    p["memory"].write_text(updated, encoding="utf-8", newline="\n")
    for entry in runtime_entries(entries.values()):
        if entry.status == STATUS_CONFIRMED and entry.risk_level() != "high":
            append_record(
                args.memory_root,
                transition_record(
                    entry.id,
                    STATUS_PROMOTED,
                    "applied to self-improving/memory.md",
                    promoted_to="self-improving/memory.md",
                    promoted_at=now_iso(),
                ),
            )
    return 0


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--memory-root", type=Path, default=DEFAULT_MEMORY_ROOT, help=f"default: {DEFAULT_MEMORY_ROOT}")
    parser.add_argument("--dry-run", action="store_true", help="validate and print without writing files")
    parser.add_argument("--json", action="store_true", help="reserved for wrapper compatibility")


def add_local_dry_run(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Destiny agent self-improvement learning engine")
    add_common(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    stats = sub.add_parser("stats")
    stats.add_argument("--no-write", action="store_true")
    add_local_dry_run(stats)
    stats.set_defaults(func=cmd_stats)

    recent = sub.add_parser("recent")
    recent.add_argument("--limit", type=int, default=10)
    recent.set_defaults(func=cmd_recent)

    candidates = sub.add_parser("candidates")
    candidates.add_argument("--limit", type=int, default=50)
    candidates.add_argument("--no-write", action="store_true")
    add_local_dry_run(candidates)
    candidates.set_defaults(func=cmd_candidates)

    promote = sub.add_parser("promote-plan")
    promote.add_argument("--limit", type=int, default=20)
    promote.add_argument("--no-write", action="store_true")
    add_local_dry_run(promote)
    promote.set_defaults(func=cmd_promote_plan)

    dry = sub.add_parser("dry-run")
    dry.add_argument("--limit", type=int, default=20)
    dry.set_defaults(func=cmd_dry_run)

    latest = sub.add_parser("latest")
    latest.add_argument("--limit", type=int, default=20)
    add_local_dry_run(latest)
    latest.set_defaults(func=cmd_latest)

    weekly = sub.add_parser("weekly")
    add_local_dry_run(weekly)
    weekly.set_defaults(func=cmd_weekly)

    for name in ("add-event", "add-sample"):
        add = sub.add_parser(name)
        add.add_argument("--summary", required=True)
        add.add_argument("--lesson", required=True)
        add.add_argument("--event-type", choices=sorted(EVENT_TYPES), default="sample")
        add.add_argument("--area", choices=sorted(AREAS), default="general")
        add.add_argument("--priority", choices=sorted(PRIORITIES), default="medium")
        add.add_argument("--pattern-key", default="")
        add.add_argument("--source", default="")
        add.add_argument("--tag", action="append", default=[])
        add.add_argument("--id", default="")
        add_local_dry_run(add)
        add.set_defaults(func=cmd_add)

    for name in TRANSITIONS:
        tr = sub.add_parser(name)
        tr.add_argument("id")
        tr.add_argument("--reason", default="")
        add_local_dry_run(tr)
        tr.set_defaults(func=cmd_transition)

    apply = sub.add_parser("apply-confirmed")
    add_local_dry_run(apply)
    apply.set_defaults(func=cmd_apply_confirmed)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.memory_root = args.memory_root.resolve()
        return int(args.func(args) or 0)
    except LearningError as exc:
        print(f"learning_engine: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
