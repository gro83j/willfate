import importlib
from types import SimpleNamespace

import pytest

from fortune_agents.orchestrator import DestinyStudioAgentSystem


def module():
    return importlib.import_module('fortune_agents.conversation_lookup')


QUESTION='我记得之前说过那个女生的八字，她是乙木，属猪，八字在历史里面有，你找一下。'
PILLARS='乙亥 戊寅 乙卯 辛巳'


def row(content, *, owner='user:primary', role='user', id='1', **extra):
    return {'id':id,'owner_subject_id':owner,'role':role,'content':content,
            'source':'conversation','date':'2026-08-30',**extra}


@pytest.mark.parametrize('question,kind',[
    (QUESTION,'history_lookup'),
    ('从以前的聊天记录找她的出生时间','history_lookup'),
    ('查下历史里我的四柱是什么','history_lookup'),
    ('找出她的历史八字，再分析我们的婚恋','history_then_reading'),
    ('不要查历史，直接分析我的八字桃花','normal'),
    ('结合八字看我的感情，她前几天联系了我','normal'),
    ('给她排八字看看事业','third_party_reading'),
    ('我未来的伴侣是什么样','normal'),
    ('我记得我的八字，请分析今年事业','normal'),
    ('请分析我妹妹的八字','third_party_reading'),
])
def test_task_is_distinct_from_sticky_fortune_mode(question,kind):
    assert module().classify_request(question)['kind']==kind


def test_followup_inherits_only_explicitly_supplied_recent_lookup():
    assert module().classify_request('继续找一下', [QUESTION])['kind']=='history_lookup'
    assert module().classify_request('现在看我的事业', [QUESTION])['kind']=='normal'
    assert module().classify_request('继续找一下', [])['kind']=='normal'
    resumed=module().classify_request('就是她，继续分析', [QUESTION])
    assert resumed['kind']=='third_party_reading' and resumed['history_context']
    assert module().classify_request('继续分析', ['现在看我的事业',QUESTION])['kind']=='normal'


def test_lookup_returns_original_history_not_a_book_or_owner_chart():
    result=module().lookup_payload(QUESTION,[row('那个属猪乙木女生的四柱是 '+PILLARS)],owner_subject_id='user:primary')
    assert PILLARS in result['reply']
    assert result['lookup']['status']=='found'
    assert result['chart'] is None and result['divination'] is None
    assert not result['book_evidence']['required']
    assert result['llm']['used']=='local-history'
    assert result['references'][0]['type']=='history'


def test_accounts_deleted_rows_and_primary_pillars_are_not_mixed():
    records=[row('她属猪乙木，四柱 '+PILLARS,owner='user:002'),
             row('她属猪乙木，四柱 '+PILLARS,id='deleted',deleted=True),
             row('我本人的四柱为甲子 丙寅 甲辰 己巳；那个女生属猪乙木。',id='own')]
    result=module().lookup_payload(QUESTION,records,owner_subject_id='user:primary')
    assert result['lookup']['status'] in {'partial','not_found'}
    assert not any(item.get('pillars') for item in result['lookup']['matches'])
    assert PILLARS not in result['reply']


def test_owner_chart_with_the_same_stem_and_zodiac_still_is_not_her_chart():
    result=module().lookup_payload(QUESTION,[row('我本人的四柱是 '+PILLARS)],owner_subject_id='user:primary')
    assert result['lookup']['status']=='not_found'
    assert PILLARS not in result['reply']


def test_hints_alone_do_not_assign_an_unattributed_chart_to_a_third_party():
    result=module().lookup_payload(QUESTION,[row('四柱记录：'+PILLARS)],owner_subject_id='user:primary')
    assert result['lookup']['status']=='not_found'


def test_graph_linked_history_requires_live_source_confirmation():
    result=module().lookup_payload(QUESTION,[row('她属猪乙木，八字 '+PILLARS,requires_active_graph=True)],owner_subject_id='user:primary')
    assert result['lookup']['status']=='not_found'


def test_conflicting_full_charts_are_separate_and_need_confirmation():
    records=[row('那个女生属猪乙木，八字 '+PILLARS),
             row('那位女生属猪乙木，八字 己亥 丙寅 乙未 辛巳',id='2')]
    result=module().lookup_payload(QUESTION,records,owner_subject_id='user:primary')
    assert result['lookup']['status']=='ambiguous'
    assert result['lookup']['needs_confirmation']
    assert len(result['lookup']['matches'])==2


