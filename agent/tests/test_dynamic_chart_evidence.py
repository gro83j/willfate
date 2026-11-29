from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import fortune_agents.divination_snapshot as snapshot_module
from fortune_agents.chart_runtime import ChartRuntime
from fortune_agents.divination_snapshot import (
    _compact_tool_result,
    _coverage_for_qimen,
    build_divination_snapshot,
    enrich_profile_location,
    format_snapshot_for_prompt,
)
from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.temporal_scope import extract_temporal_scope
from test_ziwei_views import natal_fixture


NOW = datetime(2026, 8, 2, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
RANGE_NOW = datetime(2026, 8, 30, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai"))


def _combined_current_range_question() -> str:
    return (
        "[Local private journal summaries]\n"
        "旧记录日期：2026-06-09；旧记录范围：2026-05-30 至 2026-06-09。\n"
        "[Current user question]\n"
        "8月30日至9月30日"
    )


def _profile(with_coordinates: bool = True) -> dict:
    profile = {
        "profile_id": "fixture",
        "gender": "男",
        "birth_place": "fixture-city",
        "gregorian_birth": "1996年5月18日 14:20",
        "true_solar_time": "13:35",
    }
    if with_coordinates:
        profile.update({"latitude": 39.9042, "longitude": 116.4074, "birth_timezone": "Asia/Shanghai"})
    return profile


def _palace(index: int, name: str, sky: str, earth: str) -> dict:
    return {
        "宫名": name,
        "宫位序号": index,
        "宫位": f"{name}{index}",
        "宫位五行": "土",
        "方位": "测试方位",
        "八神": "值符" if index == 1 else "九地",
        "九星": "天心星" if index == 1 else "天任星",
        "八门": "开门" if index == 1 else "生门",
        "天盘天干": sky,
        "地盘天干": earth,
        "宫位状态": ["时空"] if index == 3 else (["驿马"] if index == 8 else []),
        "格局": ["测试格局"],
        "宫旺衰": "旺",
    }


def _qimen_fixture() -> dict:
    names = ["坎", "坤", "震", "巽", "中", "乾", "兑", "艮", "离"]
    skies = ["乙", "丙", "丁", "戊", "-", "己", "庚", "辛", "壬"]
    earths = ["戊", "乙", "丙", "丁", "己", "庚", "辛", "壬", "癸"]
    return {
        "基本信息": {
            "四柱": "甲子 丙寅 丁卯 甲辰",
            "值符": "天心星",
            "值使": "开门",
            "盘式": "转盘",
            "定局法": "拆补法",
        },
        "九宫盘": [_palace(index, names[index - 1], skies[index - 1], earths[index - 1]) for index in range(1, 10)],
        "空亡信息": {"日空": {"宫位": ["离9"]}, "时空": {"宫位": ["震3"]}},
        "驿马": {"地支": "寅", "宫位": "艮8"},
        "十干月令旺衰": {"乙": "死"},
        "全局格局": ["测试格局"],
    }


def _ziwei_fixture(target_date: str) -> dict:
    flow_month = "农历五月" if target_date < "2026-09-11" else "农历六月"
    scopes = [
        ("大限", "虚岁 35~44", "夫妻宫"),
        ("流年", "2026年", "财帛宫"),
        ("小限", "虚岁 38", "迁移宫"),
        ("流月", flow_month, "迁移宫"),
        ("流日", target_date, "福德宫"),
    ]
    return {
        "基本信息": {"目标日期": target_date, "五行局": "土五局"},
        "运限叠宫": [
            {
                "层次": scope,
                "时间段备注": note,
                "宫位索引": index,
                "干支": "丙午",
                "落入本命宫位": palace,
                "运限四化": ["天同[化禄]", "天机[化权]", "文昌[化科]", "廉贞[化忌]"],
                "十二宫重排": [
                    ['命宫','兄弟','夫妻','子女','财帛','疾厄','迁移','仆役','官禄','田宅','福德','父母'][(index-item) % 12]
                    for item in range(12)
                ],
            }
            for index, (scope, note, palace) in enumerate(scopes)
        ],
        "流年星曜": {"桃花/文星": ["流鸾(福德宫)"]},
        "岁前十二星": [f"岁前{item}" for item in range(12)],
        "将前十二星": [f"将前{item}" for item in range(12)],
    }


def _ziwei_auxiliary_fixture(name: str, arguments: dict):
    if name == 'ziwei':
        return natal_fixture(), ''
    if name == 'ziwei_flying_star':
        palaces = {p['宫位']: p for p in natal_fixture()['十二宫位']}
        return {'查询结果': [
            {'发射宫位': q['palace'], '发射宫干支': palaces[q['palace']]['干支'],
             '四化落宫': [{'四化': m, '星曜': s, '宫位': p} for m, s, p in
                         [('禄','武曲','夫妻'), ('权','紫微','命宫'), ('科','天府','福德'), ('忌','廉贞','迁移')]]}
            for q in arguments['queries']
        ]}, ''
    return None


def _astrology_fixture(target_datetime: str) -> dict:
    target_date = target_datetime[:10]
    day = int(target_date[-2:])
    orb = abs(day - 15) / 10 + 0.1
    return {
        "基础坐标": {
            "计算模式": "精准盘",
            "坐标": "39.9042, 116.4074",
            "本命时区": "Asia/Shanghai",
            "本命时刻": "1996-05-18 14:20:00",
            "流运时刻": target_datetime.replace("T", " "),
        },
        "命盘锚点": {
            "太阳": {"星座": "摩羯座", "黄经": "280°29 / 10°29", "宫位": "第9宫"},
            "上升": {"星座": "白羊座", "黄经": "24°13 / 24°13"},
        },
        "本命主星": [
            {"因素": "太阳", "星座": "摩羯座", "黄经": "280°29 / 10°29", "宫位": "第9宫"},
            {"因素": "金星", "星座": "水瓶座", "黄经": "306°15 / 6°15", "宫位": "第10宫"},
        ],
        "当前流运触发": [
            {"流运星体": "天王星", "星座": "双子座", "黄经": "65°41 / 5°41", "宫位": "第2宫"}
        ],
        "扩展信息": {
            "附加点与交点": [],
            "宫位宫头": [
                {"宫位": f"第{index}宫", "宫头星座": "白羊座", "宫头黄经": f"{index}°00 / {index}°00"}
                for index in range(1, 13)
            ],
            "完整相位矩阵": {
                "本命": [{"相位": "六合", "起点": "金星", "终点": "火星", "容许度": 1.2}],
                "流运": [
                    {
                        "相位": "三分",
                        "起点": "天王星",
                        "终点": "金星",
                        "容许度": orb,
                        "实际夹角": 120 - orb,
                    }
                ],
            },
        },
    }


_FAKE_RUNTIME_ENTRY = "X:/offline-fixture/taibu-runtime/node_modules/taibu-mcp/dist/index.js"
_FAKE_ENGINE_VERSIONS = {
    "taibu-mcp": "3.5.0",
    "taibu-core": "3.5.0",
    "iztro": "2.6.1",
    "package": "taibu-mcp@3.5.0",
}


def _mock_chart_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    # Offline boundary: do not inspect installed npm packages or launch Node.
    monkeypatch.setattr(snapshot_module, "resolve_chart_runtime", lambda: ChartRuntime(
        command="node", args=[_FAKE_RUNTIME_ENTRY],
        engine_versions=dict(_FAKE_ENGINE_VERSIONS), paths={"taibu-mcp": _FAKE_RUNTIME_ENTRY},
    ))
    monkeypatch.setattr(snapshot_module, "StdioMcpClient", _FakeMcpClient)


class _FakeMcpClient:
    def __init__(self, command, args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        if command != "node" or args != [_FAKE_RUNTIME_ENTRY]:
            pytest.fail("MCP must use the resolved local Node entry")

    def __enter__(self):  # type: ignore[no-untyped-def]
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
        return None


def test_temporal_scope_month_range_and_qimen_time_are_separate() -> None:
    scope = extract_temporal_scope("以2026年9月15日19时30分起局，看2026年9月8日至23日", now=NOW)

    assert scope["qimen"]["source"] == "explicit_cast_time"
    assert scope["qimen"]["iso"].startswith("2026-09-15T19:30:00")
    assert scope["forecast"]["start_date"] == "2026-09-08"
    assert scope["forecast"]["end_date"] == "2026-09-23"
    assert scope["forecast"]["sample_count"] == 16
    assert scope["forecast"]["precise_day_eligible"] is True


def test_current_question_range_ignores_old_journal_iso_dates() -> None:
    scope = extract_temporal_scope(_combined_current_range_question(), now=RANGE_NOW)

    assert scope["forecast"]["start_date"] == "2026-08-30"
    assert scope["forecast"]["end_date"] == "2026-09-30"
    assert scope["forecast"]["scan_mode"] == "daily"
    assert scope["forecast"]["sample_count"] == 32


def test_target_month_does_not_recast_qimen_without_explicit_cast_marker() -> None:
    scope = extract_temporal_scope("用奇门看2026年9月", now=NOW)

    assert scope["qimen"]["source"] == "query_time"
    assert scope["qimen"]["iso"].startswith("2026-08-02T09:30:00")
    assert scope["forecast"]["start_date"] == "2026-09-01"
    assert scope["forecast"]["end_date"] == "2026-09-30"
    assert scope["forecast"]["sample_count"] == 30


def test_short_range_without_year_is_marked_inferred() -> None:
    scope = extract_temporal_scope("看9月8日至23日", now=NOW)

    assert scope["forecast"]["start_date"] == "2026-09-08"
    assert scope["forecast"]["year_inferred"] is True
    assert scope["warnings"]


def test_chinese_month_and_vague_timing_are_distinguished() -> None:
    month_scope = extract_temporal_scope("看2026年九月的流月", now=NOW)
    vague_scope = extract_temporal_scope("什么时候比较容易认识人", now=NOW)

    assert month_scope["forecast"]["start_date"] == "2026-09-01"
    assert month_scope["forecast"]["sample_count"] == 30
    assert vague_scope["forecast"]["explicit"] is False
    assert vague_scope["forecast"]["start_date"] == "2026-08-02"


def test_long_range_uses_weekly_sampling_and_disables_day_precision() -> None:
    scope = extract_temporal_scope("看2027年的应期", now=NOW)

    assert scope["forecast"]["scan_mode"] == "weekly"
    assert scope["forecast"]["precise_day_eligible"] is False
    assert scope["warnings"]


def test_complete_weekly_dynamic_sampling_does_not_claim_coverage_is_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_call(client, name, arguments):  # type: ignore[no-untyped-def]
        auxiliary = _ziwei_auxiliary_fixture(name, arguments)
        if auxiliary is not None:
            return auxiliary
        if name == "ziwei_horoscope":
            return _ziwei_fixture(arguments["targetDate"]), ""
        if name == "astrology":
            return _astrology_fixture(arguments["transitDateTime"]), ""
        raise AssertionError(name)

    _mock_chart_runtime(monkeypatch)
    monkeypatch.setattr(snapshot_module, "_call_tool_raw", fake_call)

    snapshot = build_divination_snapshot(
        "用紫微和西占看2027年的应期",
        _profile(),
        moment=NOW,
    )

    assert snapshot["temporal_scope"]["forecast"]["scan_mode"] == "weekly"
    assert snapshot["coverage"]["dynamic"]["complete"] is True
    assert snapshot["coverage"]["timing"]["precise_window_supported"] is False
    assert any("按周采样" in warning for warning in snapshot["warnings"])
    assert not any("动态证据完整性未通过" in warning for warning in snapshot["warnings"])


def test_profile_location_enrichment_is_non_destructive() -> None:
    profile = {"birth_place": "西安", "latitude": 38.5, "custom": "keep"}
    enriched = enrich_profile_location(profile)

    assert enriched["latitude"] == 38.5
    assert enriched["longitude"] == 108.9398
    assert enriched["birth_timezone"] == "Asia/Shanghai"
    assert enriched["custom"] == "keep"
    assert "longitude" not in profile


def test_qimen_compaction_keeps_full_fields_and_derives_anchors() -> None:
    summary = _compact_tool_result("qimen", _qimen_fixture())
    coverage = _coverage_for_qimen(summary)

    assert coverage["complete"] is True
    assert summary["关键落宫"]["天盘乙奇宫"] == ["坎1"]
    assert summary["关键落宫"]["地盘乙奇宫"] == ["坤2"]
    assert summary["九宫盘"][2]["宫位状态"] == ["时空"]
    assert summary["空亡信息"]["时空"]["宫位"] == ["震3"]
    assert summary["驿马"]["宫位"] == "艮8"
    assert "关键落宫" in format_snapshot_for_prompt(
        {
            "source": "taibu-mcp",
            "tools": {"qimen": {"ok": True, "summary": summary}},
            "coverage": {"qimen": coverage},
        }
    )


def test_dynamic_range_calls_ziwei_and_astrology_for_every_day(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_call(client, name, arguments):  # type: ignore[no-untyped-def]
        calls.append((name, dict(arguments)))
        auxiliary = _ziwei_auxiliary_fixture(name, arguments)
        if auxiliary is not None:
            return auxiliary
        if name == "ziwei_horoscope":
            return _ziwei_fixture(arguments["targetDate"]), ""
        if name == "astrology":
            return _astrology_fixture(arguments["transitDateTime"]), ""
        raise AssertionError(name)

    _mock_chart_runtime(monkeypatch)
    monkeypatch.setattr(snapshot_module, "_call_tool_raw", fake_call)
    snapshot = build_divination_snapshot(
        "用紫微和西占看2026年9月8日至23日的应期",
        _profile(),
        moment=NOW,
    )

    assert snapshot["engine_versions"] == _FAKE_ENGINE_VERSIONS
    assert sum(1 for name, _ in calls if name == "ziwei_horoscope") == 16
    assert sum(1 for name, _ in calls if name == "astrology") == 16
    assert all(args["detailLevel"] == "full" for _, args in calls)
    astrology_args = next(args for name, args in calls if name == "astrology")
    ziwei_args = next(args for name, args in calls if name == "ziwei_horoscope")
    assert astrology_args["birthHour"] == 14
    assert astrology_args["birthMinute"] == 20
    assert ziwei_args["birthHour"] == 13
    assert ziwei_args["birthMinute"] == 35
    assert snapshot["coverage"]["ziwei_horoscope"]["complete"] is True
    assert snapshot["coverage"]["astrology"]["complete"] is True
    assert snapshot["coverage"]["timing"]["precise_window_supported"] is True
    assert len(snapshot["tools"]["ziwei_horoscope"]["summary"]["逐日流日"]) == 16
    assert snapshot["tools"]["ziwei_horoscope"]["summary"]["流月分段"]
    assert snapshot["tools"]["astrology"]["summary"]["流运行运相位窗口"]


def test_current_question_range_calls_dynamic_tools_for_all_32_dates(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_call(client, name, arguments):  # type: ignore[no-untyped-def]
        calls.append((name, dict(arguments)))
        auxiliary = _ziwei_auxiliary_fixture(name, arguments)
        if auxiliary is not None:
            return auxiliary
        if name == "ziwei_horoscope":
            return _ziwei_fixture(arguments["targetDate"]), ""
        if name == "astrology":
            return _astrology_fixture(arguments["transitDateTime"]), ""
        raise AssertionError(name)

    _mock_chart_runtime(monkeypatch)
    monkeypatch.setattr(snapshot_module, "_call_tool_raw", fake_call)

    snapshot = build_divination_snapshot(
        _combined_current_range_question(),
        _profile(),
        moment=RANGE_NOW,
    )

    assert sum(1 for name, _ in calls if name == "ziwei_horoscope") == 32
    assert sum(1 for name, _ in calls if name == "astrology") == 32
    assert snapshot["coverage"]["timing"]["precise_window_supported"] is True


def test_incomplete_dynamic_coverage_rebuilds_once_and_records_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []
    failed_once = False

    def fake_call(client, name, arguments):  # type: ignore[no-untyped-def]
        nonlocal failed_once
        calls.append((name, dict(arguments)))
        auxiliary = _ziwei_auxiliary_fixture(name, arguments)
        if auxiliary is not None:
            return auxiliary
        if name == "ziwei_horoscope":
            if not failed_once:
                failed_once = True
                return None, "temporary ziwei failure"
            return _ziwei_fixture(arguments["targetDate"]), ""
        if name == "astrology":
            return _astrology_fixture(arguments["transitDateTime"]), ""
        raise AssertionError(name)

    _mock_chart_runtime(monkeypatch)
    monkeypatch.setattr(snapshot_module, "_call_tool_raw", fake_call)

    snapshot = build_divination_snapshot(
        "用紫微和西占逐日看2026年9月8日至9日的应期",
        _profile(),
        moment=NOW,
    )

    assert sum(1 for name, _ in calls if name == "ziwei_horoscope") == 4
    assert sum(1 for name, _ in calls if name == "astrology") == 4
    assert snapshot["auto_repair_attempted"] is True
    assert snapshot["auto_repair_succeeded"] is True
    assert snapshot["coverage"]["timing"]["precise_window_supported"] is True
    assert any("自动重试一次" in warning and "覆盖完整" in warning for warning in snapshot["warnings"])


def test_complete_dynamic_coverage_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_call(client, name, arguments):  # type: ignore[no-untyped-def]
        calls.append((name, dict(arguments)))
        auxiliary = _ziwei_auxiliary_fixture(name, arguments)
        if auxiliary is not None:
            return auxiliary
        if name == "ziwei_horoscope":
            return _ziwei_fixture(arguments["targetDate"]), ""
        if name == "astrology":
            return _astrology_fixture(arguments["transitDateTime"]), ""
        raise AssertionError(name)

    _mock_chart_runtime(monkeypatch)
    monkeypatch.setattr(snapshot_module, "_call_tool_raw", fake_call)

    snapshot = build_divination_snapshot(
        "用紫微和西占逐日看2026年9月8日至9日的应期",
        _profile(),
        moment=NOW,
    )

    assert sum(1 for name, _ in calls if name == "ziwei_horoscope") == 2
    assert sum(1 for name, _ in calls if name == "astrology") == 2
    assert snapshot["auto_repair_attempted"] is False
    assert snapshot["auto_repair_succeeded"] is False


def test_failed_dynamic_auto_repair_stops_after_one_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_call(client, name, arguments):  # type: ignore[no-untyped-def]
        calls.append((name, dict(arguments)))
        auxiliary = _ziwei_auxiliary_fixture(name, arguments)
        if auxiliary is not None:
            return auxiliary
        if name == "ziwei_horoscope":
            return None, "persistent ziwei failure"
        if name == "astrology":
            return _astrology_fixture(arguments["transitDateTime"]), ""
        raise AssertionError(name)

    _mock_chart_runtime(monkeypatch)
    monkeypatch.setattr(snapshot_module, "_call_tool_raw", fake_call)

    snapshot = build_divination_snapshot(
        "用紫微和西占逐日看2026年9月8日至9日的应期",
        _profile(),
        moment=NOW,
    )

    assert sum(1 for name, _ in calls if name == "ziwei_horoscope") == 4
    assert sum(1 for name, _ in calls if name == "astrology") == 4
    assert snapshot["auto_repair_attempted"] is True
    assert snapshot["auto_repair_succeeded"] is False
    assert any("系统已自动重试一次" in warning and "工具仍失败" in warning for warning in snapshot["warnings"])


def test_reading_prompt_uses_dynamic_coverage_and_auto_repair_truthfully() -> None:
    prompt = LLMAnswerer._reading_framework_prompt()

    assert "禁止声称逐日扫描缺失" in prompt
    assert "系统已自动重试但工具仍失败" in prompt
    assert "禁止要求用户输入、重建或提供盘面" in prompt


def test_missing_coordinates_blocks_precise_astrology(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_call(client, name, arguments):  # type: ignore[no-untyped-def]
        auxiliary = _ziwei_auxiliary_fixture(name, arguments)
        if auxiliary is not None:
            return auxiliary
        assert name == "ziwei_horoscope"
        return _ziwei_fixture(arguments["targetDate"]), ""

    _mock_chart_runtime(monkeypatch)
    monkeypatch.setattr(snapshot_module, "_call_tool_raw", fake_call)
    snapshot = build_divination_snapshot("看2026年9月的应期", _profile(with_coordinates=False), moment=NOW)

    assert snapshot["tools"]["astrology"]["ok"] is False
    assert "经纬度" in snapshot["tools"]["astrology"]["error"]
    assert snapshot["coverage"]["timing"]["precise_window_supported"] is False
    assert any("不得输出窄日期窗口" in warning for warning in snapshot["warnings"])
