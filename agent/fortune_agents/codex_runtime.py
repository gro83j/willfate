"""Select an installed compatible CLI and keep reading-only calls isolated.

Never change global Codex configuration or credentials: other projects may be
using their MCP servers concurrently. Probes below do not invoke a model.
"""
from functools import lru_cache
import os
from pathlib import Path
import re
import shutil
import subprocess


def _version(value):
    m = re.search(r'(\d+)\.(\d+)\.(\d+)', str(value))
    return tuple(map(int, m.groups())) if m else (0, 0, 0)


def _candidates(configured: str) -> list[str]:
    name = os.path.expandvars(configured.strip().strip('"')) or 'codex'
    if name not in {'codex', 'codex.exe', 'codex.cmd'}:
        p = Path(name).expanduser()
        return [str(p)] if p.is_file() else ([found] if (found := shutil.which(name)) else [])
    if os.name == 'nt':
        roots = [Path(os.getenv('LOCALAPPDATA') or Path.home()/'AppData'/'Local'), Path.home()/'AppData'/'Local']
        for root in dict.fromkeys(roots):
            bundled = [str(p) for p in (root/'OpenAI'/'Codex'/'bin').glob('*/codex.exe') if p.is_file()]
            if bundled:
                # A busy/new desktop CLI must not silently fall back to the old
                # npm wrapper that already rejected Astra on this machine.
                return bundled
    found = shutil.which(name)
    return [found] if found else []


class _ProbeFailure(RuntimeError):
    def __init__(self, info: dict):
        super().__init__('codex_probe_failed')
        self.info = info


@lru_cache(maxsize=16)
def _probe(path: str, modified: int) -> dict:
    info = {'executable': path, 'version': '', 'exists': True, 'modified_ns': modified,
            'available': False, 'clean_config_supported': False}
    stage = 'version'
    try:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
        options = dict(capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       cwd=str(Path(path).parent), encoding='utf-8', errors='replace',
                       timeout=20, creationflags=flags)
        version = subprocess.run([path, '--version'], **options)
        match = re.search(r'codex-cli\s+(\d+\.\d+\.\d+[^\s]*)', version.stdout + '\n' + version.stderr)
        if version.returncode or not match:
            raise _ProbeFailure({**info, 'error_code':'codex_probe_failed', 'probe_stage':stage,
                                 'failure_kind':'exit_status' if version.returncode else 'invalid_version',
                                 'return_code':version.returncode})
        info['version'] = match.group(1)
        stage = 'help'
        help_result = subprocess.run([path, 'exec', '--help'], **options)
        if help_result.returncode:
            raise _ProbeFailure({**info, 'error_code':'codex_probe_failed', 'probe_stage':stage,
                                 'failure_kind':'exit_status', 'return_code':help_result.returncode})
        return {**info, 'available': True,
                'clean_config_supported': '--ignore-user-config' in help_result.stdout}
    except (OSError, subprocess.SubprocessError) as exc:
        # Exceptions are not cached by lru_cache. Only successful version/help
        # checks may survive between requests; a transient failure can recover.
        raise _ProbeFailure({**info, 'error_code':'codex_probe_failed', 'probe_stage':stage,
                             'failure_kind':'timeout' if isinstance(exc, subprocess.TimeoutExpired) else 'launch_error',
                             'os_error':getattr(exc, 'winerror', None) or getattr(exc, 'errno', None)}) from exc


def probe_runtime(path: str) -> dict:
    try:
        return dict(_probe(path, Path(path).stat().st_mtime_ns))
    except _ProbeFailure as exc:
        return dict(exc.info)
    except FileNotFoundError:
        return {'executable': path, 'version': '', 'exists':False, 'available':False,
                'clean_config_supported':False, 'error_code':'codex_not_found'}
    except OSError:
        return {'executable': path, 'version': '', 'exists':True, 'available':False,
                'clean_config_supported':False, 'error_code':'codex_probe_failed',
                'probe_stage':'stat', 'failure_kind':'file_access_error'}


