import threading
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_user_notes_backend import load_server_module, make_context

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'agent'))


@pytest.fixture
def backend(tmp_path):
    server = load_server_module()
    app = server.MingliBackend.__new__(server.MingliBackend)
    app._journal_lock = threading.Lock()
    app._lock = threading.RLock()
    app.mock = False
    app._system = None
    return server, app, make_context(server, tmp_path)


def test_imported_dates_sort_by_diary_day_and_remain_private(backend):
    server, app, ctx = backend
    recent = app.create_journal(ctx, {'title': '原来的标题', 'content': '旧日记原文', 'journal_date': '2020-02-29'})['item']
    old = app.create_journal(ctx, {'content': '更早一篇', 'journal_date': '2010-01-01'})['item']
    assert [item['id'] for item in app.list_journal(ctx)['items']] == [recent['id'], old['id']]
    edited = app.update_journal(ctx, old['id'], {'journal_date': '2021-01-01'})['item']
    assert edited['created_at'] == old['created_at']
    assert edited['content'] == old['content'] and edited['privacy'] == 'private'
    assert app.list_journal(ctx)['items'][0]['id'] == old['id']
    other = make_context(server, ctx.data_dir / 'other')
    with pytest.raises(server.ClientError):
        app.update_journal(other, old['id'], {'journal_date': '2024-01-01'})
    assert app.list_journal(other)['items'] == []


@pytest.mark.parametrize('invalid', ['2026-02-30', '2025-02-29', 'yesterday', '2026-1-1', '2026-01-01junk'])
def test_bad_dates_rejected_without_modifying_existing_journal(backend, invalid):
    server, app, ctx = backend
    item = app.create_journal(ctx, {'content': '不能被覆盖', 'journal_date': '2020-01-01'})['item']
    with pytest.raises(server.ClientError):
        app.create_journal(ctx, {'content': 'new', 'journal_date': invalid})
    with pytest.raises(server.ClientError):
        app.update_journal(ctx, item['id'], {'content': 'bad replacement', 'journal_date': invalid})
    assert app.list_journal(ctx)['items'] == [item]


def test_actual_agent_warmup_does_not_generate_answer(backend):
    _, app, _ = backend
    calls = []
    app._ensure_system = lambda: calls.append('initialize') or object()
    assert app._warmup_agent_runtime()['ready'] is True
    assert calls == ['initialize']


def test_mock_startup_does_not_initialize_real_agent(backend):
    _, app, _ = backend
    app.mock = True
    app._ensure_system = lambda: pytest.fail('mock must not initialize live services')
    assert app._warmup_agent_runtime()['skipped'] is True


def test_acceptance_response_supplies_clock_before_first_poll(backend):
    _, app, ctx = backend
    record = SimpleNamespace(job_id='job', status='accepted', stage='accepted', session_id='test', accepted_at='2026-09-16T04:00:00Z')
    app.job_manager = SimpleNamespace(submit=lambda *args, **kw: record)
    accepted = app.submit_chat_job(ctx, {'message':'test', 'session_id':'test'})
    assert accepted['accepted_at'] == record.accepted_at
