from __future__ import annotations

from fortune_agents.interpretation_contract import InterpretationContract
from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.retriever import SearchResult
from graph.adapters.book_vector_client import BookVectorClient


def _refs():
    return [
        {
            "type": "book",
            "title": "命理书甲",
            "citation": "命理书甲·事业章",
            "chunk_index": 7,
            "snippet": "官星得用时，需同时观察格局与岁运条件。",
            "source": "private/path/book-a.txt",
        },
        {
            "type": "memory",
            "title": "个人记忆",
            "chunk_index": 1,
            "snippet": "private memory",
        },
        {
            "type": "book",
            "title": "空片段",
            "citation": "不应使用",
            "chunk_index": 8,
            "snippet": "   ",
        },
    ]


def test_continuous_formal_evidence_uses_only_backend_candidate_ids_and_maps_claim() -> None:
    refs = InterpretationContract.assign_book_candidate_ids(_refs())

    assert refs[0]["evidence_id"] == "B1"
    assert "evidence_id" not in refs[1]
    assert "evidence_id" not in refs[2]

    validated = InterpretationContract.validate_book_evidence(
        "事业判断需要同时看格局与岁运，不能只凭一个信号。\n"
        'EVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"事业判断需要同时看格局与岁运，不能只凭一个信号。"}]}',
        "reading",
        refs,
        question="正式解盘",
    )

    assert validated["required"] is True
    assert validated["passed"] is True
    assert validated["candidate_ids"] == ["B1"]
    assert validated["used_evidence_ids"] == ["B1"]
    assert validated["claim_mappings"][0]["evidence_id"] == "B1"
    assert "事业判断" in validated["claim_mappings"][0]["claim"]
    assert validated["passages"][0]["title"] == "命理书甲"
    assert "source" not in validated["passages"][0]


def test_continuous_formal_evidence_fails_closed_for_zero_or_fabricated_ids() -> None:
    empty = InterpretationContract.validate_book_evidence(
        "无证据正式结论",
        "reading",
        InterpretationContract.assign_book_candidate_ids([]),
    )
    fabricated = InterpretationContract.validate_book_evidence(
        "看似有引用但并非候选。[B99]",
        "reading",
        InterpretationContract.assign_book_candidate_ids(_refs()),
    )
    fact_only = InterpretationContract.validate_book_evidence(
        "排盘字段事实",
        "reading",
        [],
        fact_only=True,
    )

    assert empty["passed"] is False
    assert empty["status"] == "formal_evidence_unavailable"
    assert fabricated["passed"] is False
    assert fabricated["fabricated_ids"] == ["B99"]
    assert fact_only["required"] is False
    assert fact_only["passed"] is True


def test_continuous_reading_prompt_requires_one_exact_backend_evidence_id() -> None:
    refs = InterpretationContract.assign_book_candidate_ids(_refs())

    prompt = LLMAnswerer._build_prompt(
        "请正式解盘事业",
        refs,
        response_mode="reading",
        citation_policy={"mode": "cite", "book_reference_count": 1},
    )

    assert "[B1]" in prompt
    assert "至少一个" in prompt
    assert "usage 映射只能包含后端给出的 B 编号" in prompt


def test_continuous_evidence_adapter_reuses_backend_id_without_content_hash() -> None:
    reference = InterpretationContract.assign_book_candidate_ids(_refs())[0]

    evidence = BookVectorClient.refs_to_evidence([reference])[0].to_dict()

    assert evidence["passage"]["passage_id"] == "B1"
    assert evidence["passage"].get("chunk_hash", "") == ""


class _FakeRetriever:
    def __init__(self, hits: list[SearchResult]) -> None:
        self.hits = hits
        self.top_k_calls: list[int] = []

    def hybrid_search(self, query: str, *, top_k: int, min_book_hits: int) -> list[SearchResult]:
        self.top_k_calls.append(top_k)
        return self.hits[:top_k]

    def search_formal_books(self, query: str, *, top_k: int) -> list[SearchResult]:
        # Deliberately bad adapter results exercise the final exclusion guard.
        return self.hits

    def search_personal_memories(self, query: str, *, top_k: int) -> list[SearchResult]:
        return []

    def retrieval_debug(self) -> dict:
        return {}


