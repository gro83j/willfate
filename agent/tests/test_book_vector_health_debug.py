from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import MethodType

from fortune_agents.config import Settings
from fortune_agents.memory_db import MemoryDB
from fortune_agents.retriever import HybridRetriever
from graph.adapters.book_vector_client import BookVectorClient


def _create_book_vector_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE chunks (
                id INTEGER PRIMARY KEY,
                source_path TEXT NOT NULL,
                title TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL
            );
            CREATE TABLE vectors (
                chunk_id INTEGER PRIMARY KEY,
                vector_json TEXT NOT NULL,
                norm REAL NOT NULL
            );
            CREATE TABLE idf (
                feature_id INTEGER PRIMARY KEY,
                idf REAL NOT NULL
            );
            """
        )
        conn.executemany(
            "INSERT INTO chunks (id, source_path, title, chunk_index, content) VALUES (?, ?, ?, ?, ?)",
            [
                (1, "books/a.txt", "A", 0, "alpha"),
                (2, "books/b.txt", "B", 0, "beta"),
                (3, "books/b.txt", "B", 1, "gamma"),
            ],
        )
        conn.executemany(
            "INSERT INTO vectors (chunk_id, vector_json, norm) VALUES (?, ?, ?)",
            [
                (1, '{"1": 1.0}', 1.0),
                (2, '{"2": 1.0}', 1.0),
            ],
        )
        conn.execute("INSERT INTO idf (feature_id, idf) VALUES (1, 1.0)")
        conn.commit()
    finally:
        conn.close()


def _write_vector_config(path: Path, db_path: Path, collection: str = "selected_book_vectors") -> None:
    path.write_text(
        json.dumps(
            {
                "enabled": True,
                "provider": "sqlite_tfidf",
                "store_path": str(db_path),
                "collection": collection,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_book_vector_health_reports_coverage_scope_and_warning(monkeypatch, tmp_path):
    db_path = tmp_path / "books.db"
    config_path = tmp_path / "vector_config.json"
    _create_book_vector_db(db_path)
    _write_vector_config(config_path, db_path)

    monkeypatch.setenv("DESTINY_BASE_DIR", str(tmp_path / "base"))
    monkeypatch.setenv("DESTINY_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("DESTINY_BOOK_DB_PATH", str(db_path))

    # Full-corpus diagnostics are explicit; runtime health only reads metadata.
    health = BookVectorClient(config_path=config_path).deep_health_check().to_dict()

    assert health["available"] is True
    assert health["scope"] == "selected"
    assert health["chunk_count"] == 3
    assert health["vector_count"] == 2
    assert health["idf_count"] == 1
    assert health["chunks_without_vector"] == 1
    assert health["distinct_chunk_sources"] == 2
    assert health["distinct_vector_sources"] == 2
    assert health["coverage_percent"] == 66.67
    assert "selected-scope" in health["warning"]
    assert "1 chunks have no vector" in health["warning"]
    assert health["storage_mode"] == "legacy"


def test_book_vector_health_prefers_scoped_vectors_when_present(monkeypatch, tmp_path):
    db_path = tmp_path / "books.db"
    config_path = tmp_path / "vector_config.json"
    _create_book_vector_db(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE book_vectors_scoped (
                scope TEXT NOT NULL,
                chunk_id INTEGER NOT NULL,
                vector_json TEXT NOT NULL,
                norm REAL NOT NULL,
                PRIMARY KEY(scope, chunk_id)
            );
            CREATE TABLE book_idf_scoped (
                scope TEXT NOT NULL,
                feature_id INTEGER NOT NULL,
                idf REAL NOT NULL,
                PRIMARY KEY(scope, feature_id)
            );
            """
        )
        conn.execute(
            "INSERT INTO book_vectors_scoped (scope, chunk_id, vector_json, norm) VALUES ('selected', 3, '{\"3\": 1.0}', 1.0)"
        )
        conn.execute("INSERT INTO book_idf_scoped (scope, feature_id, idf) VALUES ('selected', 3, 1.0)")
        conn.commit()
    finally:
        conn.close()
    _write_vector_config(config_path, db_path)

    monkeypatch.setenv("DESTINY_BASE_DIR", str(tmp_path / "base"))
    monkeypatch.setenv("DESTINY_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("DESTINY_BOOK_DB_PATH", str(db_path))

    health = BookVectorClient(config_path=config_path).deep_health_check().to_dict()

    assert health["storage_mode"] == "scoped"
    assert health["vector_count"] == 1
    assert health["idf_count"] == 1
    assert health["distinct_vector_sources"] == 1


def test_hybrid_search_retrieval_debug_reports_vector_scan_state(monkeypatch, tmp_path):
    settings = Settings(
        base_dir=tmp_path,
        books_dir=tmp_path / "books",
        memory_dir=tmp_path / "memory",
        memory_db_path=tmp_path / "memory" / "personal_memory.db",
        book_db_path=tmp_path / "memory" / "books.db",
        legacy_db_path=tmp_path / "memory" / "memory.db",
        db_path=tmp_path / "memory" / "personal_memory.db",
        min_book_hits=2,
    )
    retriever = HybridRetriever(settings, memory_db=object(), book_db=object())

    retriever._lexical_candidates_books = MethodType(lambda self, query, limit: [], retriever)
    retriever._lexical_candidates_memories = MethodType(lambda self, query, limit: [], retriever)
    retriever._vector_candidates_memories = MethodType(lambda self, query, limit: [], retriever)
    retriever._vector_candidates_books = MethodType(
        lambda self, query, limit: [
            (
                10,
                0.8,
                {
                    "source": "books/a.txt",
                    "title": "A",
                    "content": "alpha",
                    "chunk_index": 0,
                    "citation": "A#0",
                },
            )
        ],
        retriever,
    )

    monkeypatch.setenv("DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN", "true")
    results = retriever.hybrid_search("alpha", top_k=3, min_book_hits=2)
    debug = retriever.retrieval_debug()

    assert len(results) == 1
    assert debug["full_book_vector_scan_env"] is True
    assert debug["full_book_vector_scan_enabled"] is True
    assert debug["book_vector_scope"]["scope"] == "selected"
    assert debug["lexical_book_candidates"] == 0
    assert debug["vector_book_candidates"] == 1
    assert debug["required_book_hits"] == 2

    monkeypatch.setenv("DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN", "false")
    retriever.hybrid_search("alpha", top_k=3, min_book_hits=2)
    debug = retriever.retrieval_debug()

    assert debug["full_book_vector_scan_env"] is False
    assert debug["full_book_vector_scan_enabled"] is False
    assert debug["vector_book_candidates"] == 0


def test_selected_vector_rebuild_writes_scoped_rows_without_clearing_legacy(tmp_path):
    from scripts.build_selected_book_vectors import rebuild_selected_vectors

    db_path = tmp_path / "books.db"
    settings = Settings(
        base_dir=tmp_path,
        books_dir=tmp_path / "books",
        memory_dir=tmp_path / "memory",
        memory_db_path=tmp_path / "memory" / "personal_memory.db",
        book_db_path=db_path,
        legacy_db_path=tmp_path / "memory" / "memory.db",
        db_path=tmp_path / "memory" / "personal_memory.db",
    )
    settings.books_dir.mkdir(parents=True)
    settings.memory_dir.mkdir(parents=True)
    target = settings.books_dir / "sample.txt"
    target.write_text("八字 格局 用神", encoding="utf-8")
    db = MemoryDB(db_path)
    db.init_schema()
    chunk_id = db.upsert_chunk(str(target), "sample", 0, "八字 格局 用神")
    db.replace_chunk_vectors([(chunk_id, '{"1": 1.0}', 1.0)])
    db.replace_idf({1: 1.0})

    report = rebuild_selected_vectors(db, settings, [target], dry_run=False)

    legacy_vectors = int(db.conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0])
    scoped_vectors = int(
        db.conn.execute("SELECT COUNT(*) FROM book_vectors_scoped WHERE scope = 'selected'").fetchone()[0]
    )
    assert report["storage_mode"] == "scoped"
    assert report["legacy_vectors_preserved"] is True
    assert legacy_vectors == 1
    assert scoped_vectors == 1
    db.close()
