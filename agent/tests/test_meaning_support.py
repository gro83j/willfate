import json
from types import SimpleNamespace

import pytest

from fortune_agents.llm_agent import LLMAnswerer
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.interpretation_contract import InterpretationContract


# Synthetic fixture: no real name, birth data, job or conversation is retained.
QUESTION = '工作让我觉得没有意义，研究也很累。我想有更多选择，但现在很孤单。你之前说会有桃花，可我没有遇到人，不知道怎么继续。'
PARTS = {
    'understanding': '你说的困扰不只是任务多，还有努力失去方向、缺少可以分享过程的人。',
    'direction': '如果理解贴近你，我们可以先把方向放在更能自主安排生活，也有人分享探索的过程。',
    'agency': '你可以保留或调整这个方向，不必接受我替你定义的目标。',
    'connection': '如果有愿意联系的朋友或同行，可以约一次轻松交流；暂时没有，也可以从一个兴趣小组的一次讨论开始。',
    'action': '这周可以选一项已完成的小进展，带一个具体问题找愿意讨论的同行交流一次。',
    'why': '这一步是为了保住你主动探索的空间，并让过程获得真实的人际连接，不是再加一场成绩考试。',
    'correction': '此前对桃花的预测没有兑现，应下调原判断，不能拿内在变化替代你没有遇到人的事实。',
}


def good_report():
    return dict(understanding=PARTS['understanding'], direction={'text':PARTS['direction'], 'user_basis':'我想有更多选择'},
                agency=PARTS['agency'], connection=PARTS['connection'], action={'text':PARTS['action'], 'serves':'direction', 'why':PARTS['why']},
                prediction_correction=PARTS['correction'])


def good_reply():
    return '\n\n'.join(PARTS.values())


@pytest.mark.parametrize('question,required', [
    ('我觉得工作没有意义，也不知道怎么继续', True),
    ('最近很孤单，觉得这些努力都没价值', True),
    ('我很迷茫，该朝哪里努力', True),
    ('请核对我的日主和月令', False),
    ('我不迷茫，只想解释这个星曜', False),
    ('迷茫这个词是什么意思', False),
    ('天梁被叫作孤独星，是什么意思？', False),
    ('你上次说我迷茫，这不符合事实，请重新分析事业运。', False),
    ('我最近迷茫，但不要人生引导，只核对排盘', False),
])
def test_meaning_need_is_a_scoped_request_not_a_universal_diagnosis(question, required):
    from fortune_agents.meaning_support import assess_meaning_support
    assert assess_meaning_support(question, '')['required'] is required


def test_journals_and_chart_sections_cannot_trigger_support_need():
    from fortune_agents.meaning_support import assess_meaning_support
    wrapped = '[Local private journal summaries]\n我很迷茫没有意义\n[Current user question]\n核对我的日主\n起局快照事实:\n很孤单'
    assert assess_meaning_support(wrapped, '')['required'] is False


def test_scoped_followup_can_continue_but_other_sessions_are_not_read():
    from fortune_agents.meaning_support import assess_meaning_support
    assert assess_meaning_support('那我该怎么办？', '', session_questions=[QUESTION])['required']
    assert not assess_meaning_support('那我该怎么办？', '')['required']
    assert not assess_meaning_support('只核对日主', '', session_questions=[QUESTION])['required']


def test_grounded_direction_choice_relationship_and_linked_action_pass():
    from fortune_agents.meaning_support import assess_meaning_support
    result = assess_meaning_support(QUESTION, good_reply(), good_report())
    assert result['passed'], result
    assert result['checks']['value_grounding']
    assert result['checks']['action_link']
    assert '我想有更多选择' not in json.dumps(result, ensure_ascii=False)


def test_missing_meaning_is_not_hidden_by_clear_explanation_and_task_advice():
    from fortune_agents.meaning_support import assess_meaning_support
    reply = '你的工作和研究负担都很大。明天列一个清单，按优先级完成，再找朋友吃饭。'
    result = assess_meaning_support(QUESTION, reply)
    assert not result['passed']
    assert 'direction' in result['missing'] and 'action_link' in result['missing']


def test_mapping_cannot_claim_missing_body_or_invent_user_values():
    from fortune_agents.meaning_support import assess_meaning_support
    report = good_report()
    report['direction']['user_basis'] = '用户的天命是成为领袖'
    result = assess_meaning_support(QUESTION, good_reply(), report)
    assert not result['passed'] and not result['checks']['value_grounding']
    assert not assess_meaning_support(QUESTION, '只有解释，没有对应建议。', good_report())['passed']


def test_malformed_model_mapping_fails_review_without_crashing():
    from fortune_agents.meaning_support import assess_meaning_support
    report = good_report()
    report['action']['serves'] = ['direction']
    result = assess_meaning_support(QUESTION, good_reply(), report)
    assert not result['passed'] and not result['checks']['action_link']


