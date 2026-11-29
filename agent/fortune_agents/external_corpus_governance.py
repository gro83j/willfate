"""Governance helpers for external corpora used by offline P2 workflows.

This module is dependency-free and side-effect free. It does not download,
ingest, index, or persist any external corpus; it only describes permitted
usage and validates manifests for later offline evaluation/RAG experiments.
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any


_CORPUS_POLICIES: dict[str, dict[str, Any]] = {
    "samples": {
        "allowed_use": [
            "P2 offline evaluation",
            "retrieval experiment",
            "performance and regression testing",
            "aggregate error analysis",
        ],
        "forbidden_use": [
            "truth source for destiny interpretation",
            "personal_memory ingestion",
            "direct books.db ingestion",
            "direct Neo4j ingestion",
            "user-facing evidence citation",
        ],
        "storage_policy": (
            "Keep outside personal_memory, books.db, and Neo4j by default. "
            "Use an isolated offline namespace with explicit provenance."
        ),
        "risk_level": "high",
    },
    "patterns": {
        "allowed_use": [
            "rule registry design",
            "supervised_experience candidate extraction",
            "offline rule coverage comparison",
            "code-level explanation audit",
        ],
        "forbidden_use": [
            "book evidence",
            "classical citation substitute",
            "unsourced truth labels",
            "personal_memory ingestion",
        ],
        "storage_policy": (
            "Treat as rules or interpretation code. Store as registry metadata "
            "or supervised experience candidates, not as book passages."
        ),
        "risk_level": "medium",
    },
    "classics": {
        "allowed_use": [
            "licensed RAG experiment",
            "source-grounded citation audit",
            "offline retrieval quality evaluation",
        ],
        "forbidden_use": [
            "license-unknown ingestion",
            "provenance-free book evidence",
            "personal_memory ingestion",
            "mixing with user memory",
        ],
        "storage_policy": (
            "Require verified license and source provenance before any book "
            "or graph ingestion. Keep staged corpora in an external namespace."
        ),
        "risk_level": "medium",
    },
    "yuan_design": {
        "allowed_use": [
            "design reference",
            "workflow comparison",
            "non-ingested architecture notes",
        ],
        "forbidden_use": [
            "content ingestion",
            "book evidence",
            "training or eval truth labels",
            "personal_memory ingestion",
            "books.db or Neo4j import",
        ],
        "storage_policy": (
            "License is unavailable or unverified. Use only as design reference; "
            "do not ingest content into persistent stores."
        ),
        "risk_level": "high",
    },
}

_REQUIRED_FIELDS = (
    "source_name",
    "source_url",
    "license",
    "source_commit_or_release",
    "corpus_type",
    "storage_namespace",
    "may_enter_personal_memory",
    "may_enter_books_db",
    "may_enter_neo4j",
    "provenance_notes",
)

_TODO_MARKERS = ("todo", "tbd", "unknown", "unverified", "待补", "未知")


def allowed_corpus_use(corpus_type: str) -> dict[str, Any]:
    """Return the governance policy for a supported corpus type."""

    normalized = _normalize_corpus_type(corpus_type)
    try:
        return deepcopy(_CORPUS_POLICIES[normalized])
    except KeyError as exc:
        raise ValueError(f"Unsupported corpus_type: {corpus_type!r}") from exc


def validate_external_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Validate an external corpus manifest without mutating it.

    The result is intentionally plain JSON-compatible data so later pipeline
    code can log or gate on it without importing project-specific types.
    """

    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(manifest, dict):
        return {
            "ok": False,
            "errors": ["manifest must be a dict"],
            "warnings": [],
            "policy": None,
            "normalized_manifest": {},
        }

    normalized_manifest = dict(manifest)

    for field in _REQUIRED_FIELDS:
        if field not in manifest:
            errors.append(f"missing required field: {field}")

    corpus_type = _normalize_corpus_type(manifest.get("corpus_type", ""))
    if corpus_type not in _CORPUS_POLICIES:
        errors.append(f"unsupported corpus_type: {manifest.get('corpus_type')!r}")
        policy = None
    else:
        policy = allowed_corpus_use(corpus_type)
        normalized_manifest["corpus_type"] = corpus_type

    for field in (
        "source_name",
        "source_url",
        "license",
        "source_commit_or_release",
        "storage_namespace",
    ):
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{field} must be a non-empty string")

    provenance_notes = manifest.get("provenance_notes")
    if not isinstance(provenance_notes, list) or not provenance_notes:
        errors.append("provenance_notes must be a non-empty list")
    elif not all(isinstance(item, str) and item.strip() for item in provenance_notes):
        errors.append("provenance_notes entries must be non-empty strings")

    for field in (
        "may_enter_personal_memory",
        "may_enter_books_db",
        "may_enter_neo4j",
    ):
        if not isinstance(manifest.get(field), bool):
            errors.append(f"{field} must be a boolean")

    if manifest.get("may_enter_personal_memory") is not False:
        errors.append("may_enter_personal_memory must be false")

    if corpus_type in {"samples", "yuan_design"}:
        if manifest.get("may_enter_books_db") is not False:
            errors.append(f"{corpus_type} may_enter_books_db must be false")
        if manifest.get("may_enter_neo4j") is not False:
            errors.append(f"{corpus_type} may_enter_neo4j must be false")

    if corpus_type == "patterns" and manifest.get("may_enter_books_db") is not False:
        errors.append("patterns must not enter books_db as book evidence")

    if corpus_type == "classics":
        license_text = str(manifest.get("license", "")).strip().lower()
        if _contains_todo_marker(license_text):
            errors.append("classics require verified license before ingestion")

    for field in ("source_url", "license", "source_commit_or_release"):
        value = str(manifest.get(field, "")).strip().lower()
        if _contains_todo_marker(value):
            warnings.append(f"{field} still needs provenance verification")

    namespace = str(manifest.get("storage_namespace", "")).strip()
    if namespace and not namespace.startswith("external/"):
        warnings.append("storage_namespace should start with 'external/'")

    if corpus_type == "samples":
        warnings.append(
            "samples are for offline evaluation/retrieval/performance only, not truth labels"
        )
    elif corpus_type == "patterns":
        warnings.append(
            "patterns are rule or interpretation code, not book evidence"
        )
    elif corpus_type == "yuan_design":
        warnings.append("yuan_design has no verified license; design reference only")

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "policy": policy,
        "normalized_manifest": normalized_manifest,
    }


