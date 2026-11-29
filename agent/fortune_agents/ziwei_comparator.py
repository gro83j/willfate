from __future__ import annotations

import json
from typing import Any


RENHUAI_SOURCE = "renhuai-ziwei-doushu"


def extract_iztro_payload_from_mcp_result(result: dict) -> dict:
    """Extract the Iztro `data` object from a stdio MCP result."""
    if not isinstance(result, dict):
        return {}

    candidates: list[Any] = []
    structured = result.get("structuredContent")
    if structured is not None:
        candidates.append(structured)

    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = str(item.get("text", "")).strip()
                if not text:
                    continue
                try:
                    candidates.append(json.loads(text))
                except json.JSONDecodeError:
                    continue

    candidates.append(result)
    for candidate in candidates:
        payload = _payload_data(candidate)
        if payload:
            return payload
    return {}


def blocked_renhuai_snapshot(reason: str) -> dict:
    """Return a blocked Renhuai snapshot without fabricating chart facts.

    Renhuai is treated as a same-origin or differently wrapped Iztro-family
    candidate, not as an independent truth source.
    """
    return {
        "ok": False,
        "status": "blocked",
        "source": RENHUAI_SOURCE,
        "school_variant": "unknown",
        "reason": str(reason or "blocked"),
        "palaces": [],
        "palace_count": 0,
        "warnings": ["renhuai snapshot blocked; no palace data fabricated"],
    }


def canonicalize_ziwei_snapshot(source: str, payload: dict, school_variant: str = "unknown") -> dict:
    """Normalize a Ziwei payload into a read-only comparison snapshot.

    The normalizer is intentionally conservative. It accepts common Iztro MCP
    shapes such as `data.solarDate`, `data.lunarDate`, `data.time`,
    `data.fiveElementsClass`, and `data.palaces`, while also accepting direct
    payloads with the same fields.
    """
    data = _payload_data(payload)
    warnings: list[str] = []

    if not data:
        warnings.append("empty or unsupported ziwei payload")

    palaces_raw = _first(data, ("palaces", "palace", "houses", "twelvePalaces", "twelve_palaces"), [])
    palaces = _normalize_palaces(palaces_raw)
    if palaces_raw and not palaces:
        warnings.append("palaces present but not in a supported list shape")

    ming_gong = _first(data, ("mingGong", "ming_gong", "命宫"))
    shen_gong = _first(data, ("shenGong", "shen_gong", "身宫"))
    for palace in palaces:
        if not ming_gong and _is_ming_palace(palace):
            ming_gong = _palace_identity(palace)
        if not shen_gong and _is_shen_palace(palace):
            shen_gong = _palace_identity(palace)

    snapshot = {
        "ok": bool(data),
        "status": "ok" if data else "empty",
        "source": str(source or "unknown"),
        "school_variant": str(school_variant or "unknown"),
        "solar_date": _first(data, ("solarDate", "solar_date", "birthday", "date")),
        "lunar_date": _first(data, ("lunarDate", "lunar_date")),
        "birth_hour": _first(data, ("birthHour", "birth_hour", "hour")),
        "time": _first(data, ("time", "birthTime", "birth_time", "timeZhi")),
        "five_elements_class": _first(data, ("fiveElementsClass", "five_elements_class", "wuXingJu")),
        "ming_gong": ming_gong,
        "shen_gong": shen_gong,
        "palace_count": len(palaces),
        "palaces": palaces,
        "major_stars": _normalize_sequence(_first(data, ("majorStars", "major_stars", "mainStars"))),
        "minor_stars": _normalize_sequence(_first(data, ("minorStars", "minor_stars", "minorStarsList"))),
        "sihua": _normalize_mapping_or_sequence(_first(data, ("sihua", "fourTransformations", "mutagen"))),
        "luck_cycles": _normalize_mapping_or_sequence(_first(data, ("luckCycles", "luck_cycles", "decadal", "decadalCycles"))),
        "warnings": warnings,
    }
    return snapshot


