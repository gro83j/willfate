from pathlib import Path
import importlib
from types import SimpleNamespace

import pytest

from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.orchestrator import DestinyStudioAgentSystem


def runtime():
    assert importlib.util.find_spec('fortune_agents.codex_runtime'), 'managed runtime selection missing'
    return importlib.import_module('fortune_agents.codex_runtime')


def test_newer_app_cli_wins_over_old_path_without_changing_global_install(tmp_path, monkeypatch):
    r = runtime()
    old, new = tmp_path/'old.cmd', tmp_path/'app.exe'
    old.touch(); new.touch()
    monkeypatch.setattr(r, '_candidates', lambda configured: [str(old), str(new)])
    monkeypatch.setattr(r, 'probe_runtime', lambda path: {'executable':path,'version':'0.145.0' if path==str(old) else '0.155.0-alpha.16.4', 'clean_config_supported':path==str(new)})
    assert r.resolve_runtime('codex')['executable'] == str(new)


def test_explicit_binary_is_not_silently_replaced(tmp_path, monkeypatch):
    r = runtime()
    binary = tmp_path/'chosen.exe'; binary.touch()
    monkeypatch.setattr(r, 'probe_runtime', lambda path: {'executable':path,'version':'0.145.0','clean_config_supported':False})
    assert r.resolve_runtime(str(binary))['executable'] == str(binary)
    with pytest.raises(RuntimeError, match='codex_upgrade_required'):
        r.reading_cli_options(str(binary))


def test_child_invocation_ignores_unrelated_global_tools_but_keeps_auth_home(monkeypatch):
    r = runtime()
    monkeypatch.setenv('CODEX_HOME','scoped-account-home')
    monkeypatch.setattr(r, 'probe_runtime', lambda path: {'executable':path,'version':'0.155.0','clean_config_supported':True})
    args = r.reading_cli_options('test.exe')
    assert '--ignore-user-config' in args and '--ephemeral' in args
    assert 'features.apps=false' in args and 'features.shell_tool=false' in args
    import os
    assert os.environ['CODEX_HOME'] == 'scoped-account-home'


def test_model_compatibility_cause_is_not_buried_under_mcp_noise():
    message = ('ERROR rmcp Transport channel closed at http://127.0.0.1:22346/mcp\n'
               'ERROR missing field `base_instructions`\n'
               'ERROR The gpt-6-astra model requires a newer version of Codex. Please upgrade.')
    summary = LLMAnswerer._summarize_error(message, limit=130)
    assert 'requires a newer version' in summary
    assert LLMAnswerer._is_provider_unavailable(summary)


def test_failed_model_is_not_reported_as_missing_books():
    response = DestinyStudioAgentSystem._formal_evidence_failure_response(
        question='用紫微看看事业',used_query='事业',ocr=None,chart=None,verification=None,divination=None,
        llm={'used':'fallback','provider':'codex-local','error':'gpt-6-astra model requires a newer version of Codex'},
        book_evidence={'required':True,'passed':False,'status':'formal_generation_unverified','candidate_count':2},support={})
    assert response.support['warning_code'] == 'codex_upgrade_required'
    assert response.book_evidence['status'] == 'formal_generation_failed'
    assert '重新检索' not in str(response.judgment_boundary)
    assert 'Codex' in response.reply
    assert response.graph is None


def test_empty_output_cannot_promote_stderr_to_an_answer(tmp_path, monkeypatch):
    r = runtime()
    for key in LLMAnswerer.CODEX_ACTIVE_MARKERS:
        monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv('DESTINY_CODEX_WORKDIR',str(tmp_path))
    monkeypatch.setenv('DESTINY_LLM_PROVIDER','codex-local')
    a = LLMAnswerer()
    monkeypatch.setattr(a,'_resolve_codex_executable',lambda:'fake.exe')
    monkeypatch.setattr(r,'probe_runtime',lambda path:{'executable':path,'version':'0.155.0','clean_config_supported':True})
    called=[]
    def popen(cmd, **kw):
        called.append(cmd)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr('fortune_agents.llm_agent.subprocess.Popen',popen)
    monkeypatch.setattr(a,'_communicate_cancellable',lambda *a,**kw:('','ERROR transport diagnostics only'))
    with pytest.raises(RuntimeError,match='empty output'):
        a._call_codex_local('anonymous test',[],'','gpt-6-astra')
    assert '--ignore-user-config' in called[0]
    assert called[0][called[0].index('-s')+1] == 'read-only'
