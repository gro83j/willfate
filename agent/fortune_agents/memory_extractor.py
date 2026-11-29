from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from typing import Any


@dataclass(frozen=True)
class ExtractedMemory:
    kind: str
    content: str
    tags: str
    importance: int = 6
    metadata: dict[str, Any] | None = None


class Mem0OptionalAdapter:
    """Best-effort mem0 sink. Local extraction remains the source of truth."""

    def __init__(self, user_id: str = "primary") -> None:
        self.user_id = user_id
        self.enabled = os.getenv("DESTINY_MEM0_ENABLED", "").strip().lower() in {"1", "true", "yes", "y", "on"}
        self._client: Any | None = None
        self._error = ""
        if self.enabled:
            self._client = self._build_client()

    def _build_client(self) -> Any | None:
        try:
            try:
                from mem0 import MemoryClient  # type: ignore

                return MemoryClient()
            except Exception:
                from mem0 import Memory  # type: ignore

                return Memory()
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            return None

    def add(self, *, question: str, reply: str, metadata: dict[str, Any]) -> dict[str, Any]:
        if not self.enabled:
            return {"enabled": False, "used": False}
        if self._client is None:
            return {"enabled": True, "used": False, "error": self._error or "mem0 client unavailable"}
        messages = [
            {"role": "user", "content": question},
            {"role": "assistant", "content": reply},
        ]
        try:
            result = self._client.add(messages, user_id=self.user_id, metadata=metadata)
            return {"enabled": True, "used": True, "result_preview": str(result)[:500]}
        except Exception as exc:
            return {"enabled": True, "used": False, "error": f"{type(exc).__name__}: {exc}"}


