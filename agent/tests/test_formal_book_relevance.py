from types import SimpleNamespace

import pytest

from fortune_agents.config import Settings
from fortune_agents.memory_db import MemoryDB
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.retriever import HybridRetriever
from fortune_agents.interpretation_contract import InterpretationContract
from graph.adapters.book_vector_client import BookVectorClient


def wrapped(question):
    return (
        '[Local private journal summaries]\n'
        "Use these summaries only to understand the user's recent state. "
        'Do not quote journals verbatim; summarize only when directly relevant.\n'
        '- Date: 2026-06-09; summary: 最近在读亲密关系和邓小平时代\n'
        '[Current user question]\n' + question
        + '\n确定性八字排盘事实:\n官星 用神 格局\n起局快照事实:\n事业 财帛 桃花'
    )


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    monkeypatch.setenv('DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN', 'false')
    monkeypatch.setenv('DESTINY_ENABLE_SLOW_LIKE_FALLBACK', 'false')
    settings = Settings(
        base_dir=tmp_path, books_dir=tmp_path / 'books', memory_dir=tmp_path,
        memory_db_path=tmp_path / 'personal.db', book_db_path=tmp_path / 'books.db',
        legacy_db_path=tmp_path / 'legacy.db', db_path=tmp_path / 'personal.db',
    )
    memory = MemoryDB(settings.memory_db_path)
    books = MemoryDB(settings.book_db_path)
    memory.init_schema()
    books.init_schema()
    # Both short queries and a relevant sentence deep inside a chunk must work.
    rows = [
        ('亲密关系（十周年纪念版）', 'Use these summaries only to understand the user. 桃花 事业 感情。' * 30),
        ('亲密关系总结归纳', '桃花 姻缘 婚姻 夫妻。' * 30),
        ('Deng-Xiaoping-and-the-Transformation-of-China', 'Use these summaries only to understand the user. 事业 升职。' * 30),
        ('紫微斗数论姻缘', '桃花机会应参照夫妻宫、红鸾、天喜及流年，桃花不等于正式婚姻。'),
        ('千里命稿', '作者自序与卷目。' * 100 + '\n官禄事业：升职要察官星、印绶和大运是否相助，求职不可只凭桃花。'),
        ('三命通会', '财运应参财星、食伤生财与财库，收入和破财分别判断。'),
        ('奇门法窍', '求职看开门、值符的宫位关系，生门偏于求财。'),
        ('紫微斗数全书', '疾厄宫辨体质，父母宫看六亲。'),
    ]
    for number, (title, content) in enumerate(rows):
        # A generic ancestor named 命理 must not promote personal books.
        source = str(tmp_path / '命理书库' / (title + '.txt'))
        books.upsert_chunk(source, title, 0, content)
        books.upsert_source_document(
            doc_uid=str(number), source_path=source, title=title,
            extension='.txt', status='indexed', chunk_count=1,
        )
    books.commit()
    memory.add_memory('manual', '其他账号的私密资料', source='other-user')
    memory.commit()
    system = object.__new__(DestinyStudioAgentSystem)
    system.retriever = HybridRetriever(settings, memory, books)
    client = BookVectorClient()
    client.config = {'enabled': True, 'provider': 'sqlite_tfidf', 'collection': 'selected_book_vectors'}
    monkeypatch.setattr('graph.adapters.book_vector_client.load_settings', lambda: settings)
    system.book_vector_client = client
    yield SimpleNamespace(system=system, books=books, settings=settings)
    books.close()
    memory.close()


def retrieve(corpus, question, *, isolated=False, limit=3):
    return corpus.system._retrieve_references_for_request(
        wrapped(question), effective_top_k=limit, min_book_hits=1,
        isolated_account=isolated, formal_reading=True,
    )


