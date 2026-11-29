"""Offline contracts for the Ziwei prompt/query helpers; synthetic data only.

Load the leaf module directly so a single test does not initialize the agent
package or depend on the concurrently edited pipeline. No model calls.
"""
from copy import deepcopy
import importlib.util
from pathlib import Path
import re

import pytest


@pytest.fixture
def reading():
    path = Path(__file__).resolve().parents[1] / "fortune_agents" / "ziwei_reading.py"
    assert path.is_file(), "RED: ziwei_reading.py has not been implemented"
    spec = importlib.util.spec_from_file_location("ziwei_reading_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def snapshot():
    return {
        "question": "想了解伴侣关系中的相处和精神需求",
        "coverage": {"timing": {"precise_window_supported": False}},
        "tools": {
            "ziwei_horoscope": {"ok": True},
            "ziwei_analysis": {
                "ok": True,
                "summary": {
                    "status": "ready",
                    "traditional": [{
                        "topic": "伴侣关系",
                        "anchor": "夫妻宫",
                        "palace": {
                            "name": "夫妻宫", "index": 2,
                            "heavenly_stem": "甲", "earthly_branch": "寅",
                            "stars": [{"name": "天同", "brightness": "庙", "mutagen": "禄"}],
                        },
                        "surrounding": [],
                    }],
                    "derived": [{
                        "topic": "伴侣精神需求", "anchor": "夫妻宫",
                        "mappings": [{
                            "relative_palace": "福德宫", "natal_palace": "命宫",
                            "index": 0, "stars": [{"name": "天梁", "brightness": "旺", "mutagen": ""}],
                        }],
                    }],
                    "flying_stars": [],
                    "warnings": [],
                },
            },
        },
    }


def _matches(text, pattern):
    assert re.search(pattern, text, re.S), (pattern, text)


@pytest.mark.parametrize("value", [None, {}, {"question": "请看紫微夫妻宫"},
                                      {"tools": {"bazi": {"ok": True}}}])
def test_no_ziwei_participation_does_not_inject_guidance_or_queries(reading, value):
    assert reading.build_ziwei_reading_guidance(value) == ""
    assert reading.ziwei_book_queries("请看紫微夫妻宫", value) == []


def test_ready_guidance_orders_traditional_then_single_layer_then_synthesis(reading, snapshot):
    text = reading.build_ziwei_reading_guidance(snapshot)
    assert isinstance(text, str) and text.strip()
    _matches(text, r"传统.*转宫.*综合")
    _matches(text, r"(?:当前|本轮)问题|按问题")
    _matches(text, r"单层|一层")
    _matches(text, r"(?:不|禁止|避免).{0,12}(?:多层|递归)")
    _matches(text, r"(?:不|禁止|无需).{0,12}重算.{0,6}星")
    _matches(text, r"自然|递进")
    _matches(text, r"两段|简洁")
    assert "EVIDENCE_USAGE_JSON" not in text


def test_guidance_does_not_double_count_or_claim_another_person_birth_chart(reading, snapshot):
    text = reading.build_ziwei_reading_guidance(snapshot)
    assert "同源" in text
    _matches(text, r"(?:不|非).{0,10}独立佐证")
    _matches(text, r"(?:不|避免|禁止).{0,10}重复.{0,6}(?:计权|加权)")
    _matches(text, r"(?:不|避免|禁止).{0,10}重复.{0,6}结论")
    _matches(text, r"(?:不|不能|并非).{0,25}(?:真实出生盘|真实命盘)")
    for term in ("身份", "职业", "外貌"):
        assert term in text
    _matches(text, r"(?:不能|不得|禁止).{0,35}(?:确认|断定).{0,25}(?:配偶|身份)")


def test_guidance_requires_applied_current_ziwei_book_evidence_and_school_consistency(reading, snapshot):
    text = reading.build_ziwei_reading_guidance(snapshot)
    _matches(text, r"至少.{0,3}[一1]条")
    assert "本轮" in text and "紫微" in text and "书证" in text
    _matches(text, r"实际应用|实际运用|实际使用")
    _matches(text, r"(?:缺|无|没有|不足).{0,12}转宫书证.*(?:只|仅).{0,10}(?:解释|说明)映射")
    _matches(text, r"(?:不|不能|不得).{0,15}(?:书证|推断)")
    assert "当前配置" in text and "四化" in text
    _matches(text, r"(?:不|禁止).{0,12}混.{0,12}(?:流派|四化)")


def test_guidance_keeps_dynamic_claims_under_existing_coverage(reading, snapshot):
    for supported in (False, True):
        snapshot["coverage"]["timing"]["precise_window_supported"] = supported
        text = reading.build_ziwei_reading_guidance(snapshot)
        assert "coverage" in text
        _matches(text, r"动态|应期|时间窗口")
        _matches(text, r"约束|门槛|限制|不得越过|不能突破")


@pytest.mark.parametrize("analysis", [None, {}, {"ok": False},
    {"ok": False, "summary": {"status": "unavailable"}},
    {"ok": True, "summary": {"status": "ready", "traditional": [], "derived": []}},
    {"ok": True, "summary": "invalid"}])
def test_participating_but_missing_analysis_is_unavailable_not_fabricated(reading, analysis):
    value = {"tools": {"ziwei_horoscope": {"ok": False}}}
    if analysis is not None:
        value["tools"]["ziwei_analysis"] = analysis
    text = reading.build_ziwei_reading_guidance(value)
    _matches(text, r"不可用|未取得|缺失|不足|失败")
    _matches(text, r"(?:不|禁止).{0,10}(?:编造|补造|臆测)")
    assert all(star not in text for star in ("天同", "天梁", "七杀"))


def test_analysis_alone_counts_as_ziwei_participation(reading, snapshot):
    del snapshot["tools"]["ziwei_horoscope"]
    assert reading.build_ziwei_reading_guidance(snapshot).strip()
    assert reading.ziwei_book_queries(snapshot["question"], snapshot)


def test_flying_failure_preserves_available_traditional_and_derived_data(reading, snapshot):
    analysis = snapshot["tools"]["ziwei_analysis"]
    analysis["ok"] = False
    analysis["summary"]["status"] = "partial"
    # Opaque canonical failure; warnings carry the displayable failure reason.
    analysis["summary"]["flying_stars"] = [{"ok": False, "error": "query failed"}]
    analysis["summary"]["warnings"] = ["飞星查询本轮失败"]
    text = reading.build_ziwei_reading_guidance(snapshot)
    _matches(text, r"飞星.{0,20}(?:失败|不可用)")
    assert "本轮" in text
    _matches(text, r"保留|仍可|继续|可用")
    assert "原宫" in text and "映射" in text
    queries = " ".join(reading.ziwei_book_queries(snapshot["question"], snapshot))
    assert "天同" in queries and "天梁" in queries


def test_queries_use_actual_anchor_mapping_and_stars_without_dumping_snapshot(reading, snapshot):
    queries = reading.ziwei_book_queries(snapshot["question"], snapshot)
    assert isinstance(queries, list) and 1 <= len(queries) <= 4
    assert len(queries) == len(set(queries))
    assert all(isinstance(q, str) and q.strip() and len(q) <= 160 for q in queries)
    assert all("紫微" in q for q in queries)
    joined = " ".join(queries)
    for term in ("夫妻宫", "福德宫", "命宫", "天同", "天梁"):
        assert term in joined
    _matches(joined, r"宫位转换|转宫")
    assert all(key not in joined for key in ("heavenly_stem", "traditional", "mappings", "{'"))


def test_queries_prioritize_current_topic_over_unrelated_chart_entries(reading, snapshot):
    summary = snapshot["tools"]["ziwei_analysis"]["summary"]
    summary["traditional"].insert(0, {
        "topic": "事业", "anchor": "官禄宫",
        "palace": {"name": "官禄宫", "index": 8, "stars": [{"name": "武曲"}]},
        "surrounding": [],
    })
    snapshot["question"] = "只问事业"
    queries = reading.ziwei_book_queries("只问伴侣的精神需求和相处", snapshot)
    joined = " ".join(queries)
    assert "夫妻宫" in joined and "福德宫" in joined
    assert "武曲" not in joined and "官禄宫" not in joined


def test_queries_do_not_copy_birth_data_history_or_whole_question(reading, snapshot):
    snapshot["birth"] = {"date": "1991-02-03", "time": "04:56", "name": "隐私样本甲"}
    snapshot["history"] = [{"question": "旧问题：七杀破军"}]
    snapshot["tools"]["ziwei_horoscope"]["summary"] = {"raw": "原始命盘" * 1000}
    question = "隐私样本甲，1991-02-03 04:56出生。" + "私人背景细节" * 100 + "只问伴侣精神需求"
    joined = " ".join(reading.ziwei_book_queries(question, snapshot))
    for private in ("1991", "02-03", "04:56", "隐私样本甲", "私人背景", "原始命盘", "七杀", "破军"):
        assert private not in joined
    assert "夫妻宫" in joined


@pytest.mark.parametrize("stars", [[], None, [None, {}, {"brightness": "庙"}], "not-a-list"])
def test_queries_with_missing_or_malformed_stars_do_not_invent_names(reading, snapshot, stars):
    summary = snapshot["tools"]["ziwei_analysis"]["summary"]
    summary["traditional"][0]["palace"]["stars"] = stars
    summary["derived"][0]["mappings"][0]["stars"] = stars
    joined = " ".join(reading.ziwei_book_queries(snapshot["question"], snapshot))
    assert "夫妻宫" in joined
    for invented in ("天同", "天梁", "七杀", "not-a-list", "None"):
        assert invented not in joined


def test_failed_unknown_analysis_does_not_invent_queries_from_stale_data(reading):
    value = {"tools": {"ziwei_horoscope": {"ok": False}, "ziwei_analysis": {
        "ok": False, "summary": {"status": "unavailable", "warnings": ["旧缓存天梁七杀"]},
    }}}
    queries = reading.ziwei_book_queries("接下来如何", value)
    assert len(queries) <= 4
    assert all(star not in " ".join(queries) for star in ("天梁", "七杀", "天同"))


def test_helpers_are_deterministic_and_do_not_mutate_snapshot(reading, snapshot):
    before = deepcopy(snapshot)
    guidance = reading.build_ziwei_reading_guidance(snapshot)
    queries = reading.ziwei_book_queries(snapshot["question"], snapshot)
    assert guidance == reading.build_ziwei_reading_guidance(snapshot)
    assert queries == reading.ziwei_book_queries(snapshot["question"], snapshot)
    assert snapshot == before


@pytest.mark.parametrize("suffix", [True, False])
def test_palace_names_with_or_without_suffix_produce_same_focused_queries(reading, snapshot, suffix):
    expected = reading.ziwei_book_queries(snapshot["question"], snapshot)
    if not suffix:
        summary = snapshot["tools"]["ziwei_analysis"]["summary"]
        summary["traditional"][0]["anchor"] = "夫妻"
        summary["traditional"][0]["palace"]["name"] = "夫妻"
        summary["derived"][0]["anchor"] = "夫妻"
        summary["derived"][0]["mappings"][0]["relative_palace"] = "福德"
    assert reading.ziwei_book_queries(snapshot["question"], snapshot) == expected
    assert "传统" in reading.build_ziwei_reading_guidance(snapshot)


def test_flat_flying_records_supply_only_actual_relevant_star_queries(reading, snapshot):
    summary = snapshot["tools"]["ziwei_analysis"]["summary"]
    summary["flying_stars"] = [
        {"source": "夫妻", "target": "交友", "star": "太阴", "mutagen": "科",
         "scope": "origin_palace_stem"},
        {"source": "官禄", "target": "兄弟", "star": "七杀", "mutagen": "忌",
         "scope": "origin_palace_stem"},
    ]
    queries = reading.ziwei_book_queries(snapshot["question"], snapshot)
    assert len(queries) <= 4
    joined = " ".join(queries)
    assert "太阴" in joined and "交友宫" in joined
    assert "七杀" not in joined
    assert "本轮失败" not in reading.build_ziwei_reading_guidance(snapshot)


def test_unavailable_status_rejects_stale_ready_rows(reading, snapshot):
    snapshot["tools"]["ziwei_analysis"]["summary"]["status"] = "unavailable"
    text = reading.build_ziwei_reading_guidance(snapshot)
    assert "不可用" in text and "天同" not in text
    assert reading.ziwei_book_queries(snapshot["question"], snapshot) == []
