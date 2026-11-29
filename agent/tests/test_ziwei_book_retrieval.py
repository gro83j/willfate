"""Real SQLite candidate recall for computed Ziwei terms, without reranking."""
import pytest

from fortune_agents.book_relevance import query_terms
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.ziwei_views import build_ziwei_views
from test_formal_book_relevance import corpus
from test_ziwei_views import natal_fixture, flight_fixture


def ziwei_query():
    snapshot = {'tools': {'ziwei_analysis': {'ok': True, 'summary': build_ziwei_views('紫微看婚恋', natal_fixture(), flight_fixture())}}}
    return DestinyStudioAgentSystem._reading_retrieval_query('紫微看婚恋', divination=snapshot)


def test_computed_method_and_star_terms_survive_topic_expansion():
    terms, exact, topics = query_terms(ziwei_query())
    assert {'宫位转换', '天府', '宫干飞星'} <= set(terms)
    assert {'宫位转换', '天府'} <= set(exact)
    assert topics == ['婚恋'], 'generated palace roles must not redefine the user topic'


@pytest.mark.parametrize('isolated', [False, True])
def test_real_candidate_recall_includes_method_passage_without_semantic_reranker(corpus, monkeypatch, isolated):
    monkeypatch.setenv('DESTINY_BOOK_RERANK_ENABLED','0')
    title = '紫微斗数方法测试'
    source = str(corpus.settings.books_dir/(title+'.txt'))
    passage = '宫位转换是在既定盘面更换观察中心，天府的星位不因此改变；宫干飞星须分别标记发射宫和目标宫。'
    corpus.books.upsert_chunk(source,title,0,passage)
    corpus.books.upsert_source_document(doc_uid='ziwei-method',source_path=source,title=title,extension='.txt',status='indexed',chunk_count=1)
    corpus.books.commit()
    refs = corpus.system._retrieve_references_for_request(ziwei_query(),effective_top_k=8,min_book_hits=1,
                                                         isolated_account=isolated,formal_reading=True)
    assert any(ref['snippet'] == passage for ref in refs)
    assert all('其他账号' not in str(ref) and '亲密关系' not in ref['title'] for ref in refs)
