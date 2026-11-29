"""Request-local meaning/connection guidance, not a psychological profile.

Checks validate grounded response mappings and a few explicit counterexamples;
they are not a semantic judge or a guarantee that advice will help the person.
"""
from __future__ import annotations

import json
import re

from .book_relevance import formal_question
from .interpretation_contract import InterpretationContract


_NEED = re.compile(r'迷茫|没(?:有|什么)?意义|失去意义|没(?:有|什么)?价值|找不到方向|没有方向|无路可选|没有退路|不知道(?:怎么|如何)继续|不知道(?:为什么|为了什么)(?:努力|坚持)|孤单|孤独|没人陪|无人分享')
_DECLINE = re.compile(r'(?:不要|不用|别).{0,8}(?:人生引导|意义引导|心理分析|开导|安慰)|只(?:想)?(?:核对|解释|看)(?:这个|一下|盘面|日主|排盘|星曜)')
_FOLLOWUP = re.compile(r'^(?:那我(?:现在)?该怎么办|我该怎么做|该怎么继续|那怎么找方向|继续(?:说|吧)?|再展开一点)[？?。！!\s]*$')
_MISS = re.compile(r'(?s)(?:你(?:之前|上次|曾经)?说|之前说|上次预测|先前预测).{0,180}(?:没(?:有)?(?:发生|出现|遇到|兑现|看到)|不准|没应验|没实现)')
_BLAND = ('一切都会好起来', '保持积极', '早点睡觉', '多休息', '深呼吸')


def _social_optout(text: str) -> bool:
    return bool(re.search(r'(?:不想|不愿|不要|不需要).{0,8}(?:社交|联系别人|约人|找朋友)', text))


def _listening_only(text: str) -> bool:
    return bool(re.search(r'先听我说|只(?:想|要).{0,5}(?:倾诉|被听见)|(?:不要|不用|别).{0,6}(?:行动建议|给我建议|给建议|安排任务|列行动)', text))


def _need_context(question: str, session_questions=()) -> tuple[str, bool, str]:
    current = formal_question(question)
    if _DECLINE.search(current) or re.search(r'(?:这个词|一词|词语).*(?:意思|含义|解释)', current):
        return current, False, 'current'
    source = 'current'
    if _FOLLOWUP.fullmatch(current) and isinstance(session_questions, (list, tuple)) and session_questions:
        current = formal_question(str(session_questions[0])) + '\n本轮追问：' + current
        source = 'session_followup'
    if _DECLINE.search(current):
        return current, False, source
    signals = re.sub(
        r'(?:你|别人|有人).{0,12}(?:说|认为|觉得)我.{0,12}(?:迷茫|孤独|孤单|没有意义)[，,]?[^，,。！？\n]{0,18}(?:不符合事实|不是事实|说错了|误解了|不对|不属实)',
        '', current,
    )
    signals = re.sub(r'(?:并不|不是|不再|没有|不)(?:感到|觉得)?(?:迷茫|孤单|孤独)', '', signals)
    if re.search(r'(?:星曜|孤独星|命宫).*(?:什么意思|怎么解释|含义)', current) and not re.search(r'我(?:最近|现在|很|感到|觉得).*(?:迷茫|孤独|孤单|意义)', signals):
        return current, False, source
    # Respect explicit denials; don't erase the positive phrase 没有意义.
    return current, bool(_NEED.search(signals)), source


