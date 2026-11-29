from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import os

from .model_router import DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD, GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD


def default_home_dir() -> Path:
    raw = (os.getenv("WILLFATE_HOME") or os.getenv("DESTINY_BASE_DIR") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".willfate"


def _default_accounts_root() -> Path:
    raw = os.getenv("DESTINY_ACCOUNTS_ROOT", "").strip()
    if raw:
        return Path(raw).expanduser()
    return default_home_dir() / "memory_store" / "accounts"


@dataclass(frozen=True)
class Settings:
    base_dir: Path
    books_dir: Path
    memory_dir: Path
    memory_db_path: Path
    book_db_path: Path
    legacy_db_path: Path
    db_path: Path
    chunk_size: int = 900
    chunk_overlap: int = 150
    vector_dim: int = 2048
    hybrid_alpha: float = 0.45
    min_book_hits: int = 3
    accounts_root: Path = field(default_factory=_default_accounts_root)


def _db_path_from_env(env_name: str, default_path: Path, filename: str) -> Path:
    raw = os.getenv(env_name, "").strip()
    path = Path(raw).expanduser() if raw else default_path
    if path.exists() and path.is_dir():
        return path / filename
    if raw and path.suffix.lower() != ".db":
        return path / filename
    return path


def load_settings() -> Settings:
    base = default_home_dir()
    books = Path(os.getenv("DESTINY_BOOKS_DIR", str(base / "books"))).expanduser()
    memory = Path(os.getenv("DESTINY_MEMORY_DIR", str(base / "memory_store"))).expanduser()
    accounts_root = Path(os.getenv("DESTINY_ACCOUNTS_ROOT", str(memory / "accounts"))).expanduser()
    memory.mkdir(parents=True, exist_ok=True)
    legacy_db_path = _db_path_from_env("DESTINY_DB_PATH", memory / "memory.db", "memory.db")
    default_memory_db = memory / "personal_memory.db"
    default_book_db = memory / "books.db"
    memory_db_path = _db_path_from_env(
        "DESTINY_MEMORY_DB_PATH",
        default_memory_db if default_memory_db.exists() or not legacy_db_path.exists() else legacy_db_path,
        "personal_memory.db",
    )
    book_db_path = _db_path_from_env(
        "DESTINY_BOOK_DB_PATH",
        default_book_db if default_book_db.exists() or not legacy_db_path.exists() else legacy_db_path,
        "books.db",
    )
    return Settings(
        base_dir=base,
        books_dir=books,
        memory_dir=memory,
        accounts_root=accounts_root,
        memory_db_path=memory_db_path,
        book_db_path=book_db_path,
        legacy_db_path=legacy_db_path,
        db_path=memory_db_path,
    )


HANDOFF_TOKEN_THRESHOLDS = {
    "gpt-5.6-terra": GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD,
    "deepseek-v4-pro": DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD,
}
