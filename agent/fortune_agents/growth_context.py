"""Use an account's existing natal baseline for reflective, practical coaching."""
from __future__ import annotations

import json
import re

from .book_relevance import formal_question
from .confirmed_charts import CONFIRMED_CHART_PROFILE_KEY, compact_confirmed_chart_for_context


def build_growth_context(question: str, profile: dict, *, response_mode: str, own_profile: bool) -> tuple[str, dict]:
    metadata = {'included': False, 'chart_source': '', 'dynamic_charts_requested': False}
    current = formal_question(question)
    if response_mode != 'chat' or not own_profile:
        return '', metadata
    if re.search(r'(?:不用|不要|不参考|别用|不结合).{0,8}(?:命盘|命理|八字|星盘|算命)', current):
        return '', metadata
    if not any(word in current for word in ('提升', '改进', '改善', '成长', '拖延', '执行力', '自律', '习惯', '沟通', '复盘', '学习方法', '职业规划', '专注', '效率', '内耗', '自我', '突破', '目标', '做决定', '压力')):
        return '', metadata
    baseline = {}
    if str(profile.get('bazi') or '').strip():
        baseline['bazi'] = str(profile['bazi'])[:160]
    confirmed = compact_confirmed_chart_for_context(profile.get(CONFIRMED_CHART_PROFILE_KEY))
    for system in ('bazi', 'ziwei', 'astrology'):
        section = confirmed.get(system) or {}
        if str(section.get('status') or '').startswith('confirmed'):
            baseline[system] = {key: value for key, value in section.items() if key not in {'source_memory_ids', 'legacy_unparsed_memory_ids'}}
    if not baseline:
        return '', metadata
    metadata.update(included=True, chart_source='existing_natal_profile')
    return (
        '普通对话的自我提升背景（仅当前主体的既有本命资料，不改变为算命模式）：\n'
        + json.dumps(baseline, ensure_ascii=False)[:3600]
        + '\n使用规则：先理解用户现实目标、经历、资源和已明确的偏好，再把命盘当作提出自检问题的象征性视角。'
        '命盘不能证明人格、能力、心理状态、疾病或未来事实，相关倾向只是假设；有现实反馈冲突时以现实反馈为准。'
        '不要泛泛罗列命理术语或要求切换算命模式；可从学习习惯、行动阻力、沟通方式、压力应对中选择与本轮最相关的角度。'
        '给出少量可执行行动、一个可观察的进步指标及复盘方式；不把尚未验证的推断存成用户事实。'
        '不为普通成长建议重排流年流月流日，不推断其他账号信息。用户不认可某种解释时立即调整。',
        metadata,
    )
