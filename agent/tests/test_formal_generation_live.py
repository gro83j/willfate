"""Explicitly authorized anonymous full-path canary, never part of default tests.

Real chart engines, real indexed public-domain passages, real local retrieval and
Codex. All profiles, logs and model working files stay under pytest's temp dir.
"""
import json
import os
from pathlib import Path
import sqlite3
import time

import pytest

from fortune_agents.config import Settings
from fortune_agents.orchestrator import DestinyStudioAgentSystem


@pytest.mark.skipif(os.getenv('WILLFATE_AUTHORIZED_LIVE_READING') != '20260927',
                    reason='requires explicit approval for at most two model calls')
def test_two_anonymous_full_readings(tmp_path, monkeypatch):
    environment = {
        'DESTINY_BASE_DIR': str(tmp_path), 'DESTINY_MEMORY_DIR': str(tmp_path/'memory'),
        'DESTINY_MEMORY_DB_PATH': str(tmp_path/'personal.db'),
        'DESTINY_BOOK_DB_PATH': str(tmp_path/'books.db'),
        'DESTINY_DB_PATH': str(tmp_path/'personal.db'),
        'DESTINY_ACCOUNTS_ROOT': str(tmp_path/'accounts'),
        'DESTINY_BOOKS_DIR': str(tmp_path/'books'),
        'DESTINY_CODEX_WORKDIR': str(tmp_path/'model-work'),
        'DESTINY_CODEX_ADD_DIRS': '', 'DESTINY_ALLOW_NESTED_CODEX': 'true',
        'DESTINY_LLM_PROVIDER': 'codex-local', 'DESTINY_CODEX_MODEL': 'gpt-6-astra',
        'DESTINY_CODEX_FALLBACK_MODEL': 'gpt-6-astra',
        'DESTINY_CODEX_READING_REASONING_EFFORT': 'medium',
        'DESTINY_READING_LLM_TIMEOUT': '360',
        'DESTINY_GRAPH_ENABLED': 'false', 'DESTINY_GRAPH_WRITE_ENABLED': 'false',
        'DESTINY_MCP_AUTO_VERIFY': 'false',
        'DESTINY_MEM0_ENABLED': 'false', 'DESTINY_GRAPHITI_ENABLED': 'false',
        'DESTINY_SUPERVISED_EXPERIENCE_ENABLED': 'false',
        'DESTINY_EVAL_LOG': str(tmp_path/'eval.jsonl'),
        'DESTINY_BOOK_RERANK_ENABLED': '0',
        'DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN': 'false',
        'DESTINY_ENABLE_SLOW_LIKE_FALLBACK': 'false',
        'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1',
    }
    for key,value in environment.items():
        monkeypatch.setenv(key,value)
    settings=Settings(base_dir=tmp_path,books_dir=tmp_path/'books',memory_dir=tmp_path/'memory',
                      memory_db_path=tmp_path/'personal.db',book_db_path=tmp_path/'books.db',
                      legacy_db_path=tmp_path/'legacy.db',db_path=tmp_path/'personal.db',
                      accounts_root=tmp_path/'accounts')
    system=DestinyStudioAgentSystem(settings)
    calls=[]
    reports=[]
    replay_path=os.getenv('WILLFATE_LIVE_REPLAY_BAZI','')
    remaining_calls=1 if replay_path else 2
    logs=[]
    append_event=system.logger.append_event
    def observe_event(event):
        logs.append(event)
        return append_event(event)
    monkeypatch.setattr(system.logger,'append_event',observe_event)
    try:
        # Read only these public-domain originals, not any personal book/profile.
        source=sqlite3.connect('file:X:/willfate_workspace/memory_store/books.db?mode=ro',uri=True)
        source.row_factory=sqlite3.Row
        try:
            docs=source.execute("SELECT source_path,title,chunk_count FROM source_documents WHERE status='indexed' "
                                "AND (title IN ('三命通会','穷通宝鉴') OR source_path LIKE '%public-domain-astrology%')").fetchall()
            assert len(docs)>=4
            for i,doc in enumerate(docs):
                for chunk in source.execute('SELECT title,chunk_index,content FROM chunks WHERE source_path=?',
                                            (doc['source_path'],)):
                    system.book_db.upsert_chunk(doc['source_path'],chunk['title'],chunk['chunk_index'],chunk['content'])
                system.book_db.upsert_source_document(doc_uid=f'public-original-{i}',source_path=doc['source_path'],
                    title=doc['title'],extension='.txt',status='indexed',chunk_count=doc['chunk_count'])
            system.book_db.commit()
        finally:
            source.close()
        system.book_vector_client.config={'enabled':True,'provider':'sqlite_tfidf','collection':'selected_book_vectors'}
        profile={'name':'匿名虚构样例','gender':'女','gregorian_birth':'1990-06-15 12:00',
                 'birth_place':'上海','latitude':31.2304,'longitude':121.4737,'birth_timezone':'Asia/Shanghai'}
        system.db.upsert_profile('user:002',profile,source='anonymous-test')
        original_call=system.answerer._call_codex_local
        def bounded_call(*args,**kwargs):
            assert len(calls)<remaining_calls, 'The two-call authorization is exhausted; never launch a third model call.'
            calls.append({'model':kwargs.get('model'),'started':time.monotonic()})
            answer=original_call(*args,**kwargs)
            calls[-1]['seconds']=round(time.monotonic()-calls[-1]['started'],2)
            (tmp_path/f'anonymous-model-{len(calls)}.txt').write_text(answer,encoding='utf-8')
            return answer
        monkeypatch.setattr(system.answerer,'_call_codex_local',bounded_call)
        cases=[
            '用八字分析我的事业方向和日主月令条件。我对下一步有些迷茫，希望找到值得投入的方向。请给条件性解读和具体行动，正文约600字，不预测具体日期。',
            '用西占分析2030年6月15日至17日的事业与合作，以真实宫主星和行运为依据。给出条件性解读和现实行动，正文约600字，不断言必然事件。',
        ]
        for index,question in enumerate(cases,1):
            if index==1 and replay_path:
                # Revalidate a completed anonymous response without spending a
                # third model call after a test-assertion-only correction.
                monkeypatch.setattr(system.answerer,'_call_codex_local',lambda *a,**k:Path(replay_path).read_text(encoding='utf-8'))
            else:
                monkeypatch.setattr(system.answerer,'_call_codex_local',bounded_call)
            before=len(calls)
            started=time.monotonic()
            stages=[]
            result=system.ask(question,subject_id='user:002',force_mode='reading',
                              llm_model_override='gpt-6-astra',cancel_check=lambda:False,
                              stage_callback=lambda stage,*args:stages.append(stage))
            evidence=result.book_evidence or {}
            report={'case':index,'replayed':bool(index==1 and replay_path),'model_calls':len(calls)-before,'elapsed_seconds':round(time.monotonic()-started,2),
                    'stages':stages,'model':result.llm.get('model'),'model_error':result.llm.get('error'),
                    'evidence_status':evidence.get('status'),'evidence_passed':evidence.get('passed'),
                    'validation_errors':evidence.get('validation_errors'), 'repair':evidence.get('repair'),
                    'used_books':[p['title'] for p in evidence.get('passages',[])],
                    'chart_ok':(result.chart or {}).get('ok'),'reply_characters':len(result.reply),
                    'meaning_support':(result.support or {}).get('meaning_support'),
                    'coverage':(result.divination or {}).get('coverage')}
            reports.append(report)
            print(json.dumps(report,ensure_ascii=False),flush=True)
            (tmp_path/'anonymous-results.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding='utf-8')
            assert evidence.get('passed'), report
            assert not (result.support or {}).get('formal_reading_blocked'), report
            assert result.llm.get('used')=='codex-local' and result.llm.get('model')=='gpt-6-astra'
            assert evidence.get('application_checked') and evidence.get('used_evidence_ids')
            assert 'EVIDENCE_USAGE_JSON' not in result.reply and len(result.reply)>200
            event=next(event for event in reversed(logs) if event.get('event')=='ask')
            assert event['privacy']['primary_memory_allowed'] is False
            assert event['question']==event['reply_preview']=='[account-isolated]'
            for passage in evidence['passages']:
                rows=system.book_db.conn.execute('SELECT content FROM chunks WHERE title=? AND chunk_index=?',
                                                  (passage['title'],passage['chunk_index'])).fetchall()
                assert any(passage['snippet'] in row[0] for row in rows), 'passage must be real indexed text'
        assert len(calls)==remaining_calls
    finally:
        system.close()
