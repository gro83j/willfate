from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from .book_relevance import formal_question


BASE_DIR = Path(__file__).parent.parent
EXPERIENCE_DIR = BASE_DIR / "supervised_experience"

_WILLFATE_HOME = Path(os.getenv("WILLFATE_HOME", str(Path.home() / ".willfate")))
SOURCE_MEMORY_DIR = Path(
    os.getenv("WILLFATE_SUPERVISED_MEMORY_DIR", str(_WILLFATE_HOME / "supervised_memory"))
)
SOURCE_RULES_PATH = Path(
    os.getenv(
        "WILLFATE_RULE_CANDIDATES_PATH",
        str(_WILLFATE_HOME / "supervised_distillation" / "rule_candidates.jsonl"),
    )
)

CORE_MEMORY_FILES = (
    "personal_reading_protocol.md",
    "supervised_reading_memory.md",
)
RULE_INDEX_PATH = EXPERIENCE_DIR / "rules_index.json"
RULE_INDEX_SCHEMA = "destiny_studio.supervised_experience.rules.v2"
CONTRASTIVE_FEATURE_FLAG = "DESTINY_CONTRASTIVE_ANTI_PATTERNS_ENABLED"
CONTRASTIVE_PATH_ENV = "DESTINY_CONTRASTIVE_ANTI_PATTERNS_PATH"
DEFAULT_CONTRASTIVE_PATH = Path(
    os.getenv(
        "WILLFATE_CONTRASTIVE_ANTI_PATTERNS_PATH",
        str(_WILLFATE_HOME / "supervised_distillation" / "contrastive_pilot" / "runtime_anti_pattern_candidates.jsonl"),
    )
)

SAFE_RULE_FIELDS = (
    "category",
    "question_type",
    "rule_name",
    "trigger_condition",
    "required_action",
    "boundary",
    "tags",
    "evidence_strength",
    "source_item_strength",
    "quality_flags",
)

FORBIDDEN_RULE_FIELDS = {
    "question_id",
    "item_id",
    "answer",
    "answer_letter",
    "correct_answer",
    "correct_answer_pointing",
    "option",
    "options",
    "question",
    "question_text",
    "stem",
    "birth_data",
    "birth_info",
    "chart_input",
    "causal_chain",
    "main_evidence",
}

SAFE_ANTI_PATTERN_FIELDS = (
    "anti_pattern_id",
    "record_kind",
    "epistemic_status",
    "title",
    "description",
    "detection_cues",
    "correction",
    "confidence",
    "status",
)


def build_supervised_experience_context(
    question: str,
    response_mode: str = "reading",
    top_k: int = 4,
) -> tuple[str, list[dict[str, Any]]]:
    """Return resident supervised-reading guidance plus top desensitized rules.

    The returned rule dictionaries are rebuilt from a strict field allowlist.
    Private AB-test fields such as question stems, answer letters, birth data,
    evidence chains, and answer-pointing metadata are never exposed.
    """

    rules = search_supervised_rules(question, response_mode=response_mode, top_k=top_k)
    memory_context = _load_core_memory_context(response_mode=response_mode)
    rule_context = _format_rules_context(rules)
    contrastive_context = ""
    if str(response_mode or "").strip().lower() == "reading":
        contrastive_context, _ = build_contrastive_anti_pattern_context(question)
    context_parts = [
        part
        for part in (memory_context, rule_context, contrastive_context)
        if part.strip()
    ]
    if not context_parts:
        return "", rules
    header = (
        "监督蒸馏经验标识: supervised_experience_v1\n"
        "用途: 只作为真实个人测命/解盘的推理纪律、证据门槛和降级边界。\n"
        "边界: 不使用旧训练题结构，不猜训练标签，不暴露旧训练材料内容、原始编号、个人资料字段或私有案例细节。"
    )
    return "\n\n".join([header, *context_parts]), rules


def _contrastive_enabled() -> bool:
    return os.getenv(CONTRASTIVE_FEATURE_FLAG, "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "y",
        "on",
    }


def load_contrastive_anti_patterns(path: Path | None = None) -> list[dict[str, Any]]:
    """Load only sanitized anti-pattern candidates unless explicitly disabled."""
    if not _contrastive_enabled():
        return []
    selected_path = path or Path(
        os.getenv(CONTRASTIVE_PATH_ENV, "").strip() or DEFAULT_CONTRASTIVE_PATH
    )
    if not selected_path.exists() or not selected_path.is_file():
        return []
    items: list[dict[str, Any]] = []
    try:
        with selected_path.open("r", encoding="utf-8-sig") as source:
            for line in source:
                line = line.strip()
                if not line:
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    continue
                item = _sanitize_anti_pattern(raw)
                if item:
                    items.append(item)
    except OSError:
        return []
    return items


