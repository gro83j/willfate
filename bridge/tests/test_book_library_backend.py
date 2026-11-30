import importlib.util
import base64
import sys
import threading
from dataclasses import dataclass
from pathlib import Path


SERVER_PATH = Path(__file__).resolve().parents[1] / "server.py"


def load_server_module():
    spec = importlib.util.spec_from_file_location("mingli_server_book_library", SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_backend(server):
    backend = server.MingliBackend.__new__(server.MingliBackend)
    backend.mock = True
    backend._book_library_lock = threading.Lock()
    backend.project_root = Path(__file__).resolve().parents[2] / "agent"
    return backend


@dataclass
class Runtime:
    settings: object
    memory_db: object
    book_db: object
    retriever: object


def make_runtime(tmp_path):
    project_root = Path(__file__).resolve().parents[2] / "agent"
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    from fortune_agents.config import Settings
    from fortune_agents.memory_db import MemoryDB
    from fortune_agents.retriever import HybridRetriever

    books_dir = tmp_path / "books"
    memory_dir = tmp_path / "memory"
    books_dir.mkdir()
    memory_dir.mkdir()
    settings = Settings(
        base_dir=tmp_path,
        books_dir=books_dir,
        memory_dir=memory_dir,
        memory_db_path=memory_dir / "personal_memory.db",
        book_db_path=memory_dir / "books.db",
        legacy_db_path=memory_dir / "memory.db",
        db_path=memory_dir / "personal_memory.db",
        chunk_size=80,
        chunk_overlap=10,
        vector_dim=512,
    )
    memory_db = MemoryDB(settings.memory_db_path)
    book_db = MemoryDB(settings.book_db_path)
    memory_db.init_schema()
    book_db.init_schema()
    retriever = HybridRetriever(settings, memory_db, book_db)
    return Runtime(settings=settings, memory_db=memory_db, book_db=book_db, retriever=retriever)


def install_runtime(backend, runtime):
    backend._book_runtime = lambda: (runtime.settings, runtime.memory_db, runtime.book_db, runtime.retriever)
    backend._close_book_runtime = lambda memory_db, book_db: None


def test_book_library_lists_chunk_only_sources(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    runtime = make_runtime(tmp_path)
    install_runtime(backend, runtime)
    source = runtime.settings.books_dir / "子平真诠.txt"
    source.write_text("格局 用神 喜忌", encoding="utf-8")
    runtime.book_db.upsert_chunk(str(source), "子平真诠", 0, "格局 用神 喜忌")
    runtime.book_db.commit()

    result = backend.list_book_library({})

    assert result["ok"] is True
    assert result["count"] == 1
    assert result["books"][0]["title"] == "子平真诠"
    assert result["books"][0]["chunk_count"] == 1
    runtime.memory_db.close()
    runtime.book_db.close()


def test_txt_upload_indexes_vectors_and_companion_reads(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    runtime = make_runtime(tmp_path)
    install_runtime(backend, runtime)

    upload = backend.upload_txt_book(
        {
            "filename": "伴读测试.txt",
            "content": "子平格局以月令为纲。用神需要结合旺衰寒暖。反复检索这句话用于测试召回。",
        }
    )

    assert upload["ok"] is True
    assert upload["book"]["chunk_count"] >= 1
    assert upload["vector_report"]["chunks"] >= 1
    listed = backend.list_book_library({})
    assert any(book["id"] == upload["book"]["id"] for book in listed["books"])

    companion = backend.companion_read_book(
        {
            "book_id": upload["book"]["id"],
            "query": "月令 用神 旺衰",
            "top_k": 3,
        }
    )

    assert companion["ok"] is True
    assert companion["count"] >= 1
    assert companion["passages"][0]["book_id"] == upload["book"]["id"]
    assert "月令" in companion["passages"][0]["content"]
    runtime.memory_db.close()
    runtime.book_db.close()


def test_book_companion_generates_five_perspective_report_from_indexed_book(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    runtime = make_runtime(tmp_path)
    install_runtime(backend, runtime)
    ctx = server.UserContext(
        user_id="001",
        subject_id="user:001",
        data_dir=tmp_path / "users" / "001",
        journal_path=tmp_path / "users" / "001" / "journal.json",
        notes_path=tmp_path / "users" / "001" / "notes.json",
    )

    upload = backend.upload_txt_book(
        {
            "filename": "陪读五视角.txt",
            "content": "道可道，非常道。执著于固定答案，反而错过当下的观照。尼采会追问价值如何被创造。",
        }
    )
    result = backend.companion_read_book(
        ctx,
        {
            "book_id": upload["book"]["id"],
            "query": "",
            "top_k": 3,
            "generate_report": True,
        },
    )

    assert result["ok"] is True
    assert result["count"] >= 1
    assert result["report_id"].startswith("book-companion-")
    assert "佛家" in result["report"]
    assert "维特根斯坦" in result["report"]
    assert "尼采" in result["report"]
    assert [item["label"] for item in result["perspectives"]] == ["佛家", "老子", "庄子", "维特根斯坦", "尼采"]
    report_dir = ctx.data_dir / "book-companion"
    assert report_dir.exists()
    assert any(path.suffix == ".md" for path in report_dir.iterdir())
    runtime.memory_db.close()
    runtime.book_db.close()


def test_txt_upload_accepts_base64_legacy_chinese_encoding(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    runtime = make_runtime(tmp_path)
    install_runtime(backend, runtime)

    content = "子平格局以月令为纲。用神需要结合旺衰寒暖。"
    upload = backend.upload_txt_book(
        {
            "filename": "legacy-gbk.txt",
            "content_base64": base64.b64encode(content.encode("gb18030")).decode("ascii"),
        }
    )

    assert upload["ok"] is True
    assert upload["book"]["chunk_count"] >= 1

    companion = backend.companion_read_book(
        {
            "book_id": upload["book"]["id"],
            "query": "月令 用神 旺衰",
            "top_k": 3,
        }
    )

    assert companion["ok"] is True
    assert companion["count"] >= 1
    assert "月令" in companion["passages"][0]["content"]
    runtime.memory_db.close()
    runtime.book_db.close()