def compare_ziwei_snapshots(primary: dict, secondary: dict) -> dict:
    """Compare two canonical Ziwei snapshots and report field-level conflicts."""
    primary = primary if isinstance(primary, dict) else {}
    secondary = secondary if isinstance(secondary, dict) else {}
    conflicts: list[dict[str, Any]] = []
    warnings: list[str] = []
    compared_fields: list[str] = []

    primary_status = str(primary.get("status", ""))
    secondary_status = str(secondary.get("status", ""))
    if primary_status == "blocked" or secondary_status == "blocked":
        return {
            "ok": False,
            "status": "blocked",
            "conflicts": [],
            "warnings": _dedupe(
                [
                    *primary.get("warnings", []),
                    *secondary.get("warnings", []),
                    "comparison includes blocked snapshot",
                ]
            ),
            "compared_fields": [],
            "primary_source": primary.get("source", "unknown"),
            "secondary_source": secondary.get("source", "unknown"),
        }

    for field in (
        "solar_date",
        "lunar_date",
        "birth_hour",
        "time",
        "five_elements_class",
        "palace_count",
        "ming_gong",
        "shen_gong",
        "major_stars",
        "minor_stars",
        "sihua",
        "luck_cycles",
    ):
        _compare_field(field, primary.get(field), secondary.get(field), conflicts, warnings, compared_fields)

    _compare_palaces(primary.get("palaces"), secondary.get("palaces"), conflicts, warnings, compared_fields)

    ok = not conflicts and primary_status != "blocked" and secondary_status != "blocked"
    status = "matched" if ok else "conflict" if conflicts else "blocked"
    if not compared_fields and status != "blocked":
        status = "insufficient"
        ok = False
        warnings.append("no comparable fields were present in both snapshots")

    return {
        "ok": ok,
        "status": status,
        "conflicts": conflicts,
        "warnings": _dedupe([*primary.get("warnings", []), *secondary.get("warnings", []), *warnings]),
        "compared_fields": compared_fields,
        "primary_source": primary.get("source", "unknown"),
        "secondary_source": secondary.get("source", "unknown"),
    }


def _payload_data(payload: Any) -> dict:
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    if isinstance(data, dict):
        return data
    result = payload.get("result")
    if isinstance(result, dict):
        result_data = result.get("data")
        if isinstance(result_data, dict):
            return result_data
    return payload


def _first(data: dict, keys: tuple[str, ...], default: Any = None) -> Any:
    if not isinstance(data, dict):
        return default
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return default


