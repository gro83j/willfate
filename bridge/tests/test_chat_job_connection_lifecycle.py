import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'agent'))
from chat_jobs import ChatJobStore
from fortune_agents.job_queue import ChatJobRequest


@pytest.fixture
def connections(monkeypatch):
    observed=[]
    original=sqlite3.connect
    class Connection(sqlite3.Connection):
        closed=False
        def close(self):
            self.closed=True
            return super().close()
    def connect(*args,**kwargs):
        connection=original(*args,**kwargs,factory=Connection)
        observed.append(connection)  # Keep alive: correctness must not depend on GC.
        return connection
    monkeypatch.setattr(sqlite3,'connect',connect)
    return observed


def test_job_store_closes_schema_and_poll_connections_immediately(tmp_path,connections):
    store=ChatJobStore(tmp_path/'jobs.db',user_id='001')
    assert all(connection.closed for connection in connections)
    item=store.create(ChatJobRequest(message='anonymous',session_id='s'))
    for _ in range(5):
        assert store.get(item.job_id,'s').status=='accepted'
        assert store.get_internal(item.job_id).status=='accepted'
        assert store.get_public(item.job_id,'s')['status']=='accepted'
        assert store.load_request(item.job_id).message=='anonymous'
        assert store.recent_questions('s')==[]
        assert not store.is_cancel_requested(item.job_id)
    assert all(connection.closed for connection in connections)


def test_job_store_closes_read_connection_even_when_query_raises(tmp_path,connections,monkeypatch):
    store=ChatJobStore(tmp_path/'jobs.db',user_id='001')
    def fail(*args,**kwargs):
        raise RuntimeError('test query failure')
    monkeypatch.setattr(store,'_select',fail)
    with pytest.raises(RuntimeError,match='test query failure'):
        store.get('missing','s')
    assert all(connection.closed for connection in connections)
