"""Offline contracts; run serially by the main agent, never call a model.

The leaf module is loaded without importing the shared agent package. Facts
use a synthetic anonymous chart; timing uses lunar_python-generated pillars.
"""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def reasoning():
    path = Path(__file__).resolve().parents[1] / "fortune_agents" / "bazi_reasoning.py"
    assert path.is_file(), "RED: independent bazi_reasoning module not implemented"
    spec = importlib.util.spec_from_file_location("bazi_reasoning_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def chart():
    # Deliberately synthetic, not a person's birth record. No birth date means
    # natal facts may be inspected, but a personal dayun must not be invented.
    rows = [
        ("year", "甲子", ["癸"], "比肩", ["正印"]),
        ("month", "丙寅", ["甲", "丙", "戊"], "食神", ["比肩", "食神", "偏财"]),
        ("day", "甲辰", ["戊", "乙", "癸"], "日主", ["偏财", "劫财", "正印"]),
        ("time", "己巳", ["丙", "戊", "庚"], "正财", ["食神", "偏财", "七杀"]),
    ]
    return {
        "input": {"date": "", "time": "", "gender": "male", "sect": 2},
        "pillars": {
            key: {"ganzhi": gz, "gan": gz[0], "zhi": gz[1],
                  "hide_gan": hidden, "shishen_gan": god, "shishen_zhi": gods,
                  "wuxing": "", "nayin": "", "xun": "", "xunkong": "", "dishi": ""}
            for key, gz, hidden, god, gods in rows
        },
        "day_master": "甲", "yun": {},
    }


def _dated_chart(sect=2, time="12:00"):
    from lunar_python import Solar

    hour, minute = map(int, time.split(":"))
    ec = Solar.fromYmdHms(2000, 1, 1, hour, minute, 0).getLunar().getEightChar()
    ec.setSect(sect)
    fields = {"ganzhi": "", "gan": "Gan", "zhi": "Zhi", "wuxing": "WuXing",
              "nayin": "NaYin", "xun": "Xun", "xunkong": "XunKong",
              "dishi": "DiShi", "shishen_gan": "ShiShenGan",
              "shishen_zhi": "ShiShenZhi", "hide_gan": "HideGan"}
    pillars = {key: {name: getattr(ec, "get" + key.capitalize() + suffix)()
                     for name, suffix in fields.items()}
               for key in ("year", "month", "day", "time")}
    yun = ec.getYun(1, 1)
    return {"input": {"date": "2000-01-01", "time": time, "gender": "male", "sect": sect},
            "pillars": pillars, "day_master": pillars["day"]["gan"],
            "yun": {"start_solar": str(yun.getStartSolar()),
                    "start_offset": {"year": yun.getStartYear(), "month": yun.getStartMonth(),
                                     "day": yun.getStartDay(), "hour": yun.getStartHour()},
                    "dayun": [], "liunian": [{"year": 2026, "ganzhi": "丙午"}]}}


def _scope(*dates):
    return {"forecast": {"start_date": min(dates), "end_date": max(dates),
                         "sample_dates": list(dates)}}


@pytest.mark.parametrize("missing", ["year", "month", "day", "time"])
def test_incomplete_pillars_fail_closed(reasoning, chart, missing):
    del chart["pillars"][missing]
    result = reasoning.build_bazi_reasoning(chart, "看事业", _scope("2031-06-10"))
    assert result["status"] == "unavailable"
    assert result["warnings"]
    assert not result["structure"]["candidates"]
    assert not result["timing"]["samples"]
    assert reasoning.bazi_book_terms(result) == []


def test_invalid_ganzhi_not_treated_as_valid_chart(reasoning, chart):
    chart["pillars"]["day"].update(ganzhi="甲丑", gan="甲", zhi="丑")
    result = reasoning.build_bazi_reasoning(chart, "看事业")
    assert result["status"] == "unavailable"
    assert result["warnings"]


def test_missing_birth_date_preserves_facts_but_blocks_timing(reasoning, chart):
    result = reasoning.build_bazi_reasoning(chart, "2031年", _scope("2031-06-10"))
    assert result["facts"]["month_command"]["zhi"] == "寅"
    assert result["timing"]["status"] == "unavailable"
    assert not result["timing"]["samples"]
    assert result["warnings"]


@pytest.mark.parametrize("field,value", [("date", "2000-02-30"), ("time", ""),
                                        ("gender", "unknown"), ("sect", 3)])
def test_invalid_birth_inputs_do_not_silently_default_timing(reasoning, field, value):
    payload = _dated_chart()
    payload["input"][field] = value
    result = reasoning.build_bazi_reasoning(payload, "看流月", _scope("2031-06-10"))
    assert result["timing"]["status"] == "unavailable"
    assert not result["timing"]["samples"]
    assert result["warnings"]


def test_exact_stem_roots_and_exposure_retain_position_and_god_sources(reasoning, chart):
    facts = reasoning.build_bazi_reasoning(chart, "看事业")["facts"]
    stems = facts["stems"]
    day = next(item for item in stems if item["pillar"] == "day")
    assert day["gan"] == "甲"
    assert {(root["pillar"], root["gan"]) for root in day["roots"]} == {("month", "甲")}
    # 辰藏乙 is the same element, not a 同干甲 root.
    hidden = facts["hidden_stems"]
    month_bing = next(item for item in hidden if item["pillar"] == "month" and item["gan"] == "丙")
    assert month_bing["shishen"] == "食神"
    assert month_bing["exposed_at"] == ["month"]
    assert month_bing["source"]


def test_month_candidates_are_conditional_not_final_yongshen(reasoning, chart):
    result = reasoning.build_bazi_reasoning(chart, "事业上的发挥与限制")
    candidates = result["structure"]["candidates"]
    assert candidates
    assert any(item["shishen"] == "食神" and item["gan"] == "丙" for item in candidates)
    for item in candidates:
        assert item["status"] == "candidate"
        assert item["basis"]
        assert item["establish_conditions"]
        assert item["break_conditions"]
        assert item["rescue_conditions"]
    assert result["seasonal"]["day_master"] == "甲"
    assert result["seasonal"]["month_zhi"] == "寅"
    assert result["seasonal"]["questions"]
    assert result["seasonal"]["candidates"]
    assert not result["seasonal"].get("final_yongshen")


def test_legacy_element_counts_and_short_rule_do_not_drive_analysis(reasoning, chart):
    baseline = reasoning.build_bazi_reasoning(chart, "事业")
    chart["wuxing_count"] = {"木": 99999, "火": 0, "土": 0, "金": 0, "水": 0}
    chart["yong_ji_shen"] = {"yongshen": ["伪造最终用神"], "jishen": ["木"]}
    changed = reasoning.build_bazi_reasoning(chart, "事业")
    for key in ("facts", "structure", "seasonal", "bottlenecks"):
        assert changed[key] == baseline[key]
    assert "伪造最终用神" not in reasoning.bazi_reasoning_guidance(changed)
    assert not any(key in changed for key in ("score", "fortune_score", "strength_score"))


def test_stem_combination_is_not_certified_transformation(reasoning, chart):
    result = reasoning.build_bazi_reasoning(chart, "甲己是否化土")
    pairs = [item for item in result["facts"]["relations"]
             if item["kind"] == "干合" and set(item["characters"]) == {"甲", "己"}]
    assert pairs
    assert all(item["transformation"] == "unproven" for item in pairs)
    assert all(item["conditions"] for item in pairs)


def test_action_chains_name_present_stems_and_missing_conditions(reasoning, chart):
    result = reasoning.build_bazi_reasoning(chart, "事业的阻力如何疏通")
    chains = result["bottlenecks"]["chains"]
    assert chains
    present = {item["gan"] for item in result["facts"]["stems"]}
    present.update(item["gan"] for item in result["facts"]["hidden_stems"])
    for chain in chains:
        assert chain["conditions"]
        assert chain["nodes"]
        for node in chain["nodes"]:
            assert node["gan"]
            assert node["present"] == (node["gan"] in present)
            if node["present"]:
                assert node["sources"]


def test_target_year_uses_lichun_and_jie_month_not_today_or_cached_liunian(reasoning):
    dates = ("2031-02-03", "2031-02-05", "2031-03-05", "2031-03-07")
    result = reasoning.build_bazi_reasoning(_dated_chart(), "2031年变化", _scope(*dates))
    samples = result["timing"]["samples"]
    actual = {(item["liunian"], item["liuyue"]) for item in samples}
    assert actual == {("庚戌", "己丑"), ("辛亥", "庚寅"), ("辛亥", "辛卯")}
    assert len(samples) == 3  # deduplicate by solar-term month, not calendar month
    for item in samples:
        assert item["date"] in dates
        assert item["dayun"]["ganzhi"]
        assert item["dayun"]["start_year"] <= 2031 <= item["dayun"]["end_year"]
        assert item["interactions"]
        assert {r["target_layer"] for r in item["interactions"]} >= {"natal", "dayun"}


def test_range_endpoints_are_used_when_samples_absent(reasoning):
    scope = {"forecast": {"start_date": "2031-02-03", "end_date": "2031-02-05"}}
    result = reasoning.build_bazi_reasoning(_dated_chart(), "这个区间", scope)
    assert {item["liunian"] for item in result["timing"]["samples"]} == {"庚戌", "辛亥"}


def test_no_target_dates_does_not_invent_current_year_forecast(reasoning):
    result = reasoning.build_bazi_reasoning(_dated_chart(), "看原局")
    assert not result["timing"]["samples"]


@pytest.mark.parametrize("sect", [1, 2])
def test_late_zi_sect_and_default_yun_method_are_explicit(reasoning, sect):
    result = reasoning.build_bazi_reasoning(_dated_chart(sect, "23:30"), "流年", _scope("2031-06-10"))
    conventions = result["timing"]["conventions"]
    assert conventions["sect"] == sect
    assert conventions["yun_method"] == 1
    assert conventions["late_zi"]


def test_pure_repeatable_and_json_serializable(reasoning):
    payload, scope = _dated_chart(), _scope("2031-06-10")
    original = deepcopy((payload, scope))
    first = reasoning.build_bazi_reasoning(payload, "事业", scope)
    second = reasoning.build_bazi_reasoning(payload, "事业", scope)
    assert first == second
    assert (payload, scope) == original
    json.dumps(first, ensure_ascii=False, allow_nan=False)


def test_guidance_is_chart_specific_and_queries_are_not_fabricated_citations(reasoning, chart):
    result = reasoning.build_bazi_reasoning(chart, "事业与个人意义")
    text = reasoning.bazi_reasoning_guidance(result)
    assert isinstance(text, str) and text.strip()
    # This checks the emitted instruction contract, not a fabricated model answer.
    assert text.index("格局") < text.index("调候") < text.index("通关") < text.index("岁运")
    for term in ("甲", "寅", "格局用神", "调候用神", "扶抑", "同源", "本轮", "书证", "意义", "医疗", "投资"):
        assert term in text
    terms = reasoning.bazi_book_terms(result)
    assert terms and all(isinstance(term, str) and term.strip() for term in terms)
    assert len(terms) == len(set(terms))
    assert any("甲" in term and "寅" in term for term in terms)
    assert not result.get("book_evidence")  # no retrieval was supplied to this pure API
