import sqlite3

from test_task1_runtime_chat_jobs_20260830 import _store
from fortune_agents.job_queue import ChatJobRequest


def test_followup_context_is_only_completed_questions_in_same_account_and_session(tmp_path):
    store = _store(tmp_path, '001')
    def add(session, message, status='completed'):
        row = store.create(ChatJobRequest(message=message, session_id=session))
        with sqlite3.connect(store.db_path) as db:
            db.execute('UPDATE chat_jobs SET status=? WHERE job_id=?', (status, row.job_id))
    add('a', '桃花怎么样')
    add('b', '另一会话不能被读取')
    add('a', '失败内容不能沿用', 'failed')
    add('a', '当前运行中内容', 'running')
    other = _store(tmp_path, '002')
    other.create(ChatJobRequest(message='另一账号的私密资料', session_id='a'))
    assert store.recent_questions('a') == ['桃花怎么样']
    assert store.recent_questions('missing') == []
    assert other.recent_questions('a') == []
