from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Iterable
from collections import Counter, defaultdict


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fortune_agents.book_ingest import BookIngestor, ExtractedBook  # noqa: E402
from fortune_agents.config import load_settings  # noqa: E402
from fortune_agents.memory_db import MemoryDB  # noqa: E402
from fortune_agents.retriever import HybridRetriever  # noqa: E402
from fortune_agents.vector_index import char_ngrams, hash_feature  # noqa: E402


SUPPORTED_EXTS = set(BookIngestor.SUPPORTED_EXTS) | {".doc"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def clean_path_text(value: str) -> str:
    # Strip common invisible bidi/control characters that can be copied with paths.
    return re.sub(r"[\u200e\u200f\u202a-\u202e]", "", str(value or "")).strip()


def path_key(path: Path) -> str:
    return str(path.resolve(strict=False)).casefold()


def is_skipped_file(path: Path) -> bool:
    if not path.is_file():
        return True
    if path.name.startswith("._"):
        return True
    if path.suffix.lower() == ".lnk":
        return True
    return any(part.lower() == "__macosx" for part in path.parts)


def iter_supported_files(root: Path) -> Iterable[Path]:
    if not root.exists():
        return []
    out: list[Path] = []
    for path in root.rglob("*"):
        if is_skipped_file(path):
            continue
        if path.suffix.lower() in SUPPORTED_EXTS:
            out.append(path)
    return sorted(out, key=lambda p: str(p).lower())


def collect_target_files(books_dir: Path) -> tuple[list[Path], dict]:
    selected_dirs = [
        books_dir / "待上传文本" / "批量改格式_20250915150240",
        books_dir / "待上传文本" / "2",
        books_dir / "书籍",
    ]
    selected_files = [
        books_dir
        / "道藏大全"
        / "其他道藏合集部分"
        / "2022更新区"
        / "12月新增 道家内单功法"
        / "1"
        / "吕祖太乙金华宗旨全文.doc",
        books_dir
        / "道藏大全"
        / "其他道藏合集部分"
        / "2022更新区"
        / "12月新增 道家内单功法"
        / "1"
        / "太乙金华宗旨.docx",
    ]

    files: list[Path] = []
    scope: dict = {
        "selected_dirs": [],
        "selected_files": [],
        "root_txt_files": 0,
    }

    for directory in selected_dirs:
        exists = directory.exists()
        directory_files = list(iter_supported_files(directory)) if exists else []
        files.extend(directory_files)
        scope["selected_dirs"].append(
            {
                "path": str(directory),
                "exists": exists,
                "supported_files": len(directory_files),
                "bytes": sum(p.stat().st_size for p in directory_files if p.exists()),
            }
        )

    for file_path in selected_files:
        exists = file_path.exists()
        supported = file_path.suffix.lower() in SUPPORTED_EXTS
        if exists and supported and not is_skipped_file(file_path):
            files.append(file_path)
        scope["selected_files"].append(
            {
                "path": str(file_path),
                "exists": exists,
                "supported": supported,
                "bytes": file_path.stat().st_size if exists else 0,
            }
        )

    root_txt = [
        p
        for p in books_dir.glob("*.txt")
        if p.is_file() and not is_skipped_file(p)
    ]
    root_txt.sort(key=lambda p: str(p).lower())
    files.extend(root_txt)
    scope["root_txt_files"] = len(root_txt)

    deduped: list[Path] = []
    seen: set[str] = set()
    for path in files:
        key = path_key(path)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(path)
    return deduped, scope


def safe_modified_at(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        return ""


def doc_text_via_powershell_com(path: Path) -> str:
    script = r"""
param(
  [Parameter(Mandatory = $true)][string]$Path,
  [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = "Stop"
$word = $null
$doc = $null
try {
  $word = New-Object -ComObject Word.Application
  $word.Visible = $false
  $word.DisplayAlerts = 0
  $doc = $word.Documents.Open($Path, $false, $true)
  $text = $doc.Content.Text
  [System.IO.File]::WriteAllText($Out, $text, [System.Text.UTF8Encoding]::new($false))
} finally {
  if ($doc -ne $null) { $doc.Close($false) | Out-Null }
  if ($word -ne $null) { $word.Quit() | Out-Null }
}
"""
    with tempfile.TemporaryDirectory(prefix="destiny_doc_") as tmp:
        script_path = Path(tmp) / "extract_doc.ps1"
        out_path = Path(tmp) / "out.txt"
        script_path.write_text(script, encoding="utf-8")
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
                "-Path",
                str(path),
                "-Out",
                str(out_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            check=False,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise RuntimeError(detail[:800] or f"powershell COM exited {completed.returncode}")
        return out_path.read_text(encoding="utf-8", errors="replace")


def doc_text_via_antiword(path: Path) -> str:
    antiword = shutil.which("antiword")
    if not antiword:
        raise RuntimeError("antiword not found")
    completed = subprocess.run(
        [antiword, str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(detail[:800] or f"antiword exited {completed.returncode}")
    return completed.stdout


def doc_text_fallback(path: Path) -> str:
    raw = path.read_bytes()
    candidates = []
    for enc in ("utf-16le", "gb18030", "utf-8"):
        try:
            text = raw.decode(enc, errors="ignore")
        except Exception:
            continue
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", text)
        text = re.sub(r"\s+", " ", text)
        cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
        candidates.append((cjk, text))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1] if candidates else ""


def extract_book(ingestor: BookIngestor, path: Path) -> ExtractedBook:
    if path.suffix.lower() != ".doc":
        return ingestor.extract_safely(path)

    item = ExtractedBook(source_path=str(path), title=path.stem, extension=".doc")
    warnings: list[str] = []
    for method, reader in (
        ("doc-word-com", doc_text_via_powershell_com),
        ("doc-antiword", doc_text_via_antiword),
        ("doc-binary-fallback", doc_text_fallback),
    ):
        try:
            raw = reader(path)
        except Exception as exc:
            warnings.append(f"{method} failed: {exc}")
            continue
        text = ingestor._normalize_text(raw)
        if text.strip():
            item.text = text
            item.method = method
            item.warnings.extend(warnings)
            return item
        warnings.append(f"{method} returned empty text")
    item.method = "doc-empty"
    item.warnings.extend(warnings)
    item.error = "Could not extract legacy .doc text"
    return item


def clear_source_chunks(db: MemoryDB, source_path: str) -> None:
    db.conn.execute(
        "DELETE FROM vectors WHERE chunk_id IN (SELECT id FROM chunks WHERE source_path = ?)",
        (source_path,),
    )
    db.conn.execute(
        "DELETE FROM chunks_fts WHERE chunk_id IN (SELECT id FROM chunks WHERE source_path = ?)",
        (source_path,),
    )
    db.conn.execute("DELETE FROM chunks WHERE source_path = ?", (source_path,))


def row_is_current(row, path: Path) -> bool:
    if row is None:
        return False
    try:
        size_ok = int(row["size_bytes"] or 0) == int(path.stat().st_size)
    except Exception:
        size_ok = False
    modified_ok = str(row["modified_at"] or "") == safe_modified_at(path)
    return str(row["status"] or "") == "indexed" and size_ok and modified_ok


def row_is_unchanged_status(row, path: Path, statuses: set[str]) -> bool:
    if row is None:
        return False
    try:
        size_ok = int(row["size_bytes"] or 0) == int(path.stat().st_size)
    except Exception:
        size_ok = False
    modified_ok = str(row["modified_at"] or "") == safe_modified_at(path)
    status_ok = str(row["status"] or "").strip().lower() in statuses
    return status_ok and size_ok and modified_ok


def ingest_targets(
    *,
    db: MemoryDB,
    ingestor: BookIngestor,
    retriever: HybridRetriever,
    files: list[Path],
    force: bool,
    retry_failed: bool,
    dry_run: bool,
) -> dict:
    docs = {str(row["source_path"]): row for row in db.list_source_documents()}
    report = {
        "files_total": len(files),
        "indexed_existing": 0,
        "ingested": 0,
        "failed": 0,
        "empty": 0,
        "skipped_failed_existing": 0,
        "skipped_empty_existing": 0,
        "skipped_missing": 0,
        "items": [],
    }
    for index, file_path in enumerate(files, start=1):
        file_path = Path(clean_path_text(str(file_path)))
        item_report = {
            "index": index,
            "path": str(file_path),
            "status": "",
            "chunks": 0,
            "method": "",
            "error": "",
            "warnings": [],
        }
        if not file_path.exists():
            item_report["status"] = "missing"
            report["skipped_missing"] += 1
            report["items"].append(item_report)
            continue

        source_path = str(file_path)
        existing = docs.get(source_path)
        if existing is not None and row_is_current(existing, file_path) and not force:
            item_report["status"] = "indexed_existing"
            item_report["chunks"] = int(existing["chunk_count"] or 0)
            item_report["method"] = str(existing["extraction_method"] or "")
            report["indexed_existing"] += 1
            report["items"].append(item_report)
            continue
        if existing is not None and not force and not retry_failed:
            if row_is_unchanged_status(existing, file_path, {"failed"}):
                item_report["status"] = "failed_existing"
                item_report["method"] = str(existing["extraction_method"] or "")
                item_report["error"] = str(existing["error_text"] or "")
                report["skipped_failed_existing"] += 1
                report["items"].append(item_report)
                continue
            if row_is_unchanged_status(existing, file_path, {"empty"}):
                item_report["status"] = "empty_existing"
                item_report["method"] = str(existing["extraction_method"] or "")
                item_report["error"] = str(existing["error_text"] or "")
                report["skipped_empty_existing"] += 1
                report["items"].append(item_report)
                continue

        if dry_run:
            item_report["status"] = "would_ingest"
            report["items"].append(item_report)
            continue

        clear_source_chunks(db, source_path)
        extracted = extract_book(ingestor, file_path)
        item_report["method"] = extracted.method
        item_report["warnings"] = list(extracted.warnings)
        item_report["error"] = extracted.error
        doc_uid = retriever._doc_uid(file_path)
        modified_at = safe_modified_at(file_path)

        if extracted.error:
            db.upsert_source_document(
                doc_uid=doc_uid,
                source_path=source_path,
                title=file_path.stem,
                extension=file_path.suffix.lower(),
                size_bytes=file_path.stat().st_size,
                modified_at=modified_at,
                status="failed",
                extraction_method=extracted.method,
                ocr_pages=extracted.ocr_pages,
                chunk_count=0,
                warnings=extracted.warnings,
                error_text=extracted.error,
                last_indexed_at=now_iso(),
            )
            db.commit()
            item_report["status"] = "failed"
            report["failed"] += 1
            report["items"].append(item_report)
            continue

        chunks = retriever.chunk_text(extracted.text, retriever.settings.chunk_size, retriever.settings.chunk_overlap)
        if not chunks:
            db.upsert_source_document(
                doc_uid=doc_uid,
                source_path=source_path,
                title=file_path.stem,
                extension=file_path.suffix.lower(),
                size_bytes=file_path.stat().st_size,
                modified_at=modified_at,
                status="empty",
                extraction_method=extracted.method,
                ocr_pages=extracted.ocr_pages,
                chunk_count=0,
                warnings=extracted.warnings,
                error_text="empty extracted text",
                last_indexed_at=now_iso(),
            )
            db.commit()
            item_report["status"] = "empty"
            report["empty"] += 1
            report["items"].append(item_report)
            continue

        for chunk_index, chunk in enumerate(chunks):
            db.upsert_chunk(source_path=source_path, title=file_path.stem, chunk_index=chunk_index, content=chunk)
        db.upsert_source_document(
            doc_uid=doc_uid,
            source_path=source_path,
            title=file_path.stem,
            extension=file_path.suffix.lower(),
            size_bytes=file_path.stat().st_size,
            modified_at=modified_at,
            status="indexed",
            extraction_method=extracted.method,
            ocr_pages=extracted.ocr_pages,
            chunk_count=len(chunks),
            warnings=extracted.warnings,
            error_text="",
            last_indexed_at=now_iso(),
        )
        db.commit()
        item_report["status"] = "ingested"
        item_report["chunks"] = len(chunks)
        report["ingested"] += 1
        report["items"].append(item_report)
    return report


def selected_chunk_rows(db: MemoryDB, files: list[Path]) -> list:
    paths = [str(Path(clean_path_text(str(p)))) for p in files]
    if not paths:
        return []
    rows = []
    batch_size = 700
    for start in range(0, len(paths), batch_size):
        batch = paths[start : start + batch_size]
        placeholders = ",".join("?" for _ in batch)
        rows.extend(
            db.conn.execute(
                f"""
                SELECT id, source_path, title, chunk_index, content
                FROM chunks
                WHERE source_path IN ({placeholders})
                ORDER BY source_path, chunk_index
                """,
                batch,
            ).fetchall()
        )
    return rows


def rebuild_selected_vectors(db: MemoryDB, settings, files: list[Path], dry_run: bool) -> dict:
    rows = selected_chunk_rows(db, files)
    scope = "selected"
    report = {
        "scope": scope,
        "storage_mode": "scoped",
        "selected_sources": len(files),
        "selected_chunks": len(rows),
        "vector_features": 0,
        "vectors_replaced": False,
        "legacy_vectors_preserved": True,
    }
    if dry_run:
        return report
    if not rows:
        db.replace_scoped_book_vectors(
            scope,
            [],
            {},
            collection="selected_book_vectors",
            notes="selected target scope was empty",
        )
        report["vectors_replaced"] = True
        return report

    max_chars = max(400, int(os.getenv("DESTINY_SELECTED_VECTOR_MAX_CHARS", "2500")))

    # Stream the same hashed char n-gram TF-IDF logic used by vector_index.py.
    # The full target can contain large book chunks, so keep only counters and
    # write vectors in batches instead of materializing all dense JSON records.
    counters: list[Counter[int]] = []
    df: defaultdict[int, int] = defaultdict(int)
    for row in rows:
        counter: Counter[int] = Counter()
        content = str(row["content"])
        if len(content) > max_chars:
            content = content[:max_chars]
        for token in char_ngrams(content):
            idx = hash_feature(token, settings.vector_dim)
            counter[idx] += 1
        counters.append(counter)
        for idx in counter:
            df[idx] += 1

    n_docs = max(len(counters), 1)
    idf = {idx: math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0 for idx, freq in df.items()}

    batch: list[tuple[int, str, float]] = []
    all_records: list[tuple[int, str, float]] = []
    batch_size = 500
    for i, counter in enumerate(counters):
        vec: dict[int, float] = {}
        sq_sum = 0.0
        for idx, tf in counter.items():
            weight = (1.0 + math.log(tf)) * idf.get(idx, 1.0)
            vec[idx] = weight
            sq_sum += weight * weight
        norm = math.sqrt(sq_sum) if sq_sum > 0 else 1e-12
        record = (int(rows[i]["id"]), db.serialize_vector(vec), float(norm))
        batch.append(record)
        all_records.append(record)
        if len(batch) >= batch_size:
            batch.clear()
    db.replace_scoped_book_vectors(
        scope,
        all_records,
        idf,
        collection="selected_book_vectors",
        notes="selected scope built by scripts/build_selected_book_vectors.py",
    )
    report["vector_features"] = len(idf)
    report["vectors_replaced"] = True
    report["max_chars_per_chunk"] = max_chars
    return report


def write_report(settings, report: dict) -> Path:
    path = settings.memory_dir / "selected_book_vectors_report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Ingest and vectorize only the explicitly selected book-library scope."
    )
    parser.add_argument("--dry-run", action="store_true", help="Show scope without writing DB changes.")
    parser.add_argument("--force-reingest", action="store_true", help="Re-extract selected files even if current.")
    parser.add_argument("--retry-failed", action="store_true", help="Retry unchanged files previously marked failed/empty.")
    parser.add_argument("--report", default="", help="Optional JSON report path.")
    args = parser.parse_args()

    settings = load_settings()
    db = MemoryDB(settings.book_db_path)
    db.conn.execute("PRAGMA busy_timeout = 60000;")
    db.init_schema()
    ingestor = BookIngestor(settings)
    retriever = HybridRetriever(settings, db, db)

    try:
        files, scope = collect_target_files(settings.books_dir)
        ingest_report = ingest_targets(
            db=db,
            ingestor=ingestor,
            retriever=retriever,
            files=files,
            force=bool(args.force_reingest),
            retry_failed=bool(args.retry_failed),
            dry_run=bool(args.dry_run),
        )
        vector_report = rebuild_selected_vectors(db, settings, files, dry_run=bool(args.dry_run))
        db_counts = {
            "source_documents": int(db.conn.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0]),
            "chunks_total": int(db.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]),
            "vectors_total": int(db.conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]),
            "idf_total": int(db.conn.execute("SELECT COUNT(*) FROM idf").fetchone()[0]),
            "selected_vectors_total": int(
                db.conn.execute(
                    "SELECT COUNT(*) FROM book_vectors_scoped WHERE scope = 'selected'"
                ).fetchone()[0]
            ),
            "selected_idf_total": int(
                db.conn.execute(
                    "SELECT COUNT(*) FROM book_idf_scoped WHERE scope = 'selected'"
                ).fetchone()[0]
            ),
        }
        report = {
            "generated_at": now_iso(),
            "dry_run": bool(args.dry_run),
            "books_dir": str(settings.books_dir),
            "book_db_path": str(settings.book_db_path),
            "scope": scope,
            "target_files": len(files),
            "target_file_paths": [str(p) for p in files],
            "ingest": ingest_report,
            "vectors": vector_report,
            "db_counts": db_counts,
            "runtime_note": "Set DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN=true to scan these book vectors at query time.",
        }
        report_path = Path(args.report) if args.report else write_report(settings, report)
        if args.report:
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        summary = {
            "generated_at": report["generated_at"],
            "dry_run": report["dry_run"],
            "books_dir": report["books_dir"],
            "book_db_path": report["book_db_path"],
            "target_files": report["target_files"],
            "ingest": {
                key: value
                for key, value in ingest_report.items()
                if key != "items"
            },
            "vectors": vector_report,
            "db_counts": db_counts,
            "report_path": str(report_path),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
