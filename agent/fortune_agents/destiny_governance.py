"""Internal governance primitives for destiny-method readiness and eval gates.

This module is intentionally dependency-free and side-effect free so the main
agent can import it later without adding runtime setup work.
"""

from __future__ import annotations

from dataclasses import dataclass, field, is_dataclass
from enum import Enum
from typing import Any, Mapping


class MethodStatus(str, Enum):
    """Readiness state for a destiny method."""

    RUNNABLE = "runnable"
    PARTIAL = "partial"
    BLOCKED = "blocked"


@dataclass
class CanonicalDestinyInput:
    name: str = ""
    gender: str = ""
    birth_datetime: str = ""
    calendar_type: str = ""
    birthplace: str = ""
    timezone: str = ""
    question_focus: str = ""
    precision_notes: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)


@dataclass
class MethodReadiness:
    method: str
    status: MethodStatus
    facts_available: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    provenance: list[str] = field(default_factory=list)


@dataclass
class ZiweiChartSnapshot:
    source: str = ""
    school_variant: str = ""
    generated_at: str = ""
    birth_date: str = ""
    birth_hour: str = ""
    gender: str = ""
    lunar_date: str = ""
    solar_date: str = ""
    ming_gong: str = ""
    shen_gong: str = ""
    five_elements_class: str = ""
    palaces: dict[str, Any] = field(default_factory=dict)
    major_stars: dict[str, Any] = field(default_factory=dict)
    minor_stars: dict[str, Any] = field(default_factory=dict)
    sihua: dict[str, Any] = field(default_factory=dict)
    luck_cycles: list[Any] = field(default_factory=list)
    raw_digest: str = ""
    warnings: list[str] = field(default_factory=list)


_STATUS_ALIASES = {
    "runnable": MethodStatus.RUNNABLE,
    "ready": MethodStatus.RUNNABLE,
    "ok": MethodStatus.RUNNABLE,
    "partial": MethodStatus.PARTIAL,
    "limited": MethodStatus.PARTIAL,
    "degraded": MethodStatus.PARTIAL,
    "blocked": MethodStatus.BLOCKED,
    "unavailable": MethodStatus.BLOCKED,
    "missing": MethodStatus.BLOCKED,
}


def normalize_method_status(value: Any) -> MethodStatus:
    """Normalize user or capability status values to MethodStatus."""

    if isinstance(value, MethodStatus):
        return value
    if value is None:
        return MethodStatus.BLOCKED
    normalized = str(value).strip().lower()
    try:
        return _STATUS_ALIASES[normalized]
    except KeyError as exc:
        raise ValueError(f"Unknown method status: {value!r}") from exc


def blocked_readiness(
    method: str,
    blockers: Any,
    provenance: Any | None = None,
) -> MethodReadiness:
    """Build a blocked readiness record with normalized list fields."""

    return MethodReadiness(
        method=str(method or ""),
        status=MethodStatus.BLOCKED,
        blockers=_coerce_list(blockers),
        provenance=_coerce_list(provenance),
    )


def readiness_from_capability(capability_dict: Mapping[str, Any]) -> MethodReadiness:
    """Create MethodReadiness from a plain capability dictionary."""

    if not isinstance(capability_dict, Mapping):
        raise TypeError("capability_dict must be a mapping")

    blockers = _coerce_list(capability_dict.get("blockers"))
    warnings = _coerce_list(capability_dict.get("warnings"))
    status_value = capability_dict.get("status")

    if status_value is None:
        if blockers:
            status = MethodStatus.BLOCKED
        elif warnings:
            status = MethodStatus.PARTIAL
        else:
            status = MethodStatus.RUNNABLE
    else:
        status = normalize_method_status(status_value)

    return MethodReadiness(
        method=str(
            capability_dict.get("method")
            or capability_dict.get("name")
            or capability_dict.get("id")
            or ""
        ),
        status=status,
        facts_available=_coerce_list(
            capability_dict.get("facts_available")
            or capability_dict.get("facts")
            or capability_dict.get("available_facts")
        ),
        blockers=blockers,
        warnings=warnings,
        provenance=_coerce_list(capability_dict.get("provenance")),
    )


