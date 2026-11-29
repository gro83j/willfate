from __future__ import annotations

import pytest

from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.orchestrator import DestinyStudioAgentSystem


def test_chat_prompt_requires_persona_pool_and_hidden_evidence_grounding() -> None:
    prompt = LLMAnswerer._build_prompt(
        "我最近工作怎么选？",
        [
            {
                "type": "book",
                "title": "滴天髓",
                "source": "books/ditiansui.md",
                "citation": "career-1",
                "snippet": "取象要看旺衰与流通。",
            }
        ],
        response_mode="chat",
        citation_policy={
            "mode": "silent",
            "reason": "natural_dialogue",
            "max_visible_refs": 0,
            "reference_count": 1,
            "book_reference_count": 1,
        },
    )

    assert "Citation policy:" in prompt
    assert "mode=silent" in prompt
    assert "Always use the Evidence section as private grounding" in prompt
    assert "Do not mention evidence, citations, book names" in prompt
    assert "Evidence is hidden grounding by default" in prompt
    assert "普通聊天人物池规则" in prompt
    assert "每次静默选择1个最贴近语境的镜头" in prompt
    assert "不要宣布人物池" in prompt


def test_chat_citation_policy_switches_between_natural_and_deep_modes() -> None:
    refs = [
        {"type": "book", "title": "A", "source": "books/a.md", "score": 0.8},
        {"type": "memory", "title": "profile", "source": "memory/user", "score": 0.9},
    ]

    casual = DestinyStudioAgentSystem._citation_policy(
        question="在吗",
        response_mode="chat",
        response_strength="daily",
        refs=refs,
        support_shape=DestinyStudioAgentSystem._chat_support_shape("在吗", "daily"),
    )
    substantive = DestinyStudioAgentSystem._citation_policy(
        question="我最近工作选择怎么看，给一点分析",
        response_mode="chat",
        response_strength="daily",
        refs=refs,
        support_shape=DestinyStudioAgentSystem._chat_support_shape("我最近工作选择怎么看，给一点分析", "daily"),
    )
    explicit = DestinyStudioAgentSystem._citation_policy(
        question="请给依据和出处",
        response_mode="chat",
        response_strength="daily",
        refs=refs,
        support_shape=DestinyStudioAgentSystem._chat_support_shape("请给依据和出处", "daily"),
    )
    suppressed = DestinyStudioAgentSystem._citation_policy(
        question="不要提证据，像聊天一样说",
        response_mode="chat",
        response_strength="daily",
        refs=refs,
        support_shape=DestinyStudioAgentSystem._chat_support_shape("不要提证据，像聊天一样说", "daily"),
    )
    deep = DestinyStudioAgentSystem._citation_policy(
        question="我最近工作选择怎么看，给深度交流",
        response_mode="chat",
        response_strength="deep",
        refs=refs,
        support_shape=DestinyStudioAgentSystem._chat_support_shape("我最近工作选择怎么看，给深度交流", "deep"),
    )

    assert casual["mode"] == "silent"
    assert casual["max_visible_refs"] == 0
    assert substantive["mode"] == "subtle"
    assert substantive["max_visible_refs"] == 1
    assert explicit["mode"] == "cite"
    assert explicit["max_visible_refs"] == 2
    assert suppressed["mode"] == "silent"
    assert suppressed["max_visible_refs"] == 0
    assert deep["mode"] == "cite"
    assert deep["max_visible_refs"] == 3
    assert deep["evidence_multiplier"] == 2.5
    assert deep["require_distinct_book_sources"] == 2


def test_deep_chat_references_are_diversified_by_book_source() -> None:
    refs = [
        {"type": "book", "title": "A 1", "source": "books/a.md", "score": 0.95},
        {"type": "book", "title": "A 2", "source": "books/a.md", "score": 0.94},
        {"type": "book", "title": "B", "source": "books/b.md", "score": 0.93},
        {"type": "book", "title": "C", "source": "books/c.md", "score": 0.92},
        {"type": "memory", "title": "profile", "source": "memory/profile", "score": 0.9},
    ]

    shaped = DestinyStudioAgentSystem._shape_chat_references(
        refs,
        question="这件事请深度交流",
        response_strength="deep",
        max_refs=4,
    )

    book_sources = [item["source"] for item in shaped if item["type"] == "book"]
    assert book_sources == ["books/a.md", "books/b.md", "books/c.md"]
    assert len(set(book_sources)) == 3
    assert shaped[-1]["type"] == "memory"


def test_current_user_question_marker_keeps_short_chat_lightweight() -> None:
    question = (
        "[Local private journal summaries]\n"
        "Very long journal context that should not decide chat intent.\n"
        "[Current user question]\n"
        "你好"
    )

    support = DestinyStudioAgentSystem._chat_support_shape(question, "daily")
    policy = DestinyStudioAgentSystem._citation_policy(
        question=question,
        response_mode="chat",
        response_strength="daily",
        refs=[],
        support_shape=support,
    )

    assert support["min_book_hits"] == 0
    assert support["effective_top_k"] == 3
    assert policy["mode"] == "silent"


def test_chat_calls_configured_provider_for_simple_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DESTINY_LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    answerer = LLMAnswerer()
    captured: dict[str, str] = {}

    def fake_openai_call(**kwargs):  # type: ignore[no-untyped-def]
        captured["question"] = str(kwargs.get("question") or "")
        return "model-ok"

    monkeypatch.setattr(answerer, "_call_openai", fake_openai_call)

    text, meta = answerer.generate("你好", [], response_mode="chat")

    assert text == "model-ok"
    assert captured["question"] == "你好"
    assert meta["used"] == "openai"
    assert meta["provider"] == "openai"
