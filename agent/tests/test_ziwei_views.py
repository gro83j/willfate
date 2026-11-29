"""Hand-checked palace coordinates; no personal profiles or model requests."""
from copy import deepcopy
import importlib

import pytest


def api():
    # Missing implementation is an explicit RED assertion, not a collection error.
    spec = importlib.util.find_spec('fortune_agents.ziwei_views')
    assert spec is not None, 'deterministic ziwei view adapter is not implemented'
    return importlib.import_module('fortune_agents.ziwei_views')


def natal_fixture():
    names = ['财帛', '子女', '夫妻', '兄弟', '命宫', '父母', '福德', '田宅', '官禄', '仆役', '迁移', '疾厄']
    branches = '寅卯辰巳午未申酉戌亥子丑'
    stems = '戊己庚辛壬癸甲乙丙丁戊己'
    stars = {2: '武曲', 4: '紫微', 6: '天府', 10: '廉贞'}
    return {'十二宫位': [
        {'宫位': n, '宫位索引': i, '干支': stems[i]+branches[i],
         '主星及四化': [{'星名': stars[i], '亮度': '庙'}] if i in stars else [],
         '辅星': [], '杂曜': []}
        for i, n in enumerate(names)
    ]}


def horoscope_fixture():
    return {'运限叠宫': [
        {'层次': '流年', '宫位索引': 4, '落入本命宫位': '财帛宫',
         '十二宫重排': ['财帛','子女','夫妻','兄弟','命宫','父母','福德','田宅','官禄','仆役','迁移','疾厄'],
         '运限四化': ['天同[化禄]', '天机[化权]', '文昌[化科]', '廉贞[化忌]']},
        {'层次': '流月', '宫位索引': 7, '落入本命宫位': '仆役宫',
         '十二宫重排': ['仆役','迁移','疾厄','财帛','子女','夫妻','兄弟','命宫','父母','福德','田宅','官禄'],
         '运限四化': ['天同[化禄]', '天机[化权]', '文昌[化科]', '廉贞[化忌]']},
    ]}


def test_repairs_natal_label_and_exposes_all_layer_coordinates_without_mutation():
    natal, raw = natal_fixture(), horoscope_fixture()
    before = deepcopy(raw)
    fixed = api().repair_horoscope_palaces(raw, natal)
    assert raw == before
    year, month = fixed['运限叠宫']
    assert year['落入本命宫位'] == '命宫'
    assert month['落入本命宫位'] == '田宅宫'
    assert year['宫位对应已核对'] is True
    spouse = next(p for p in month['十二宫对应'] if p['运限宫位'] == '夫妻')
    assert (spouse['宫位索引'], spouse['本命宫位'], spouse['地支']) == (5, '父母', '未')
    assert year['四化落宫'][-1] == {'四化': '忌', '星曜': '廉贞', '本命宫位': '迁移', '运限宫位': '迁移', '宫位索引': 10}


@pytest.mark.parametrize('damage', ['missing', 'duplicate_index', 'bad_branch', 'bad_order', 'noninteger'])
def test_bad_natal_data_cannot_produce_derived_claims(damage):
    raw = natal_fixture()
    if damage == 'missing': raw['十二宫位'].pop()
    if damage == 'duplicate_index': raw['十二宫位'][1]['宫位索引'] = 0
    if damage == 'bad_branch': raw['十二宫位'][1]['干支'] = '己子'
    if damage == 'bad_order':
        raw['十二宫位'][1]['宫位'], raw['十二宫位'][2]['宫位'] = raw['十二宫位'][2]['宫位'], raw['十二宫位'][1]['宫位']
    if damage == 'noninteger': raw['十二宫位'][1]['宫位索引'] = True
    analysis = api().build_ziwei_views('紫微看婚恋', raw)
    assert analysis['status'] == 'unavailable'
    assert analysis['traditional'] == analysis['derived'] == []
    assert analysis['warnings']
    fixed = api().repair_horoscope_palaces(horoscope_fixture(), raw)
    assert all(not p['宫位对应已核对'] and not p.get('落入本命宫位') for p in fixed['运限叠宫'])


def test_malformed_layer_is_not_repaired_by_guessing_from_array_zero():
    raw = horoscope_fixture()
    raw['运限叠宫'][0]['宫位索引'] = 8
    fixed = api().repair_horoscope_palaces(raw, natal_fixture())
    assert fixed['运限叠宫'][0]['宫位对应已核对'] is False
    assert not fixed['运限叠宫'][0].get('落入本命宫位')
    assert fixed['运限叠宫'][1]['宫位对应已核对'] is True


