from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from fortune_agents.config import Settings
from fortune_agents.memory_db import MemoryDB
from fortune_agents.quality_eval import PersonalizationEvaluator
from fortune_agents.retriever import HybridRetriever


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _settings(tmp_path: Path) -> Settings:
    base = tmp_path / "base"
    books = tmp_path / "books"
    memory = tmp_path / "memory"
    memory.mkdir(parents=True, exist_ok=True)
    books.mkdir(parents=True, exist_ok=True)
    return Settings(
        base_dir=base,
        books_dir=books,
        memory_dir=memory,
        memory_db_path=memory / "personal_memory.db",
        book_db_path=memory / "books.db",
        legacy_db_path=memory / "memory.db",
        db_path=memory / "personal_memory.db",
    )


def _retriever(tmp_path: Path) -> HybridRetriever:
    settings = _settings(tmp_path)
    memory_db = MemoryDB(settings.memory_db_path)
    book_db = MemoryDB(settings.book_db_path)
    memory_db.init_schema()
    book_db.init_schema()
    return HybridRetriever(settings, memory_db, book_db)


def test_quality_health_reports_local_gate_not_deepeval_metrics(tmp_path: Path) -> None:
    evaluator = PersonalizationEvaluator(tmp_path / "memory")

    health = evaluator.health()
    result = evaluator.evaluate(
        question="请简单说一下",
        reply="事实：这是本地规则检查。推断：没有启用模型级评测。建议：继续补测试。",
        user_context_text="",
        references=[],
        response_mode="chat",
    )

    assert health["backend"] == "local-gate"
    assert health["mode"] == "local_heuristic_rules"
    assert health["deepeval_metrics_enabled"] is False
    assert health["deepeval_package_available"] == (importlib.util.find_spec("deepeval") is not None)
    assert result.backend == "local-gate"


def test_audit_target_library_no_write_does_not_touch_report_file(tmp_path: Path) -> None:
    retriever = _retriever(tmp_path)
    target_file = retriever.settings.books_dir / "sample.txt"
    target_file.write_text("sample", encoding="utf-8")
    report_path = retriever.settings.memory_dir / "target_library_audit.json"
    report_path.write_text("keep-me", encoding="utf-8")
    before_stat = report_path.stat()

    report = retriever.audit_target_library(no_write=True)

    assert report["write_report"] is False
    assert report["report_path_written"] is False
    assert report["missing"] == 1
    assert report["summary"]["problem_count"] == 1
    assert report_path.read_text(encoding="utf-8") == "keep-me"
    after_stat = report_path.stat()
    assert after_stat.st_size == before_stat.st_size
    assert after_stat.st_mtime == before_stat.st_mtime

    retriever.memory_db.close()
    retriever.book_db.close()


def test_audit_target_library_summary_exposes_timeout_and_stale_progress(tmp_path: Path) -> None:
    retriever = _retriever(tmp_path)
    target_file = retriever.settings.books_dir / "书籍" / "timeout.pdf"
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.write_bytes(b"%PDF-1.4")
    modified_at = retriever._modified_at(target_file)
    retriever.book_db.upsert_source_document(
        doc_uid=retriever._doc_uid(target_file),
        source_path=str(target_file),
        title="timeout",
        extension=".pdf",
        size_bytes=target_file.stat().st_size,
        modified_at=modified_at,
        status="failed",
        extraction_method="pdf-timeout",
        ocr_status="attempted",
        ocr_pages=0,
        chunk_count=0,
        warnings=["OCR timeout (9s)."],
        error_text="Extraction timeout after 900s",
        last_indexed_at="",
    )
    retriever.book_db.commit()
    old_updated = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat()
    (retriever.settings.memory_dir / "target_library_progress.json").write_text(
        json.dumps({"status": "running", "updated_at": old_updated}, ensure_ascii=False),
        encoding="utf-8",
    )

    report = retriever.audit_target_library(no_write=True)

    assert report["failed"] == 1
    assert report["summary"]["problem_count"] == 1
    assert report["summary"]["timeout_count"] == 1
    assert report["summary"]["failed_by_status"] == {"failed": 1}
    assert report["summary"]["timeout_by_method"] == {"pdf-timeout": 1}
    assert report["summary"]["timeout_samples"][0]["error"] == "Extraction timeout after 900s"
    assert report["stale_progress"]["stale_running"] is True

    retriever.memory_db.close()
    retriever.book_db.close()


