"""Full anonymous reading pipeline, replacing only external/model boundaries."""
import json
from types import SimpleNamespace

from fortune_agents.config import Settings
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.llm_agent import LLMAnswerer
from test_ziwei_view_integration import install


def test_formal_reading_gets_both_views_in_one_generation_and_keeps_book_evidence(tmp_path, monkeypatch):
    for key, value in {'DESTINY_GRAPH_ENABLED':'false', 'DESTINY_GRAPH_WRITE_ENABLED':'false',
                       'DESTINY_MEM0_ENABLED':'false', 'DESTINY_GRAPHITI_ENABLED':'false',
                       'DESTINY_LLM_PROVIDER':'none', 'DESTINY_BOOK_RERANK_ENABLED':'0',
                       'DESTINY_EVAL_LOG':str(tmp_path/'eval.jsonl')}.items():
        monkeypatch.setenv(key, value)
    install(monkeypatch)
    settings = Settings(base_dir=tmp_path, books_dir=tmp_path/'books', memory_dir=tmp_path/'memory',
                        memory_db_path=tmp_path/'memory.db', book_db_path=tmp_path/'books.db',
                        legacy_db_path=tmp_path/'legacy.db', db_path=tmp_path/'memory.db')
    system = DestinyStudioAgentSystem(settings)
    try:
        system.db.upsert_profile('user:002', {'gender':'女','gregorian_birth':'2000-08-16 03:30',
                                           'birth_place':'匿名测试地'}, source='offline-fixture')
        monkeypatch.setattr(system, '_generate_bazi_chart', lambda *a, **kw: {'ok':True, 'preview':'日主甲木，月令酉月'})
        monkeypatch.setattr(system.chart_verifier, 'verify_bazi_chart', lambda *a, **kw: {'ok':True,'status':'offline'})
        monkeypatch.setattr(system.book_vector_client, 'health_check', lambda: SimpleNamespace(to_dict=lambda: {'available':False}))
        queries, prompts = [], []
        ref = {'type':'book','title':'紫微斗数测试资料','source':'offline/紫微斗数测试资料.txt',
               'chunk_index':0,'snippet':'夫妻宫须合参三方，不宜执一星而论婚姻。此为匿名测试语料。'}
        def retrieve(query, **kw):
            queries.append((query, kw))
            return [dict(ref)]
        monkeypatch.setattr(system, '_retrieve_references_for_request', retrieve)
        claim = '原宫位与转宫是同一张盘的两种角度，不能当成两份独立证据。'
        def generate(**kw):
            prompts.append(LLMAnswerer._build_prompt(kw['question'],kw['references'],
                                                   response_mode='reading',chart_facts=kw['chart_facts']))
            body = ('结论：先看关系中的相处条件，不把盘面等同某个人的身份。\n'
                    '依据：原宫位查看夫妻宫及三方四正。' + claim + '\n'
                    '进一步从转宫视角看：夫妻的官禄位对应本命福德宫，用来补充关系中的事业议题。\n'
                    '建议：将解释和实际相处核对，是否适用由你调整。')
            usage = {'uses':[{'evidence_id':'B1','claim':claim,'quote':'夫妻宫须合参三方',
                              'chart_basis':'"relative_palace": "官禄", "natal_palace": "福德"',
                              'application':'原文提醒合参；本轮映射只改变观察角度，不增加独立证据。'}]}
            return body+'\nEVIDENCE_USAGE_JSON: '+json.dumps(usage,ensure_ascii=False), {'used':'offline','provider':'none'}
        monkeypatch.setattr(system.answerer, 'generate', generate)
        result = system.ask('用紫微斗数看婚恋',subject_id='user:002',force_mode='reading')
        assert len(prompts) == len(queries) == 1
        assert queries[0][1]['isolated_account'] is True
        assert '宫位转换' in queries[0][0] and '天府' in queries[0][0]
        assert '紫微解读先传统原宫位' in prompts[0] and 'relative_palace' in prompts[0]
        assert result.divination['tools']['ziwei_analysis']['summary']['status'] == 'ready'
        assert result.book_evidence['passed'] is True
        assert 'EVIDENCE_USAGE_JSON' not in result.reply
        assert '原宫位' in result.reply and '转宫视角' in result.reply
    finally:
        system.close()
