from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta
import re
from typing import Any
from zoneinfo import ZoneInfo


_CN_DIGITS = {
    "〇": 0,
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_NUMBER_TOKEN = r"(?:\d{1,2}|[〇零一二两三四五六七八九十]{1,3})"
_RANGE_SEP = r"(?:至|到|—|–|~|～)"
_CURRENT_USER_QUESTION_MARKER = "[Current user question]"


def current_user_question(value: str) -> str:
    text = str(value or "").strip()
    if _CURRENT_USER_QUESTION_MARKER in text:
        return text.rsplit(_CURRENT_USER_QUESTION_MARKER, 1)[1].strip()
    return text


def _number(value: str) -> int:
    text = str(value or "").strip()
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if "十" in text:
        left, right = text.split("十", 1)
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(text) == 1 and text in _CN_DIGITS:
        return _CN_DIGITS[text]
    raise ValueError(f"unsupported Chinese number: {value}")


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(int(year), int(month), int(day))
    except (TypeError, ValueError):
        return None


def _nearest_year(text: str, default_year: int) -> tuple[int, bool]:
    match = re.search(r"(?<!\d)((?:19|20|21)\d{2})(?!\d)", text)
    if match:
        return int(match.group(1)), False
    return default_year, True


def _date_range_from_question(text: str, today: date) -> tuple[date, date, str, bool] | None:
    iso_range = re.search(
        rf"(?P<y1>\d{{4}})[-/\.](?P<m1>\d{{1,2}})[-/\.](?P<d1>\d{{1,2}})\s*{_RANGE_SEP}\s*"
        rf"(?:(?P<y2>\d{{4}})[-/\.])?(?:(?P<m2>\d{{1,2}})[-/\.])?(?P<d2>\d{{1,2}})",
        text,
    )
    if iso_range:
        parts = iso_range.groupdict()
        start = _safe_date(int(parts["y1"]), int(parts["m1"]), int(parts["d1"]))
        end = _safe_date(
            int(parts["y2"] or parts["y1"]),
            int(parts["m2"] or parts["m1"]),
            int(parts["d2"]),
        )
        if start and end and end >= start:
            return start, end, "date_range", False

    cn_range = re.search(
        rf"(?:(?P<y1>\d{{4}})\s*年\s*)?(?P<m1>{_NUMBER_TOKEN})\s*月\s*"
        rf"(?P<d1>{_NUMBER_TOKEN})\s*(?:日|号)?\s*{_RANGE_SEP}\s*"
        rf"(?:(?P<y2>\d{{4}})\s*年\s*)?(?:(?P<m2>{_NUMBER_TOKEN})\s*月\s*)?"
        rf"(?P<d2>{_NUMBER_TOKEN})\s*(?:日|号)?",
        text,
    )
    if cn_range:
        parts = cn_range.groupdict()
        inferred_year, year_inferred = _nearest_year(text, today.year)
        year1 = int(parts["y1"] or inferred_year)
        year2 = int(parts["y2"] or year1)
        month1 = _number(parts["m1"])
        month2 = _number(parts["m2"]) if parts["m2"] else month1
        start = _safe_date(year1, month1, _number(parts["d1"]))
        end = _safe_date(year2, month2, _number(parts["d2"]))
        if start and end and end >= start:
            return start, end, "date_range", bool(year_inferred and not parts["y1"])

    full_date = re.search(
        rf"(?P<year>\d{{4}})\s*年\s*(?P<month>{_NUMBER_TOKEN})\s*月\s*"
        rf"(?P<day>{_NUMBER_TOKEN})\s*(?:日|号)?",
        text,
    )
    if full_date:
        value = _safe_date(
            int(full_date.group("year")),
            _number(full_date.group("month")),
            _number(full_date.group("day")),
        )
        if value:
            return value, value, "single_date", False

    iso_date = re.search(r"(?<!\d)(?P<year>\d{4})[-/\.](?P<month>\d{1,2})[-/\.](?P<day>\d{1,2})(?!\d)", text)
    if iso_date:
        value = _safe_date(
            int(iso_date.group("year")),
            int(iso_date.group("month")),
            int(iso_date.group("day")),
        )
        if value:
            return value, value, "single_date", False

    year_month = re.search(
        rf"(?:(?P<year>\d{{4}})\s*年\s*)?(?P<month>{_NUMBER_TOKEN})\s*月(?!\s*{_NUMBER_TOKEN}\s*(?:日|号))",
        text,
    )
    if year_month:
        inferred_year, year_inferred = _nearest_year(text, today.year)
        year = int(year_month.group("year") or inferred_year)
        month = _number(year_month.group("month"))
        start = _safe_date(year, month, 1)
        if start and 1 <= month <= 12:
            end = date(year, month, monthrange(year, month)[1])
            return start, end, "month", bool(year_inferred and not year_month.group("year"))

    if "下个月" in text or "下月" in text:
        year = today.year + (1 if today.month == 12 else 0)
        month = 1 if today.month == 12 else today.month + 1
        return date(year, month, 1), date(year, month, monthrange(year, month)[1]), "month", False
    if "这个月" in text or "本月" in text:
        return (
            date(today.year, today.month, 1),
            date(today.year, today.month, monthrange(today.year, today.month)[1]),
            "month",
            False,
        )

    explicit_year = re.search(r"(?<!\d)((?:19|20|21)\d{2})\s*年", text)
    if explicit_year:
        year = int(explicit_year.group(1))
        return date(year, 1, 1), date(year, 12, 31), "year", False
    if "明年" in text:
        year = today.year + 1
        return date(year, 1, 1), date(year, 12, 31), "year", False

    return None


def _explicit_qimen_datetime(text: str, tz: ZoneInfo) -> datetime | None:
    if not any(marker in text for marker in ("起局", "排奇门", "奇门起局", "按时起局")):
        return None
    patterns = (
        rf"(?P<year>\d{{4}})\s*年\s*(?P<month>{_NUMBER_TOKEN})\s*月\s*"
        rf"(?P<day>{_NUMBER_TOKEN})\s*(?:日|号)?\s*(?P<hour>\d{{1,2}})\s*(?:时|点|[:：])\s*(?P<minute>\d{{1,2}})?",
        r"(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})[ T]"
        r"(?P<hour>\d{1,2})(?::(?P<minute>\d{1,2}))?",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        parts = match.groupdict()
        try:
            return datetime(
                int(parts["year"]),
                _number(parts["month"]),
                _number(parts["day"]),
                int(parts["hour"]),
                int(parts.get("minute") or 0),
                tzinfo=tz,
            )
        except (TypeError, ValueError):
            return None
    return None


def _sample_dates(start: date, end: date) -> tuple[list[date], str]:
    days = (end - start).days + 1
    if days <= 45:
        return [start + timedelta(days=index) for index in range(days)], "daily"
    values = [start + timedelta(days=index) for index in range(0, days, 7)]
    if values[-1] != end:
        values.append(end)
    return values, "weekly"


def extract_temporal_scope(
    question: str,
    *,
    now: datetime | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> dict[str, Any]:
    tz = ZoneInfo(timezone_name)
    query_time = now.astimezone(tz) if now and now.tzinfo else (now.replace(tzinfo=tz) if now else datetime.now(tz))
    text = current_user_question(question)
    found = _date_range_from_question(text, query_time.date())
    if found:
        start, end, kind, year_inferred = found
        explicit = True
    else:
        start = end = query_time.date()
        kind = "current"
        year_inferred = False
        explicit = False
    samples, scan_mode = _sample_dates(start, end)
    cast_time = _explicit_qimen_datetime(text, tz)
    warnings: list[str] = []
    if year_inferred:
        warnings.append(f"目标年份未明示，暂按 {start.year} 年处理。")
    if scan_mode != "daily":
        warnings.append("目标区间超过45天，按周采样；该证据不支持精确到日的窗口。")
    return {
        "timezone": timezone_name,
        "query_time": query_time.isoformat(timespec="seconds"),
        "forecast": {
            "explicit": explicit,
            "kind": kind,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "day_count": (end - start).days + 1,
            "scan_mode": scan_mode,
            "sample_dates": [item.isoformat() for item in samples],
            "sample_count": len(samples),
            "year_inferred": year_inferred,
            "precise_day_eligible": bool(explicit and scan_mode == "daily"),
        },
        "qimen": {
            "source": "explicit_cast_time" if cast_time else "query_time",
            "iso": (cast_time or query_time).isoformat(timespec="seconds"),
        },
        "warnings": warnings,
    }
