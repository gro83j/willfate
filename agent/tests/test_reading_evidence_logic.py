import json
from fortune_agents.reading_evidence import chart_fact_text, enforce_timing_boundary
from fortune_agents.orchestrator import DestinyStudioAgentSystem


def test_only_successful_calculations_become_citable_facts():
    facts = chart_fact_text({'ok':True,'preview':'日主：丙火'}, {'question':'假设今年必婚', 'tools':{'ziwei':{'ok':True,'summary':{'命宫':'测试'}}, 'astrology':{'ok':False,'summary':{'guess':'untrusted'}}}})
    assert '丙火' in facts and '命宫' in facts
    assert '假设' not in facts and 'untrusted' not in facts


def test_later_system_is_not_truncated_and_snapshot_context_does_not_duplicate_facts():
    from fortune_agents.reading_evidence import snapshot_context_text
    snapshot = {'tools':{'ziwei_horoscope':{'ok':True,'summary':{'data':'流日'*9000}}, 'astrology':{'ok':True,'summary':{'marker':'最后的西占相位'}}},'coverage':{'timing':{'precise_window_supported':False}}}
    assert '最后的西占相位' in chart_fact_text(None, snapshot)
    metadata = snapshot_context_text(snapshot)
    assert '最后的西占相位' not in metadata
    assert 'precise_window_supported' in metadata


def test_daily_data_is_not_enough_without_passage_application():
    text = '2026年9月8日可能出现相遇窗口。\n本周可以参加一次感兴趣的活动。'
    full = {'coverage':{'timing':{'precise_window_supported':True}}}
    cleaned, guard = enforce_timing_boundary(text, full, {'passed':True})
    assert '9月8日' not in cleaned and '活动' in cleaned
    assert guard['withheld_claims'] == 1
    assert '9月8日' not in enforce_timing_boundary(text, full, {'passed':True,'application_checked':True})[0]
    assert '9月8日' not in enforce_timing_boundary(text, {}, {'passed':True,'application_checked':True})[0]


def test_factual_dates_and_rejected_predictions_are_not_removed():
    text = '问题指定2026年9月8日。不能说2026年9月8日必遇新人。'
    assert enforce_timing_boundary(text, {}, {})[0] == text


def test_model_generated_date_cannot_change_repair_target():
    question, source = DestinyStudioAgentSystem._post_answer_repair_question('看看近期感情', '没有2029年9月8日至23日行运盘')
    assert '2029' not in question and source == 'question'


def test_timing_removal_never_removes_verifiable_book_usage():
    text = '2026年9月8日可能出现相遇窗口。\n本周可以参加一次感兴趣的活动。'
    evidence = {'passed':True, 'application_checked':True,
                'claim_mappings':[{'evidence_id':'B1','claim':'2026年9月8日可能出现相遇窗口。', 'quote':'桃花不等于婚姻', 'chart_basis':'命宫见红鸾', 'application':'本盘只提供认识机会，不等于确定婚姻'}]}
    cleaned, guard = enforce_timing_boundary(text, {}, evidence)
    assert '桃花不等于婚姻' in cleaned
    assert '本盘只提供认识机会' in cleaned
    assert '9月8日' not in cleaned


def test_historical_event_is_never_deleted_as_forecast():
    text = '你已确认2020年5月1日结婚。'
    assert enforce_timing_boundary(text, {}, {})[0] == text


def test_exact_window_needs_its_own_application_and_in_range_dates():
    text = '2026年9月8日可能出现相遇窗口。'
    snapshot = {'temporal_scope':{'forecast':{'start_date':'2026-09-01','end_date':'2026-09-30'}}, 'coverage':{'timing':{'precise_window_supported':True}}}
    evidence = {'passed':True,'application_checked':True,'claim_mappings':[{'claim':text,'chart_basis':'2026年9月8日流日夫妻宫', 'application':'流日与行运的日期窗口仍是有条件解释'}]}
    assert enforce_timing_boundary(text, snapshot, evidence)[0] == text
    wrong = {'passed':True,'application_checked':True,'claim_mappings':[{'claim':'你的性格比较温和。','chart_basis':'命宫：太阴', 'application':'只描述性情而非应期'}]}
    assert '9月8日' not in enforce_timing_boundary(text, snapshot, wrong)[0]
    outside = text.replace('9月8日', '10月8日')
    evidence['claim_mappings'][0].update(claim=outside, chart_basis='2026年10月8日流日夫妻宫')
    assert '10月8日' not in enforce_timing_boundary(outside, snapshot, evidence)[0]


def test_shorthand_range_end_cannot_escape_scanned_window():
    text = '2026年9月8日至23日可能出现相遇窗口。'
    snapshot = {'temporal_scope':{'forecast':{'start_date':'2026-09-08','end_date':'2026-09-10'}}, 'coverage':{'timing':{'precise_window_supported':True}}}
    evidence = {'passed':True,'application_checked':True,'claim_mappings':[{'claim':text,'chart_basis':'2026年9月8日流日', 'application':'流日日期窗口的条件说明'}]}
    assert '至23日' not in enforce_timing_boundary(text, snapshot, evidence)[0]
