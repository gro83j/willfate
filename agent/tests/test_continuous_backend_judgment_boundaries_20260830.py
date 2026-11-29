from __future__ import annotations

from fortune_agents.interpretation_contract import InterpretationContract
from fortune_agents.orchestrator import DestinyStudioAgentSystem


def test_continuous_judgment_boundary_is_conditional() -> None:
    boundary = InterpretationContract.build_judgment_boundary(
        response_mode="reading",
        book_evidence={"required": True, "passed": True, "status": "used"},
        verification={"status": "verified"},
    )

    assert boundary is None


def test_continuous_judgment_boundary_distinguishes_advisory_blocking_and_safety() -> None:
    blocked = InterpretationContract.build_judgment_boundary(
        response_mode="reading",
        book_evidence={
            "required": True,
            "passed": False,
            "status": "formal_evidence_unavailable",
        },
        verification={"status": "unverified"},
    )
    safety = InterpretationContract.build_judgment_boundary(
        response_mode="chat",
        book_evidence={"required": False, "passed": True},
        verification=None,
        safety_codes=("medical_boundary",),
    )

    assert blocked["material_count"] == 2
    assert [item["severity"] for item in blocked["items"]] == ["blocking", "advisory"]
    assert blocked["confidence"] == "blocked"
    assert safety["material_count"] == 1
    assert safety["items"][0]["severity"] == "safety"
    assert safety["items"][0]["kind"] == "medical_boundary"


def test_continuous_fail_closed_response_carries_blocking_boundary_without_persistence() -> None:
    response = DestinyStudioAgentSystem._formal_evidence_failure_response(
        question="请正式解盘",
        used_query="query",
        ocr=None,
        chart=None,
        verification=None,
        divination=None,
        llm={"used": "not-called", "provider": "local"},
        book_evidence={
            "required": True,
            "passed": False,
            "status": "formal_evidence_unavailable",
            "candidate_ids": [],
            "used_evidence_ids": [],
            "fabricated_ids": [],
            "claim_mappings": [],
            "passages": [],
        },
        support={"response_mode": "reading"},
    )

    assert response.graph is None
    assert response.references == []
    assert response.book_evidence["passed"] is False
    assert response.judgment_boundary["items"][0]["severity"] == "blocking"
