from __future__ import annotations

from pathlib import Path


def test_memory_vector_coverage_by_kind_uses_policy(tmp_path: Path):
    from fortune_agents.memory_db import MemoryDB

    db = MemoryDB(tmp_path / "memory.db")
    db.init_schema()
    manual_id = db.add_memory("manual", "user prefers concise readings", source="test")
    db.add_memory("session_user", "temporary transcript", source="test")
    db.add_memory("event_summary", "summary that may be indexed selectively", source="test")
    db.replace_memory_vectors([(manual_id, "{}", 1.0)])

    coverage = db.memory_vector_coverage_by_kind()
    by_kind = {item["kind"]: item for item in coverage["by_kind"]}

    assert coverage["total"] == 3
    assert coverage["vectors"] == 1
    assert by_kind["manual"]["policy"] == "must"
    assert by_kind["manual"]["missing_vectors"] == 0
    assert by_kind["session_user"]["policy"] == "never"
    assert by_kind["session_user"]["missing_vectors"] == 0
    assert by_kind["event_summary"]["policy"] == "optional"
    assert by_kind["event_summary"]["missing_vectors"] == 1
    assert coverage["policy_summary"]["never"]["total"] == 1
    db.close()


def test_subject_policy_defaults_to_third_party_guarded():
    from graph.adapters.subject_router import DEFAULT_ROUTING_POLICY, load_subject_routing_policy

    policy = load_subject_routing_policy()

    assert DEFAULT_ROUTING_POLICY["mode"] == "third_party_guarded"
    assert policy["mode"] == "third_party_guarded"
    assert policy["test_subjects_enabled"] is False


def test_graph_impact_exposes_fail_open_degradation():
    from fortune_agents.orchestrator import DestinyStudioAgentSystem

    impact = DestinyStudioAgentSystem._graph_impact_from_health(
        {
            "available": False,
            "enabled": True,
            "fail_open": True,
            "uri": "bolt://localhost:7687",
            "reason": "connection refused",
        }
    )

    assert impact["status"] == "degraded_fail_open"
    assert impact["formal_graph_reading_ready"] is False
    assert "fail_open" in impact["warning"]
    assert "Claim/Evidence/Feedback" in impact["impact"]
