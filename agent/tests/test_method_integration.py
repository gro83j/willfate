from copy import deepcopy
from datetime import datetime
from zoneinfo import ZoneInfo
import json

import pytest

import fortune_agents.divination_snapshot as ds
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.reading_evidence import chart_fact_text, snapshot_context_text
from fortune_agents.book_relevance import query_terms, requested_domains, formal_question
from test_bazi_reasoning import _dated_chart
from test_astrology_reasoning import natal_fixture, profile_fixture
from test_dynamic_chart_evidence import _mock_chart_runtime


def test_bazi_reasoning_reaches_facts_guidance_and_lexical_query_without_cache_mutation():
    chart={'ok':True,'payload':_dated_chart(),'preview':'old preview'}
    before=deepcopy(chart)
    fn=getattr(DestinyStudioAgentSystem,'_with_bazi_reasoning',None)
    assert callable(fn), 'Bazi reasoning not wired to the request'
    result=fn(chart,'八字看2031年事业',{'forecast':{'start_date':'2031-06-10','end_date':'2031-06-10','sample_dates':['2031-06-10']}})
    assert chart==before
    assert result['reasoning']['coverage']['natal']
    assert result['reasoning']['timing']['samples'][0]['date']=='2031-06-10'
    assert '2031-06-10' in chart_fact_text(result,None)
    query=DestinyStudioAgentSystem._reading_retrieval_query('八字看事业',chart_block=result)
    terms,_,topics=query_terms(query)
    assert '调候' in terms and '救应' in terms
    assert topics==['事业'] and requested_domains(query)=={'bazi'}
    assert '2000-01-01' not in query


def test_astrology_reasoning_is_built_inside_existing_mcp_request(monkeypatch):
    _mock_chart_runtime(monkeypatch)
    natal=natal_fixture()
    calls=[]
    def raw(client,name,args):
        calls.append(name)
        assert name=='astrology'
        return {**natal,'扩展信息':{'宫位宫头':natal['宫位宫头'], '完整相位矩阵':natal['完整相位矩阵']}},''
    monkeypatch.setattr(ds,'_call_tool_raw',raw)
    snap=ds.build_divination_snapshot('用西占宫主星和年小限看婚恋',profile_fixture(),moment=datetime(2030,6,16,tzinfo=ZoneInfo('Asia/Shanghai')),_auto_repair_allowed=False)
    a=snap['tools'].get('astrology_analysis',{}).get('summary',{})
    assert a.get('rulership',{}).get('houses'), 'structured Western reasoning not in snapshot'
    assert a['profections']['periods']
    text=snapshot_context_text(snap)
    assert 'astrology_reading_guidance' in text and 'Placidus' in text
    assert 'rulership' in chart_fact_text(None,snap)
    query=DestinyStudioAgentSystem._reading_retrieval_query('用西占看婚恋',divination=snap)
    assert '宫主星' in query_terms(query)[0]
    assert requested_domains(query)=={'astrology'}
    assert calls==['astrology']


def test_backend_reasoning_context_does_not_become_user_intent():
    assert formal_question('八字看事业\n八字推演上下文:\n婚姻 迷茫')=='八字看事业'


def test_explicit_western_request_does_not_force_a_bazi_interpretation():
    chart={'ok':True,'payload':_dated_chart(),'preview':'test'}
    result=DestinyStudioAgentSystem._with_bazi_reasoning(chart,'只用西占看婚恋')
    assert 'reasoning' not in result


@pytest.mark.parametrize('question',['用次限看成长','太阳返照看看事业','西占年小限'])
def test_western_method_names_route_without_requiring_user_to_name_a_tool(question):
    assert ds.needs_divination_snapshot(question)
    assert 'astrology' in ds._selected_tools(question)
