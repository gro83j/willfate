from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import json
import re
import sqlite3
from typing import Iterable


MEMORY_VECTOR_MUST_INDEX_KINDS = {
    "manual",
    "preference",
    "user_preference",
    "stable_fact",
    "emotional_pattern",
    "relationship_context",
    "trigger",
    "coping_signal",
    "ocr_chart",
}
MEMORY_VECTOR_NEVER_INDEX_KINDS = {
    "session_user",
    "session_assistant_reply",
    "session_assistant_fallback",
}


def memory_vector_policy_for_kind(kind: str) -> str:
    normalized = str(kind or "").strip().lower()
    if not normalized:
        return "optional"
    if normalized.startswith("session_") or normalized in MEMORY_VECTOR_NEVER_INDEX_KINDS:
        return "never"
    if normalized in MEMORY_VECTOR_MUST_INDEX_KINDS:
        return "must"
    return "optional"


class MemoryDB:
    def __init__(self, db_path: Path, read_only: bool = False) -> None:
        self.db_path = Path(db_path)
        if self.db_path.exists() and self.db_path.is_dir():
            self.db_path = self.db_path / "memory.db"
        self.read_only = bool(read_only)
        if self.read_only:
            self.conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False)
        else:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        if not self.read_only:
            self.conn.execute("PRAGMA foreign_keys = ON;")
            self._configure_journal_mode()

    def _configure_journal_mode(self) -> None:
        try:
            self.conn.execute("PRAGMA journal_mode = WAL;")
        except sqlite3.OperationalError:
            self.conn.execute("PRAGMA journal_mode = DELETE;")

    def close(self) -> None:
        self.conn.close()

    def commit(self) -> None:
        self.conn.commit()

    def init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_path TEXT NOT NULL,
                title TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(source_path, chunk_index)
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                content,
                source_path UNINDEXED,
                title UNINDEXED,
                chunk_id UNINDEXED,
                tokenize='trigram'
            );

            CREATE TABLE IF NOT EXISTS vectors (
                chunk_id INTEGER PRIMARY KEY,
                vector_json TEXT NOT NULL,
                norm REAL NOT NULL,
                FOREIGN KEY(chunk_id) REFERENCES chunks(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS idf (
                feature_id INTEGER PRIMARY KEY,
                idf REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS book_vectors_scoped (
                scope TEXT NOT NULL,
                chunk_id INTEGER NOT NULL,
                vector_json TEXT NOT NULL,
                norm REAL NOT NULL,
                PRIMARY KEY(scope, chunk_id),
                FOREIGN KEY(chunk_id) REFERENCES chunks(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_book_vectors_scoped_chunk
            ON book_vectors_scoped(chunk_id);

            CREATE TABLE IF NOT EXISTS book_idf_scoped (
                scope TEXT NOT NULL,
                feature_id INTEGER NOT NULL,
                idf REAL NOT NULL,
                PRIMARY KEY(scope, feature_id)
            );

            CREATE TABLE IF NOT EXISTS book_vector_scope_metadata (
                scope TEXT PRIMARY KEY,
                provider TEXT,
                collection TEXT,
                chunk_count INTEGER NOT NULL DEFAULT 0,
                vector_count INTEGER NOT NULL DEFAULT 0,
                idf_count INTEGER NOT NULL DEFAULT 0,
                source_count INTEGER NOT NULL DEFAULT 0,
                notes TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                source TEXT,
                tags TEXT,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                content,
                source UNINDEXED,
                tags UNINDEXED,
                memory_id UNINDEXED,
                tokenize='trigram'
            );

            CREATE TABLE IF NOT EXISTS memory_vectors (
                memory_id INTEGER PRIMARY KEY,
                vector_json TEXT NOT NULL,
                norm REAL NOT NULL,
                FOREIGN KEY(memory_id) REFERENCES memories(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS memory_idf (
                feature_id INTEGER PRIMARY KEY,
                idf REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS source_documents (
                doc_uid TEXT PRIMARY KEY,
                source_path TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                extension TEXT NOT NULL,
                size_bytes INTEGER,
                modified_at TEXT,
                status TEXT NOT NULL,
                extraction_method TEXT,
                ocr_status TEXT,
                ocr_pages INTEGER NOT NULL DEFAULT 0,
                chunk_count INTEGER NOT NULL DEFAULT 0,
                warnings_json TEXT,
                error_text TEXT,
                last_indexed_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_source_documents_status
            ON source_documents(status);

            CREATE INDEX IF NOT EXISTS idx_source_documents_extension
            ON source_documents(extension);

            CREATE TABLE IF NOT EXISTS profiles (
                profile_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                source TEXT,
                updated_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS case_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_key TEXT NOT NULL,
                profile_id TEXT,
                question TEXT NOT NULL,
                summary TEXT NOT NULL,
                references_json TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_case_reviews_case_key
            ON case_reviews(case_key);
            """
        )
        self.conn.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _safe_text(value: str) -> str:
        text = str(value or "")
        text = text.replace("\x00", " ")
        text = re.sub(r"[\ud800-\udfff]", "", text)
        return text.encode("utf-8", errors="ignore").decode("utf-8", errors="ignore")

    def reset_books(self) -> None:
        self.conn.execute("DELETE FROM vectors;")
        self.conn.execute("DELETE FROM idf;")
        self.conn.execute("DELETE FROM book_vectors_scoped;")
        self.conn.execute("DELETE FROM book_idf_scoped;")
        self.conn.execute("DELETE FROM book_vector_scope_metadata;")
        self.conn.execute("DELETE FROM chunks_fts;")
        self.conn.execute("DELETE FROM chunks;")
        self.conn.commit()

    def upsert_source_document(
        self,
        *,
        doc_uid: str,
        source_path: str,
        title: str,
        extension: str,
        size_bytes: int | None = None,
        modified_at: str | None = None,
        status: str = "discovered",
        extraction_method: str = "",
        ocr_status: str = "",
        ocr_pages: int = 0,
        chunk_count: int = 0,
        warnings: list[str] | None = None,
        error_text: str = "",
        last_indexed_at: str | None = None,
    ) -> None:
        ts = self._now()
        payload = (
            self._safe_text(doc_uid),
            self._safe_text(source_path),
            self._safe_text(title),
            self._safe_text(extension),
            int(size_bytes) if size_bytes is not None else None,
            self._safe_text(modified_at or ""),
            self._safe_text(status),
            self._safe_text(extraction_method),
            self._safe_text(ocr_status),
            max(0, int(ocr_pages)),
            max(0, int(chunk_count)),
            json.dumps(warnings or [], ensure_ascii=False),
            self._safe_text(error_text),
            self._safe_text(last_indexed_at or ""),
            ts,
        )
        self.conn.execute(
            """
            INSERT INTO source_documents (
                doc_uid, source_path, title, extension, size_bytes, modified_at, status,
                extraction_method, ocr_status, ocr_pages, chunk_count, warnings_json,
                error_text, last_indexed_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_uid) DO UPDATE SET
                source_path=excluded.source_path,
                title=excluded.title,
                extension=excluded.extension,
                size_bytes=excluded.size_bytes,
                modified_at=excluded.modified_at,
                status=excluded.status,
                extraction_method=excluded.extraction_method,
                ocr_status=excluded.ocr_status,
                ocr_pages=excluded.ocr_pages,
                chunk_count=excluded.chunk_count,
                warnings_json=excluded.warnings_json,
                error_text=excluded.error_text,
                last_indexed_at=excluded.last_indexed_at
            """,
            payload,
        )

    def list_source_documents(self) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """
                SELECT doc_uid, source_path, title, extension, size_bytes, modified_at, status,
                       extraction_method, ocr_status, ocr_pages, chunk_count, warnings_json,
                       error_text, last_indexed_at, created_at
                FROM source_documents
                ORDER BY source_path
                """
            ).fetchall()
        )

    def get_source_document(self, source_path: str) -> sqlite3.Row | None:
        return self.conn.execute(
            """
            SELECT doc_uid, source_path, title, extension, size_bytes, modified_at, status,
                   extraction_method, ocr_status, ocr_pages, chunk_count, warnings_json,
                   error_text, last_indexed_at, created_at
            FROM source_documents
            WHERE source_path = ?
            """,
            (self._safe_text(source_path),),
        ).fetchone()

    def upsert_chunk(self, source_path: str, title: str, chunk_index: int, content: str) -> int:
        ts = self._now()
        safe_source = self._safe_text(source_path)
        safe_title = self._safe_text(title)
        safe_content = self._safe_text(content)
        self.conn.execute(
            """
            INSERT INTO chunks (source_path, title, chunk_index, content, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_path, chunk_index)
            DO UPDATE SET title=excluded.title, content=excluded.content, created_at=excluded.created_at
            """,
            (safe_source, safe_title, chunk_index, safe_content, ts),
        )
        row = self.conn.execute(
            "SELECT id FROM chunks WHERE source_path = ? AND chunk_index = ?",
            (safe_source, chunk_index),
        ).fetchone()
        if row is None:
            raise RuntimeError("Chunk upsert failed")
        chunk_id = int(row["id"])
        # rowid is always assigned chunk_id below. The duplicated UNINDEXED
        # chunk_id column forces an entire FTS corpus scan for every write.
        self.conn.execute("DELETE FROM chunks_fts WHERE rowid = ?", (chunk_id,))
        self.conn.execute(
            "INSERT INTO chunks_fts (rowid, content, source_path, title, chunk_id) VALUES (?, ?, ?, ?, ?)",
            (chunk_id, safe_content, safe_source, safe_title, chunk_id),
        )
        return chunk_id

    def all_chunks(self) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT id, source_path, title, chunk_index, content FROM chunks ORDER BY source_path, chunk_index"
            ).fetchall()
        )

    def replace_chunk_vectors(self, records: Iterable[tuple[int, str, float]]) -> None:
        self.conn.execute("DELETE FROM vectors;")
        self.conn.executemany(
            "INSERT INTO vectors (chunk_id, vector_json, norm) VALUES (?, ?, ?)",
            list(records),
        )
        self.conn.commit()

    def replace_idf(self, idf_map: dict[int, float]) -> None:
        self.conn.execute("DELETE FROM idf;")
        self.conn.executemany(
            "INSERT INTO idf (feature_id, idf) VALUES (?, ?)",
            [(int(k), float(v)) for k, v in idf_map.items()],
        )
        self.conn.commit()

    @staticmethod
    def _vector_scope(scope: str | None) -> str:
        text = str(scope or "").strip().lower()
        return re.sub(r"[^a-z0-9_.:-]+", "_", text)[:80] or "legacy"

    def _table_exists(self, table_name: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ? LIMIT 1",
            (table_name,),
        ).fetchone()
        return row is not None

    def has_book_vector_scope(self, scope: str | None) -> bool:
        scope_name = self._vector_scope(scope)
        if scope_name == "legacy":
            return False
        if not self._table_exists("book_vectors_scoped") or not self._table_exists("book_idf_scoped"):
            return False
        row = self.conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM book_vectors_scoped WHERE scope = ?) AS vectors,
                (SELECT COUNT(*) FROM book_idf_scoped WHERE scope = ?) AS idf
            """,
            (scope_name, scope_name),
        ).fetchone()
        return bool(row and int(row["vectors"] or 0) > 0 and int(row["idf"] or 0) > 0)

    def replace_scoped_book_vectors(
        self,
        scope: str,
        records: Iterable[tuple[int, str, float]],
        idf_map: dict[int, float],
        *,
        provider: str = "sqlite_tfidf",
        collection: str = "",
        notes: str = "",
    ) -> None:
        scope_name = self._vector_scope(scope)
        rows = [(scope_name, int(chunk_id), vector_json, float(norm)) for chunk_id, vector_json, norm in records]
        idf_rows = [(scope_name, int(k), float(v)) for k, v in idf_map.items()]
        self.conn.execute("DELETE FROM book_vectors_scoped WHERE scope = ?", (scope_name,))
        self.conn.execute("DELETE FROM book_idf_scoped WHERE scope = ?", (scope_name,))
        self.conn.executemany(
            "INSERT INTO book_vectors_scoped (scope, chunk_id, vector_json, norm) VALUES (?, ?, ?, ?)",
            rows,
        )
        self.conn.executemany(
            "INSERT INTO book_idf_scoped (scope, feature_id, idf) VALUES (?, ?, ?)",
            idf_rows,
        )
        source_count = 0
        if rows:
            source_count = int(
                self.conn.execute(
                    """
                    SELECT COUNT(DISTINCT c.source_path)
                    FROM book_vectors_scoped v
                    JOIN chunks c ON c.id = v.chunk_id
                    WHERE v.scope = ?
                    """,
                    (scope_name,),
                ).fetchone()[0]
            )
        self.conn.execute(
            """
            INSERT INTO book_vector_scope_metadata (
                scope, provider, collection, chunk_count, vector_count, idf_count,
                source_count, notes, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(scope) DO UPDATE SET
                provider=excluded.provider,
                collection=excluded.collection,
                chunk_count=excluded.chunk_count,
                vector_count=excluded.vector_count,
                idf_count=excluded.idf_count,
                source_count=excluded.source_count,
                notes=excluded.notes,
                updated_at=excluded.updated_at
            """,
            (
                scope_name,
                self._safe_text(provider),
                self._safe_text(collection),
                len(rows),
                len(rows),
                len(idf_rows),
                source_count,
                self._safe_text(notes),
                self._now(),
            ),
        )
        self.conn.commit()

    def book_vector_scope_info(self, scope: str | None = None) -> dict:
        scope_name = self._vector_scope(scope)
        storage_mode = "scoped" if self.has_book_vector_scope(scope_name) else "legacy"
        if storage_mode == "scoped":
            vector_count = int(
                self.conn.execute(
                    "SELECT COUNT(*) FROM book_vectors_scoped WHERE scope = ?",
                    (scope_name,),
                ).fetchone()[0]
            )
            idf_count = int(
                self.conn.execute(
                    "SELECT COUNT(*) FROM book_idf_scoped WHERE scope = ?",
                    (scope_name,),
                ).fetchone()[0]
            )
            max_chunk_id = self.conn.execute(
                "SELECT MAX(chunk_id) FROM book_vectors_scoped WHERE scope = ?",
                (scope_name,),
            ).fetchone()[0]
            metadata = self.conn.execute(
                """
                SELECT provider, collection, chunk_count, vector_count, idf_count,
                       source_count, notes, updated_at
                FROM book_vector_scope_metadata
                WHERE scope = ?
                """,
                (scope_name,),
            ).fetchone()
        else:
            vector_count = int(self.conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0])
            idf_count = int(self.conn.execute("SELECT COUNT(*) FROM idf").fetchone()[0])
            max_chunk_id = self.conn.execute("SELECT MAX(chunk_id) FROM vectors").fetchone()[0]
            metadata = None
        return {
            "scope": scope_name,
            "storage_mode": storage_mode,
            "vector_count": vector_count,
            "idf_count": idf_count,
            "max_chunk_id": int(max_chunk_id or 0),
            "metadata": dict(metadata) if metadata is not None else {},
        }

    def load_idf(self, scope: str | None = None) -> dict[int, float]:
        scope_name = self._vector_scope(scope)
        if scope_name != "legacy" and self.has_book_vector_scope(scope_name):
            rows = self.conn.execute(
                "SELECT feature_id, idf FROM book_idf_scoped WHERE scope = ?",
                (scope_name,),
            ).fetchall()
            return {int(r["feature_id"]): float(r["idf"]) for r in rows}
        rows = self.conn.execute("SELECT feature_id, idf FROM idf").fetchall()
        return {int(r["feature_id"]): float(r["idf"]) for r in rows}

    def chunk_vector_rows(self) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """
                SELECT c.id, c.source_path, c.title, c.chunk_index, c.content, v.vector_json, v.norm
                FROM chunks c
                JOIN vectors v ON c.id = v.chunk_id
                """
            ).fetchall()
        )

    def chunk_vector_light_rows(self, scope: str | None = None) -> list[sqlite3.Row]:
        scope_name = self._vector_scope(scope)
        if scope_name != "legacy" and self.has_book_vector_scope(scope_name):
            return list(
                self.conn.execute(
                    """
                    SELECT chunk_id, vector_json, norm
                    FROM book_vectors_scoped
                    WHERE scope = ?
                    ORDER BY chunk_id
                    """,
                    (scope_name,),
                ).fetchall()
            )
        return list(
            self.conn.execute(
                """
                SELECT chunk_id, vector_json, norm
                FROM vectors
                ORDER BY chunk_id
                """
            ).fetchall()
        )

    def iter_chunk_vector_light_rows(self, scope: str | None = None) -> Iterable[sqlite3.Row]:
        scope_name = self._vector_scope(scope)
        if scope_name != "legacy" and self.has_book_vector_scope(scope_name):
            return self.conn.execute(
                """
                SELECT chunk_id, vector_json, norm
                FROM book_vectors_scoped
                WHERE scope = ?
                ORDER BY chunk_id
                """,
                (scope_name,),
            )
        return self.conn.execute(
            """
            SELECT chunk_id, vector_json, norm
            FROM vectors
            ORDER BY chunk_id
            """
        )

    def chunk_rows_by_ids(self, chunk_ids: Iterable[int]) -> dict[int, sqlite3.Row]:
        ids: list[int] = []
        seen: set[int] = set()
        for chunk_id in chunk_ids:
            cid = int(chunk_id)
            if cid in seen:
                continue
            seen.add(cid)
            ids.append(cid)
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"""
            SELECT id, source_path, title, chunk_index, content
            FROM chunks
            WHERE id IN ({placeholders})
            """,
            ids,
        ).fetchall()
        return {int(row["id"]): row for row in rows}

    def vector_store_signature(self, scope: str | None = None) -> dict:
        scope_info = self.book_vector_scope_info(scope)
        db_stat = self.db_path.stat()
        return {
            "db_path": str(self.db_path.resolve()),
            "db_size": int(db_stat.st_size),
            "db_mtime_ns": int(db_stat.st_mtime_ns),
            "scope": scope_info["scope"],
            "storage_mode": scope_info["storage_mode"],
            "vector_count": int(scope_info["vector_count"]),
            "max_chunk_id": int(scope_info["max_chunk_id"]),
        }

    def add_memory(self, kind: str, content: str, source: str = "", tags: str = "") -> int:
        ts = self._now()
        safe_kind = self._safe_text(kind)
        safe_source = self._safe_text(source)
        safe_tags = self._safe_text(tags)
        safe_content = self._safe_text(content)
        cur = self.conn.execute(
            "INSERT INTO memories (kind, source, tags, content, created_at) VALUES (?, ?, ?, ?, ?)",
            (safe_kind, safe_source, safe_tags, safe_content, ts),
        )
        memory_id = int(cur.lastrowid)
        self.conn.execute(
            "INSERT INTO memories_fts (rowid, content, source, tags, memory_id) VALUES (?, ?, ?, ?, ?)",
            (memory_id, safe_content, safe_source, safe_tags, memory_id),
        )
        self.conn.commit()
        return memory_id

    def all_memories(self) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT id, kind, source, tags, content, created_at FROM memories ORDER BY id"
            ).fetchall()
        )

    def upsert_profile(self, profile_id: str, payload: dict, source: str = "") -> None:
        ts = self._now()
        safe_profile_id = self._safe_text(profile_id)
        safe_source = self._safe_text(source)
        safe_payload = json.dumps(payload, ensure_ascii=False, indent=2)
        self.conn.execute(
            """
            INSERT INTO profiles (profile_id, payload_json, source, updated_at, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(profile_id) DO UPDATE SET
                payload_json=excluded.payload_json,
                source=excluded.source,
                updated_at=excluded.updated_at
            """,
            (safe_profile_id, safe_payload, safe_source, ts, ts),
        )
        self.conn.commit()

    def get_profile(self, profile_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT payload_json FROM profiles WHERE profile_id = ?",
            (self._safe_text(profile_id),),
        ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(str(row["payload_json"]))
        except json.JSONDecodeError:
            return None

    def list_profiles(self) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT profile_id, source, updated_at, created_at FROM profiles ORDER BY profile_id"
            ).fetchall()
        )

    def add_case_review(
        self,
        *,
        case_key: str,
        question: str,
        summary: str,
        profile_id: str = "",
        references: list[dict] | None = None,
    ) -> int:
        ts = self._now()
        cur = self.conn.execute(
            """
            INSERT INTO case_reviews (case_key, profile_id, question, summary, references_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                self._safe_text(case_key),
                self._safe_text(profile_id),
                self._safe_text(question),
                self._safe_text(summary),
                json.dumps(references or [], ensure_ascii=False),
                ts,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_case_reviews(self, case_key: str = "", limit: int = 20) -> list[sqlite3.Row]:
        if case_key.strip():
            return list(
                self.conn.execute(
                    """
                    SELECT id, case_key, profile_id, question, summary, references_json, created_at
                    FROM case_reviews
                    WHERE case_key = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (self._safe_text(case_key), int(limit)),
                ).fetchall()
            )
        return list(
            self.conn.execute(
                """
                SELECT id, case_key, profile_id, question, summary, references_json, created_at
                FROM case_reviews
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        )

    def replace_memory_vectors(self, records: Iterable[tuple[int, str, float]]) -> None:
        self.conn.execute("DELETE FROM memory_vectors;")
        self.conn.executemany(
            "INSERT INTO memory_vectors (memory_id, vector_json, norm) VALUES (?, ?, ?)",
            list(records),
        )
        self.conn.commit()

    def replace_memory_idf(self, idf_map: dict[int, float]) -> None:
        self.conn.execute("DELETE FROM memory_idf;")
        self.conn.executemany(
            "INSERT INTO memory_idf (feature_id, idf) VALUES (?, ?)",
            [(int(k), float(v)) for k, v in idf_map.items()],
        )
        self.conn.commit()

    def load_memory_idf(self) -> dict[int, float]:
        rows = self.conn.execute("SELECT feature_id, idf FROM memory_idf").fetchall()
        return {int(r["feature_id"]): float(r["idf"]) for r in rows}

    def memory_vector_rows(self) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """
                SELECT m.id, m.kind, m.source, m.tags, m.content, v.vector_json, v.norm
                FROM memories m
                JOIN memory_vectors v ON m.id = v.memory_id
                """
            ).fetchall()
        )

    def search_chunk_fts(self, query: str, limit: int = 20) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """
                SELECT fts.chunk_id, c.source_path, c.title, c.chunk_index, c.content, bm25(chunks_fts) AS rank
                FROM chunks_fts fts
                JOIN chunks c ON c.id = fts.chunk_id
                WHERE chunks_fts MATCH ?
                ORDER BY rank
                LIMIT ?
                """,
                (query, int(limit)),
            ).fetchall()
        )

    def search_chunk_like(self, tokens: list[str], limit: int = 20) -> list[sqlite3.Row]:
        clean_tokens = []
        seen = set()
        for token in tokens:
            text = self._safe_text(str(token or "").strip())
            if len(text) < 2 or text in seen:
                continue
            seen.add(text)
            clean_tokens.append(text)
            if len(clean_tokens) >= 8:
                break
        if not clean_tokens:
            return []
        clauses = []
        params: list[str | int] = []
        for token in clean_tokens:
            pattern = f"%{token}%"
            clauses.append("(c.content LIKE ? OR c.title LIKE ? OR c.source_path LIKE ?)")
            params.extend([pattern, pattern, pattern])
        params.append(int(limit))
        priority_keywords = ["子平", "三命", "穷通", "滴天", "神峰", "命稿", "渊海", "命理", "八字", "四柱", "星平"]
        priority_clause = " OR ".join(
            f"c.title LIKE '%{keyword}%' OR c.source_path LIKE '%{keyword}%'" for keyword in priority_keywords
        )
        return list(
            self.conn.execute(
                f"""
                SELECT c.id AS chunk_id, c.source_path, c.title, c.chunk_index, c.content, 0.0 AS rank
                FROM chunks c
                WHERE {" OR ".join(clauses)}
                ORDER BY CASE WHEN {priority_clause} THEN 0 ELSE 1 END, c.title, c.chunk_index
                LIMIT ?
                """,
                params,
            ).fetchall()
        )

    def search_memory_fts(self, query: str, limit: int = 20) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """
                SELECT memories_fts.memory_id, m.kind, memories_fts.source, memories_fts.tags,
                       memories_fts.content, bm25(memories_fts) AS rank
                FROM memories_fts
                JOIN memories m ON m.id = memories_fts.memory_id
                WHERE memories_fts MATCH ?
                ORDER BY rank
                LIMIT ?
                """,
                (query, int(limit)),
            ).fetchall()
        )

    def memory_vector_coverage_by_kind(self) -> dict:
        rows = self.conn.execute(
            """
            SELECT m.kind AS kind,
                   COUNT(*) AS total,
                   SUM(CASE WHEN v.memory_id IS NOT NULL THEN 1 ELSE 0 END) AS vectors
            FROM memories m
            LEFT JOIN memory_vectors v ON v.memory_id = m.id
            GROUP BY m.kind
            ORDER BY total DESC, kind
            """
        ).fetchall()

        by_kind: list[dict] = []
        policy_summary: dict[str, dict] = {
            "must": {"total": 0, "vectors": 0, "missing_vectors": 0},
            "optional": {"total": 0, "vectors": 0, "missing_vectors": 0},
            "never": {"total": 0, "vectors": 0, "missing_vectors": 0},
        }
        total = 0
        vectors = 0
        expected_missing = 0
        for row in rows:
            kind = str(row["kind"] or "")
            row_total = int(row["total"] or 0)
            row_vectors = int(row["vectors"] or 0)
            without_vector = max(0, row_total - row_vectors)
            policy = memory_vector_policy_for_kind(kind)
            missing_vectors = 0 if policy == "never" else without_vector
            coverage = (row_vectors / row_total) if row_total else 1.0
            item = {
                "kind": kind,
                "total": row_total,
                "vectors": row_vectors,
                "coverage": round(coverage, 4),
                "coverage_pct": round(coverage * 100, 2),
                "policy": policy,
                "missing_vectors": missing_vectors,
                "without_vector": without_vector,
            }
            by_kind.append(item)
            summary = policy_summary[policy]
            summary["total"] += row_total
            summary["vectors"] += row_vectors
            summary["missing_vectors"] += missing_vectors
            total += row_total
            vectors += row_vectors
            expected_missing += missing_vectors

        for summary in policy_summary.values():
            summary_total = int(summary["total"] or 0)
            summary_vectors = int(summary["vectors"] or 0)
            coverage = (summary_vectors / summary_total) if summary_total else 1.0
            summary["coverage"] = round(coverage, 4)
            summary["coverage_pct"] = round(coverage * 100, 2)

        overall_coverage = (vectors / total) if total else 1.0
        return {
            "total": total,
            "vectors": vectors,
            "coverage": round(overall_coverage, 4),
            "coverage_pct": round(overall_coverage * 100, 2),
            "missing_vectors": expected_missing,
            "policy_summary": policy_summary,
            "by_kind": by_kind,
            "policy_notes": {
                "must": "Long-lived user facts/preferences should normally have vectors.",
                "optional": "Useful for context, but may be indexed selectively.",
                "never": "Session/fallback transcript records are intentionally excluded from vector recall.",
            },
        }

    def stats(self) -> dict:
        chunks = int(self.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])
        memories = int(self.conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
        memory_vectors = int(self.conn.execute("SELECT COUNT(*) FROM memory_vectors").fetchone()[0])
        books = int(
            self.conn.execute("SELECT COUNT(DISTINCT source_path) FROM chunks").fetchone()[0]
        )
        source_documents = int(self.conn.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0])
        indexed_documents = int(
            self.conn.execute("SELECT COUNT(*) FROM source_documents WHERE status = 'indexed'").fetchone()[0]
        )
        scoped_vector_counts: list[dict] = []
        if self._table_exists("book_vector_scope_metadata"):
            scoped_vector_counts = [
                dict(row)
                for row in self.conn.execute(
                    """
                    SELECT scope, provider, collection, vector_count, idf_count,
                           source_count, notes, updated_at
                    FROM book_vector_scope_metadata
                    ORDER BY scope
                    """
                ).fetchall()
            ]
        profiles = int(self.conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0])
        case_reviews = int(self.conn.execute("SELECT COUNT(*) FROM case_reviews").fetchone()[0])
        return {
            "db_path": str(self.db_path),
            "book_files_indexed": books,
            "book_chunks": chunks,
            "memories": memories,
            "memory_vectors": memory_vectors,
            "memory_vector_coverage": self.memory_vector_coverage_by_kind(),
            "source_documents": source_documents,
            "indexed_documents": indexed_documents,
            "book_vector_scopes": scoped_vector_counts,
            "profiles": profiles,
            "case_reviews": case_reviews,
        }

    @staticmethod
    def serialize_vector(vector: dict[int, float]) -> str:
        return json.dumps({str(k): float(v) for k, v in vector.items()}, ensure_ascii=False)

    @staticmethod
    def deserialize_vector(payload: str) -> dict[int, float]:
        raw = json.loads(payload)
        return {int(k): float(v) for k, v in raw.items()}