@pytest.mark.parametrize('isolated', [False, True])
def test_current_topic_selects_matching_destiny_passages_for_both_accounts(corpus, isolated):
    marriage = retrieve(corpus, '桃花', isolated=isolated, limit=1)
    career = retrieve(corpus, '事业升职', isolated=isolated, limit=1)
    wealth = retrieve(corpus, '财运收入', isolated=isolated, limit=1)
    assert [r['title'] for r in marriage] == ['紫微斗数论姻缘']
    assert [r['title'] for r in career] == ['千里命稿']
    assert [r['title'] for r in wealth] == ['三命通会']
    assert '升职' in career[0]['snippet']  # not the first 220 unrelated characters
    for refs in (marriage, career, wealth):
        assert all(r['type'] == 'book' for r in refs)
        assert '其他账号' not in str(refs)
    assert retrieve(corpus, '桃花', isolated=isolated, limit=1) == marriage


def test_topic_query_ignores_journals_and_appended_full_charts():
    query = DestinyStudioAgentSystem._reading_retrieval_query(wrapped('明年升职机会'))
    assert '明年升职机会' in query
    assert 'summaries' not in query
    assert '亲密关系' not in query
    assert '桃花' not in query
    assert '穷通宝鉴' not in query  # no fixed set of title boosts


def test_formal_book_filter_excludes_personal_works_in_mingli_parent():
    for title in ('亲密关系', '親密關係十周年版', 'Intimate Relationships (Rowland Miller)', '邓小平时代'):
        assert DestinyStudioAgentSystem._excluded_formal_book_reference({
            'type': 'book', 'title': title, 'source': f'X:/sandbox_books/{title}.epub',
        })


def test_only_irrelevant_or_nondivination_books_do_not_satisfy_required_evidence(corpus):
    refs = retrieve(corpus, '彩票号码七位预测', limit=2)
    assert not [r for r in refs if r['type'] == 'book']
    refs = InterpretationContract.assign_book_candidate_ids(refs)
    assert not InterpretationContract.validate_book_evidence('', 'reading', refs)['passed']


def test_excluded_book_cannot_pass_final_gate_even_if_mapping_is_valid():
    refs = InterpretationContract.assign_book_candidate_ids([{
        'type': 'book', 'title': '亲密关系', 'source': 'books/psychology.epub',
        'chunk_index': 0, 'snippet': '桃花机会与亲密吸引的关系。',
    }])
    reply = '桃花机会需要观察。\nEVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"桃花机会需要观察。"}]}'
    result = InterpretationContract.validate_book_evidence(reply, 'reading', refs)
    assert result['passed'] is False
    assert result['candidate_ids'] == []


def test_book_companion_keeps_personal_book(corpus):
    rows = corpus.books.search_chunk_like(['亲密关系'], limit=10)
    assert any('亲密关系' in r['title'] for r in rows)
    # Removal is a formal-evidence policy, not destructive source/index deletion.
    assert corpus.books.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 8


def test_explicit_system_uses_that_system_and_not_an_unrelated_chart(corpus):
    refs = retrieve(corpus, '用奇门看求职', limit=3)
    assert refs
    assert all(r['title'] == '奇门法窍' for r in refs if r['type'] == 'book')


def test_multiple_topics_are_represented_without_requiring_different_books(corpus):
    source = 'books/紫微斗数综合论.txt'
    corpus.books.upsert_source_document(
        doc_uid='combined', source_path=source, title='紫微斗数综合论',
        extension='.txt', status='indexed', chunk_count=2,
    )
    corpus.books.upsert_chunk(source, '紫微斗数综合论', 0, '升职事业先参官禄、官星、印绶、升迁和仕途条件。' * 5)
    corpus.books.upsert_chunk(source, '紫微斗数综合论', 1, '桃花婚姻还看夫妻宫、夫星、妻星、配偶与红鸾天喜。' * 5)
    corpus.books.commit()
    refs = retrieve(corpus, '用紫微看事业升职和桃花', limit=2)
    shaped = DestinyStudioAgentSystem._diversify_deep_references(refs, max_refs=8)
    assert len(shaped) == 2
    assert any('事业' in r['snippet'] for r in shaped)
    assert any('桃花' in r['snippet'] for r in shaped)


def test_formal_adapter_does_not_enable_global_full_scan(corpus, monkeypatch):
    monkeypatch.setenv('DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN', 'false')
    refs = retrieve(corpus, '桃花', isolated=True)
    import os
    assert refs
    assert os.environ['DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN'] == 'false'
