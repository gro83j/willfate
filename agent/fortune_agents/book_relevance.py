"""Topic matching for formal book evidence; personal reading keeps its own search."""
from __future__ import annotations

import re
import math

from .temporal_scope import current_user_question


_TRAD = str.maketrans({
    '親': '亲', '關': '关', '係': '系', '鄧': '邓', '學': '学', '財': '财',
    '業': '业', '職': '职', '緣': '缘', '數': '数', '門': '门', '鑑': '鉴',
    '淵': '渊', '會': '会', '詮': '诠', '窮': '穷', '祿': '禄', '運': '运',
    '殺': '杀', '絆': '绊', '傷': '伤', '觀': '观', '離': '离', '宮': '宫',
    '閭': '闾', '陽': '阳', '陰': '阴', '術': '术', '斷': '断', '書': '书',
    '紅': '红', '鸞': '鸾', '馬': '马', '劫': '劫', '婚': '婚', '誥': '诰',
    '強': '强', '剋': '克', '與': '与', '為': '为', '時': '时', '實': '实', '虛': '虚', '義': '义',
})

BOOK_DOMAINS = {
    'ziwei': ('紫微', '紫薇', '斗数', 'ziwei', 'zi wei'),
    'qimen': ('奇门', '遁甲', 'qimen', 'qi men'),
    'liuyao': ('六爻', '卜易', '易隐', '易冒', '火珠林', '断易', '易断', 'liuyao'),
    'liuren': ('六壬', '小六壬', 'liuren'),
    'meihua': ('梅花易数', '梅花心易'),
    'astrology': ('占星', '星盘', 'astrology', 'horoscope'),
    'bazi': ('八字', '四柱', '子平', '三命', '滴天', '穷通', '渊海', '命稿',
             '神峰', '命理', '星平', '兰台妙选', '玉照定真', '五行大义', 'bazi', 'ba zi'),
}
SYSTEM_NAMES = {
    'bazi': ('八字', '四柱', '子平'), 'ziwei': ('紫微', '紫薇', '斗数'),
    'qimen': ('奇门', '遁甲'), 'liuyao': ('六爻',), 'liuren': ('六壬',),
    'meihua': ('梅花',), 'astrology': ('西占', '占星', '星盘', '次限', '太阳返照', '日返', '宫主星', '定位星', '整宫年小限'),
}
TOPICS = (
    ('婚恋', ('桃花', '婚', '感情', '恋爱', '脱单', '对象', '伴侣', '另一半', '妻子', '丈夫', '姻缘', '夫妻', '配偶', '正缘', '男朋友', '女朋友', '爱人', '相亲', '复合', '分手'),
     ('桃花', '感情', '婚恋', '婚姻', '姻缘', '夫妻', '配偶', '夫星', '妻星', '嫁娶', '婚期', '红鸾', '天喜', '咸池')),
    ('事业', ('事业', '工作', '职业', '岗位', '领导', '公司', '升职', '升迁', '求职', '面试', '跳槽', '差事', '找工', '入职', '离职', '晋升', '创业', '转岗', '裁员'),
     ('事业', '职业', '升职', '升迁', '求职', '官禄', '官星', '官杀', '印绶', '功名', '仕途', '开门')),
    ('财运', ('财', '钱', '收入', '资产', '赚钱', '投资', '负债'),
     ('财运', '财星', '财帛', '财库', '食伤生财', '收入', '破财', '求财', '生门')),
    ('学业', ('学业', '考试', '读书', '升学', '文凭', '学历', '考研', '考公', '考编', '上岸', '录取'),
     ('学业', '考试', '科甲', '文昌', '文曲', '印绶', '学堂', '词馆')),
    ('健康', ('健康', '身体', '疾厄', '疾病'),
     ('疾厄', '疾病', '体质', '五行偏枯', '病伤')),
    ('家庭', ('父母', '母亲', '父亲', '子女', '家庭', '兄弟', '姐妹'),
     ('父母', '子女', '六亲', '兄弟', '子息')),
    ('性格', ('性格', '个性', '人格', '外貌', '执行力', '行动力', '拖延', '内耗', '自律', '沟通'),
     ('性情', '性格', '形貌', '福德', '命宫', '心性', '志向')),
)
TECHNICAL_TERMS = ('格局', '用神', '调候', '旺衰', '日主', '月令', '十神',
                   '食神制杀', '伤官见官', '印绶', '合化', '刑冲', '空亡', '驿马',
                   '流年', '流月', '流日', '行运', '应期', '大运', '五行', '生克', '身强', '身弱', '官印相生', '财多身弱')

