"""MCP boundary tests; all calculation fixtures are anonymous and in memory."""
from copy import deepcopy
import json

import pytest

import fortune_agents.divination_snapshot as ds
from fortune_agents.reading_evidence import chart_fact_text, snapshot_context_text
from test_dynamic_chart_evidence import NOW, _profile, _astrology_fixture, _mock_chart_runtime
from test_ziwei_views import natal_fixture, horoscope_fixture, flight_fixture


def full_horoscope():
    data = horoscope_fixture()
    year, month = data['运限叠宫']
    data['运限叠宫'] = [dict(deepcopy(year), 层次='大限'), deepcopy(year),
                       dict(deepcopy(year), 层次='小限'), deepcopy(month), dict(deepcopy(month), 层次='流日')]
    return data


def install(monkeypatch, *, natal_error='', flight_error='', invalid_layer=False, empty_horoscope=False):
    _mock_chart_runtime(monkeypatch)
    calls, clients = [], []
    class Client:
        def __init__(self, *a, **k): clients.append(self)
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(ds, 'StdioMcpClient', Client)
    def call(client, name, args):
        calls.append((name, deepcopy(args)))
        if name == 'ziwei': return (None, natal_error) if natal_error else (natal_fixture(), '')
        if name == 'ziwei_flying_star': return (None, flight_error) if flight_error else (flight_fixture(), '')
        if name == 'ziwei_horoscope':
            if empty_horoscope: return None, ''
            data = full_horoscope()
            if invalid_layer: data['运限叠宫'][1]['宫位索引'] = 8
            return data, ''
        if name == 'astrology': return _astrology_fixture(args['transitDateTime']), ''
        raise AssertionError(name)
    monkeypatch.setattr(ds, '_call_tool_raw', call)
    return calls, clients


def test_dual_views_and_corrected_labels_reach_final_prompt(monkeypatch):
    calls, clients = install(monkeypatch)
    snapshot = ds.build_divination_snapshot('紫微看婚恋', _profile(), moment=NOW, _auto_repair_allowed=False)
    analysis = snapshot['tools'].get('ziwei_analysis', {})
    assert analysis.get('ok') is True, 'formal Ziwei request must include computed dual views'
    assert analysis['summary']['status'] == 'ready'
    assert len(clients) == 1
    assert [n for n, _ in calls].count('ziwei') == 1
    assert [n for n, _ in calls].count('ziwei_flying_star') == 1
    month = snapshot['tools']['ziwei_horoscope']['summary']['流月分段'][0]['排盘']
    assert month['落入本命宫位'] == '田宅宫'
    assert month['宫位对应已核对'] is True
    prompt = chart_fact_text(None, snapshot)
    assert 'relative_palace' in prompt and 'natal_palace' in prompt and '天府' in prompt
    context = json.loads(snapshot_context_text(snapshot))
    assert context['ziwei_reading_guidance']
    assert '传统' in context['ziwei_reading_guidance'] and '转宫' in context['ziwei_reading_guidance']
    assert 'summary' not in context['tools']['ziwei_analysis']


def test_sixteen_days_reuse_one_natal_and_flying_call(monkeypatch):
    calls, clients = install(monkeypatch)
    snapshot = ds.build_divination_snapshot('紫微看2026年9月8日至23日婚恋', _profile(), moment=NOW, _auto_repair_allowed=False)
    names = [n for n, _ in calls]
    assert names.count('ziwei') == names.count('ziwei_flying_star') == 1
    assert names.count('ziwei_horoscope') == names.count('astrology') == 16
    assert len(clients) == 1
    assert snapshot['coverage']['ziwei_horoscope']['complete'] is True


def test_failed_natal_does_not_allow_false_corrected_palaces_or_date_gate(monkeypatch):
    install(monkeypatch, natal_error='ERR_NATAL_TEST')
    snapshot = ds.build_divination_snapshot('紫微看2026年9月8日婚恋', _profile(), moment=NOW, _auto_repair_allowed=False)
    assert snapshot['coverage']['ziwei_horoscope']['complete'] is False
    assert snapshot['coverage']['timing']['precise_window_supported'] is False
    assert snapshot['tools']['ziwei_analysis']['summary']['status'] == 'unavailable'
    assert 'ERR_NATAL_TEST' in ds.format_snapshot_for_prompt(snapshot)
    assert '落入本命宫位' not in json.dumps(snapshot['tools']['ziwei_horoscope']['summary'], ensure_ascii=False)