def test_model_only_memory_is_not_promoted_to_confirmed_birth_data():
    result=module().lookup_payload(QUESTION,[row('她可能是 '+PILLARS,role='assistant')],owner_subject_id='user:primary')
    assert result['lookup']['needs_confirmation']
    assert '旧答复' in result['reply'] and '未核实' in result['reply']


def test_missing_history_and_mixed_intent_never_fake_a_formal_reading():
    result=module().lookup_payload('找出她的历史八字，再分析婚恋',[],owner_subject_id='user:002')
    assert result['lookup']['status']=='not_found'
    assert result['support']['deferred_task']=='formal_reading'
    assert not result['book_evidence']['required']
    assert 'formal_generation_unverified' not in str(result)
    assert '没找到' in result['reply']


@pytest.mark.parametrize('subject',['user:primary','user:002'])
def test_core_history_dispatch_never_calls_books_charts_or_model(subject):
    system=object.__new__(DestinyStudioAgentSystem)
    def forbidden(*a,**k): raise AssertionError('lookup invoked reading pipeline')
    system.book_vector_client=SimpleNamespace(health_check=forbidden)
    system._generate_bazi_chart=forbidden
    system.answerer=SimpleNamespace(generate=forbidden)
    response=system.ask(QUESTION,subject_id=subject,force_mode='reading',
                        history_records=[row('她属猪乙木，四柱 '+PILLARS,owner=subject)])
    assert PILLARS in response.reply and not response.book_evidence['required']


def test_core_does_not_use_owners_chart_for_incomplete_third_party_reading():
    system=object.__new__(DestinyStudioAgentSystem)
    def forbidden(*a,**k): raise AssertionError('owner profile accessed for another person')
    system.get_profile=forbidden
    system.book_vector_client=SimpleNamespace(health_check=forbidden)
    response=system.ask('给她排八字看看事业',subject_id='user:primary',force_mode='reading')
    assert response.chart is None
    assert response.support['request_intent']=='third_party_reading'
    assert response.support['needs_subject_confirmation']


def test_own_history_lookup_does_not_return_someone_elses_chart():
    result=module().lookup_payload('查历史中我的八字',[
        row('那个女生的八字是 '+PILLARS),
        row('我本人的四柱为甲子 丙寅 甲辰 己巳',id='own'),
    ],owner_subject_id='user:primary')
    assert PILLARS not in result['reply']
    assert '甲子 丙寅 甲辰 己巳' in result['reply']


def test_complete_explicit_third_party_uses_temporary_target_not_owner_profile():
    from fortune_agents.interpretation_contract import InterpretationContract
    system=object.__new__(DestinyStudioAgentSystem)
    system.interpretation_contract=InterpretationContract()
    system.book_vector_client=SimpleNamespace(health_check=lambda:SimpleNamespace(to_dict=lambda:{}))
    system.get_profile=lambda *a,**k:pytest.fail('owner profile must not be read')
    captured={}
    class AtChart(Exception): pass
    def chart(profile,**kwargs):
        captured.update(profile=profile,kwargs=kwargs)
        raise AtChart()
    system._generate_bazi_chart=chart
    with pytest.raises(AtChart):
        system.ask('给她排八字，出生1995年2月3日10:00，女，出生地上海',subject_id='user:002',force_mode='reading')
    assert captured['profile']['gregorian_birth']=='1995-02-03 10:00'
    assert captured['profile']['profile_id'].startswith('other:user:002:')
    assert not captured['kwargs']['persist_cache']


@pytest.mark.parametrize('owner,should_use',[('user:primary',True),('user:002',False)])
def test_confirmed_history_handoff_is_request_local_and_owner_scoped(owner,should_use):
    from fortune_agents.interpretation_contract import InterpretationContract
    system=object.__new__(DestinyStudioAgentSystem)
    system.interpretation_contract=InterpretationContract()
    system.book_vector_client=SimpleNamespace(health_check=lambda:SimpleNamespace(to_dict=lambda:{}))
    system.get_profile=lambda *a,**k:pytest.fail('owner profile must not substitute for history subject')
    class AtChart(Exception): pass
    captured={}
    def chart(profile,**kw):
        captured.update(profile)
        raise AtChart()
    system._generate_bazi_chart=chart
    args=dict(subject_id='user:primary',force_mode='reading',retrieval_context=[QUESTION],
              resolved_subject={'owner_subject_id':owner,'source':'user_history','bazi':PILLARS,'gender':'女'})
    if should_use:
        with pytest.raises(AtChart): system.ask('就是她，继续分析',**args)
        assert captured['bazi']==PILLARS and captured['four_pillars_only']
    else:
        result=system.ask('就是她，继续分析',**args)
        assert result.chart is None and result.support['needs_subject_confirmation']


