"""Mixed-language/mixed-method retrieval must not collapse into one book domain."""
import pytest

from fortune_agents.book_relevance import query_terms, requested_domains, topic_passage_supported
from test_formal_book_relevance import corpus


def test_ziwei_common_spelling_is_the_same_explicit_requested_system():
    assert requested_domains('用紫薇、八字、奇门和西占四合一看桃花') == {'ziwei','bazi','qimen','astrology'}
    assert requested_domains('不用紫薇，只看八字婚恋') == {'bazi'}
    assert query_terms('紫薇') == query_terms('紫微')


def test_page_number_contents_are_not_a_substantive_passage():
    toc=('XXIV. The Terms (according to Ptolemy)       35\n'
         'XXV. The Places and Degrees of every Planet       36\n'
         'XXVII. Application, Separation, and other Faculties       38')
    assert not topic_passage_supported(toc, ['婚恋'])
    assert topic_passage_supported('夫妻宫：天同\n金星：25°\n月亮：18°', ['婚恋'])
    assert topic_passage_supported('The seventh house signifies marriage; examine its ruler and aspects together.', ['婚恋'])


@pytest.mark.parametrize('isolated',[False,True])
def test_mixed_system_candidates_survive_english_keyword_expansion(corpus,monkeypatch,isolated):
    books=corpus.books
    source='books/公开Astrology.txt'
    for index in range(30):
        # Many translated aliases previously crowded all Chinese methods out
        # of the pre-rerank pool, irrespective of actual semantic relevance.
        text=('Marriage and matrimony require examining husband, wife, the seventh house, Venus and its lord or ruler. '
              'The dispositor, profection, annual transit, application and separation are separate methods. '
              f'Case number {index}.')
        books.upsert_chunk(source,'公开Astrology',index,text)
    books.upsert_source_document(doc_uid='astrology-crowding',source_path=source,title='公开Astrology',
                                extension='.txt',status='indexed',chunk_count=30)
    additions=[('三命通会','妻星财星须结合日主，婚恋桃花不等于配偶身份已确定。'),
               ('奇门法窍','婚恋看乙奇与六合，夫妻配偶之象须结合宫位条件，不能确认现实身份。')]
    for title,text in additions:
        path=f'books/{title}.txt'
        books.upsert_chunk(path,title,0,text)
        books.upsert_source_document(doc_uid=title,source_path=path,title=title,extension='.txt',status='indexed',chunk_count=1)
    books.commit()
    pools=[]
    def rank(query,passages):
        pools.append(passages)
        # Even if global scores favor English, explicitly requested methods
        # must retain a relevant candidate. This is not a citation quota.
        return [10.0 if 'Marriage' in text else 0.0 for text in passages],{'status':'test'}
    monkeypatch.setattr('fortune_agents.retriever.semantic_scores',rank)
    query=('用紫微、八字、奇门和西占四合一看桃花\n'
           '西占判断线索：宫主星；定位星链；第七宫；整宫年小限；年主星；行运')
    refs=corpus.system._retrieve_references_for_request(query,effective_top_k=10,min_book_hits=1,
                                                       isolated_account=isolated,formal_reading=True)
    assert pools and len(pools[0])<=24
    assert any('乙奇' in text for text in pools[0])
    assert any('妻星财星' in text for text in pools[0])
    assert any('夫妻宫' in text for text in pools[0])
    assert {ref['domain'] for ref in refs} >= {'bazi','ziwei','qimen','astrology'}
    assert len(refs)<=10 and all(ref['type']=='book' for ref in refs)
    assert '其他账号' not in str(refs) and '亲密关系' not in str(refs)


def test_mixed_system_request_never_fills_missing_domain_with_unrelated_book(corpus,monkeypatch):
    monkeypatch.setenv('DESTINY_BOOK_RERANK_ENABLED','0')
    refs=corpus.system._retrieve_references_for_request('用八字和西占看婚恋',effective_top_k=4,min_book_hits=1,
                                                       isolated_account=True,formal_reading=True)
    # No western book is in this fixture; don't relabel a Chinese book as one.
    assert not any(ref.get('domain')=='astrology' for ref in refs)
    assert all(ref.get('domain')=='bazi' for ref in refs)


def test_cross_method_duplicate_does_not_crowd_out_distinct_replacement(corpus,monkeypatch):
    books=corpus.books
    for title,texts in [
        ('三命通会', ['婚恋夫妻宫与妻星财星须结合原局关系。',
                     '妻星财星与配偶婚姻须结合用神。', '夫妻配偶婚姻须结合日主强弱。']),
        ('紫微斗数新例', ['婚恋夫妻宫与妻星财星须结合原局关系。',
                       '夫妻宫的三方四正，需分别检验原宫与转宫。']),
    ]:
        path=f'books/duplicate-{title}.txt'
        for i,text in enumerate(texts): books.upsert_chunk(path,title,i,text)
        books.upsert_source_document(doc_uid=title+'-duplicate',source_path=path,title=title,
                                    extension='.txt',status='indexed',chunk_count=len(texts))
    books.commit()
    def rank(query,passages):
        return [100 if '妻星财星须' in p else 90 if '用神' in p else 80 if '日主强弱' in p else 0 for p in passages],{'status':'test'}
    monkeypatch.setattr('fortune_agents.retriever.semantic_scores',rank)
    refs=corpus.system._retrieve_references_for_request('八字紫微婚恋',effective_top_k=3,min_book_hits=1,
                                                       isolated_account=True,formal_reading=True)
    assert {ref['domain'] for ref in refs} == {'bazi','ziwei'}
    assert len({ref['snippet'] for ref in refs})==len(refs)
