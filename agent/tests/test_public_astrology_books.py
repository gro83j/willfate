import importlib.util
from pathlib import Path

import pytest

from fortune_agents.book_relevance import query_terms
from test_formal_book_relevance import corpus


def importer():
    p=Path(__file__).resolve().parents[1]/'scripts'/'import_public_astrology.py'
    assert p.is_file(),'public-domain book importer missing'
    spec=importlib.util.spec_from_file_location('public_astrology_import',p)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    return m


def test_chinese_western_queries_expand_to_english_originals_only_in_western_scope():
    words,_,_=query_terms('用西占看婚恋，宫主星和年主星如何分析')
    assert 'marriage' in words and 'lord' in words
    assert 'marriage' not in query_terms('八字看婚恋')[0]


def test_public_chunks_preserve_original_text_and_line_locations():
    m=importer()
    text='Title: Astrology\n*** START OF THE PROJECT GUTENBERG EBOOK TEST ***\n\nCHAPTER I\n\nThe seventh house signifies marriage and partnership.\n\nThe lord describes the topic of the house.\n\n*** END OF THE PROJECT GUTENBERG EBOOK TEST ***\nLicense footer'
    chunks=m.original_chunks(text)
    assert chunks and all(chunk['text'] in text for chunk in chunks)
    assert all(chunk['line_start']<=chunk['line_end'] for chunk in chunks)
    assert all('License footer' not in chunk['text'] for chunk in chunks)


def test_english_excerpt_keeps_the_full_condition_paragraph():
    from fortune_agents.book_relevance import relevant_excerpt
    paragraph='If the other conditions agree, ' + ('the position and relation require examination. '*22) + ' Marriage cannot be judged from this factor alone.'
    selected=relevant_excerpt(paragraph,['marriage'],['marriage'])
    assert selected==paragraph


@pytest.mark.parametrize('isolated',[False,True])
def test_english_book_is_recalled_for_chinese_request_without_invented_translation(corpus,monkeypatch,isolated):
    monkeypatch.setenv('DESTINY_BOOK_RERANK_ENABLED','0')
    passage='The seventh house signifies marriage. The lord of the house and Venus must be considered together.'
    source=str(corpus.settings.books_dir/'Public-Astrology-original.txt')
    title='Public Astrology test original [L20-L22]'
    corpus.books.upsert_chunk(source,title,0,passage)
    corpus.books.upsert_source_document(doc_uid='public-astrology-test',source_path=source,title=title,extension='.txt',status='indexed',chunk_count=1)
    corpus.books.commit()
    refs=corpus.system._retrieve_references_for_request('西占看婚恋与宫主星',effective_top_k=2,min_book_hits=1,isolated_account=isolated,formal_reading=True)
    assert any(ref['snippet']==passage for ref in refs)
    assert all('翻译' not in ref['snippet'] for ref in refs)