def test_bad_layer_mapping_fails_coverage_even_when_twelve_names_are_present(monkeypatch):
    install(monkeypatch, invalid_layer=True)
    snapshot = ds.build_divination_snapshot('紫微看2026年9月8日婚恋', _profile(), moment=NOW, _auto_repair_allowed=False)
    assert snapshot['coverage']['ziwei_horoscope']['complete'] is False
    assert '宫位对应' in str(snapshot['coverage']['ziwei_horoscope']['missing_fields'])


def test_flight_failure_keeps_two_views_and_reports_failure(monkeypatch):
    install(monkeypatch, flight_error='ERR_FLYING_TEST')
    snapshot = ds.build_divination_snapshot('紫微看婚恋', _profile(), moment=NOW, _auto_repair_allowed=False)
    summary = snapshot['tools'].get('ziwei_analysis', {}).get('summary', {})
    assert summary.get('status') == 'partial'
    assert summary['traditional'] and summary['derived'] and not summary['flying_stars']
    assert 'ERR_FLYING_TEST' in ds.format_snapshot_for_prompt(snapshot)


def test_missing_birth_information_has_explicit_unavailable_views(monkeypatch):
    snapshot = ds.build_divination_snapshot('紫微看婚恋', {}, moment=NOW, _auto_repair_allowed=False)
    assert snapshot['tools'].get('ziwei_analysis', {}).get('summary', {}).get('status') == 'unavailable'


def test_formal_retrieval_uses_real_view_terms_without_dumping_birth_data(monkeypatch):
    from fortune_agents.orchestrator import DestinyStudioAgentSystem
    install(monkeypatch)
    snapshot = ds.build_divination_snapshot('紫微看婚恋', _profile(), moment=NOW, _auto_repair_allowed=False)
    # Existing retrieval entry must accept and consume computed view context.
    import inspect
    assert 'divination' in inspect.signature(DestinyStudioAgentSystem._reading_retrieval_query).parameters
    query = DestinyStudioAgentSystem._reading_retrieval_query('紫微看婚恋', divination=snapshot)
    assert '宫位转换' in query and '夫妻宫' in query and '天府' in query
    assert 'birthYear' not in query and '1990' not in query and '十二宫位' not in query
    # Automatic dynamic Ziwei must not restrict a Bazi question's books to Ziwei.
    assert DestinyStudioAgentSystem._reading_retrieval_query('八字看婚恋', divination=snapshot) == '八字看婚恋'


@pytest.mark.parametrize('question', ['紫薇斗数看婚恋', '用转宫法看看婚恋', '用立太極看工作'])
def test_explicit_aliases_enter_ziwei_snapshot_path(question):
    assert ds.needs_divination_snapshot(question)
    assert 'ziwei_horoscope' in ds._selected_tools(question)


def test_confirmed_true_solar_time_is_not_corrected_a_second_time(monkeypatch):
    calls, _ = install(monkeypatch)
    ds.build_divination_snapshot('紫微看婚恋', _profile(), moment=NOW, _auto_repair_allowed=False)
    for name, args in calls:
        if name in {'ziwei', 'ziwei_flying_star', 'ziwei_horoscope'}:
            assert (args['birthHour'], args['birthMinute']) == (13, 35)
            assert 'longitude' not in args, 'Taibu would apply a second true-solar correction'


def test_full_confirmed_true_solar_date_keeps_cross_midnight_day(monkeypatch):
    calls, _ = install(monkeypatch)
    profile = {**_profile(), 'gregorian_birth':'2000-08-17 00:10', 'true_solar_time':'2000-08-16 23:20'}
    ds.build_divination_snapshot('紫微看婚恋', profile, moment=NOW, _auto_repair_allowed=False)
    natal = next(args for name, args in calls if name == 'ziwei')
    assert (natal['birthYear'], natal['birthMonth'], natal['birthDay'], natal['birthHour']) == (2000, 8, 16, 23)


def test_explicit_ziwei_prompt_does_not_force_bazi_as_its_main_method():
    from fortune_agents.llm_agent import LLMAnswerer
    text = LLMAnswerer._build_prompt('用紫微斗数解读婚恋', [], response_mode='reading')
    assert '明确指定紫微' in text
    assert '不得覆盖起盘事实和八字主干判断' not in text


def test_empty_horoscope_is_tool_failure_not_a_successful_sample(monkeypatch):
    install(monkeypatch, empty_horoscope=True)
    snapshot = ds.build_divination_snapshot('紫微看婚恋', _profile(), moment=NOW, _auto_repair_allowed=False)
    assert snapshot['ok'] is False
    assert snapshot['tools']['ziwei_horoscope']['ok'] is False
    assert snapshot['tools']['ziwei_horoscope']['sample_errors']
    assert snapshot['coverage']['ziwei_horoscope']['sample_count'] == 0
    assert snapshot['tools']['ziwei_analysis']['summary']['status'] == 'ready'
