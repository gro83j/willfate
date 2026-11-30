"""Keep degraded readings out of graph/supervision, but retain request facts."""
from types import SimpleNamespace

import pytest

from test_history_lookup_routing import backend


@pytest.mark.parametrize('user_id', ['001', '002'])
def test_degraded_fact_reply_preserves_request_without_recording_a_reading(backend, monkeypatch, user_id):
    server, bridge, _ = backend
    bridge.job_manager.close()
    bridge.mock = False
    question = '朋友的八字乙亥 戊寅 乙卯 辛巳，请分析事业'
    chart = {'ok': True, 'preview': 'retained-current-chart'}
    repair = {'attempted': True, 'attempt_count': 2, 'succeeded': False, 'stop_reason': 'attempt_limit'}
    payload = {
        'question': question, 'chart': chart, 'reply': '当前四柱：乙亥 戊寅 乙卯 辛巳',
        'book_evidence': {'required': True, 'passed': False, 'status': 'formal_generation_unverified', 'repair': repair},
        'llm': {'used': 'offline', 'provider': 'none'},
        'support': {'formal_reading_blocked': True, 'reading_degraded': True,
                    'response_mode': 'fact_summary', 'request_retained': True, 'evidence_repair': repair},
    }
    calls = []

    def ask(**kwargs):
        calls.append(kwargs)
        return payload

    def forbidden(*args, **kwargs):
        pytest.fail('rejected formal reading reached persistence or supervision')

    monkeypatch.setattr(bridge, '_ensure_system', lambda: SimpleNamespace(ask=ask, to_dict=lambda value: value))
    monkeypatch.setattr(bridge, '_nested_codex_blocked', lambda *args: False)
    monkeypatch.setattr(bridge.orchestration, 'record_chat_completion', forbidden)
    monkeypatch.setattr(bridge, '_schedule_quality_supervision', forbidden)
    result = bridge.ask(server.user_context(user_id), question, force_mode='reading')
    assert len(calls) == 1 and calls[0]['subject_id'] == ('user:primary' if user_id == '001' else 'user:002')
    assert result['question'] == question and result['chart'] is chart
    assert result['support']['response_mode'] == 'fact_summary'
    assert result['support']['evidence_repair'] == repair
    assert not result['orchestration']['recorded']


def test_repair_progress_callbacks_remain_in_the_standard_model_stage():
    from stage_timing import StageTimer

    timer = StageTimer()
    timer.advance('model')
    timer.advance('model', 'evidence_repair_1_of_2')
    timer.advance('model', 'evidence_repair_2_of_2')
    timer.advance('postprocess')
    timer.complete()
    model_events = [event for event in timer.snapshot() if event.stage == 'model']
    assert len(model_events) == 1 and model_events[0].status == 'completed'
