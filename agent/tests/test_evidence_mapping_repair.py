"""A completed reading needs citation association, not another full reading."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fortune_agents.interpretation_contract import InterpretationContract as Contract
from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.orchestrator import DestinyStudioAgentSystem as System
from test_formal_generation_recovery import CLAIM, FACTS, REFS, META, reply, usage


EMPTY = CLAIM + '\nEVIDENCE_USAGE_JSON: {"uses": []}'


def run_repair(responses, reading_timeout=600):
    system = object.__new__(System)
    system.interpretation_contract = Contract()
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        return responses[min(len(calls) - 1, len(responses) - 1)]

    system.answerer = SimpleNamespace(generate=generate, reading_timeout=reading_timeout)
    result = system._generate_with_dynamic_repair(user_question='用八字看事业', profile={},
        divination_block=None, formal_reading=True, generation_kwargs={
            'question': 'ORIGINAL_FULL_CONTEXT', 'references': REFS, 'chart_facts': FACTS,
            'response_mode': 'reading', 'model_override': 'gpt-6.1-sol',
            'user_context': 'UNRELATED_PRIVATE_CONTEXT', 'conversation_history': []},
        references=REFS, response_mode='reading', fact_only=False)
    return result, calls


def test_empty_mapping_uses_a_compact_immutable_draft_task_and_adequate_budget():
    result, calls = run_repair([(EMPTY, META), (reply(), META)])
    assert len(calls) == 2 and result['book_evidence']['passed']
    repair = calls[1]
    assert repair['evidence_draft'] == EMPTY
    assert 'ORIGINAL_FULL_CONTEXT' not in repair['question']
    assert repair['question'].startswith('用八字看事业')
    assert 60 < repair['timeout_override'] <= 180
    assert repair['model_override'] == 'gpt-6.1-sol'
    assert repair['references'] == REFS and repair['chart_facts'] == FACTS
    assert result['book_evidence']['repair']['task'] == 'evidence_mapping'


def test_repair_timeout_does_not_destroy_a_completed_primary_generation():
    timeout = {'used': 'fallback', 'provider': 'codex-local', 'error': 'codex timed out after 180s'}
    result, calls = run_repair([(EMPTY, META), ('failed fallback', timeout), (reply(), META)])
    assert len(calls) == 3 and result['book_evidence']['passed']
    assert calls[1]['evidence_draft'] == calls[2]['evidence_draft'] == EMPTY
    assert result['book_evidence']['repair']['failures'][0]['code'] == 'generation_timeout'


def test_exhausted_mapping_timeout_keeps_fact_fallback_and_true_diagnostics():
    timeout = {'used': 'fallback', 'provider': 'codex-local', 'error': 'codex timed out after 180s'}
    result, calls = run_repair([(EMPTY, META), ('failed fallback', timeout)])
    assert len(calls) == 3
    assert result['llm']['used'] == META['used'] and result['reply'] == EMPTY
    assert not result['book_evidence']['passed']
    assert result['book_evidence']['repair']['stop_reason'] == 'repair_generation_timeout'
    response = System._formal_evidence_failure_response(question='看事业', used_query='事业', chart=None,
        ocr=None, verification=None, divination=None, llm=result['llm'], book_evidence=result['book_evidence'], support={})
    assert response.support['reading_degraded']
    assert response.book_evidence['status'] == 'formal_generation_unverified'
    assert 'failed fallback' not in response.reply and CLAIM not in response.reply


def test_mapping_repair_does_not_retry_authentication_outages():
    auth = {'used': 'fallback', 'provider': 'codex-local', 'error': '401 unauthorized'}
    result, calls = run_repair([(EMPTY, META), ('failed fallback', auth)])
    assert len(calls) == 2
    assert result['llm']['used'] == META['used']
    assert result['book_evidence']['repair']['failures'][0]['code'] == 'generation_auth_failed'


def test_terminal_authentication_failure_is_not_masked_by_an_earlier_repair_timeout():
    timeout = {'used': 'fallback', 'provider': 'codex-local', 'error': 'codex timed out after 180s'}
    auth = {'used': 'fallback', 'provider': 'codex-local', 'error': '401 unauthorized'}
    result, calls = run_repair([(EMPTY, META), ('timeout', timeout), ('auth failed', auth)])
    assert len(calls) == 3
    assert result['book_evidence']['repair']['stop_reason'] == 'repair_generation_auth_failed'
    response = System._formal_evidence_failure_response(question='看事业', used_query='事业', chart=None,
        ocr=None, verification=None, divination=None, llm=result['llm'], book_evidence=result['book_evidence'], support={})
    assert '登录' in response.reply and '核对超时' not in response.reply
    assert [item['code'] for item in response.support['evidence_repair']['failures']] == [
        'generation_timeout', 'generation_auth_failed']


def test_repair_budget_does_not_exceed_account_timeout():
    _, calls = run_repair([(EMPTY, META), (reply(), META)], reading_timeout=45)
    assert calls[1]['timeout_override'] <= 45


def test_mapping_decoder_keeps_original_prose_and_meaning_metadata():
    meaning = {'understanding': 'original meaning'}
    original = CLAIM + '\nEVIDENCE_USAGE_JSON: ' + json.dumps({'uses': [], 'meaning_support': meaning})
    mapped = Contract.decode_evidence_mapping_output(json.dumps({'uses': [usage()]}), original)
    assert Contract.strip_evidence_usage(mapped) == CLAIM
    assert Contract._evidence_payload(mapped)[0]['meaning_support'] == meaning
    assert Contract.validate_book_evidence(mapped, 'reading', REFS, chart_facts=FACTS)['passed']


@pytest.mark.parametrize('payload', [{'uses': [{'evidence_id': 'B1'}]}, {'uses': [] , 'reply': 'model rewrite'},
                                     {'uses': 'wrong'}, {'uses': [{'evidence_id': 'B1', 'claim': CLAIM}]}])
def test_mapping_decoder_never_accepts_rewritten_prose_or_incomplete_metadata(payload):
    with pytest.raises(RuntimeError, match='generation_output_invalid'):
        Contract.decode_evidence_mapping_output(json.dumps(payload), EMPTY)


def test_mapping_prompt_excludes_unrelated_context_and_keeps_exact_authorities():
    prompt = LLMAnswerer._build_prompt('用八字看事业', REFS, response_mode='reading', chart_facts=FACTS,
        evidence_draft=EMPTY, user_context='UNRELATED_PRIVATE_CONTEXT',
        conversation_history=[{'role': 'user', 'content': 'OLD_UNRELATED'}])
    assert 'UNRELATED_PRIVATE_CONTEXT' not in prompt and 'OLD_UNRELATED' not in prompt
    assert FACTS in prompt and REFS[0]['snippet'] in prompt and CLAIM in prompt
    assert 'meaning_support' not in Contract.evidence_mapping_schema()['properties']
    assert set(Contract.evidence_mapping_schema()['properties']) == {'uses'}


@pytest.mark.parametrize('provider, method', [('codex-local', '_call_codex_local'),
    ('openai', '_call_openai'), ('ollama', '_call_ollama'), ('codewhale-deepseek', '_call_codewhale_deepseek')])
def test_provider_mapping_transport_is_decoded_into_the_same_draft(monkeypatch, provider, method):
    monkeypatch.setenv('DESTINY_LLM_PROVIDER', provider)
    monkeypatch.setenv('OPENAI_API_KEY', 'offline-only')
    answerer = LLMAnswerer()
    monkeypatch.setattr(answerer, '_codex_nested_state', lambda *a: {'codex_nested_blocked': False})
    seen = []

    def external_call(**kwargs):
        seen.append(kwargs)
        return json.dumps({'uses': [usage()]})

    monkeypatch.setattr(answerer, method, external_call)
    text, meta = answerer.generate('用八字看事业', REFS, response_mode='reading', chart_facts=FACTS,
        model_override='selected-model', timeout_override=180, evidence_draft=EMPTY)
    assert meta['used'] != 'fallback' and len(seen) == 1
    assert seen[0]['evidence_draft'] == EMPTY
    assert Contract.strip_evidence_usage(text) == CLAIM
    assert Contract.validate_book_evidence(text, 'reading', REFS, chart_facts=FACTS)['passed']


def test_native_codex_mapping_schema_keeps_the_selected_effort_and_draft(monkeypatch):
    monkeypatch.setenv('DESTINY_LLM_PROVIDER', 'codex-local')
    monkeypatch.setenv('DESTINY_CODEX_READING_REASONING_EFFORT', 'max')
    answerer = LLMAnswerer()
    monkeypatch.setattr(answerer, '_codex_nested_state', lambda *a: {'codex_nested_blocked': False})
    monkeypatch.setattr(answerer, '_resolve_codex_executable', lambda: 'offline-codex.exe')
    monkeypatch.setattr('fortune_agents.codex_runtime.reading_cli_options', lambda *a: [])
    seen = {}

    def popen(command, **kwargs):
        seen['command'] = command
        schema_path = Path(command[command.index('--output-schema') + 1])
        seen['schema'] = json.loads(schema_path.read_text(encoding='utf-8'))
        seen['schema_path'] = schema_path
        Path(command[command.index('-o') + 1]).write_text(json.dumps({'uses': [usage()]}), encoding='utf-8')
        return SimpleNamespace(returncode=0)

    def communicate(proc, **kwargs):
        seen['prompt'] = kwargs['input_text']
        seen['timeout'] = kwargs['timeout']
        return '', ''

    monkeypatch.setattr('fortune_agents.llm_agent.subprocess.Popen', popen)
    monkeypatch.setattr(answerer, '_communicate_cancellable', communicate)
    text, meta = answerer.generate('用八字看事业', REFS, response_mode='reading', chart_facts=FACTS,
        model_override='gpt-6.1-sol', evidence_draft=EMPTY, timeout_override=180, user_context='UNRELATED_PRIVATE_CONTEXT')
    assert meta['used'] == 'codex-local' and meta['model'] == 'gpt-6.1-sol'
    assert set(seen['schema']['properties']) == {'uses'}
    assert 'model_reasoning_effort="max"' in seen['command']
    assert 'UNRELATED_PRIVATE_CONTEXT' not in seen['prompt']
    assert seen['timeout'] == 180 and not seen['schema_path'].exists()
    assert Contract.strip_evidence_usage(text) == CLAIM


@pytest.mark.parametrize('recovers', [False, True])
def test_real_friend_pipeline_mapping_timeout_does_not_recalculate_or_persist_bad_reading(tmp_path, monkeypatch, recovers):
    from fortune_agents.config import Settings
    from fortune_agents.temporal_scope import extract_temporal_scope

    for key, value in {'DESTINY_GRAPH_ENABLED': 'false', 'DESTINY_GRAPH_WRITE_ENABLED': 'false',
        'DESTINY_MEM0_ENABLED': 'false', 'DESTINY_GRAPHITI_ENABLED': 'false', 'DESTINY_LLM_PROVIDER': 'none',
        'DESTINY_BOOK_RERANK_ENABLED': '0', 'DESTINY_EVAL_LOG': str(tmp_path / 'eval.jsonl')}.items():
        monkeypatch.setenv(key, value)
    settings = Settings(base_dir=tmp_path, books_dir=tmp_path / 'books', memory_dir=tmp_path / 'memory',
        memory_db_path=tmp_path / 'memory.db', book_db_path=tmp_path / 'books.db',
        legacy_db_path=tmp_path / 'legacy.db', db_path=tmp_path / 'memory.db')
    system = System(settings)
    calls = []
    try:
        monkeypatch.setattr(system, 'get_profile', lambda *a, **k: pytest.fail('friend read accessed owner profile'))
        monkeypatch.setattr(system.chart_verifier, '_run_cantian_bazi', lambda *a, **k: pytest.fail('recalculated friend chart'))
        monkeypatch.setattr(system.chart_verifier, '_run_taibu_bazi', lambda *a, **k: pytest.fail('recalculated friend chart'))
        monkeypatch.setattr(system, '_preflight_divination_snapshot', lambda q, p: {'ok': True, 'tools': {}, 'temporal_scope': extract_temporal_scope(q)})
        monkeypatch.setattr(system.book_vector_client, 'health_check', lambda: SimpleNamespace(to_dict=lambda: {'available': False}))
        monkeypatch.setattr(system, '_retrieve_references_for_request', lambda *a, **k: REFS)
        monkeypatch.setenv('DESTINY_LLM_PROVIDER', 'codex-local')
        monkeypatch.setattr(system.answerer, '_codex_nested_state', lambda *a: {'codex_nested_blocked': False})

        def external_call(**kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return EMPTY
            assert kwargs['evidence_draft'] == EMPTY
            assert '乙卯' in kwargs['chart_facts']
            if len(calls) == 2 or not recovers:
                raise RuntimeError('codex timed out after 180s')
            return json.dumps({'uses': [{**usage(), 'chart_basis': '"day_master": "乙"'}]})

        monkeypatch.setattr(system.answerer, '_call_codex_local', external_call)
        result = system.ask('我朋友的八字乙亥 戊寅 乙卯 辛巳，请分析事业', subject_id='user:primary',
                            force_mode='reading', llm_model_override='gpt-6.1-sol')
        assert len(calls) == 3
        assert result.verification['status'] == 'provided_four_pillars'
        assert result.book_evidence['repair']['failures'][0]['code'] == 'generation_timeout'
        assert not system.db.all_memories()
        if recovers:
            assert result.book_evidence['passed'] and CLAIM in result.reply
        else:
            assert not result.book_evidence['passed'] and result.support['reading_degraded']
            assert '乙亥 戊寅 乙卯 辛巳' in result.reply and CLAIM not in result.reply
            assert result.graph is None and not result.references
    finally:
        system.close()