def test_marriage_derived_career_wealth_parents_are_correct_and_keep_stars():
    raw = natal_fixture()
    before = deepcopy(raw)
    result = api().build_ziwei_views('用紫微看看伴侣和婚姻', raw)
    assert result['traditional'][0]['anchor'] == '夫妻'
    view = result['derived'][0]
    assert view['anchor'] == '夫妻'
    m = {r['relative_palace']:r for r in view['mappings']}
    assert m['官禄']['natal_palace'] == '福德'
    assert m['财帛']['natal_palace'] == '迁移'
    assert m['父母']['natal_palace'] == '兄弟'
    assert m['官禄']['stars'][0]['name'] == '天府'
    assert [x['name'] for x in result['traditional'][0]['surrounding']] == ['官禄','迁移','福德']
    assert raw == before


def test_career_topic_does_not_default_to_spouse_and_journal_is_ignored():
    result = api().build_ziwei_views('[Local private journal summaries]\n我想恋爱\n[Current user question]\n紫微看事业发展', natal_fixture())
    assert [v['anchor'] for v in result['derived']] == ['官禄']
    m = {x['relative_palace']:x['natal_palace'] for x in result['derived'][0]['mappings']}
    assert m['财帛'] == '命宫'
    assert m['交友'] == '子女'
    assert m['田宅'] == '疾厄'


def test_no_topic_uses_bounded_relevant_views_not_recursive_144_palaces():
    result = api().build_ziwei_views('用紫微整体分析', natal_fixture())
    assert 1 <= len(result['derived']) <= 3
    assert all(len(v['mappings']) <= 4 and 'derived' not in v for v in result['derived'])


def test_missing_flights_preserves_views_but_not_claims_of_full_flying_evidence():
    result = api().build_ziwei_views('紫微看婚恋', natal_fixture(), flight_error='ERR_TOOL_FAILED')
    assert result['status'] == 'partial'
    assert result['traditional'] and result['derived']
    assert result['flying_stars'] == []
    assert any('ERR_TOOL_FAILED' in w for w in result['warnings'])


def flight_fixture():
    return {'查询结果':[{'发射宫位':'夫妻宫','发射宫干支':'庚辰','四化落宫':[
        {'四化':'禄','星曜':'武曲','宫位':'夫妻宫'},
        {'四化':'权','星曜':'紫微','宫位':'命宫'},
        {'四化':'科','星曜':'天府','宫位':'福德宫'},
        {'四化':'忌','星曜':'廉贞','宫位':'迁移宫'},
    ]}]}


def test_flight_targets_are_validated_against_natal_and_single_pass_queries():
    module = api()
    queries = module.ziwei_flying_queries('用紫微看婚恋')
    assert queries == [{'type':'mutagedPlaces','palace':'夫妻'}]
    good = module.build_ziwei_views('紫微看婚恋', natal_fixture(), flight_fixture())
    assert good['status'] == 'ready' and len(good['flying_stars']) == 4
    assert good['flying_stars'][0]['self_mutation'] is True
    bad = flight_fixture()
    bad['查询结果'][0]['四化落宫'][0]['宫位'] = '财帛宫'
    bad_result = module.build_ziwei_views('紫微看婚恋', natal_fixture(), bad)
    assert bad_result['status'] == 'partial'
    assert not bad_result['flying_stars']


def test_palace_name_aliases_are_accepted_without_duplicate_physical_palaces():
    raw = natal_fixture()
    raw['十二宫位'][9]['宫位'] = '交友宫'
    result = api().build_ziwei_views('紫微看工作', raw)
    assert result['traditional'] and result['derived']


@pytest.mark.parametrize('question,anchor', [('紫微看居住','田宅'), ('紫微看朋友','交友'),
    ('紫微看迁移','迁移'), ('紫微看兄弟','兄弟'), ('紫微看疾厄','疾厄')])
def test_other_explicit_palaces_do_not_fall_back_to_marriage(question, anchor):
    result = api().build_ziwei_views(question, natal_fixture())
    assert [v['anchor'] for v in result['derived']] == [anchor]


def test_self_reading_keeps_ming_as_traditional_and_fude_as_additional_perspective():
    result = api().build_ziwei_views('紫微看命宫性格', natal_fixture())
    assert result['traditional'][0]['anchor'] == '命宫'
    assert result['derived'][0]['anchor'] == '福德'
    assert api().ziwei_flying_queries('紫微看命宫性格') == [{'type':'mutagedPlaces','palace':'福德'}]
