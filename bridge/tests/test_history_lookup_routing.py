import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'agent'))
from fortune_agents.job_queue import ChatJobRequest
from test_task1_runtime_chat_jobs_20260830 import _store
from test_continuous_backend_job_endpoints_20260830 import _load_server, _configure_temp_data


QUESTION='我记得之前说过那个女生的八字，她是乙木，属猪，在历史里面有，你找一下。'
PILLARS='乙亥 戊寅 乙卯 辛巳'


def test_job_history_reads_only_this_account_and_skips_failed_assistant_data(tmp_path):
    store=_store(tmp_path,'001')
    original=store.create(ChatJobRequest(message='女生属猪乙木，八字 '+PILLARS,session_id='old-session'))
    store.complete(original.job_id,{'reply':'当时的回答','llm':{'used':'codex-local'}},())
    bad=store.create(ChatJobRequest(message='她属猪乙木',session_id='new-session'))
    store.complete(bad.job_id,{'reply':'UNVERIFIED_ASSISTANT','support':{'formal_reading_blocked':True}},())
    other=_store(tmp_path,'002')
    other_job=other.create(ChatJobRequest(message='别人的PRIVATE八字 '+PILLARS,session_id='old-session'))
    other.complete(other_job.job_id,{'reply':'FOREIGN_PRIVATE'},())
    records=store.history_records(['八字','属猪','乙木'])
    assert any(PILLARS in r['content'] for r in records)
    assert all(r['owner_subject_id']=='user:primary' for r in records)
    assert 'FOREIGN_PRIVATE' not in str(records) and 'UNVERIFIED_ASSISTANT' not in str(records)


@pytest.fixture
def backend(monkeypatch,tmp_path):
    server=_load_server(monkeypatch)
    _configure_temp_data(server,tmp_path)
    b=server.MingliBackend(tmp_path/'project',mock=True)
    yield server,b,tmp_path
    b.close()


@pytest.mark.parametrize('user_id',['001','002'])
def test_lookup_in_fortune_mode_delivers_history_without_core_model_or_books(backend,monkeypatch,user_id):
    server,b,root=backend
    ctx=server.user_context(user_id)
    old=b.job_manager.submit(user_id,ChatJobRequest(message='那个女生属猪乙木，八字 '+PILLARS,session_id='old'))
    b.job_manager.wait(user_id,old.job_id,'old',timeout=8)
    monkeypatch.setattr(b,'_ensure_system',lambda:pytest.fail('history lookup must not enter core generation'))
    monkeypatch.setattr(b,'_primary_history_records',lambda *a,**k:[])
    result=b.ask(ctx,QUESTION,force_mode='reading',model_choice='gpt-6-astra')
    assert PILLARS in result['reply']
    assert result['lookup']['status']=='found'
    assert not result['book_evidence']['required']
    assert result['chart'] is None and result['llm']['used']=='local-history'


def test_secondary_lookup_never_opens_primary_memory_database(backend,monkeypatch):
    server,b,root=backend
    def forbidden(*args,**kwargs): raise AssertionError('primary DB requested for secondary account')
    monkeypatch.setattr(b,'_primary_history_records',forbidden)
    monkeypatch.setattr(b,'user_records',lambda *a,**k:{'items':[]})
    result=b.ask(server.user_context('002'),QUESTION,force_mode='reading')
    assert result['lookup']['status']=='not_found'
    assert result['book_evidence']['status']=='not_required'


def test_missing_graph_is_a_lookup_warning_not_a_formal_generation_error(backend,monkeypatch):
    server,b,root=backend
    monkeypatch.setattr(b,'_primary_history_records',lambda *a,**k:[])
    monkeypatch.setattr(b,'user_records',lambda *a,**k:(_ for _ in ()).throw(RuntimeError('private/path/secret')))
    result=b.ask(server.user_context('001'),QUESTION,force_mode='reading')
    assert result['lookup']['status']=='not_found'
    assert 'graph_history_unavailable' in result['lookup']['warnings']
    assert 'private/path/secret' not in str(result)
    assert 'formal_generation_unverified' not in str(result)


