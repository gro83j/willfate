"""Single-level relative-palace views over unchanged, validated natal coordinates.

This adapter does not recast stars or infer another person's birth chart. Physical
indices follow Iztro (寅=0); human palace roles run in the opposite direction.
"""
from __future__ import annotations

from copy import deepcopy
import re

from .book_relevance import formal_question, normalize


ROLES = ('命宫', '兄弟', '夫妻', '子女', '财帛', '疾厄', '迁移', '交友', '官禄', '田宅', '福德', '父母')
BRANCHES = '寅卯辰巳午未申酉戌亥子丑'
_TOPICS = (
    ('婚恋', ('婚','恋','桃花','伴侣','配偶','另一半','夫妻','对象'), '夫妻', ('官禄','财帛','福德','父母')),
    ('事业', ('事业','工作','职业','升职','求职','跳槽','创业','官禄'), '官禄', ('财帛','迁移','交友','田宅')),
    ('财运', ('财','收入','赚钱','资产','负债'), '财帛', ('官禄','田宅','福德')),
    ('家庭', ('父母','家庭','父亲','母亲'), '父母', ('福德','田宅','官禄')),
    ('子女', ('孩子','子女','亲子'), '子女', ('福德','官禄','父母')),
    ('内在方向', ('迷茫','意义','福德','内耗'), '福德', ('官禄','迁移','财帛')),
    ('居住', ('田宅','住房','居住','房产'), '田宅', ('财帛','迁移','福德')),
    ('迁移', ('迁移','出行','外地','搬迁'), '迁移', ('官禄','财帛','交友')),
    ('人际', ('交友','朋友','人际','社交'), '交友', ('官禄','财帛','福德')),
    ('手足', ('兄弟','姐妹','手足'), '兄弟', ('官禄','财帛','福德')),
    ('健康文化参考', ('疾厄','健康'), '疾厄', ('福德','迁移','田宅')),
    ('自我', ('命宫','性格','自我'), '命宫', ('官禄','迁移','财帛')),
)


def palace_name(value: object) -> str:
    name = normalize(str(value or '')).replace('宮', '宫').removesuffix('宫')
    return {'命': '命宫', '仆役': '交友', '僕役': '交友', '奴僕': '交友',
            '奴仆': '交友', '事业': '官禄', '疾病': '疾厄'}.get(name, name)


def selected_ziwei_topics(question: str) -> list[tuple]:
    text = normalize(formal_question(question))
    chosen = [item for item in _TOPICS if any(t in text for t in item[1])]
    # A general reading gets two bounded perspectives, not all 144 relations.
    return (chosen or [_TOPICS[1], _TOPICS[0]])[:3]


def ziwei_flying_queries(question: str) -> list[dict]:
    anchors = dict.fromkeys('福德' if item[2] == '命宫' else item[2] for item in selected_ziwei_topics(question))
    return [{'type': 'mutagedPlaces', 'palace': '仆役' if anchor == '交友' else anchor} for anchor in anchors]


def normalized_natal(data: dict | None) -> list[dict]:
    rows = data.get('十二宫位') if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) != 12:
        raise ValueError('紫微本命十二宫不完整')
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('紫微本命宫位格式异常')
        index, name = row.get('宫位索引'), palace_name(row.get('宫位'))
        ganzhi = str(row.get('干支') or '')
        if (type(index) is not int or not 0 <= index < 12 or index in result or name not in ROLES
                or len(ganzhi) != 2 or ganzhi[0] not in '甲乙丙丁戊己庚辛壬癸'
                or ganzhi[1] != BRANCHES[index]):
            raise ValueError('紫微本命索引、宫名或干支不一致')
        stars = []
        for field, category in (('主星及四化','major'), ('辅星','minor'), ('杂曜','adjective')):
            values = row.get(field)
            if not isinstance(values, list):
                raise ValueError('紫微本命星曜字段不完整')
            for value in values:
                if not isinstance(value, dict) or not isinstance(value.get('星名'), str) or not value['星名'].strip():
                    raise ValueError('紫微本命星曜格式异常')
                stars.append({'name': value['星名'].strip(), 'category': category,
                              **{key: value[source] for key, source in (
                                  ('brightness','亮度'), ('mutagen','四化'),
                                  ('self_mutagen','离心自化'), ('opposite_mutagen','向心自化')) if value.get(source)}})
        result[index] = {'name': name, 'index': index, 'heavenly_stem': ganzhi[0],
                         'earthly_branch': ganzhi[1], 'stars': stars}
    if {p['name'] for p in result.values()} != set(ROLES):
        raise ValueError('紫微本命宫名重复或缺失')
    soul = next(i for i, p in result.items() if p['name'] == '命宫')
    if any(result[(soul-offset) % 12]['name'] != name for offset, name in enumerate(ROLES)):
        raise ValueError('紫微本命宫序与固定地支坐标不一致')
    return [result[i] for i in range(12)]


