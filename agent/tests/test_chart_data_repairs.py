import json
from pathlib import Path
from types import SimpleNamespace

from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.divination_snapshot import _compress_aspect_windows


def test_bazi_script_resolves_current_partition_without_old_global_skill(tmp_path, monkeypatch):
    home = tmp_path/'home'
    script = home/'.willfate'/'skills'/'bazi-analysis'/'scripts'/'bazi_chart.py'
    script.parent.mkdir(parents=True)
    script.write_text('# fixture',encoding='utf-8')
    monkeypatch.setattr(Path,'home',lambda:home)
    monkeypatch.delenv('DESTINY_BAZI_SCRIPT',raising=False)
    called=[]
    def run(cmd, **kwargs):
        called.append(cmd)
        return SimpleNamespace(returncode=0,stdout=json.dumps({'pillars':{},'yun':{}}),stderr='')
    monkeypatch.setattr('fortune_agents.orchestrator.subprocess.run',run)
    system=object.__new__(DestinyStudioAgentSystem)
    result=system._generate_bazi_chart({'gender':'女','gregorian_birth':'2000-08-16 03:30'},allow_cache=False,persist_cache=False)
    assert result['ok']
    assert called[0][1] == str(script)


def test_bazi_prompt_keeps_hidden_stems_and_gods_but_not_weak_yongshen_as_fact():
    payload={'pillars':{'month':{'ganzhi':'甲申','hide_gan':['庚','壬','戊'],'shishen_gan':'偏印','shishen_zhi':['偏财','七杀','食神']}},
             'yong_ji_shen':{'yongshen':['火'],'reason':'one-season-rule'},'yun':{}}
    preview=json.loads(DestinyStudioAgentSystem._chart_preview(payload))
    assert preview.get('pillar_details',{}).get('month',{}).get('hide_gan') == ['庚','壬','戊']
    assert 'one-season-rule' not in json.dumps(preview)


def test_exact_zero_orb_is_peak_and_not_missing():
    rows=[{'date':date,'summary':{'完整相位矩阵':{'流运':[{'起点':'土星','终点':'土星','相位':'合相','容许度':orb}]}}}
          for date,orb in [('2031-01-01',0.2),('2031-01-02',0.0),('2031-01-03',0.1)]]
    result=_compress_aspect_windows(rows,'daily')
    assert result[0]['最小容许度'] == 0
    assert result[0]['最紧密日期'] == '2031-01-02'


def test_project_local_adapter_is_used_without_modifying_vendor_entry(tmp_path, monkeypatch):
    import fortune_agents.chart_runtime as runtime
    versions={'taibu-mcp':'3.5.0','taibu-core':'3.5.0','iztro':'2.6.1'}
    entry=str(tmp_path/'node_modules'/'taibu-mcp'/'dist'/'index.js')
    wrapper=tmp_path/'willfate-mcp.mjs'; wrapper.write_text('// fixture',encoding='utf-8')
    monkeypatch.setattr(runtime,'inspect_chart_runtime',lambda *a,**k:{'versions':versions,'paths':{'taibu-mcp':entry}})
    selected=runtime.resolve_chart_runtime(tmp_path)
    assert selected.args == [str(wrapper)]
    assert selected.engine_versions['willfate-astrology']=='1'
