import json

import pytest

from test_formal_book_relevance import corpus, retrieve
from fortune_agents.book_relevance import query_terms, requested_domains
from fortune_agents.interpretation_contract import InterpretationContract


@pytest.mark.parametrize('question', ['正缘什么时候出现', '我什么时候能找到女朋友', '我想找份新的差事', '今年能上岸吗'])
def test_natural_language_themes_have_real_book_candidates(corpus, question):
    if '上岸' in question:
        corpus.books.upsert_chunk('books/三命通会.txt', '三命通会', 0, '科甲功名须参学业文昌与印绶，考试不能仅断吉凶。')
        corpus.books.upsert_source_document(doc_uid='exam', source_path='books/三命通会.txt', title='三命通会', extension='.txt', status='indexed', chunk_count=1)
        corpus.books.commit()
    refs = retrieve(corpus, question, isolated=True)
    assert refs and all(ref['type'] == 'book' for ref in refs)


def test_negated_system_does_not_exclude_all_other_books():
    assert requested_domains('不用八字，改用奇门看工作') == {'qimen'}
    assert requested_domains('之前用过紫微，这次用八字看事业') == {'bazi'}


def test_followup_uses_explicit_session_context_only():
    from fortune_agents.book_relevance import contextual_book_query
    assert '桃花' in contextual_book_query('那下个月呢？', ['八字桃花怎么样'])
    assert '桃花' not in contextual_book_query('换个话题，看事业', ['八字桃花怎么样'])
    assert contextual_book_query('继续说', []) == '继续说'
    assert '桃花' not in contextual_book_query('继续说', ['最近在读小说', '桃花怎么样'])


@pytest.mark.parametrize('formatting', ['multiline', 'fenced', 'bold'])
def test_usage_json_accepts_formatting_without_relaxing_evidence_checks(formatting):
    refs = InterpretationContract.assign_book_candidate_ids([{'type': 'book', 'title': '三命通会', 'source': '三命通会.txt', 'chunk_index': 1, 'snippet': '夫星妻星应结合日主旺衰。'}])
    claim = '婚姻判断还需结合日主旺衰。'
    payload = json.dumps({'uses': [{'evidence_id': 'B1', 'claim': claim}]}, ensure_ascii=False, indent=2)
    tail = {'multiline': 'EVIDENCE_USAGE_JSON:\n' + payload, 'fenced': 'EVIDENCE_USAGE_JSON:\n```json\n' + payload + '\n```', 'bold': '**EVIDENCE_USAGE_JSON:**\n' + payload}[formatting]
    reply = claim + '\n\n' + tail
    result = InterpretationContract.validate_book_evidence(reply, 'reading', refs)
    assert result['passed']
    assert InterpretationContract.strip_evidence_usage(reply) == claim
    assert not InterpretationContract.validate_book_evidence(reply.replace('B1', 'B99'), 'reading', refs)['passed']
    assert not InterpretationContract.validate_book_evidence(tail, 'reading', refs)['passed']


def test_unknown_query_never_becomes_fixed_generic_book(corpus):
    assert not retrieve(corpus, '彩票中奖号码', isolated=True)


def test_marriage_retrieval_rejects_incidental_star_lists_in_child_chapter(corpus):
    source = 'books/紫微斗数子女篇.txt'
    corpus.books.upsert_source_document(doc_uid='children', source_path=source, title='紫微斗数子女篇', extension='.txt', status='indexed', chunk_count=1)
    corpus.books.upsert_chunk(source, '紫微斗数子女篇', 0, '天梁在子女宫主子女稀少；红鸾天喜咸池等桃花，主全女班。' * 5)
    corpus.books.commit()
    refs = retrieve(corpus, '正缘什么时候出现', isolated=True, limit=8)
    assert refs
    assert all('紫微斗数子女篇' != ref['title'] for ref in refs)


def test_short_matching_passage_retains_nearby_conditions():
    from fortune_agents.book_relevance import relevant_excerpt
    text = '前提：此节讨论命宫吉利且有吉星会照，不能独立依据一颗星。\n\n见天巫，主升职。\n\n若同时有煞忌，仍须兼察，不应据此作确定性判断。'
    excerpt = relevant_excerpt(text, ['升职'], ['升职'])
    assert '前提' in excerpt and '煞忌' in excerpt
    assert excerpt in text


def test_general_temporal_reading_does_not_search_literal_date(corpus):
    assert '大运' in query_terms('请帮我综合看看今年的运势')[0]


def test_old_code_block_is_not_an_evidence_fence():
    body = '```text\n一个正文示例\n```\n\n这是正文中的具体判断。'
    tail = 'EVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"这是正文中的具体判断。"}]}'
    reply = body + '\n\n' + tail
    assert InterpretationContract.parse_evidence_usage(reply)
    assert InterpretationContract.strip_evidence_usage(reply) == body


def test_second_json_object_cannot_hide_fabricated_mappings():
    reply = '这是正文中的具体判断。\nEVIDENCE_USAGE_JSON: {"uses":[{"evidence_id":"B1","claim":"这是正文中的具体判断。"}]}\n{"uses":[{"evidence_id":"B99","claim":"这是正文中的具体判断。"}]}'
    assert InterpretationContract.parse_evidence_usage(reply) == []
