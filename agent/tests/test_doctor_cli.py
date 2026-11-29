from __future__ import annotations

import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_doctor_cli_command_is_registered() -> None:
    sys.path.insert(0, str(PROJECT_ROOT))
    try:
        import studio_agent

        parser = studio_agent.build_parser()
        args = parser.parse_args(["doctor"])
    finally:
        try:
            sys.path.remove(str(PROJECT_ROOT))
        except ValueError:
            pass

    assert args.command == "doctor"


def test_doctor_full_alias_is_registered() -> None:
    sys.path.insert(0, str(PROJECT_ROOT))
    try:
        import studio_agent

        parser = studio_agent.build_parser()
        args = parser.parse_args(["doctor-full"])
    finally:
        try:
            sys.path.remove(str(PROJECT_ROOT))
        except ValueError:
            pass

    assert args.command == "doctor-full"


def test_doctor_report_summarizes_live_health_without_writing_target_audit(monkeypatch, tmp_path: Path) -> None:
    from fortune_agents.config import Settings
    from fortune_agents.doctor import build_doctor_report
    from fortune_agents.memory_db import MemoryDB
    from fortune_agents.orchestrator import DestinyStudioAgentSystem

    memory_dir = tmp_path / "memory"
    books_dir = tmp_path / "books"
    memory_dir.mkdir(parents=True)
    books_dir.mkdir(parents=True)
    target = books_dir / "sample.txt"
    target.write_text("sample", encoding="utf-8")
    report_path = memory_dir / "target_library_audit.json"
    report_path.write_text("keep-me", encoding="utf-8")

    memory_db_path = memory_dir / "personal_memory.db"
    book_db_path = memory_dir / "books.db"
    memory_db = MemoryDB(memory_db_path)
    book_db = MemoryDB(book_db_path)
    memory_db.init_schema()
    book_db.init_schema()
    memory_db.close()
    book_db.close()

    settings = Settings(
        base_dir=tmp_path,
        books_dir=books_dir,
        memory_dir=memory_dir,
        memory_db_path=memory_db_path,
        book_db_path=book_db_path,
        legacy_db_path=memory_dir / "memory.db",
        db_path=memory_db_path,
    )
    monkeypatch.setenv("DESTINY_BASE_DIR", str(tmp_path))
    monkeypatch.setenv("DESTINY_MEMORY_DIR", str(memory_dir))
    monkeypatch.setenv("DESTINY_BOOKS_DIR", str(books_dir))
    monkeypatch.setenv("DESTINY_MEMORY_DB_PATH", str(memory_db_path))
    monkeypatch.setenv("DESTINY_BOOK_DB_PATH", str(book_db_path))

    system = DestinyStudioAgentSystem(settings)
    try:
        report = system.doctor(base_report=build_doctor_report())
    finally:
        system.close()

    target_audit = report["checks"]["target_library"]["audit"]
    assert target_audit["target_files_expected"] == 1
    assert target_audit["missing"] == 1
    assert target_audit["write_report"] is False
    assert target_audit["report_path_written"] is False
    assert report_path.read_text(encoding="utf-8") == "keep-me"