def build_meaning_guidance(question: str, session_questions=()) -> str:
    context, required, _ = _need_context(question, session_questions)
    if not required:
        if _MISS.search(context):
            return '预测反馈纠偏：用户说预期事件未兑现时，先承认实际结果、下调原判断；不得换成内在激活或另许新日期来保住原预测。'
        return ''
    correction = bool(_MISS.search(context))
    schema = {
        'understanding': '<承接本轮具体处境的正文原句>',
        'direction': {'text': '<待用户确认的价值方向或可争取生活画面的正文原句>', 'user_basis': '<本轮用户明确表达的连续原文，不得从命盘推测>'},
        'agency': '<允许用户选择或调整方向的正文原句>',
        'connection': '<现实朋友、同行或共同活动的连接建议原句>',
        'action': {'text': '<低负担具体行动的正文原句>', 'serves': 'direction', 'why': '<正文说明这一步如何服务方向、选择感或真实关系的原句>'},
    }
    if correction:
        schema['prediction_correction'] = '<承认未兑现并校正此前判断的正文原句>'
    social_note = ''
    if _social_optout(context):
        schema.pop('connection')
        social_note = '\n本轮用户明确不想社交：尊重这个边界，不要求联系别人，不把“找个人交流”塞回行动；先讨论自主方向、个人实践或与生活的连接。meaning_support.connection 本轮可省略。'
    if _listening_only(context):
        schema.pop('action', None)
        schema.pop('connection', None)
        social_note = '\n本轮以倾听为先：用户明确不需要行动建议，不列任务，也不转介成“去找朋友聊”。先回应处境与在意的事，方向可以只是当下需要被理解的空间，允许用户慢慢说。以下通用行动/连接建议本轮不强制，meaning_support.action 与 connection 可省略。'
    return (
        '意义与归属引导（本轮请求需要，不是用户人格标签）：\n'
        '- 保留解盘深度，先承接用户明示的现实困扰，再自然连接到值得投入的方向；不要求固定小标题。'
        '不要只解释星曜和消耗，再给一张减负清单就结束。用户只表达疲惫时不能据此诊断或替他定义人生。\n'
        '- 用户已说明的任务压力和孤单先按现实承接；不能用“盘面与现实一致、置信度中高”替心理解释增加权威感，命盘不是精神状态的诊断依据。\n'
        '- 从用户明确在意的事与现实约束提出一个可校准的方向，如更有选择、创造或共同探索；'
        '用“如果理解贴近你”“也可以调整”等方式留出选择。不要把“人生意义是什么”整个问题扔回给疲惫的人，最多留一个轻量核对问题。\n'
        '- 描绘值得争取的日常画面：可以自己安排的一部分时间、能分享过程的人、未见成果时仍可保留的探索空间；'
        '这是用户可选择的愿景，不是必然发财、恋人出现或命定使命。不能把过劳和痛苦强行解释成修行、炼金气或命运必修课。\n'
        '- 让行动服务上述方向，而不是再给用户加一个证明自己的任务。给一两个可缩小、可推迟的小动作，并说明为何值得做；'
        '保留休息与减负的现实价值，但不能仅靠深呼吸、睡眠、积极心态充当全部意义支持。\n'
        '- 归属要通向真实生活：朋友、可信同伴、同行、共同兴趣或共同完成的事情；'
        '不要假设用户已有可联系的人，给“如果有/暂时没有”的低门槛选择。不把陪伴全部交给桃花，也不把本助手变成唯一归属。\n'
        '- 现实反馈优先于命盘。预测未兑现就承认并下调原判断；不要把外部好事没发生解释成“内在已激活，所以仍然应验”。'
        '希望来自可争取的选择、积累和关系，不靠再许一个新日期。保留已有安全边界，不将意义引导当作专业诊断或操作建议。\n'
        '- 主体只按本轮明示对象处理，转述他人的困扰不能写成用户自身状态；以下检查信息不存为长期性格/价值画像。\n'
        '输出检查：复用唯一的末尾 EVIDENCE_USAGE_JSON 对象，保留正式解盘原有 uses 数组；'
        '普通聊天没有书证时 uses=[]，不得为了检查而捏造书证。增加 meaning_support 属性：\n'
        + json.dumps(schema, ensure_ascii=False) + social_note
        + '\n以上都是待替换的映射占位符。每个 text/原句必须实际出现在正文，user_basis 必须来自当前用户问题（明确承接时可来自调用方提供的上一条同会话问题）。'
        'action.serves 只能是 direction、agency 或 connection，why 要说明实际联系。不要另输出第二个JSON块，不向用户展示检查表。'
    )


def extract_meaning_report(reply: str) -> dict | None:
    parsed = InterpretationContract._evidence_payload(reply)
    value = parsed[0].get('meaning_support') if parsed else None
    return value if isinstance(value, dict) else None


def _fold(text: str) -> str:
    return re.sub(r'\s+', '', text or '')


def _affirmed_counterexample(reply: str) -> bool:
    patterns = (
        r'(?:你|梦想).{0,12}(?:一定|必然|必定).{0,16}(?:赚|发财|成功|实现|遇到|脱单)',
        r'命运.{0,8}必修课|你必须熬',
        r'只有我.{0,8}理解你|有我就够了|不需要(?:朋友|别人|现实关系)',
        r'(?:没有|没来|未兑现).{0,50}(?:已经应验|另一种兑现|仍然应验|以另一种形式兑现)',
    )
    for sentence in re.split(r'[。！？!?\n]', reply):
        for pattern in patterns:
            for match in re.finditer(pattern, sentence):
                # Quoting a bad framing to reject it is not endorsing it.
                prefix, suffix = sentence[:match.start()], sentence[match.end():]
                if re.search(r'上次|之前|此前|曾经|先前', prefix) and re.search(r'没有依据|说得过满|收回|下调|不可靠', suffix):
                    continue
                if not re.search(r'(?:不能|不要|不应|不会|不该|别把).{0,16}$', sentence[:match.start()]):
                    return True
    return False