class LangMemStyleExtractor:
    """Small deterministic extraction layer inspired by mem0/LangMem.

    It stores compact, retrievable memories while keeping raw sessions intact.
    The goal is durability and recall quality, not replacing the full transcript.
    """

    EMOTION_WORDS = {
        "焦虑": ["焦虑", "慌", "不安", "担心", "害怕", "恐惧", "紧张"],
        "难过": ["难过", "伤心", "崩溃", "委屈", "失落", "痛苦", "绝望"],
        "孤独": ["孤独", "孤单", "没人懂", "被抛下", "不被理解"],
        "愤怒": ["生气", "愤怒", "火大", "气死", "怨", "恨"],
        "纠结": ["纠结", "犹豫", "反复", "放不下", "拧巴"],
        "依恋": ["想他", "想她", "舍不得", "依赖", "眷恋", "复合"],
        "羞耻": ["丢脸", "羞耻", "自责", "内疚", "觉得自己不好"],
    }
    RELATION_WORDS = [
        "男朋友",
        "女朋友",
        "前任",
        "暧昧",
        "对象",
        "伴侣",
        "老公",
        "老婆",
        "父母",
        "妈妈",
        "爸爸",
        "朋友",
        "同事",
    ]
    PREF_WORDS = ["我喜欢", "我不喜欢", "我希望", "我需要", "我讨厌", "别", "不要", "以后", "记住"]
    COPING_WORDS = [
        "让我舒服",
        "对我有用",
        "很有用",
        "有效",
        "能缓解",
        "安慰我",
        "支撑我",
        "陪我",
        "提醒我",
        "直接说",
    ]
    TRIGGER_WORDS = ["一想到", "每次", "只要", "看到", "听到", "被", "触发", "刺激"]

    def __init__(self, existing_contents: set[str] | None = None) -> None:
        self.existing_contents = existing_contents or set()

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _clean(text: str, limit: int = 420) -> str:
        value = (text or "").strip()
        value = re.sub(r"\s+", " ", value)
        return value if len(value) <= limit else value[:limit].rstrip() + "..."

    @staticmethod
    def _sentences(text: str) -> list[str]:
        raw = re.split(r"(?<=[。！？!?；;])\s*|\n+", text or "")
        return [s.strip() for s in raw if len(s.strip()) >= 4]

    @staticmethod
    def _fingerprint(kind: str, content: str) -> str:
        raw = f"{kind}\n{content}".encode("utf-8", errors="ignore")
        return hashlib.sha1(raw).hexdigest()[:16]

    def _append(self, items: list[ExtractedMemory], item: ExtractedMemory) -> None:
        if len(item.content) < 8:
            return
        fp = self._fingerprint(item.kind, item.content)
        if fp in self.existing_contents:
            return
        meta = dict(item.metadata or {})
        meta.setdefault("fingerprint", fp)
        payload = ExtractedMemory(
            kind=item.kind,
            content=item.content,
            tags=item.tags,
            importance=item.importance,
            metadata=meta,
        )
        items.append(payload)
        self.existing_contents.add(fp)

    @staticmethod
    def _has_any(text: str, words: list[str]) -> bool:
        return any(w in text for w in words)

    def _emotion_labels(self, text: str) -> list[str]:
        labels = []
        for label, words in self.EMOTION_WORDS.items():
            if self._has_any(text, words):
                labels.append(label)
        return labels

    def extract(self, *, question: str, reply: str, response_mode: str = "chat") -> list[ExtractedMemory]:
        q = self._clean(question, 1600)
        r = self._clean(reply, 1600)
        combined = f"{q}\n{r}"
        now = self.now()
        items: list[ExtractedMemory] = []

        for sent in self._sentences(q):
            if self._has_any(sent, self.PREF_WORDS):
                self._append(
                    items,
                    ExtractedMemory(
                        kind="preference",
                        content=f"用户偏好/边界: {self._clean(sent, 260)}",
                        tags="personal,preference,langmem,mem0",
                        importance=8,
                        metadata={"extracted_at": now, "source": "question"},
                    ),
                )

        labels = self._emotion_labels(q)
        if labels:
            label_text = ",".join(labels)
            self._append(
                items,
                ExtractedMemory(
                    kind="emotional_pattern",
                    content=f"用户近期表达的情绪主题: {label_text}。原话线索: {self._clean(q, 360)}",
                    tags=f"personal,emotion,{label_text},langmem,mem0",
                    importance=8,
                    metadata={"extracted_at": now, "source": "question", "emotion_labels": labels},
                ),
            )

        relation_hits = [w for w in self.RELATION_WORDS if w in q]
        if relation_hits:
            self._append(
                items,
                ExtractedMemory(
                    kind="relationship_context",
                    content=f"关系上下文: 用户提到 {','.join(relation_hits[:4])}；线索: {self._clean(q, 360)}",
                    tags="personal,relationship,emotion,langmem,mem0",
                    importance=8,
                    metadata={"extracted_at": now, "source": "question", "relations": relation_hits[:8]},
                ),
            )

        for sent in self._sentences(q):
            if self._has_any(sent, self.TRIGGER_WORDS) and self._emotion_labels(sent):
                self._append(
                    items,
                    ExtractedMemory(
                        kind="trigger",
                        content=f"情绪触发线索: {self._clean(sent, 280)}",
                        tags="personal,trigger,emotion,langmem,mem0",
                        importance=7,
                        metadata={"extracted_at": now, "source": "question"},
                    ),
                )

        for sent in self._sentences(q):
            if self._has_any(sent, self.COPING_WORDS):
                self._append(
                    items,
                    ExtractedMemory(
                        kind="coping_signal",
                        content=f"有效支撑方式线索: {self._clean(sent, 280)}",
                        tags="personal,coping,preference,langmem,mem0",
                        importance=7,
                        metadata={"extracted_at": now, "source": "conversation"},
                    ),
                )

        if response_mode == "reading" or self._has_any(q, ["八字", "命盘", "流年", "大运", "感情", "复合"]):
            self._append(
                items,
                ExtractedMemory(
                    kind="event_summary",
                    content=f"本次咨询主题: {self._clean(q, 320)}",
                    tags="personal,event,reading,langmem,mem0",
                    importance=6,
                    metadata={"extracted_at": now, "source": "question", "response_mode": response_mode},
                ),
            )

        if not items and len(q) >= 80 and self._has_any(q, ["我", "自己", "最近", "一直", "感觉"]):
            self._append(
                items,
                ExtractedMemory(
                    kind="event_summary",
                    content=f"用户自述近况: {self._clean(q, 360)}",
                    tags="personal,event,langmem,mem0",
                    importance=5,
                    metadata={"extracted_at": now, "source": "question"},
                ),
            )

        return items[:8]

    @staticmethod
    def serialize_content(item: ExtractedMemory) -> str:
        payload = {
            "memory": item.content,
            "kind": item.kind,
            "importance": item.importance,
            "metadata": item.metadata or {},
        }
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def display_content(stored_content: str) -> str:
        try:
            payload = json.loads(stored_content)
        except json.JSONDecodeError:
            return stored_content
        if isinstance(payload, dict) and payload.get("memory"):
            return str(payload["memory"])
        return stored_content
