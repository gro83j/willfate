import importlib.util
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest


SERVER_PATH = Path(__file__).resolve().parents[1] / "server.py"


def load_server_module():
    spec = importlib.util.spec_from_file_location("mingli_server_user_notes", SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_backend(server):
    backend = server.MingliBackend.__new__(server.MingliBackend)
    backend.mock = True
    backend._notes_lock = threading.Lock()
    backend._book_library_lock = threading.Lock()
    backend._deletion_queue_lock = threading.Lock()
    backend._graph_memory_cache_lock = threading.Lock()
    backend._graph_memory_cache = {}
    return backend


def make_context(server, tmp_path):
    return server.UserContext(
        user_id="test-user",
        subject_id="user:test-user",
        data_dir=tmp_path,
        journal_path=tmp_path / "journal.json",
        notes_path=tmp_path / "notes.json",
    )


def test_public_graph_datetime_converts_aware_values_to_local_time():
    server = load_server_module()
    moment = datetime(2026, 6, 6, 6, 21, 49, tzinfo=timezone.utc)
    expected = moment.astimezone().strftime("%Y-%m-%d %H:%M:%S")

    assert server.MingliBackend._public_graph_datetime("2026-06-06T06:21:49+00:00") == expected
    assert server.MingliBackend._public_graph_datetime(moment) == expected


def test_create_and_list_note_persists_private_content(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    ctx = make_context(server, tmp_path)

    created = backend.create_note(
        ctx,
        {
            "title": "Saved reply",
            "content": "This is a useful assistant reply.",
            "source_type": "assistant_reply",
            "source_id": "session-1",
            "source_message_id": "message-1",
            "tags": ["AI reply"],
        },
    )

    item = created["item"]
    assert item["content"] == "This is a useful assistant reply."
    assert item["privacy"] == "private"
    assert item["ai_context_allowed"] is True
    assert item["source_type"] == "assistant_reply"
    assert ctx.notes_path.exists()

    listed = backend.list_notes(ctx)
    assert [note["id"] for note in listed["items"]] == [item["id"]]


def test_update_note_appends_annotation(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    ctx = make_context(server, tmp_path)
    note = backend.create_note(ctx, {"content": "Alpha beta gamma"})["item"]

    updated = backend.update_note(
        ctx,
        note["id"],
        {
            "annotation": {
                "type": "comment",
                "quote": "beta",
                "start": 6,
                "end": 10,
                "note": "Important middle term",
            }
        },
    )["item"]

    assert len(updated["annotations"]) == 1
    assert updated["annotations"][0]["quote"] == "beta"
    assert updated["annotations"][0]["note"] == "Important middle term"


def test_update_note_content_preserves_supplied_annotations(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    ctx = make_context(server, tmp_path)
    note = backend.create_note(
        ctx,
        {
            "content": "Alpha beta gamma",
            "annotations": [
                {
                    "type": "comment",
                    "quote": "beta",
                    "start": 6,
                    "end": 10,
                    "note": "Original annotation",
                }
            ],
        },
    )["item"]

    updated = backend.update_note(
        ctx,
        note["id"],
        {
            "title": "Updated note",
            "content": "Alpha beta gamma delta",
            "annotations": note["annotations"],
        },
    )["item"]

    assert updated["title"] == "Updated note"
    assert updated["content"] == "Alpha beta gamma delta"
    assert len(updated["annotations"]) == 1
    assert updated["annotations"][0]["note"] == "Original annotation"


def test_delete_note_removes_item(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    ctx = make_context(server, tmp_path)
    note = backend.create_note(ctx, {"content": "Delete this saved reply"})["item"]

    result = backend.delete_note(ctx, note["id"])

    assert result["ok"] is True
    assert result["deleted"] is True
    assert backend.list_notes(ctx)["items"] == []


def test_delete_user_record_returns_immediate_delete(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    ctx = make_context(server, tmp_path)

    result = backend.delete_user_record(ctx, "record-123")

    assert result["ok"] is True
    assert result["deleted"] is True
    assert result["pending_delete"] is False
    assert result["deletion_status"] == "deleted"
    assert result["queued"] is False
    assert not (tmp_path / "deletion-queue.json").exists()


def test_delete_user_record_requires_confirmation_for_linked_note(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    ctx = make_context(server, tmp_path)
    note = backend.create_note(
        ctx,
        {
            "content": "Saved assistant reply",
            "source_type": "assistant_reply",
            "source_id": "record-123",
            "source_message_id": "record-123:assistant",
        },
    )["item"]

    with pytest.raises(server.ClientError) as exc_info:
        backend.delete_user_record(ctx, "record-123")

    assert exc_info.value.status == 409
    assert exc_info.value.payload["linked_note_count"] == 1

    result = backend.delete_user_record(ctx, "record-123", delete_linked_notes=True)

    assert result["ok"] is True
    assert result["deleted"] is True
    assert result["deleted_note_ids"] == [note["id"]]
    assert backend.list_notes(ctx)["items"] == []


def test_session_record_payload_keeps_long_assistant_reply():
    server = load_server_module()
    long_reply = "完整回复段落" * 1300

    payload = server.MingliBackend._session_record_payload(
        {
            "id": "session-long-reply",
            "labels": ["Session"],
            "properties": {
                "question": "请完整回答",
                "reply": long_reply,
                "created_at": "2026-06-06T08:00:00+00:00",
                "updated_at": "2026-06-06T08:01:00+00:00",
            },
        }
    )

    assistant_message = next(message for message in payload["messages"] if message["role"] == "assistant")
    assert assistant_message["content"] == long_reply
    assert not assistant_message["content"].endswith("...")


def test_feedback_record_payload_strips_current_question_and_links_claim():
    server = load_server_module()

    payload = server.MingliBackend._feedback_record_payload(
        {
            "id": "feedback-1",
            "labels": ["Feedback"],
            "properties": {
                "text": "Earlier context\n[Current user question] What should I review?",
                "created_at": "2026-06-06T08:00:00+00:00",
                "updated_at": "2026-06-06T08:01:00+00:00",
            },
            "claim": {
                "id": "claim-1",
                "labels": ["Claim"],
                "properties": {
                    "text": "Review the saved assistant answer.",
                    "claim_type": "temporary_session_summary",
                    "memory_scope": "session",
                },
            },
        }
    )

    assert payload["source_graph_label"] == "Feedback"
    assert payload["linked_claim_id"] == "claim-1"
    assert payload["messages"][0]["role"] == "user"
    assert payload["messages"][0]["content"] == "What should I review?"
    assert payload["messages"][1]["role"] == "assistant"
    assert payload["messages"][1]["content"] == "Review the saved assistant answer."


def test_delete_user_record_supports_feedback_records(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    backend.mock = False
    ctx = make_context(server, tmp_path)

    class FakeClient:
        def __init__(self):
            self.reads = []
            self.writes = []
            self.closed = False

        def run_read(self, query, params):
            self.reads.append((query, params))
            return {"ok": True, "records": [{"record_type": "Feedback"}]}

        def run_write(self, query, params):
            self.writes.append((query, params))
            return {"ok": True, "counters": {"nodes_deleted": 2}}

        def close(self):
            self.closed = True

    client = FakeClient()
    backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
    backend._new_neo4j_client = lambda: client

    result = backend.delete_user_record(ctx, "feedback-1")

    assert result["ok"] is True
    assert result["deleted"] is True
    assert result["deletion_status"] == "deleted"
    assert result["deleted_related"] == 1
    assert client.closed is True
    assert "record:Feedback" in client.reads[0][0]
    assert "MATCH (feedback:Feedback)" in client.writes[0][0]
    assert "temporary_session_summary" in client.writes[0][0]
    assert "time_claim.created_at = feedback.created_at" in client.writes[0][0]


def test_user_records_uses_same_timestamp_claim_for_feedback_reply(tmp_path):
    server = load_server_module()
    backend = make_backend(server)
    backend.mock = False
    ctx = make_context(server, tmp_path)

    class FakeClient:
        def __init__(self):
            self.reads = []
            self.closed = False

        def run_read(self, query, params):
            self.reads.append((query, params))
            return {
                "ok": True,
                "records": [
                    {
                        "nodes": [
                            {
                                "id": "feedback-1",
                                "labels": ["Feedback"],
                                "properties": {
                                    "subject_id": "user:test-user",
                                    "text": "[Current user question] Save this for later.",
                                    "created_at": "2026-06-06T08:00:00+00:00",
                                },
                                "claim": {
                                    "id": "claim-1",
                                    "labels": ["Claim"],
                                    "properties": {
                                        "subject_id": "user:test-user",
                                        "text": "This is the assistant reply.",
                                        "claim_type": "temporary_session_summary",
                                        "memory_scope": "session",
                                        "created_at": "2026-06-06T08:00:00+00:00",
                                    },
                                },
                            }
                        ]
                    }
                ],
            }

        def close(self):
            self.closed = True

    client = FakeClient()
    backend.neo4j_status = lambda: {"connected": True, "state": "connected"}
    backend._new_neo4j_client = lambda: client

    result = backend.user_records(ctx, {"limit": ["5"]})

    assert result["ok"] is True
    assert client.closed is True
    assert "time_claim.created_at = node.created_at" in client.reads[0][0]
    messages = result["items"][0]["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Save this for later."
    assert messages[1]["content"] == "This is the assistant reply."