def build_contrastive_anti_pattern_context(
    question: str,
    *,
    top_k: int = 6,
) -> tuple[str, list[dict[str, Any]]]:
    items = load_contrastive_anti_patterns()
    limit = max(0, int(top_k))
    if not items or limit == 0:
        return "", []
    query_terms = _extract_terms(formal_question(question))
    scored: list[tuple[float, int, dict[str, Any]]] = []
    for rank, item in enumerate(items):
        text = " ".join(
            [
                str(item.get("title") or ""),
                str(item.get("description") or ""),
                " ".join(_string_list(item.get("detection_cues"))),
                str(item.get("correction") or ""),
            ]
        )
        score = float(len(query_terms & _extract_terms(text)))
        if score > 0:
            scored.append((score, rank, item))
    scored.sort(key=lambda value: (-value[0], value[1]))
    selected = [item for _, _, item in scored[:limit]]
    if not selected:
        return "", []
    lines = [
        "# 对比性反面经验（仅为生成假设，非事实）",
        "用途：识别容易误判的推理路径；不得把这些候选当作答案、事实或案例记忆。",
    ]
    for index, item in enumerate(selected, start=1):
        lines.extend(
            [
                f"## Anti-pattern {index}: {item.get('title', '')}",
                f"- description: {item.get('description', '')}",
                f"- detection_cues: {', '.join(_string_list(item.get('detection_cues')))}",
                f"- correction: {item.get('correction', '')}",
                f"- confidence: {item.get('confidence', '')}",
            ]
        )
    return "\n".join(lines), selected


def search_supervised_rules(
    question: str,
    response_mode: str = "reading",
    top_k: int = 4,
) -> list[dict[str, Any]]:
    top_k = max(0, int(top_k))
    if top_k == 0:
        return []
    index = load_or_build_rule_index()
    rules = index.get("rules", [])
    if not isinstance(rules, list):
        return []

    query_terms = _extract_terms(formal_question(question))
    scored_rules: list[tuple[float, int, dict[str, Any]]] = []
    for rank, raw_rule in enumerate(rules):
        rule = _sanitize_rule(raw_rule)
        score = _score_rule(rule, query_terms)
        if score > 0:
            scored_rules.append((score, rank, rule))

    if not scored_rules:
        return []

    scored_rules.sort(key=lambda item: (-item[0], item[1]))
    return [rule for _, _, rule in scored_rules[:top_k]]


