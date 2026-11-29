from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys


BOOK_TABLES = ["chunks", "chunks_fts", "vectors", "idf", "source_documents"]
BOOK_INDEXES = ["idx_source_documents_status", "idx_source_documents_extension"]
PERSONAL_TABLES = [
    "memories",
    "memories_fts",
    "memory_vectors",
    "memory_idf",
    "profiles",
    "case_reviews",
]
PERSONAL_INDEXES = ["idx_case_reviews_case_key"]


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def object_sql(conn: sqlite3.Connection, name: str) -> str | None:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = ? AND sql IS NOT NULL",
        (name,),
    ).fetchone()
    return str(row["sql"]) if row else None


def table_count(conn: sqlite3.Connection, name: str) -> int:
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
    except sqlite3.OperationalError:
        return 0


def backup_sqlite(src_path: Path, backup_path: Path) -> None:
    src = sqlite3.connect(str(src_path))
    dst = sqlite3.connect(str(backup_path))
    try:
        src.backup(dst, pages=2048)
    finally:
        dst.close()
        src.close()


def copy_table(src: sqlite3.Connection, dst: sqlite3.Connection, table: str, batch_size: int = 500) -> None:
    sql = object_sql(src, table)
    if not sql:
        return
    dst.execute(sql)
    cursor = src.execute(f"SELECT * FROM {table}")
    columns = [str(desc[0]) for desc in cursor.description]
    if not columns:
        return
    placeholders = ",".join("?" for _ in columns)
    quoted = ",".join(f'"{c}"' for c in columns)
    insert_sql = f"INSERT INTO {table} ({quoted}) VALUES ({placeholders})"
    while True:
        rows = cursor.fetchmany(batch_size)
        if not rows:
            break
        dst.executemany(
            insert_sql,
            [tuple(row[c] for c in columns) for row in rows],
        )


def create_indexes(src: sqlite3.Connection, dst: sqlite3.Connection, names: list[str]) -> None:
    for name in names:
        sql = object_sql(src, name)
        if sql:
            dst.execute(sql)


def split_db(src_path: Path, personal_path: Path, books_path: Path, backup: bool = True) -> dict:
    src_path = src_path.resolve()
    personal_path = personal_path.resolve()
    books_path = books_path.resolve()
    if not src_path.exists():
        raise FileNotFoundError(src_path)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = src_path.with_name(f"{src_path.stem}.backup_before_split_{stamp}{src_path.suffix}")
    if backup:
        backup_sqlite(src_path, backup_path)

    for target in (personal_path, books_path):
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target_backup = target.with_name(f"{target.stem}.backup_before_resplit_{stamp}{target.suffix}")
            shutil.copy2(target, target_backup)
            target.unlink()
        wal = target.with_name(target.name + "-wal")
        shm = target.with_name(target.name + "-shm")
        for sidecar in (wal, shm):
            if sidecar.exists():
                sidecar.unlink()

    src = connect(src_path)
    personal = connect(personal_path)
    books = connect(books_path)
    try:
        for conn in (personal, books):
            conn.execute("PRAGMA foreign_keys = OFF;")
            conn.execute("PRAGMA journal_mode = DELETE;")

        for table in BOOK_TABLES:
            copy_table(src, books, table)
        create_indexes(src, books, BOOK_INDEXES)

        for table in PERSONAL_TABLES:
            copy_table(src, personal, table)
        create_indexes(src, personal, PERSONAL_INDEXES)

        books.commit()
        personal.commit()

        source_counts = {name: table_count(src, name) for name in BOOK_TABLES + PERSONAL_TABLES}
        book_counts = {name: table_count(books, name) for name in BOOK_TABLES}
        personal_counts = {name: table_count(personal, name) for name in PERSONAL_TABLES}
        mismatches = []
        for name, count in book_counts.items():
            if count != source_counts.get(name, 0):
                mismatches.append({"table": name, "source": source_counts.get(name, 0), "target": count})
        for name, count in personal_counts.items():
            if count != source_counts.get(name, 0):
                mismatches.append({"table": name, "source": source_counts.get(name, 0), "target": count})
        return {
            "source": str(src_path),
            "backup": str(backup_path) if backup else "",
            "personal_db": str(personal_path),
            "book_db": str(books_path),
            "source_counts": source_counts,
            "personal_counts": personal_counts,
            "book_counts": book_counts,
            "ok": not mismatches,
            "mismatches": mismatches,
        }
    finally:
        src.close()
        personal.close()
        books.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Split Destiny Studio mixed SQLite DB into personal and book DBs.")
    default_dir = Path(os.getenv("WILLFATE_HOME", str(Path.home() / ".willfate"))) / "memory_store"
    parser.add_argument("--source", default=str(default_dir / "memory.db"))
    parser.add_argument("--personal", default=str(default_dir / "personal_memory.db"))
    parser.add_argument("--books", default=str(default_dir / "books.db"))
    parser.add_argument("--no-backup", action="store_true")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    report = split_db(
        src_path=Path(args.source),
        personal_path=Path(args.personal),
        books_path=Path(args.books),
        backup=not args.no_backup,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
