import json
from types import SimpleNamespace

import pytest

from fortune_agents import supervised_experience as experience
from fortune_agents.book_ingest import BookIngestor, _item_payload, ExtractedBook
from fortune_agents.interpretation_contract import InterpretationContract


def test_draft_experience_is_opt_in_and_unrelated_rules_never_injected(tmp_path, monkeypatch):
    path = tmp_path / 'experience.jsonl'
    record = dict(anti_pattern_id='ap_romance_test', record_kind='sanitized_anti_pattern_candidate', epistemic_status='generated_hypothesis', title='婚恋', description='不能因为桃花出现就确认婚姻', detection_cues=['桃花', '婚姻'], correction='核对夫妻宫', confidence='medium', status='draft')
    path.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setenv(experience.CONTRASTIVE_PATH_ENV, str(path))
    monkeypatch.delenv(experience.CONTRASTIVE_FEATURE_FLAG, raising=False)
    assert experience.load_contrastive_anti_patterns() == []
    monkeypatch.setenv(experience.CONTRASTIVE_FEATURE_FLAG, 'true')
    assert experience.build_contrastive_anti_pattern_context('火箭发动机')[1] == []
    assert experience.build_contrastive_anti_pattern_context('桃花婚姻')[1]


def test_pdf_large_payload_is_drained_before_join(tmp_path, monkeypatch):
    from fortune_agents.config import load_settings
    book = tmp_path / '五行大义.pdf'
    book.write_bytes(b'%PDF')
    state = {'read': False}
    class Queue:
        def get(self, *a, **kw):
            state['read'] = True
            return _item_payload(ExtractedBook(str(book), book.stem, '.pdf', text='正文' * 100000))
        def close(self): pass
        def join_thread(self): pass
    class Process:
        exitcode = 0
        def start(self): pass
        def join(self, *a): assert state['read'], 'joining first can block the pipe feeder'
        def is_alive(self): return not state['read']
        def terminate(self): pass
    monkeypatch.setattr('fortune_agents.book_ingest.mp.get_context', lambda *a: SimpleNamespace(Queue=lambda **kw: Queue(), Process=lambda **kw: Process()))
    assert BookIngestor(load_settings()).extract_safely(book).text


def test_passage_application_requires_verbatim_quote_and_current_chart_basis():
    refs = InterpretationContract.assign_book_candidate_ids([dict(type='book', title='三命通会', chunk_index=1, snippet='官印相生，须察日主强弱与岁运配合。')])
    body = '事业机会需要结合官印与日主条件判断。'
    use = dict(evidence_id='B1', claim=body, quote='官印相生', chart_basis='日主偏弱，正印透干', application='对应印星扶身条件，但不等于已经升职')
    render = lambda: body + '\nEVIDENCE_USAGE_JSON: ' + json.dumps({'uses':[use]}, ensure_ascii=False)
    result = InterpretationContract.validate_book_evidence(render(), 'reading', refs, chart_facts='日主偏弱，正印透干')
    assert result['passed'] and result['application_checked']
    use['quote'] = '不存在的书本原文'
    assert not InterpretationContract.validate_book_evidence(render(), 'reading', refs, chart_facts='日主偏弱，正印透干')['passed']
    use['quote'] = '官印相生'
    use['chart_basis'] = '日主身强财星透干'
    assert not InterpretationContract.validate_book_evidence(render(), 'reading', refs, chart_facts='日主偏弱，正印透干')['passed']


def test_response_contract_does_not_require_uncertainty_section_every_time():
    result = InterpretationContract.validate('结论：有成长空间。\n依据：已有项目经验。\n行动：本周完成作品样例。', 'reading')
    assert '不确定项' not in result['required_sections']


def test_installed_local_chinese_languages_work_when_downloads_disabled(tmp_path, monkeypatch):
    import sys
    from fortune_agents.config import load_settings
    ing = BookIngestor(load_settings())
    ing.auto_download_tessdata = False
    ing.tessdata_dir = tmp_path
    ing.legacy_tessdata_dir = tmp_path
    (tmp_path / 'chi_tra.traineddata').write_bytes(b'x' * 2048)
    monkeypatch.setitem(sys.modules, 'pytesseract', SimpleNamespace(pytesseract=SimpleNamespace(tesseract_cmd='tesseract'), get_languages=lambda **kw:['eng']))
    available, directory = ing._ensure_cn_tessdata()
    assert 'chi_tra' in available and directory == str(tmp_path)


def test_five_elements_and_growth_questions_have_retrieval_concepts():
    from fortune_agents.book_relevance import query_terms, normalize
    assert '五行' in query_terms('五行土弱如何改善')[0]
    assert query_terms('我想改善执行力')[2] == ['性格']
    assert normalize('身強生剋') == '身强生克'


def test_nonmatching_positive_rules_do_not_return_first_fixed_rules(monkeypatch):
    monkeypatch.setattr(experience, 'load_or_build_rule_index', lambda: {'rules':[{'rule_name':'夫妻宫婚姻'}]})
    assert experience.search_supervised_rules('火箭发动机') == []


def test_empty_or_short_garbled_ocr_is_not_a_successful_page():
    assert not BookIngestor.is_usable_ocr_page_text('')
    assert not BookIngestor.is_usable_ocr_page_text('asd 树 3x g@ qz')
    assert BookIngestor.is_usable_ocr_page_text('阴阳五行需要结合时令旺衰分析，不能只看某个字就直接定性。')


def test_natural_markdown_headings_satisfy_answer_structure():
    reply = '## 核心判断\n可以逐步改善。\n### 判断依据\n当前条件只是起点。\n## 下一步\n本周完成一次实践。'
    assert InterpretationContract.validate(reply, 'reading')['passed']


def test_timing_guard_boundary_is_structured_and_conditionally_foldable():
    boundary = InterpretationContract.build_judgment_boundary(response_mode='reading', book_evidence={'passed':True}, verification=None, timing_guard={'withheld_claims':1})
    assert boundary['default_collapsed'] is True
    assert any(item['kind'] == 'timing_precision' for item in boundary['items'])


def test_fts_updates_by_indexed_rowid_and_preserves_other_books(tmp_path):
    from fortune_agents.memory_db import MemoryDB
    db = MemoryDB(tmp_path / 'books.db')
    db.init_schema()
    statements = []
    db.conn.set_trace_callback(statements.append)
    first = db.upsert_chunk('a.txt', '甲书', 0, '旧内容')
    second = db.upsert_chunk('b.txt', '乙书', 0, '不能删除的另一书')
    assert db.upsert_chunk('a.txt', '甲书', 0, '新内容') == first
    rows = db.conn.execute('SELECT rowid,content FROM chunks_fts ORDER BY rowid').fetchall()
    assert [(r[0],r[1]) for r in rows] == [(first,'新内容'), (second,'不能删除的另一书')]
    assert any('DELETE FROM chunks_fts WHERE rowid' in sql for sql in statements)
    assert not any('DELETE FROM chunks_fts WHERE chunk_id' in sql for sql in statements)
    db.close()


@pytest.mark.parametrize('status', ['cached_confirmed_profile','local_verified','local_and_mcp_verified'])
def test_successful_real_verifier_statuses_do_not_create_false_uncertainty(status):
    kwargs = dict(response_mode='reading', book_evidence={'passed':True})
    assert InterpretationContract.build_judgment_boundary(**kwargs, verification={'status':status,'ok':True,'conflicts':[]}) is None
    assert InterpretationContract.build_judgment_boundary(**kwargs, verification={'status':status,'ok':False,'conflicts':['实际冲突']})['items']