def resolve_runtime(configured: str = 'codex') -> dict:
    found = []
    known_versions = {}
    for attempt in range(2):
        found = [probe_runtime(p) for p in _candidates(configured)]
        for info in found:
            identity = (info.get('executable'), info.get('modified_ns'))
            if type(identity[1]) is int:
                if info.get('version'):
                    known_versions[identity] = info['version']
                elif identity in known_versions:
                    info['version'] = known_versions[identity]
        ready = [p for p in found if p.get('available', True)]
        if ready:
            return max(ready, key=lambda p: (_version(p['version']), bool(p['clean_config_supported'])))
        if not any(p.get('exists', True) for p in found):
            break
        # Retry discovery/probing once, without sending a model request.
    existing = [p for p in found if p.get('exists', True)]
    return max(existing, key=lambda p: _version(p['version']),
               default={'executable':'', 'version':'', 'exists':False, 'available':False,
                        'clean_config_supported':False, 'error_code':'codex_not_found'})


def probe_failure_message(info: dict) -> str:
    code = info.get('error_code') or 'codex_probe_failed'
    if code == 'codex_not_found':
        return 'codex_not_found: no installed Codex executable was discovered'
    return f"codex_probe_failed: installed CLI {info.get('probe_stage', 'startup')} check failed ({info.get('failure_kind', 'unknown')}); no model request was sent"


def reading_cli_options(executable: str) -> list[str]:
    info = probe_runtime(executable)
    if info.get('available') is False:
        raise RuntimeError(probe_failure_message(info))
    if not info.get('clean_config_supported'):
        raise RuntimeError('codex_upgrade_required: installed Codex needs a newer version supporting isolated noninteractive generation')
    # All charts/books are provided by WillFate; the generator needs no shell,
    # apps, global research MCP, or writable directories. Auth still uses the
    # caller's CODEX_HOME (the documented semantics of ignore-user-config).
    return ['--ignore-user-config', '--ephemeral', '-c', 'features.apps=false',
            '-c', 'features.shell_tool=false', '-c', 'features.unified_exec=false',
            '-c', 'project_doc_max_bytes=0']


def generation_failure(error: str) -> dict:
    text = str(error or '').lower()
    rules = (
        (('codex_probe_failed',), 'codex_probe_failed', '已找到 Codex 程序，但本机启动检查未通过；尚未发送模型请求。',
         '后台会重新探测，不会把临时超时永久记成未安装；如持续失败，检查程序启动耗时或文件访问错误。'),
        (('codex_not_found', 'codex executable not found'), 'codex_not_found', '当前后台没有找到 Codex 程序路径。',
         '核对当前启动账号及 Codex 安装位置；这不是模型网络或书证故障。'),
        (('requires a newer version', 'codex_upgrade_required', 'missing field `base_instructions`'),
         'codex_upgrade_required', 'Codex 版本与所选模型不兼容，本次未生成正式解盘。', '更新或选择兼容的 Codex CLI 后重试，无需重新输入排盘资料。'),
        (('timed out', 'timeout'), 'generation_timeout', '模型生成超时，本次未形成正式解盘。', '稍后重试；后台可按任务编号检查耗时阶段。'),
        (('rate limit','429'), 'generation_rate_limited', '模型服务当前限流。', '等待限额恢复后重试。'),
        (('401','unauthorized','not logged in','authentication'), 'generation_auth_failed', '模型登录状态不可用。', '恢复当前账号的 Codex 登录后重试。'),
        (('empty output','empty response'), 'generation_empty', '模型没有返回可验证的回答。', '重试生成；本次工具日志不会作为解盘正文。'),
        (('model_not_found','model is not supported','invalid model'), 'generation_model_unavailable', '所选模型当前不可用。', '核对当前账号的模型可用性，不自动冒充已用所选模型。'),
    )
    for markers, code, message, action in rules:
        if any(m in text for m in markers):
            return {'code':code, 'message':message, 'action':action}
    return {'code':'generation_provider_failed', 'message':'模型调用失败，本次未形成正式解盘。',
            'action':'检查模型服务或网络后重试；并非要求用户重新寻找书证。'}
