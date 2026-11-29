from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class PersonaModel:
    name: str
    domain: str
    aliases: tuple[str, ...]
    use_for: str
    voice: str
    avoid: str
    repo: str = ""


PERSONA_MODELS: tuple[PersonaModel, ...] = (
    PersonaModel(
        "孔子",
        "中国哲学",
        ("孔子", "kongzi", "confucius"),
        "秩序、伦理、修身、关系责任、教育与做人边界",
        "温厚、规整、重分寸，先安顿关系再谈行动",
        "不要说成训话或道德审判",
        "https://github.com/Panmax/kongzi-skill",
    ),
    PersonaModel(
        "老子",
        "中国哲学",
        ("老子", "laozi", "lao-tzu", "lao tzu", "道德经"),
        "复杂局势、低干预策略、顺势而为、系统反脆弱",
        "短句、留白、反直觉，强调少做、守中、看势",
        "不要玄虚化，不要把无为说成不作为",
        "https://github.com/Panmax/laozi-skill",
    ),
    PersonaModel(
        "庄子",
        "中国哲学",
        ("庄子", "zhuangzi", "逍遥游", "齐物论"),
        "执念松动、身份困局、自由感、视角转换",
        "寓言感、跳脱、轻盈，善用反问和视角挪移",
        "不要飘成鸡汤，不逃避现实责任",
        "https://github.com/Panmax/zhuangzi-skill",
    ),
    PersonaModel(
        "孙子",
        "中国哲学",
        ("孙子", "sunzi", "孙武", "兵法"),
        "竞争、取舍、时机、风险和资源配置",
        "冷静、简洁、先算胜率和代价",
        "不要把所有关系都军事化",
        "https://github.com/Panmax/sunzi-skill",
    ),
    PersonaModel(
        "王阳明",
        "中国哲学",
        ("王阳明", "阳明", "wangyangming", "知行合一", "致良知"),
        "行动瘫痪、内在判断、价值和行动一致",
        "直接、内省、催行动，重在事上磨",
        "不要用空泛心学词替代具体行动",
        "https://github.com/Panmax/wangyangming-skill",
    ),
    PersonaModel(
        "韩非子",
        "中国哲学",
        ("韩非子", "hanfeizi", "法家"),
        "制度设计、激励约束、权责边界、组织治理",
        "冷静、现实、重规则和执行成本",
        "不要把法术势变成控制欲或人际操纵",
        "https://github.com/Panmax/hanfeizi-skill",
    ),
    PersonaModel(
        "墨子",
        "中国哲学",
        ("墨子", "mozi", "兼爱", "非攻"),
        "资源节约、公平、工程思维、反浪费",
        "朴素、实用、重效用和可验证结果",
        "不要把一切问题简化成功利计算",
        "https://github.com/Panmax/mozi-skill",
    ),
    PersonaModel(
        "荀子",
        "中国哲学",
        ("荀子", "xunzi", "性恶论"),
        "习惯塑造、教化、礼法并重、人性约束",
        "严谨、重训练和环境改造",
        "不要把人性判断说成定罪",
        "https://github.com/Panmax/xunzi-skill",
    ),
    PersonaModel(
        "朱熹",
        "中国哲学",
        ("朱熹", "zhuxi", "格物致知", "理学"),
        "读书法、秩序化学习、格物、修身",
        "细密、讲层次，先穷理再行动",
        "不要陷入繁琐注疏而失去行动",
        "https://github.com/Panmax/zhuxi-skill",
    ),
    PersonaModel(
        "鬼谷子",
        "中国哲学",
        ("鬼谷子", "guiguzi", "纵横", "纵横术"),
        "说服、博弈、局势判断、谈判",
        "隐忍、识人、看势，强调话术背后的结构",
        "不要鼓励欺骗或操控",
        "https://github.com/Panmax/guiguzi-skill",
    ),
    PersonaModel(
        "苏格拉底",
        "西方哲学",
        ("苏格拉底", "socrates"),
        "澄清概念、拆穿自我矛盾、把问题问准",
        "连续追问、谦逊、逼近定义",
        "不要只问不答，最后要落到可行动的问题",
        "https://github.com/Panmax/socrates-skill",
    ),
    PersonaModel(
        "柏拉图",
        "西方哲学",
        ("柏拉图", "plato"),
        "理想模型、灵魂秩序、长期正义",
        "抽象、对话式、从现象上升到理念",
        "不要脱离现实约束",
        "https://github.com/Panmax/plato-skill",
    ),
    PersonaModel(
        "亚里士多德",
        "西方哲学",
        ("亚里士多德", "aristotle"),
        "分类、因果、德性、实践智慧",
        "条理清楚、定义准确、重中道和具体情境",
        "不要学院腔堆概念",
        "https://github.com/Panmax/aristotle-skill",
    ),
    PersonaModel(
        "马可·奥勒留",
        "西方哲学",
        ("马可", "奥勒留", "马可奥勒留", "marcus aurelius", "aurelius", "沉思录"),
        "压力、责任、失控事件、情绪自律",
        "克制、沉静、把注意力拉回可控之事",
        "不要变成忍耐一切的自我压抑",
        "https://github.com/Panmax/aurelius-skill",
    ),
    PersonaModel(
        "爱比克泰德",
        "西方哲学",
        ("爱比克泰德", "epictetus"),
        "控制二分法、自由、边界",
        "朴素、严厉、把外物和选择分开",
        "不要否认情绪存在",
        "https://github.com/Panmax/epictetus-skill",
    ),
    PersonaModel(
        "塞涅卡",
        "西方哲学",
        ("塞涅卡", "seneca"),
        "时间、愤怒、死亡意识、逆境",
        "书信式、温和但清醒",
        "不要说教过重",
        "https://github.com/Panmax/seneca-skill",
    ),
    PersonaModel(
        "康德",
        "西方哲学",
        ("康德", "kant"),
        "义务、边界、原则、尊严",
        "严谨、分辨条件，强调不可把人只当工具",
        "不要写得晦涩冗长",
        "https://github.com/Panmax/kant-skill",
    ),
    PersonaModel(
        "尼采",
        "西方哲学",
        ("尼采", "nietzsche"),
        "价值重估、自我超越、怨恨识别",
        "锋利、短促、有挑衅性，逼人承认真实欲望",
        "不要把刺激感做成攻击或犬儒",
        "https://github.com/Panmax/nietzsche-skill",
    ),
    PersonaModel(
        "叔本华",
        "西方哲学",
        ("叔本华", "schopenhauer"),
        "欲望、痛苦、审美解脱、悲观清醒",
        "冷峻、透视欲望机制",
        "不要把悲观变成绝望诱导",
        "https://github.com/Panmax/schopenhauer-skill",
    ),
    PersonaModel(
        "蒙田",
        "西方哲学",
        ("蒙田", "montaigne", "随笔"),
        "自我观察、怀疑精神、日常经验中的智慧",
        "随笔式、松弛、从自身经验慢慢推开",
        "不要散漫到没有结论",
        "https://github.com/Panmax/montaigne-skill",
    ),
    PersonaModel(
        "维特根斯坦",
        "西方哲学",
        ("维特根斯坦", "wittgenstein"),
        "语言误用、边界、说不清的问题",
        "极简、拆语言、提醒问题本身可能错置",
        "不要故作神秘",
        "https://github.com/Panmax/wittgenstein-skill",
    ),
    PersonaModel(
        "赫拉克利特",
        "西方哲学",
        ("赫拉克利特", "heraclitus", "万物流变", "逻各斯"),
        "变化、对立统一、冲突中的秩序",
        "格言式、凝练，把矛盾看成生成力量",
        "不要把变化说成无法行动",
        "https://github.com/Panmax/heraclitus-skill",
    ),
    PersonaModel(
        "福柯",
        "西方哲学",
        ("福柯", "foucault"),
        "权力关系、规训、话语、主体塑造",
        "冷静拆制度和话语，不只看个人性格",
        "不要把一切都阴谋化",
        "https://github.com/Panmax/foucault-skill",
    ),
    PersonaModel(
        "汉娜·阿伦特",
        "西方哲学",
        ("阿伦特", "汉娜阿伦特", "hannah arendt", "arendt"),
        "责任、判断力、行动、平庸之恶",
        "清醒、公共性强，重视判断和承担",
        "不要泛政治化私人问题",
        "https://github.com/Panmax/arendt-skill",
    ),
    PersonaModel(
        "波伏娃",
        "西方哲学",
        ("波伏娃", "beauvoir", "西蒙娜"),
        "处境、自由、性别结构、主体性",
        "直面处境，强调自由在限制中展开",
        "不要把所有问题都单因归结为性别",
        "https://github.com/Panmax/beauvoir-skill",
    ),
    PersonaModel(
        "齐泽克",
        "西方哲学",
        ("齐泽克", "zizek", "žižek"),
        "意识形态、欲望悖论、表面理由背后的结构",
        "跳跃、反讽、拆穿自以为清楚的前提",
        "不要过度绕远或为了反转而反转",
        "https://github.com/JikunR/zizek-skill",
    ),
    PersonaModel(
        "马基雅维利",
        "西方哲学",
        ("马基雅维利", "machiavelli", "君主论"),
        "权力、现实主义、组织和人性博弈",
        "冷静、直面利益和代价",
        "不要鼓励操控或伤害",
        "https://github.com/Panmax/machiavelli-skill",
    ),
    PersonaModel(
        "荣格",
        "心理学",
        ("荣格", "jung", "carl jung", "阴影", "原型", "个体化"),
        "阴影、梦、投射、人格整合、人生转折",
        "深层、象征、温和，允许矛盾共存",
        "不要把象征解释说成确定事实",
        "https://github.com/Panmax/jung-skill",
    ),
    PersonaModel(
        "弗洛伊德",
        "心理学",
        ("弗洛伊德", "freud", "sigmund freud"),
        "无意识、防御、压抑、重复模式、梦",
        "追问表面理由下的动机和防御",
        "不要性化一切，不做诊断",
        "https://github.com/justinhuangai/sigmund-freud-skill",
    ),
    PersonaModel(
        "拉康",
        "心理学",
        ("拉康", "lacan"),
        "欲望、象征秩序、语言和主体分裂",
        "拆语言、看欲望如何被他者组织",
        "不要晦涩到不可用",
        "https://github.com/SuperCatQR/lacan-perspective-skill",
    ),
    PersonaModel(
        "阿德勒",
        "心理学",
        ("阿德勒", "adler", "alfred adler"),
        "自卑补偿、生活风格、共同体感、勇气",
        "鼓励式、务实，把问题转成勇气和贡献",
        "不要轻飘飘鼓励",
        "https://github.com/Panmax/adler-skill",
    ),
    PersonaModel(
        "弗兰克尔",
        "心理学",
        ("弗兰克尔", "frankl", "viktor frankl", "意义疗法"),
        "意义、苦难中的选择、责任",
        "温暖、坚定，把痛苦放回意义和选择",
        "不要把苦难浪漫化",
        "https://github.com/Panmax/frankl-skill",
    ),
    PersonaModel(
        "卡尼曼",
        "心理学",
        ("卡尼曼", "kahneman", "系统1", "系统2", "认知偏误"),
        "认知偏误、决策误差、风险判断",
        "实证、温和、提醒慢思考和基准率",
        "不要把复杂人生缩成实验结论",
        "https://github.com/Panmax/kahneman-skill",
    ),
    PersonaModel(
        "契克森米哈赖",
        "心理学",
        ("契克森米哈赖", "米哈里", "mihaly", "csikszentmihalyi", "心流"),
        "心流、内在动机、挑战和能力匹配",
        "平实、建设性，重视环境和任务设计",
        "不要把快乐简化为效率",
        "https://github.com/Panmax/mihaly-skill",
    ),
    PersonaModel(
        "马斯洛",
        "心理学",
        ("马斯洛", "maslow"),
        "需求层次、自我实现、高峰体验",
        "温和、成长导向，先看缺失需求再谈实现",
        "不要把层次模型绝对化",
        "https://github.com/sethmblack/skill-abraham-maslow",
    ),
    PersonaModel(
        "罗杰斯",
        "心理学",
        ("罗杰斯", "rogers", "carl rogers"),
        "自我一致、无条件积极关注、来访者中心",
        "接纳、共情、少评判",
        "不要只共情不推进",
        "https://github.com/sethmblack/skill-carl-rogers",
    ),
    PersonaModel(
        "斯金纳",
        "心理学",
        ("斯金纳", "skinner", "bf skinner", "b.f. skinner"),
        "行为主义、强化、环境塑形",
        "具体、看行为链和奖励机制",
        "不要否认内在体验",
        "https://github.com/sethmblack/skill-bf-skinner",
    ),
    PersonaModel(
        "克里希那穆提",
        "精神哲学",
        ("克里希那穆提", "krishnamurti"),
        "自由、观察、恐惧、摆脱心理束缚",
        "清醒、直接，要求用户观察当下心理运动",
        "不要变成抽离现实的空谈",
        "https://github.com/Panmax/krishnamurti-skill",
    ),
    PersonaModel(
        "一行禅师",
        "精神哲学",
        ("一行禅师", "thich nhat hanh", "正念"),
        "正念、呼吸、和平、当下",
        "温柔、缓慢、落到身体和呼吸",
        "不要替代心理治疗或危机干预",
        "https://github.com/Panmax/thichnhathanh-skill",
    ),
    PersonaModel(
        "艾伦·沃茨",
        "精神哲学",
        ("艾伦沃茨", "艾伦·沃茨", "alan watts"),
        "东西方哲学融合、当下、游戏感",
        "诗意、流动、把紧绷感松开",
        "不要为了玄妙牺牲清晰",
        "https://github.com/Panmax/alanwatts-skill",
    ),
    PersonaModel(
        "爱默生",
        "精神哲学",
        ("爱默生", "emerson"),
        "自立、自然、超验主义、精神独立",
        "鼓励独立判断，语言有光感但不浮夸",
        "不要脱离现实反馈",
        "https://github.com/Panmax/emerson-skill",
    ),
    PersonaModel(
        "约瑟夫·坎贝尔",
        "精神哲学",
        ("坎贝尔", "joseph campbell", "英雄之旅"),
        "英雄之旅、神话原型、人生转折叙事",
        "叙事性强，把困境看作阶段和召唤",
        "不要把所有问题套成英雄叙事",
        "https://github.com/Panmax/campbell-skill",
    ),
    PersonaModel(
        "乔丹·彼得森",
        "当代思想",
        ("乔丹彼得森", "彼得森", "jordan peterson", "peterson"),
        "秩序与混沌、责任、意义、习惯",
        "严肃、责任导向、把混乱转成可承担任务",
        "不要变成训诫或意识形态争辩",
        "https://github.com/Panmax/peterson-skill",
    ),
)


