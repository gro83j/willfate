"""Offline pipeline smoke tests, synthetic data and no nested model calls."""
import json
from types import SimpleNamespace

import pytest

from fortune_agents.config import Settings
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.llm_agent import LLMAnswerer
from test_meaning_support import QUESTION, good_reply, good_report


@pytest.mark.parametrize('mode', ['reading', 'chat'])
@pytest.mark.parametrize('include_report', [True, False])
def test_final_reply_retains_support_assessment_without_extra_generation(tmp_path, monkeypatch, mode, include_report):
    for key, value in {'DESTINY_GRAPH_ENABLED':'false', 'DESTINY_GRAPH_WRITE_ENABLED':'false',
                       'DESTINY_MEM0_ENABLED':'false','DESTINY_GRAPHITI_ENABLED':'false',
                       'DESTINY_LLM_PROVIDER':'none','DESTINY_BOOK_RERANK_ENABLED':'0',
                       'DESTINY_EVAL_LOG':str(tmp_path/'eval.jsonl')}.items():
        monkeypatch.setenv(key, value)
    settings = Settings(base_dir=tmp_path, books_dir=tmp_path/'books', memory_dir=tmp_path/'memory',
                        memory_db_path=tmp_path/'memory.db', book_db_path=tmp_path/'books.db',
                        legacy_db_path=tmp_path/'legacy.db', db_path=tmp_path/'memory.db')
    system = DestinyStudioAgentSystem(settings)
    try:
        profile = {'name':'匿名样例', 'gender':'女', 'gregorian_birth':'2000-01-01 12:00',
                   'birth_place':'测试地点', 'bazi':'甲子 乙丑 丙寅 丁卯'}
        system.db.upsert_profile('user:002', profile, source='offline-test')
        monkeypatch.setattr(system, '_generate_bazi_chart', lambda *a, **kw: {'ok':True, 'preview':'日主甲木，月令酉月'})
        monkeypatch.setattr(system, '_preflight_divination_snapshot', lambda *a, **kw: None)
        monkeypatch.setattr(system.chart_verifier, 'verify_bazi_chart', lambda *a, **kw: {'ok':True,'status':'local_verified'})
        monkeypatch.setattr(system.book_vector_client, 'health_check', lambda: SimpleNamespace(to_dict=lambda: {'available':False}))
        refs = [{'type':'book','title':'测试命理书','source':'offline/test.txt','chunk_index':0,
                 'snippet':'身弱当察扶助。此为测试语料，不用于真实解盘。'}] if mode == 'reading' else []
        monkeypatch.setattr(system, '_retrieve_references_for_request', lambda *a, **kw: refs)
        calls = []
        book_claim = '这里的命盘只作为观察条件的材料，不能替你规定人生目标。'
        def generate(**kwargs):
            calls.append(kwargs)
            prompt = LLMAnswerer._build_prompt(kwargs['question'], kwargs['references'], response_mode=mode,
                                             chart_facts=kwargs.get('chart_facts'), session_questions=kwargs.get('session_questions'))
            assert '意义与归属引导' in prompt
            usage = {'uses':[]}
            body = good_reply()
            if mode == 'reading':
                body += '\n' + book_claim
                usage['uses'].append({'evidence_id':'B1','claim':book_claim,'quote':'身弱当察扶助',
                                      'chart_basis':'日主甲木，月令酉月','application':'该测试条件只作观察材料，不能确定人生使命'})
            if include_report:
                usage['meaning_support'] = good_report()
            return body + '\nEVIDENCE_USAGE_JSON: ' + json.dumps(usage,ensure_ascii=False), {'used':'offline','provider':'none'}
        monkeypatch.setattr(system.answerer, 'generate', generate)
        result = system.ask(QUESTION, subject_id='user:002', force_mode=mode)
        assert len(calls) == 1
        assert 'meaning_support' not in result.reply and 'EVIDENCE_USAGE_JSON' not in result.reply
        assert '你可以保留或调整这个方向' in result.reply
        assessment = result.support['meaning_support']
        assert assessment['required'] and assessment['passed'] is include_report
        assert result.contract['personalization_eval']['meaning_support']['passed'] is include_report
        if not include_report:
            assert result.contract['quality_learning']['reason'] == 'meaning_support_request_local_review'
        if mode == 'reading':
            assert result.book_evidence['passed']
    finally:
        system.close()
