from __future__ import annotations

from datetime import datetime
import json
import re
from typing import Any
from zoneinfo import ZoneInfo

from .confirmed_charts import cached_astrology_tool_result, cached_ziwei_check
from .chart_runtime import ChartRuntimeError, resolve_chart_runtime
from .mcp_client import StdioMcpClient
from .temporal_scope import current_user_question, extract_temporal_scope
from .ziwei_views import build_ziwei_views, normalized_natal, repair_horoscope_palaces, ziwei_flying_queries


TAIBU_MCP_VERSION = "3.5.0"
# Compatibility labels describe the requirement, never the observed runtime.
TAIBU_MCP_PACKAGE = f"taibu-mcp@{TAIBU_MCP_VERSION}"

DIVINATION_KEYWORDS = (
    "奇门",
    "奇門",
    "大六壬",
    "六壬",
    "小六壬",
    "马前课",
    "馬前課",
    "梅花",
    "起局",
    "起课",
    "起課",
    "起卦",
    "多术数",
    "多術數",
    "星占",
    "占星",
    "星盘",
    "西占",
    "次限",
    "太阳返照",
    "日返",
    "宫主星",
    "定位星",
    "紫微",
    "紫薇",
    "斗数",
    "斗數",
    "转宫",
    "轉宮",
    "立太极",
    "立太極",
)

TIMING_KEYWORDS = (
    "应期",
    "應期",
    "什么时候",
    "何时",
    "哪天",
    "哪一日",
    "几月",
    "哪月",
    "时间窗口",
    "日期窗口",
    "流月",
    "流日",
    "逐日紫微",
    "行运",
    "行運",
    "动态盘",
    "動態盤",
    "窄窗口",
    "transit",
    "Transit",
    "精确日期",
    "精準日期",
    "今年",
    "明年",
    "本月",
    "下月",
)

_KNOWN_PLACES: tuple[tuple[tuple[str, ...], float, float, str], ...] = (
    (("北京", "北京市", "beijing"), 39.9042, 116.4074, "Asia/Shanghai"),
    (("上海", "上海市", "shanghai"), 31.2304, 121.4737, "Asia/Shanghai"),
    (("广州", "广州市", "guangzhou"), 23.1291, 113.2644, "Asia/Shanghai"),
    (("深圳", "深圳市", "shenzhen"), 22.5431, 114.0579, "Asia/Shanghai"),
    (("杭州", "杭州市", "hangzhou"), 30.2741, 120.1551, "Asia/Shanghai"),
    (("南京", "南京市", "nanjing"), 32.0603, 118.7969, "Asia/Shanghai"),
    (("苏州", "苏州市", "suzhou"), 31.2989, 120.5853, "Asia/Shanghai"),
    (("成都", "成都市", "chengdu"), 30.5728, 104.0668, "Asia/Shanghai"),
    (("重庆", "重庆市", "chongqing"), 29.5630, 106.5516, "Asia/Shanghai"),
    (("武汉", "武汉市", "wuhan"), 30.5928, 114.3055, "Asia/Shanghai"),
    (("西安", "西安市", "xian", "xi'an"), 34.3416, 108.9398, "Asia/Shanghai"),
    (("天津", "天津市", "tianjin"), 39.3434, 117.3616, "Asia/Shanghai"),
    (("青岛", "青岛市", "qingdao"), 36.0671, 120.3826, "Asia/Shanghai"),
    (("长沙", "长沙市", "changsha"), 28.2282, 112.9388, "Asia/Shanghai"),
    (("郑州", "郑州市", "zhengzhou"), 34.7466, 113.6253, "Asia/Shanghai"),
    (("合肥", "合肥市", "hefei"), 31.8206, 117.2272, "Asia/Shanghai"),
    (("福州", "福州市", "fuzhou"), 26.0745, 119.2965, "Asia/Shanghai"),
    (("厦门", "厦门市", "xiamen"), 24.4798, 118.0894, "Asia/Shanghai"),
    (("昆明", "昆明市", "kunming"), 25.0389, 102.7183, "Asia/Shanghai"),
    (("沈阳", "沈阳市", "shenyang"), 41.8057, 123.4315, "Asia/Shanghai"),
)

_ASTRO_FACTORS = (
    "太阳",
    "月亮",
    "上升",
    "水星",
    "金星",
    "火星",
    "木星",
    "土星",
    "天王星",
    "海王星",
    "冥王星",
    "北交点",
    "南交点",
    "天顶",
)


def _has_timing_intent(question: str) -> bool:
    text = current_user_question(question)
    if any(marker in text for marker in TIMING_KEYWORDS) or re.search(
        r"(?<!\d)(?:19|20|21)\d{2}(?:\s*年|[-/.])",
        text,
    ):
        return True
    return bool(extract_temporal_scope(text).get("forecast", {}).get("explicit"))


def needs_divination_snapshot(question: str) -> bool:
    text = current_user_question(question)
    return any(marker in text for marker in DIVINATION_KEYWORDS) or _has_timing_intent(text)


def _required_dynamic_systems(question: str) -> list[str]:
    text = current_user_question(question)
    required: list[str] = []
    if _has_timing_intent(text):
        return ["ziwei_horoscope", "astrology"]
    if any(marker in text for marker in ("紫微动态", "紫微動態", "逐日紫微", "流月", "流日")):
        required.append("ziwei_horoscope")
    if any(marker in text.lower() for marker in ("西占行运", "西占行運", "动态星盘", "動態星盤", "transit")):
        required.append("astrology")
    return required


