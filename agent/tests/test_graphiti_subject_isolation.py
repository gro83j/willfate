from __future__ import annotations

import json
from pathlib import Path


def test_graphiti_fallback_filters_legacy_and_subject_events(tmp_path: Path):
    from fortune_agents.graphiti_adapter import GraphitiTemporalAdapter

    adapter = GraphitiTemporalAdapter(tmp_path / "memory")
    adapter.log_event(event_type="ask", question="legacy primary context")
    adapter.log_event(event_type="ask", question="primary subject context", subject_id="user:primary")
    adapter.log_event(event_type="ask", question="secondary subject context", subject_id="user:002")

    lines = adapter.local_log_path.read_text(encoding="utf-8").splitlines()
    payloads = [json.loads(line) for line in lines]

    assert "subject_id" not in payloads[0]
    assert payloads[1]["subject_id"] == "user:primary"
    assert payloads[2]["subject_id"] == "user:002"

    primary_context = adapter.recent_context(subject_id="user:primary", limit=10)
    assert "legacy primary context" in primary_context
    assert "primary subject context" in primary_context
    assert "secondary subject context" not in primary_context

    secondary_context = adapter.recent_context(subject_id="user:002", limit=10)
    assert secondary_context == ["secondary subject context"]

    empty_subject_context = adapter.recent_context(subject_id="", limit=10)
    assert "legacy primary context" in empty_subject_context
    assert "secondary subject context" not in empty_subject_context


def test_graphiti_local_log_preserves_breakthrough_metadata(tmp_path: Path):
    from fortune_agents.graphiti_adapter import GraphitiTemporalAdapter

    adapter = GraphitiTemporalAdapter(tmp_path / "memory")
    adapter.log_event(
        event_type="ask",
        question="blindspot question",
        subject_id="user:primary",
        metadata={"breakthrough_mode": "blindspot"},
    )

    [line] = adapter.local_log_path.read_text(encoding="utf-8").splitlines()
    payload = json.loads(line)

    assert payload["subject_id"] == "user:primary"
    assert payload["metadata"]["breakthrough_mode"] == "blindspot"