def test_four_pillars_history_does_not_invent_birth_time_to_build_natal_facts():
    system=object.__new__(DestinyStudioAgentSystem)
    profile={'bazi':PILLARS,'four_pillars_only':True,'gender':'女'}
    chart=system._generate_bazi_chart(profile,allow_cache=False,persist_cache=False)
    assert chart['ok'] and chart['partial']
    assert not chart.get('date') and not chart.get('time')
    assert chart['payload']['day_master']=='乙'


@pytest.mark.parametrize('question', [
    '我朋友的八字：乙亥 戊寅 乙卯 辛巳，请分析事业',
    '她的四柱是乙亥、戊寅、乙卯、辛巳，请分析事业',
    '她的八字是乙亥戊寅乙卯辛巳，请分析事业',
    '朋友的八字：年柱乙亥，月柱戊寅，日柱乙卯，时柱辛巳',
    '朋友的八字：坤造 乙亥 戊寅 乙卯 辛巳',
])
def test_current_third_party_pillars_are_sufficient_for_natal_fact_analysis(question):
    system = object.__new__(DestinyStudioAgentSystem)
    profile = system._profile_from_question(question, {'subject_id': 'other:friend', 'display_name': '朋友'})

    assert profile.get('bazi') == PILLARS
    assert profile.get('four_pillars_only') is True


@pytest.mark.parametrize('question', [
    '朋友的八字：甲丑 戊寅 乙卯 辛巳',
    '朋友的八字：乙亥 戊寅 乙卯',
    '她的八字先不确定，大运是乙亥 戊寅 乙卯 辛巳',
    '朋友的八字可能是乙亥 戊寅 乙卯 辛巳，也可能是甲子 丙寅 丁卯 甲辰',
])
def test_invalid_incomplete_or_ambiguous_input_is_not_promoted_to_four_pillars(question):
    system = object.__new__(DestinyStudioAgentSystem)
    profile = system._profile_from_question(question, {'subject_id': 'other:friend'})

    assert not profile.get('bazi')
    assert not profile.get('four_pillars_only')


@pytest.mark.parametrize('owner', ['user:primary', 'user:002'])
@pytest.mark.parametrize('wrapped', [False, True])
def test_current_friend_pillars_enter_chart_pipeline_without_owner_profile(owner, wrapped):
    from fortune_agents.interpretation_contract import InterpretationContract

    system = object.__new__(DestinyStudioAgentSystem)
    system.interpretation_contract = InterpretationContract()
    system.book_vector_client = SimpleNamespace(health_check=lambda: SimpleNamespace(to_dict=lambda: {}))
    system.get_profile = lambda *a, **k: pytest.fail('requester profile accessed for friend reading')
    system._store_bazi_chart_cache = lambda *a, **k: pytest.fail('friend chart written into requester cache')
    captured = {}

    class AtChart(Exception):
        pass

    def chart(profile, **kwargs):
        captured.update(profile=profile, kwargs=kwargs,
                        chart=DestinyStudioAgentSystem._generate_bazi_chart(system, profile, **kwargs))
        raise AtChart()

    system._generate_bazi_chart = chart
    question = '我朋友的八字：乙亥、戊寅、乙卯、辛巳，请看事业'
    if wrapped:
        question = '历史背景：我本人的八字是甲子 丙寅 丁卯 甲辰\n[Current user question]\n' + question
    with pytest.raises(AtChart):
        system.ask(question, subject_id=owner, force_mode='reading')

    profile = captured['profile']
    fact_chart = captured['chart']
    assert profile['profile_id'].startswith('other:' + owner + ':')
    assert profile['bazi'] == PILLARS
    assert captured['kwargs']['persist_cache'] is False
    assert fact_chart['ok'] and fact_chart['partial']
    assert fact_chart['source'] == 'current_question_bazi_facts'
    assert fact_chart['payload']['pillars']['day']['ganzhi'] == '乙卯'
    assert fact_chart['payload']['day_master'] == '乙'
    assert not fact_chart['date'] and not fact_chart['time']
    assert not fact_chart['payload']['yun']['dayun']


