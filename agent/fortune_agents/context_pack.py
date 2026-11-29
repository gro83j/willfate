from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import sqlite3
from typing import Any

from .confirmed_charts import CONFIRMED_CHART_PROFILE_KEY, compact_confirmed_chart_for_context
from .memory_extractor import LangMemStyleExtractor


@dataclass
class UserContextPack:
    profile_id: str
    generated_at: str
    structured_profile: dict[str, Any] = field(default_factory=dict)
    psychological_profile: str = ""
    current_state: list[str] = field(default_factory=list)
    stable_traits: list[str] = field(default_factory=list)
    preferences: list[str] = field(default_factory=list)
    emotional_patterns: list[str] = field(default_factory=list)
    relationship_context: list[str] = field(default_factory=list)
    self_improvement_rules: list[str] = field(default_factory=list)
    graph_context: list[str] = field(default_factory=list)

    def to_prompt_text(self, limit_chars: int = 5200) -> str:
        sections: list[str] = []
        if self.structured_profile:
            compact = {
                key: value
                for key, value in self.structured_profile.items()
                if key
                in {
                    "name",
                    "gender",
                    "birth_place",
                    "gregorian_birth",
                    "true_solar_time",
                    "bazi",
                }
                and str(value or "").strip()
            }
            if compact:
                sections.append("结构化基础资料:\n" + json.dumps(compact, ensure_ascii=False))
            confirmed_chart = compact_confirmed_chart_for_context(
                self.structured_profile.get(CONFIRMED_CHART_PROFILE_KEY)
            )
            if confirmed_chart:
                sections.append("已确认命盘缓存:\n" + json.dumps(confirmed_chart, ensure_ascii=False))
        if self.psychological_profile:
            sections.append("长期心理画像与个性化指令:\n" + self.psychological_profile)
        if self.current_state:
            sections.append("当前状态/近期主题:\n" + "\n".join(f"- {x}" for x in self.current_state[:8]))
        if self.stable_traits:
            sections.append("稳定特质:\n" + "\n".join(f"- {x}" for x in self.stable_traits[:8]))
        if self.preferences:
            sections.append("表达与互动偏好:\n" + "\n".join(f"- {x}" for x in self.preferences[:8]))
        if self.emotional_patterns:
            sections.append("情绪模式/触发线索:\n" + "\n".join(f"- {x}" for x in self.emotional_patterns[:8]))
        if self.relationship_context:
            sections.append("关系上下文:\n" + "\n".join(f"- {x}" for x in self.relationship_context[:6]))
        if self.self_improvement_rules:
            sections.append("已确认的自我改进规则:\n" + "\n".join(f"- {x}" for x in self.self_improvement_rules[:8]))
        if self.graph_context:
            sections.append("时间图谱上下文:\n" + "\n".join(f"- {x}" for x in self.graph_context[:8]))
        text = "\n\n".join(sections).strip() or "暂无稳定用户画像。"
        return text if len(text) <= limit_chars else text[:limit_chars].rstrip() + "..."

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "generated_at": self.generated_at,
            "structured_profile": self.structured_profile,
            "psychological_profile": self.psychological_profile,
            "current_state": self.current_state,
            "stable_traits": self.stable_traits,
            "preferences": self.preferences,
            "emotional_patterns": self.emotional_patterns,
            "relationship_context": self.relationship_context,
            "self_improvement_rules": self.self_improvement_rules,
            "graph_context": self.graph_context,
        }