def test_audit_target_library_marks_accepted_waivers_without_hiding_failures(tmp_path: Path) -> None:
    retriever = _retriever(tmp_path)
    target_file = retriever.settings.books_dir / "书籍" / "timeout.pdf"
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.write_bytes(b"%PDF-1.4")
    doc_uid = retriever._doc_uid(target_file)
    retriever.book_db.upsert_source_document(
        doc_uid=doc_uid,
        source_path=str(target_file),
        title="timeout",
        extension=".pdf",
        size_bytes=target_file.stat().st_size,
        modified_at=retriever._modified_at(target_file),
        status="failed",
        extraction_method="pdf-timeout",
        ocr_status="attempted",
        ocr_pages=0,
        chunk_count=0,
        warnings=["Full PDF extraction timed out; fallback to first 120 pages."],
        error_text="Extraction timeout after 900s",
        last_indexed_at="",
    )
    retriever.book_db.commit()
    retriever.target_library_waiver_path().write_text(
        json.dumps(
            {
                "version": 1,
                "entries": [
                    {
                        "doc_uid": doc_uid,
                        "filename": target_file.name,
                        "status": "accepted",
                        "reason": "Known large PDF timeout; retry as a separate corpus job.",
                        "accepted_at": "2026-05-20T00:00:00+08:00",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    report = retriever.audit_target_library(no_write=True)

    assert report["failed"] == 1
    assert report["all_indexed"] is False
    assert report["all_indexed_or_waived"] is True
    assert report["waiver_config"]["matched_problem_count"] == 1
    assert report["summary"]["problem_count"] == 1
    assert report["summary"]["waived_problem_count"] == 1
    assert report["summary"]["unwaived_problem_count"] == 0
    assert report["summary"]["waived_by_status"] == {"failed": 1}
    assert report["summary"]["unwaived_by_status"] == {}
    assert report["items"][0]["status"] == "failed"
    assert report["items"][0]["status_effective"] == "failed_waived"
    assert report["items"][0]["waived"] is True

    retriever.memory_db.close()
    retriever.book_db.close()


def test_corpus_extraction_health_separates_runtime_from_index_quality(tmp_path: Path) -> None:
    retriever = _retriever(tmp_path)
    target_file = retriever.settings.books_dir / "sample.pdf"
    target_file.write_bytes(b"%PDF-1.4")
    retriever.book_db.upsert_source_document(
        doc_uid=retriever._doc_uid(target_file),
        source_path=str(target_file),
        title="sample",
        extension=".pdf",
        size_bytes=target_file.stat().st_size,
        modified_at=retriever._modified_at(target_file),
        status="failed",
        extraction_method="pdf-timeout",
        ocr_status="attempted",
        ocr_pages=0,
        chunk_count=0,
        warnings=["Full PDF extraction timed out; fallback to first 120 pages.", "OCR returned empty text"],
        error_text="Extraction timeout after 900s",
        last_indexed_at="",
    )
    retriever.book_db.commit()

    health = retriever.corpus_extraction_health()

    assert health["status"] == "warning"
    assert health["failed_documents"] == 1
    assert health["timeout_count"] == 1
    assert health["partial_count"] == 1
    assert health["ocr_empty_count"] == 1
    assert health["note"].startswith("This checks corpus extraction")

    retriever.memory_db.close()
    retriever.book_db.close()


def test_audit_target_library_cli_accepts_no_write() -> None:
    sys.path.insert(0, str(PROJECT_ROOT))
    try:
        import studio_agent

        parser = studio_agent.build_parser()
        args = parser.parse_args(["audit-target-library", "--no-write"])
    finally:
        try:
            sys.path.remove(str(PROJECT_ROOT))
        except ValueError:
            pass

    assert args.command == "audit-target-library"
    assert args.no_write is True


def test_stage_d_cli_registers_health_and_governance_commands() -> None:
    sys.path.insert(0, str(PROJECT_ROOT))
    try:
        import studio_agent

        parser = studio_agent.build_parser()
        assert parser.parse_args(["doctor", "--full"]).full is True
        assert parser.parse_args(["doctor-full"]).command == "doctor-full"
        assert parser.parse_args(["corpus-extraction-health"]).command == "corpus-extraction-health"
        assert parser.parse_args(["encoding-doctor", "--max-files", "25"]).max_files == 25
        assert parser.parse_args(["golden-queries"]).command == "golden-queries"
        assert parser.parse_args(["pre-upgrade-snapshot", "--out-dir", "x"]).out_dir == "x"
    finally:
        try:
            sys.path.remove(str(PROJECT_ROOT))
        except ValueError:
            pass