def test_lookup_job_skips_unrelated_journal_generation_and_keeps_sticky_mode(backend,monkeypatch):
    server,b,root=backend
    monkeypatch.setattr(b,'_primary_history_records',lambda *a,**k:[])
    monkeypatch.setattr(b,'user_records',lambda *a,**k:{'items':[]})
    def forbidden(*a,**k): raise AssertionError('lookup triggered journal processing')
    monkeypatch.setattr(b,'journal_context_for_chat',forbidden)
    monkeypatch.setattr(b,'process_pending_journals_before_chat',forbidden)
    request=ChatJobRequest(message=QUESTION,session_id='lookup-session',force_mode='reading',composer_mode='fortune')
    result=b._run_chat_job('001',request,lambda *a:None,lambda:False)
    assert result['session_mode']['mode']=='reading'
    assert result['llm']['used']=='local-history'
    assert not result['book_evidence']['required']


def test_deleted_graph_conversation_is_not_resurrected_from_retained_job(backend,monkeypatch):
    server,b,root=backend
    b.job_manager.close()
    store=b.job_manager._store_for('001')
    job=store.create(ChatJobRequest(message='她属猪乙木，四柱 '+PILLARS,session_id='old'))
    store.complete(job.job_id,{'reply':'old','graph':{'write':{'session_id':'deleted-session'}}},())
    monkeypatch.setattr(b,'_primary_history_records',lambda *a,**k:[])
    monkeypatch.setattr(b,'_active_history_sources',lambda *a,**k:set())
    monkeypatch.setattr(b,'user_records',lambda *a,**k:{'items':[]})
    result=b.ask(server.user_context('001'),QUESTION,force_mode='reading')
    assert PILLARS not in result['reply'] and result['lookup']['status']=='not_found'


def test_graph_fallback_does_not_promote_old_generated_birth_details(backend,monkeypatch):
    server,b,root=backend
    monkeypatch.setattr(b,'_primary_history_records',lambda *a,**k:[])
    monkeypatch.setattr(b,'user_records',lambda *a,**k:{'items':[{'id':'graph-record','messages':[
        {'role':'user','content':'以前谈过那位女生'},
        {'role':'assistant','content':'她属猪乙木，四柱 '+PILLARS}]}]})
    result=b.ask(server.user_context('001'),QUESTION,force_mode='reading')
    assert PILLARS not in result['reply']


def test_confirmed_followup_hands_target_to_formal_pipeline_without_disabling_books(backend,monkeypatch):
    from types import SimpleNamespace
    from fortune_agents.conversation_lookup import lookup_payload
    server,b,root=backend
    b.job_manager.close()
    b.mock=False
    captured={}
    records=[{'id':'source','date':'2026-08-30','source':'conversation','role':'user',
              'owner_subject_id':'user:primary','content':'那位女生属猪乙木，四柱 '+PILLARS}]
    found=lookup_payload(QUESTION,records,owner_subject_id='user:primary')
    monkeypatch.setattr(b,'_lookup_history',lambda *a,**k:found)
    def ask(**kwargs):
        captured.update(kwargs)
        return {'reply':'formal test','book_evidence':{'required':True,'passed':False},'llm':{},'support':{}}
    monkeypatch.setattr(b,'_ensure_system',lambda:SimpleNamespace(ask=ask,to_dict=lambda value:value))
    monkeypatch.setattr(b,'_nested_codex_blocked',lambda *a:False)
    result=b.ask(server.user_context('001'),'就是她，继续分析',force_mode='reading',retrieval_context=[QUESTION])
    assert captured['resolved_subject']['bazi']==PILLARS
    assert captured['resolved_subject']['owner_subject_id']=='user:primary'
    assert captured['force_mode']=='reading'
    assert result['book_evidence']['required'] and not result['book_evidence']['passed']


def test_followup_with_new_pillars_does_not_replace_them_with_history(backend, monkeypatch):
    from types import SimpleNamespace

    server, b, root = backend
    b.job_manager.close()
    b.mock = False
    monkeypatch.setattr(b, '_lookup_history', lambda *a, **k: pytest.fail('newly supplied pillars triggered history lookup'))
    captured = {}

    def ask(**kwargs):
        captured.update(kwargs)
        return {'reply': 'formal test', 'book_evidence': {'required': True, 'passed': False}, 'llm': {}, 'support': {}}

    monkeypatch.setattr(b, '_ensure_system', lambda: SimpleNamespace(ask=ask, to_dict=lambda value: value))
    monkeypatch.setattr(b, '_nested_codex_blocked', lambda *a: False)
    question = '就是她，继续分析，她的八字是甲子 丙寅 丁卯 甲辰'
    result = b.ask(server.user_context('001'), question, force_mode='reading', retrieval_context=[QUESTION])

    assert captured.get('resolved_subject') is None
    assert '甲子 丙寅 丁卯 甲辰' in captured['question']
    assert captured['force_mode'] == 'reading'
    assert result['book_evidence']['required']
