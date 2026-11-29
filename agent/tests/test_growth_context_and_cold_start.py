from pathlib import Path
from types import SimpleNamespace

import pytest

from fortune_agents import orchestrator
from fortune_agents.confirmed_charts import CONFIRMED_CHART_PROFILE_KEY


def test_startup_does_not_probe_external_services(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail('constructor must not run connectivity diagnostics')
    stub = SimpleNamespace(conn=None, client=None, health=forbidden, health_check=forbidden, init_schema=lambda: None)
    for name in ['MemoryDB', 'HybridRetriever', 'Mem0OptionalAdapter', 'UserContextPackBuilder', 'GraphitiTemporalAdapter', 'PersonalizationEvaluator', 'LangfuseTraceAdapter', 'VisionAgent', 'LLMAnswerer', 'ChartVerifier', 'BookVectorClient', 'GraphMemoryWriter', 'GraphContextBuilder']:
        monkeypatch.setattr(orchestrator, name, lambda *a, **kw: stub)
    events = []
    monkeypatch.setattr(orchestrator, 'SessionLogger', lambda *a: SimpleNamespace(on_startup=events.append))
    monkeypatch.setattr(orchestrator.DestinyStudioAgentSystem, '_graph_health_with_impact', forbidden)
    settings = SimpleNamespace(memory_db_path=tmp_path/'m.db', book_db_path=tmp_path/'b.db', memory_dir=tmp_path, db_path=tmp_path/'m.db', legacy_db_path=tmp_path/'l.db', books_dir=tmp_path)
    orchestrator.DestinyStudioAgentSystem(settings)
    assert events


def test_growth_context_uses_only_supplied_own_profile_and_actionable_boundaries():
    from fortune_agents.growth_context import build_growth_context
    profile = {'profile_id': 'user:002', 'bazi': '甲子 乙丑 丙寅 丁卯', CONFIRMED_CHART_PROFILE_KEY: {'status': 'confirmed', 'ziwei': {'status': 'confirmed_legacy_facts', 'summary': '命宫结构测试'}, 'astrology': {'status': 'confirmed_legacy_facts', 'placements': [{'planet':'Sun', 'sign':'Aries'}]}}}
    prompt, metadata = build_growth_context('我总是拖延，怎么提高执行力', profile, response_mode='chat', own_profile=True)
    assert '甲子' in prompt and '命宫结构测试' in prompt
    assert '假设' in prompt and '现实反馈' in prompt and '行动' in prompt
    assert metadata['included'] and metadata['chart_source'] == 'existing_natal_profile'
    assert not build_growth_context('我总是拖延', profile, response_mode='chat', own_profile=False)[0]
    assert not build_growth_context('今天几号', profile, response_mode='chat', own_profile=True)[0]
    assert not build_growth_context('不要用命盘，帮我改善拖延', profile, response_mode='chat', own_profile=True)[0]


def test_growth_without_chart_never_borrows_primary_or_blocks_advice():
    from fortune_agents.growth_context import build_growth_context
    prompt, metadata = build_growth_context('如何提升沟通能力', {}, response_mode='chat', own_profile=True)
    assert not metadata['included']
    assert '出生' not in prompt and 'primary' not in prompt


def test_growth_guidance_survives_existing_profile_context_in_final_prompt():
    from fortune_agents.llm_agent import LLMAnswerer
    from fortune_agents.growth_context import build_growth_context
    guidance, _ = build_growth_context('如何提升执行力', {'bazi':'甲子 乙丑 丙寅 丁卯'}, response_mode='chat', own_profile=True)
    prompt = LLMAnswerer._build_prompt('如何提升执行力', [], response_mode='chat', user_context='已有现实经历。' * 500 + '\n' + guidance)
    assert '相关倾向只是假设' in prompt
    assert '少量可执行行动' in prompt