def load_or_build_rule_index(force_rebuild: bool = False) -> dict[str, Any]:
    EXPERIENCE_DIR.mkdir(parents=True, exist_ok=True)
    if not force_rebuild and _index_is_current():
        return _read_json(RULE_INDEX_PATH)

    rules = []
    if SOURCE_RULES_PATH.exists():
        with SOURCE_RULES_PATH.open("r", encoding="utf-8-sig") as source:
            for line_no, line in enumerate(source, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    candidate = json.loads(line)
                except json.JSONDecodeError:
                    continue
                rule = _sanitize_rule(candidate)
                if rule:
                    rules.append(rule)

    index = {
        "schema": RULE_INDEX_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_mtime": SOURCE_RULES_PATH.stat().st_mtime
        if SOURCE_RULES_PATH.exists()
        else None,
        "safe_fields": list(SAFE_RULE_FIELDS),
        "rules": rules,
    }
    _write_json(RULE_INDEX_PATH, index)
    return index


def _load_core_memory_context(response_mode: str = "reading") -> str:
    sections = []
    for file_name in CORE_MEMORY_FILES:
        path = EXPERIENCE_DIR / file_name
        if not path.exists():
            source = SOURCE_MEMORY_DIR / file_name
            if source.exists():
                text = _redact_private_labels(source.read_text(encoding="utf-8-sig"))
                path.write_text(text, encoding="utf-8")
        if path.exists():
            raw_text = path.read_text(encoding="utf-8-sig")
            text = _redact_private_labels(raw_text)
            if text != raw_text:
                path.write_text(text, encoding="utf-8")
            text = text.strip()
            if text:
                sections.append(f"## {file_name}\n{text}")

    if not sections:
        return ""
    return (
        "# 常驻监督蒸馏经验\n"
        f"response_mode: {response_mode or 'reading'}\n\n"
        + "\n\n".join(sections)
    )


def _format_rules_context(rules: list[dict[str, Any]]) -> str:
    if not rules:
        return ""

    lines = ["# 脱敏规则检索上下文"]
    for idx, rule in enumerate(rules, start=1):
        tags = rule.get("tags") or []
        flags = rule.get("quality_flags") or []
        lines.extend(
            [
                f"## Rule {idx}: {rule.get('rule_name', '')}",
                f"- category: {rule.get('category', '')}",
                f"- question_type: {rule.get('question_type', '')}",
                f"- trigger_condition: {rule.get('trigger_condition', '')}",
                f"- required_action: {rule.get('required_action', '')}",
                f"- boundary: {rule.get('boundary', '')}",
                f"- evidence_strength: {rule.get('evidence_strength', '')}",
                f"- source_item_strength: {rule.get('source_item_strength', '')}",
                f"- tags: {', '.join(str(tag) for tag in tags)}",
                f"- quality_flags: {', '.join(str(flag) for flag in flags)}",
            ]
        )
    return "\n".join(lines)


def _redact_private_labels(text: str) -> str:
    replacements = {
        "题号": "原始编号",
        "答案字母": "旧训练标签",
        "答案": "旧训练标签",
        "选择题": "旧训练题",
        "选项文本": "原始考试材料",
        "选项": "原始考试材料",
        "题干": "原始题面材料",
        "出生资料": "原始个人资料字段",
        "correct_answer_pointing": "private_answer_pointer",
        "causal_chain": "private_reasoning_chain",
        "main_evidence": "private_evidence_detail",
    }
    for needle, replacement in replacements.items():
        text = text.replace(needle, replacement)
    return text


def _sanitize_rule(candidate: Any) -> dict[str, Any]:
    if not isinstance(candidate, dict):
        return {}

    rule: dict[str, Any] = {}
    for field in SAFE_RULE_FIELDS:
        value = candidate.get(field)
        if value is None:
            continue
        if field in {"tags", "quality_flags"}:
            rule[field] = [_redact_private_labels(item) for item in _string_list(value)]
        elif isinstance(value, (str, int, float, bool)):
            rule[field] = _redact_private_labels(str(value).strip())
        else:
            rule[field] = _redact_private_labels(json.dumps(value, ensure_ascii=False))
    return rule


def _sanitize_anti_pattern(candidate: Any) -> dict[str, Any]:
    if not isinstance(candidate, dict):
        return {}
    if candidate.get("record_kind") != "sanitized_anti_pattern_candidate":
        return {}
    if candidate.get("epistemic_status") != "generated_hypothesis":
        return {}
    item: dict[str, Any] = {}
    for field in SAFE_ANTI_PATTERN_FIELDS:
        value = candidate.get(field)
        if value is None:
            continue
        if field == "detection_cues":
            item[field] = [_redact_private_labels(text) for text in _string_list(value)]
        elif isinstance(value, (str, int, float, bool)):
            item[field] = _redact_private_labels(str(value).strip())
    anti_pattern_id = str(item.get("anti_pattern_id") or "")
    if not re.fullmatch(r"ap_[a-z0-9_]{3,80}", anti_pattern_id):
        return {}
    if item.get("status") != "draft":
        return {}
    return item


def _string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in re.split(r"[,，|/]", value) if item.strip()]
    return []


def _score_rule(rule: dict[str, Any], query_terms: set[str]) -> float:
    if not query_terms:
        return 0.0

    score = 0.0
    weighted_fields = {
        "category": 4.0,
        "question_type": 4.0,
        "rule_name": 3.0,
        "tags": 3.0,
        "trigger_condition": 1.5,
        "required_action": 1.5,
        "boundary": 1.0,
    }
    for field, weight in weighted_fields.items():
        value = rule.get(field)
        text = " ".join(value) if isinstance(value, list) else str(value or "")
        field_terms = _extract_terms(text)
        score += len(query_terms & field_terms) * weight
    return score


def _extract_terms(text: str) -> set[str]:
    text = (text or "").lower()
    terms = set(re.findall(r"[a-z0-9_]{2,}", text))
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", text)
    for size in (2, 3, 4):
        for idx in range(0, max(0, len(cjk_chars) - size + 1)):
            terms.add("".join(cjk_chars[idx : idx + size]))
    return terms


def _index_is_current() -> bool:
    if not RULE_INDEX_PATH.exists():
        return False
    if not SOURCE_RULES_PATH.exists():
        return True
    try:
        index = _read_json(RULE_INDEX_PATH)
    except (OSError, json.JSONDecodeError):
        return False
    return (
        index.get("schema") == RULE_INDEX_SCHEMA
        and index.get("source_mtime") == SOURCE_RULES_PATH.stat().st_mtime
    )


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