def default_renhuai_manifest(corpus_type: str = "samples") -> dict[str, Any]:
    """Build a non-ingesting manifest draft for Renhuai external corpus work."""

    normalized = _normalize_corpus_type(corpus_type)
    if normalized not in _CORPUS_POLICIES:
        raise ValueError(f"Unsupported corpus_type: {corpus_type!r}")

    manifest = {
        "source_name": "Renhuai external destiny corpus",
        "source_url": "unverified: fill upstream URL before use",
        "license": "unverified: do not ingest before legal review",
        "source_commit_or_release": "unverified: fill commit, release, or snapshot id",
        "corpus_type": normalized,
        "storage_namespace": f"external/renhuai/{normalized}",
        "may_enter_personal_memory": False,
        "may_enter_books_db": False,
        "may_enter_neo4j": False,
        "provenance_notes": [
            "Draft manifest only; no download, import, indexing, or persistence is authorized.",
            "The 518k sample set is limited to P2 offline evaluation, retrieval experiments, and performance tests.",
        ],
    }

    if normalized == "patterns":
        manifest["provenance_notes"] = [
            "Draft manifest only; no download, import, indexing, or persistence is authorized.",
            "patterns.ts is treated as rule and explanation code, not as book evidence.",
        ]
    elif normalized == "classics":
        manifest["provenance_notes"] = [
            "Draft manifest only; no download, import, indexing, or persistence is authorized.",
            "Classical text use requires verified license and source provenance before ingestion.",
        ]
    elif normalized == "yuan_design":
        manifest["provenance_notes"] = [
            "Draft manifest only; no download, import, indexing, or persistence is authorized.",
            "Yuan material has no verified license and is design reference only.",
        ]

    return manifest


def summarize_manifest_for_prompt(manifest: dict[str, Any]) -> str:
    """Return a short Chinese prompt/log summary for a corpus manifest."""

    source_name = str(manifest.get("source_name", "")).strip() or "未命名外部语料"
    corpus_type = _normalize_corpus_type(manifest.get("corpus_type", ""))
    namespace = str(manifest.get("storage_namespace", "")).strip() or "未设置命名空间"
    license_text = str(manifest.get("license", "")).strip() or "未声明"

    validation = validate_external_manifest(manifest)
    status = "通过" if validation["ok"] else "未通过"
    policy = validation.get("policy") or {}
    allowed = "、".join(policy.get("allowed_use", [])[:3]) or "未定义"
    forbidden = "、".join(policy.get("forbidden_use", [])[:3]) or "未定义"

    return (
        f"外部语料 {source_name}（类型：{corpus_type or '未知'}，命名空间：{namespace}）"
        f"校验{status}；许可：{license_text}。允许：{allowed}。禁止：{forbidden}。"
        "不得进入 personal_memory。"
    )


def _normalize_corpus_type(corpus_type: Any) -> str:
    return str(corpus_type or "").strip().lower()


def _contains_todo_marker(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in _TODO_MARKERS)


if __name__ == "__main__":
    result = validate_external_manifest(default_renhuai_manifest("samples"))
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
