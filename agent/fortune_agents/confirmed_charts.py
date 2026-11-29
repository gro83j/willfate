from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Iterable


CONFIRMED_CHART_PROFILE_KEY = "confirmed_chart_profile"
PROFILE_CHART_CACHE_VERSION = 1

REFRESH_CHART_MARKERS = (
    "重排",
    "重新排盘",
    "重新校验",
    "重新核对",
    "出生资料变了",
    "出生时间变了",
    "资料变了",
    "refresh chart",
    "recalculate chart",
)

GITHUB_ENHANCEMENTS = (
    {
        "repo": "Renhuai123/ziwei-doushu",
        "url": "https://github.com/Renhuai123/ziwei-doushu",
        "stars_checked": 2443,
        "role": "primary_offline_ziwei_candidate",
        "status": "preferred_when_configured",
    },
    {
        "repo": "SylarLong/iztro",
        "url": "https://github.com/SylarLong/iztro",
        "stars_checked": 3828,
        "role": "ziwei_cross_check_candidate",
        "status": "candidate",
    },
    {
        "repo": "6tail/lunar-javascript",
        "url": "https://github.com/6tail/lunar-javascript",
        "stars_checked": 1558,
        "role": "lunar_ganzhi_jieqi_cross_check_candidate",
        "status": "candidate",
    },
    {
        "repo": "DestinyLinker/MingLi-Bench",
        "url": "https://github.com/DestinyLinker/MingLi-Bench",
        "stars_checked": 1811,
        "role": "mingli_answer_quality_eval_candidate",
        "status": "candidate",
    },
)


def chart_refresh_requested(question: str) -> bool:
    text = str(question or "").lower()
    return any(marker.lower() in text for marker in REFRESH_CHART_MARKERS)


def profile_chart_signature(profile: dict[str, Any]) -> str:
    fields = {
        "profile_id": str(profile.get("profile_id") or "primary").strip(),
        "name": str(profile.get("name") or "").strip(),
        "gender": str(profile.get("gender") or "").strip(),
        "birth_place": str(profile.get("birth_place") or "").strip(),
        "gregorian_birth": _normalize_space(profile.get("gregorian_birth")),
        "true_solar_time": _normalize_space(profile.get("true_solar_time")),
        "bazi": _normalize_space(profile.get("bazi")),
    }
    raw = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()


def confirmed_chart_source_ids(memories: Iterable[Any]) -> dict[str, list[int]]:
    ziwei: list[int] = []
    astrology: list[int] = []
    for row in memories:
        memory_id = _row_int(row, "id")
        if not memory_id:
            continue
        kind = _row_text(row, "kind").lower()
        tags = _row_text(row, "tags").lower()
        content = _row_text(row, "content")
        content_lower = content.lower()
        if kind.startswith("session_"):
            continue
        if _is_ziwei_source(tags, content_lower):
            ziwei.append(memory_id)
        if _is_astrology_source(tags, content_lower):
            astrology.append(memory_id)
    return {"ziwei": sorted(set(ziwei)), "astrology": sorted(set(astrology))}


def confirmed_chart_needs_refresh(profile: dict[str, Any], memories: Iterable[Any]) -> bool:
    current = profile.get(CONFIRMED_CHART_PROFILE_KEY)
    if not isinstance(current, dict):
        return True
    if int(current.get("version") or 0) != PROFILE_CHART_CACHE_VERSION:
        return True
    if str(current.get("profile_signature") or "") != profile_chart_signature(profile):
        return True
    current_sources = current.get("source_memory_ids", {})
    if not isinstance(current_sources, dict):
        return True
    expected_sources = confirmed_chart_source_ids(memories)
    return {
        "ziwei": sorted(int(x) for x in current_sources.get("ziwei", []) if str(x).isdigit()),
        "astrology": sorted(int(x) for x in current_sources.get("astrology", []) if str(x).isdigit()),
    } != expected_sources


