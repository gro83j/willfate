"""Request-local BaZi facts and falsifiable traditional reading candidates.

No models, retrieval, filesystem, cache, score, or final favourable-element
verdict. Candidate rules are questions for evidence-backed interpretation,
not certified classical quotations or predictions.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from itertools import combinations


_GAN = "甲乙丙丁戊己庚辛壬癸"
_ZHI = "子丑寅卯辰巳午未申酉戌亥"
_KEYS = ("year", "month", "day", "time")
_HIDDEN = dict(zip(_ZHI, (("癸",), ("己", "癸", "辛"), ("甲", "丙", "戊"),
                         ("乙",), ("戊", "乙", "癸"), ("丙", "戊", "庚"),
                         ("丁", "己"), ("己", "丁", "乙"), ("庚", "壬", "戊"),
                         ("辛",), ("戊", "辛", "丁"), ("壬", "甲"))))
_CYCLE = tuple(_GAN[i % 10] + _ZHI[i % 12] for i in range(60))
_PAIR_RULES = {
    "干合": ("甲己", "乙庚", "丙辛", "丁壬", "戊癸"),
    "六合": ("子丑", "寅亥", "卯戌", "辰酉", "巳申", "午未"),
    "冲": ("子午", "丑未", "寅申", "卯酉", "辰戌", "巳亥"),
    "害": ("子未", "丑午", "寅巳", "卯辰", "申亥", "酉戌"),
    "刑": ("子卯",),
}
_MONTH_CLIMATE = {
    "寅": "初春余寒，暖意与湿润是否并存", "卯": "仲春木气舒展，寒暖与润燥是否适中",
    "辰": "暮春湿土，水是否壅滞而暖气不足", "巳": "初夏渐热，燥与润是否失衡",
    "午": "盛夏热燥，润源是否受损", "未": "季夏燥土，湿润是否能落实",
    "申": "初秋凉燥，火候与润源是否相济", "酉": "仲秋凉燥，是否需暖润而非只见金",
    "戌": "深秋燥土，寒燥是否叠加", "亥": "初冬寒湿，暖源是否可用",
    "子": "仲冬寒水，暖源是否有根且不被制", "丑": "季冬寒湿土，解冻与疏通是否具备",
}
# Per-day-stem inquiry axes; deliberately not a table of final 用神.
_DAY_AXES = {
    "甲": ("丙", "癸", "庚", "阳木的暖润与修整能否兼顾"),
    "乙": ("丙", "癸", "甲", "阴木的暖润与依附能否落实"),
    "丙": ("壬", "甲", "癸", "阳火的水火相济与燃料是否相容"),
    "丁": ("甲", "庚", "丙", "阴火的引燃、劈甲及暖局是否各有条件"),
    "戊": ("丙", "癸", "甲", "厚土的暖润与疏通是否相容"),
    "己": ("丙", "癸", "甲", "田土的暖润是否适度，疏土是否过度"),
    "庚": ("丁", "壬", "甲", "阳金火炼与水润是否冲突"),
    "辛": ("壬", "丙", "己", "阴金淘洗与暖局是否相容，是否土重埋金"),
    "壬": ("丙", "戊", "甲", "阳水解寒、堤防与泄流能否形成路径"),
    "癸": ("丙", "辛", "甲", "阴水解寒、源头与泄秀是否各得其位"),
}


def _god(day: str, gan: str) -> str:
    d, g = _GAN.index(day), _GAN.index(gan)
    delta, same = (g // 2 - d // 2) % 5, d % 2 == g % 2
    return (("比肩", "劫财"), ("食神", "伤官"), ("偏财", "正财"),
            ("七杀", "正官"), ("偏印", "正印"))[delta][0 if same else 1]


def _node(gan: str, facts: dict) -> dict:
    sources = [item["source"] for item in facts["stems"] + facts["hidden_stems"]
               if item["gan"] == gan]
    return {"gan": gan, "shishen": _god(facts["day_master"], gan),
            "present": bool(sources), "sources": sources,
            "exposed_at": [item["pillar"] for item in facts["stems"] if item["gan"] == gan]}


def _relation(kind: str, entries: tuple, chars: list[str]) -> dict:
    combination = kind in ("干合", "六合", "三合", "三会")
    return {"kind": kind, "positions": [item[0] for item in entries], "characters": chars,
            "transformation": "unproven" if combination else "not_applicable",
            "conditions": (["仅记录组合；需核月令助化、化神透根、争合及冲破，不能据有合即断成化"]
                           if combination else ["关系存在不等于发生事件；需核位置、制约与本轮触发"])}


def _relations(entries: list[tuple[str, str]]) -> list[dict]:
    result = []
    for a, b in combinations(entries, 2):
        for kind, pairs in _PAIR_RULES.items():
            offset = 0 if kind == "干合" else 1
            chars = [a[1][offset], b[1][offset]]
            if any(set(chars) == set(pair) for pair in pairs):
                result.append(_relation(kind, (a, b), chars))
        if a[1][1] == b[1][1] and a[1][1] in "辰午酉亥":
            result.append(_relation("自刑", (a, b), [a[1][1], b[1][1]]))
        for group in ("寅巳申", "丑戌未"):
            if a[1][1] != b[1][1] and {a[1][1], b[1][1]} <= set(group):
                item = _relation("刑支相见", (a, b), [a[1][1], b[1][1]])
                item["conditions"] = [f"{group}刑组部分相见；两支是否论刑须核流派，不能冒充三刑齐备"]
                result.append(item)
    for triple in combinations(entries, 3):
        chars = [item[1][1] for item in triple]
        for kind, groups in (("三合", ("申子辰", "亥卯未", "寅午戌", "巳酉丑")),
                             ("三会", ("寅卯辰", "巳午未", "申酉戌", "亥子丑")),
                             ("三刑齐备", ("寅巳申", "丑戌未"))):
            if any(set(chars) == set(group) for group in groups):
                result.append(_relation(kind, triple, chars))
    return result


def _expand_confirmed_pillars(payload: dict) -> dict:
    """Read legacy confirmed ganzhi without mutating the user's stored chart.

    Stem, branch, hidden stems and ten gods are deterministic from the confirmed
    four pillars. Birth input/luck cycles/strength are not filled in here.
    Explicitly supplied conflicting values remain for _facts to reject.
    """
    if payload.get('profile_fact_only') is not True or not isinstance(payload.get('pillars'), dict):
        return payload
    result = deepcopy(payload)
    pillars = result['pillars']
    for key in _KEYS:
        item = pillars.get(key)
        if isinstance(item, str):
            item = pillars[key] = {'ganzhi': item}
        if not isinstance(item, dict) or item.get('ganzhi') not in _CYCLE:
            continue
        gz = item['ganzhi']
        item.setdefault('gan', gz[0])
        item.setdefault('zhi', gz[1])
        item.setdefault('hide_gan', list(_HIDDEN[gz[1]]))
    day = result.get('day_master')
    if day in _GAN:
        for item in pillars.values():
            if not isinstance(item, dict) or item.get('ganzhi') not in _CYCLE:
                continue
            item.setdefault('shishen_gan', _god(day, item['ganzhi'][0]))
            item.setdefault('shishen_zhi', [_god(day, gan) for gan in _HIDDEN[item['ganzhi'][1]]])
    result['_input_format'] = 'confirmed_compact'
    return result


def _facts(payload: dict, warnings: list[str]) -> dict:
    pillars = payload.get("pillars")
    if not isinstance(pillars, dict):
        raise ValueError("缺少有效四柱，停止条件推理")
    for key in _KEYS:
        item = pillars.get(key)
        if not isinstance(item, dict) or item.get("ganzhi") not in _CYCLE:
            raise ValueError(f"{key}柱缺失或干支无效")
        if item.get("gan") != item["ganzhi"][0] or item.get("zhi") != item["ganzhi"][1]:
            raise ValueError(f"{key}柱干支字段矛盾")
        hidden = item.get("hide_gan")
        expected = _HIDDEN[item["zhi"]]
        if (not isinstance(hidden, list) or len(hidden) != len(expected)
                or set(hidden) != set(expected) or hidden[0] != expected[0]):
            raise ValueError(f"{key}柱藏干缺失或与地支不符")
    day = payload.get("day_master")
    if day != pillars["day"]["gan"]:
        raise ValueError("日主与日柱不一致")
    stems, hidden = [], []
    for key in _KEYS:
        p = pillars[key]
        god = _god(day, p["gan"])
        supplied = p.get("shishen_gan")
        if supplied != god and not (key == "day" and supplied in ("日主", "日元")):
            warnings.append(f"{key}干十神与日干阴阳生克不一致，以校核值为准并保留输入")
        stems.append({"pillar": key, "gan": p["gan"], "shishen": god,
                      "input_shishen": supplied, "source": f"pillars.{key}.gan",
                      "roots": [{"pillar": k, "gan": p["gan"],
                                 "source": f"pillars.{k}.hide_gan[{pillars[k]['hide_gan'].index(p['gan'])}]"}
                                for k in _KEYS if p["gan"] in pillars[k]["hide_gan"]]})
        supplied_hidden = p.get("shishen_zhi")
        supplied_hidden = supplied_hidden if isinstance(supplied_hidden, list) else []
        for i, gan in enumerate(p["hide_gan"]):
            supplied_god = supplied_hidden[i] if i < len(supplied_hidden) else None
            if supplied_god != _god(day, gan):
                warnings.append(f"{key}藏干{gan}十神缺失或不一致，按日干校核")
            hidden.append({"pillar": key, "zhi": p["zhi"], "gan": gan, "order": i,
                           "shishen": _god(day, gan), "input_shishen": supplied_god,
                           "source": f"pillars.{key}.hide_gan[{i}]",
                           "exposed_at": [k for k in _KEYS if pillars[k]["gan"] == gan]})
    return {"day_master": day, "pillars": deepcopy(pillars), "stems": stems,
            "input_format": payload.get('_input_format', 'engine'),
            "hidden_stems": hidden,
            "month_command": {"zhi": pillars["month"]["zhi"], "source": "pillars.month.zhi",
                              "hidden": [deepcopy(h) for h in hidden if h["pillar"] == "month"],
                              "limit": "藏干次序不是出生当日司令天数；月令不是最终用神"},
            "relations": _relations([(k, pillars[k]["ganzhi"]) for k in _KEYS]),
            "strength": "undetermined", "strength_reason": "不按五行计数或短季节规则定强弱"}


def _structure(facts: dict) -> dict:
    candidates = []
    # Each recipe names the relevant roles; actual stems/locations are resolved
    # from this chart, including absence. No generic 'good/bad chart' score.
    recipes = {
        "食神": ("偏财", "偏印", "偏财", "食神生财", "枭印夺食"),
        "伤官": ("偏财", "正官", "正印", "伤官生财", "伤官见官"),
        "正官": ("正财", "伤官", "正印", "财官相生", "伤官损官"),
        "七杀": ("食神", "偏财", "正印", "食神制杀", "财滋杀而制化不足"),
        "正财": ("食神", "劫财", "正官", "食伤生财", "比劫争财"),
        "偏财": ("食神", "比肩", "七杀", "食伤生财", "比劫争财"),
        "正印": ("正官", "正财", "比肩", "官印相生", "财印相碍"),
        "偏印": ("七杀", "偏财", "比肩", "杀印相生", "财破印或枭食相碍"),
        "比肩": ("正官", "劫财", "食神", "建禄取财官食伤待核", "比劫争用"),
        "劫财": ("七杀", "比肩", "食神", "月劫制泄待核", "比劫争用"),
    }
    day = facts["day_master"]
    by_god = {_god(day, g): g for g in _GAN}
    for h in facts["month_command"]["hidden"]:
        support, threat, rescue, route, problem = recipes[h["shishen"]]
        nodes = {role: _node(by_god[god], facts)
                 for role, god in (("support", support), ("threat", threat), ("rescue", rescue))}
        def condition(role, text):
            n = nodes[role]
            return {"description": f"{n['gan']}({n['shishen']})：{text}",
                    "node": n, "status": "needs_review" if n["present"] else "missing"}
        candidates.append({
            "gan": h["gan"], "shishen": h["shishen"], "status": "candidate",
            "name": route, "basis": [h["source"]] + [f"pillars.{k}.gan" for k in h["exposed_at"]],
            "exposed_at": h["exposed_at"], "main_qi": h["order"] == 0,
            "establish_conditions": [condition("support", f"核{route}是否得透根、位置可作用及日主能承接；只藏未透不等于成格")],
            "break_conditions": [condition("threat", f"核{problem}是否实际发生，存在该字不等于已破格")],
            "rescue_conditions": [condition("rescue", "核制化救应是否有根、未受合绊冲伤且不另伤原有路径")],
        })
    candidates.sort(key=lambda c: (not bool(c["exposed_at"]), not c["main_qi"]))
    return {"candidates": candidates, "final_pattern": None,
            "limit": "月令藏干取候选；格局用神是成格作用点，不等于调候用神或扶抑喜用"}


def _seasonal(facts: dict) -> dict:
    day, month = facts["day_master"], facts["month_command"]["zhi"]
    a, b, c, axis = _DAY_AXES[day]
    # Cold/hot flags select inquiry priority, never favourable elements.
    climate_stems = ("丙", "丁") if month in "亥子丑寅" else (("壬", "癸") if month in "巳午未戌" else ())
    order = list(dict.fromkeys((a, b, c) + climate_stems))
    return {"day_master": day, "month_zhi": month,
            "questions": [f"{day}日{month}月：{_MONTH_CLIMATE[month]}？", f"{axis}？"],
            "candidates": [{**_node(g, facts), "status": "inquiry_candidate",
                            "condition": f"{day}日{month}月核{g}能否实际参与暖润/制泄；透藏根、合冲及与格局作用冲突须逐项复核"}
                           for g in order],
            "final_yongshen": None,
            "limit": "日干与节月的条件式检索方向，不是《穷通宝鉴》逐月原文或最终喜忌；需本轮真实书证校核"}


def _chains(facts: dict) -> dict:
    present = {i["gan"] for i in facts["stems"] + facts["hidden_stems"]}
    chains = []
    # Find actual controlling endpoints, then each polarity of the mediating
    # element. Missing mediators are explicit, not hallucinated natal assets.
    for left, right in combinations(_GAN, 2):
        if left not in present or right not in present:
            continue
        a, b = _GAN.index(left) // 2, _GAN.index(right) // 2
        if (b - a) % 5 == 2:
            controller, controlled, e = left, right, a
        elif (a - b) % 5 == 2:
            controller, controlled, e = right, left, b
        else:
            continue
        mediators = _GAN[((e + 1) % 5) * 2:((e + 1) % 5) * 2 + 2]
        for middle in mediators:
            nodes = [_node(g, facts) for g in (controller, middle, controlled)]
            chains.append({"name": f"{controller}→{middle}→{controlled}", "type": "通关候选",
                           "nodes": nodes, "status": "needs_review" if middle in present else "missing_bridge",
                           "conditions": [f"原局{controller}克{controlled}是否构成实际矛盾须核位置与根气",
                                          f"{middle}为转生路径候选：{'盘中有来源，仍须核透根可用' if middle in present else '原局未见，不能写成已有通关'}",
                                          "不得把同一藏干的通根、透出和此链当成三份独立佐证"]})
    # Prioritize paths with an exposed mediator; retain a bounded useful set.
    chains.sort(key=lambda c: (not bool(c["nodes"][1]["exposed_at"]), not c["nodes"][1]["present"], c["name"]))
    return {"chains": chains[:8], "omitted_chain_count": max(0, len(chains) - 8),
            "limit": "生克路径仅示条件，不代表力量、事件或实际救应已经成立"}


def _iso_date(value) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("日期须为YYYY-MM-DD")
    return date.fromisoformat(value)


def _target_dates(scope: dict | None) -> list[date]:
    if scope is None:
        return []
    if not isinstance(scope, dict):
        raise ValueError("temporal_scope不是字典")
    forecast = scope.get("forecast")
    if not forecast:
        return []
    if not isinstance(forecast, dict):
        raise ValueError("forecast不是字典")
    start = _iso_date(forecast["start_date"]) if forecast.get("start_date") else None
    end = _iso_date(forecast["end_date"]) if forecast.get("end_date") else None
    if start and end and end < start:
        raise ValueError("forecast起止日期倒置")
    raw = forecast.get("sample_dates", [])
    if not isinstance(raw, list) or len(raw) > 4096:
        raise ValueError("sample_dates须为本轮有限日期列表（最多4096项）")
    samples = [_iso_date(v) for v in raw]
    if any((start and d < start) or (end and d > end) for d in samples):
        raise ValueError("抽样日期超出forecast范围")
    # Do not expand into historical scans or fill a range with invented dates.
    return sorted(set(samples + [d for d in (start, end) if d is not None]))


def _interactions(facts: dict, dy: dict, year: str, month: str) -> list[dict]:
    natal = [(k, facts["pillars"][k]["ganzhi"]) for k in _KEYS]
    transits = [("liunian", year), ("liuyue", month)]
    if dy.get("ganzhi"):
        transits.append(("dayun", dy["ganzhi"]))
    entries = natal + transits
    result = []
    for r in _relations(entries):
        positions = r["positions"]
        if not any(p in ("liunian", "liuyue", "dayun") for p in positions):
            continue
        layers = []
        if any(p in _KEYS for p in positions):
            layers.append("natal")
        if "dayun" in positions and any(p in ("liunian", "liuyue") for p in positions):
            layers.append("dayun")
        if not layers:
            layers.append("transit")
        for layer in layers:
            result.append({**r, "target_layer": layer})
    # All pairs also retain concrete stem roles even when no 合冲刑害 exists.
    for source, gz in transits[:2]:
        for target, target_gz in natal + ([("dayun", dy["ganzhi"])] if dy.get("ganzhi") else []):
            result.append({"kind": "十神作用对照", "source_layer": source,
                           "target_layer": "natal" if target in _KEYS else "dayun",
                           "positions": [source, target], "characters": [gz, target_gz],
                           "source_shishen": _god(facts["day_master"], gz[0]),
                           "target_shishen": _god(facts["day_master"], target_gz[0]),
                           "conditions": ["只说明十神与位置；须对应原局候选的成立、破坏或救应条件，不单凭流年定事件"]})
    return result


def _triggers(sample: dict, structure: dict, bottlenecks: dict) -> list[dict]:
    """Link this sample's actual characters to the already stated conditions."""
    available = {}
    for layer, gz in (("dayun", sample["dayun"].get("ganzhi")),
                      ("liunian", sample["liunian"]), ("liuyue", sample["liuyue"])):
        if not gz:
            continue
        available.setdefault(gz[0], []).append(f"{layer}.{gz}.gan")
        for gan in _HIDDEN[gz[1]]:
            available.setdefault(gan, []).append(f"{layer}.{gz}.hide_gan.{gan}")
    result = []
    for candidate in structure["candidates"]:
        for role in ("establish_conditions", "break_conditions", "rescue_conditions"):
            for condition in candidate[role]:
                gan = condition["node"]["gan"]
                if gan in available:
                    result.append({"candidate": candidate["name"], "condition_role": role,
                                   "gan": gan, "sources": list(available[gan]),
                                   "natal_present": condition["node"]["present"],
                                   "condition": condition["description"], "status": "trigger_candidate",
                                   "limit": "岁运见字只触发复核，不等于成立、破坏或救应完成"})
    for chain in bottlenecks["chains"]:
        middle = chain["nodes"][1]
        if middle["gan"] in available:
            result.append({"candidate": chain["name"], "condition_role": "bridge",
                           "gan": middle["gan"], "sources": list(available[middle["gan"]]),
                           "natal_present": middle["present"], "status": "trigger_candidate",
                           "condition": "核岁运桥梁是否接续原局端点，并核合冲刑害是否阻断；不能改写为原局已有"})
    return result


