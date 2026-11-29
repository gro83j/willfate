# Book vector integration

The book vector store is connected as a local read-only SQLite + sparse TF-IDF adapter.

Current config:

```text
provider: sqlite_tfidf
store_path: ~/.willfate/memory_store\books.db
logical collection: selected_book_vectors
tables: chunks, vectors, idf, source_documents
embedding: local hashed char n-gram TF-IDF
dimension: 2048
service: none
```

Health check:

```powershell
python .\studio_agent.py book-vector-health
```

Search:

```powershell
python .\studio_agent.py book-vector-search --query "内丹" --top-k 3
.\adapters\codex\destiny-codex.ps1 book-vector-search -Query "内丹" -TopK 3
```

The adapter maps results to:

```text
Book -> Passage -> Evidence
Claim -> Evidence -> Passage
```

It does not rewrite chunks, rebuild vectors, move books, or write to `books.db`.

## Future external vector store checklist

Required information before connection:

- Provider: Chroma, Qdrant, FAISS, LanceDB, SQLite-vec, Milvus, or other.
- Store path or service URL.
- Collection or index name.
- Embedding model and dimension.
- Whether a separate service must run.
- A health check command.
- A query example.
- One sample chunk result with metadata.

Required fields:

```text
chunk_id or stable fields to derive it
text or text_preview
relative_path or source_path
chunk_index or chunk_hash
score
```

The adapter may map results to:

```text
Book -> Passage -> Evidence
Claim -> Evidence -> Passage
```

If this adapter is disabled or a future external store is unavailable, `book_vector_client.health_check()` must return `vector_status=unavailable`. The agent must say the book vector store is unavailable and must not fabricate citations.