def _normalize_palaces(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [_normalize_palace(item, index) for index, item in enumerate(raw) if isinstance(item, dict)]


def _normalize_palace(item: dict, index: int) -> dict[str, Any]:
    name = _first(item, ("name", "palaceName", "palace", "label", "宫名", "宮名"))
    branch = _first(item, ("earthlyBranch", "branch", "zhi", "地支"))
    palace = {
        "index": index,
        "name": _scalar(name),
        "branch": _scalar(branch),
        "is_ming": bool(_first(item, ("isMingPalace", "is命宫"), False)) or _name_has(name, "命"),
        "is_shen": bool(_first(item, ("isBodyPalace", "isShenPalace", "is身宫"), False)) or _name_has(name, "身"),
        "major_stars": _normalize_sequence(_first(item, ("majorStars", "major_stars", "mainStars", "stars"))),
        "minor_stars": _normalize_combined_sequence(
            item,
            ("minorStars", "minor_stars", "adjectiveStars", "auxiliaryStars"),
        ),
        "sihua": _normalize_mapping_or_sequence(_first(item, ("sihua", "mutagen", "fourTransformations"))),
        "luck_cycles": _normalize_mapping_or_sequence(_first(item, ("luckCycles", "luck_cycles", "decadal", "ages"))),
    }
    return {key: value for key, value in palace.items() if value not in (None, "", [], {})}


def _compare_field(
    field: str,
    primary_value: Any,
    secondary_value: Any,
    conflicts: list[dict[str, Any]],
    warnings: list[str],
    compared_fields: list[str],
) -> None:
    if field == "luck_cycles" or field.endswith(".luck_cycles"):
        left = _comparable_luck_cycles(primary_value)
        right = _comparable_luck_cycles(secondary_value)
    else:
        left = _comparable(primary_value)
        right = _comparable(secondary_value)
    if left is None and right is None:
        return
    if left is None or right is None:
        warnings.append(f"{field} missing on one side")
        return
    compared_fields.append(field)
    if left != right:
        conflicts.append({"field": field, "primary": primary_value, "secondary": secondary_value})


def _compare_palaces(
    primary_palaces: Any,
    secondary_palaces: Any,
    conflicts: list[dict[str, Any]],
    warnings: list[str],
    compared_fields: list[str],
) -> None:
    if not isinstance(primary_palaces, list) or not isinstance(secondary_palaces, list):
        warnings.append("palaces missing or unsupported on one side")
        return
    count = min(len(primary_palaces), len(secondary_palaces))
    for index in range(count):
        p = primary_palaces[index] if isinstance(primary_palaces[index], dict) else {}
        s = secondary_palaces[index] if isinstance(secondary_palaces[index], dict) else {}
        label = f"palaces[{index}]"
        for field in ("name", "branch", "major_stars", "minor_stars", "sihua", "luck_cycles"):
            _compare_field(f"{label}.{field}", p.get(field), s.get(field), conflicts, warnings, compared_fields)


def _comparable(value: Any) -> Any:
    if value in (None, "", [], {}):
        return None
    if isinstance(value, str):
        text = " ".join(value.split())
        return text or None
    if isinstance(value, list):
        normalized = [_comparable(item) for item in value]
        normalized = [item for item in normalized if item is not None]
        return normalized or None
    if isinstance(value, dict):
        normalized = {str(key): _comparable(val) for key, val in sorted(value.items())}
        normalized = {key: val for key, val in normalized.items() if val is not None}
        return normalized or None
    return value


def _comparable_luck_cycles(value: Any) -> Any:
    if isinstance(value, list):
        items = [_comparable_luck_cycles(item) for item in value]
        items = [item for item in items if item is not None]
        return items or None
    if not isinstance(value, dict):
        return _comparable(value)
    raw_range = value.get("range")
    if isinstance(raw_range, (list, tuple)) and len(raw_range) >= 2:
        return {"range": [str(raw_range[0]), str(raw_range[1])]}
    start = value.get("startAge", value.get("start_age"))
    end = value.get("endAge", value.get("end_age"))
    if start not in (None, "") and end not in (None, ""):
        return {"range": [str(start), str(end)]}
    return _comparable(value)


def _normalize_sequence(value: Any) -> list[str]:
    if value in (None, "", [], {}):
        return []
    if isinstance(value, dict):
        value = value.values()
    if isinstance(value, (list, tuple, set)):
        items: list[str] = []
        for item in value:
            if isinstance(item, dict):
                name = _first(item, ("name", "star", "label", "type"))
                if name:
                    items.append(str(name))
            elif item not in (None, ""):
                items.append(str(item))
        return _dedupe(items)
    return [str(value)]


def _normalize_combined_sequence(data: dict, keys: tuple[str, ...]) -> list[str]:
    items: list[str] = []
    if not isinstance(data, dict):
        return items
    for key in keys:
        items.extend(_normalize_sequence(data.get(key)))
    return _dedupe(items)


def _normalize_mapping_or_sequence(value: Any) -> Any:
    if isinstance(value, dict):
        normalized = {}
        for key, val in sorted(value.items()):
            if isinstance(val, (list, tuple, set)):
                normalized[str(key)] = _normalize_sequence(val)
            elif isinstance(val, dict):
                normalized[str(key)] = _normalize_mapping_or_sequence(val)
            elif val not in (None, ""):
                normalized[str(key)] = str(val)
        return normalized
    return _normalize_sequence(value)


def _scalar(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _name_has(value: Any, marker: str) -> bool:
    return marker in str(value or "")


def _is_ming_palace(palace: dict) -> bool:
    return bool(palace.get("is_ming"))


def _is_shen_palace(palace: dict) -> bool:
    return bool(palace.get("is_shen"))


def _palace_identity(palace: dict) -> dict[str, Any]:
    return {key: palace.get(key) for key in ("name", "branch", "index") if key in palace}


def _dedupe(items: list[Any]) -> list[Any]:
    seen: set[str] = set()
    result: list[Any] = []
    for item in items:
        marker = json.dumps(item, ensure_ascii=False, sort_keys=True) if isinstance(item, (dict, list)) else str(item)
        if marker in seen:
            continue
        seen.add(marker)
        result.append(item)
    return result


def _self_check() -> int:
    first = {
        "data": {
            "solarDate": "1996-05-18",
            "lunarDate": "1997-09-12",
            "time": "子时",
            "fiveElementsClass": "水二局",
            "palaces": [
                {"name": "命宫", "earthlyBranch": "子", "majorStars": [{"name": "紫微"}]},
                {"name": "兄弟", "earthlyBranch": "丑", "majorStars": ["天机"]},
            ],
        }
    }
    second = {
        "solarDate": "1996-05-18",
        "lunarDate": "1997-09-12",
        "time": "子时",
        "fiveElementsClass": "木三局",
        "palaces": [
            {"name": "命宫", "branch": "子", "majorStars": ["紫微"]},
            {"name": "兄弟", "branch": "丑", "majorStars": ["天机"]},
        ],
    }
    primary = canonicalize_ziwei_snapshot("ziwei-iztro-mcp", first, "iztro")
    secondary = canonicalize_ziwei_snapshot("renhuai-ziwei-doushu", second, "candidate-wrapper")
    comparison = compare_ziwei_snapshots(primary, secondary)
    print(json.dumps(comparison, ensure_ascii=False, indent=2))

    has_wuxing_conflict = any(item.get("field") == "five_elements_class" for item in comparison["conflicts"])
    palace_count_compared = "palace_count" in comparison["compared_fields"]
    palace_count_conflict = any(item.get("field") == "palace_count" for item in comparison["conflicts"])
    return 0 if has_wuxing_conflict and palace_count_compared and not palace_count_conflict else 1


if __name__ == "__main__":
    raise SystemExit(_self_check())