def _timing(payload: dict, scope: dict | None, facts: dict, warnings: list[str]) -> dict:
    result = {"status": "unavailable", "samples": [], "conventions": {}}
    try:
        dates = _target_dates(scope)
        if not dates:
            warnings.append("没有本轮forecast有效目标日期，不生成岁运，不回退当前年份")
            return result
        inputs = payload.get("input", {})
        born = _iso_date(inputs.get("date"))
        time = inputs.get("time")
        if not isinstance(time, str) or len(time) != 5:
            raise ValueError("缺少完整出生时分")
        dt = datetime.fromisoformat(born.isoformat() + "T" + time)
        sect = inputs.get("sect")
        if type(sect) is not int or sect not in (1, 2):
            raise ValueError("晚子时sect必须明确为1或2")
        gender = str(inputs.get("gender", "")).lower()
        if gender not in ("male", "男", "m", "1", "female", "女", "f", "0"):
            raise ValueError("缺少有效性别，不能确定大运顺逆")
        if any(d < born or d.year - born.year > 150 for d in dates):
            raise ValueError("目标日期早于出生或超出150年有限计算范围")
        from lunar_python import Solar
        from lunar_python.eightchar import DaYun

        solar = Solar.fromYmdHms(dt.year, dt.month, dt.day, dt.hour, dt.minute, 0)
        ec = solar.getLunar().getEightChar()
        ec.setSect(sect)
        if any(getattr(ec, "get" + k.capitalize())() != facts["pillars"][k]["ganzhi"] for k in _KEYS):
            raise ValueError("出生输入按指定sect复算与本轮四柱不一致，岁运关闭")
        method = 1  # Upstream bazi_chart.build calls getYun(gender), default 1.
        yun = ec.getYun(1 if gender in ("male", "男", "m", "1") else 0, method)
        start = yun.getStartSolar()
        start_dt = datetime.fromisoformat(start.toYmdHms())
        result["conventions"] = {
            "sect": sect, "yun_method": method,
            "late_zi": "23时日柱按次日" if sect == 1 else "23时日柱仍按当日；时柱遵循lunar_python",
            "yun_method_basis": "本轮build的getYun默认method=1，与日柱sect分开",
            "yun_start": start.toYmdHms(),
            "dayun_boundary": "以起运公历时刻每十年交运；start_year/end_year为库的年度标签，精确边界看start/end",
            "year_boundary": "立春精确交节", "month_boundary": "十二节精确交节，不按公历月或农历初一",
            "sample_time": "目标日期当地12:00；不推断交节当日整天状态",
            "timezone": "采用本轮排盘输入的本地钟表时间；不另做经度/真太阳时校正",
            "deduplication": "同一节月且同一大运去重；保留交运变化",
        }
        warnings.append("岁运仅代表本轮抽样日12:00；同节月去重，不支持精确到日事件，交节当天需具体时刻")
        seen, samples = set(), []
        period = None
        for d in dates:
            target_dt = datetime(d.year, d.month, d.day, 12)
            if target_dt < start_dt:
                dy = {"index": 0, "ganzhi": "", "status": "before_yun",
                      "start_year": born.year, "end_year": start_dt.year,
                      "start": dt.isoformat(), "end": start_dt.isoformat()}
            else:
                index = max(1, (d.year - start_dt.year) // 10 + 1)
                boundary = start.nextYear((index - 1) * 10)
                if datetime.fromisoformat(boundary.toYmdHms()) > target_dt:
                    index -= 1
                    boundary = start.nextYear((index - 1) * 10)
                obj = DaYun(yun, index)
                dy = {"index": index, "ganzhi": obj.getGanZhi(), "status": "active",
                      "start_year": obj.getStartYear(), "end_year": obj.getEndYear(),
                      "start": boundary.toYmdHms(), "end": start.nextYear(index * 10).toYmdHms()}
            # Reuse only the local current Jie interval, no persistent cache.
            if period is None or target_dt >= period["end"]:
                lunar = Solar.fromYmdHms(d.year, d.month, d.day, 12, 0, 0).getLunar()
                period = {"year": lunar.getYearInGanZhiExact(), "month": lunar.getMonthInGanZhiExact(),
                          "start": lunar.getPrevJie().getSolar().toYmdHms(),
                          "end": datetime.fromisoformat(lunar.getNextJie().getSolar().toYmdHms())}
            key = (period["start"], dy["index"])
            if key in seen:
                continue
            if len(samples) >= 120:
                warnings.append("本轮节月样本超过120项，后续未计算；不得声称完整区间覆盖")
                break
            seen.add(key)
            samples.append({"date": d.isoformat(), "liunian": period["year"], "liuyue": period["month"],
                            "jie_start": period["start"], "jie_end": period["end"].isoformat(),
                            "dayun": dy,
                            "interactions": _interactions(facts, dy, period["year"], period["month"])})
        result.update(status="sampled", samples=samples, requested_date_count=len(dates),
                      sampled_month_count=len(samples), complete_range=False)
    except (ValueError, TypeError, KeyError, AttributeError, ImportError, IndexError, OverflowError) as exc:
        # Never fall back to cached yun/liunian or guessed birth inputs.
        warnings.append(f"岁运不可用：{exc}")
        result.update(status="unavailable", samples=[])
    return result


def build_bazi_reasoning(payload: dict, question: str, temporal_scope: dict | None = None) -> dict:
    """Build independent facts and conditional candidates from this tool run."""
    warnings = []
    result = {"status": "unavailable", "question": question if isinstance(question, str) else "",
              "facts": {}, "structure": {"candidates": []}, "seasonal": {},
              "bottlenecks": {"chains": []}, "timing": {"status": "unavailable", "samples": []},
              "coverage": {"natal": False, "timing": False, "book_evidence": False,
                           "final_yongshen": False, "precise_event_prediction": False}, "warnings": warnings}
    try:
        if not isinstance(payload, dict):
            raise ValueError("本轮八字payload无效")
        payload = _expand_confirmed_pillars(payload)
        facts = _facts(payload, warnings)
    except (ValueError, TypeError, KeyError) as exc:
        warnings.append(str(exc))
        return result
    result.update(facts=facts, structure=_structure(facts), seasonal=_seasonal(facts), bottlenecks=_chains(facts))
    result["timing"] = _timing(payload, temporal_scope, facts, warnings)
    for sample in result["timing"]["samples"]:
        sample["triggers"] = _triggers(sample, result["structure"], result["bottlenecks"])
    result["coverage"].update(natal=True, timing=result["timing"]["status"] == "sampled")
    result["status"] = "ready" if result["coverage"]["timing"] else "partial"
    return result


def bazi_reasoning_guidance(analysis: dict) -> str:
    """Instructions grounded in this analysis, not a simulated model answer."""
    if not isinstance(analysis, dict) or not analysis.get("coverage", {}).get("natal"):
        return "八字四柱证据不足，停止格局及岁运推断；说明缺口，不补造出生信息。"
    facts = analysis["facts"]
    day, month = facts["day_master"], facts["month_command"]["zhi"]
    candidates = analysis["structure"]["candidates"][:2]
    paths = []
    for c in candidates:
        paths.append(f"{c['gan']}({c['shishen']})候选{c['name']}，来源{','.join(c['basis'])}；"
                     + "；".join(c[k][0]["description"] for k in ("establish_conditions", "break_conditions", "rescue_conditions")))
    seasonal = analysis["seasonal"]
    chains = analysis["bottlenecks"]["chains"][:2]
    timing = analysis["timing"]
    sections = [
        f"格局：以本轮{day}日{month}月事实为起点，按当前问题挑一条可验证条件链。" + "；".join(paths),
        "调候互参：" + "；".join(seasonal["questions"]) + "。候选字："
        + "、".join(f"{n['gan']}({'有来源' if n['present'] else '原局未见'})" for n in seasonal["candidates"])
        + "。格局用神指成格作用点；调候用神指寒暖燥湿的条件作用；扶抑喜用须另核承载与制泄，三者不可混同，月令不是最终用神。",
        "通关与限制：" + ("；".join(c["name"] + "：" + "；".join(c["conditions"]) for c in chains)
                        if chains else "本盘尚无可落实的通关路径，不填泛泛五行建议")
        + "。有合不等于成化；同源的藏干、通根、透出不得当作独立佐证重复计权。",
        "岁运触发：" + ("；".join(f"{s['date']}：大运{s['dayun']['ganzhi'] or '未起运'}、流年{s['liunian']}、节月{s['liuyue']}"
                                  for s in timing["samples"][:4]) if timing["samples"] else "目标日期或完整出生依据不足，不造当前大运和流年")
        + "。仅使用timing.samples实际日期和互动，指出触发哪条成立/破坏/救应条件，不把抽样扩成整段保证。",
        "自然递进地把上述条件连到已有意义引导与可反思的现实选择，不另列大段术语。实际引用并应用本轮检索到的真实书证，"
        "计算候选不是最终裁定；有本轮书证时可说明倾向、成立条件和现实应用，不因计算层final字段为空而固定回答无法判断。"
        "标明该书证支持哪个条件及适用限制；本模块没有书证，不得把检索词、规则或书名伪装成引文，无书证须明示待核。"
        "医疗不得诊断、预测疾病或替代就医；投资不得据命理给买卖指令、收益保证或风险承诺；不作命好坏总分。",
    ]
    return "\n".join(sections)


def bazi_book_terms(analysis: dict) -> list[str]:
    """Concrete retrieval terms only; never citations or invented excerpts."""
    if not isinstance(analysis, dict) or not analysis.get("coverage", {}).get("natal"):
        return []
    facts = analysis["facts"]
    day, month = facts["day_master"], facts["month_command"]["zhi"]
    terms = [f"{day}日 {month}月 调候 寒暖燥湿"]
    terms.extend(f"{month}月 {c['gan']}透藏 {c['shishen']} {c['name']} 成立 破格 救应"
                 for c in analysis["structure"]["candidates"][:2])
    terms.extend(f"{c['name']} 通关 条件" for c in analysis["bottlenecks"]["chains"][:2])
    terms.extend("".join(r["characters"]) + " " + r["kind"] + " 成化条件 冲破"
                 for r in facts["relations"] if r["transformation"] == "unproven")
    return list(dict.fromkeys(terms))[:8]