def dynamic_coverage_status(
    question: str,
    snapshot: dict[str, Any] | None,
    *,
    moment: datetime | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> dict[str, Any]:
    """Compare a snapshot with the current question's dynamic target contract."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    expected_scope = extract_temporal_scope(
        current_user_question(question),
        now=moment,
        timezone_name=timezone_name,
    )
    expected = expected_scope.get("forecast", {})
    actual_scope = snapshot.get("temporal_scope", {}) if isinstance(snapshot.get("temporal_scope"), dict) else {}
    actual = actual_scope.get("forecast", {}) if isinstance(actual_scope.get("forecast"), dict) else {}
    required_systems = _required_dynamic_systems(question)

    target_missing: list[str] = []
    target_fields = (
        ("start_date", "target_start"),
        ("end_date", "target_end"),
        ("scan_mode", "scan_mode"),
        ("sample_count", "sample_count"),
    )
    for source_field, diagnostic_field in target_fields:
        if actual.get(source_field) != expected.get(source_field):
            target_missing.append(diagnostic_field)

    coverage = snapshot.get("coverage", {}) if isinstance(snapshot.get("coverage"), dict) else {}
    tools = snapshot.get("tools", {}) if isinstance(snapshot.get("tools"), dict) else {}
    missing_by_system: dict[str, list[str]] = {"ziwei": [], "astrology": []}
    sample_counts: dict[str, dict[str, int]] = {}
    system_keys = {
        "ziwei_horoscope": "ziwei",
        "astrology": "astrology",
    }
    expected_count = int(expected.get("sample_count") or 0)
    for system in required_systems:
        diagnostic_key = system_keys[system]
        system_coverage = coverage.get(system, {}) if isinstance(coverage.get(system), dict) else {}
        tool_item = tools.get(system, {}) if isinstance(tools.get(system), dict) else {}
        missing = [str(item) for item in (system_coverage.get("missing_fields") or []) if str(item)]
        actual_count = int(system_coverage.get("sample_count") or 0)
        sample_counts[diagnostic_key] = {"actual": actual_count, "expected": expected_count}
        if not system_coverage:
            missing.append("coverage")
        elif not bool(system_coverage.get("complete")) and not missing:
            missing.append("coverage_incomplete")
        if actual_count != expected_count:
            missing.append("sample_count")
        if not tool_item:
            missing.append("tool_snapshot")
        elif tool_item.get("ok") is False:
            missing.append("tool_failed")
        arguments = tool_item.get("arguments", {}) if isinstance(tool_item.get("arguments"), dict) else {}
        if arguments:
            argument_targets = (
                ("target_start", "start_date", "tool_target_start"),
                ("target_end", "end_date", "tool_target_end"),
                ("sample_count", "sample_count", "tool_sample_count"),
            )
            for argument_field, expected_field, diagnostic_field in argument_targets:
                if arguments.get(argument_field) != expected.get(expected_field):
                    missing.append(diagnostic_field)
        missing_by_system[diagnostic_key] = list(dict.fromkeys(missing))

    required_missing = any(missing_by_system[system_keys[item]] for item in required_systems)
    required = bool(required_systems)
    complete = bool(not required or (not target_missing and not required_missing))
    return {
        "required": required,
        "complete": complete,
        "required_systems": required_systems,
        "target_start": str(expected.get("start_date") or ""),
        "target_end": str(expected.get("end_date") or ""),
        "scan_mode": str(expected.get("scan_mode") or ""),
        "expected_sample_count": expected_count,
        "daily_precision_expected": bool(expected.get("precise_day_eligible")),
        "missing_coverage_fields": {
            "target": target_missing,
            **missing_by_system,
        },
        "sample_counts": sample_counts,
    }


def mark_dynamic_repair(
    question: str,
    snapshot: dict[str, Any],
    *,
    stage: str,
    attempted: bool,
    target_source: str = "question",
    moment: datetime | None = None,
) -> dict[str, Any]:
    status = dynamic_coverage_status(question, snapshot, moment=moment)
    metadata = {
        "stage": str(stage),
        "required": bool(status.get("required")),
        "attempted": bool(attempted),
        "attempt_count": 1 if attempted else 0,
        "succeeded": bool(status.get("complete")) if attempted else None,
        "coverage_complete": bool(status.get("complete")),
        "target_source": str(target_source),
        "target_start": str(status.get("target_start") or ""),
        "target_end": str(status.get("target_end") or ""),
        "scan_mode": str(status.get("scan_mode") or ""),
        "required_systems": list(status.get("required_systems") or []),
        "missing_coverage_fields": dict(status.get("missing_coverage_fields") or {}),
        "sample_counts": dict(status.get("sample_counts") or {}),
    }
    if attempted and not status.get("complete"):
        metadata = dynamic_repair_failure_metadata(
            question,
            snapshot,
            stage=stage,
            target_source=target_source,
            moment=moment,
        )
    coverage = snapshot.setdefault("coverage", {})
    if isinstance(coverage, dict):
        coverage["dynamic"] = status
    snapshot["auto_repair_attempted"] = bool(attempted)
    snapshot["auto_repair_succeeded"] = bool(attempted and status.get("complete"))
    snapshot["dynamic_repair"] = metadata
    return snapshot


def _sanitize_tool_error(value: Any, *, limit: int = 180) -> str:
    lines: list[str] = []
    for raw_line in str(value or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if re.match(r"(?i)^(traceback\b|file\s+[\"']|at\s+\S+|during handling of)", line):
            continue
        lines.append(line)
    text = " ".join(lines)
    text = re.sub(
        r"(?i)\b(api[_-]?key|token|password|passwd|secret|authorization)\b\s*[:=]\s*(?:bearer\s+)?[^\s,;]+",
        lambda match: f"{match.group(1)}=[redacted]",
        text,
    )
    text = re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [redacted]", text)
    text = re.sub(r"(?i)(?<!\w)[A-Z]:\\[^\s\"']+", "[local-path]", text)
    text = re.sub(r"(?i)(?<!\w)/(?:users|home|root|var|tmp)/[^\s\"']+", "[local-path]", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return "tool error (details unavailable)"
    if len(text) > limit:
        return text[: limit - 3].rstrip() + "..."
    return text


def _safe_error_code(item: dict[str, Any], message: str) -> str:
    explicit = str(item.get("code") or "").strip()
    if re.fullmatch(r"(?i)(?:E|ERR|HTTP|TAIBU)[-_.A-Z0-9]{2,47}", explicit):
        return explicit[:48]
    match = re.search(r"\b(?:E|ERR)[-_][A-Z0-9_-]{2,48}\b", str(message or ""), re.IGNORECASE)
    if match:
        return match.group(0)[:48]
    http_match = re.search(r"\b(?:HTTP\s*)?([45]\d\d)\b", str(message or ""), re.IGNORECASE)
    if http_match:
        return f"HTTP_{http_match.group(1)}"
    return "tool_error"


def format_dynamic_repair_failure_block(metadata: dict[str, Any]) -> str:
    failed_systems = list(metadata.get("failed_systems") or [])
    failed_tools = list(metadata.get("failed_tools") or [])
    systems_text = "、".join(failed_systems) or "未识别"
    tools_text = "、".join(failed_tools) or "未识别"

    missing_parts: list[str] = []
    for key in ("target", "ziwei", "astrology"):
        fields = list((metadata.get("missing_coverage_fields") or {}).get(key) or [])
        if fields:
            missing_parts.append(f"{key}={','.join(str(item) for item in fields)}")
    missing_text = "；".join(missing_parts) or "未报告"

    sample_parts: list[str] = []
    for key in ("ziwei", "astrology"):
        counts = (metadata.get("sample_counts") or {}).get(key)
        if isinstance(counts, dict):
            sample_parts.append(f"{key}={int(counts.get('actual') or 0)}/{int(counts.get('expected') or 0)}")
    sample_text = "；".join(sample_parts) or "未报告"

    error_parts = [
        f"[{item.get('system')}/{item.get('code')}] {item.get('message')}"
        for item in list(metadata.get("sample_errors") or [])[:3]
        if isinstance(item, dict)
    ]
    error_text = "；".join(error_parts) or "无可用错误码"
    taibu = metadata.get("taibu", {}) if isinstance(metadata.get("taibu"), dict) else {}
    return "\n".join(
        [
            "排盘失败信息",
            "- 自动重试：已尝试一次",
            (
                f"- 目标范围：{metadata.get('target_start') or '未知'} 至 "
                f"{metadata.get('target_end') or '未知'}；扫描模式：{metadata.get('scan_mode') or '未知'}"
            ),
            f"- 失败系统/工具：{systems_text} / {tools_text}",
            f"- 缺失覆盖字段：{missing_text}",
            f"- 样本数：{sample_text}",
            f"- taibu 包/版本：{taibu.get('package') or '未知'} / {taibu.get('version') or '未知'}",
            f"- 错误样例：{error_text}",
        ]
    )


def dynamic_repair_failure_metadata(
    question: str,
    snapshot: dict[str, Any],
    *,
    stage: str,
    target_source: str,
    moment: datetime | None = None,
) -> dict[str, Any]:
    status = dynamic_coverage_status(question, snapshot, moment=moment)
    coverage = snapshot.get("coverage", {}) if isinstance(snapshot.get("coverage"), dict) else {}
    tools = snapshot.get("tools", {}) if isinstance(snapshot.get("tools"), dict) else {}
    labels = {
        "ziwei_horoscope": ("Ziwei", "ziwei"),
        "astrology": ("astrology", "astrology"),
    }
    failed_systems: list[str] = []
    failed_tools: list[str] = []
    errors: list[dict[str, str]] = []
    target_missing = list((status.get("missing_coverage_fields") or {}).get("target") or [])

    for tool_name in status.get("required_systems") or []:
        label, diagnostic_key = labels.get(str(tool_name), (str(tool_name), str(tool_name)))
        item = tools.get(tool_name, {}) if isinstance(tools.get(tool_name), dict) else {}
        system_coverage = coverage.get(tool_name, {}) if isinstance(coverage.get(tool_name), dict) else {}
        missing = list((status.get("missing_coverage_fields") or {}).get(diagnostic_key) or [])
        failed = bool(target_missing or missing or not item.get("ok") or not system_coverage.get("complete"))
        if not failed:
            continue
        failed_systems.append(label)
        failed_tools.append(str(tool_name))
        candidates: list[dict[str, Any]] = []
        if item.get("error"):
            candidates.append({"error": item.get("error"), "code": item.get("error_code")})
        candidates.extend(entry for entry in (item.get("sample_errors") or []) if isinstance(entry, dict))
        for candidate in candidates:
            if len(errors) >= 3:
                break
            raw_message = str(candidate.get("error") or candidate.get("message") or "")
            message = _sanitize_tool_error(raw_message)
            errors.append(
                {
                    "system": label,
                    "tool": str(tool_name),
                    "code": _safe_error_code(candidate, raw_message),
                    "message": message,
                }
            )

    engine_versions = snapshot.get("engine_versions", {}) if isinstance(snapshot.get("engine_versions"), dict) else {}
    metadata: dict[str, Any] = {
        "stage": str(stage),
        "required": bool(status.get("required")),
        "attempted": True,
        "automatic_retry_attempted": True,
        "attempt_count": 1,
        "succeeded": False,
        "coverage_complete": False,
        "target_source": str(target_source),
        "target_start": str(status.get("target_start") or ""),
        "target_end": str(status.get("target_end") or ""),
        "scan_mode": str(status.get("scan_mode") or ""),
        "required_systems": list(status.get("required_systems") or []),
        "failed_systems": failed_systems,
        "failed_tools": failed_tools,
        "missing_coverage_fields": dict(status.get("missing_coverage_fields") or {}),
        "sample_counts": dict(status.get("sample_counts") or {}),
        "taibu": {
            "package": _sanitize_tool_error(
                engine_versions.get("package") or "unknown",
                limit=120,
            ),
            "version": _sanitize_tool_error(
                engine_versions.get("taibu-mcp") or "unknown",
                limit=40,
            ),
        },
        "sample_errors": errors,
    }
    metadata["failure_block"] = format_dynamic_repair_failure_block(metadata)
    return metadata


def _safe_prompt_sample_errors(item: dict[str, Any]) -> list[dict[str, str]]:
    safe: list[dict[str, str]] = []
    for candidate in (item.get("sample_errors") or [])[:3]:
        if not isinstance(candidate, dict):
            continue
        raw_message = str(candidate.get("error") or candidate.get("message") or "")
        raw_date = str(candidate.get("date") or "")
        safe.append(
            {
                "date": raw_date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date) else "",
                "code": _safe_error_code(candidate, raw_message),
                "error": _sanitize_tool_error(raw_message),
            }
        )
    return safe


def _extract_birth_datetime(value: str) -> tuple[int, int, int, int, int] | None:
    text = str(value or "").strip()
    if not text:
        return None
    match = re.search(
        r"(\d{4})\s*(?:年|[-/.])\s*(\d{1,2})\s*(?:月|[-/.])\s*(\d{1,2})\s*(?:日|号)?"
        r"(?:\s*[T ]\s*|\s+)(\d{1,2})(?:\s*[:：点时]\s*(\d{1,2}))?",
        text,
    )
    if not match:
        return None
    year, month, day, hour, minute = match.groups()
    return int(year), int(month), int(day), int(hour), int(minute or "0")


def _extract_time_only(value: str) -> tuple[int, int] | None:
    match = re.search(r"(?<!\d)([01]?\d|2[0-3])\s*(?:[:：点时])\s*([0-5]?\d)?", str(value or ""))
    if not match:
        return None
    hour, minute = match.groups()
    return int(hour), int(minute or "0")


def _float_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def enrich_profile_location(profile: dict[str, Any]) -> dict[str, Any]:
    """Add known city-center coordinates without replacing user-confirmed values."""
    enriched = dict(profile or {})
    latitude = _float_or_none(enriched.get("latitude"))
    longitude = _float_or_none(enriched.get("longitude"))
    timezone_name = str(enriched.get("birth_timezone") or enriched.get("timezone") or "").strip()
    if latitude is not None and longitude is not None:
        enriched["latitude"] = latitude
        enriched["longitude"] = longitude
        if timezone_name:
            enriched["birth_timezone"] = timezone_name
        return enriched
    place = str(enriched.get("birth_place") or "").strip().lower()
    for aliases, known_latitude, known_longitude, known_timezone in _KNOWN_PLACES:
        if any(alias.lower() in place for alias in aliases):
            enriched.setdefault("latitude", known_latitude)
            enriched.setdefault("longitude", known_longitude)
            enriched.setdefault("birth_timezone", known_timezone)
            enriched.setdefault("coordinate_source", "known_city_center")
            break
    return enriched


def _profile_birth_parts(profile: dict[str, Any]) -> dict[str, Any]:
    enriched = enrich_profile_location(profile)
    civil_birth = _extract_birth_datetime(str(enriched.get("gregorian_birth", "")))
    if not civil_birth:
        return {}
    year, month, day, civil_hour, civil_minute = civil_birth
    traditional_text = str(enriched.get("true_solar_time", ""))
    traditional_date = _extract_birth_datetime(traditional_text)
    traditional_time = _extract_time_only(traditional_text)
    traditional_hour, traditional_minute = traditional_time or (civil_hour, civil_minute)
    gender_raw = str(enriched.get("gender", ""))
    gender = "female" if "女" in gender_raw.lower() or "female" in gender_raw.lower() else "male"
    parts: dict[str, Any] = {
        "birthYear": year,
        "birthMonth": month,
        "birthDay": day,
        "birthHour": civil_hour,
        "birthMinute": civil_minute,
        "traditionalBirthHour": traditional_hour,
        "traditionalBirthMinute": traditional_minute,
        "traditionalTimeConfirmed": bool(traditional_time),
        "traditionalBirthYear": traditional_date[0] if traditional_date else year,
        "traditionalBirthMonth": traditional_date[1] if traditional_date else month,
        "traditionalBirthDay": traditional_date[2] if traditional_date else day,
        "birthPlace": str(enriched.get("birth_place", "")).strip(),
        "birthTimezone": str(enriched.get("birth_timezone") or "").strip(),
        "gender": gender,
    }
    latitude = _float_or_none(enriched.get("latitude"))
    longitude = _float_or_none(enriched.get("longitude"))
    if latitude is not None and longitude is not None:
        parts["latitude"] = latitude
        parts["longitude"] = longitude
        parts["coordinateSource"] = str(enriched.get("coordinate_source") or "profile")
    return parts


def _lunar_parts(moment: datetime) -> dict[str, int | str]:
    try:
        from lunar_python import Solar

        lunar = Solar.fromYmdHms(
            moment.year,
            moment.month,
            moment.day,
            moment.hour,
            moment.minute,
            moment.second,
        ).getLunar()
        return {
            "lunarMonth": int(lunar.getMonth()),
            "lunarDay": int(lunar.getDay()),
            "timeZhi": str(lunar.getTimeZhi()),
            "timeGanzhi": str(lunar.getTimeInGanZhi()),
            "yearGanzhi": str(lunar.getYearInGanZhi()),
            "monthGanzhi": str(lunar.getMonthInGanZhi()),
            "dayGanzhi": str(lunar.getDayInGanZhi()),
        }
    except Exception as exc:
        return {"error": str(exc)}


def _shichen_index(hour: int) -> int:
    if hour in {23, 0}:
        return 1
    return (hour + 1) // 2 + 1


def _text_json(result: dict[str, Any]) -> Any:
    content = result.get("content", []) if isinstance(result, dict) else []
    if not isinstance(content, list):
        return None
    texts = [str(item.get("text", "")) for item in content if isinstance(item, dict) and item.get("type") == "text"]
    raw = "\n".join(text for text in texts if text).strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def _structured(result: dict[str, Any]) -> Any:
    if not isinstance(result, dict):
        return result
    structured = result.get("structuredContent")
    if structured is not None:
        return structured
    parsed = _text_json(result)
    return parsed if parsed is not None else result


def _call_tool_raw(client: StdioMcpClient, name: str, arguments: dict[str, Any]) -> tuple[Any | None, str]:
    try:
        payload = client.call_tool(name, arguments)
        result = payload.get("result", payload)
        if isinstance(result, dict) and result.get("isError"):
            error = _text_json(result)
            return None, str(error or f"{name} returned isError=true")
        data = _structured(result)
        if isinstance(data, str) and data.strip().lower().startswith("error:"):
            return None, data.strip()
        return data, ""
    except Exception as exc:
        return None, str(exc)


def _find_palaces(palaces: list[dict[str, Any]], field: str, value: str) -> list[str]:
    return [str(item.get("宫位") or item.get("宫名") or "") for item in palaces if str(item.get(field) or "") == value]


def _compact_qimen(data: dict[str, Any]) -> dict[str, Any]:
    raw_palaces = data.get("九宫盘", [])
    palaces: list[dict[str, Any]] = []
    if isinstance(raw_palaces, list):
        for palace in raw_palaces:
            if not isinstance(palace, dict):
                continue
            palaces.append(
                {
                    "宫名": palace.get("宫名"),
                    "宫位序号": palace.get("宫位序号"),
                    "宫位": palace.get("宫位"),
                    "宫位五行": palace.get("宫位五行"),
                    "方位": palace.get("方位"),
                    "八神": palace.get("八神"),
                    "九星": palace.get("九星"),
                    "九星五行": palace.get("九星五行"),
                    "八门": palace.get("八门"),
                    "八门五行": palace.get("八门五行"),
                    "天盘天干": palace.get("天盘天干"),
                    "地盘天干": palace.get("地盘天干"),
                    "宫位状态": palace.get("宫位状态", []),
                    "格局": palace.get("格局", []),
                    "宫旺衰": palace.get("宫旺衰"),
                    "天盘天干五行": palace.get("天盘天干五行"),
                    "地盘天干五行": palace.get("地盘天干五行"),
                }
            )
    basic = data.get("基本信息", {}) if isinstance(data.get("基本信息"), dict) else {}
    pillars = str(basic.get("四柱") or "").split()
    day_stem = pillars[2][:1] if len(pillars) >= 3 else ""
    hour_stem = pillars[3][:1] if len(pillars) >= 4 else ""
    anchors = {
        "天盘乙奇宫": _find_palaces(palaces, "天盘天干", "乙"),
        "地盘乙奇宫": _find_palaces(palaces, "地盘天干", "乙"),
        "日干": day_stem,
        "日干天盘落宫": _find_palaces(palaces, "天盘天干", day_stem) if day_stem else [],
        "时干": hour_stem,
        "时干天盘落宫": _find_palaces(palaces, "天盘天干", hour_stem) if hour_stem else [],
        "值符星落宫": _find_palaces(palaces, "九星", str(basic.get("值符") or "")),
        "值使门落宫": _find_palaces(palaces, "八门", str(basic.get("值使") or "")),
    }
    return {
        "基本信息": basic,
        "关键落宫": anchors,
        "九宫盘": palaces,
        "空亡信息": data.get("空亡信息", {}),
        "驿马": data.get("驿马", {}),
        "十干月令旺衰": data.get("十干月令旺衰", {}),
        "全局格局": data.get("全局格局", []),
    }


def _compact_astrology(data: dict[str, Any]) -> dict[str, Any]:
    extended = data.get("扩展信息", {}) if isinstance(data.get("扩展信息"), dict) else {}
    matrix = extended.get("完整相位矩阵", {}) if isinstance(extended.get("完整相位矩阵"), dict) else {}
    return {
        "基础坐标": data.get("基础坐标", {}),
        "命盘锚点": data.get("命盘锚点", {}),
        "本命主星": data.get("本命主星", []),
        "当前流运触发": data.get("当前流运触发", []),
        "附加点与交点": extended.get("附加点与交点", []),
        "宫位宫头": extended.get("宫位宫头", []),
        "完整相位矩阵": {
            "本命": matrix.get("本命", []),
            "流运": matrix.get("流运", []),
        },
        "完整相位矩阵字段存在": "完整相位矩阵" in extended and "本命" in matrix and "流运" in matrix,
    }


def _compact_ziwei_horoscope(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "基本信息": data.get("基本信息", {}),
        "运限叠宫": data.get("运限叠宫", []),
        "流年星曜": data.get("流年星曜", {}),
        "岁前十二星": data.get("岁前十二星", []),
        "将前十二星": data.get("将前十二星", []),
    }


def _compact_tool_result(name: str, data: Any) -> Any:
    if not isinstance(data, dict):
        return data
    if name == "qimen":
        return _compact_qimen(data)
    if name == "ziwei_horoscope":
        return _compact_ziwei_horoscope(data)
    if name == "astrology":
        return _compact_astrology(data)
    if name == "daliuren":
        return {
            "基本信息": data.get("基本信息", {}),
            "四课": data.get("四课", []),
            "三传": data.get("三传", []),
            "天地盘节选": (data.get("天地盘", []) or [])[:12] if isinstance(data.get("天地盘", []), list) else [],
        }
    if name == "xiaoliuren":
        return {
            "起课信息": data.get("起课信息", {}),
            "推演链": data.get("推演链", {}),
            "结果": data.get("结果", {}),
        }
    if name == "meihua":
        return {
            "起卦信息": data.get("起卦信息", {}),
            "卦盘": data.get("卦盘", {}),
            "干支时间": data.get("干支时间", []),
            "体用分析": data.get("体用分析", {}),
            "判断参考": data.get("判断参考", {}),
        }
    return data


def _selected_tools(question: str) -> list[str]:
    text = current_user_question(question)
    tools: list[str] = []
    if any(marker in text for marker in ("梅花", "起卦")):
        tools.append("meihua")
    if any(marker in text for marker in ("奇门", "奇門", "起局")):
        tools.append("qimen")
    if any(marker in text for marker in ("大六壬", "六壬")):
        tools.append("daliuren")
    if any(marker in text for marker in ("小六壬", "马前课", "馬前課")):
        tools.append("xiaoliuren")
    if any(marker in text for marker in ("紫微", "紫薇", "斗数", "斗數", "转宫", "轉宮", "立太极", "立太極")):
        tools.append("ziwei_horoscope")
    if any(marker in text for marker in ("星占", "占星", "星盘", "星盤", "西占", "次限", "太阳返照", "日返", "宫主星", "定位星")):
        tools.append("astrology")
    if any(marker in text for marker in ("多术数", "多術數", "综合术数", "綜合術數")):
        tools.extend(["meihua", "qimen", "daliuren", "xiaoliuren", "ziwei_horoscope", "astrology"])
    if any(marker in text for marker in ("起课", "占问", "占断")) and not tools:
        tools.extend(["qimen", "daliuren", "xiaoliuren"])
    if _has_timing_intent(text):
        tools.extend(["ziwei_horoscope", "astrology"])
    return list(dict.fromkeys(tools))


def _group_ziwei_scope(rows: list[dict[str, Any]], scope_name: str) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    current_signature = ""
    for row in rows:
        layers = row.get("summary", {}).get("运限叠宫", [])
        payload = next(
            (item for item in layers if isinstance(item, dict) and str(item.get("层次") or "") == scope_name),
            None,
        )
        if not isinstance(payload, dict):
            continue
        signature = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if current is not None and signature == current_signature:
            current["结束日期"] = row["date"]
            current["样本数"] += 1
            continue
        current = {
            "开始日期": row["date"],
            "结束日期": row["date"],
            "样本数": 1,
            "排盘": payload,
        }
        segments.append(current)
        current_signature = signature
    return segments


def _compress_ziwei_series(rows: list[dict[str, Any]], forecast: dict[str, Any]) -> dict[str, Any]:
    first = rows[0]["summary"] if rows else {}
    daily: list[dict[str, Any]] = []
    for row in rows:
        layer = next(
            (
                item
                for item in row.get("summary", {}).get("运限叠宫", [])
                if isinstance(item, dict) and str(item.get("层次") or "") == "流日"
            ),
            None,
        )
        if layer:
            daily.append({"日期": row["date"], "排盘": layer})
    return {
        "目标区间": {
            "开始": forecast.get("start_date"),
            "结束": forecast.get("end_date"),
            "扫描方式": forecast.get("scan_mode"),
            "样本数": len(rows),
        },
        "基本信息": first.get("基本信息", {}),
        "大限分段": _group_ziwei_scope(rows, "大限"),
        "流年分段": _group_ziwei_scope(rows, "流年"),
        "小限分段": _group_ziwei_scope(rows, "小限"),
        "流月分段": _group_ziwei_scope(rows, "流月"),
        "逐日流日": daily,
        "流年星曜": first.get("流年星曜", {}),
        "岁前十二星": first.get("岁前十二星", []),
        "将前十二星": first.get("将前十二星", []),
    }


def _aspect_key(item: dict[str, Any]) -> str:
    return "|".join(
        [
            str(item.get("起点") or item.get("流运星体") or ""),
            str(item.get("相位") or ""),
            str(item.get("终点") or item.get("对象") or ""),
        ]
    )


def _compress_aspect_windows(rows: list[dict[str, Any]], scan_mode: str) -> list[dict[str, Any]]:
    occurrences: dict[str, list[tuple[int, str, dict[str, Any]]]] = {}
    for index, row in enumerate(rows):
        matrix = row.get("summary", {}).get("完整相位矩阵", {})
        aspects = matrix.get("流运", []) if isinstance(matrix, dict) else []
        for aspect in aspects if isinstance(aspects, list) else []:
            if not isinstance(aspect, dict):
                continue
            key = _aspect_key(aspect)
            if not key.strip("|"):
                continue
            occurrences.setdefault(key, []).append((index, row["date"], aspect))
    windows: list[dict[str, Any]] = []
    for key, values in occurrences.items():
        current: list[tuple[int, str, dict[str, Any]]] = []
        groups: list[list[tuple[int, str, dict[str, Any]]]] = []
        for value in values:
            if current and value[0] != current[-1][0] + 1:
                groups.append(current)
                current = []
            current.append(value)
        if current:
            groups.append(current)
        for group in groups:
            peak = min(group, key=lambda value: float(value[2]["容许度"]) if value[2].get("容许度") is not None else float('inf'))
            first_aspect = group[0][2]
            windows.append(
                {
                    "起点": first_aspect.get("起点"),
                    "相位": first_aspect.get("相位"),
                    "终点": first_aspect.get("终点"),
                    "开始日期": group[0][1],
                    "结束日期": group[-1][1],
                    "最小容许度": peak[2].get("容许度"),
                    "最紧密日期": peak[1],
                    "样本数": len(group),
                    "扫描方式": scan_mode,
                }
            )
    return sorted(windows, key=lambda item: float(item["最小容许度"]) if item.get("最小容许度") is not None else float('inf'))


def _compress_astrology_series(rows: list[dict[str, Any]], forecast: dict[str, Any]) -> dict[str, Any]:
    first = rows[0]["summary"] if rows else {}
    return {
        "目标区间": {
            "开始": forecast.get("start_date"),
            "结束": forecast.get("end_date"),
            "扫描方式": forecast.get("scan_mode"),
            "样本数": len(rows),
        },
        "基础坐标": first.get("基础坐标", {}),
        "命盘锚点": first.get("命盘锚点", {}),
        "本命主星": first.get("本命主星", []),
        "附加点与交点": first.get("附加点与交点", []),
        "宫位宫头": first.get("宫位宫头", []),
        "本命完整相位": first.get("完整相位矩阵", {}).get("本命", []),
        "流运行运相位窗口": _compress_aspect_windows(rows, str(forecast.get("scan_mode") or "")),
        "逐日主要触发": [
            {"日期": row["date"], "触发": row.get("summary", {}).get("当前流运触发", [])}
            for row in rows
        ],
        "完整相位矩阵字段存在": all(
            bool(row.get("summary", {}).get("完整相位矩阵字段存在")) for row in rows
        ),
    }


def _astrology_baseline_conflicts(baseline: dict[str, Any] | None, computed: dict[str, Any]) -> list[str]:
    if not baseline:
        return []
    baseline_summary = baseline.get("summary", {}) if isinstance(baseline, dict) else {}
    placements = baseline_summary.get("placements", []) if isinstance(baseline_summary, dict) else []
    factors = computed.get("本命主星", []) if isinstance(computed, dict) else []
    anchors = computed.get("命盘锚点", {}) if isinstance(computed, dict) else {}
    computed_by_name: dict[str, dict[str, Any]] = {
        str(item.get("因素") or ""): item for item in factors if isinstance(item, dict) and item.get("因素")
    }
    if isinstance(anchors, dict) and isinstance(anchors.get("上升"), dict):
        computed_by_name["上升"] = anchors["上升"]
    conflicts: list[str] = []
    for placement in placements if isinstance(placements, list) else []:
        text = str(placement or "")
        factor = next((name for name in _ASTRO_FACTORS if name in text), "")
        if not factor or factor not in computed_by_name:
            continue
        sign_match = re.search(r"(白羊|金牛|双子|巨蟹|狮子|处女|天秤|天蝎|射手|摩羯|水瓶|双鱼)(?:座)?", text)
        house_match = re.search(r"第?(\d{1,2})宫", text)
        computed_factor = computed_by_name[factor]
        computed_sign = str(computed_factor.get("星座") or "")
        computed_house = str(computed_factor.get("宫位") or "")
        mismatch = bool(sign_match and computed_sign and sign_match.group(1) not in computed_sign)
        mismatch = mismatch or bool(house_match and computed_house and house_match.group(1) not in computed_house)
        if mismatch:
            conflicts.append(factor)
    return list(dict.fromkeys(conflicts))


def _coverage_for_qimen(summary: dict[str, Any] | None) -> dict[str, Any]:
    summary = summary if isinstance(summary, dict) else {}
    palaces = summary.get("九宫盘", []) if isinstance(summary.get("九宫盘"), list) else []
    missing: list[str] = []
    if len(palaces) != 9:
        missing.append("九宫盘(9宫)")
    if palaces and any("宫位状态" not in item for item in palaces if isinstance(item, dict)):
        missing.append("宫位状态")
    for field in ("空亡信息", "驿马"):
        if not summary.get(field):
            missing.append(field)
    anchors = summary.get("关键落宫", {}) if isinstance(summary.get("关键落宫"), dict) else {}
    if not anchors.get("天盘乙奇宫") and not anchors.get("地盘乙奇宫"):
        missing.append("乙奇落宫")
    return {"complete": not missing, "missing_fields": missing, "palace_count": len(palaces)}


def _coverage_for_ziwei(rows: list[dict[str, Any]], expected_count: int) -> dict[str, Any]:
    missing: list[str] = []
    if not rows or expected_count <= 0 or len(rows) != expected_count:
        missing.append("全部目标日期快照")
    for row in rows:
        layers = row.get("summary", {}).get("运限叠宫", [])
        names = {str(item.get("层次") or "") for item in layers if isinstance(item, dict)}
        for required in ("大限", "流年", "流月", "流日"):
            if required not in names:
                missing.append(required)
        if any(
            len(item.get("十二宫重排", [])) != 12
            for item in layers
            if isinstance(item, dict) and str(item.get("层次") or "") in {"流年", "流月", "流日"}
        ):
            missing.append("十二宫重排")
        if any(
            item.get("宫位对应已核对") is not True or len(item.get("十二宫对应", [])) != 12
            for item in layers
            if isinstance(item, dict) and str(item.get("层次") or "") in {"大限", "流年", "流月", "流日"}
        ):
            missing.append("本命与运限宫位对应")
    return {"complete": not missing, "missing_fields": list(dict.fromkeys(missing)), "sample_count": len(rows)}


def _coverage_for_astrology(
    rows: list[dict[str, Any]],
    expected_count: int,
    baseline_conflicts: list[str],
) -> dict[str, Any]:
    missing: list[str] = []
    if len(rows) != expected_count:
        missing.append("全部目标日期快照")
    for row in rows:
        summary = row.get("summary", {})
        basic = summary.get("基础坐标", {}) if isinstance(summary, dict) else {}
        if str(basic.get("计算模式") or "") != "精准盘":
            missing.append("精确经纬度")
        if not summary.get("命盘锚点"):
            missing.append("命盘锚点度数")
        if not summary.get("宫位宫头"):
            missing.append("宫位宫头")
        if not summary.get("完整相位矩阵字段存在"):
            missing.append("完整相位矩阵")
    if baseline_conflicts:
        missing.append("已确认本命盘一致性")
    return {
        "complete": not missing,
        "missing_fields": list(dict.fromkeys(missing)),
        "sample_count": len(rows),
        "baseline_conflicts": baseline_conflicts,
    }


def _safe_arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "qimen":
        return {
            key: arguments.get(key)
            for key in ("year", "month", "day", "hour", "minute", "timezone", "panType", "juMethod", "zhiFuJiGong", "detailLevel")
        }
    if name == "ziwei_horoscope":
        return {
            "targetDate": arguments.get("targetDate"),
            "detailLevel": arguments.get("detailLevel"),
            "birth_time_source": "confirmed_true_solar_time_or_civil_fallback",
            "longitude_present": "longitude" in arguments,
        }
    if name == "astrology":
        return {
            "transitDateTime": arguments.get("transitDateTime"),
            "detailLevel": arguments.get("detailLevel"),
            "birth_time_source": "gregorian_birth_civil_time",
            "coordinates_present": "latitude" in arguments and "longitude" in arguments,
        }
    return dict(arguments)


def build_divination_snapshot(
    question: str,
    profile: dict[str, Any] | None = None,
    *,
    moment: datetime | None = None,
    timezone_name: str = "Asia/Shanghai",
    timeout: int = 90,
    _auto_repair_allowed: bool = True,
) -> dict[str, Any]:
    temporal_scope = extract_temporal_scope(question, now=moment, timezone_name=timezone_name)
    tz = ZoneInfo(timezone_name)
    query_time = datetime.fromisoformat(str(temporal_scope["query_time"])).astimezone(tz)
    cast_time = datetime.fromisoformat(str(temporal_scope["qimen"]["iso"])).astimezone(tz)
    lunar = _lunar_parts(cast_time)
    tools = _selected_tools(question)
    if not tools:
        tools = ["qimen", "daliuren"]

    base_question = current_user_question(question)
    profile_data = profile or {}
    profile_parts = _profile_birth_parts(profile_data)
    forecast = temporal_scope.get("forecast", {})
    sample_dates = list(forecast.get("sample_dates", []))
    results: dict[str, Any] = {}
    warnings: list[str] = list(temporal_scope.get("warnings", []))
    coverage: dict[str, Any] = {}
    engine_versions: dict[str, str] = {}

    qimen_args = {
        "year": cast_time.year,
        "month": cast_time.month,
        "day": cast_time.day,
        "hour": cast_time.hour,
        "minute": cast_time.minute,
        "timezone": timezone_name,
        "question": base_question,
        "panType": "zhuan",
        "juMethod": "chaibu",
        "zhiFuJiGong": "ji_liuyi",
        "detailLevel": "full",
    }
    daliuren_args = {
        "date": cast_time.strftime("%Y-%m-%d"),
        "hour": cast_time.hour,
        "minute": cast_time.minute,
        "timezone": timezone_name,
        "question": base_question,
        "detailLevel": "default",
    }
    if profile_parts.get("birthYear"):
        daliuren_args["birthYear"] = profile_parts["birthYear"]
        daliuren_args["gender"] = profile_parts.get("gender", "male")
    meihua_args = {
        "question": base_question,
        "date": cast_time.isoformat(timespec="seconds"),
        "method": "time",
        "detailLevel": "default",
    }
    xiaoliuren_args = None
    if "error" not in lunar:
        xiaoliuren_args = {
            "lunarMonth": lunar["lunarMonth"],
            "lunarDay": lunar["lunarDay"],
            "hour": _shichen_index(cast_time.hour),
            "question": base_question,
            "detailLevel": "default",
        }

    static_args = {
        "qimen": qimen_args,
        "daliuren": daliuren_args,
        "meihua": meihua_args,
        "xiaoliuren": xiaoliuren_args,
    }
    ziwei_rows: list[dict[str, Any]] = []
    astrology_rows: list[dict[str, Any]] = []
    ziwei_errors: list[dict[str, str]] = []
    astrology_errors: list[dict[str, str]] = []
    confirmed_ziwei = cached_ziwei_check(profile_data, "紫微本命基准")
    confirmed_astrology = cached_astrology_tool_result(profile_data, "西占本命基准")

    if "ziwei_horoscope" in tools and not profile_parts.get("birthYear"):
        results["ziwei_horoscope"] = {
            "ok": False,
            "tool": "ziwei_horoscope",
            "error": "缺少可解析的民用出生日期时间，无法生成紫微动态运限。",
        }
        warnings.append("紫微动态运限缺少出生日期时间，已阻止不完整排盘。")
    if "astrology" in tools and not profile_parts.get("birthYear"):
        results["astrology"] = {
            "ok": False,
            "tool": "astrology",
            "error": "缺少可解析的民用出生日期时间，无法生成西占本命与行运。",
        }
        warnings.append("西占缺少民用出生日期时间，已阻止不完整排盘。")
    elif "astrology" in tools and not {"latitude", "longitude"}.issubset(profile_parts):
        results["astrology"] = {
            "ok": False,
            "tool": "astrology",
            "error": "出生地缺少经纬度，拒绝使用0°经纬度近似盘生成宫位和应期。",
            "confirmed_natal_baseline": confirmed_astrology,
        }
        warnings.append("西占缺少出生地经纬度，未生成近似宫位盘。")

    callable_tools = [
        name
        for name in tools
        if name not in results and (name not in static_args or static_args.get(name) is not None)
    ]
    try:
        if callable_tools:
            runtime = resolve_chart_runtime()
            engine_versions = dict(runtime.engine_versions)
            with StdioMcpClient(runtime.command, runtime.args, timeout=timeout) as client:
                for name in callable_tools:
                    if name == "ziwei_horoscope":
                        # One natal chart and one batch of palace-stem queries per
                        # request, on the same MCP process as the daily scan.
                        natal_args: dict[str, Any] = {
                            "gender": profile_parts.get("gender", "male"),
                            "birthYear": profile_parts["traditionalBirthYear"],
                            "birthMonth": profile_parts["traditionalBirthMonth"],
                            "birthDay": profile_parts["traditionalBirthDay"],
                            "birthHour": profile_parts["traditionalBirthHour"],
                            "birthMinute": profile_parts.get("traditionalBirthMinute", 0),
                            "calendarType": "solar", "detailLevel": "full",
                        }
                        # A confirmed true-solar clock has already been corrected.
                        # Only ask the engine to correct a civil-time fallback.
                        if "longitude" in profile_parts and not profile_parts.get("traditionalTimeConfirmed"):
                            natal_args["longitude"] = profile_parts["longitude"]
                        tools.append("ziwei")
                        natal, natal_error = _call_tool_raw(client, "ziwei", natal_args)
                        if not natal_error:
                            try:
                                normalized_natal(natal)
                            except ValueError as exc:
                                natal_error = str(exc)
                        if natal_error:
                            natal = None
                        results["ziwei"] = {
                            "ok": not bool(natal_error), "tool": "ziwei",
                            "summary": natal or {}, "error": _sanitize_tool_error(natal_error) if natal_error else "",
                        }
                        flights, flight_error = None, "本命盘不可用，未调用飞星"
                        if natal:
                            tools.append("ziwei_flying_star")
                            flights, flight_error = _call_tool_raw(client, "ziwei_flying_star", {
                                **natal_args, "queries": ziwei_flying_queries(base_question),
                            })
                        analysis = build_ziwei_views(base_question, natal, flights,
                                                     flight_error=_sanitize_tool_error(flight_error) if flight_error else "")
                        if natal_error:
                            analysis["warnings"].append("紫微本命本轮失败：" + _sanitize_tool_error(natal_error))
                        results["ziwei_analysis"] = {
                            "ok": analysis["status"] != "unavailable",
                            "tool": "single_level_relative_palaces", "summary": analysis,
                        }
                        if natal:
                            results["ziwei_flying_star"] = {
                                "ok": analysis["status"] == "ready", "tool": "ziwei_flying_star",
                                "error": "；".join(analysis["warnings"]),
                            }
                        warnings.extend(analysis["warnings"])
                        for target_date in sample_dates:
                            arguments = {**natal_args, "targetDate": target_date}
                            data, error = _call_tool_raw(client, name, arguments)
                            if error:
                                ziwei_errors.append({"date": target_date, "error": error})
                                continue
                            if (not isinstance(data, dict) or not isinstance(data.get("运限叠宫"), list)
                                    or not any(isinstance(layer, dict) for layer in data["运限叠宫"])):
                                ziwei_errors.append({"date": target_date, "error": "ERR_ZIWEI_EMPTY_HOROSCOPE: 运限工具返回空盘或无效内容。"})
                                continue
                            fixed = repair_horoscope_palaces(data, natal)
                            row = {"date": target_date, "summary": _compact_tool_result(name, fixed)}
                            day_coverage = _coverage_for_ziwei([row], 1)
                            if not day_coverage["complete"]:
                                ziwei_errors.append({"date": target_date, "error": "ERR_ZIWEI_INCOMPLETE_HOROSCOPE: " + "、".join(day_coverage["missing_fields"])})
                            ziwei_rows.append(row)
                        results[name] = {
                            "ok": not ziwei_errors and len(ziwei_rows) == len(sample_dates),
                            "tool": name,
                            "arguments": {
                                "target_start": forecast.get("start_date"),
                                "target_end": forecast.get("end_date"),
                                "sample_count": len(sample_dates),
                                "detailLevel": "full",
                                "birth_time_source": "confirmed_true_solar_time_or_civil_fallback",
                            },
                            "summary": _compress_ziwei_series(ziwei_rows, forecast) if ziwei_rows else {},
                            "sample_errors": ziwei_errors,
                            "confirmed_natal_baseline": confirmed_ziwei,
                        }
                        continue
                    if name == "astrology":
                        for target_date in sample_dates:
                            transit_time = (
                                query_time.replace(tzinfo=None).isoformat(timespec="seconds")
                                if not forecast.get("explicit") and target_date == query_time.date().isoformat()
                                else f"{target_date}T12:00:00"
                            )
                            arguments = {
                                "birthYear": profile_parts["birthYear"],
                                "birthMonth": profile_parts["birthMonth"],
                                "birthDay": profile_parts["birthDay"],
                                "birthHour": profile_parts["birthHour"],
                                "birthMinute": profile_parts.get("birthMinute", 0),
                                "birthPlace": profile_parts.get("birthPlace", ""),
                                "latitude": profile_parts["latitude"],
                                "longitude": profile_parts["longitude"],
                                "transitDateTime": transit_time,
                                "houseSystem": "placidus",
                                "detailLevel": "full",
                            }
                            data, error = _call_tool_raw(client, name, arguments)
                            if error:
                                astrology_errors.append({"date": target_date, "error": error})
                                continue
                            astrology_rows.append({"date": target_date, "summary": _compact_tool_result(name, data)})
                        compressed = _compress_astrology_series(astrology_rows, forecast) if astrology_rows else {}
                        baseline_conflicts = _astrology_baseline_conflicts(confirmed_astrology, compressed)
                        if baseline_conflicts:
                            warnings.append(
                                "已确认西占本命基准与精确重排盘存在星座/宫位冲突："
                                + "、".join(baseline_conflicts)
                                + "；精确应期已降级，需先确认本命盘。"
                            )
                        results[name] = {
                            "ok": not astrology_errors and len(astrology_rows) == len(sample_dates),
                            "tool": name,
                            "arguments": {
                                "target_start": forecast.get("start_date"),
                                "target_end": forecast.get("end_date"),
                                "sample_count": len(sample_dates),
                                "detailLevel": "full",
                                "birth_time_source": "gregorian_birth_civil_time",
                                "coordinates_present": True,
                            },
                            "summary": compressed,
                            "sample_errors": astrology_errors,
                            "confirmed_natal_baseline": confirmed_astrology,
                            "baseline_conflicts": baseline_conflicts,
                        }
                        from .astrology_reasoning import build_astrology_reasoning
                        analysis_profile = {**profile_data,
                            'gregorian_birth': f"{profile_parts['birthYear']:04d}-{profile_parts['birthMonth']:02d}-{profile_parts['birthDay']:02d} {profile_parts['birthHour']:02d}:{profile_parts['birthMinute']:02d}",
                            'birth_timezone': profile_parts.get('birthTimezone') or compressed.get('基础坐标', {}).get('本命时区', ''),
                        }
                        natal = astrology_rows[0]['summary'] if astrology_rows else {}
                        analysis = build_astrology_reasoning(base_question, natal, astrology_rows, temporal_scope, analysis_profile)
                        methods = []
                        if any(word in base_question.lower() for word in ('次限', 'secondary progression')):
                            methods.append('secondary_progression')
                        if any(word in base_question.lower() for word in ('太阳返照', '日返', 'solar return')):
                            methods.append('solar_return')
                        if methods and astrology_rows:
                            tools.append('astrology_advanced')
                            advanced_args = {**arguments, 'targetDate': forecast['start_date'], 'methods': methods}
                            if all(key in profile_data for key in ('return_latitude','return_longitude')):
                                advanced_args.update(returnLatitude=profile_data['return_latitude'], returnLongitude=profile_data['return_longitude'])
                            advanced, advanced_error = _call_tool_raw(client, 'astrology_advanced', advanced_args)
                            success = isinstance(advanced, dict) and all(advanced.get(m, {}).get('status') == 'ready' for m in methods)
                            results['astrology_advanced'] = {'ok': success, 'tool':'astrology_advanced',
                                'summary': advanced if success else {},
                                'error': _sanitize_tool_error(advanced_error or 'ERR_ASTROLOGY_ADVANCED_EMPTY') if not success else ''}
                            for method in methods:
                                key = 'secondary_progressions' if method == 'secondary_progression' else method
                                if success:
                                    analysis['advanced'][key] = {'status':'ready','tool':'astrology_advanced','computed_from_transit_rows':False}
                                    prefix = '次限需主层' if method == 'secondary_progression' else '太阳返照需主层'
                                    analysis['warnings'] = [w for w in analysis['warnings'] if not w.startswith(prefix)]
                                else:
                                    analysis['advanced'][key]['error'] = results['astrology_advanced']['error']
                            if not success:
                                warnings.append('西占进阶计算本轮失败：' + results['astrology_advanced']['error'])
                            elif all(analysis[part]['status'] == 'ok' for part in ('rulership','profections','transit_phase')):
                                analysis['status'] = 'ok'
                        if baseline_conflicts:
                            analysis['warnings'].append('本次重排与用户确认本命基准有冲突，不得融合两盘作定论。')
                            analysis['status'] = 'partial'
                        results['astrology_analysis'] = {'ok': analysis['status'] in {'ok','partial'},
                            'tool':'western_structured_reading', 'summary':analysis}
                        continue

                    arguments = static_args.get(name)
                    if not isinstance(arguments, dict):
                        results[name] = {"ok": False, "tool": name, "error": "缺少必要参数。"}
                        continue
                    data, error = _call_tool_raw(client, name, arguments)
                    if error:
                        results[name] = {
                            "ok": False,
                            "tool": name,
                            "arguments": _safe_arguments(name, arguments),
                            "error": error,
                        }
                    else:
                        results[name] = {
                            "ok": True,
                            "tool": name,
                            "arguments": _safe_arguments(name, arguments),
                            "summary": _compact_tool_result(name, data),
                        }
    except Exception as exc:
        if isinstance(exc, ChartRuntimeError):
            engine_versions = dict(exc.engine_versions)
        warnings.append(f"{TAIBU_MCP_PACKAGE} 启动或调用失败：{exc}")
        for name in callable_tools:
            results.setdefault(name, {"ok": False, "tool": name, "error": str(exc)})

    if "qimen" in tools:
        coverage["qimen"] = _coverage_for_qimen((results.get("qimen") or {}).get("summary"))
    if "ziwei_horoscope" in tools:
        coverage["ziwei_horoscope"] = _coverage_for_ziwei(ziwei_rows, len(sample_dates))
        if "ziwei_analysis" not in results:
            unavailable = build_ziwei_views(base_question, None)
            unavailable["warnings"].append("紫微双视角本轮不可用：本命工具未完成。")
            results["ziwei_analysis"] = {"ok": False, "tool": "single_level_relative_palaces", "summary": unavailable}
            warnings.extend(unavailable["warnings"])
        analysis = results["ziwei_analysis"]["summary"]
        coverage["ziwei_analysis"] = {
            "complete": analysis["status"] == "ready",
            "mapping_complete": analysis["status"] != "unavailable",
            "flying_complete": analysis["status"] == "ready",
            "missing_fields": list(analysis["warnings"]),
        }
    if "astrology" in tools:
        coverage["astrology"] = _coverage_for_astrology(
            astrology_rows,
            len(sample_dates),
            list((results.get("astrology") or {}).get("baseline_conflicts", [])),
        )
        if 'astrology_analysis' not in results:
            from .astrology_reasoning import build_astrology_reasoning
            results['astrology_analysis'] = {'ok':False, 'tool':'western_structured_reading',
                'summary':build_astrology_reasoning(base_question, {}, [], temporal_scope, profile_data)}
        coverage['astrology_analysis'] = results['astrology_analysis']['summary']['coverage']
    precise_timing_supported = bool(
        forecast.get("precise_day_eligible")
        and coverage.get("ziwei_horoscope", {}).get("complete")
        and coverage.get("astrology", {}).get("complete")
    )
    coverage["timing"] = {
        "precise_window_supported": precise_timing_supported,
        "rule": "精确日期必须有逐日紫微动态运限、逐日西占行运、精确经纬度和一致的本命基准。",
    }
    snapshot = {
        "ok": bool(results) and all(bool(item.get("ok")) for item in results.values() if isinstance(item, dict)),
        "source": "taibu-mcp",
        "engine_versions": engine_versions,
        "timezone": timezone_name,
        "question": base_question,
        "temporal_scope": temporal_scope,
        "divination_time": {
            "iso": cast_time.isoformat(timespec="seconds"),
            "date": cast_time.strftime("%Y-%m-%d"),
            "year": cast_time.year,
            "month": cast_time.month,
            "day": cast_time.day,
            "hour": cast_time.hour,
            "minute": cast_time.minute,
            "lunar": lunar,
        },
        "tools_requested": tools,
        "tools": results,
        "coverage": coverage,
        "auto_repair_attempted": False,
        "auto_repair_succeeded": False,
        "warnings": list(dict.fromkeys(warnings)),
        "disclosure": (
            "奇门按起局时刻生成；紫微运限和西占行运按目标日期生成。"
            "计算事实与象意解释分层，职业、外貌、关系身份及事件必然性不能由盘面字段直接确认。"
        ),
    }
    snapshot = mark_dynamic_repair(
        base_question,
        snapshot,
        stage="preflight",
        attempted=False,
        moment=query_time,
    )
    dynamic_status = snapshot.get("coverage", {}).get("dynamic", {})
    if (
        forecast.get("explicit")
        and dynamic_status.get("required")
        and not dynamic_status.get("complete")
        and _has_timing_intent(question)
    ):
        snapshot["warnings"] = list(
            dict.fromkeys(
                [
                    *(snapshot.get("warnings") or []),
                    "动态证据完整性未通过，不得输出窄日期窗口或把某日断为必然事件。",
                ]
            )
        )
    needs_auto_repair = bool(
        _auto_repair_allowed
        and dynamic_status.get("required")
        and not dynamic_status.get("complete")
    )
    if not needs_auto_repair:
        return snapshot

    repaired = build_divination_snapshot(
        base_question,
        profile_data,
        moment=query_time,
        timezone_name=timezone_name,
        timeout=timeout,
        _auto_repair_allowed=False,
    )
    repaired = mark_dynamic_repair(
        base_question,
        repaired,
        stage="preflight",
        attempted=True,
        moment=query_time,
    )
    repair_succeeded = bool(repaired.get("dynamic_repair", {}).get("coverage_complete"))
    repair_warning = (
        "首次动态证据覆盖不完整，系统已自动重试一次，重试后覆盖完整。"
        if repair_succeeded
        else "首次动态证据覆盖不完整，系统已自动重试一次；重试后工具仍失败，动态覆盖仍不完整。"
    )
    repaired["warnings"] = list(dict.fromkeys([*(repaired.get("warnings") or []), repair_warning]))
    return repaired


def format_snapshot_for_prompt(snapshot: dict[str, Any] | None) -> str:
    if not snapshot:
        return "无"
    from .ziwei_reading import build_ziwei_reading_guidance
    from .astrology_reasoning import astrology_reasoning_guidance
    slim = {
        "ok": snapshot.get("ok"),
        "source": snapshot.get("source"),
        "engine_versions": {
            str(key): _sanitize_tool_error(value, limit=120)
            for key, value in (snapshot.get("engine_versions", {}) or {}).items()
        },
        "timezone": snapshot.get("timezone"),
        "temporal_scope": snapshot.get("temporal_scope", {}),
        "divination_time": snapshot.get("divination_time"),
        "tools_requested": snapshot.get("tools_requested", []),
        "tools": {
            name: {
                "ok": item.get("ok"),
                "summary": item.get("summary"),
                "confirmed_natal_baseline": item.get("confirmed_natal_baseline"),
                "baseline_conflicts": item.get("baseline_conflicts", []),
                "sample_errors": _safe_prompt_sample_errors(item),
                "error": _sanitize_tool_error(item.get("error")) if item.get("error") else "",
            }
            for name, item in (snapshot.get("tools", {}) or {}).items()
            if isinstance(item, dict)
        },
        "coverage": snapshot.get("coverage", {}),
        "dynamic_repair": snapshot.get("dynamic_repair", {}),
        "auto_repair_attempted": bool(snapshot.get("auto_repair_attempted")),
        "auto_repair_succeeded": bool(snapshot.get("auto_repair_succeeded")),
        "warnings": [_sanitize_tool_error(item, limit=240) for item in (snapshot.get("warnings") or [])[:12]],
        "disclosure": snapshot.get("disclosure", ""),
        "ziwei_reading_guidance": build_ziwei_reading_guidance(snapshot),
        "astrology_reading_guidance": astrology_reasoning_guidance(snapshot['tools']['astrology_analysis'].get('summary'))
            if 'astrology_analysis' in (snapshot.get('tools') or {}) else '',
        "answer_gate": (
            "coverage.timing.precise_window_supported=false 时，禁止输出窄日期窗口；"
            "即使为 true，也只能表达为条件性窗口，不能确认具体职业、外貌或未来配偶身份。"
        ),
    }
    return json.dumps(slim, ensure_ascii=False)
