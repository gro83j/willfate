import sys
from pathlib import Path

import pytest

from test_agent_orchestration_runtime import load_server_module, load_llm_agent_module

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'agent'))


@pytest.mark.parametrize('user_id', ['001', '002'])
@pytest.mark.parametrize('effort', ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'])
def test_sol61_choice_and_effort_reach_isolated_codex_environment(tmp_path, monkeypatch, user_id, effort):
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    ctx = server.UserContext(user_id, 'user:primary' if user_id == '001' else f'user:{user_id}', tmp_path / user_id, tmp_path / user_id / 'journal.json')
    policy = backend._chat_model_policy(ctx, 'gpt-6.1-sol', effort)
    monkeypatch.setattr(server, "_read_simple_env_file", lambda _: {})
    monkeypatch.setattr(server, "_read_codewhale_deepseek_base_url", lambda: "")
    env = backend._account_llm_environment(ctx, policy)
    assert policy['response_model'] == 'gpt-6.1-sol'
    assert policy['provider'] == 'codex-local'
    assert env['DESTINY_CODEX_MODEL'] == env['DESTINY_CODEX_FALLBACK_MODEL'] == 'gpt-6.1-sol'
    assert env['DESTINY_CODEX_CHAT_REASONING_EFFORT'] == effort
    assert env['DESTINY_CODEX_READING_REASONING_EFFORT'] == effort
    assert str(ctx.data_dir) in env['DESTINY_CODEX_WORKDIR']
    assert policy['privacy']['account_partition'] == user_id


def test_sol61_is_advertised_and_saved_job_roundtrip_keeps_selection():
    server = load_server_module()
    load_llm_agent_module()
    from fortune_agents.job_queue import ChatJobRequest
    backend = server.MingliBackend.__new__(server.MingliBackend)
    assert any(choice['id'] == 'gpt-6.1-sol' for choice in server.USER_SELECTABLE_CHAT_MODEL_CHOICES)
    for spelling in ['gpt-6.1-sol', 'gpt6.1sol', 'gpt_6_1_sol', ' GPT-6.1-SOL ']:
        assert backend._normalize_chat_model_choice(spelling) == 'gpt-6.1-sol'
    request = backend._chat_job_request({'message':'匿名排盘检查', 'session_id':'sol61-test', 'model_choice':'gpt-6.1-sol', 'reasoning_effort':'max'})
    restored = ChatJobRequest.from_private_dict(request.to_private_dict())
    assert restored.model_choice == 'gpt-6.1-sol' and restored.reasoning_effort == 'max'
    assert backend._normalize_chat_model_choice('unknown-model') == 'auto'
    assert backend._normalize_chat_reasoning_effort('not-an-effort') == server.DEFAULT_CHAT_REASONING_EFFORT


def test_sol61_environment_default_is_not_silently_replaced(monkeypatch, tmp_path):
    monkeypatch.setenv('MINGLI_DEFAULT_CHAT_MODEL_CHOICE', 'gpt-6.1-sol')
    server = load_server_module()
    backend = server.MingliBackend.__new__(server.MingliBackend)
    ctx = server.UserContext('001', 'user:primary', tmp_path, tmp_path / 'journal.json')
    assert backend._chat_model_policy(ctx)['response_model'] == 'gpt-6.1-sol'


@pytest.mark.parametrize('mode', ['chat','reading'])
@pytest.mark.parametrize('effort', ['low','medium','high','xhigh','max','ultra'])
def test_cli_arguments_use_selected_sol61_and_effort_without_running_cli(tmp_path, monkeypatch, mode, effort):
    module = load_llm_agent_module()
    monkeypatch.setenv('DESTINY_LLM_PROVIDER', 'codex-local')
    monkeypatch.setenv('DESTINY_CODEX_WORKDIR', str(tmp_path))
    monkeypatch.setenv('DESTINY_CODEX_CHAT_REASONING_EFFORT', effort)
    monkeypatch.setenv('DESTINY_CODEX_READING_REASONING_EFFORT', effort)
    answerer = module.LLMAnswerer()
    monkeypatch.setattr(answerer, '_codex_nested_state', lambda *args: {'codex_nested_blocked': False})
    monkeypatch.setattr(answerer, '_resolve_codex_executable', lambda: 'offline-codex-sentinel')
    captured = []
    class OfflineProcess:
        returncode = 0
        def __init__(self, command, **kwargs):
            captured.extend(command)
        def communicate(self, **kwargs):
            from pathlib import Path
            import json
            text = json.dumps({'reply':'offline verified','uses':[],'meaning_support':None}) if mode == 'reading' else 'offline verified'
            Path(captured[captured.index('-o') + 1]).write_text(text, encoding='utf-8')
            return 'diagnostic stream, not the answer', ''
    monkeypatch.setattr(module.subprocess, 'Popen', OfflineProcess)
    assert answerer._codex_models_to_try(model_override='gpt-6.1-sol') == ['gpt-6.1-sol']
    # The fake executable must also advertise the isolated exec capability.
    # Never probe or invoke an installed CLI in this argument-only unit test.
    monkeypatch.setattr('fortune_agents.codex_runtime.probe_runtime', lambda path: {
        'executable': path, 'version': '0.155.0', 'available': True, 'clean_config_supported': True,
    })
    result = answerer._call_codex_local('匿名检查', [], '', model='gpt-6.1-sol', response_mode=mode)
    assert module.InterpretationContract.strip_evidence_usage(result) == 'offline verified'
    assert ('--output-schema' in captured) is (mode == 'reading')
    assert captured[captured.index('-m') + 1] == 'gpt-6.1-sol'
    assert f'model_reasoning_effort="{effort}"' in captured