# Only short Ziwei labels from the computed-view suffix enter lexical recall;
# the original question alone still determines topic intent.
_ZIWEI_HINT_TERMS = set(('宫位转换 转宫 立太极 宫干飞星 四化 自化 化禄 化权 化科 化忌 '
    '命宫 兄弟宫 夫妻宫 子女宫 财帛宫 疾厄宫 迁移宫 交友宫 官禄宫 田宅宫 福德宫 父母宫 '
    '紫微 天机 太阳 武曲 天同 廉贞 天府 太阴 贪狼 巨门 天相 天梁 七杀 破军 '
    '左辅 右弼 文昌 文曲 天魁 天钺 禄存 天马 擎羊 陀罗 火星 铃星 地空 地劫 '
    '红鸾 天喜 天姚 天刑 孤辰 寡宿 华盖 龙池 凤阁').split())
_BAZI_HINT_TERMS = set(('格局 用神 月令 调候 寒暖燥湿 通根 透干 透藏 成立 破格 救应 成败救应 通关 条件 '
    '成化条件 冲破 干合 支合 三合 三会 刑 冲 害 破 比肩 劫财 食神 伤官 正财 偏财 正官 七杀 正印 偏印 '
    '建禄格 月劫格 阳刃格 正官格 七杀格 正财格 偏财格 食神格 伤官格 正印格 偏印格 '
    '食神制杀 杀印相生 伤官佩印 财官相生 食伤生财 官印相生').split())
_ASTRO_HINT_TERMS = set(('传统占星 宫主星 宫主星落宫 定位星链 入庙互容 单层派生宫 转宫法 整宫年小限 年主星 '
    '行运 入相 出相 多次接触 次限 太阳返照 太阳 月亮 水星 金星 火星 木星 土星 上升 天顶').split())
_ASTRO_ENGLISH = (
    (('婚','恋','夫妻','伴侣','第七宫'), ('marriage','matrimony','husband','wife','seventh house','venus')),
    (('事业','工作','职业','第十宫'), ('profession','employment','occupation','tenth house')),
    (('财','收入','第二宫'), ('wealth','riches','second house')),
    (('家庭','父母','第四宫'), ('parents','family','fourth house')),
    (('宫主星','年主星'), ('lord','ruler')),
    (('定位星',), ('dispositor',)), (('互容',), ('reception',)),
    (('派生宫','转宫'), ('house','significator')),
    (('年小限','年主星'), ('profection','annual')),
    (('次限',), ('progression','direction')),
    (('太阳返照','日返'), ('solar return','revolution','return of the sun')),
    (('行运','入相','出相'), ('transit','application','separation')),
    (('太阳',), ('sun',)), (('月亮',), ('moon',)), (('土星',), ('saturn',)),
    (('木星',), ('jupiter',)), (('火星',), ('mars',)), (('水星',), ('mercury',)), (('金星',), ('venus',)),
)


def _query_and_hints(question: str) -> tuple[str, list[tuple[str, str]]]:
    parts = re.split(r'\n(紫微|八字|西占)判断线索：', formal_question(question))
    return parts[0], list(zip(parts[1::2], parts[2::2]))


def normalize(value: str) -> str:
    return re.sub(r'[-_\s]+', ' ', str(value or '').translate(_TRAD).casefold()).strip()


def formal_question(question: str) -> str:
    text = current_user_question(question)
    # These are backend-added sections, not the user's retrieval intent.
    return re.split(r'\n\s*(?:确定性八字排盘事实|起局快照事实|排盘校验信息|八字推演上下文)[:：]', text, maxsplit=1)[0].strip()