def build_canonical_input(profile: dict, question: str = "") -> CanonicalDestinyInput:
    """Extract normalized destiny input from a dict without writing state."""

    if not isinstance(profile, dict):
        raise TypeError("profile must be a dict")

    birth_datetime = _first_text(
        profile,
        "birth_datetime",
        "gregorian_birth",
        "birth_time",
        "birth",
        "datetime",
        "solar_birth_datetime",
    )
    calendar_type = _first_text(profile, "calendar_type", "calendar", "birth_calendar")
    if not calendar_type and str(profile.get("gregorian_birth") or "").strip():
        calendar_type = "solar"
    precision_notes = _coerce_list(
        profile.get("precision_notes")
        or profile.get("precision")
        or profile.get("uncertainty_notes")
    )
    if str(profile.get("true_solar_time") or "").strip():
        precision_notes.append(f"true_solar_time={profile.get('true_solar_time')}")

    return CanonicalDestinyInput(
        name=_first_text(profile, "name", "user_name", "display_name"),
        gender=_first_text(profile, "gender", "sex"),
        birth_datetime=birth_datetime,
        calendar_type=calendar_type,
        birthplace=_first_text(profile, "birthplace", "birth_place", "place", "location"),
        timezone=_first_text(profile, "timezone", "tz", "utc_offset"),
        question_focus=str(question or profile.get("question_focus") or profile.get("question") or ""),
        precision_notes=precision_notes,
        blockers=_coerce_list(profile.get("blockers") or profile.get("missing_fields")),
    )


def validate_no_fabricated_method_output(
    readiness: MethodReadiness,
    snapshot: ZiweiChartSnapshot | Mapping[str, Any] | None = None,
) -> list[str]:
    """Return eval-gate issues when blocked methods still emit facts or charts."""

    status = normalize_method_status(readiness.status)
    if status != MethodStatus.BLOCKED:
        return []

    issues: list[str] = []
    if readiness.facts_available:
        issues.append(
            f"{readiness.method or 'method'} is blocked but exposes facts_available."
        )
    if snapshot is not None and _has_snapshot_content(snapshot):
        issues.append(f"{readiness.method or 'method'} is blocked but emits a chart snapshot.")
    return issues


def direct_reading_contract_note(year_anchor: int | None = None) -> str:
    """Return the short Chinese contract note for direct-reading mode."""

    year_text = f"（以 {year_anchor} 年为时间锚点）" if year_anchor is not None else ""
    return (
        f"direct 模式{year_text}也必须保留事实、推断、建议和不确定项的分层；"
        "不能隐藏资料缺口、方法限制或被阻塞的环节。"
    )


def _coerce_list(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple | set):
        return list(value)
    return [value]


def _first_text(data: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if value is not None and value != "":
            return str(value)
    return ""


def _has_snapshot_content(snapshot: ZiweiChartSnapshot | Mapping[str, Any]) -> bool:
    metadata_only_keys = {
        "ok",
        "status",
        "source",
        "school_variant",
        "reason",
        "warnings",
    }
    if isinstance(snapshot, Mapping):
        for key, value in snapshot.items():
            if key in metadata_only_keys:
                continue
            if key == "palace_count" and value in (None, "", 0):
                continue
            if value not in (None, "", [], {}):
                return True
        return False
    if is_dataclass(snapshot):
        for field_name in snapshot.__dataclass_fields__:
            if field_name in {"source", "school_variant", "generated_at", "warnings", "raw_digest"}:
                continue
            value = getattr(snapshot, field_name)
            if value not in (None, "", [], {}):
                return True
        return False
    return True
