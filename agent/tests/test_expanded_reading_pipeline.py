"""Anonymous full request path with a fake model and real local analysis."""
import json
from types import SimpleNamespace

import pytest

from fortune_agents.config import Settings
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.temporal_scope import extract_temporal_scope
from fortune_agents.llm_agent import LLMAnswerer
from test_bazi_reasoning import _dated_chart


@pytest.mark.parametrize('model_fails',[False,True])
def test_bazi_method_reaches_scoped_generation_and_model_failure_stays_distinct(tmp_path,monkeypatch,model_fails):
    for key,value in {'DESTINY_GRAPH_ENABLED':'false','DESTINY_GRAPH_WRITE_ENABLED':'false',
                      'DESTINY_MEM0_ENABLED':'false','DESTINY_GRAPHITI_ENABLED':'false',
                      'DESTINY_LLM_PROVIDER':'none','DESTINY_BOOK_RERANK_ENABLED':'0',
                      'DESTINY_EVAL_LOG':str(tmp_path/'eval.jsonl')}.items(): monkeypatch.setenv(key,value)
    s=Settings(base_dir=tmp_path,books_dir=tmp_path/'books',memory_dir=tmp_path/'memory',
               memory_db_path=tmp_path/'memory.db',book_db_path=tmp_path/'books.db',
               legacy_db_path=tmp_path/'legacy.db',db_path=tmp_path/'memory.db')
    system=DestinyStudioAgentSystem(s)
    try:
        payload=_dated_chart()
        system.db.upsert_profile('user:002',{'gender':'男','gregorian_birth':'2000-01-01 12:00','birth_place':'匿名地点'},source='test')
        chart={'ok':True,'payload':payload,'preview':system._chart_preview(payload)}
        monkeypatch.setattr(system,'_generate_bazi_chart',lambda *a,**k:chart)
        monkeypatch.setattr(system.chart_verifier,'verify_bazi_chart',lambda *a,**k:{'ok':True,'status':'local_verified'})
        monkeypatch.setattr(system,'_preflight_divination_snapshot',lambda q,p:{'ok':True,'tools':{},'temporal_scope':extract_temporal_scope(q)})
        monkeypatch.setattr(system.book_vector_client,'health_check',lambda:SimpleNamespace(to_dict=lambda:{'available':False}))
        queries=[]
        def retrieve(query,**kw):
            assert kw['isolated_account']
            queries.append(query)
            return [{'type':'book','title':'八字测试书','source':'offline/八字测试书.txt','chunk_index':0,
                     'snippet':'月令宜兼看透干通根，不能只数五行。本段仅为测试语料。'}]
        monkeypatch.setattr(system,'_retrieve_references_for_request',retrieve)
        calls=[]
        claim='这次以月令为起点，结合透干与通根检查，不能只数五行。'
        def generate(**kw):
            calls.append(kw)
            prompt=LLMAnswerer._build_prompt(kw['question'],kw['references'],response_mode='reading',chart_facts=kw['chart_facts'])
            assert '八字推演上下文' in prompt and '2031' in prompt and 'hide_gan' in prompt
            if model_fails:
                return '没有得到回答',{'used':'fallback','error':'model requires a newer version of Codex','provider':'codex-local'}
            usage={'uses':[{'evidence_id':'B1','claim':claim,'quote':'月令宜兼看透干通根',
                            'chart_basis':'"day_master": "'+payload['day_master']+'"',
                            'application':'月令与透根为取格条件，本轮先核成立与破坏条件，不直接定最终用神。'}]}
            return '结论：保留条件地分析事业。\n依据：'+claim+'\n建议：把结构判断与实际工作反馈核对。\nEVIDENCE_USAGE_JSON: '+json.dumps(usage,ensure_ascii=False),{'used':'offline','provider':'none'}
        monkeypatch.setattr(system.answerer,'generate',generate)
        result=system.ask('用八字看2031年6月事业',subject_id='user:002',force_mode='reading')
        assert len(calls)==len(queries)==1
        assert '八字判断线索' in queries[0]
        assert '2000-01-01' not in queries[0]
        if model_fails:
            assert result.book_evidence['status']=='formal_generation_failed'
            assert result.support['warning_code']=='codex_upgrade_required'
            assert '重新检索' not in str(result.judgment_boundary)
            assert result.graph is None
        else:
            assert result.book_evidence['passed'] and claim in result.reply
            assert 'EVIDENCE_USAGE_JSON' not in result.reply
    finally: system.close()


