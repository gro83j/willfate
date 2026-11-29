from __future__ import annotations

import json
import sqlite3

from graph.adapters.book_vector_client import BookVectorClient


def test_continuous_book_vector_health_reads_only_scope_metadata(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "books.sqlite3"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE book_vector_scope_metadata (
                scope TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                collection TEXT NOT NULL,
                chunk_count INTEGER NOT NULL,
                vector_count INTEGER NOT NULL,
                idf_count INTEGER NOT NULL,
                source_count INTEGER NOT NULL,
                notes TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO book_vector_scope_metadata
            VALUES ('selected', 'sqlite_tfidf', 'book_chunks_selected', 10, 10, 4, 3, '', '2026-08-30T00:00:00Z')
            """
        )

    config = tmp_path / "vector_config.json"
    config.write_text(
        json.dumps(
            {
                "enabled": True,
                "provider": "sqlite_tfidf",
                "collection": "book_chunks_selected",
            }
        ),
        encoding="utf-8",
    )
    client = BookVectorClient(config)
    monkeypatch.setattr(client, "_store_path", lambda: db_path)

    health = client.health_check()

    assert health.available is True
    assert health.vector_status == "available"
    assert health.scope == "selected"
    assert health.storage_mode == "scoped"
    assert health.chunk_count == 10
    assert health.vector_count == 10
    assert health.idf_count == 4
    assert health.distinct_chunk_sources == 3
    assert health.coverage_percent == 100.0


def test_continuous_book_vector_deep_health_remains_explicit(monkeypatch, tmp_path) -> None:
    config = tmp_path / "vector_config.json"
    config.write_text(
        json.dumps(
            {
                "enabled": True,
                "provider": "sqlite_tfidf",
                "collection": "book_chunks_selected",
            }
        ),
        encoding="utf-8",
    )
    db_path = tmp_path / "empty.sqlite3"
    sqlite3.connect(db_path).close()
    client = BookVectorClient(config)
    monkeypatch.setattr(client, "_store_path", lambda: db_path)

    fast = client.health_check()
    deep = client.deep_health_check()

    assert fast.available is False
    assert fast.vector_status == "metadata_missing"
    assert deep.available is False
    assert deep.vector_status == "unavailable"