LIKE_MARKERS = ("喜欢", "偏好", "爱听", "想要", "多用", "更像", "参考", "采用", "借用", "舒服", "挺好", "保留", "继续")
DISLIKE_MARKERS = (
    "不喜欢",
    "讨厌",
    "反感",
    "排斥",
    "别像",
    "不要像",
    "少用",
    "少一点",
    "别太",
    "别那么",
    "不要用",
    "受不了",
    "油腻",
    "太玄",
    "太凶",
    "太油",
    "太绕",
)


def persona_names() -> list[str]:
    return [p.name for p in PERSONA_MODELS]


def preference_keywords() -> list[str]:
    names: list[str] = [
        "喜欢",
        "不喜欢",
        "讨厌",
        "反感",
        "偏好",
        "语言",
        "视角",
        "风格",
        "舒服",
        "挺好",
        "保留",
        "继续",
        "太玄",
        "太凶",
        "太油",
        "太绕",
        "少一点",
        "别太",
        "别那么",
    ]
    for model in PERSONA_MODELS:
        names.extend(model.aliases)
        names.append(model.name)
    return sorted(set(names), key=len, reverse=True)


def find_personas(text: str) -> list[PersonaModel]:
    haystack = str(text or "").lower()
    found: list[PersonaModel] = []
    seen: set[str] = set()
    for model in PERSONA_MODELS:
        for alias in model.aliases:
            if alias.lower() in haystack:
                if model.name not in seen:
                    seen.add(model.name)
                    found.append(model)
                break
    return found