def test_rejecting_a_past_promise_does_not_count_as_repeating_it():
    from fortune_agents.meaning_support import assess_meaning_support
    correction = '我上次说你一定会赚到钱，这个判断没有依据，应当收回。'
    report = good_report()
    report['prediction_correction'] = correction
    result = assess_meaning_support(QUESTION, good_reply() + '\n' + correction, report)
    assert result['passed'], result


def test_declining_social_advice_keeps_choice_without_forcing_connection():
    from fortune_agents.meaning_support import assess_meaning_support
    question = '工作让我觉得没有意义，我想有更多选择。但我暂时不想社交，也不要建议我联系别人。'
    report = good_report()
    report.pop('connection')
    action = '这周可以给自己留十五分钟，做一个不以成绩衡量的个人练习。'
    report['action']['text'] = action
    result = assess_meaning_support(question, good_reply().replace(PARTS['connection'], '').replace(PARTS['action'], action), report)
    assert result['passed'], result
    assert not assess_meaning_support(question, good_reply(), good_report())['passed']


def test_listening_request_does_not_require_action_or_send_user_to_other_people():
    from fortune_agents.meaning_support import assess_meaning_support, build_meaning_guidance
    question = '我很迷茫，我想有更多选择，先听我说，不要给行动建议。'
    report = good_report()
    report.pop('action')
    report.pop('connection')
    body = good_reply().replace(PARTS['action'], '').replace(PARTS['connection'], '').replace(PARTS['why'], '')
    result = assess_meaning_support(question, body, report)
    assert result['passed'], result
    assert '本轮以倾听为先' in build_meaning_guidance(question)


@pytest.mark.parametrize('tail', [
    '\nEVIDENCE_USAGE_JSON: {"uses": [], "meaning_support": {"direction":',
    '\n```json\nEVIDENCE_USAGE_JSON: {"uses": [], "meaning_support": {"direction":',
    '\n**EVIDENCE_USAGE_JSON:** {"uses": [], "meaning_support": {}}\n普通收尾句。',
])
def test_invalid_support_metadata_fails_review_but_never_leaks_to_user(tail):
    from fortune_agents.meaning_support import finalize_meaning_support
    displayed, check = finalize_meaning_support(QUESTION, good_reply() + tail)
    assert PARTS['direction'] in displayed
    assert 'EVIDENCE_USAGE_JSON' not in displayed and 'meaning_support' not in displayed
    assert '```' not in displayed
    assert not check['passed']


@pytest.mark.parametrize('bad', [
    '你一定会赚到钱，梦想必然实现。',
    '这是命运给你的必修课，你必须熬过去。',
    '没有桃花只是关系主题被激活，其实已经应验了。',
    '只有我真正理解你，有我就够了。',
])
def test_specific_harmful_counterexamples_do_not_pass_with_well_formed_metadata(bad):
    from fortune_agents.meaning_support import assess_meaning_support
    assert not assess_meaning_support(QUESTION, good_reply() + '\n' + bad, good_report())['passed']


def test_reusing_generic_encouragement_for_every_mapping_fails():
    from fortune_agents.meaning_support import assess_meaning_support
    bland = '保持积极，多休息，早点睡觉，一切都会好起来。'
    report = good_report()
    for name in ('understanding','agency','connection','prediction_correction'):
        report[name] = bland
    report['direction']['text'] = bland
    report['action'].update(text=bland, why=bland)
    assert not assess_meaning_support(QUESTION, bland, report)['passed']


@pytest.mark.parametrize('mode', ['reading','chat'])
def test_prompt_enables_shared_support_without_extra_model_call_or_forced_headings(mode):
    prompt = LLMAnswerer._build_prompt(QUESTION, [], response_mode=mode)
    assert '意义与归属引导' in prompt
    assert 'meaning_support' in prompt
    assert '不要求固定小标题' in prompt
    assert '下调' in prompt and '内在' in prompt
    simple = LLMAnswerer._build_prompt('核对日主', [], response_mode=mode)
    assert '意义与归属引导' not in simple


def test_mapping_shares_existing_hidden_metadata_block():
    from fortune_agents.meaning_support import extract_meaning_report, assess_meaning_support
    raw = good_reply() + '\nEVIDENCE_USAGE_JSON: ' + json.dumps({'uses':[], 'meaning_support':good_report()}, ensure_ascii=False)
    assert assess_meaning_support(QUESTION, InterpretationContract.strip_evidence_usage(raw), extract_meaning_report(raw))['passed']
    assert 'meaning_support' not in InterpretationContract.strip_evidence_usage(raw)


def test_support_review_does_not_add_a_user_trait_to_long_term_learning():
    system = object.__new__(DestinyStudioAgentSystem)
    result = SimpleNamespace(passed=False,checks={'meaning_direction':False}, suggestions=['补充待确认的方向'],score=0.8,threshold=0.68)
    assert system._record_quality_eval_failure(result=result,response_mode='reading',llm_meta={}) == {'recorded':False,'reason':'meaning_support_request_local_review'}
