from __future__ import annotations

from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from graph.adapters.book_vector_client import PassageEvidence
from graph.adapters.graph_memory_writer import GraphMemoryWriter, GraphRouteBundle
from graph.adapters.subject_router import SubjectRoute


class FakeNeo4jClient:
    def __init__(self) -> None:
        self.reads: list[dict] = []
        self.writes: list[dict] = []

    def close(self) -> None:
        pass

    def health(self):
        class Health:
            def to_dict(self) -> dict:
                return {"available": True}

        return Health()

    def run_read(self, cypher: str, parameters: dict | None = None) -> dict:
        self.reads.append({"cypher": cypher, "parameters": parameters or {}})
        if "HAS_BIRTH_PROFILE" in cypher:
            return {
                "ok": True,
                "records": [
                    {
                        "subject_id": parameters.get("subject_id"),
                        "display_name": "Test",
                        "birth_profiles": [
                            {
                                "birth_profile_id": "birth-shared",
                                "status": "active",
                                "birth_date": "1996-05-18",
                                "birth_time": "08:30",
                            }
                        ],
                    }
                ],
            }
        if "MATCH (p:Person {subject_id: $subject_id})" in cypher:
            return {"ok": True, "records": [{"subject_id": parameters.get("subject_id"), "display_name": "Test"}]}
        return {"ok": True, "records": [{}]}

    def run_write(self, cypher: str, parameters: dict | None = None) -> dict:
        self.writes.append({"cypher": cypher, "parameters": parameters or {}})
        return {"ok": True, "records": [{"summary_id": (parameters or {}).get("summary_id", "")}], "counters": {}}


def _route(subject_id: str) -> GraphRouteBundle:
    subject = SubjectRoute(
        subject_id=subject_id,
        display_name=subject_id,
        is_test=False,
        test_run_id="",
        source_prefix="local_session",
        requester_subject_id=subject_id,
        reason="test",
        confidence=1.0,
    )
    return GraphRouteBundle(subject=subject.to_dict(), mode={}, feedback={}, vector={})


def test_interaction_memory_ids_and_merge_keys_are_subject_scoped() -> None:
    fake = FakeNeo4jClient()
    writer = GraphMemoryWriter(fake)

    first = writer.write_interaction(
        question="same text 1996-05-18 08:30 男",
        reply="same reply",
        response_mode="chat",
        references=[],
        llm_meta={"used": "unit-test", "provider": "unit-test"},
        contract={},
        route_bundle=_route("user:001"),
    )
    second = writer.write_interaction(
        question="same text 1996-05-18 08:30 男",
        reply="same reply",
        response_mode="chat",
        references=[],
        llm_meta={"used": "unit-test", "provider": "unit-test"},
        contract={},
        route_bundle=_route("user:002"),
    )

    assert first["claim_id"] != second["claim_id"]
    assert first["session_id"] != second["session_id"]
    write_cypher = "\n".join(item["cypher"] for item in fake.writes)
    for token in (
        "MERGE (s:Session {session_id: $session_id, subject_id: $subject_id})",
        "MERGE (c:Claim {claim_id: $claim_id, subject_id: $subject_id})",
        "MERGE (b:BirthProfile {birth_profile_id: $birth_profile_id, subject_id: $subject_id})",
    ):
        assert token in write_cypher
    birth_ids = [item["parameters"].get("birth_profile_id") for item in fake.writes if "birth_profile_id" in item["parameters"]]
    assert len(set(birth_ids)) == 2


def test_summary_refresh_links_only_same_subject_sources() -> None:
    fake = FakeNeo4jClient()
    writer = GraphMemoryWriter(fake)
    writer.refresh_memory_summaries(subject_id="user:002", dry_run=False)

    summary_writes = [item for item in fake.writes if "MERGE (m:MemorySummary" in item["cypher"]]
    assert summary_writes
    cypher = summary_writes[0]["cypher"]
    for token in (
        "MERGE (m:MemorySummary {summary_id: $summary_id, subject_id: $subject_id})",
        "OPTIONAL MATCH (b:BirthProfile {subject_id: $subject_id})",
        "OPTIONAL MATCH (f:Feedback {subject_id: $subject_id})",
        "OPTIONAL MATCH (c:Claim {subject_id: $subject_id})",
        "OPTIONAL MATCH (e:EmotionalState {subject_id: $subject_id})",
        "OPTIONAL MATCH (r:ReadingPreference {subject_id: $subject_id})",
        "OPTIONAL MATCH (g:LearningGoal {subject_id: $subject_id})",
        "OPTIONAL MATCH (s:ResponseStyle {subject_id: $subject_id})",
        "OPTIONAL MATCH (mo:ModeOrderPreference {subject_id: $subject_id})",
    ):
        assert token in cypher


def test_evidence_write_requires_claim_subject_match() -> None:
    fake = FakeNeo4jClient()
    writer = GraphMemoryWriter(fake)
    item = PassageEvidence(
        book={"book_id": "book-1", "title": "Book", "author": "", "source_path": "", "relative_path": ""},
        passage={
            "passage_id": "passage-1",
            "text": "evidence",
            "chunk_id": "chunk-1",
            "chunk_index": 1,
            "chunk_hash": "hash",
            "page": "",
            "chapter": "",
            "file_ext": ".txt",
            "source_path": "",
            "relative_path": "",
        },
        evidence={"evidence_id": "evidence-1", "score": 0.9, "source_type": "book", "status": "active"},
    )

    writer.write_evidence("claim-1", [item], subject_id="user:002")

    assert fake.writes
    assert "MATCH (c:Claim {claim_id: $claim_id, subject_id: $subject_id})" in fake.writes[0]["cypher"]
    assert fake.writes[0]["parameters"]["subject_id"] == "user:002"
