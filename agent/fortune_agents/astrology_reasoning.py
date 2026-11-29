"""Pure, offline reasoning over compact astrology evidence.

No ephemeris, model, clock or network calls. The original tropical Placidus
positions remain authoritative; whole-sign profections are a separate view.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
import math
import re


_SIGNS = ("白羊座", "金牛座", "双子座", "巨蟹座", "狮子座", "处女座",
          "天秤座", "天蝎座", "射手座", "摩羯座", "水瓶座", "双鱼座")
_RULERS = ("火星", "金星", "水星", "月亮", "太阳", "水星",
           "金星", "火星", "木星", "土星", "土星", "木星")
_TRADITIONAL = frozenset(_RULERS)
_PLANETS = _TRADITIONAL | {"天王星", "海王星", "冥王星"}


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _longitude(value):
    if isinstance(value, (int, float)):
        number = _number(value)
        return number if number is not None and 0 <= number < 360 else None
    if not isinstance(value, str):
        return None
    parts = value.strip().split("/")
    if len(parts) > 2:
        return None
    numbers = []
    for index, part in enumerate(parts):
        match = re.fullmatch(r"\s*(\d{1,3})°(\d{1,2}(?:\.\d+)?)\s*[′']?\s*", part)
        if not match:
            return None
        degrees, minutes = map(float, match.groups())
        if minutes >= 60 or degrees >= (360 if index == 0 else 30):
            return None
        numbers.append(degrees + minutes / 60)
    if len(numbers) == 2 and not math.isclose(numbers[0] % 30, numbers[1], abs_tol=0.02):
        return None
    return numbers[0]


def _position(item, sign_key="星座", longitude_key="黄经"):
    item = _dict(item)
    sign = item.get(sign_key)
    longitude = _longitude(item.get(longitude_key))
    if sign not in _SIGNS or longitude is None:
        return None
    if _SIGNS[int(longitude // 30)] != sign:
        return None
    return {"sign": sign, "longitude": longitude}


def _house(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return value if 1 <= value <= 12 else None
    match = re.fullmatch(r"第?(\d{1,2})宫", str(value))
    return int(match[1]) if match and 1 <= int(match[1]) <= 12 else None


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _birth_date(value):
    # Retain the civil calendar date, including when a UTC offset is supplied.
    # Never substitute chart coordinates or true_solar_time for this field.
    if not isinstance(value, str):
        return None
    text = value.strip()
    match = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日(?:\s+(.*))?", text)
    if match:
        y, m, d, clock = match.groups()
        text = f"{int(y):04d}-{int(m):02d}-{int(d):02d}" + (f" {clock}" if clock else "")
    try:
        return datetime.fromisoformat(text).date()
    except (ValueError, TypeError):
        return None


def _target(temporal_scope):
    forecast = _dict(_dict(temporal_scope).get("forecast"))
    start, end = _date(forecast.get("start_date")), _date(forecast.get("end_date"))
    if start is None or end is None or end < start:
        return None, None, forecast
    return start, end, forecast


def _planet_positions(natal, warnings):
    positions = {}
    items = [item for item in _list(natal.get("本命主星")) if isinstance(item, dict)]
    # Anchor-only compact charts can still support solar/lunar chains.
    existing = {item.get("因素") for item in items}
    for name, item in _dict(natal.get("命盘锚点")).items():
        if name in _PLANETS and name not in existing:
            items.append({**_dict(item), "因素": name})
    for item in items:
        name = item.get("因素")
        if name not in _PLANETS:
            continue
        position = _position(item)
        if position is None:
            warnings.append(f"{name}本命坐标缺失或无效，不能据此推导定位星。")
            continue
        positions[name] = {**position, "natal_house": _house(item.get("宫位"))}
    return positions


def _chain(planet, positions):
    path = []
    current = planet
    while current in positions and current not in path:
        path.append(current)
        ruler = _RULERS[_SIGNS.index(positions[current]["sign"])]
        if ruler == current:
            return {"planet": planet, "path": path, "status": "terminal", "terminal": current, "cycle": []}
        current = ruler
    if current in path:
        return {"planet": planet, "path": path, "status": "cycle", "terminal": None,
                "cycle": path[path.index(current):]}
    return {"planet": planet, "path": path, "status": "needs_data", "terminal": None,
            "cycle": [], "missing_planet": current}


def _rulership(natal, positions, warnings):
    houses = []
    seen = set()
    for item in _list(natal.get("宫位宫头")):
        item = _dict(item)
        house = _house(item.get("宫位"))
        position = _position(item, "宫头星座", "宫头黄经")
        if house is None or position is None or house in seen:
            warnings.append("宫头缺失、重复或度数无效：该条不生成宫主星事实。")
            continue
        seen.add(house)
        ruler = _RULERS[_SIGNS.index(position["sign"])]
        ruler_position = positions.get(ruler, {})
        houses.append({"house": house, "cusp_sign": position["sign"], "ruler": ruler,
                       "ruler_natal_house": ruler_position.get("natal_house"),
                       "ruler_sign": ruler_position.get("sign"),
                       "dispositor_chain": _chain(ruler, positions),
                       "status": "ok" if ruler_position.get("natal_house") is not None else "needs_data"})
    chains = [_chain(name, positions) for name in positions]
    receptions = []
    for name in sorted(_TRADITIONAL & positions.keys()):
        ruler = _RULERS[_SIGNS.index(positions[name]["sign"])]
        if ruler in positions and name < ruler and _RULERS[_SIGNS.index(positions[ruler]["sign"])] == name:
            receptions.append({"planets": [name, ruler], "rule": "domicile_only", "aspect_required": False})
    complete = len(houses) == 12 and all(h["status"] == "ok" for h in houses)
    if not complete:
        warnings.append("原盘宫头或宫主星落宫资料不全；不以整宫视图补造 Placidus 宫头。")
    if any(c["status"] == "needs_data" for c in chains):
        warnings.append("部分定位星链因缺少本命行星位置而中断，不视为终点。")
    return {"status": "ok" if complete else "partial" if houses else "needs_data",
            "system": "traditional_domicile", "zodiac": "tropical",
            "natal_house_system": _dict(natal.get("基础坐标")).get("宫制") or "Placidus",
            "outer_planets_are_rulers": False, "houses": sorted(houses, key=lambda h: h["house"]),
            "dispositor_chains": chains, "mutual_receptions": receptions,
            "reception_rule": "domicile_only; no aspect required; not exaltation reception"}


def _topics(question):
    groups = {"relationship": ("婚", "恋", "伴侣", "配偶", "对象", "夫妻", "伙伴", "合作"),
              "family": ("家庭", "家人", "父母", "家宅", "住房"),
              "career": ("事业", "职业", "工作", "职场"),
              "finance": ("财务", "收入", "金钱", "财富")}
    return [name for name, words in groups.items() if any(word in question for word in words)]


def _derived(question, warnings):
    result = {"status": "not_requested", "houses": [], "max_depth": 1,
              "is_other_person_natal": False, "identifies_spouse": False}
    partner = r"(?:伴侣|配偶|对象|夫妻|丈夫|妻子|伙伴|合作方)"
    if re.search(partner + r"的[^，。？?]{1,12}的", question):
        result["status"] = "unsupported_depth"
        warnings.append("派生宫仅支持单层，不能继续转宫或确认另一人的身份。")
        return result
    # A derived house is a relation, not a substitute chart for somebody else.
    relations = [(r"事业|职业|工作", 10, "partner_career"),
                 (r"家庭|家宅|住房", 4, "partner_home"),
                 (r"财务|收入|金钱|财富", 2, "partner_finances")]
    for pattern, relative, topic in relations:
        if re.search(partner + r"(?:的)?(?:[^，。？?]{0,4})(?:" + pattern + r")", question):
            result["houses"].append({"base_house": 7, "relative_house": relative,
                                     "natal_house": (7 + relative - 2) % 12 + 1,
                                     "topic": topic, "depth": 1})
    if result["houses"]:
        result["status"] = "ok"
    return result


def _anniversary(birth, year):
    day = 28 if birth.month == 2 and birth.day == 29 and not calendar.isleap(year) else birth.day
    return date(year, birth.month, day)


def _profections(natal, profile, start, end, warnings):
    result = {"status": "needs_data", "house_system": "whole_sign", "periods": [],
              "birth_date_source": "profile.gregorian_birth", "age_basis": "completed_civil_years",
              "boundary_resolution": "civil_date", "leap_day_policy": "feb28_in_non_leap_year",
              "leap_day_policy_note": "本模块约定非闰年2月28日换年；不采用其他实现的3月1日约定。"}
    birth = _birth_date(profile.get("gregorian_birth"))
    asc = _position(_dict(natal.get("命盘锚点")).get("上升"))
    if birth is None or asc is None or start is None or end is None or start < birth or end.year >= 9999:
        warnings.append("年小限缺少有效民用出生日期、ASC或目标区间，或目标早于出生；停止推导。")
        return result
    asc_index = _SIGNS.index(asc["sign"])
    result["asc_sign"] = asc["sign"]
    result["whole_sign_houses"] = [{"house": h, "sign": _SIGNS[(asc_index + h - 1) % 12]} for h in range(1, 13)]
    first_year = start.year - (start < _anniversary(birth, start.year))
    for year in range(first_year, end.year + 1):
        lower, upper = _anniversary(birth, year), _anniversary(birth, year + 1)
        if lower > end or upper <= start:
            continue
        age = year - birth.year
        house = age % 12 + 1
        sign_index = (asc_index + house - 1) % 12
        result["periods"].append({"age": age, "activated_house": house,
                                  "sign": _SIGNS[sign_index], "lord": _RULERS[sign_index],
                                  "year_start": lower.isoformat(), "year_end_exclusive": upper.isoformat(),
                                  "target_start": max(start, lower).isoformat(),
                                  "target_end": min(end, upper - timedelta(days=1)).isoformat()})
    result["status"] = "ok"
    if birth.month == 2 and birth.day == 29:
        warnings.append(result["leap_day_policy_note"])
    return result


def _local_peaks(samples):
    # Collapse equal-orb plateaus; require evidence on both sides of a minimum.
    runs = []
    for sample in samples:
        if not runs or sample[2] != runs[-1][0][2]:
            runs.append([])
        runs[-1].append(sample)
    return [runs[i][0][1].isoformat() for i in range(1, len(runs) - 1)
            if runs[i][0][2] < runs[i - 1][0][2] and runs[i][0][2] < runs[i + 1][0][2]]


def _window(key, samples, resolution):
    peak = min(samples, key=lambda sample: sample[2])
    minima = _local_peaks(samples)
    deltas = [b[2] - a[2] for a, b in zip(samples, samples[1:])]
    if len(samples) < 2:
        phase = "insufficient_samples"
    elif minima:
        phase = "crossed_peak"
    elif all(d <= 0 for d in deltas) and any(d < 0 for d in deltas):
        phase = "applying"
    elif all(d >= 0 for d in deltas) and any(d > 0 for d in deltas):
        phase = "separating"
    elif all(d == 0 for d in deltas):
        phase = "stationary_or_unresolved"
    else:
        phase = "mixed_or_unresolved"
    return {"source": key[0], "aspect": key[1], "target": key[2], "phase": phase,
            "start_date": samples[0][1].isoformat(), "end_date": samples[-1][1].isoformat(),
            "sample_count": len(samples), "min_orb": peak[2], "peak_sample_date": peak[1].isoformat(),
            "local_peak_sample_dates": minima, "resolution": resolution, "exact_time": None,
            "exact_passage_confirmed": False, "phase_basis": "sampled_absolute_orb",
            "samples": [{"date": s[1].isoformat(), "orb": s[2]} for s in samples]}


def _transits(rows, start, end, forecast, warnings):
    result = {"status": "needs_data", "windows": [], "multiple_contacts": [],
              "sample_count": 0, "exact_time_supported": False}
    if start is None or end is None:
        warnings.append("行运缺少有效目标区间，不能以当前年份或任意样本替代。")
        return result
    by_date = {}
    for row in _list(rows):
        row = _dict(row)
        day = _date(row.get("date"))
        if day is None:
            warnings.append("行运样本日期无效，已排除。")
            continue
        if not start <= day <= end:
            continue
        matrix = _dict(_dict(row.get("summary")).get("完整相位矩阵"))
        aspects = matrix.get("流运")
        entries = {}
        if not isinstance(aspects, list):
            warnings.append("行运相位矩阵缺失，不等于没有行运影响。")
        for aspect in _list(aspects):
            aspect = _dict(aspect)
            key = (aspect.get("起点") or aspect.get("流运星体"), aspect.get("相位"),
                   aspect.get("终点") or aspect.get("对象"))
            orb = _number(aspect.get("容许度"))
            if not all(isinstance(k, str) and k.strip() for k in key) or orb is None or not 0 <= orb <= 180:
                warnings.append("行运相位标识或orb无效，已排除；零度为有效值。")
                continue
            if key in entries and entries[key] != orb:
                entries[key] = None
                warnings.append("同日同相位orb冲突，不选择更紧密值伪造峰值。")
            else:
                entries[key] = orb
        if day in by_date and by_date[day] != entries:
            # Date-only input cannot resolve different samples within one day.
            by_date[day] = {}
            warnings.append("同日采样内容冲突，该日不参与相位阶段推导。")
        else:
            by_date[day] = entries
    days = sorted(by_date)
    result["sample_count"] = len(days)
    if not days:
        warnings.append("目标区间没有可用行运采样；不能据此声称没有影响。")
        return result
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    mode = forecast.get("scan_mode")
    resolution = "weekly" if mode == "weekly" else "daily" if mode == "daily" and all(g == 1 for g in gaps) else "sampled"
    result["resolution"] = resolution
    occurrences = {}
    for index, day in enumerate(days):
        for key, orb in by_date[day].items():
            if orb is not None:
                occurrences.setdefault(key, []).append((index, day, orb))
    expected_gap = 7 if mode == "weekly" else 1 if mode == "daily" else None
    for key, values in occurrences.items():
        groups = []
        current = []
        for value in values:
            if current and (value[0] != current[-1][0] + 1 or
                            (expected_gap is not None and (value[1] - current[-1][1]).days > expected_gap)):
                groups.append(current)
                current = []
            current.append(value)
        if current:
            groups.append(current)
        peaks = []
        for group in groups:
            window = _window(key, group, resolution)
            result["windows"].append(window)
            peaks.extend(window["local_peak_sample_dates"])
        if len(peaks) > 1:
            result["multiple_contacts"].append({"source": key[0], "aspect": key[1], "target": key[2],
                                                 "observed_count": len(peaks), "peak_sample_dates": peaks,
                                                 "exact_passages_confirmed": False})
    result["windows"].sort(key=lambda w: (w["start_date"], w["source"], w["aspect"], w["target"]))
    result["status"] = "ok" if result["windows"] else "needs_data"
    warnings.append("入相/出相与跨峰值仅为采样orb趋势；中午采样不是精确接触时刻，多次低点不证明多次精确过境。")
    if resolution != "daily":
        warnings.append("非连续日采样不支持逐日定时；周采样只能讨论周级观察窗口。")
    return result


def _advanced(question, warnings):
    result = {}
    for name, words, required in [
        ("secondary_progressions", ("次限", "secondary progression"),
         ["civil_birth_datetime", "target_datetime", "progressed_ephemeris", "method"]),
        ("solar_return", ("太阳返照", "日返", "solar return"),
         ["natal_solar_longitude", "solved_return_instant", "return_location", "timezone", "return_chart"]),
    ]:
        requested = any(word in question.lower() for word in words)
        result[name] = {"status": "needs_data" if requested else "not_requested",
                        "required_data": required if requested else [], "computed_from_transit_rows": False}
        if requested:
            warnings.append(f"{words[0]}需主层提供已计算星历与方法元数据；现有rows不足，不能用生日中午替代。")
    return result


def build_astrology_reasoning(question: str, natal: dict, rows: list[dict],
                              temporal_scope: dict, profile: dict | None = None) -> dict:
    """Return evidence, not a verdict. Advanced calculations remain needs_data.

    The caller owns real ephemerides/advanced attachment and all external I/O.
    Nothing in this module normalizes or substitutes profile location/timezone.
    """
    question = question if isinstance(question, str) else ""
    natal, profile = _dict(natal), _dict(profile)
    warnings = []
    start, end, forecast = _target(temporal_scope)
    positions = _planet_positions(natal, warnings)
    rulership = _rulership(natal, positions, warnings)
    derived = _derived(question, warnings)
    profections = _profections(natal, profile, start, end, warnings)
    transit = _transits(rows, start, end, forecast, warnings)
    advanced = _advanced(question, warnings)
    facts = [{"kind": "natal_position", "planet": name, **position,
              "source": "compact_natal", "layer": "original_natal"} for name, position in positions.items()]
    available = bool(facts or rulership["houses"] or profections["periods"] or transit["windows"])
    complete = all(section["status"] == "ok" for section in (rulership, profections, transit))
    complete = complete and derived["status"] != "unsupported_depth" and all(
        section["status"] != "needs_data" for section in advanced.values())
    return {"status": "ok" if complete else "partial" if available else "needs_data",
            "facts": facts, "topics": _topics(question), "rulership": rulership, "derived": derived,
            "profections": profections, "transit_phase": transit, "advanced": advanced,
            "coverage": {"rulership": rulership["status"], "profections": profections["status"],
                         "transit_phase": transit["status"], "sample_count": transit["sample_count"],
                         "precise_day_supported": False, "exact_time_supported": False,
                         "daily_samples_available": transit.get("resolution") == "daily",
                         "target_start": start.isoformat() if start else None,
                         "target_end": end.isoformat() if end else None},
            "warnings": list(dict.fromkeys(warnings))}


def astrology_reasoning_guidance(analysis) -> str:
    """Stable interpretive constraints; no user input is copied into guidance."""
    analysis = _dict(analysis)
    lines = [
        "先列可复核事实，再陈述解释条件与书证；缺资料须明说，不以总分决定吉凶。",
        "传统七星守护与现代外行星解释分层：天蝎火星、双鱼木星、水瓶土星。",
        "原热带 Placidus 落宫保持不变；古典年小限另建ASC整宫视图，不借用Placidus宫头。",
        "宫主星落宫及定位星链描述联系；终点、循环、资料中断分开。互容仅按相互入庙，不要求相位，不等同擢升互容。",
        "单层派生宫是本题关系视角，不是另一人的本命盘，不能确认配偶身份，也不再对派生结果转宫。",
        "年小限以民用出生日期的实际周岁每生日换年，按目标区间而非当前年份；不是精确事件计时。",
        "行运入相/出相是实际采样orb的接近/远离，跨峰值不是已解出的精确过境；保留0°及同名星体跨盘相位。",
        "中午样本不代表精确时刻，周采样不能声称精确某日；缺测不是没有影响，多次接触须区分观察低点与精确过境。",
        "次限与太阳返照仅在主层提供真实计算结果后解释，不能把生日12点或普通行运冒充返照盘。",
        "书证需检索核对适用条件，不编造书名页码；将象征意义转为可反思的问题、关系协商与自主选择，不作身份或事件断言。",
        "英文原典的house可能指守护星座或十二宫，须按章节区分；原文、译者注和附录的归属不能混同。",
        "年小限每年一宫，不与每度一年的方向法互换；古籍自称science不等于现代实证，出处与方法适用条件分别核对。",
    ]
    if _dict(analysis.get("profections")).get("leap_day_policy") == "feb28_in_non_leap_year":
        lines.append("闰日出生采用本模块非闰年2月28日换年的显式约定，不与Kery文档3月1日规则混同。")
    if analysis.get("status") != "ok":
        lines.append("本次证据覆盖不全，仅解释已有机器事实；needs_data部分不能补猜。")
    return "\n".join(lines)


def astrology_book_terms(analysis) -> list[str]:
    """Allowlisted retrieval terms only: never birthdays or raw questions."""
    analysis = _dict(analysis)
    terms = []
    rulership = _dict(analysis.get("rulership"))
    if rulership.get("houses"):
        terms.extend(["传统占星 宫主星", "宫主星落宫"])
    if rulership.get("dispositor_chains"):
        terms.append("定位星链")
    if rulership.get("mutual_receptions"):
        terms.append("入庙互容")
    if _dict(analysis.get("derived")).get("houses"):
        terms.extend(["单层派生宫", "转宫法 伙伴事业家庭"])
    topics = _list(analysis.get("topics"))
    for topic, term in [("relationship", "第七宫 婚恋伙伴"), ("family", "第四宫 家庭"),
                        ("career", "第十宫 事业"), ("finance", "第二宫 财务")]:
        if topic in topics:
            terms.append(term)
    if _dict(analysis.get("profections")).get("periods"):
        terms.extend(["整宫年小限", "年主星"])
    transit = _dict(analysis.get("transit_phase"))
    if transit.get("windows"):
        terms.append("行运 入相出相")
    if transit.get("multiple_contacts"):
        terms.append("行运 多次接触")
    for name, term in [("secondary_progressions", "次限 推运"), ("solar_return", "太阳返照")]:
        if _dict(_dict(analysis.get("advanced")).get(name)).get("status") in {"needs_data", "ok"}:
            terms.append(term)
    return list(dict.fromkeys(terms))[:16]
