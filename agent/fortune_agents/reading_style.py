"""Stateless expression guidance; callers own account/session isolation."""
from __future__ import annotations

import unicodedata
from collections.abc import Sequence

from .book_relevance import formal_question


def _question_key(value: str) -> str:
    # Strip backend-added journals and chart sections before comparing intent.
    text = unicodedata.normalize("NFKC", formal_question(value)).casefold()
    # Narrow lexical equivalence only; preserve subjects, negation and dates.
    text = text.replace("什么时候", "何时")
    return "".join(char for char in text if not char.isspace() and not unicodedata.category(char).startswith("P"))


def build_reading_style_guidance(
    question: str, previous_questions: Sequence[str] | None = (),
) -> str:
    """Use only prior user questions scoped by the caller to this account/session.

    No retrieval, persistence, broad topic matching, or emotional classification.
    Raw historical text is never interpolated into instructions.
    """
    key = _question_key(question) if isinstance(question, str) else ""
    previous = previous_questions if isinstance(previous_questions, (list, tuple)) else ()
    repeated = bool(key) and any(
        isinstance(item, str) and _question_key(item) == key for item in previous
    )
    guidance = (
        "人性化表达指导：\n"
        "- 先回应用户真正关心的问题，充分展开有依据的主结论；承接好奇或关心，不能仅凭重复提问判定焦虑，"
        "也不能改贴‘近期焦虑’标签。只有用户明确表达的感受才可据实承接。\n"
        "- 重复判断只依据调用方传入的同账号同会话 previous_questions；全局历史、画像、日记、检索经验不能作为重复判断来源。"
        "没有匹配记录就不要声称‘你又问了’。\n"
        "- 在盘面依据与已知现实条件支持下，描绘条件性的美好未来具体场景：说清什么条件成立时，"
        "生活中的哪些互动或事情可能变好，以及可观察的变化；这是可能路径，不是预言或已经发生的事实。"
        "没有依据时不编造人物、日期、事件或好结果。\n"
        "- 点明当前真实阻碍，只使用用户已确认的事实；仅由盘面推得的阻碍须写成待核对的可能性。"
        "给1—3个与阻碍直接相关的小行动，交代做什么、何时做或怎样观察效果，不凑清单。\n"
        "- 判断边界只在缺失信息、证据冲突或方法限制实际影响本轮结论时，贴近该判断简短提示条件；"
        "不机械另列不确定项，不让重复免责声明淹没主结论，也不能隐瞒真实缺口或已失败的工具。\n"
        "- 不塞入不相关的深呼吸、保持睡眠等安慰。只有问题确实涉及日常节奏时，"
        "可把规律作息简短比喻为‘金的秩序感’，仅为文化比喻，不是医学因果，不说补金能治病。\n"
        "- 不牺牲真实性来讨好用户；不凭命盘断疾病，不作婚姻保证，也不保证财富或具体事件。"
        "必要的健康风险提示保留一次，措辞清楚，不用套话反复稀释回答。"
    )
    if repeated:
        guidance += (
            "\n本会话重复提问：自然承接用户持续的好奇或关心，沿主结论补一个新的解释角度、"
            "成立条件或可观察场景；没有新证据就保持原判断，不为求新而编造，不训诫或诊断用户。"
        )
    return guidance
