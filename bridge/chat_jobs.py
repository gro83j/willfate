from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from fortune_agents.job_queue import CancellationToken, ChatJobRecord, ChatJobRequest
from fortune_agents.local_load_gate import GateDecision, HeavyLease, LocalLoadGate


TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
_STAGE_FIELDS = (
    "stage",
    "started_at",
    "finished_at",
    "duration_ms",
    "status",
    "warning_code",
)


class JobNotFound(LookupError):
    pass


class JobWaitTimeout(TimeoutError):
    def __init__(self, job_id: str) -> None:
        super().__init__(f"Timed out waiting for job {job_id}")
        self.job_id = job_id


class UnknownAccount(JobNotFound):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    current = value or _utc_now()
    return current.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _safe_event(event: Any) -> dict[str, Any]:
    if hasattr(event, "to_public_dict"):
        raw = event.to_public_dict()
    elif isinstance(event, Mapping):
        raw = event
    elif is_dataclass(event):
        raw = asdict(event)
    else:
        raw = {field: getattr(event, field, None) for field in _STAGE_FIELDS}
    return {field: raw.get(field) for field in _STAGE_FIELDS}


def _events_json(events: Sequence[Any]) -> str:
    return json.dumps([_safe_event(event) for event in events], ensure_ascii=False, separators=(",", ":"))


