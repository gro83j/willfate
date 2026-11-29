"""Anonymous, offline contract tests; only the lead agent runs RED/GREEN.

Hand-derived expectations deliberately separate Placidus positions, traditional
domicile rulers and annual whole-sign profections. No chart/model calls occur.
"""
from __future__ import annotations

from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def api():
    path = Path(__file__).resolve().parents[1] / "fortune_agents" / "astrology_reasoning.py"
    assert path.is_file(), "RED: the independent astrology reasoning module is not implemented"
    spec = importlib.util.spec_from_file_location("astrology_reasoning_contract", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("build_astrology_reasoning", "astrology_reasoning_guidance", "astrology_book_terms"):
        assert callable(getattr(module, name, None)), f"Missing public interface: {name}"
    return module


def natal_fixture():
    # Artificial Placidus cusp signs intentionally differ from ASC whole signs.
    cusps = [
        ("白羊座", "5°00 / 5°00"), ("金牛座", "40°00 / 10°00"),
        ("双子座", "75°00 / 15°00"), ("巨蟹座", "110°00 / 20°00"),
        ("狮子座", "145°00 / 25°00"), ("天秤座", "180°00 / 0°00"),
        ("天秤座", "185°00 / 5°00"), ("天蝎座", "220°00 / 10°00"),
        ("射手座", "255°00 / 15°00"), ("摩羯座", "290°00 / 20°00"),
        ("水瓶座", "325°00 / 25°00"), ("白羊座", "0°00 / 0°00"),
    ]
    planets = [
        ("太阳", "狮子座", "130°00 / 10°00", 4),
        ("月亮", "巨蟹座", "100°00 / 10°00", 3),
        ("水星", "狮子座", "140°00 / 20°00", 4),
        ("金星", "白羊座", "10°00 / 10°00", 1),
        ("火星", "金牛座", "45°00 / 15°00", 2),
        ("木星", "双鱼座", "345°00 / 15°00", 11),
        ("土星", "水瓶座", "310°00 / 10°00", 10),
        ("天王星", "水瓶座", "315°00 / 15°00", 10),
        ("海王星", "双鱼座", "340°00 / 10°00", 11),
        ("冥王星", "天蝎座", "225°00 / 15°00", 8),
    ]
    return {
        "基础坐标": {"黄道": "热带", "宫制": "Placidus", "本命时区": "Asia/Shanghai"},
        "命盘锚点": {
            "太阳": {"星座": "狮子座", "黄经": "130°00 / 10°00", "宫位": "第4宫"},
            "月亮": {"星座": "巨蟹座", "黄经": "100°00 / 10°00", "宫位": "第3宫"},
            "上升": {"星座": "白羊座", "黄经": "5°00 / 5°00", "宫位": "第1宫"},
            "天顶": {"星座": "摩羯座", "黄经": "290°00 / 20°00", "宫位": "第10宫"},
        },
        "本命主星": [
            {"因素": p, "星座": s, "黄经": lon, "宫位": f"第{h}宫", "关键相位": [], "逆行": False}
            for p, s, lon, h in planets
        ],
        "宫位宫头": [
            {"宫位": f"第{h}宫", "宫头星座": s, "宫头黄经": lon}
            for h, (s, lon) in enumerate(cusps, 1)
        ],
        "完整相位矩阵": {"本命": [], "流运": []},
        "完整相位矩阵字段存在": True,
    }


def profile_fixture(birth="2000-06-15 00:15"):
    return {"gregorian_birth": birth, "true_solar_time": "2000-06-14 23:40",
            "latitude": 30.0, "longitude": 120.0, "birth_timezone": "Asia/Shanghai"}


def scope(start="2030-06-14", end="2030-06-15", mode="daily"):
    return {"forecast": {"start_date": start, "end_date": end, "scan_mode": mode}}


def analyze(api, *, natal=None, rows=None, temporal=None, profile=None, question="婚恋关系如何理解？"):
    return api.build_astrology_reasoning(
        question, natal if natal is not None else natal_fixture(),
        rows if rows is not None else [], temporal if temporal is not None else scope(),
        profile if profile is not None else profile_fixture(),
    )


def transit_rows(orbs, dates=None, source="土星", target="土星"):
    dates = dates or [f"2030-06-{day:02d}" for day in range(1, len(orbs) + 1)]
    return [{"date": date, "summary": {"完整相位矩阵": {"本命": [], "流运": [] if orb is None else [
        {"起点": source, "终点": target, "相位": "合相", "容许度": orb,
         "实际夹角": orb},
    ]}}} for date, orb in zip(dates, orbs)]


def test_machine_contract_is_json_safe_and_never_mutates_inputs(api):
    args = ["婚恋", natal_fixture(), transit_rows([1, 0, 1]), scope(), profile_fixture()]
    before = deepcopy(args)
    result = api.build_astrology_reasoning(*args)
    assert args == before
    assert {"status", "facts", "rulership", "derived", "profections", "transit_phase",
            "coverage", "warnings"} <= result.keys()
    json.dumps(result, ensure_ascii=False, allow_nan=False)
    assert "total_score" not in result and "吉凶总分" not in result


def test_traditional_rulers_do_not_replace_placidus_or_use_outer_planets(api):
    natal = natal_fixture()
    natal["宫位宫头"][11] = {"宫位": "第12宫", "宫头星座": "双鱼座", "宫头黄经": "350°00 / 20°00"}
    result = analyze(api, natal=natal)
    houses = {row["house"]: row for row in result["rulership"]["houses"]}
    assert houses[8]["ruler"] == "火星"
    assert houses[11]["ruler"] == "土星"
    assert houses[12]["ruler"] == "木星"
    assert houses[7]["ruler"] == "金星"
    assert houses[7]["ruler_natal_house"] == 1
    assert result["rulership"]["system"] == "traditional_domicile"
    assert result["rulership"]["natal_house_system"] == "Placidus"


def test_dispositor_terminal_and_cycle_are_distinct(api):
    chains = {row["planet"]: row for row in analyze(api)["rulership"]["dispositor_chains"]}
    assert chains["水星"]["path"] == ["水星", "太阳"]
    assert chains["水星"]["terminal"] == "太阳"
    assert chains["水星"]["status"] == "terminal"
    assert chains["金星"]["status"] == "cycle"
    assert set(chains["金星"]["cycle"]) == {"金星", "火星"}
    assert chains["金星"].get("terminal") is None


def test_mutual_reception_requires_reciprocal_domiciles_not_aspect(api):
    result = analyze(api)
    matches = [r for r in result["rulership"]["mutual_receptions"] if set(r["planets"]) == {"金星", "火星"}]
    assert len(matches) == 1
    assert matches[0]["rule"] == "domicile_only"
    assert matches[0]["aspect_required"] is False
    natal = natal_fixture()
    natal["本命主星"][3].update({"星座": "双子座", "黄经": "70°00 / 10°00"})
    result = analyze(api, natal=natal)
    assert not any(set(r["planets"]) == {"金星", "火星"} for r in result["rulership"]["mutual_receptions"])


@pytest.mark.parametrize("question,base,relative,house", [
    ("伴侣的事业", 7, 10, 4), ("伴侣的家庭", 7, 4, 10),
    ("伴侣的财务", 7, 2, 8),
])
def test_single_derived_house_wraps_without_becoming_partner_natal(api, question, base, relative, house):
    derived = analyze(api, question=question)["derived"]
    assert derived["status"] == "ok"
    assert any(r["base_house"] == base and r["relative_house"] == relative and r["natal_house"] == house
               for r in derived["houses"])
    assert derived["max_depth"] == 1
    assert derived["is_other_person_natal"] is False
    assert derived["identifies_spouse"] is False


def test_nested_derived_request_does_not_silently_turn_twice(api):
    derived = analyze(api, question="伴侣的兄弟的事业")["derived"]
    assert derived["status"] == "unsupported_depth"
    assert derived["houses"] == []


def test_unrelated_topic_does_not_emit_relationship_derivations(api):
    assert analyze(api, question="我如何理解自我表达？")["derived"]["houses"] == []


def test_profections_use_target_civil_birthday_not_current_year_or_true_solar_date(api):
    p = analyze(api)["profections"]
    assert p["status"] == "ok"
    assert p["house_system"] == "whole_sign"
    assert p["birth_date_source"] == "profile.gregorian_birth"
    periods = p["periods"]
    assert [(r["age"], r["activated_house"], r["sign"], r["lord"])
            for r in periods] == [(29, 6, "处女座", "水星"), (30, 7, "天秤座", "金星")]
    assert [(r["year_start"], r["year_end_exclusive"]) for r in periods] == [
        ("2029-06-15", "2030-06-15"), ("2030-06-15", "2031-06-15")]


@pytest.mark.parametrize("date,age,house", [("2030-06-14", 29, 6), ("2030-06-15", 30, 7), ("2030-06-16", 30, 7)])
def test_birthday_boundary_inclusive_new_year(api, date, age, house):
    periods = analyze(api, temporal=scope(date, date))["profections"]["periods"]
    assert len(periods) == 1
    assert (periods[0]["age"], periods[0]["activated_house"]) == (age, house)


@pytest.mark.parametrize("date,age", [("2023-02-27", 22), ("2023-02-28", 23), ("2024-02-28", 23), ("2024-02-29", 24)])
def test_leap_birth_uses_explicit_feb28_anniversary_policy(api, date, age):
    p = analyze(api, profile=profile_fixture("2000-02-29 12:00"), temporal=scope(date, date))["profections"]
    assert p["leap_day_policy"] == "feb28_in_non_leap_year"
    assert p["periods"][0]["age"] == age


def test_chinese_civil_birth_format_matches_existing_profiles(api):
    p = analyze(api, profile=profile_fixture("2000年6月15日 00:15"))["profections"]
    assert [r["age"] for r in p["periods"]] == [29, 30]


@pytest.mark.parametrize("failure", ["birth_missing", "birth_invalid", "asc_missing", "asc_invalid", "before_birth"])
def test_profection_missing_or_invalid_evidence_fails_closed(api, failure):
    natal, profile, temporal = natal_fixture(), profile_fixture(), scope()
    if failure == "birth_missing":
        profile.pop("gregorian_birth")
    elif failure == "birth_invalid":
        profile["gregorian_birth"] = "2000-02-30 12:00"
    elif failure == "asc_missing":
        natal["命盘锚点"].pop("上升")
    elif failure == "asc_invalid":
        natal["命盘锚点"]["上升"]["黄经"] = "361°00 / 1°00"
    else:
        temporal = scope("1999-01-01", "1999-01-02")
    result = analyze(api, natal=natal, profile=profile, temporal=temporal)
    assert result["profections"]["status"] == "needs_data"
    assert result["profections"]["periods"] == []
    assert result["warnings"]


def test_missing_placidus_cusps_does_not_invent_them_from_whole_signs(api):
    natal = natal_fixture()
    natal["宫位宫头"] = []
    result = analyze(api, natal=natal)
    assert result["rulership"]["houses"] == []
    assert result["rulership"]["status"] == "needs_data"
    assert result["profections"]["status"] == "ok"
    assert result["warnings"]


@pytest.mark.parametrize("bad", ["not-a-degree", "-1°00 / 29°00", "360°00 / 0°00", "5°60 / 5°60"])
def test_malformed_cusp_longitude_cannot_create_house_ruler_fact(api, bad):
    natal = natal_fixture()
    natal["宫位宫头"][6]["宫头黄经"] = bad
    result = analyze(api, natal=natal)
    assert not any(r["house"] == 7 for r in result["rulership"]["houses"])
    assert result["warnings"]


def test_zero_degree_asc_and_cusp_are_present_not_missing(api):
    natal = natal_fixture()
    natal["命盘锚点"]["上升"]["黄经"] = "0°00 / 0°00"
    natal["宫位宫头"][0]["宫头黄经"] = "0°00 / 0°00"
    result = analyze(api, natal=natal)
    assert result["profections"]["status"] == "ok"
    assert any(r["house"] == 1 and r["ruler"] == "火星" for r in result["rulership"]["houses"])


@pytest.mark.parametrize("orbs,expected", [([3, 2, 1], "applying"), ([1, 2, 3], "separating"),
                                             ([2, 0, 2], "crossed_peak"), ([1], "insufficient_samples")])
def test_transit_phase_uses_actual_orb_series_including_same_named_planets(api, orbs, expected):
    result = analyze(api, rows=transit_rows(orbs), temporal=scope("2030-06-01", "2030-06-10"))
    windows = result["transit_phase"]["windows"]
    assert len(windows) == 1
    w = windows[0]
    assert (w["source"], w["target"], w["aspect"]) == ("土星", "土星", "合相")
    assert w["phase"] == expected
    assert w["exact_time"] is None
    if 0 in orbs:
        assert w["min_orb"] == 0.0
        assert w["peak_sample_date"] == "2030-06-02"


def test_separated_windows_retain_multiple_observed_contacts(api):
    rows = transit_rows([2, 0, 2, None, 2, 0, 2])
    t = analyze(api, rows=rows, temporal=scope("2030-06-01", "2030-06-07"))["transit_phase"]
    assert len(t["windows"]) == 2
    assert len(t["multiple_contacts"]) == 1
    assert t["multiple_contacts"][0]["observed_count"] == 2
    assert t["multiple_contacts"][0]["peak_sample_dates"] == ["2030-06-02", "2030-06-06"]
    assert t["multiple_contacts"][0]["exact_passages_confirmed"] is False


def test_multiple_local_minima_without_leaving_orb_are_retained(api):
    t = analyze(api, rows=transit_rows([2, 0, 2, 1, 0, 2]),
                temporal=scope("2030-06-01", "2030-06-06"))["transit_phase"]
    assert t["multiple_contacts"][0]["peak_sample_dates"] == ["2030-06-02", "2030-06-05"]


def test_zero_plateau_is_one_observed_contact_not_daily_repeats(api):
    t = analyze(api, rows=transit_rows([2, 0, 0, 2]), temporal=scope("2030-06-01", "2030-06-04"))["transit_phase"]
    assert t["multiple_contacts"] == []


def test_weekly_samples_never_claim_daily_or_exact_timing(api):
    rows = transit_rows([2, 0, 2], dates=["2030-06-01", "2030-06-08", "2030-06-15"])
    result = analyze(api, rows=rows, temporal=scope("2030-06-01", "2030-06-15", "weekly"))
    assert result["coverage"]["precise_day_supported"] is False
    assert result["coverage"]["exact_time_supported"] is False
    assert result["transit_phase"]["windows"][0]["resolution"] == "weekly"


def test_rows_are_sorted_deduplicated_and_filtered_to_target(api):
    rows = transit_rows([3, 2, 0, 1])
    rows = [rows[3], rows[0], rows[2], deepcopy(rows[2]), rows[1]]
    t = analyze(api, rows=rows, temporal=scope("2030-06-02", "2030-06-04"))["transit_phase"]
    assert len(t["windows"]) == 1
    w = t["windows"][0]
    assert (w["start_date"], w["end_date"], w["sample_count"]) == ("2030-06-02", "2030-06-04", 3)
    assert w["phase"] == "crossed_peak"


@pytest.mark.parametrize("bad", ["invalid", -1, float("nan"), float("inf")])
def test_invalid_orbs_are_not_precise_contacts(api, bad):
    result = analyze(api, rows=transit_rows([bad]), temporal=scope("2030-06-01", "2030-06-01"))
    assert result["transit_phase"]["windows"] == []
    assert result["warnings"]
    json.dumps(result, allow_nan=False)


def test_missing_transit_data_is_not_a_claim_of_no_influences(api):
    result = analyze(api)
    assert result["transit_phase"]["status"] == "needs_data"
    assert result["transit_phase"]["windows"] == []


def test_unrequested_advanced_techniques_do_not_get_fabricated(api):
    advanced = analyze(api)["advanced"]
    assert advanced["secondary_progressions"]["status"] == "not_requested"
    assert advanced["solar_return"]["status"] == "not_requested"


def test_requested_progressions_and_return_need_real_ephemeris_not_noon_rows(api):
    result = analyze(api, question="请看次限与太阳返照", rows=transit_rows([1, 0, 1]))
    advanced = result["advanced"]
    assert advanced["secondary_progressions"]["status"] == "needs_data"
    assert advanced["solar_return"]["status"] == "needs_data"
    assert not advanced["solar_return"].get("return_time")
    assert result["warnings"]


def test_guidance_keeps_evidence_conditions_and_symbolic_limits(api):
    result = analyze(api, question="伴侣的事业", rows=transit_rows([2, 0, 2]))
    guidance = api.astrology_reasoning_guidance(result)
    assert isinstance(guidance, str) and guidance.strip()
    # Semantic safeguards, not exact prose snapshots.
    for alternatives in [("Placidus", "普拉西"), ("整宫",), ("采样", "样本"),
                         ("书证", "书籍"), ("条件",), ("意义", "反思"), ("身份",)]:
        assert any(word in guidance for word in alternatives)
    assert "必然结婚" not in guidance


def test_book_terms_are_bounded_topic_specific_and_exclude_private_input(api):
    question = "匿名标记QXY918：伴侣的事业？出生于2000-06-15。"
    terms = api.astrology_book_terms(analyze(api, question=question))
    assert 0 < len(terms) <= 16
    assert all(isinstance(term, str) and term.strip() for term in terms)
    assert len(terms) == len(set(terms))
    assert any("派生" in term or "转宫" in term for term in terms)
    assert not any("QXY918" in term or "2000" in term or question in term for term in terms)
    assert not any("次限" in term or "返照" in term for term in terms)


def test_empty_input_fails_closed_but_public_helpers_remain_usable(api):
    result = api.build_astrology_reasoning("", {}, [], {}, None)
    assert result["status"] == "needs_data"
    assert result["profections"]["periods"] == []
    assert result["rulership"]["houses"] == []
    assert result["warnings"]
    assert isinstance(api.astrology_reasoning_guidance(result), str)
    assert len(api.astrology_book_terms(result)) <= 16
