import importlib.util
import sys
from pathlib import Path

import pytest


SERVER_PATH = Path(__file__).resolve().parents[1] / "server.py"
PROJECT_ROOT = Path(__file__).resolve().parents[2] / "agent"


def load_server_module():
    spec = importlib.util.spec_from_file_location("mingli_server_deepread", SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_backend(server):
    backend = server.MingliBackend.__new__(server.MingliBackend)
    backend.project_root = PROJECT_ROOT
    backend.mock = True
    return backend


def make_context(server, tmp_path):
    return server.UserContext(
        user_id="003",
        subject_id="user:003",
        data_dir=tmp_path / "users" / "003",
        journal_path=tmp_path / "users" / "003" / "journal.json",
        notes_path=tmp_path / "users" / "003" / "notes.json",
    )


def test_deepread_mock_saves_report_inside_account_partition(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    ctx = make_context(server, tmp_path)

    result = backend.deepread(
        ctx,
        {
            "title": "了凡四训",
            "source_text": "立命之学，改过之法，积善之方。",
            "focus": "这本书对 WillFate 的人生决策提醒是什么？",
            "mode": "speed",
        },
    )

    assert result["ok"] is True
    assert result["request"]["mode"] == "speed"
    assert result["report_id"].startswith("deepread-")
    assert "五视角陪读 Mock Report" in result["report"]
    assert "佛家" in result["report"]
    assert "尼采" in result["report"]
    report_dir = ctx.data_dir / "deepread"
    assert report_dir.exists()
    assert any(path.name.endswith(".md") for path in report_dir.iterdir())
    assert all(str(path).startswith(str(report_dir)) for path in report_dir.iterdir())


def test_deepread_rejects_empty_request(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    ctx = make_context(server, tmp_path)

    with pytest.raises(server.ClientError) as exc_info:
        backend.deepread(ctx, {})

    assert exc_info.value.status == 400