class _FakeBookVectorClient:
    def __init__(self, items: list[dict]) -> None:
        self.items = items
        self.top_k_calls: list[int] = []

    def search(self, query: str, *, top_k: int, formal_reading: bool = False) -> list[dict]:
        self.top_k_calls.append(top_k)
        return self.items if formal_reading else self.items[:top_k]

    def retrieval_debug(self) -> dict:
        return {}


def _search_result(title: str, source: str, score: float) -> SearchResult:
    return SearchResult(
        item_type="book",
        item_id=1,
        source=source,
        title=title,
        content=f"{title}的有效 passage",
        score=score,
        vector_score=score,
        lexical_score=0.0,
        chunk_index=1,
        citation=title,
    )


def _book_vector_item(title: str, source: str, score: float) -> dict:
    return {
        "book": {"title": title, "source_path": source},
        "passage": {"chunk_index": 1, "text": f"{title}的有效 passage"},
        "evidence": {"score": score, "citation": title},
    }


def test_formal_primary_guard_excludes_bad_adapter_candidate_before_b1() -> None:
    system = object.__new__(DestinyStudioAgentSystem)
    system.retriever = _FakeRetriever(
        [
            _search_result(
                "Deng-Xiaoping-and-the-Transformation-of-China-_Vogel_-Ezra-F_-_Z-Library_",
                "books/politics.epub",
                0.99,
            ),
            _search_result("滴天髓", "books/ditiansui.txt", 0.90),
        ]
    )

    refs = system._retrieve_references_for_request(
        "事业应期",
        effective_top_k=1,
        min_book_hits=1,
        isolated_account=False,
        formal_reading=True,
    )
    assigned = InterpretationContract.assign_book_candidate_ids(refs)

    assert [ref["title"] for ref in assigned] == ["滴天髓"]
    assert assigned[0]["evidence_id"] == "B1"


def test_formal_isolated_retrieval_filters_deng_source_and_promotes_valid_book() -> None:
    system = object.__new__(DestinyStudioAgentSystem)
    system.book_vector_client = _FakeBookVectorClient(
        [
            _book_vector_item("Personal biography", "shared/deng xiaoping/politics.epub", 0.99),
            _book_vector_item("子平真诠", "shared/zipingzhenquan.txt", 0.88),
        ]
    )

    refs = system._retrieve_references_for_request(
        "格局用神",
        effective_top_k=1,
        min_book_hits=1,
        isolated_account=True,
        formal_reading=True,
    )
    assigned = InterpretationContract.assign_book_candidate_ids(refs)

    assert [ref["title"] for ref in assigned] == ["子平真诠"]
    assert assigned[0]["evidence_id"] == "B1"


def test_formal_retrieval_fails_closed_when_deng_is_the_only_book() -> None:
    system = object.__new__(DestinyStudioAgentSystem)
    system.retriever = _FakeRetriever(
        [_search_result("邓小平时代", "books/personal-reading.txt", 0.99)]
    )

    refs = system._retrieve_references_for_request(
        "正式解盘",
        effective_top_k=1,
        min_book_hits=1,
        isolated_account=False,
        formal_reading=True,
    )
    evidence = InterpretationContract.validate_book_evidence(
        "",
        "reading",
        InterpretationContract.assign_book_candidate_ids(refs),
    )

    assert refs == []
    assert evidence["candidate_ids"] == []
    assert evidence["status"] == "formal_evidence_unavailable"


def test_non_formal_retrieval_can_keep_personal_deng_reading() -> None:
    system = object.__new__(DestinyStudioAgentSystem)
    system.retriever = _FakeRetriever(
        [_search_result("Deng-Xiaoping biography", "books/personal-reading.txt", 0.99)]
    )

    refs = system._retrieve_references_for_request(
        "聊聊最近读的书",
        effective_top_k=1,
        min_book_hits=0,
        isolated_account=False,
        formal_reading=False,
    )

    assert [ref["title"] for ref in refs] == ["Deng-Xiaoping biography"]
    assert system.retriever.top_k_calls == [1]