class UserContextPackBuilder:
    def __init__(self, memory_dir: Path, memory_conn: sqlite3.Connection) -> None:
        self.memory_dir = Path(memory_dir)
        self.conn = memory_conn

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _clip(text: str, limit: int = 420) -> str:
        cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
        return cleaned if len(cleaned) <= limit else cleaned[:limit].rstrip() + "..."

    @staticmethod
    def _dedup(items: list[str], limit: int) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in items:
            text = item.strip()
            if not text or text in seen:
                continue
            seen.add(text)
            out.append(text)
            if len(out) >= limit:
                break
        return out

    def empty(self, profile_id: str = "test") -> UserContextPack:
        return UserContextPack(profile_id=profile_id, generated_at=self._now())

    def _load_structured_profile(self, profile_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT payload_json FROM profiles WHERE profile_id = ?",
            (profile_id,),
        ).fetchone()
        if row is None:
            return {}
        try:
            return json.loads(str(row["payload_json"]))
        except Exception:
            return {}

    def _load_psychological_profile(self, profile_id: str) -> str:
        safe_profile_id = str(profile_id or "").replace(":", "_")
        candidates = [self.memory_dir / "profiles" / f"{safe_profile_id}_psychological_profile.md"]
        if str(profile_id or "").strip() in {"", "primary"}:
            candidates.append(self.memory_dir / "profiles" / "primary_psychological_profile.md")
        for path in candidates:
            if path.exists():
                text = path.read_text(encoding="utf-8", errors="replace").strip()
                return self._clip(text, 2200)
        return ""

    def _load_memory_items(self, kinds: set[str], limit: int = 20) -> list[str]:
        placeholders = ",".join("?" for _ in kinds)
        rows = self.conn.execute(
            f"""
            SELECT kind, tags, content, created_at
            FROM memories
            WHERE kind IN ({placeholders})
            ORDER BY id DESC
            LIMIT ?
            """,
            (*sorted(kinds), int(limit)),
        ).fetchall()
        items: list[str] = []
        for row in rows:
            content = str(row["content"] or "")
            display = LangMemStyleExtractor.display_content(content)
            items.append(self._clip(display, 360))
        return items

    def _load_self_improvement_rules(self) -> list[str]:
        # Only reviewed HOT rules may enter runtime context. Pending/candidate
        # learning events are untrusted audit data and stay in reports.
        marker_begin = "<!-- learning-engine:confirmed-begin -->"
        marker_end = "<!-- learning-engine:confirmed-end -->"
        files = [self.memory_dir / "self-improving" / "memory.md"]
        rules: list[str] = []
        for path in files:
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if marker_begin not in text or marker_end not in text:
                continue
            text = text.split(marker_begin, 1)[1].split(marker_end, 1)[0]
            lines = text.splitlines()
            for line in reversed(lines):
                stripped = line.strip()
                if not stripped or stripped.startswith("<!--"):
                    continue
                if not stripped.startswith("- "):
                    continue
                stripped = stripped[2:].split("<!--", 1)[0].strip()
                rules.append(self._clip(stripped, 300))
                if len(rules) >= 10:
                    break
            if len(rules) >= 10:
                break
        return self._dedup(rules, 8)

    @staticmethod
    def _state_from_memories(items: list[str]) -> list[str]:
        state_markers = ["最近", "当前", "现在", "计划", "工作", "交易", "系统", "目标", "压力", "状态"]
        return [x for x in items if any(marker in x for marker in state_markers)]

    def build(
        self,
        *,
        profile_id: str = "primary",
        query: str = "",
        graph_context: list[str] | None = None,
    ) -> UserContextPack:
        if str(profile_id or "").strip() not in {"", "primary"}:
            return UserContextPack(
                profile_id=profile_id,
                generated_at=self._now(),
                structured_profile=self._load_structured_profile(profile_id),
                psychological_profile=self._load_psychological_profile(profile_id),
                graph_context=self._dedup(graph_context or [], 8),
            )
        event_items = self._load_memory_items({"event_summary", "stable_fact"}, limit=18)
        preference_items = self._load_memory_items({"preference", "user_preference"}, limit=12)
        emotion_items = self._load_memory_items({"emotional_pattern", "trigger", "coping_signal"}, limit=16)
        relation_items = self._load_memory_items({"relationship_context"}, limit=10)
        current_state = self._state_from_memories(event_items)
        if query:
            query_hits = self._load_query_relevant_items(query, limit=8)
            current_state = query_hits + current_state
        return UserContextPack(
            profile_id=profile_id,
            generated_at=self._now(),
            structured_profile=self._load_structured_profile(profile_id),
            psychological_profile=self._load_psychological_profile(profile_id),
            current_state=self._dedup(current_state or event_items, 8),
            stable_traits=self._dedup(event_items, 8),
            preferences=self._dedup(preference_items, 8),
            emotional_patterns=self._dedup(emotion_items, 8),
            relationship_context=self._dedup(relation_items, 6),
            self_improvement_rules=self._load_self_improvement_rules(),
            graph_context=self._dedup(graph_context or [], 8),
        )

    def _load_query_relevant_items(self, query: str, limit: int = 8) -> list[str]:
        tokens = [t for t in re.split(r"[^\w\u4e00-\u9fff]+", query) if len(t.strip()) >= 2]
        if not tokens:
            return []
        clauses = []
        params: list[str | int] = []
        for token in tokens[:5]:
            clauses.append("content LIKE ?")
            params.append(f"%{token}%")
        params.append(int(limit))
        try:
            rows = self.conn.execute(
                f"""
                SELECT content
                FROM memories
                WHERE kind NOT LIKE 'session_%' AND ({" OR ".join(clauses)})
                ORDER BY id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        except Exception:
            return []
        return [
            self._clip(LangMemStyleExtractor.display_content(str(row["content"] or "")), 360)
            for row in rows
        ]