def test_current_friend_pillars_take_priority_over_previous_history_handoff():
    from fortune_agents.interpretation_contract import InterpretationContract

    system = object.__new__(DestinyStudioAgentSystem)
    system.interpretation_contract = InterpretationContract()
    system.book_vector_client = SimpleNamespace(health_check=lambda: SimpleNamespace(to_dict=lambda: {}))
    system.get_profile = lambda *a, **k: pytest.fail('owner chart must not be used')
    captured = {}

    class AtChart(Exception):
        pass

    def chart(profile, **kwargs):
        captured.update(profile)
        raise AtChart()

    system._generate_bazi_chart = chart
    with pytest.raises(AtChart):
        system.ask('她的八字是甲子 丙寅 丁卯 甲辰，请分析事业', subject_id='user:primary', force_mode='reading',
                   resolved_subject={'owner_subject_id': 'user:primary', 'source': 'user_history',
                                     'bazi': PILLARS, 'gender': '女'})

    assert captured['bazi'] == '甲子 丙寅 丁卯 甲辰'
    assert captured['source'] == 'current_question_unpersisted'


def test_current_owners_chart_is_not_reassigned_to_an_unspecified_friend():
    system = object.__new__(DestinyStudioAgentSystem)
    system.get_profile = lambda *a, **k: pytest.fail('owner chart must not be accessed')
    system.book_vector_client = SimpleNamespace(health_check=lambda: pytest.fail('ambiguous request entered reading'))
    result = system.ask('我本人的八字是甲子 丙寅 丁卯 甲辰，请分析她的八字',
                        subject_id='user:primary', force_mode='reading')

    assert result.chart is None
    assert result.support['needs_subject_confirmation']


@pytest.mark.parametrize('question', [
    '她的八字是甲丑 戊寅 乙卯 辛巳，请分析',
    '她的八字是乙亥 戊寅 乙卯，请分析',
    '她的八字是乙亥 戊寅 乙卯 辛巳或甲子 丙寅 丁卯 甲辰，请分析',
])
def test_bad_current_pillars_are_not_replaced_with_a_previous_history_chart(question):
    from fortune_agents.interpretation_contract import InterpretationContract

    system = object.__new__(DestinyStudioAgentSystem)
    system.interpretation_contract = InterpretationContract()
    system.get_profile = lambda *a, **k: pytest.fail('owner chart must not be accessed')
    system.book_vector_client = SimpleNamespace(health_check=lambda: pytest.fail('invalid current chart entered reading'))
    result = system.ask(question, subject_id='user:primary', force_mode='reading',
                        resolved_subject={'owner_subject_id': 'user:primary', 'source': 'user_history',
                                          'bazi': PILLARS, 'gender': '女'})

    assert result.chart is None
    assert result.support['needs_subject_confirmation']


def test_current_four_pillars_are_not_recalculated_by_external_birth_tools(monkeypatch):
    from fortune_agents.chart_verifier import ChartVerifier

    system = object.__new__(DestinyStudioAgentSystem)
    profile = {'bazi': PILLARS, 'four_pillars_only': True, 'source': 'current_question_unpersisted'}
    chart = system._generate_bazi_chart(profile, allow_cache=False, persist_cache=False)
    monkeypatch.setenv('DESTINY_MCP_AUTO_VERIFY', 'true')
    verifier = ChartVerifier(settings=None)
    monkeypatch.setattr(verifier, '_run_cantian_bazi', lambda *a, **k: pytest.fail('manual pillars sent to birth-date chart generator'))
    monkeypatch.setattr(verifier, '_run_taibu_bazi', lambda *a, **k: pytest.fail('manual pillars were recalculated'))

    result = verifier.verify_bazi_chart(chart, profile, question='朋友的八字看事业')

    assert result['ok'] is True
    assert result['status'] == 'provided_four_pillars'
    assert result['facts']['pillar_text'] == PILLARS
    assert result['facts']['local_engine'] == 'user_provided_four_pillars'
    assert not result['facts']['date'] and not result['facts']['time']
    assert result['mcp_checks'] == []
