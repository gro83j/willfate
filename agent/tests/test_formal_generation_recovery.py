"""Regression coverage for retrieved books rejected at generation handoff."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fortune_agents.interpretation_contract import InterpretationContract as Contract
from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.orchestrator import DestinyStudioAgentSystem as System


FACTS = '日主偏弱，正印透干'
CLAIM = '事业机会需要结合官印与日主条件判断。'
REFS = Contract.assign_book_candidate_ids([dict(type='book', title='测试命理书',
    source='offline/test.txt', chunk_index=1, snippet='官印相生，须察日主强弱与岁运配合。')])


def usage(**overrides):
    return dict(evidence_id='B1', claim=CLAIM, quote='官印相生', chart_basis=FACTS,
                application='对应印星扶身条件，但不等于已经升职', **overrides)


def reply(use=None, body=CLAIM):
    return body + '\nEVIDENCE_USAGE_JSON: ' + json.dumps({'uses':[use or usage()]}, ensure_ascii=False)


@pytest.mark.parametrize('text,code', [
    (CLAIM, 'usage_metadata_missing'),
    (CLAIM+'\nEVIDENCE_USAGE_JSON: {bad}', 'usage_metadata_invalid'),
    (reply({**usage(), 'claim':'正文并没有这句话'}), 'B1:claim_not_in_reply'),
])
def test_failed_mapping_has_actionable_diagnostics(text, code):
    result = Contract.validate_book_evidence(text, 'reading', REFS, chart_facts=FACTS)
    assert not result['passed']
    assert code in result['validation_errors']


def test_bold_formatting_does_not_invalidate_identical_claim_text():
    result = Contract.validate_book_evidence(reply(body='事业机会需要结合**官印**与日主条件判断。'),
                                             'reading', REFS, chart_facts=FACTS)
    assert result['passed']
    bad = Contract.validate_book_evidence(reply(body='事业机会不需要结合官印与日主条件判断。'),
                                          'reading', REFS, chart_facts=FACTS)
    assert not bad['passed']


def test_dynamic_prose_cleanup_never_rewrites_metadata():
    use = {**usage(), 'application':'不要求用户提供排盘，书中条件仅作文化参照。'}
    raw = CLAIM+'\nEVIDENCE_USAGE_JSON: '+json.dumps({'uses':[use]}, ensure_ascii=False, indent=2)
    cleaned = System._sanitize_dynamic_repair_answer(raw, coverage_complete=True)
    assert Contract.parse_evidence_usage(cleaned) == [use]
    assert Contract.validate_book_evidence(cleaned, 'reading', REFS, chart_facts=FACTS)['passed']


def generate_system(replies, *, cancel=None, formal=True, refs=REFS, facts=FACTS, snapshot=None, on_generate=None, stages=None):
    system = object.__new__(System)
    system.interpretation_contract = Contract()
    calls = []
    def generate(**kw):
        calls.append(kw)
        if on_generate:
            on_generate(len(calls), kw)
        if cancel and len(calls) == 1:
            cancel['value'] = True
        return replies[min(len(calls)-1,len(replies)-1)]
    system.answerer = SimpleNamespace(generate=generate)
    kwargs = dict(question='用八字看事业', references=refs, response_mode='reading',
                  chart_facts=facts, model_override='gpt-6-astra')
    if cancel is not None:
        kwargs['cancel_check'] = lambda: cancel['value']
    result = system._generate_with_dynamic_repair(user_question='用八字看事业',profile={},
        divination_block=snapshot,formal_reading=formal,generation_kwargs=kwargs,references=refs,
        response_mode='reading' if formal else 'chat',fact_only=False,
        **({'stage_callback': lambda *args: stages.append(args)} if stages is not None else {}))
    return result,calls


META = {'used':'offline', 'provider':'none', 'error':''}


def test_missing_mapping_is_repaired_once_using_same_request_evidence():
    result,calls = generate_system([(CLAIM,META),(reply(),META)])
    assert len(calls) == 2
    assert calls[1]['references'] == REFS and calls[1]['chart_facts'] == FACTS
    assert calls[1]['model_override'] == 'gpt-6-astra'
    assert 'usage_metadata_missing' in calls[1]['question']
    assert result['book_evidence']['passed']
    assert result['book_evidence']['repair']['succeeded']


def test_failed_repair_is_bounded_and_never_promoted_to_verified():
    bad = reply({**usage(), 'quote':'并不存在的书句'})
    result,calls = generate_system([(bad,META)])
    assert len(calls) == 3
    assert not result['book_evidence']['passed']
    assert not result['book_evidence']['repair']['succeeded']
    assert 'B1:quote_not_in_passage' in result['book_evidence']['validation_errors']


@pytest.mark.parametrize('text', [
    json.dumps({'reply': CLAIM, 'uses': [usage()], 'meaning_support': None}, ensure_ascii=False),
    '```json\n' + json.dumps({'reply': CLAIM, 'uses': [usage()], 'meaning_support': None}, ensure_ascii=False) + '\n```',
    reply() + '\n行动：结合实际工作反馈核对。',
    reply({**usage(), 'evidence_id': 'Ｂ０１'}, body=CLAIM + ' [Ｂ０１]'),
    reply({**usage(), 'evidence_id': 'Ｂ０１', 'claim': CLAIM + ' [Ｂ０１]'}, body=CLAIM + ' [Ｂ０１]'),
    reply({**usage(), 'quote': '**官印相生**', 'chart_basis': '`' + FACTS + '`'}),
])
def test_truthful_format_variants_are_recovered_without_another_model_call(text):
    result, calls = generate_system([(text, META)])
    assert len(calls) == 1
    assert result['book_evidence']['passed']
    assert result['book_evidence']['used_evidence_ids'] == ['B1']
    assert result['book_evidence']['repair']['attempt_count'] == 0
    assert result['book_evidence']['repair']['local_changes']
    assert CLAIM in Contract.strip_evidence_usage(result['reply'])


def test_empty_mapping_on_first_repair_receives_one_targeted_second_repair():
    empty = CLAIM + '\nEVIDENCE_USAGE_JSON: {"uses": []}'
    stages = []
    result, calls = generate_system([(empty, META), (empty, META), (reply(), META)], stages=stages)
    assert len(calls) == 3
    assert result['book_evidence']['passed']
    assert result['book_evidence']['repair']['attempt_count'] == 2
    assert all(c['references'] == REFS and c['chart_facts'] == FACTS and c['model_override'] == 'gpt-6-astra' for c in calls)
    assert all(0 < c['timeout_override'] <= 120 for c in calls[1:])
    assert 'usage_mappings_empty' in calls[2]['question']
    assert len(stages) == 2 and all(s[0] == 'model' for s in stages)


@pytest.mark.parametrize('text', [
    reply({**usage(), 'evidence_id': 'B999'}),
    reply({**usage(), 'quote': '**不存在的书句**'}),
    reply({**usage(), 'chart_basis': '`不存在的盘面`'}),
    reply() + '\nEVIDENCE_USAGE_JSON: {"uses": []}',
    reply() + '\n{"uses": []}',
])
def test_local_recovery_never_invents_evidence_or_discards_conflicting_metadata(text):
    result, calls = generate_system([(text, META)])
    assert len(calls) == 3
    assert not result['book_evidence']['passed']
    assert not result['book_evidence']['repair']['succeeded']


def test_a_format_error_in_the_retry_is_recovered_before_failing_the_request():
    envelope = json.dumps({'reply': CLAIM, 'uses': [usage()], 'meaning_support': None}, ensure_ascii=False)
    result, calls = generate_system([(CLAIM, META), (envelope, META)])
    assert len(calls) == 2
    assert result['book_evidence']['passed']


def test_malformed_model_transport_is_retryable_but_provider_outages_are_not():
    result, calls = generate_system([('bad transport', {'used': 'fallback', 'error': 'generation_output_invalid'}), (reply(), META)])
    assert len(calls) == 2
    assert result['book_evidence']['passed']


def test_repair_budget_exhaustion_stops_before_another_model_request(monkeypatch):
    clock = {'now': 0.0}
    monkeypatch.setattr('fortune_agents.orchestrator.time.monotonic', lambda: clock['now'])

    def advance(attempt, kwargs):
        if attempt == 2:
            clock['now'] = 121.0

    result, calls = generate_system([(CLAIM, META)], on_generate=advance)
    assert len(calls) == 2
    assert not result['book_evidence']['passed']
    assert result['book_evidence']['repair']['stop_reason'] == 'time_budget_exhausted'


def test_failed_recovery_returns_only_current_chart_facts_and_retains_the_request():
    chart = {'ok': True, 'payload': {}, 'preview': json.dumps({
        'pillars': {'year': '乙亥', 'month': '戊寅', 'day': '乙卯', 'time': '辛巳'},
        'day_master': '乙'}, ensure_ascii=False)}
    result = System._formal_evidence_failure_response(
        question='朋友的八字看事业', used_query='事业', ocr=None, chart=chart, verification=None,
        divination=None, llm=META,
        book_evidence={'required': True, 'passed': False, 'status': 'formal_generation_unverified',
                       'candidate_ids': ['B1'], 'repair': {'attempted': True, 'attempt_count': 2, 'succeeded': False}},
        support={})
    assert '乙亥 戊寅 乙卯 辛巳' in result.reply
    assert CLAIM not in result.reply
    assert result.chart is chart and result.question == '朋友的八字看事业'
    assert result.support['reading_degraded'] and result.support['request_retained']
    assert result.support['response_mode'] == 'fact_summary'
    assert not result.book_evidence['passed'] and not result.contract['passed']
    assert result.graph is None and not result.references


@pytest.mark.parametrize('kwargs', [dict(formal=False),dict(refs=[]),dict(facts='')])
def test_no_blind_repair_without_formal_candidates_and_current_facts(kwargs):
    _,calls = generate_system([(CLAIM,META)],**kwargs)
    assert len(calls) == 1


def test_provider_failure_and_cancel_do_not_trigger_extra_generation():
    _,calls = generate_system([(CLAIM,{'used':'fallback','error':'timeout'})])
    assert len(calls) == 1
    with pytest.raises(InterruptedError):
        generate_system([(CLAIM,META)],cancel={'value':False})


def test_terminal_provider_failure_is_not_hidden_by_earlier_malformed_output():
    meta = {'used': 'fallback', 'provider': 'codex-local', 'tried_models': ['first', 'last'],
            'error': 'first: generation_output_invalid | last: codex timed out after 60s'}
    result, calls = generate_system([(CLAIM, meta)])
    assert len(calls) == 1
    response = System._formal_evidence_failure_response(question='看事业', used_query='事业', ocr=None,
        chart=None, verification=None, divination=None, llm=meta, book_evidence=result['book_evidence'], support={})
    assert response.book_evidence['status'] == 'formal_generation_failed'
    assert not response.support.get('reading_degraded')


@pytest.mark.parametrize('provider', ['openai', 'ollama'])
def test_slow_http_response_cannot_outlive_the_repair_read_deadline(monkeypatch, provider):
    monkeypatch.setenv('DESTINY_LLM_PROVIDER', provider)
    monkeypatch.setenv('OPENAI_API_KEY', 'offline-test-only')
    clock = {'now': 0.0}
    monkeypatch.setattr('fortune_agents.llm_agent.time.monotonic', lambda: clock['now'])
    body = json.dumps({'choices': [{'message': {'content': CLAIM}}], 'message': {'content': CLAIM}}).encode()
    socket_timeouts = []

    class Response:
        fp = SimpleNamespace(raw=SimpleNamespace(_sock=SimpleNamespace(settimeout=socket_timeouts.append)))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            clock['now'] = 20.0
            return body

        def read1(self, size):
            clock['now'] += 2.0
            return body[:1]

    monkeypatch.setattr('fortune_agents.llm_agent.request.urlopen', lambda *a, **k: Response())
    answerer = LLMAnswerer()
    _, meta = answerer.generate('看事业', REFS, response_mode='reading', timeout_override=5.0)
    assert meta['used'] == 'fallback' and 'timed out' in meta['error']
    assert socket_timeouts and all(0 < timeout <= 5 for timeout in socket_timeouts)
    assert clock['now'] <= 6.0


def test_http_deadline_with_real_local_streaming_socket():
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib import request

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Length', '100')
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b'x')
                    self.wfile.flush()
                    time.sleep(0.03)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        start = time.monotonic()
        with request.urlopen(f'http://127.0.0.1:{server.server_port}', timeout=2.0) as response:
            with pytest.raises(TimeoutError):
                LLMAnswerer._read_http_response(response, start + 0.25)
        assert time.monotonic() - start < 1.5
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_codex_metadata_identifies_the_terminal_model_error(monkeypatch):
    monkeypatch.setenv('DESTINY_LLM_PROVIDER', 'codex-local')
    answerer = LLMAnswerer()
    monkeypatch.setattr(answerer, '_codex_nested_state', lambda p: {'codex_nested_blocked': False})
    monkeypatch.setattr(answerer, '_codex_models_to_try', lambda **kwargs: ['first', 'last'])

    def external_call(**kwargs):
        raise RuntimeError('generation_output_invalid' if kwargs['model'] == 'first' else 'codex timed out after 60s')

    monkeypatch.setattr(answerer, '_call_codex_local', external_call)
    _, meta = answerer.generate('看事业', REFS, response_mode='reading')
    assert meta['tried_models'] == ['first', 'last']
    assert 'generation_output_invalid' in meta['error']
    assert meta['terminal_error'].startswith('last:')
    assert not System._malformed_generation_output(meta)


@pytest.mark.parametrize('provider, method', [
    ('codex-local', '_call_codex_local'), ('codewhale-deepseek', '_call_codewhale_deepseek'),
    ('openai', '_call_openai'), ('ollama', '_call_ollama'),
])
def test_repair_timeout_is_request_local_and_does_not_change_normal_calls(monkeypatch, provider, method):
    monkeypatch.setenv('DESTINY_LLM_PROVIDER', provider)
    monkeypatch.setenv('DESTINY_LLM_TIMEOUT', '300')
    monkeypatch.setenv('DESTINY_READING_LLM_TIMEOUT', '600')
    monkeypatch.setenv('OPENAI_API_KEY', 'offline-test-only')
    answerer = LLMAnswerer()
    calls = []
    monkeypatch.setattr(answerer, '_codex_nested_state', lambda p: {'codex_nested_blocked': False})

    def external_call(**kwargs):
        calls.append(kwargs)
        return reply()

    monkeypatch.setattr(answerer, method, external_call)
    first, _ = answerer.generate('用八字看事业', REFS, response_mode='reading', model_override='selected-test-model',
                                chart_facts=FACTS, timeout_override=12.5)
    second, _ = answerer.generate('用八字看事业', REFS, response_mode='reading', model_override='selected-test-model',
                                 chart_facts=FACTS)
    assert first == second == reply()
    assert len(calls) == 2
    assert calls[0]['timeout'] == 12.5
    assert calls[1].get('timeout', answerer.timeout) == (300 if provider == 'ollama' else 600)
    assert answerer.timeout == 300 and answerer.reading_timeout == 600
    if provider == 'openai':
        assert calls[0]['max_attempts'] == 1 and 'max_attempts' not in calls[1]
    if provider != 'ollama':
        assert all(c.get('model', c.get('model_override')) == 'selected-test-model' for c in calls)


def test_real_provider_failure_remains_distinct_from_degraded_book_mapping():
    result = System._formal_evidence_failure_response(
        question='看事业', used_query='事业', ocr=None, chart=None, verification=None, divination=None,
        llm={'used': 'fallback', 'error': 'codex timed out after 60s', 'provider': 'codex-local'},
        book_evidence={'required': True, 'passed': False, 'status': 'formal_generation_unverified'}, support={})
    assert result.book_evidence['status'] == 'formal_generation_failed'
    assert not result.support.get('reading_degraded')


def test_cancellation_during_repair_stops_before_another_call():
    cancelled = {'value': False}

    def stop(attempt, kwargs):
        if attempt == 2:
            cancelled['value'] = True

    system = object.__new__(System)
    system.interpretation_contract = Contract()
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        stop(len(calls), kwargs)
        return CLAIM, META

    system.answerer = SimpleNamespace(generate=generate)
    with pytest.raises(InterruptedError):
        system._generate_with_dynamic_repair(user_question='看事业', profile={}, divination_block=None,
            formal_reading=True, generation_kwargs={'question': '看事业', 'references': REFS, 'chart_facts': FACTS,
            'cancel_check': lambda: cancelled['value']}, references=REFS, response_mode='reading', fact_only=False)
    assert len(calls) == 2


@pytest.mark.parametrize('mode', ['reading','chat'])
def test_codex_reading_uses_structured_output_and_cleans_temp_schema(tmp_path,monkeypatch,mode):
    from fortune_agents import codex_runtime
    monkeypatch.setenv('DESTINY_CODEX_WORKDIR',str(tmp_path))
    monkeypatch.setenv('DESTINY_LLM_PROVIDER','codex-local')
    monkeypatch.setenv('DESTINY_ALLOW_NESTED_CODEX','true')
    a=LLMAnswerer()
    monkeypatch.setattr(a,'_resolve_codex_executable',lambda:'fake.exe')
    monkeypatch.setattr(codex_runtime,'reading_cli_options',lambda _:['--ignore-user-config'])
    seen={}
    def popen(cmd,**kw):
        seen['cmd']=cmd
        if mode=='reading':
            assert '--output-schema' in cmd
            seen['schema_path']=Path(cmd[cmd.index('--output-schema')+1])
            schema=json.loads(seen['schema_path'].read_text(encoding='utf-8'))
            assert {'reply','uses','meaning_support'} <= set(schema['required'])
            Path(cmd[cmd.index('-o')+1]).write_text(json.dumps({'reply':CLAIM,'uses':[usage()],
                'meaning_support':None},ensure_ascii=False),encoding='utf-8')
        else:
            assert '--output-schema' not in cmd
            Path(cmd[cmd.index('-o')+1]).write_text('自然聊天',encoding='utf-8')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr('fortune_agents.llm_agent.subprocess.Popen',popen)
    monkeypatch.setattr(a,'_communicate_cancellable',lambda *args,**kw:('',''))
    text=a._call_codex_local('匿名样例',REFS,'','gpt-6-astra',response_mode=mode,chart_facts=FACTS)
    if mode=='reading':
        assert Contract.validate_book_evidence(text,'reading',REFS,chart_facts=FACTS)['passed']
        assert not seen['schema_path'].exists()
    else:
        assert text=='自然聊天'


def test_timing_guard_keeps_verified_scope_when_chart_basis_contains_date():
    from fortune_agents.reading_evidence import enforce_timing_boundary
    use={**usage(),'claim':'2031年9月8日可能出现升职窗口。','chart_basis':'2031年9月8日正印透干'}
    evidence=Contract.validate_book_evidence(reply(use,body=use['claim']),'reading',REFS,chart_facts=use['chart_basis'])
    assert evidence['passed']
    cleaned,guard=enforce_timing_boundary(use['claim'],{},evidence)
    assert evidence['passed'] and evidence['used_evidence_ids']==['B1']
    assert '升职窗口' not in cleaned and '官印相生' in cleaned
    assert guard['withheld_claims']==1


@pytest.mark.parametrize('claim', ['****','````','__ __'])
def test_formatting_only_claim_never_counts_as_book_usage(claim):
    result=Contract.validate_book_evidence(reply({**usage(),'claim':claim},body='没有引用的正文'),
                                          'reading',REFS,chart_facts=FACTS)
    assert not result['passed']


def test_evidence_retry_is_checked_after_final_prose_sanitization():
    bad_claim='请提供排盘。'
    snapshot={'dynamic_repair':{'required':False,'coverage_complete':True}}
    result,calls=generate_system([(CLAIM,META),(reply({**usage(),'claim':bad_claim},body=bad_claim),META)],
                                snapshot=snapshot)
    assert len(calls)==3
    assert not result['book_evidence']['passed']
    assert bad_claim not in Contract.strip_evidence_usage(result['reply'])


@pytest.mark.parametrize('payload', [[],{}, {'reply':'','uses':[]},
    {'reply':'正文','uses':[{'evidence_id':'B1'}]}, {'reply':'正文','uses':'wrong'},
    {'reply':'EVIDENCE_USAGE_JSON: {}','uses':[]}])
def test_malformed_transport_cannot_be_displayed_as_reading(payload):
    with pytest.raises(RuntimeError,match='generation_output_invalid'):
        Contract.decode_reading_output(json.dumps(payload,ensure_ascii=False))


def test_structured_transport_keeps_meaning_report_separate_from_prose():
    from fortune_agents.meaning_support import extract_meaning_report
    meaning={'understanding':'测试映射'}
    output=Contract.decode_reading_output(json.dumps({'reply':CLAIM,'uses':[usage()],
        'meaning_support':meaning},ensure_ascii=False))
    assert extract_meaning_report(output)==meaning
    assert Contract.strip_evidence_usage(output)==CLAIM
