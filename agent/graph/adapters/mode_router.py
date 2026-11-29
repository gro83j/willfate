from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ModeRoute:
    mode: str
    reason: str
    confidence: float
    uncertain: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


MODE_KEYWORDS = {
    "Cleanup": ["清理", "删除测试", "cleanup", "回滚测试"],
    "GraphAudit": ["图谱审查", "图数据库", "graph audit", "污染检查", "主体污染", "审计"],
    "EvidenceTrace": ["证据", "引用", "溯源", "依据", "evidence", "trace"],
    "ReadingCoach": ["读书", "书籍", "原文", "章节", "阅读"],
    "Divination": ["八字", "命盘", "解盘", "大运", "流年", "格局", "用神", "紫微", "六爻", "奇门"],
    "Mentor": ["导师", "规划", "建议", "策略", "怎么做", "复盘", "目标"],
    "Companion": ["难受", "委屈", "焦虑", "陪我", "情绪", "安慰", "崩溃", "压力"],
    "Fallback": ["不可用", "失败", "fallback", "降级"],
}


def route_mode(text: str, response_mode: str = "") -> ModeRoute:
    raw = str(text or "")
    lowered = raw.lower()
    if "截图" in raw and "ocr" in lowered and any(marker in raw for marker in ["规则", "别假装", "长期记忆", "临时分析"]):
        return ModeRoute(mode="Companion", reason="screenshot_ocr_memory_policy", confidence=0.82)
    explicit_modes = [
        ("ReadingCoach", ["读书教练模式", "用读书教练", "读书教练"]),
        ("Mentor", ["导师模式", "用导师模式", "导师"]),
    ]
    hard_companion_markers = [
        "别一上来就给建议",
        "不想听建议",
        "别给建议",
        "别给什么",
        "发财建议",
        "先陪我",
        "陪我说",
    ]
    if not any(marker.lower() in lowered for marker in hard_companion_markers):
        for mode, keywords in explicit_modes:
            for keyword in keywords:
                if keyword.lower() in lowered:
                    return ModeRoute(mode=mode, reason=f"explicit_mode:{keyword}", confidence=0.92)

    companion_first = [
        "别一上来就给建议",
        "不想听建议",
        "别给建议",
        "别给什么",
        "发财建议",
        "先陪我",
        "陪我说",
        "心里空",
        "空一块",
        "空劲",
        "有点烦",
    ]
    for marker in companion_first:
        if marker.lower() in lowered:
            return ModeRoute(mode="Companion", reason=f"companion_first:{marker}", confidence=0.9)

    for mode, keywords in MODE_KEYWORDS.items():
        for keyword in keywords:
            if keyword.lower() in lowered:
                return ModeRoute(mode=mode, reason=f"keyword:{keyword}", confidence=0.86)

    if response_mode == "reading":
        return ModeRoute(mode="Divination", reason="response_mode:reading", confidence=0.76)
    if response_mode == "chat":
        return ModeRoute(mode="Companion", reason="response_mode:chat_default", confidence=0.58, uncertain=True)

    return ModeRoute(mode="Companion", reason="safe_default", confidence=0.52, uncertain=True)
