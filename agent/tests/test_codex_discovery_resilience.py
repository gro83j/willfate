from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys

import pytest

import fortune_agents.codex_runtime as runtime
from fortune_agents.llm_agent import LLMAnswerer


@pytest.fixture(autouse=True)
def clear_cache():
    runtime._probe.cache_clear()
    yield
    runtime._probe.cache_clear()


def response(command):
    return SimpleNamespace(returncode=0, stdout='codex-cli 0.155.0-alpha.16.4\n' if command[-1]=='--version' else 'Usage: codex exec --ignore-user-config', stderr='')


def test_transient_timeout_does_not_poison_process_lifetime(tmp_path,monkeypatch):
    exe=tmp_path/'codex.exe';exe.touch()
    calls=[]
    def run(command,**kwargs):
        calls.append(command)
        if len(calls)==1: raise subprocess.TimeoutExpired(command,8)
        return response(command)
    monkeypatch.setattr(runtime.subprocess,'run',run)
    assert runtime.probe_runtime(str(exe))['available'] is False
    assert runtime.probe_runtime(str(exe))['available'] is True
    assert len(calls)==3
    assert runtime.probe_runtime(str(exe))['available'] is True
    assert len(calls)==3, 'successful capability checks should still be cached'


def test_help_startup_failure_does_not_discard_version_or_get_cached(tmp_path,monkeypatch):
    exe=tmp_path/'codex.exe';exe.touch()
    calls=[]
    def run(command,**kwargs):
        calls.append(command)
        if len(calls)==2: raise OSError(22,'bad standard input')
        return response(command)
    monkeypatch.setattr(runtime.subprocess,'run',run)
    first=runtime.probe_runtime(str(exe))
    assert first['version']=='0.155.0-alpha.16.4'
    assert first['error_code']=='codex_probe_failed' and first['probe_stage']=='help'
    assert runtime.probe_runtime(str(exe))['available']


def test_probe_uses_detached_stdin_and_sufficient_cold_start_budget(tmp_path,monkeypatch):
    exe=tmp_path/'codex.exe';exe.touch()
    calls=[]
    def run(command,**kwargs):
        calls.append(kwargs)
        return response(command)
    monkeypatch.setattr(runtime.subprocess,'run',run)
    assert runtime.probe_runtime(str(exe))['available']
    assert all(c.get('stdin')==subprocess.DEVNULL and c['timeout']>=20 for c in calls)
    assert all(Path(c['cwd'])==exe.parent for c in calls)


def test_discovery_recovers_once_without_a_model_request(tmp_path,monkeypatch):
    exe=tmp_path/'codex.exe';exe.touch()
    monkeypatch.setattr(runtime,'_candidates',lambda _: [str(exe)])
    calls=[]
    def probe(path):
        calls.append(path)
        return {'executable':path,'available':len(calls)>1,'exists':True,
                'version':'0.155.0','clean_config_supported':len(calls)>1,'error_code':'codex_probe_failed'}
    monkeypatch.setattr(runtime,'probe_runtime',probe)
    assert runtime.resolve_runtime()['available']
    assert len(calls)==2


def test_failed_probe_is_not_missing_executable_and_retries_are_bounded(tmp_path,monkeypatch):
    exe=tmp_path/'codex.exe';exe.touch()
    monkeypatch.setattr(runtime,'_candidates',lambda _: [str(exe)])
    calls=[]
    def probe(path):
        calls.append(path)
        return {'executable':path,'available':False,'exists':True,'version':'','clean_config_supported':False,
                'error_code':'codex_probe_failed','probe_stage':'version','failure_kind':'timeout'}
    monkeypatch.setattr(runtime,'probe_runtime',probe)
    info=runtime.resolve_runtime()
    assert info['executable']==str(exe) and info['available'] is False
    assert len(calls)==2
    with pytest.raises(RuntimeError,match='codex_probe_failed'):
        runtime.reading_cli_options(str(exe))
    assert runtime.generation_failure('codex_probe_failed: version timeout')['code']=='codex_probe_failed'


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows desktop Codex install layout')
def test_desktop_binary_does_not_fall_back_to_old_npm_shim(tmp_path,monkeypatch):
    app=tmp_path/'local'/'OpenAI'/'Codex'/'bin'/'test-install'/'codex.exe'
    app.parent.mkdir(parents=True);app.touch()
    shim=tmp_path/'codex.cmd';shim.touch()
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path/'local'))
    monkeypatch.setattr(runtime.shutil,'which',lambda _: str(shim))
    paths=runtime._candidates('codex')
    assert paths==[str(app)]


