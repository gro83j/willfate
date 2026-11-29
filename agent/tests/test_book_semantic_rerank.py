from types import SimpleNamespace

from test_formal_book_relevance import corpus


def test_model_reranks_real_candidates_without_rewriting_passages(corpus, monkeypatch):
    import fortune_agents.retriever as retrieval
    captured = []
    def rank(query, passages):
        captured.extend(passages)
        return [10.0 if '夫妻' in text else -10.0 for text in passages], {'status':'used', 'model':'test'}
    monkeypatch.setattr(retrieval, 'semantic_scores', rank)
    hits = corpus.system.retriever.search_formal_books('桃花婚姻', 3)
    assert '夫妻' in hits[0].content
    assert all(hit.content in captured for hit in hits)
    assert corpus.system.retriever.retrieval_debug()['semantic_reranking']['status'] == 'used'


def test_missing_model_falls_back_without_network(tmp_path, monkeypatch):
    from fortune_agents.book_reranker import semantic_scores
    monkeypatch.setenv('DESTINY_BOOK_RERANK_ENABLED', 'true')
    monkeypatch.setenv('DESTINY_BOOK_RERANK_MODEL_DIR', str(tmp_path))
    scores, status = semantic_scores('桃花', ['夫妻宫与婚姻'])
    assert scores is None
    assert status['status'] == 'unavailable'


def test_failed_reranker_does_not_erase_valid_books(corpus, monkeypatch):
    import fortune_agents.retriever as retrieval
    monkeypatch.setattr(retrieval, 'semantic_scores', lambda *args: (None, {'status':'failed'}))
    assert corpus.system.retriever.search_formal_books('桃花婚姻', 3)