class ChatJobStore:
    def __init__(
        self,
        db_path: str | Path,
        *,
        user_id: str,
        account_runtime_dir: str | Path | None = None,
    ) -> None:
        normalized_user = str(user_id).strip()
        if not normalized_user:
            raise ValueError("user_id is required")
        self.user_id = normalized_user
        self.db_path = Path(db_path).expanduser().resolve()
        runtime_dir = Path(account_runtime_dir or self.db_path.parent).expanduser().resolve()
        try:
            self.db_path.relative_to(runtime_dir)
        except ValueError as exc:
            raise ValueError("chat job database must stay under the account runtime directory") from exc
        self.account_runtime_dir = runtime_dir
        self.account_runtime_dir.mkdir(parents=True, exist_ok=True)
        self._initialize_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize_schema(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS chat_jobs (
                    job_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    accepted_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    heartbeat_at TEXT,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    warning_code TEXT,
                    error_code TEXT,
                    public_error TEXT,
                    http_status INTEGER,
                    retryable INTEGER NOT NULL DEFAULT 0,
                    result_available INTEGER NOT NULL DEFAULT 0,
                    stage_events_json TEXT NOT NULL DEFAULT '[]',
                    owner_id TEXT,
                    lease_expires_at TEXT,
                    idempotency_key TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_chat_jobs_session_time
                ON chat_jobs(session_id, accepted_at DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_jobs_idempotency
                ON chat_jobs(user_id, session_id, idempotency_key)
                WHERE idempotency_key IS NOT NULL;
                CREATE TABLE IF NOT EXISTS chat_job_payloads (
                    job_id TEXT PRIMARY KEY,
                    request_json TEXT NOT NULL,
                    result_json TEXT,
                    FOREIGN KEY(job_id) REFERENCES chat_jobs(job_id) ON DELETE CASCADE
                );
                PRAGMA user_version = 1;
                """
            )

    def _record(self, row: sqlite3.Row | None) -> ChatJobRecord:
        if row is None or str(row["user_id"]) != self.user_id:
            raise JobNotFound("job not found")
        try:
            stage_events = tuple(json.loads(row["stage_events_json"] or "[]"))
        except (TypeError, ValueError, json.JSONDecodeError):
            stage_events = ()
        return ChatJobRecord(
            job_id=str(row["job_id"]),
            user_id=self.user_id,
            session_id=str(row["session_id"]),
            status=str(row["status"]),
            stage=str(row["stage"]),
            accepted_at=str(row["accepted_at"]),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            heartbeat_at=row["heartbeat_at"],
            cancel_requested=bool(row["cancel_requested"]),
            warning_code=row["warning_code"],
            error_code=row["error_code"],
            public_error=row["public_error"],
            http_status=row["http_status"],
            retryable=bool(row["retryable"]),
            result_available=bool(row["result_available"]),
            stage_events=stage_events,
        )

    def _select(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        session_id: str | None = None,
    ) -> sqlite3.Row | None:
        if session_id is None:
            return connection.execute(
                "SELECT * FROM chat_jobs WHERE job_id = ? AND user_id = ?",
                (job_id, self.user_id),
            ).fetchone()
        return connection.execute(
            "SELECT * FROM chat_jobs WHERE job_id = ? AND user_id = ? AND session_id = ?",
            (job_id, self.user_id, session_id),
        ).fetchone()

    def create(
        self,
        request: ChatJobRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChatJobRecord:
        key = str(idempotency_key).strip() if idempotency_key is not None else None
        if key == "":
            key = None
        if key is not None and len(key) > 256:
            raise ValueError("idempotency_key is too long")
        with self._transaction() as connection:
            if key is not None:
                existing = connection.execute(
                    """
                    SELECT * FROM chat_jobs
                    WHERE user_id = ? AND session_id = ? AND idempotency_key = ?
                    """,
                    (self.user_id, request.session_id, key),
                ).fetchone()
                if existing is not None:
                    return self._record(existing)
            job_id = secrets.token_urlsafe(24)
            accepted_at = _iso()
            connection.execute(
                """
                INSERT INTO chat_jobs (
                    job_id, user_id, session_id, status, stage, accepted_at,
                    cancel_requested, retryable, result_available, stage_events_json,
                    idempotency_key
                ) VALUES (?, ?, ?, 'accepted', 'accepted', ?, 0, 0, 0, '[]', ?)
                """,
                (job_id, self.user_id, request.session_id, accepted_at, key),
            )
            connection.execute(
                "INSERT INTO chat_job_payloads(job_id, request_json, result_json) VALUES (?, ?, NULL)",
                (
                    job_id,
                    json.dumps(request.to_private_dict(), ensure_ascii=False, separators=(",", ":")),
                ),
            )
            return self._record(self._select(connection, job_id))

    def get(self, job_id: str, session_id: str) -> ChatJobRecord:
        with closing(self._connect()) as connection:
            return self._record(self._select(connection, job_id, session_id))

    def get_internal(self, job_id: str) -> ChatJobRecord:
        with closing(self._connect()) as connection:
            return self._record(self._select(connection, job_id))

    def get_public(self, job_id: str, session_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection:
            record = self._record(self._select(connection, job_id, session_id))
            public = record.to_public_dict()
            if record.status == "completed" and record.result_available:
                payload = connection.execute(
                    """
                    SELECT p.result_json
                    FROM chat_job_payloads AS p
                    JOIN chat_jobs AS j ON j.job_id = p.job_id
                    WHERE p.job_id = ? AND j.user_id = ? AND j.session_id = ?
                    """,
                    (job_id, self.user_id, session_id),
                ).fetchone()
                if payload is not None and payload["result_json"] is not None:
                    public["result"] = json.loads(payload["result_json"])
            return public

    def recent_questions(self, session_id: str, limit: int = 4) -> list[str]:
        """Private retrieval context, never exposed by the public job endpoint."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """SELECT p.request_json FROM chat_job_payloads p
                   JOIN chat_jobs j ON j.job_id = p.job_id
                   WHERE j.user_id = ? AND j.session_id = ? AND j.status = 'completed'
                   ORDER BY j.accepted_at DESC LIMIT ?""",
                (self.user_id, session_id, max(1, min(4, int(limit)))),
            ).fetchall()
        messages = []
        for row in rows:
            try:
                payload = json.loads(row['request_json'])
            except (ValueError, TypeError):
                continue
            if isinstance(payload, dict) and isinstance(payload.get('message'), str):
                messages.append(payload['message'][:2000])
        return messages

    def load_request(self, job_id: str) -> ChatJobRequest:
        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT p.request_json, j.user_id
                FROM chat_job_payloads AS p
                JOIN chat_jobs AS j ON j.job_id = p.job_id
                WHERE p.job_id = ? AND j.user_id = ?
                """,
                (job_id, self.user_id),
            ).fetchone()
            if row is None or str(row["user_id"]) != self.user_id:
                raise JobNotFound("job not found")
            return ChatJobRequest.from_private_dict(json.loads(row["request_json"]))

    def history_records(self, terms: Sequence[str], limit: int = 500) -> list[dict]:
        """Explicit history lookup: this account only, with speaker provenance."""
        words=list(dict.fromkeys(str(term)[:40] for term in terms if str(term)))[:16]
        if not words:
            return []
        text_sql="coalesce(json_extract(p.request_json, '$.message'),'') || ' ' || coalesce(json_extract(p.result_json, '$.reply'),'')"
        predicate=' OR '.join(f'instr({text_sql}, ?) > 0' for _ in words)
        with closing(self._connect()) as connection:
            rows=connection.execute(
                "SELECT j.job_id,j.accepted_at,p.request_json,p.result_json FROM chat_jobs j "
                "JOIN chat_job_payloads p USING(job_id) WHERE j.user_id=? AND j.status='completed' "
                "AND json_valid(p.request_json) AND (p.result_json IS NULL OR json_valid(p.result_json)) "
                f"AND ({predicate}) ORDER BY j.accepted_at DESC LIMIT ?",
                (self.user_id,*words,max(1,min(500,int(limit)))),
            ).fetchall()
        owner='user:primary' if self.user_id=='001' else f'user:{self.user_id}'
        records=[]
        for row in rows:
            request=json.loads(row['request_json'])
            result=json.loads(row['result_json'] or '{}')
            if not isinstance(request,dict) or not isinstance(result,dict) or result.get('deleted_by_user'):
                continue
            base={'id':row['job_id'],'date':row['accepted_at'],'owner_subject_id':owner,'source':'conversation'}
            graph_session=str(((result.get('graph') or {}).get('write') or {}).get('session_id') or '')
            if graph_session:
                base.update(requires_active_graph=True,graph_source_key='session:'+graph_session)
            records.append({**base,'role':'user','content':str(request.get('message') or '')[:24000]})
            if (not (result.get('support') or {}).get('formal_reading_blocked')
                    and not result.get('lookup') and (result.get('llm') or {}).get('used')!='fallback'):
                records.append({**base,'role':'assistant','content':str(result.get('reply') or '')[:24000]})
        return records

    def claim_next(self, owner_id: str, *, lease_seconds: float) -> ChatJobRecord | None:
        now = _utc_now()
        with self._transaction() as connection:
            row = connection.execute(
                """
                SELECT * FROM chat_jobs
                WHERE user_id = ? AND status = 'accepted' AND cancel_requested = 0
                ORDER BY accepted_at, job_id
                LIMIT 1
                """,
                (self.user_id,),
            ).fetchone()
            if row is None:
                return None
            job_id = str(row["job_id"])
            now_text = _iso(now)
            expires = _iso(now + timedelta(seconds=max(0.01, lease_seconds)))
            connection.execute(
                """
                UPDATE chat_jobs
                SET status = 'running', stage = 'warmup_wait', started_at = ?,
                    heartbeat_at = ?, owner_id = ?, lease_expires_at = ?
                WHERE job_id = ? AND user_id = ? AND status = 'accepted'
                """,
                (now_text, now_text, owner_id, expires, job_id, self.user_id),
            )
            return self._record(self._select(connection, job_id))

    def heartbeat(self, job_id: str, owner_id: str, *, lease_seconds: float) -> bool:
        now = _utc_now()
        with self._transaction() as connection:
            cursor = connection.execute(
                """
                UPDATE chat_jobs
                SET heartbeat_at = ?, lease_expires_at = ?
                WHERE job_id = ? AND user_id = ? AND owner_id = ? AND status = 'running'
                """,
                (
                    _iso(now),
                    _iso(now + timedelta(seconds=max(0.01, lease_seconds))),
                    job_id,
                    self.user_id,
                    owner_id,
                ),
            )
            return cursor.rowcount == 1

    def update_stage(
        self,
        job_id: str,
        owner_id: str,
        stage: str,
        events: Sequence[Any],
        *,
        warning_code: str | None = None,
    ) -> ChatJobRecord:
        with self._transaction() as connection:
            cursor = connection.execute(
                """
                UPDATE chat_jobs
                SET stage = ?, warning_code = ?, stage_events_json = ?
                WHERE job_id = ? AND user_id = ? AND owner_id = ? AND status = 'running'
                """,
                (stage, warning_code, _events_json(events), job_id, self.user_id, owner_id),
            )
            if cursor.rowcount != 1:
                raise JobNotFound("job not found")
            return self._record(self._select(connection, job_id))

    def is_cancel_requested(self, job_id: str) -> bool:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT cancel_requested FROM chat_jobs WHERE job_id = ? AND user_id = ?",
                (job_id, self.user_id),
            ).fetchone()
            return row is None or bool(row["cancel_requested"])

    def request_cancel(self, job_id: str, session_id: str) -> ChatJobRecord:
        with self._transaction() as connection:
            row = self._select(connection, job_id, session_id)
            record = self._record(row)
            if record.status in TERMINAL_STATUSES:
                return record
            now = _iso()
            if record.status == "accepted":
                connection.execute(
                    """
                    UPDATE chat_jobs
                    SET cancel_requested = 1, status = 'cancelled', finished_at = ?,
                        error_code = 'cancelled', public_error = 'The job was cancelled.',
                        http_status = 409, retryable = 0, result_available = 0,
                        owner_id = NULL, lease_expires_at = NULL
                    WHERE job_id = ? AND user_id = ? AND session_id = ?
                    """,
                    (now, job_id, self.user_id, session_id),
                )
            else:
                connection.execute(
                    """
                    UPDATE chat_jobs SET cancel_requested = 1
                    WHERE job_id = ? AND user_id = ? AND session_id = ?
                    """,
                    (job_id, self.user_id, session_id),
                )
            return self._record(self._select(connection, job_id, session_id))

    def complete(
        self,
        job_id: str,
        result: Mapping[str, Any],
        events: Sequence[Any],
        *,
        owner_id: str | None = None,
    ) -> ChatJobRecord:
        result_json = json.dumps(dict(result), ensure_ascii=False, separators=(",", ":"))
        with self._transaction() as connection:
            row = self._select(connection, job_id)
            record = self._record(row)
            if owner_id is not None and row["owner_id"] != owner_id:
                raise JobNotFound("job not found")
            if record.cancel_requested:
                return self._mark_cancelled_transaction(connection, job_id, events, owner_id)
            connection.execute(
                "UPDATE chat_job_payloads SET result_json = ? WHERE job_id = ?",
                (result_json, job_id),
            )
            connection.execute(
                """
                UPDATE chat_jobs
                SET status = 'completed', stage = 'completed', finished_at = ?,
                    heartbeat_at = ?, result_available = 1, stage_events_json = ?,
                    error_code = NULL, public_error = NULL, retryable = 0,
                    owner_id = NULL, lease_expires_at = NULL
                WHERE job_id = ? AND user_id = ?
                """,
                (_iso(), _iso(), _events_json(events), job_id, self.user_id),
            )
            return self._record(self._select(connection, job_id))

    def _mark_cancelled_transaction(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        events: Sequence[Any],
        owner_id: str | None,
    ) -> ChatJobRecord:
        row = self._select(connection, job_id)
        if owner_id is not None and row is not None and row["owner_id"] != owner_id:
            raise JobNotFound("job not found")
        connection.execute(
            "UPDATE chat_job_payloads SET result_json = NULL WHERE job_id = ?",
            (job_id,),
        )
        connection.execute(
            """
            UPDATE chat_jobs
            SET status = 'cancelled', finished_at = ?, heartbeat_at = ?,
                cancel_requested = 1, error_code = 'cancelled',
                public_error = 'The job was cancelled.', http_status = 409,
                retryable = 0, result_available = 0, stage_events_json = ?,
                owner_id = NULL, lease_expires_at = NULL
            WHERE job_id = ? AND user_id = ?
            """,
            (_iso(), _iso(), _events_json(events), job_id, self.user_id),
        )
        return self._record(self._select(connection, job_id))

    def mark_cancelled(
        self,
        job_id: str,
        events: Sequence[Any],
        *,
        owner_id: str | None = None,
    ) -> ChatJobRecord:
        with self._transaction() as connection:
            return self._mark_cancelled_transaction(connection, job_id, events, owner_id)

    def fail(
        self,
        job_id: str,
        *,
        error_code: str,
        public_error: str,
        retryable: bool,
        events: Sequence[Any],
        http_status: int = 500,
        owner_id: str | None = None,
    ) -> ChatJobRecord:
        with self._transaction() as connection:
            row = self._select(connection, job_id)
            if row is None or (owner_id is not None and row["owner_id"] != owner_id):
                raise JobNotFound("job not found")
            connection.execute(
                "UPDATE chat_job_payloads SET result_json = NULL WHERE job_id = ?",
                (job_id,),
            )
            connection.execute(
                """
                UPDATE chat_jobs
                SET status = 'failed', finished_at = ?, heartbeat_at = ?,
                    error_code = ?, public_error = ?, http_status = ?, retryable = ?,
                    result_available = 0, stage_events_json = ?, owner_id = NULL,
                    lease_expires_at = NULL
                WHERE job_id = ? AND user_id = ?
                """,
                (
                    _iso(),
                    _iso(),
                    error_code,
                    public_error,
                    int(http_status),
                    int(bool(retryable)),
                    _events_json(events),
                    job_id,
                    self.user_id,
                ),
            )
            return self._record(self._select(connection, job_id))

    def reconcile_stale(self, *, include_unexpired: bool = False) -> int:
        now = _iso()
        with self._transaction() as connection:
            if include_unexpired:
                rows = connection.execute(
                    "SELECT job_id FROM chat_jobs WHERE user_id = ? AND status = 'running'",
                    (self.user_id,),
                )
            else:
                rows = connection.execute(
                    """
                    SELECT job_id FROM chat_jobs
                    WHERE user_id = ? AND status = 'running'
                      AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?
                    """,
                    (self.user_id, now),
                )
            stale_ids = [str(row["job_id"]) for row in rows]
            for job_id in stale_ids:
                connection.execute(
                    "UPDATE chat_job_payloads SET result_json = NULL WHERE job_id = ?",
                    (job_id,),
                )
                connection.execute(
                    """
                    UPDATE chat_jobs
                    SET status = 'failed', finished_at = ?, heartbeat_at = ?,
                        error_code = 'service_restarted',
                        public_error = 'The previous service process ended before this job completed.',
                        http_status = 503, retryable = 1, result_available = 0,
                        owner_id = NULL, lease_expires_at = NULL
                    WHERE job_id = ? AND user_id = ? AND status = 'running'
                    """,
                    (now, now, job_id, self.user_id),
                )
            return len(stale_ids)

    def close(self) -> None:
        return None


ChatJobRunner = Callable[
    [str, ChatJobRequest, Callable[[str, str | None], None], Callable[[], bool]],
    dict[str, Any],
]


class JobManager:
    def __init__(
        self,
        *,
        account_ids: Iterable[str],
        db_path_resolver: Callable[[str], str | Path],
        runner: ChatJobRunner,
        load_gate: LocalLoadGate,
        timer_factory: Callable[[], Any],
        warmup_waiter: Callable[[Callable[[], bool]], Any] | None = None,
        heartbeat_seconds: float = 5.0,
        lease_seconds: float = 30.0,
        autostart: bool = True,
    ) -> None:
        normalized_accounts = tuple(dict.fromkeys(str(value).strip() for value in account_ids))
        if not normalized_accounts or any(not value for value in normalized_accounts):
            raise ValueError("at least one fixed account_id is required")
        self.account_ids = normalized_accounts
        self._account_set = frozenset(normalized_accounts)
        self._db_path_resolver = db_path_resolver
        self._runner = runner
        self._load_gate = load_gate
        self._timer_factory = timer_factory
        self._warmup_waiter = warmup_waiter
        self._heartbeat_seconds = max(0.01, float(heartbeat_seconds))
        self._lease_seconds = max(self._heartbeat_seconds * 2.0, float(lease_seconds))
        self._owner_id = uuid.uuid4().hex
        self._stores: dict[str, ChatJobStore] = {}
        self._stores_lock = threading.Lock()
        self._condition = threading.Condition()
        self._tokens: dict[tuple[str, str], CancellationToken] = {}
        self._tokens_lock = threading.Lock()
        self._stop = threading.Event()
        self._started = False
        self._worker: threading.Thread | None = None
        if autostart:
            self.start()

    def _store_for(self, user_id: str) -> ChatJobStore:
        normalized = str(user_id).strip()
        if normalized not in self._account_set:
            raise UnknownAccount("job not found")
        with self._stores_lock:
            store = self._stores.get(normalized)
            if store is None:
                path = Path(self._db_path_resolver(normalized))
                store = ChatJobStore(path, user_id=normalized, account_runtime_dir=path.parent)
                self._stores[normalized] = store
            return store

    def start(self) -> None:
        with self._condition:
            if self._started:
                return
            self._stop.clear()
            for user_id in self.account_ids:
                self._store_for(user_id).reconcile_stale(include_unexpired=True)
            self._started = True
            self._worker = threading.Thread(
                target=self._dispatch,
                name="willfate-chat-job-dispatcher",
                daemon=True,
            )
            self._worker.start()

    def submit(
        self,
        user_id: str,
        request: ChatJobRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChatJobRecord:
        record = self._store_for(user_id).create(request, idempotency_key=idempotency_key)
        with self._condition:
            self._condition.notify_all()
        return record

    def get(self, user_id: str, job_id: str, session_id: str) -> ChatJobRecord:
        return self._store_for(user_id).get(job_id, session_id)

    def get_public(self, user_id: str, job_id: str, session_id: str) -> dict[str, Any]:
        return self._store_for(user_id).get_public(job_id, session_id)

    def recent_questions(self, user_id: str, session_id: str) -> list[str]:
        return self._store_for(user_id).recent_questions(session_id)

    def history_records(self, user_id: str, terms: Sequence[str]) -> list[dict]:
        return self._store_for(user_id).history_records(terms)

    def cancel(self, user_id: str, job_id: str, session_id: str) -> ChatJobRecord:
        store = self._store_for(user_id)
        record = store.request_cancel(job_id, session_id)
        with self._tokens_lock:
            token = self._tokens.get((str(user_id), job_id))
        if token is not None:
            token.cancel()
        with self._condition:
            self._condition.notify_all()
        return record

    def wait(
        self,
        user_id: str,
        job_id: str,
        session_id: str,
        *,
        timeout: float,
    ) -> ChatJobRecord:
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._condition:
            while True:
                record = self.get(user_id, job_id, session_id)
                if record.status in TERMINAL_STATUSES:
                    return record
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise JobWaitTimeout(job_id)
                self._condition.wait(remaining)

    def _dispatch(self) -> None:
        while not self._stop.is_set():
            claimed: tuple[str, ChatJobRecord] | None = None
            for user_id in self.account_ids:
                record = self._store_for(user_id).claim_next(
                    self._owner_id, lease_seconds=self._lease_seconds
                )
                if record is not None:
                    claimed = (user_id, record)
                    break
            if claimed is None:
                with self._condition:
                    if not self._stop.is_set():
                        self._condition.wait()
                continue
            self._run_claimed(*claimed)

    @staticmethod
    def _timer_events(timer: Any) -> Sequence[Any]:
        for name in ("snapshot", "events"):
            value = getattr(timer, name, None)
            if value is None:
                continue
            return tuple(value() if callable(value) else value)
        return ()

    @staticmethod
    def _timer_advance(timer: Any, stage: str, warning_code: str | None = None) -> None:
        timer.advance(stage, warning_code)

    def _notify(self) -> None:
        with self._condition:
            self._condition.notify_all()

    def _wait_for_gate_retry(self, seconds: int, token: CancellationToken) -> None:
        deadline = time.monotonic() + max(0.01, min(float(seconds or 1), 1.0))
        with self._condition:
            while not token.is_cancelled() and not self._stop.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                self._condition.wait(remaining)

    def _run_claimed(self, user_id: str, record: ChatJobRecord) -> None:
        store = self._store_for(user_id)
        token = CancellationToken(lambda: store.is_cancel_requested(record.job_id))
        key = (user_id, record.job_id)
        with self._tokens_lock:
            self._tokens[key] = token
        heartbeat_stop = threading.Event()
        lease: HeavyLease | None = None
        timer = self._timer_factory()

        def heartbeat_loop() -> None:
            while not heartbeat_stop.wait(self._heartbeat_seconds):
                if not store.heartbeat(
                    record.job_id, self._owner_id, lease_seconds=self._lease_seconds
                ):
                    token.cancel()
                    return
                self._notify()

        heartbeat = threading.Thread(
            target=heartbeat_loop,
            name=f"willfate-chat-heartbeat-{record.job_id[:8]}",
            daemon=True,
        )
        heartbeat.start()

        def stage_callback(stage: str, warning_code: str | None) -> None:
            self._timer_advance(timer, stage, warning_code)
            store.update_stage(
                record.job_id,
                self._owner_id,
                stage,
                self._timer_events(timer),
                warning_code=warning_code,
            )
            self._notify()

        try:
            stage_callback("warmup_wait", None)
            if self._warmup_waiter is not None:
                self._warmup_waiter(token.is_cancelled)
            if token.is_cancelled():
                timer.cancel()
                store.mark_cancelled(
                    record.job_id, self._timer_events(timer), owner_id=self._owner_id
                )
                return

            while lease is None:
                admission = self._load_gate.try_acquire(kind="chat_model", essential=True)
                if isinstance(admission, HeavyLease):
                    lease = admission
                    break
                if not isinstance(admission, GateDecision):
                    raise RuntimeError("invalid load gate result")
                if token.is_cancelled() or self._stop.is_set():
                    timer.cancel()
                    store.mark_cancelled(
                        record.job_id, self._timer_events(timer), owner_id=self._owner_id
                    )
                    return
                self._wait_for_gate_retry(admission.retry_after_seconds, token)

            result = self._runner(
                user_id,
                store.load_request(record.job_id),
                stage_callback,
                token.is_cancelled,
            )
            if token.is_cancelled():
                timer.cancel()
                store.mark_cancelled(
                    record.job_id, self._timer_events(timer), owner_id=self._owner_id
                )
            else:
                timer.complete()
                store.complete(
                    record.job_id,
                    result,
                    self._timer_events(timer),
                    owner_id=self._owner_id,
                )
        except Exception:
            try:
                if token.is_cancelled():
                    timer.cancel()
                    store.mark_cancelled(
                        record.job_id, self._timer_events(timer), owner_id=self._owner_id
                    )
                else:
                    timer.fail("job_execution_failed")
                    store.fail(
                        record.job_id,
                        error_code="job_execution_failed",
                        public_error="The job could not be completed.",
                        retryable=True,
                        events=self._timer_events(timer),
                        http_status=500,
                        owner_id=self._owner_id,
                    )
            except Exception:
                pass
        finally:
            heartbeat_stop.set()
            heartbeat.join(timeout=max(0.1, self._heartbeat_seconds * 2))
            if lease is not None:
                lease.close()
            with self._tokens_lock:
                self._tokens.pop(key, None)
            self._notify()

    def close(self) -> None:
        self._stop.set()
        with self._condition:
            self._condition.notify_all()
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=max(1.0, self._lease_seconds * 2.0))
        with self._stores_lock:
            stores = tuple(self._stores.values())
        for store in stores:
            store.close()
