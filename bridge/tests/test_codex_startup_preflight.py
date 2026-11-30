import threading
from types import SimpleNamespace

import pytest

from test_astra_model_selection_20260922 import load_server_module


def backend(provider='codex-local'):
    server=load_server_module()
    obj=server.MingliBackend.__new__(server.MingliBackend)
    obj.mock=False
    obj._lock=threading.Lock()
    obj._ensure_system=lambda:SimpleNamespace(answerer=SimpleNamespace(provider=provider,codex_bin='codex'))
    return obj


def test_startup_checks_codex_without_a_model_request(monkeypatch):
    b=backend()
    calls=[]
    def resolve(value):
        calls.append(value)
        return {'available':True,'version':'0.155.0','clean_config_supported':True}
    monkeypatch.setattr('fortune_agents.codex_runtime.resolve_runtime',resolve)
    result=b._warmup_agent_runtime()
    assert calls==['codex']
    assert result['codex_version']=='0.155.0' and result['codex_ready']


def test_startup_does_not_claim_ready_when_program_probe_failed(monkeypatch):
    b=backend()
    monkeypatch.setattr('fortune_agents.codex_runtime.resolve_runtime',lambda _: {
        'available':False,'exists':True,'error_code':'codex_probe_failed','probe_stage':'help','failure_kind':'timeout'})
    with pytest.raises(RuntimeError,match='codex_probe_failed'):
        b._warmup_agent_runtime()


def test_other_provider_does_not_depend_on_codex_probe(monkeypatch):
    b=backend('codewhale-deepseek')
    monkeypatch.setattr('fortune_agents.codex_runtime.resolve_runtime',lambda _:pytest.fail('other provider is out of scope'))
    assert b._warmup_agent_runtime()['ready']