def excluded_personal_book(source: str, title: str = '') -> bool:
    text = normalize(f'{title}\n{source}')
    return any(term in text for term in ('亲密关系', 'intimate relationship', '邓小平', 'deng xiaoping'))


def formal_book_domain(source: str, title: str = '') -> str:
    if excluded_personal_book(source, title):
        return ''
    # Parent folders of a personal question-bank must not classify every book as bazi.
    name = str(source or '').replace('\\', '/').rsplit('/', 1)[-1]
    text = normalize(f'{title}\n{name}')
    for domain, names in BOOK_DOMAINS.items():
        if any(name in text for name in names):
            return domain
    return ''


def query_terms(question: str) -> tuple[list[str], list[str], list[str]]:
    original, hint_groups = _query_and_hints(question)
    text = normalize(original)
    topics = [name for name, triggers, _ in TOPICS if any(t in text for t in triggers)]
    expanded = [term for name, _, terms in TOPICS if name in topics for term in terms]
    exact = [term for term in dict.fromkeys([*expanded, *TECHNICAL_TERMS]) if term in text]
    # An explicit theme determines relevance; chart-wide terms cannot replace it.
    if expanded:
        exact = [term for term in exact if term in expanded]
    else:
        expanded = exact[:]
    if not expanded:
        remainder = re.sub(r'请|帮我|看看|看一下|全面|综合|正式|解读|解盘|算命|测命|命盘|八字|紫[微薇]|奇门|运势|分析|一下|我|的|如何|怎么样|[\s，。？?]', '', text)
        remainder = re.sub(r'今年|明年|去年|本月|下个月|这个月|下月|近期|未来|最近|[0-9零一二三四五六七八九十]{1,4}[年月日号]|[-至到/\s]', '', remainder)
        if not remainder:
            expanded = ['格局', '用神', '旺衰', '命宫', '大运']
        else:
            # Unknown themes must match their own terms, not a fixed book list.
            words = re.findall(r'[\u4e00-\u9fff]+|[a-z]{3,}', remainder)
            expanded = [word for word in words if 2 <= len(word) <= 12]
            exact = expanded[:]
    for system, hints in hint_groups:
        allowed = {'紫微':_ZIWEI_HINT_TERMS, '八字':_BAZI_HINT_TERMS, '西占':_ASTRO_HINT_TERMS}[system]
        supplemental = [term for term in re.split(r'[\s；;]+', normalize(hints))
                        if term in allowed or (system == '八字' and re.fullmatch(r'[甲乙丙丁戊己庚辛壬癸]日|[子丑寅卯辰巳午未申酉戌亥]月', term))
                        or (system == '西占' and re.fullmatch(r'第[一二三四五六七八九十]+宫', term))][:24]
        expanded.extend(supplemental)
        exact.extend(supplemental)
    if 'astrology' in requested_domains(original):
        intent = text + ' ' + ' '.join(normalize(h) for system,h in hint_groups if system=='西占')
        aliases = [alias for triggers, values in _ASTRO_ENGLISH if any(t in intent for t in triggers) for alias in values]
        expanded.extend(aliases)
        exact.extend(aliases)
    return list(dict.fromkeys(expanded)), list(dict.fromkeys(exact)), topics


def requested_domains(question: str) -> set[str]:
    text = normalize(_query_and_hints(question)[0])
    # A past/negated system is not a request to restrict this retrieval to it.
    current = re.split(r'这次|本次|这回|改用|换用', text)[-1]
    domains = set()
    for domain, terms in SYSTEM_NAMES.items():
        for term in terms:
            for match in re.finditer(re.escape(term), current):
                prefix = current[max(0, match.start() - 8):match.start()]
                if not re.search(r'(?:不用|不要|不看|不使用|不考虑|别用|排除|除了|不是|之前用过)\s*$', prefix):
                    domains.add(domain)
    return domains


