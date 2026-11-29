from copy import deepcopy

import pytest

from fortune_agents.bazi_reasoning import build_bazi_reasoning, bazi_book_terms


def compact_chart():
    return {'profile_fact_only':True,'day_master':'甲',
            'pillars':{key:{'ganzhi':gz} for key,gz in zip(('year','month','day','time'),('甲子','丙寅','甲辰','己巳'))}}


@pytest.mark.parametrize('strings',[False,True])
def test_confirmed_compact_pillars_are_not_falsely_reported_as_conflicts(strings):
    payload=compact_chart()
    if strings: payload['pillars']={k:v['ganzhi'] for k,v in payload['pillars'].items()}
    original=deepcopy(payload)
    result=build_bazi_reasoning(payload,'八字婚恋')
    assert result['coverage']['natal']
    assert result['facts']['pillars']['month']['hide_gan']==['甲','丙','戊']
    terms=' '.join(bazi_book_terms(result))
    assert '甲日' in terms and '寅月' in terms
    assert result['facts']['input_format']=='confirmed_compact'
    assert not any('矛盾' in warning for warning in result['warnings'])
    assert result['timing']['status']=='unavailable'  # No birth input, no invented luck cycle.
    assert payload==original


@pytest.mark.parametrize('field,value',[('gan','乙'),('zhi','丑'),('hide_gan',['甲'])])
def test_actual_supplied_conflicts_are_never_overwritten(field,value):
    payload=compact_chart()
    payload['pillars']['year'][field]=value
    result=build_bazi_reasoning(payload,'八字婚恋')
    assert not result['coverage']['natal']
    assert result['warnings']


def test_untrusted_incomplete_engine_output_stays_unavailable():
    payload=compact_chart()
    payload.pop('profile_fact_only')
    assert not build_bazi_reasoning(payload,'八字婚恋')['coverage']['natal']