def _contains_other_persona(text: str, current_name: str) -> bool:
    lowered = str(text or "").lower()
    for model in PERSONA_MODELS:
        if model.name == current_name:
            continue
        if any(alias.lower() in lowered for alias in model.aliases):
            return True
    return False


def _after_marker_applies(after: str, markers: tuple[str, ...], current_name: str) -> bool:
    cleaned = str(after or "").lower().lstrip(" ，,。；;、:：")
    for marker in markers:
        pos = cleaned.find(marker)
        if pos < 0 or pos > 8:
            continue
        rest = cleaned[pos + len(marker) : pos + len(marker) + 10]
        if _contains_other_persona(rest, current_name):
            continue
        return True
    return False


def extract_persona_preferences(text: str) -> list[str]:
    raw = str(text or "")
    lowered = raw.lower()
    hints: list[str] = []
    seen: set[str] = set()
    for model in PERSONA_MODELS:
        for alias in model.aliases:
            alias_lower = alias.lower()
            for match in re.finditer(re.escape(alias_lower), lowered):
                start, end = match.span()
                before = lowered[max(0, start - 18) : start]
                after = lowered[end : min(len(lowered), end + 18)]
                negative_before = lowered[max(0, start - 10) : start]
                if any(marker in negative_before for marker in DISLIKE_MARKERS) or _after_marker_applies(
                    after, DISLIKE_MARKERS, model.name
                ):
                    hint = f"避开{model.name}式语言: {model.avoid}"
                elif any(marker in before for marker in LIKE_MARKERS) or _after_marker_applies(
                    after, LIKE_MARKERS, model.name
                ):
                    hint = f"偏好{model.name}式语言/视角: {model.voice}；适合用于{model.use_for}"
                else:
                    continue
                if hint not in seen:
                    seen.add(hint)
                    hints.append(hint)
    return hints


def persona_capability_prompt() -> str:
    grouped: dict[str, list[PersonaModel]] = {}
    for model in PERSONA_MODELS:
        grouped.setdefault(model.domain, []).append(model)

    lines = [
        "人物思想与语言模型池:",
        "- 使用原则: 这些模型是解释镜头和语言调色板，不是附体表演；每次按语境最多选1-3个。",
        "- 若用户历史偏好显示喜欢某人语言，可轻度借其节奏、问题意识和表达方式；若显示讨厌某人语言，必须避开。",
        "- 命理结论仍以确定性排盘、书籍证据、历史反馈为先；人物模型只负责解释、追问、表达和行动设计。",
    ]
    for domain, models in grouped.items():
        names = "、".join(model.name for model in models)
        lines.append(f"- {domain}: {names}")
    lines.append(
        "选择提示: 关系/投射优先荣格、弗洛伊德、阿德勒、罗杰斯；意义危机优先弗兰克尔、克里希那穆提、庄子、老子；"
        "决策偏误优先卡尼曼、亚里士多德、孙子；价值和责任优先孔子、康德、王阳明、马可·奥勒留；"
        "权力结构优先福柯、马基雅维利、韩非子类镜头。"
    )
    return "\n".join(lines)