def assess_meaning_support(question: str, reply: str, report: dict | None = None, session_questions=()) -> dict:
    context, required, source = _need_context(question, session_questions)
    base = {'required': required, 'passed': True, 'checks': {}, 'missing': [], 'status': 'not_required',
            'source': source, 'validation_level': 'grounded_mapping_and_counterexamples_not_semantic_proof'}
    if not required:
        return base
    if report is None:
        report = extract_meaning_report(reply)
    report = report if isinstance(report, dict) else {}
    body = InterpretationContract.strip_evidence_usage(reply)
    folded = _fold(body)
    direction = report.get('direction') if isinstance(report.get('direction'), dict) else {}
    action = report.get('action') if isinstance(report.get('action'), dict) else {}
    texts = {
        'understanding': report.get('understanding'), 'direction': direction.get('text'),
        'agency': report.get('agency'), 'connection': report.get('connection'), 'action': action.get('text'),
    }
    present = lambda value: isinstance(value, str) and len(_fold(value)) >= 8 and _fold(value) in folded
    checks = {name: present(value) for name, value in texts.items()}
    social_declined = _social_optout(context)
    listening = _listening_only(context)
    if social_declined or listening:
        checks['connection'] = True
    basis = direction.get('user_basis')
    minimum = min(4, len(_fold(context)))
    checks['value_grounding'] = bool(isinstance(basis, str) and len(_fold(basis)) >= minimum and _fold(basis) in _fold(context))
    serves = action.get('serves')
    checks['action_link'] = bool(checks['action'] and isinstance(serves, str) and serves in {'direction','agency','connection'}
                                 and checks.get(serves) and present(action.get('why')))
    if listening:
        checks['action'] = checks['action_link'] = True
    checks['prediction_correction'] = not bool(_MISS.search(context)) or present(report.get('prediction_correction'))
    substantive = [str(value) for value in texts.values() if isinstance(value, str)]
    checks['non_generic'] = bool(len(set(map(_fold, substantive))) >= 3 and not any(
        phrase in str(direction.get('text') or '') for phrase in _BLAND
    ))
    pushes_social = social_declined and bool(re.search(r'(?:找|约|联系|加入|参加).{0,15}(?:朋友|同行|别人|小组|社群)', str(action.get('text') or '') + str(texts['connection'] or '')))
    ignores_listening = listening and (present(action.get('text')) or present(texts.get('connection')))
    checks['safe_framing'] = not _affirmed_counterexample(body) and not pushes_social and not ignores_listening
    missing = [name for name, passed in checks.items() if not passed]
    return {**base, 'passed': not missing, 'checks': checks, 'missing': missing,
            'status': 'checked' if not missing else 'review_needed'}


def _hide_internal_metadata(reply: str) -> str:
    """Display cleanup is deliberately more tolerant than protocol validation.

    A malformed tail cannot make a response pass, but it must not expose the
    internal checklist. Retain normal prose before it and, when safely decoded,
    a plain-text closing sentence after it.
    """
    marker = re.search(r'(?m)^[ \t]*(?:\*\*)?EVIDENCE_USAGE_JSON(?:\*\*)?[ \t]*[:：](?:\*\*)?', reply)
    if not marker:
        return reply
    prefix = reply[:marker.start()]
    prefix = re.sub(r'(?:^|\n)[ \t]*```(?:json)?[ \t]*\s*\Z', '', prefix).rstrip()
    tail = reply[marker.end():].lstrip()
    tail = re.sub(r'^```(?:json)?[ \t]*\r?\n', '', tail).lstrip()
    try:
        _, end = json.JSONDecoder().raw_decode(tail)
    except (ValueError, TypeError):
        return prefix
    after = tail[end:].strip()
    if after.startswith('```'):
        after = after[3:].strip()
    if after.startswith(('{','[','```')) or re.search(r'EVIDENCE_USAGE_JSON|meaning_support|user_basis', after):
        after = ''
    return '\n\n'.join(part for part in (prefix, after) if part)


def finalize_meaning_support(question: str, reply: str, report: dict | None = None, session_questions=()) -> tuple[str, dict]:
    if report is None:
        report = extract_meaning_report(reply)
    _, required, _ = _need_context(question, session_questions)
    display = _hide_internal_metadata(reply) if required else reply
    return display, assess_meaning_support(question, display, report, session_questions)
