from __future__ import annotations

import subprocess

import pytest

import fortune_agents.divination_snapshot as divination_snapshot_module
from fortune_agents.chart_runtime import ChartRuntime

from fortune_agents.confirmed_charts import (
    CONFIRMED_CHART_PROFILE_KEY,
    build_confirmed_chart_profile,
    cached_astrology_tool_result,
    confirmed_chart_needs_refresh,
    get_cached_bazi_chart,
)
from fortune_agents.divination_snapshot import _selected_tools, build_divination_snapshot, needs_divination_snapshot
from fortune_agents.orchestrator import DestinyStudioAgentSystem


def _profile() -> dict:
    return {
        "profile_id": "primary",
        "name": "林知行",
        "gender": "男",
        "birth_place": "西安",
        "gregorian_birth": "1996 年 5 月 18 日 14:20",
        "true_solar_time": "14:20",
        "bazi": "丙子 癸巳 乙卯 癸未",
    }


def _legacy_memories() -> list[dict]:
    return [
        {
            "id": 493,
            "kind": "profile_fact",
            "source": "user_supplied_ziwei_astrology_2026-05-14",
            "tags": "personal,ziwei,astrology,profile,chart,fact,reading",
            "content": (
                "用户补充可作为后续解盘引用的紫微斗数命盘事实："
                "命宫天机庙3-12戊戌，太阳旺、太阴庙。"
                "夫妻宫天同平23-32丙申，"
                "天梁庙、文曲旺。"
            ),
        },
        {
            "id": 499,
            "kind": "decision",
            "source": "user_direct_2026-05-14",
            "tags": "ziwei,true_solar_time,weishi,chart_rule",
            "content": "true_solar_time: 14:20; clock_time: 14:20; Wei hour / \u672a\u65f6.",
        },
        {
            "id": 494,
            "kind": "profile_fact",
            "source": "user_supplied_ziwei_astrology_2026-05-14",
            "tags": "personal,western_astrology,natal_chart,profile,chart,fact,reading",
            "content": (
                "用户补充可作为后续解盘引用的西占星盘事实："
                "太阳金牛8宫，月亮金牛9宫，"
                "上升处女1宫，水星金牛8宫，"
                "天顶双子10宫。"
            ),
        },
        {
            "id": 500,
            "kind": "profile",
            "source": "user_direct_2026-05-14",
            "tags": "western_astrology,natal_chart,houses,planets,astro_fields",
            "content": "????????????????????????????????",
        },
    ]


def test_confirmed_chart_profile_promotes_legacy_ziwei_and_astrology() -> None:
    profile = _profile()
    confirmed = build_confirmed_chart_profile(profile, _legacy_memories())

    assert confirmed["status"] == "ready"
    assert confirmed["source_memory_ids"]["ziwei"] == [493, 499]
    assert confirmed["source_memory_ids"]["astrology"] == [494, 500]
    assert confirmed["ziwei"]["status"] == "confirmed_legacy_facts"
    assert confirmed["ziwei"]["true_solar_time"] == "14:20"
    assert confirmed["ziwei"]["birth_time_rule"] in {"Wei hour", "\u672a\u65f6"}
    assert {item["name"] for item in confirmed["ziwei"]["palaces"]} >= {
        "\u547d\u5bab",
        "\u592b\u59bb\u5bab",
    }
    assert confirmed["astrology"]["status"] == "confirmed_legacy_facts"
    assert "太阳金牛8宫" in confirmed["astrology"]["placements"]
    assert 500 in confirmed["astrology"]["legacy_unparsed_memory_ids"]
    assert confirmed["missing_report"]["profile_missing"] == []


def test_confirmed_chart_profile_refreshes_only_when_sources_or_profile_change() -> None:
    profile = _profile()
    profile[CONFIRMED_CHART_PROFILE_KEY] = build_confirmed_chart_profile(profile, _legacy_memories())

    assert confirmed_chart_needs_refresh(profile, _legacy_memories()) is False

    changed = dict(profile)
    changed["true_solar_time"] = "14:50"
    assert confirmed_chart_needs_refresh(changed, _legacy_memories()) is True


def test_user_confirmed_ziwei_survives_source_refresh() -> None:
    profile = _profile()
    existing = build_confirmed_chart_profile(profile, _legacy_memories())
    existing["ziwei"] = {
        "status": "confirmed_user_image",
        "user_confirmed": True,
        "source_memory_ids": [493],
        "clock_time": "14:20",
        "palaces": [{"name": "\u547d\u5bab", "facts": "\u7528\u6237\u786e\u8ba4\u56fe\u7247\u76d8"}],
        "summary": "\u7528\u6237\u786e\u8ba4\u7d2b\u5fae\u56fe\u7247\u76d8",
    }
    memories = _legacy_memories() + [
        {
            "id": 777,
            "kind": "profile_fact",
            "source": "later_ziwei_import",
            "tags": "ziwei",
            "content": "\u7d2b\u5fae\u6597\u6570\u65b0\u6765\u6e90\uff0c\u4f46\u4e0d\u5e94\u8986\u76d6\u7528\u6237\u786e\u8ba4\u76d8\u3002",
        }
    ]

    refreshed = build_confirmed_chart_profile(profile, memories, existing=existing)

    assert refreshed["ziwei"]["status"] == "confirmed_user_image"
    assert refreshed["ziwei"]["clock_time"] == "14:20"
    assert refreshed["ziwei"]["palaces"] == existing["ziwei"]["palaces"]
    assert 777 in refreshed["ziwei"]["source_memory_ids"]