def repair_horoscope_palaces(data: dict, natal: dict | None) -> dict:
    """Correct Taibu 3.5.0's palaceNames[0] label at our boundary, not in vendor files."""
    result = deepcopy(data) if isinstance(data, dict) else {}
    try:
        palaces = normalized_natal(natal)
    except ValueError:
        palaces = []
    layers = result.get('运限叠宫')
    if not isinstance(layers, list):
        result['运限叠宫'] = []
        return result
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        layer.pop('落入本命宫位', None)
        layer['宫位对应已核对'] = False
        layer['十二宫对应'] = []
        layer['四化落宫'] = []
        index, names = layer.get('宫位索引'), layer.get('十二宫重排')
        if not palaces or type(index) is not int or not 0 <= index < 12 or not isinstance(names, list) or len(names) != 12:
            continue
        roles = [palace_name(n) for n in names]
        if any(roles[(index-offset) % 12] != name for offset, name in enumerate(ROLES)):
            continue
        layer['宫位对应已核对'] = True
        name = palaces[index]['name']
        layer['落入本命宫位'] = name if name.endswith('宫') else name + '宫'
        layer['十二宫对应'] = [{'宫位索引': p['index'], '地支': p['earthly_branch'],
                                '本命宫位': p['name'], '运限宫位': roles[p['index']]} for p in palaces]
        for text in layer.get('运限四化', []) if isinstance(layer.get('运限四化'), list) else []:
            match = re.fullmatch(r'(.+?)\[化([禄权科忌])\]', str(text))
            if not match:
                continue
            star, mutagen = match.groups()
            locations = [p for p in palaces if any(s['name'] == star for s in p['stars'])]
            if len(locations) == 1:
                p = locations[0]
                layer['四化落宫'].append({'四化': mutagen, '星曜': star, '本命宫位': p['name'],
                                          '运限宫位': roles[p['index']], '宫位索引': p['index']})
    return result


def _flights(data: dict | None, palaces: list[dict], anchors: list[str]) -> list[dict]:
    entries = data.get('查询结果') if isinstance(data, dict) else None
    if not isinstance(entries, list) or len(entries) != len(anchors):
        raise ValueError('飞星查询结果缺失或数量不一致')
    by_name = {p['name']: p for p in palaces}
    output, seen = [], set()
    for entry in entries:
        source = palace_name(entry.get('发射宫位')) if isinstance(entry, dict) else ''
        if source not in anchors or source in seen:
            raise ValueError('飞星发射宫位与本轮查询不一致')
        seen.add(source)
        p = by_name[source]
        if entry.get('发射宫干支') != p['heavenly_stem'] + p['earthly_branch']:
            raise ValueError('飞星发射宫干支与本命盘冲突')
        flights = entry.get('四化落宫')
        if (not isinstance(flights, list) or len(flights) != 4
                or any(not isinstance(f, dict) for f in flights)
                or {f.get('四化') for f in flights} != set('禄权科忌')):
            raise ValueError('飞星四化落宫不完整')
        for f in flights:
            target = by_name.get(palace_name(f.get('宫位')))
            if not target or not any(s['name'] == f.get('星曜') for s in target['stars']):
                raise ValueError('飞星星曜落点与本命盘冲突')
            output.append({'source': source, 'source_index': p['index'], 'source_stem': p['heavenly_stem'],
                           'mutagen': f['四化'], 'star': f['星曜'], 'target': target['name'],
                           'target_index': target['index'], 'self_mutation': p['index'] == target['index'],
                           'scope': 'origin_palace_stem'})
    return output


def build_ziwei_views(question: str, natal: dict | None, flights: dict | None = None, *, flight_error: str = '') -> dict:
    result = {'status': 'unavailable', 'scope': 'origin', 'traditional': [], 'derived': [],
              'flying_stars': [], 'warnings': [], 'method': 'single_level_relative_palaces',
              'relationship': '同一张本命盘的递进视角，不是独立证据或对方出生盘'}
    try:
        palaces = normalized_natal(natal)
    except ValueError as exc:
        result['warnings'].append(str(exc))
        return result
    for topic, _, anchor, roles in selected_ziwei_topics(question):
        palace = next(p for p in palaces if p['name'] == anchor)
        index = palace['index']
        result['traditional'].append({'topic': topic, 'anchor': anchor, 'palace': deepcopy(palace),
                                      'surrounding': [deepcopy(palaces[(index+o) % 12]) for o in (6, 8, 4)]})
        # Rotating around the natal 命宫 would just reproduce the original view.
        # A self-reading keeps 命宫 first, then explores 福德 as an explicit lens.
        derived_anchor = '福德' if anchor == '命宫' else anchor
        index = next(p['index'] for p in palaces if p['name'] == derived_anchor)
        mappings = []
        for role in roles:
            target = palaces[(index-ROLES.index(role)) % 12]
            mappings.append({'relative_palace': role, 'natal_palace': target['name'],
                             'index': target['index'], 'earthly_branch': target['earthly_branch'],
                             'stars': deepcopy(target['stars'])})
        result['derived'].append({'topic': topic, 'anchor': derived_anchor, 'depth': 1, 'mappings': mappings})
    try:
        if flight_error:
            raise ValueError(flight_error)
        result['flying_stars'] = _flights(flights, palaces, list(dict.fromkeys(v['anchor'] for v in result['derived'])))
    except (ValueError, TypeError) as exc:
        result['warnings'].append('紫微宫干飞星本轮不可用：' + str(exc))
    result['status'] = 'partial' if result['warnings'] else 'ready'
    return result
