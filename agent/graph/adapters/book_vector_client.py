from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import json
import os
import sqlite3

from fortune_agents.config import load_settings
from fortune_agents.memory_db import MemoryDB
from fortune_agents.retriever import HybridRetriever


@dataclass(frozen=True)
class VectorHealth:
    available: bool
    vector_status: str
    provider: str
    reason: str
    chunk_count: int = 0
    vector_count: int = 0
    idf_count: int = 0
    coverage_percent: float = 0.0
    chunks_without_vector: int = 0
    distinct_chunk_sources: int = 0
    distinct_vector_sources: int = 0
    scope: str = "unknown"
    storage_mode: str = "legacy"
    collection: str = ""
    warning: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class PassageEvidence:
    book: dict
    passage: dict
    evidence: dict

    def to_dict(self) -> dict:
        return asdict(self)


class BookVectorClient:
    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path or Path(__file__).resolve().parents[1] / "config" / "vector_config.json"
        self.config = self._load_config()
        self.last_retrieval_debug: dict = {}

    def _load_config(self) -> dict:
        try:
            return json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {
                "enabled": False,
                "status": "config_error",
                "provider": "",
                "fallback": {"message": str(exc)},
            }

    def _store_path(self) -> Path:
        settings = load_settings()
        env_path = os.getenv("DESTINY_BOOK_DB_PATH", "").strip()
        if env_path:
            return settings.book_db_path
        if settings.book_db_path:
            return settings.book_db_path
        return Path(str(self.config.get("store_path") or ""))

    def _scope(self) -> str:
        collection = str(self.config.get("collection") or "").strip()
        lowered = collection.lower()
        if "selected" in lowered:
            return "selected"
        if "full" in lowered:
            return "full"
        return collection or "unknown"

    @staticmethod
    def _has_table(conn: sqlite3.Connection, table_name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ? LIMIT 1",
            (table_name,),
        ).fetchone()
        return row is not None

    def _coverage_warning(self, *, scope: str, chunk_count: int, vector_count: int, coverage_percent: float) -> str:
        warnings: list[str] = []
        collection = str(self.config.get("collection") or "").strip()
        if scope == "selected":
            warnings.append(
                f"collection={collection or 'unknown'} indicates selected-scope vectors, not a full-corpus vector table"
            )
        if chunk_count > 0 and vector_count < chunk_count:
            warnings.append(
                f"vector coverage is {coverage_percent:.2f}%; {chunk_count - vector_count} chunks have no vector"
            )
        return "; ".join(warnings)

    def health_check(self) -> VectorHealth:
        """Return constant-time cached scope metadata without scanning vector/chunk tables."""
        scope = self._scope()
        if not self.config.get("enabled"):
            fallback = self.config.get("fallback", {}) if isinstance(self.config.get("fallback"), dict) else {}
            return VectorHealth(
                available=False,
                vector_status=str(fallback.get("vector_status") or "unavailable"),
                provider=str(self.config.get("provider") or ""),
                reason=str(fallback.get("message") or "Book vector store is not configured."),
                scope=scope,
            )
        provider = str(self.config.get("provider") or "").strip()
        collection = str(self.config.get("collection") or "").strip()
        if provider != "sqlite_tfidf":
            return VectorHealth(
                False,
                "unavailable",
                provider,
                "Provider adapter is not implemented yet.",
                scope=scope,
                collection=collection,
            )
        store_path = self._store_path()
        if not store_path.exists():
            return VectorHealth(
                False,
                "metadata_missing",
                provider,
                "Book vector metadata is unavailable.",
                scope=scope,
                collection=collection,
            )
        try:
            connection = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True)
            connection.row_factory = sqlite3.Row
            try:
                metadata = connection.execute(
                    """
                    SELECT provider, collection, chunk_count, vector_count, idf_count,
                           source_count, notes, updated_at
                    FROM book_vector_scope_metadata
                    WHERE scope = ?
                    LIMIT 1
                    """,
                    (scope,),
                ).fetchone()
            finally:
                connection.close()
        except sqlite3.Error:
            metadata = None
        if metadata is None:
            return VectorHealth(
                False,
                "metadata_missing",
                provider,
                "Book vector scope metadata is unavailable.",
                scope=scope,
                storage_mode="scoped",
                collection=collection,
            )
        chunk_count = int(metadata["chunk_count"] or 0)
        vector_count = int(metadata["vector_count"] or 0)
        idf_count = int(metadata["idf_count"] or 0)
        source_count = int(metadata["source_count"] or 0)
        coverage_percent = round((vector_count / chunk_count) * 100.0, 2) if chunk_count else 0.0
        available = chunk_count > 0 and vector_count > 0 and idf_count > 0
        return VectorHealth(
            available=available,
            vector_status="available" if available else "metadata_empty",
            provider=str(metadata["provider"] or provider),
            reason="Cached book-vector scope metadata is ready." if available else "Cached book-vector scope metadata is empty.",
            chunk_count=chunk_count,
            vector_count=vector_count,
            idf_count=idf_count,
            coverage_percent=coverage_percent,
            chunks_without_vector=max(0, chunk_count - vector_count),
            distinct_chunk_sources=source_count,
            distinct_vector_sources=source_count,
            scope=scope,
            storage_mode="scoped",
            collection=str(metadata["collection"] or collection),
            warning=str(metadata["notes"] or ""),
        )

    def deep_health_check(self) -> VectorHealth:
        scope = self._scope()
        if not self.config.get("enabled"):
            fallback = self.config.get("fallback", {}) if isinstance(self.config.get("fallback"), dict) else {}
            return VectorHealth(
                available=False,
                vector_status=str(fallback.get("vector_status") or "unavailable"),
                provider=str(self.config.get("provider") or ""),
                reason=str(fallback.get("message") or "Book vector store is not configured."),
                scope=scope,
            )
        provider = str(self.config.get("provider") or "").strip()
        if not provider:
            return VectorHealth(False, "unavailable", "", "Vector provider is empty.", scope=scope)
        if provider != "sqlite_tfidf":
            return VectorHealth(False, "unavailable", provider, "Provider adapter is not implemented yet.", scope=scope)
        store_path = self._store_path()
        collection = str(self.config.get("collection") or "").strip()
        if not store_path.exists():
            return VectorHealth(
                False,
                "unavailable",
                provider,
                f"SQLite vector store not found: {store_path}",
                scope=scope,
                collection=collection,
            )
        try:
            conn = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            try:
                has_scoped_vectors = self._has_table(conn, "book_vectors_scoped")
                has_scoped_idf = self._has_table(conn, "book_idf_scoped")
                scoped_ready = False
                if has_scoped_vectors and has_scoped_idf and scope not in {"", "unknown", "legacy"}:
                    scoped_counts = conn.execute(
                        """
                        SELECT
                            (SELECT COUNT(*) FROM book_vectors_scoped WHERE scope = ?) AS vectors,
                            (SELECT COUNT(*) FROM book_idf_scoped WHERE scope = ?) AS idf
                        """,
                        (scope, scope),
                    ).fetchone()
                    scoped_ready = bool(
                        scoped_counts
                        and int(scoped_counts["vectors"] or 0) > 0
                        and int(scoped_counts["idf"] or 0) > 0
                    )
                storage_mode = "scoped" if scoped_ready else "legacy"
                if storage_mode == "scoped":
                    vector_count = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM book_vectors_scoped WHERE scope = ?",
                            (scope,),
                        ).fetchone()[0]
                    )
                    idf_count = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM book_idf_scoped WHERE scope = ?",
                            (scope,),
                        ).fetchone()[0]
                    )
                else:
                    vector_count = int(conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0])
                    idf_count = int(conn.execute("SELECT COUNT(*) FROM idf").fetchone()[0])
                chunk_count = int(conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])
                if storage_mode == "scoped":
                    chunks_without_vector = int(
                        conn.execute(
                            """
                            SELECT COUNT(*)
                            FROM chunks c
                            LEFT JOIN book_vectors_scoped v
                              ON v.chunk_id = c.id AND v.scope = ?
                            WHERE v.chunk_id IS NULL
                            """,
                            (scope,),
                        ).fetchone()[0]
                    )
                else:
                    chunks_without_vector = int(
                        conn.execute(
                            """
                            SELECT COUNT(*)
                            FROM chunks c
                            LEFT JOIN vectors v ON v.chunk_id = c.id
                            WHERE v.chunk_id IS NULL
                            """
                        ).fetchone()[0]
                    )
                distinct_chunk_sources = int(
                    conn.execute("SELECT COUNT(DISTINCT source_path) FROM chunks").fetchone()[0]
                )
                if storage_mode == "scoped":
                    distinct_vector_sources = int(
                        conn.execute(
                            """
                            SELECT COUNT(DISTINCT c.source_path)
                            FROM book_vectors_scoped v
                            JOIN chunks c ON c.id = v.chunk_id
                            WHERE v.scope = ?
                            """,
                            (scope,),
                        ).fetchone()[0]
                    )
                else:
                    distinct_vector_sources = int(
                        conn.execute(
                            """
                            SELECT COUNT(DISTINCT c.source_path)
                            FROM vectors v
                            JOIN chunks c ON c.id = v.chunk_id
                            """
                        ).fetchone()[0]
                    )
            finally:
                conn.close()
        except Exception as exc:
            return VectorHealth(
                False,
                "unavailable",
                provider,
                f"{type(exc).__name__}: {exc}",
                scope=scope,
                collection=collection,
            )
        coverage_percent = round((vector_count / chunk_count) * 100.0, 2) if chunk_count > 0 else 0.0
        warning = self._coverage_warning(
            scope=scope,
            chunk_count=chunk_count,
            vector_count=vector_count,
            coverage_percent=coverage_percent,
        )
        if storage_mode == "legacy" and scope not in {"legacy", "unknown"}:
            legacy_note = f"scope={scope} has no scoped vector table rows; using legacy vectors/idf fallback"
            warning = f"{warning}; {legacy_note}" if warning else legacy_note
        if vector_count <= 0 or idf_count <= 0:
            return VectorHealth(
                False,
                "unavailable",
                provider,
                f"SQLite TF-IDF store is empty: vectors={vector_count}, idf={idf_count}, chunks={chunk_count}",
                chunk_count=chunk_count,
                vector_count=vector_count,
                idf_count=idf_count,
                coverage_percent=coverage_percent,
                chunks_without_vector=chunks_without_vector,
                distinct_chunk_sources=distinct_chunk_sources,
                distinct_vector_sources=distinct_vector_sources,
                scope=scope,
                storage_mode=storage_mode,
                collection=collection,
                warning=warning,
            )
        return VectorHealth(
            True,
            "available",
            provider,
            f"SQLite TF-IDF ready: vectors={vector_count}, idf={idf_count}, chunks={chunk_count}",
            chunk_count=chunk_count,
            vector_count=vector_count,
            idf_count=idf_count,
            coverage_percent=coverage_percent,
            chunks_without_vector=chunks_without_vector,
            distinct_chunk_sources=distinct_chunk_sources,
            distinct_vector_sources=distinct_vector_sources,
            scope=scope,
            storage_mode=storage_mode,
            collection=collection,
            warning=warning,
        )

    def search(self, query: str, top_k: int = 8, filters: dict | None = None, *, formal_reading: bool = False) -> list[PassageEvidence]:
        if not self._is_configured():
            return []
        settings = load_settings()
        db_path = self._store_path()
        if db_path != settings.book_db_path:
            settings = type(settings)(
                base_dir=settings.base_dir,
                books_dir=settings.books_dir,
                memory_dir=settings.memory_dir,
                memory_db_path=settings.memory_db_path,
                book_db_path=db_path,
                legacy_db_path=settings.legacy_db_path,
                db_path=settings.db_path,
                chunk_size=settings.chunk_size,
                chunk_overlap=settings.chunk_overlap,
                vector_dim=settings.vector_dim,
                hybrid_alpha=settings.hybrid_alpha,
                min_book_hits=settings.min_book_hits,
            )
        db = MemoryDB(db_path, read_only=True)
        if formal_reading:
            try:
                retriever = HybridRetriever(settings, db, db)
                hits = retriever.search_formal_books(query, top_k=top_k)
                self.last_retrieval_debug = retriever.retrieval_debug()
                return [self.normalize_result(raw) for hit in hits
                        if self._passes_filters((raw := self._hit_to_raw(hit, settings.books_dir)), filters or {})]
            finally:
                db.close()
        previous_full_scan = os.environ.get("DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN")
        previous_slow_like = os.environ.get("DESTINY_ENABLE_SLOW_LIKE_FALLBACK")
        previous_scope = os.environ.get("DESTINY_BOOK_VECTOR_SCOPE")
        os.environ["DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN"] = "true"
        os.environ["DESTINY_ENABLE_SLOW_LIKE_FALLBACK"] = "true"
        try:
            retriever = HybridRetriever(settings, db, db)
            if self._scope():
                os.environ["DESTINY_BOOK_VECTOR_SCOPE"] = self._scope()
            hits = retriever.hybrid_search(str(query or ""), top_k=max(1, int(top_k)), min_book_hits=0)
            self.last_retrieval_debug = retriever.retrieval_debug()
            results: list[PassageEvidence] = []
            for hit in hits:
                if hit.item_type != "book":
                    continue
                raw = self._hit_to_raw(hit, settings.books_dir)
                if self._passes_filters(raw, filters or {}):
                    results.append(self.normalize_result(raw))
            return results[: max(1, int(top_k))]
        finally:
            if previous_full_scan is None:
                os.environ.pop("DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN", None)
            else:
                os.environ["DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN"] = previous_full_scan
            if previous_slow_like is None:
                os.environ.pop("DESTINY_ENABLE_SLOW_LIKE_FALLBACK", None)
            else:
                os.environ["DESTINY_ENABLE_SLOW_LIKE_FALLBACK"] = previous_slow_like
            if previous_scope is None:
                os.environ.pop("DESTINY_BOOK_VECTOR_SCOPE", None)
            else:
                os.environ["DESTINY_BOOK_VECTOR_SCOPE"] = previous_scope
            db.close()

    def retrieval_debug(self) -> dict:
        return dict(self.last_retrieval_debug)

    def _is_configured(self) -> bool:
        if not self.config.get("enabled"):
            return False
        if str(self.config.get("provider") or "").strip() != "sqlite_tfidf":
            return False
        return self._store_path().exists()

    @staticmethod
    def _hit_to_raw(hit, books_dir: Path) -> dict:
        source = Path(str(hit.source))
        text = str(hit.content or "").strip()
        try:
            relative_path = str(source.relative_to(books_dir))
        except ValueError:
            relative_path = str(source)
        book_id = source.stem or "book"
        return {
            "chunk_id": str(hit.item_id),
            "text": text,
            "score": float(hit.score),
            "metadata": {
                "title": hit.title,
                "author": None,
                "relative_path": relative_path,
                "source_path": hit.source,
                "page": None,
                "chapter": None,
                "chunk_index": hit.chunk_index,
                "chunk_hash": "",
                "file_ext": source.suffix.lower(),
                "book_id": book_id,
                "vector_score": float(hit.vector_score),
                "lexical_score": float(hit.lexical_score),
                "domain": getattr(hit, "domain", ""),
                "vector_scope": getattr(hit, "vector_scope", ""),
                "retrieval_channel": getattr(hit, "retrieval_channel", ""),
            },
        }

    @staticmethod
    def _passes_filters(raw: dict, filters: dict) -> bool:
        if not filters:
            return True
        metadata = raw.get("metadata", {}) if isinstance(raw.get("metadata"), dict) else {}
        file_ext = filters.get("file_ext")
        if file_ext and str(metadata.get("file_ext") or "").lower() != str(file_ext).lower():
            return False
        return True

    @staticmethod
    def refs_to_evidence(refs: list[dict]) -> list[PassageEvidence]:
        items: list[PassageEvidence] = []
        for ref in refs:
            if str(ref.get("type") or "") != "book":
                continue
            source_path = str(ref.get("source") or "")
            source = Path(source_path)
            snippet = str(ref.get("snippet") or "")
            chunk_index = ref.get("chunk_index")
            book_id = source.stem or str(ref.get("title") or "book")
            chunk_id = str(ref.get("evidence_id") or ref.get("chunk_id") or f"{book_id}:{chunk_index}")
            raw = {
                "chunk_id": chunk_id,
                "text": snippet,
                "score": float(ref.get("score") or 0.0),
                "metadata": {
                    "title": ref.get("title") or source.stem,
                    "author": None,
                    "relative_path": source.name,
                    "source_path": source_path,
                    "page": None,
                    "chapter": None,
                    "chunk_index": chunk_index,
                    "chunk_hash": "",
                    "file_ext": source.suffix.lower(),
                    "book_id": book_id,
                    "vector_score": float(ref.get("vector_score") or 0.0),
                    "lexical_score": float(ref.get("lexical_score") or 0.0),
                    "domain": str(ref.get("domain") or ""),
                    "vector_scope": str(ref.get("vector_scope") or ""),
                    "retrieval_channel": str(ref.get("retrieval_channel") or ""),
                },
            }
            items.append(BookVectorClient.normalize_result(raw))
        return items

    @staticmethod
    def normalize_result(raw: dict) -> PassageEvidence:
        metadata = raw.get("metadata", {}) if isinstance(raw.get("metadata"), dict) else {}
        text = str(raw.get("text") or raw.get("text_preview") or "")
        chunk_id = str(raw.get("chunk_id") or metadata.get("chunk_id") or metadata.get("chunk_hash") or "")
        title = str(metadata.get("title") or raw.get("title") or "Unknown Book")
        source_path = str(metadata.get("source_path") or raw.get("source_path") or "")
        relative_path = str(metadata.get("relative_path") or raw.get("relative_path") or "")
        chunk_index = metadata.get("chunk_index", raw.get("chunk_index"))
        book_id = str(metadata.get("book_id") or source_path or relative_path or title)
        passage_id = chunk_id or f"{book_id}:{chunk_index}"
        score = float(raw.get("score") or 0.0)
        return PassageEvidence(
            book={
                "book_id": book_id,
                "title": title,
                "author": str(metadata.get("author") or ""),
                "source_path": source_path,
                "relative_path": relative_path,
            },
            passage={
                "passage_id": passage_id,
                "text": text,
                "chunk_id": chunk_id,
                "chunk_index": chunk_index,
                "chunk_hash": str(metadata.get("chunk_hash") or ""),
                "page": metadata.get("page"),
                "chapter": metadata.get("chapter"),
                "file_ext": str(metadata.get("file_ext") or ""),
                "source_path": source_path,
                "relative_path": relative_path,
                "domain": str(metadata.get("domain") or ""),
                "vector_scope": str(metadata.get("vector_scope") or ""),
                "retrieval_channel": str(metadata.get("retrieval_channel") or ""),
            },
            evidence={
                "evidence_id": f"evidence:{passage_id}",
                "score": score,
                "source_type": "book_vector",
                "status": "retrieved",
                "vector_score": float(metadata.get("vector_score") or 0.0),
                "lexical_score": float(metadata.get("lexical_score") or 0.0),
            },
        )