def test_xingpan_routes_to_reading_and_astrology_snapshot() -> None:
    question = "\u661f\u76d8"

    assert DestinyStudioAgentSystem._is_reading_request(question, has_image=False) is True
    assert needs_divination_snapshot(question) is True
    assert _selected_tools(question) == ["astrology"]


def test_multi_method_query_requests_qimen_and_astrology() -> None:
    question = "\u516b\u5b57\u7d2b\u5fae\u5947\u95e8\u9041\u7532\u661f\u76d8"

    assert DestinyStudioAgentSystem._is_reading_request(question, has_image=False) is True
    assert needs_divination_snapshot(question) is True
    assert _selected_tools(question) == ["qimen", "ziwei_horoscope", "astrology"]


def test_cached_bazi_chart_prevents_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    profile = _profile()
    chart = {
        "ok": True,
        "source": "unit-test",
        "date": "1996-05-18",
        "time": "14:20",
        "gender": "male",
        "payload": {"pillars": {}},
        "preview": "{}",
    }
    confirmed = build_confirmed_chart_profile(profile, _legacy_memories())
    confirmed["bazi"]["chart"] = chart
    profile[CONFIRMED_CHART_PROFILE_KEY] = confirmed

    def fail_run(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("subprocess.run should not be called on cache hit")

    monkeypatch.setattr(subprocess, "run", fail_run)
    system = DestinyStudioAgentSystem.__new__(DestinyStudioAgentSystem)

    cached = system._generate_bazi_chart(profile, allow_cache=True)

    assert cached is not None
    assert cached["ok"] is True
    assert cached["cache_hit"] is True
    assert get_cached_bazi_chart(profile)["cache_hit"] is True  # type: ignore[index]


def _astrology_fixture(target: str) -> dict:
    return {
        "基础坐标": {
            "计算模式": "精准盘",
            "出生地": "西安",
            "坐标": "34.3416, 108.9398",
            "本命时区": "Asia/Shanghai",
            "本命时刻": "1996-05-18 14:20:00",
            "流运时刻": target.replace("T", " "),
            "黄道体系": "Tropical",
            "宫制": "Placidus",
        },
        "命盘锚点": {
            "太阳": {"星座": "金牛座", "黄经": "34°00 / 4°00", "宫位": "第8宫"},
            "月亮": {"星座": "金牛座", "黄经": "40°00 / 10°00", "宫位": "第9宫"},
            "上升": {"星座": "处女座", "黄经": "150°00 / 0°00"},
        },
        "本命主星": [
            {"因素": "太阳", "星座": "金牛座", "黄经": "34°00 / 4°00", "宫位": "第8宫"},
            {"因素": "月亮", "星座": "金牛座", "黄经": "40°00 / 10°00", "宫位": "第9宫"},
            {"因素": "水星", "星座": "金牛座", "黄经": "45°00 / 15°00", "宫位": "第8宫"},
        ],
        "当前流运触发": [
            {"流运星体": "木星", "星座": "狮子座", "黄经": "136°00 / 16°00", "宫位": "第11宫"}
        ],
        "扩展信息": {
            "附加点与交点": [],
            "宫位宫头": [
                {"宫位": f"第{index}宫", "宫头星座": "白羊座", "宫头黄经": f"{index}°00 / {index}°00"}
                for index in range(1, 13)
            ],
            "完整相位矩阵": {
                "本命": [{"相位": "合相", "起点": "太阳", "终点": "水星", "容许度": 1.2}],
                "流运": [{"相位": "三分", "起点": "木星", "终点": "金星", "容许度": 0.8}],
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


class _FakeMcpClient:
    def __init__(self, command, args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        if command != "node" or args != [_FAKE_RUNTIME_ENTRY]:
            pytest.fail("MCP must use the resolved local Node entry")

    def __enter__(self):  # type: ignore[no-untyped-def]
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
        return None


def test_cached_astrology_is_baseline_and_dynamic_tool_still_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    profile = _profile()
    profile[CONFIRMED_CHART_PROFILE_KEY] = build_confirmed_chart_profile(profile, _legacy_memories())
    seen_arguments: list[dict] = []

    def fake_call(client, name, arguments):  # type: ignore[no-untyped-def]
        assert name == "astrology"
        seen_arguments.append(dict(arguments))
        return _astrology_fixture(arguments["transitDateTime"]), ""

    # Offline boundary: installed runtime metadata is covered by the integration lane.
    monkeypatch.setattr(divination_snapshot_module, "resolve_chart_runtime", lambda: ChartRuntime(
        command="node", args=[_FAKE_RUNTIME_ENTRY],
        engine_versions=dict(_FAKE_ENGINE_VERSIONS), paths={"taibu-mcp": _FAKE_RUNTIME_ENTRY},
    ))
    monkeypatch.setattr(divination_snapshot_module, "StdioMcpClient", _FakeMcpClient)
    monkeypatch.setattr(divination_snapshot_module, "_call_tool_raw", fake_call)

    cached = cached_astrology_tool_result(profile, "\u661f\u76d8")
    snapshot = build_divination_snapshot("\u661f\u76d8", profile)

    assert cached is not None
    assert snapshot["engine_versions"] == _FAKE_ENGINE_VERSIONS
    assert snapshot["tools_requested"] == ["astrology"]
    assert snapshot["tools"]["astrology"]["ok"] is True
    assert snapshot["tools"]["astrology"]["confirmed_natal_baseline"] is not None
    assert seen_arguments
    assert seen_arguments[0]["birthHour"] == 14
    assert seen_arguments[0]["birthMinute"] == 20
    assert seen_arguments[0]["detailLevel"] == "full"
    assert snapshot["coverage"]["astrology"]["complete"] is True
