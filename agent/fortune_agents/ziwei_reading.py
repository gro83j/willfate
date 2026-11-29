"""Pure, bounded reading guidance and retrieval terms for computed Ziwei views.

No chart calculation, evidence adjudication, retrieval or model invocation lives
here. The caller supplies the current snapshot and applies existing coverage.
"""
from __future__ import annotations

import re


_PALACES = ('命', '兄弟', '夫妻', '子女', '财帛', '疾厄', '迁移', '交友',
            '官禄', '田宅', '福德', '父母')
_TOPICS = (
    ('夫妻宫', '伴侣关系', ('婚', '恋', '桃花', '伴侣', '配偶', '另一半', '夫妻', '对象', '相处')),
    ('官禄宫', '事业', ('事业', '工作', '职业', '升职', '求职', '跳槽', '创业', '官禄')),
    ('财帛宫', '财运', ('财', '收入', '赚钱', '资产', '负债')),
    ('父母宫', '家庭', ('父母', '家庭', '父亲', '母亲')),
    ('子女宫', '子女', ('孩子', '子女', '亲子')),
    ('福德宫', '精神需求', ('迷茫', '意义', '福德', '精神', '内耗')),
    ('田宅宫', '居住', ('田宅', '住房', '居住', '房产')),
    ('迁移宫', '迁移', ('迁移', '出行', '外地', '搬迁')),
    ('交友宫', '人际', ('交友', '朋友', '人际', '社交')),
    ('兄弟宫', '手足', ('兄弟', '姐妹', '手足')),
    ('疾厄宫', '健康', ('疾厄', '健康')),
    ('命宫', '自我', ('命宫', '性格', '自我')),
)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _rows(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _palace(value):
    if not isinstance(value, str):
        return ''
    name = value.strip().replace('宮', '宫').removesuffix('宫')
    return name + '宫' if name in _PALACES else ''


def _index(row):
    return type(row.get('index')) is int and 0 <= row['index'] < 12


def _views(snapshot):
    tools = _dict(_dict(snapshot).get('tools'))
    participating = 'ziwei_horoscope' in tools or 'ziwei_analysis' in tools
    summary = _dict(_dict(tools.get('ziwei_analysis')).get('summary'))
    if summary.get('status') not in ('ready', 'partial'):
        return participating, summary, [], []
    traditional = []
    for row in _rows(summary.get('traditional')):
        palace = _dict(row.get('palace'))
        if _palace(row.get('anchor')) == _palace(palace.get('name')) and _palace(palace.get('name')) and _index(palace):
            traditional.append(row)
    derived = []
    for row in _rows(summary.get('derived')):
        if not _palace(row.get('anchor')) or row.get('depth', 1) != 1:
            continue
        mappings = [m for m in _rows(row.get('mappings'))
                    if _palace(m.get('relative_palace')) and _palace(m.get('natal_palace')) and _index(m)]
        if mappings:
            derived.append({**row, 'mappings': mappings})
    return participating, summary, traditional, derived


def _focus(question, traditional, derived):
    # Only recognized topic words leave this boundary, never the raw question.
    text = question if isinstance(question, str) else ''
    topics = [(palace, label) for palace, label, words in _TOPICS if any(w in text for w in words)]
    wanted = {p for p, _ in topics}
    available = {_palace(row.get('anchor')) for row in traditional + derived}
    anchors = wanted & available
    selected_topics = {row.get('topic') for row in traditional if _palace(row.get('anchor')) in anchors}
    anchors |= {_palace(row.get('anchor')) for row in derived if row.get('topic') in selected_topics}
    if wanted and not anchors:
        # A relative role can be relevant even when it is not an origin anchor.
        anchors = {_palace(row.get('anchor')) for row in derived
                   if any(_palace(m.get('relative_palace')) in wanted for m in row['mappings'])}
    if not wanted:
        anchors = available
    return ([r for r in traditional if _palace(r.get('anchor')) in anchors],
            [r for r in derived if _palace(r.get('anchor')) in anchors], topics)


def _stars(value):
    # Names must be short atomic labels, not a serialized chart or commentary.
    names = []
    for row in _rows(value):
        name = row.get('name')
        if isinstance(name, str) and re.fullmatch(r'[\u3400-\u9fff]{1,8}', name) and name not in names:
            names.append(name)
    return names[:3]


def _flights(summary):
    return [row for row in _rows(summary.get('flying_stars'))
            if row.get('ok') is not False and _palace(row.get('source'))
            and _palace(row.get('target')) and row.get('mutagen') in ('禄', '权', '科', '忌')
            and _stars([{'name': row.get('star')}]) and row.get('scope') == 'origin_palace_stem']


def build_ziwei_reading_guidance(snapshot: dict | None) -> str:
    """Return scoped prompt instructions, never a generated fortune or verdict."""
    participating, summary, traditional, derived = _views(snapshot)
    if not participating:
        return ''
    if not traditional and not derived:
        return ('本轮紫微已参与，但分析数据缺失、无效或不可用；只说明不可用，不编造原宫星曜、'
                '转宫映射或飞星结论，不用旧数据补齐。不影响其它术数及既有意义引导。')

    selected_t, selected_d, _ = _focus(_dict(snapshot).get('question'), traditional, derived)
    anchors = list(dict.fromkeys(_palace(r.get('anchor')) for r in selected_t + selected_d))
    focus = ('本轮重点为' + '、'.join(anchors) + '，只取与当前问题相关的星曜和映射。') if anchors else (
        '现有视角未匹配当前问题时，只说明相关数据不足，不套用无关宫位。')
    gaps = ''
    if not traditional:
        gaps += '传统原宫数据不可用，不补造；'
    if not derived:
        gaps += '转宫映射不可用，不补算；'
    warnings = summary.get('warnings')
    failed_flight = any(isinstance(w, str) and '飞星' in w and
                        any(term in w for term in ('失败', '不可用', '缺失', '异常'))
                        for w in (warnings if isinstance(warnings, list) else []))
    failed_flight = failed_flight or any(r.get('ok') is False for r in _rows(summary.get('flying_stars')))
    if failed_flight:
        gaps += '飞星查询本轮失败或不可用，保留可用原宫和已计算映射，不编造飞星；'
    elif not _flights(summary):
        gaps += '本轮无可用飞星结果，不推断飞星；'
    if summary.get('status') == 'partial':
        gaps += '数据仅部分可用，warnings只作限制说明，不作命理依据；'

    return (
        '紫微解读先传统原宫位，再以单层转宫补充，最后综合回应当前问题；'
        + focus + gaps +
        '建议简洁两段或自然递进，不强制固定冗长标题。原宫与转宫同源，不是独立佐证，'
        '不能重复计权，不重复刷结论；不重算星位，不多层递归。转宫不等同另一个人的真实出生盘，'
        '不能凭象意确认未来配偶的身份、职业或外貌。\n\n'
        '实际应用至少一条本轮紫微相关书证，说明原文依据如何适用于当前盘面，而非只罗列书名。'
        '缺少转宫书证时只解释映射，不作有书证支持的推断；本轮没有合适书证则明示不足，不伪造引用。'
        '以当前配置与本轮书证为准，不混用不同四化流派；飞星仅用本轮已计算结果及其scope。'
        '动态结论受既有coverage约束，不能用转宫、书证或静态飞星绕过应期门槛；'
        '窄日期窗口仍须coverage.timing.precise_window_supported为true及既有书证应用条件，'
        '满足也只作条件性说明。保留既有意义引导，贴合用户当前处境，不以命理替代真实经历或重复安慰。'
    )


def ziwei_book_queries(question: str, snapshot: dict | None) -> list[str]:
    """Extract at most four short supplementary queries from usable current data."""
    participating, summary, traditional, derived = _views(snapshot)
    if not participating or not (traditional or derived):
        return []
    traditional, derived, topics = _focus(question, traditional, derived)
    wanted = {p for p, _ in topics}
    labels = [label for _, label in topics][:2]
    candidates = []
    # Interleave perspectives so a full traditional list cannot crowd out mapping.
    anchors = list(dict.fromkeys(_palace(r.get('anchor')) for r in traditional + derived))
    for anchor in anchors:
        for row in traditional:
            if _palace(row.get('anchor')) == anchor:
                candidates.append(['紫微斗数', anchor, *labels, *_stars(row['palace'].get('stars'))])
                break
        for row in derived:
            if _palace(row.get('anchor')) != anchor:
                continue
            mappings = sorted(row['mappings'], key=lambda m: _palace(m.get('relative_palace')) not in wanted)
            for mapping in mappings[:1]:
                candidates.append(['紫微斗数', '宫位转换', anchor,
                                   _palace(mapping.get('relative_palace')), '本命',
                                   _palace(mapping.get('natal_palace')), *_stars(mapping.get('stars'))])
        for flight in _flights(summary):
            if _palace(flight.get('source')) == anchor:
                candidates.append(['紫微斗数', '宫干飞星', anchor, _palace(flight['target']),
                                   flight['star'], '化' + flight['mutagen']])
                break
    queries = []
    for parts in candidates:
        query = ' '.join(dict.fromkeys(part for part in parts if part))
        if query not in queries:
            queries.append(query)
        if len(queries) == 4:
            break
    return queries