def contextual_book_query(question: str, previous_questions: list[str] | tuple[str, ...] = ()) -> str:
    """Resolve short follow-ups from caller-supplied, account/session-scoped turns.

    Never look in global history, private journals or assistant-generated claims.
    A new substantive subject always wins over previous questions.
    """
    current = formal_question(question)
    _, _, topics = query_terms(current)
    if topics or not re.search(r'继续|展开|详细|具体|再说|那.*(?:呢|吗)|然后呢|为什么|何时|什么时候', current):
        return current
    if len(current) > 90 or re.search(r'换个话题|另外|不谈|彩票|号码', current):
        return current
    for previous in previous_questions[:4]:
        previous = formal_question(previous)
        terms, _, previous_topics = query_terms(previous)
        if previous_topics or any(term in normalize(previous) for term in TECHNICAL_TERMS):
            return f'{previous}\n本轮追问：{current}'
        # Allow chains of short follow-ups, but never jump across a new topic.
        if not re.search(r'继续|展开|那.*呢|然后呢', previous):
            break
    return current


def matched_topics(terms: tuple[str, ...]) -> set[str]:
    return {name for name, _, related in TOPICS if set(related).intersection(terms)}


def term_variants(terms: list[str]) -> list[str]:
    reverse = str.maketrans({value: chr(key) for key, value in _TRAD.items()})
    return list(dict.fromkeys([*terms, *(term.translate(reverse) for term in terms)]))


def relevant_excerpt(content: str, terms: list[str], exact: list[str] = (), limit: int = 600) -> str:
    """Select an actual contiguous passage around the best topic matches."""
    text = str(content or '').strip()
    if len(re.findall(r'[A-Za-z]', text)) > max(100, 3 * len(re.findall(r'[\u4e00-\u9fff]', text))):
        # English needs more characters for the same amount of context. Keep
        # imported original paragraphs and their qualifications together.
        limit = max(limit, 1800)
    # Keep complete paragraphs where possible. Selecting the whole 900-character
    # chunk lets an incidental keyword in a different chapter swamp the topic.
    paragraphs = list(re.finditer(r'\S[\s\S]*?(?=\n\s*\n|$)', text))
    windows: list[str] = []
    for index, match in enumerate(paragraphs):
        start, end = match.span()
        if end - start < 90 and index + 1 < len(paragraphs):
            end = paragraphs[index + 1].end()
        part = text[start:end]
        if len(part) <= limit:
            windows.append(part)
        else:
            folded = part.translate(_TRAD).casefold()
            offsets = {max(0, m.start() - 100) for term in terms
                       for m in list(re.finditer(re.escape(term), folded))[:40]}
            windows.extend(part[p:p + limit] for p in sorted(offsets))
    def density(part: str) -> float:
        score, _ = relevance_score(part, terms, exact)
        return score / math.sqrt(100 + len(part))
    best = max(windows, key=density, default=text[:limit])
    if len(best) < 220 and len(text) > len(best):
        # Tiny high-density sentences lose their conditions. Include adjacent
        # context verbatim; never synthesize connecting text or omit caveats.
        start = text.find(best)
        left = max(0, start - 120)
        right = min(len(text), start + len(best) + 180)
        best = text[left:right]
    return best


def topic_passage_supported(content: str, topics: list[str]) -> bool:
    # A contents/index list can match every translated technical keyword while
    # containing no rule to apply. Do not treat page-number listings as proof.
    lines = [line.strip() for line in str(content or '').splitlines() if line.strip()]
    page_lines = sum(bool(re.search(r'\S\s{2,}\d{1,4}\s*$', line)) for line in lines)
    if page_lines >= 3 and page_lines >= len(lines) / 2:
        return False
    text = normalize(content)
    # Shared star names are not sufficient evidence for a different palace.
    if topics == ['婚恋'] and any(marker in text for marker in ('子女宫', '疾厄宫', '父母宫')):
        return any(term in text for term in ('夫妻', '婚', '姻缘', '配偶', '夫星', '妻星', '嫁娶', '男女', '感情', '异性'))
    return True


def relevance_score(content: str, terms: list[str], exact: list[str]) -> tuple[float, tuple[str, ...]]:
    text = normalize(content)
    matched = tuple(term for term in terms if term in text)
    # Distinct concepts outrank repetition; titles never earn relevance points.
    score = sum((4.0 if term in exact else 1.0) * (1 + 0.2 * min(3, text.count(term) - 1)) for term in matched)
    return score, matched