def build_confirmed_chart_profile(
    profile: dict[str, Any],
    memories: Iterable[Any],
    *,
    existing: dict[str, Any] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    now = generated_at or datetime.now(timezone.utc).isoformat()
    existing = existing if isinstance(existing, dict) else {}
    memory_rows = list(memories)
    source_ids = confirmed_chart_source_ids(memory_rows)
    signature = profile_chart_signature(profile)

    ziwei_rows = [_row_to_dict(row) for row in memory_rows if _row_int(row, "id") in set(source_ids["ziwei"])]
    astrology_rows = [
        _row_to_dict(row) for row in memory_rows if _row_int(row, "id") in set(source_ids["astrology"])
    ]

    bazi_existing = existing.get("bazi") if isinstance(existing.get("bazi"), dict) else {}
    bazi = _build_bazi_section(profile, bazi_existing)
    ziwei_existing = existing.get("ziwei") if isinstance(existing.get("ziwei"), dict) else {}
    ziwei = _preserve_user_confirmed_ziwei_section(
        ziwei_existing,
        _build_ziwei_section(ziwei_rows),
        source_ids["ziwei"],
    )
    astrology = _build_astrology_section(astrology_rows)
    missing_report = _build_missing_report(profile, bazi, ziwei, astrology)

    return {
        "version": PROFILE_CHART_CACHE_VERSION,
        "status": "ready" if not missing_report["profile_missing"] else "profile_incomplete",
        "profile_signature": signature,
        "confirmed_at": str(existing.get("confirmed_at") or now),
        "updated_at": now,
        "source": "profile-memory-confirmed-chart",
        "source_memory_ids": source_ids,
        "bazi": bazi,
        "ziwei": ziwei,
        "astrology": astrology,
        "missing_report": missing_report,
        "github_enhancements": list(GITHUB_ENHANCEMENTS),
    }


def get_cached_bazi_chart(profile: dict[str, Any]) -> dict[str, Any] | None:
    confirmed = profile.get(CONFIRMED_CHART_PROFILE_KEY)
    if not isinstance(confirmed, dict):
        return None
    if str(confirmed.get("profile_signature") or "") != profile_chart_signature(profile):
        return None
    bazi = confirmed.get("bazi")
    if not isinstance(bazi, dict):
        return None
    chart = bazi.get("chart")
    if not isinstance(chart, dict) or not chart.get("ok"):
        return None
    cached = deepcopy(chart)
    cached["cache_hit"] = True
    cached["cache_source"] = CONFIRMED_CHART_PROFILE_KEY
    return cached


def attach_bazi_chart_to_profile(
    profile: dict[str, Any],
    memories: Iterable[Any],
    chart: dict[str, Any],
    *,
    generated_at: str | None = None,
) -> dict[str, Any]:
    updated = dict(profile)
    confirmed = build_confirmed_chart_profile(
        updated,
        memories,
        existing=updated.get(CONFIRMED_CHART_PROFILE_KEY) if isinstance(updated.get(CONFIRMED_CHART_PROFILE_KEY), dict) else None,
        generated_at=generated_at,
    )
    bazi = confirmed.setdefault("bazi", {})
    bazi["chart"] = _safe_chart_for_profile(chart)
    bazi["chart_cached_at"] = generated_at or datetime.now(timezone.utc).isoformat()
    bazi["status"] = "confirmed_cached_chart" if chart.get("ok") else "chart_generation_failed"
    updated[CONFIRMED_CHART_PROFILE_KEY] = confirmed
    return updated


def cached_ziwei_check(profile: dict[str, Any], question: str = "") -> dict[str, Any] | None:
    if chart_refresh_requested(question):
        return None
    confirmed = profile.get(CONFIRMED_CHART_PROFILE_KEY)
    if not isinstance(confirmed, dict):
        return None
    if str(confirmed.get("profile_signature") or "") != profile_chart_signature(profile):
        return None
    ziwei = confirmed.get("ziwei")
    if not isinstance(ziwei, dict) or not str(ziwei.get("status") or "").startswith("confirmed"):
        return None
    palaces = ziwei.get("palaces")
    return {
        "source": "confirmed_chart_profile.ziwei",
        "tool": "cached_confirmed_chart_profile",
        "ok": True,
        "cached": True,
        "matched": None,
        "status": ziwei.get("status", ""),
        "solar_date": ziwei.get("solar_date", ""),
        "lunar_date": ziwei.get("lunar_datetime", ""),
        "time": ziwei.get("true_solar_time") or ziwei.get("clock_time", ""),
        "five_elements_class": ziwei.get("five_elements_class", ""),
        "palace_count": len(palaces) if isinstance(palaces, list) else 0,
        "source_memory_ids": ziwei.get("source_memory_ids", []),
        "summary": ziwei.get("summary", ""),
        "error": "",
    }


def cached_astrology_tool_result(profile: dict[str, Any], question: str = "") -> dict[str, Any] | None:
    if chart_refresh_requested(question):
        return None
    confirmed = profile.get(CONFIRMED_CHART_PROFILE_KEY)
    if not isinstance(confirmed, dict):
        return None
    if str(confirmed.get("profile_signature") or "") != profile_chart_signature(profile):
        return None
    astrology = confirmed.get("astrology")
    if not isinstance(astrology, dict) or not str(astrology.get("status") or "").startswith("confirmed"):
        return None
    return {
        "ok": True,
        "tool": "astrology",
        "cached": True,
        "arguments": {"source": CONFIRMED_CHART_PROFILE_KEY},
        "summary": {
            "status": astrology.get("status", ""),
            "source_memory_ids": astrology.get("source_memory_ids", []),
            "placements": astrology.get("placements", [])[:36],
            "summary": astrology.get("summary", ""),
            "legacy_unparsed_memory_ids": astrology.get("legacy_unparsed_memory_ids", []),
        },
    }


def compact_confirmed_chart_for_context(confirmed: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(confirmed, dict):
        return {}
    bazi = confirmed.get("bazi") if isinstance(confirmed.get("bazi"), dict) else {}
    ziwei = confirmed.get("ziwei") if isinstance(confirmed.get("ziwei"), dict) else {}
    astrology = confirmed.get("astrology") if isinstance(confirmed.get("astrology"), dict) else {}
    bazi_chart = bazi.get("chart") if isinstance(bazi.get("chart"), dict) else {}
    bazi_preview = bazi_chart.get("preview") if isinstance(bazi_chart, dict) else ""
    try:
        bazi_preview_payload = json.loads(bazi_preview) if isinstance(bazi_preview, str) else {}
    except json.JSONDecodeError:
        bazi_preview_payload = {}
    return {
        "status": confirmed.get("status", ""),
        "profile_signature": confirmed.get("profile_signature", "")[:12],
        "bazi": {
            "status": bazi.get("status", ""),
            "pillars": bazi.get("pillars", ""),
            "chart_cached": bool(bazi_chart.get("ok")) if isinstance(bazi_chart, dict) else False,
            "day_master": bazi_preview_payload.get("day_master", "") if isinstance(bazi_preview_payload, dict) else "",
        },
        "ziwei": {
            "status": ziwei.get("status", ""),
            "source_memory_ids": ziwei.get("source_memory_ids", []),
            "palace_count": len(ziwei.get("palaces", [])) if isinstance(ziwei.get("palaces"), list) else 0,
            "summary": ziwei.get("summary", ""),
        },
        "astrology": {
            "status": astrology.get("status", ""),
            "source_memory_ids": astrology.get("source_memory_ids", []),
            "placements": astrology.get("placements", [])[:18],
            "legacy_unparsed_memory_ids": astrology.get("legacy_unparsed_memory_ids", []),
        },
        "missing_report": confirmed.get("missing_report", {}),
    }


def _build_bazi_section(profile: dict[str, Any], existing: dict[str, Any]) -> dict[str, Any]:
    section = {
        "status": "confirmed_profile_facts" if str(profile.get("bazi") or "").strip() else "missing",
        "source": "profiles.primary",
        "pillars": _normalize_space(profile.get("bazi")),
        "gregorian_birth": _normalize_space(profile.get("gregorian_birth")),
        "true_solar_time": _normalize_space(profile.get("true_solar_time")),
        "birth_place": _normalize_space(profile.get("birth_place")),
        "gender": _normalize_space(profile.get("gender")),
    }
    existing_chart = existing.get("chart") if isinstance(existing.get("chart"), dict) else None
    if existing_chart and existing_chart.get("ok"):
        section["status"] = "confirmed_cached_chart"
        section["chart"] = deepcopy(existing_chart)
        if existing.get("chart_cached_at"):
            section["chart_cached_at"] = existing.get("chart_cached_at")
    return section


def _build_ziwei_section(rows: list[dict[str, Any]]) -> dict[str, Any]:
    source_ids = [int(row["id"]) for row in rows if int(row.get("id") or 0)]
    readable_rows = [row for row in rows if not _looks_unparsed(row.get("content", ""))]
    combined = "\n".join(str(row.get("content") or "") for row in readable_rows)
    palaces = _extract_ziwei_palaces(combined)
    section = {
        "status": "confirmed_legacy_facts" if palaces or readable_rows else ("legacy_unparsed" if rows else "missing"),
        "source_memory_ids": sorted(set(source_ids)),
        "legacy_unparsed_memory_ids": sorted(
            {int(row["id"]) for row in rows if int(row.get("id") or 0) and _looks_unparsed(row.get("content", ""))}
        ),
        "true_solar_time": _extract_first(
            [
                r"真太阳时[：:\s约]*([0-9]{1,2}[:：][0-9]{1,2})",
                r"true_solar_time[：:\s-]*([0-9]{1,2}[:：][0-9]{1,2})",
                r"(?:子|丑|寅|卯|辰|巳|午|未|申|酉|戌|亥)时[（(\s约]*([0-9]{1,2}[:：][0-9]{1,2})",
            ],
            combined,
        ),
        "clock_time": _extract_first(
            [
                r"公历生日[：:\s]+[0-9年月日\s]+([0-9]{1,2}[:：][0-9]{1,2})",
                r"clock_time[：:\s-]*[0-9-]+\s+([0-9]{1,2}[:：][0-9]{1,2})",
                r"(?:子|丑|寅|卯|辰|巳|午|未|申|酉|戌|亥)时[（(\s约]*([0-9]{1,2}[:：][0-9]{1,2})",
            ],
            combined,
        ),
        "lunar_datetime": _extract_first(
            [r"lunar_datetime[：:\s-]*([^\n]+)", r"农历[：:\s]+([^\n。]+)"],
            combined,
        ),
        "birth_time_rule": _extract_first([r"(未时)", r"(Wei hour)", r"(weishi)"], combined),
        "palaces": palaces[:14],
        "summary": _clip(_first_nonempty([_sentence_with(combined, "紫微斗数"), _sentence_with(combined, "命宫"), combined]), 520),
    }
    if section["true_solar_time"] and not section["birth_time_rule"]:
        _m_clock = re.match(r"^\s*(\d{1,2})[:：](\d{1,2})\s*$", str(section["true_solar_time"]))
        if _m_clock:
            _hr = int(_m_clock.group(1)) % 24
            _branches = ("子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥")
            section["birth_time_rule"] = f"{_branches[0 if _hr in (23, 0) else (_hr + 1) // 2]}时"
    return section


def _preserve_user_confirmed_ziwei_section(
    existing: dict[str, Any],
    parsed: dict[str, Any],
    source_ids: list[int],
) -> dict[str, Any]:
    if not isinstance(existing, dict):
        return parsed
    status = str(existing.get("status") or "")
    if not (existing.get("user_confirmed") is True or status.startswith("confirmed_user")):
        return parsed
    preserved = deepcopy(existing)
    preserved["status"] = status or "confirmed_user_image"
    preserved["user_confirmed"] = True
    preserved["source_memory_ids"] = sorted(
        {
            *[
                int(item)
                for item in preserved.get("source_memory_ids", [])
                if str(item).strip().isdigit()
            ],
            *[int(item) for item in source_ids if str(item).strip().isdigit()],
        }
    )
    parsed_unparsed = parsed.get("legacy_unparsed_memory_ids", [])
    preserved["legacy_unparsed_memory_ids"] = sorted(
        {
            *[
                int(item)
                for item in preserved.get("legacy_unparsed_memory_ids", [])
                if str(item).strip().isdigit()
            ],
            *[
                int(item)
                for item in parsed_unparsed
                if str(item).strip().isdigit()
            ],
        }
    )
    return preserved


def _build_astrology_section(rows: list[dict[str, Any]]) -> dict[str, Any]:
    source_ids = [int(row["id"]) for row in rows if int(row.get("id") or 0)]
    readable_rows = [row for row in rows if not _looks_unparsed(row.get("content", ""))]
    combined = "\n".join(str(row.get("content") or "") for row in readable_rows)
    placements = _extract_astrology_placements(combined)
    section = {
        "status": "confirmed_legacy_facts" if placements else ("legacy_unparsed" if rows else "missing"),
        "source_memory_ids": sorted(set(source_ids)),
        "legacy_unparsed_memory_ids": sorted(
            {int(row["id"]) for row in rows if int(row.get("id") or 0) and _looks_unparsed(row.get("content", ""))}
        ),
        "placements": placements[:48],
        "summary": _clip(_first_nonempty([_sentence_with(combined, "星盘"), _sentence_with(combined, "太阳"), combined]), 520),
    }
    return section


def _build_missing_report(
    profile: dict[str, Any],
    bazi: dict[str, Any],
    ziwei: dict[str, Any],
    astrology: dict[str, Any],
) -> dict[str, list[str]]:
    profile_missing: list[str] = []
    for key, label in [
        ("gender", "gender"),
        ("birth_place", "birth_place"),
        ("gregorian_birth", "gregorian_birth"),
    ]:
        if not str(profile.get(key) or "").strip():
            profile_missing.append(label)
    if not str(profile.get("true_solar_time") or profile.get("bazi") or "").strip():
        profile_missing.append("true_solar_time_or_bazi")
    cache_missing = []
    if bazi.get("status") == "missing":
        cache_missing.append("bazi")
    if ziwei.get("status") == "missing":
        cache_missing.append("ziwei")
    if astrology.get("status") == "missing":
        cache_missing.append("astrology")
    legacy_unparsed = []
    if ziwei.get("status") == "legacy_unparsed":
        legacy_unparsed.append("ziwei")
    if astrology.get("status") == "legacy_unparsed":
        legacy_unparsed.append("astrology")
    return {
        "profile_missing": profile_missing,
        "cache_missing": cache_missing,
        "legacy_unparsed": legacy_unparsed,
        "tool_unavailable": [],
    }


def _extract_ziwei_palaces(text: str) -> list[dict[str, str]]:
    palaces: list[dict[str, str]] = []
    for segment in re.split(r"[。；;\n]+", str(text or "")):
        segment = _normalize_space(segment)
        if "宫" not in segment:
            continue
        match = re.search(r"([\u4e00-\u9fff]{1,4}宫)", segment)
        if not match:
            continue
        palaces.append({"name": match.group(1), "facts": _clip(segment, 220)})
    return _dedupe_dicts(palaces, "name")


def _extract_astrology_placements(text: str) -> list[str]:
    placements: list[str] = []
    for item in re.split(r"[，,；;。\n]+", str(text or "")):
        item = _normalize_space(item)
        if "：" in item:
            item = item.rsplit("：", 1)[1].strip()
        if ":" in item:
            item = item.rsplit(":", 1)[1].strip()
        if not item:
            continue
        if any(marker in item for marker in ("太阳", "月亮", "上升", "水星", "金星", "火星", "木星", "土星", "天王", "海王", "冥王", "北交", "南交", "天顶", "凯龙", "婚神", "福点", "宿命点")):
            placements.append(_clip(item, 120))
    return _dedupe(placements)


def _safe_chart_for_profile(chart: dict[str, Any]) -> dict[str, Any]:
    safe = deepcopy(chart)
    safe.pop("cache_hit", None)
    safe.pop("cache_source", None)
    if "raw" in safe:
        safe["raw"] = _clip(str(safe["raw"]), 800)
    return safe


def _is_ziwei_source(tags: str, content_lower: str) -> bool:
    return (
        "ziwei" in tags
        or "紫微" in tags
        or "紫微斗数" in content_lower
        or "profile_import_chart_image" in content_lower
        or "true_solar_time" in content_lower and "wei" in content_lower
    )


def _is_astrology_source(tags: str, content_lower: str) -> bool:
    if "ziwei" in tags and "western_astrology" not in tags and "natal_chart" not in tags:
        return "星盘" in content_lower or "占星" in content_lower or "西占" in content_lower
    return (
        "western_astrology" in tags
        or "natal_chart" in tags
        or ("astrology" in tags and "ziwei" not in tags)
        or "星盘" in content_lower
        or "占星" in content_lower
    )


def _looks_unparsed(text: Any) -> bool:
    value = str(text or "")
    if not value:
        return True
    question_marks = value.count("?") + value.count("�")
    chinese_chars = len(re.findall(r"[\u4e00-\u9fff]", value))
    ascii_letters = len(re.findall(r"[A-Za-z]", value))
    return question_marks >= 12 and chinese_chars < 12 and ascii_letters < 80


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": _row_int(row, "id"),
        "kind": _row_text(row, "kind"),
        "source": _row_text(row, "source"),
        "tags": _row_text(row, "tags"),
        "content": _row_text(row, "content"),
        "created_at": _row_text(row, "created_at"),
    }


def _row_text(row: Any, key: str) -> str:
    try:
        value = row[key]
    except Exception:
        value = getattr(row, key, "")
    return str(value or "")


def _row_int(row: Any, key: str) -> int:
    try:
        return int(_row_text(row, key) or 0)
    except ValueError:
        return 0


def _normalize_space(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _clip(text: str, limit: int = 360) -> str:
    cleaned = _normalize_space(text)
    return cleaned if len(cleaned) <= limit else cleaned[:limit].rstrip() + "..."


def _dedupe(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def _dedupe_dicts(items: Iterable[dict[str, str]], key: str) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        value = str(item.get(key) or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(item)
    return out


def _extract_first(patterns: list[str], text: str) -> str:
    for pattern in patterns:
        if pattern in {"14[:：]20", "14[:：]20"}:
            match = re.search(pattern, text)
            if match:
                return pattern.replace("[:：]", ":")
            continue
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return _normalize_space(match.group(1))
    return ""


def _sentence_with(text: str, marker: str) -> str:
    for segment in re.split(r"[。；;\n]+", str(text or "")):
        if marker in segment:
            return _normalize_space(segment)
    return ""


def _first_nonempty(values: Iterable[str]) -> str:
    for value in values:
        if str(value or "").strip():
            return str(value)
    return ""
