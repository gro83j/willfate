"""Explicit local diagnostic replay. Never collected or run by normal pytest.

Read only the selected account's latest completed request and existing source
data. Capture before persistence; keep private inputs in an OS temporary folder.
Each generate invocation makes at most one CLI call and the folder caps total
calls at three. Caller must obtain fresh user consent before using generate.
"""
import argparse
import dataclasses
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fortune_agents import orchestrator
from fortune_agents.config import load_settings
from fortune_agents.interpretation_contract import InterpretationContract
from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.memory_db import MemoryDB


def save(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def prepare(root=None):
    root=root or Path(tempfile.mkdtemp(prefix='willfate-private-evidence-replay-'))
    prior_state=json.loads((root/'state.json').read_text(encoding='utf-8')) if (root/'state.json').exists() else {}
    with sqlite3.connect('file:X:/willfate_workspace/bridge/data/users/001/runtime/chat_jobs.sqlite3?mode=ro',uri=True) as conn:
        row=conn.execute('SELECT j.job_id,p.request_json,p.result_json FROM chat_jobs j JOIN chat_job_payloads p USING(job_id) WHERE j.user_id=? AND j.status=? ORDER BY j.accepted_at DESC LIMIT 1',('001','completed')).fetchone()
    conn.close()
    request,result=json.loads(row[1]),json.loads(row[2])
    settings=dataclasses.replace(load_settings(),memory_dir=root/'memory')
    def readonly(path):
        db=MemoryDB(path,read_only=True)
        db.init_schema=lambda:None
        return db
    orchestrator.MemoryDB=readonly
    os.environ.update({'DESTINY_GRAPH_WRITE_ENABLED':'false','DESTINY_MEM0_ENABLED':'false',
                       'DESTINY_GRAPHITI_ENABLED':'false','DESTINY_EVAL_LOG':str(root/'eval.jsonl')})
    system=orchestrator.DestinyStudioAgentSystem(settings)
    class Captured(Exception): pass
    def capture(**kwargs):
        kwargs.pop('cancel_check',None)
        save(root/'input.json',kwargs)
        raise Captured()
    system._ensure_confirmed_chart_profile=lambda profile_id,profile:profile
    system._generate_bazi_chart=lambda *a,**k:result['chart']
    system.chart_verifier.verify_bazi_chart=lambda *a,**k:result['verification']
    system._preflight_divination_snapshot=lambda *a,**k:result['divination']
    system.answerer.generate=capture
    try:
        system.ask(result['question'],subject_id='user:primary',top_k=request.get('top_k',8),
                   force_mode='reading',response_strength=request.get('response_strength','deep'),
                   runtime_directive=(result.get('master_persona') or {}).get('directive',''),
                   llm_model_override=request['model_choice'],cancel_check=lambda:False)
    except Captured:
        pass
    finally:
        system.close()
    save(root/'state.json',{'job_id':row[0],'calls':prior_state.get('calls',0),'effort':request.get('reasoning_effort','high')})
    data=json.loads((root/'input.json').read_text(encoding='utf-8'))
    print(json.dumps({'directory':str(root),'chart_fact_chars':len(data.get('chart_facts') or ''),
                      'question_chars':len(data['question']),'books':[{'id':r.get('evidence_id'),
                      'title':r.get('title'),'domain':r.get('domain'),'chars':len(r.get('snippet') or '')}
                      for r in data['references']]},ensure_ascii=False),flush=True)


def generate(root):
    state=json.loads((root/'state.json').read_text(encoding='utf-8'))
    if state['calls']>=3: raise RuntimeError('Three-call authorization exhausted')
    data=json.loads((root/'input.json').read_text(encoding='utf-8'))
    os.environ.update({'DESTINY_LLM_PROVIDER':'codex-local','DESTINY_ALLOW_NESTED_CODEX':'true',
                       'DESTINY_CODEX_WORKDIR':str(root/'model-work'),'DESTINY_CODEX_ADD_DIRS':'',
                       'DESTINY_CODEX_READING_REASONING_EFFORT':state['effort'],
                       'DESTINY_GRAPH_WRITE_ENABLED':'false','DESTINY_READING_LLM_TIMEOUT':'420'})
    answerer=LLMAnswerer()
    original=answerer._call_codex_local
    def once(*args,**kwargs):
        if state.get('launched_this_run'): raise RuntimeError('One model call per invocation')
        state['calls']+=1
        state['launched_this_run']=True
        save(root/'state.json',{k:v for k,v in state.items() if k!='launched_this_run'})
        return original(*args,**kwargs)
    answerer._call_codex_local=once
    start=time.monotonic()
    reply,meta=answerer.generate(**data)
    check=InterpretationContract.validate_book_evidence(reply,'reading',data['references'],chart_facts=data['chart_facts'])
    save(root/f'result-{state["calls"]}.json',{'reply':reply,'llm':meta,'book_evidence':check})
    body=InterpretationContract.strip_evidence_usage(reply)
    diagnostic=[line for line in body.splitlines() if any(word in line for word in ('书证','原文','核验','引用','证据区','事实区','缺少','没有'))]
    print(json.dumps({'call':state['calls'],'seconds':round(time.monotonic()-start,2),
                      'model':meta.get('model'),'error':meta.get('error'),
                      'passed':check['passed'],'validation_errors':check['validation_errors'],
                      'used':check['used_evidence_ids'],'diagnostic_lines':diagnostic[:6]},ensure_ascii=False),flush=True)


def pipeline(root):
    """One fresh full reading; all writes go to disposable request-local DBs."""
    state=json.loads((root/'state.json').read_text(encoding='utf-8'))
    if state['calls']>=3: raise RuntimeError('Three-call authorization exhausted')
    captured=json.loads((root/'input.json').read_text(encoding='utf-8'))
    real_settings=load_settings()
    source=MemoryDB(real_settings.memory_db_path,read_only=True)
    try:
        profile=source.get_profile('primary')
    finally:
        source.close()
    assert profile, 'Original account profile is required'
    conn=sqlite3.connect('file:X:/willfate_workspace/bridge/data/users/001/runtime/chat_jobs.sqlite3?mode=ro',uri=True)
    try:
        row=conn.execute('SELECT p.request_json,p.result_json FROM chat_job_payloads p JOIN chat_jobs j USING(job_id) WHERE j.job_id=? AND j.user_id=?',
                         (state['job_id'],'001')).fetchone()
    finally:
        conn.close()
    request,result=json.loads(row[0]),json.loads(row[1])
    temp=root/'pipeline'
    settings=dataclasses.replace(real_settings,memory_dir=temp,memory_db_path=temp/'personal.db',
                                  db_path=temp/'personal.db',legacy_db_path=temp/'legacy.db',accounts_root=temp/'accounts')
    os.environ.update({'DESTINY_GRAPH_ENABLED':'false','DESTINY_GRAPH_WRITE_ENABLED':'false',
                       'DESTINY_MEM0_ENABLED':'false','DESTINY_GRAPHITI_ENABLED':'false',
                       'DESTINY_LANGFUSE_ENABLED':'false','DESTINY_TRACE_LOG':str(temp/'traces.jsonl'),
                       'DESTINY_EVAL_LOG':str(temp/'eval.jsonl'),'DESTINY_LLM_PROVIDER':'codex-local',
                       'DESTINY_ALLOW_NESTED_CODEX':'true','DESTINY_CODEX_WORKDIR':str(temp/'model-work'),
                       'DESTINY_CODEX_ADD_DIRS':'','DESTINY_CODEX_READING_REASONING_EFFORT':state['effort'],
                       'DESTINY_READING_LLM_TIMEOUT':'420'})
    def scoped_db(path):
        is_book=Path(path).resolve()==real_settings.book_db_path.resolve()
        db=MemoryDB(path,read_only=is_book)
        if is_book: db.init_schema=lambda:None
        return db
    orchestrator.MemoryDB=scoped_db
    system=orchestrator.DestinyStudioAgentSystem(settings)
    try:
        system.db.upsert_profile('primary',profile,source='private-request-replay')
        # Keep the explicitly confirmed baseline; the temporary DB intentionally
        # contains no other personal memory rows from which to rebuild it.
        system._ensure_confirmed_chart_profile=lambda pid,p:p
        original_call=system.answerer._call_codex_local
        original_generate=system.answerer.generate
        def once(*args,**kwargs):
            if state['calls']>=3: raise RuntimeError('Three-call authorization exhausted')
            state['calls']+=1
            save(root/'state.json',state)
            return original_call(*args,**kwargs)
        def with_original_context(**kwargs):
            for key in ('user_context','conversation_history','style_preferences','session_questions'):
                if key in captured: kwargs[key]=captured[key]
            raw,meta=original_generate(**kwargs)
            save(root/'pipeline-generation.json',{'reply':raw,'llm':meta})
            return raw,meta
        system.answerer._call_codex_local=once
        system.answerer.generate=with_original_context
        stages=[]
        start=time.monotonic()
        output=system.ask(result['question'],subject_id='user:primary',top_k=request.get('top_k',8),
                          force_mode='reading',response_strength=request.get('response_strength','deep'),
                          runtime_directive=(result.get('master_persona') or {}).get('directive',''),
                          llm_model_override=request['model_choice'],defer_relationship_mining=True,
                          cancel_check=lambda:False,stage_callback=lambda stage,*a:stages.append(stage))
        data=system.to_dict(output)
        save(root/'pipeline-result.json',data)
        check=output.book_evidence or {}
        report={'calls_total':state['calls'],'seconds':round(time.monotonic()-start,2),'stages':stages,
                'passed':check.get('passed'),'status':check.get('status'),'errors':check.get('validation_errors'),
                'repair':check.get('repair'),'model_error':output.llm.get('error'),
                'blocked':(output.support or {}).get('formal_reading_blocked',False),
                'reply_chars':len(output.reply),'used_books':[p['title'] for p in check.get('passages',[])],
                'natal_reasoning':(output.chart or {}).get('reasoning',{}).get('coverage',{}).get('natal')}
        print(json.dumps(report,ensure_ascii=False),flush=True)
        assert check.get('passed') and not report['blocked'], report
        assert not report['model_error'] and 'postprocess' in stages and 'persist' in stages
        assert 'EVIDENCE_USAGE_JSON' not in output.reply and '书本参照' in output.reply
    finally:
        system.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['prepare','generate','pipeline'])
    parser.add_argument('--directory',type=Path)
    args=parser.parse_args()
    {'prepare':prepare,'generate':generate,'pipeline':pipeline}[args.mode](args.directory)