def test_no_executable_has_specific_configuration_error(monkeypatch):
    monkeypatch.setattr(runtime,'_candidates',lambda _: [])
    assert runtime.resolve_runtime()['error_code']=='codex_not_found'
    assert runtime.generation_failure('codex executable not found: codex')['code']=='codex_not_found'


def test_generation_does_not_launch_after_failed_local_preflight(tmp_path,monkeypatch):
    for name in LLMAnswerer.CODEX_ACTIVE_MARKERS: monkeypatch.delenv(name,raising=False)
    monkeypatch.setenv('DESTINY_CODEX_WORKDIR',str(tmp_path))
    monkeypatch.setenv('DESTINY_LLM_PROVIDER','codex-local')
    a=LLMAnswerer()
    monkeypatch.setattr(runtime,'resolve_runtime',lambda _: {'executable':str(tmp_path/'installed.exe'),'available':False,'exists':True,
        'version':'','clean_config_supported':False,'error_code':'codex_probe_failed','probe_stage':'version','failure_kind':'timeout'})
    monkeypatch.setattr(runtime,'probe_runtime',lambda _:pytest.fail('do not duplicate failed preflight during the same request'))
    monkeypatch.setattr('fortune_agents.llm_agent.subprocess.Popen',lambda *a,**k:pytest.fail('must not launch the model'))
    with pytest.raises(RuntimeError,match='codex_probe_failed'):
        a._call_codex_local('offline',[],'','gpt-6-astra')
    health=a.health()
    assert health['codex_available'] is False
    assert health['codex_probe_error']=='codex_probe_failed'


def test_missing_program_does_not_retry_through_other_models(tmp_path,monkeypatch):
    for name in LLMAnswerer.CODEX_ACTIVE_MARKERS: monkeypatch.delenv(name,raising=False)
    monkeypatch.setenv('DESTINY_CODEX_WORKDIR',str(tmp_path))
    monkeypatch.setenv('DESTINY_LLM_PROVIDER','codex-local')
    monkeypatch.setenv('DESTINY_CODEX_MODEL','gpt-6-astra')
    monkeypatch.setenv('DESTINY_CODEX_FALLBACK_MODEL','gpt-5.6-terra')
    monkeypatch.setattr(runtime,'_candidates',lambda _:[])
    a=LLMAnswerer()
    _,meta=a.generate('offline check',[],response_mode='reading')
    assert meta['tried_models']==['gpt-6-astra']
    assert 'codex_not_found' in meta['error']


@pytest.mark.parametrize('changed',[False,True])
def test_retry_keeps_known_version_only_for_the_same_file(tmp_path,monkeypatch,changed):
    exe=tmp_path/'codex.exe';exe.touch()
    monkeypatch.setattr(runtime,'_candidates',lambda _: [str(exe)])
    results=iter([
        {'executable':str(exe),'available':False,'exists':True,'version':'0.155.0','modified_ns':1,'error_code':'codex_probe_failed'},
        {'executable':str(exe),'available':False,'exists':True,'version':'','modified_ns':2 if changed else 1,'error_code':'codex_probe_failed'},
    ])
    monkeypatch.setattr(runtime,'probe_runtime',lambda _: next(results))
    result=runtime.resolve_runtime()
    assert result['available'] is False
    assert result['version']==('' if changed else '0.155.0')