@pytest.mark.parametrize('owner', ['user:primary', 'user:002'])
@pytest.mark.parametrize('fact_only', [False, True])
@pytest.mark.parametrize('reading_behavior', ['valid', 'recover', 'exhaust'])
def test_friend_four_pillars_reach_complete_isolated_reading_pipeline(tmp_path, monkeypatch, owner, fact_only, reading_behavior):
    for key, value in {'DESTINY_GRAPH_ENABLED': 'false', 'DESTINY_GRAPH_WRITE_ENABLED': 'false',
                       'DESTINY_MEM0_ENABLED': 'false', 'DESTINY_GRAPHITI_ENABLED': 'false',
                       'DESTINY_LLM_PROVIDER': 'none', 'DESTINY_BOOK_RERANK_ENABLED': '0',
                       'DESTINY_EVAL_LOG': str(tmp_path / 'eval.jsonl')}.items():
        monkeypatch.setenv(key, value)
    settings = Settings(base_dir=tmp_path, books_dir=tmp_path / 'books', memory_dir=tmp_path / 'memory',
                        memory_db_path=tmp_path / 'memory.db', book_db_path=tmp_path / 'books.db',
                        legacy_db_path=tmp_path / 'legacy.db', db_path=tmp_path / 'memory.db')
    system = DestinyStudioAgentSystem(settings)
    private_profile = {'name': 'OWNER_PRIVATE', 'gender': '男', 'birth_place': 'PRIVATE_PLACE',
                       'gregorian_birth': '2000-01-01 12:00', 'bazi': '甲子 丙寅 丁卯 甲辰'}
    try:
        system.db.upsert_profile('primary', private_profile, source='test')
        monkeypatch.setattr(system, 'get_profile', lambda *a, **k: pytest.fail('friend reading accessed requester profile'))
        monkeypatch.setattr(system.chart_verifier, '_run_cantian_bazi', lambda *a, **k: pytest.fail('friend pillars triggered birth-date recalculation'))
        monkeypatch.setattr(system.chart_verifier, '_run_taibu_bazi', lambda *a, **k: pytest.fail('friend pillars triggered external recalculation'))
        monkeypatch.setattr(system, '_preflight_divination_snapshot', lambda q, p: {'ok': True, 'tools': {}, 'temporal_scope': extract_temporal_scope(q)})
        monkeypatch.setattr(system.book_vector_client, 'health_check', lambda: SimpleNamespace(to_dict=lambda: {'available': False}))
        passage = '月令宜兼看透干通根，不能只数五行。本段仅为测试语料。'
        retrieval_calls = []
        generation_calls = []

        def retrieve(query, **kwargs):
            retrieval_calls.append(query)
            assert kwargs['isolated_account']
            assert 'OWNER_PRIVATE' not in query and '2000-01-01' not in query
            return [{'type': 'book', 'title': '八字测试书', 'source': 'offline/八字测试书.txt',
                     'chunk_index': 0, 'snippet': passage}]

        monkeypatch.setattr(system, '_retrieve_references_for_request', retrieve)
        claim = '这次从月令检查透干与通根，不能只数五行。'

        def generate(**kwargs):
            generation_calls.append(kwargs)
            if fact_only:
                pytest.fail('fact-only request reached model generation')
            assert 'OWNER_PRIVATE' not in str(kwargs) and 'PRIVATE_PLACE' not in str(kwargs)
            assert '乙卯' in str(kwargs['chart_facts'])
            assert not kwargs['conversation_history']
            if reading_behavior == 'exhaust' or (reading_behavior == 'recover' and len(generation_calls) < 3):
                return claim + '\nEVIDENCE_USAGE_JSON: {"uses": []}', {'used': 'offline', 'provider': 'none'}
            usage = {'uses': [{'evidence_id': 'B1', 'claim': claim, 'quote': '月令宜兼看透干通根',
                              'chart_basis': '"day_master": "乙"',
                              'application': '按已提供的月柱与日主检查透干通根，不推造出生时刻和起运资料。'}]}
            return '结论：保留条件地分析事业。\n依据：' + claim + '\nEVIDENCE_USAGE_JSON: ' + json.dumps(usage, ensure_ascii=False), {'used': 'offline', 'provider': 'none'}

        monkeypatch.setattr(system.answerer, 'generate', generate)
        task = '只列四柱，不分析' if fact_only else '请分析事业'
        result = system.ask('我朋友的八字：乙亥、戊寅、乙卯、辛巳，' + task,
                            subject_id=owner, force_mode='reading')

        assert result.chart['payload']['pillars']['day']['ganzhi'] == '乙卯'
        assert result.verification['status'] == 'provided_four_pillars'
        assert not result.support.get('needs_subject_confirmation')
        assert 'OWNER_PRIVATE' not in result.reply and 'PRIVATE_PLACE' not in result.reply
        assert system.db.get_profile('primary') == private_profile
        assert not system.db.all_memories()
        if not fact_only and reading_behavior == 'exhaust':
            assert len(generation_calls) == 3 and len(retrieval_calls) == 1
            assert result.support['reading_degraded'] and result.support['request_retained']
            assert result.support['response_mode'] == 'fact_summary'
            assert not result.book_evidence['passed'] and not result.contract['passed']
            assert claim not in result.reply
            assert '乙亥 戊寅 乙卯 辛巳' in result.reply
            assert result.graph is None
            assert result.question.endswith('请分析事业')
        elif not fact_only:
            assert result.book_evidence['required'] and result.book_evidence['passed']
            assert claim in result.reply
            assert len(generation_calls) == (3 if reading_behavior == 'recover' else 1)
            assert len(retrieval_calls) == 1
            assert all(call['references'] == generation_calls[0]['references'] and
                       call['chart_facts'] == generation_calls[0]['chart_facts'] for call in generation_calls)
    finally:
        system.close()
