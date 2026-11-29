from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path
import codecs
import json
import re


SUMMARY_START = "=== LOG SUMMARY ==="
SUMMARY_END = "=== END LOG SUMMARY ==="

TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,24}|[\u4e00-\u9fff]{2,10}")

STOPWORDS = {
    "这个",
    "那个",
    "一下",
    "请问",
    "请你",
    "然后",
    "就是",
    "一个",
    "我们",
    "你们",
    "可以",
    "需要",
    "怎么",
    "如何",
    "现在",
    "今天",
    "昨天",
    "就是要",
    "普通",
    "模式",
    "开始",
    "分析",
    "回复",
    "用户",
    "系统",
    "日志",
    "总结",
}

DOMAIN_TERMS = [
    "八字",
    "解盘",
    "排盘",
    "命盘",
    "四柱",
    "日主",
    "格局",
    "用神",
    "十神",
    "旺衰",
    "喜忌",
    "大运",
    "流年",
    "合婚",
    "事业",
    "财运",
    "婚恋",
    "健康",
    "学习",
    "偏好",
    "模板",
    "自然对话",
    "ocr",
]


class SessionLogger:
    def __init__(self, memory_dir: Path) -> None:
        self.logs_dir = Path(memory_dir) / "logs"
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _now_local() -> datetime:
        return datetime.now().astimezone()

    def _today_file(self) -> Path:
        name = self._now_local().date().isoformat() + ".log"
        return self.logs_dir / name

    def _latest_previous_file(self) -> Path | None:
        today_name = self._today_file().name
        candidates = sorted([p for p in self.logs_dir.glob("*.log") if p.name != today_name])
        if not candidates:
            return None
        return candidates[-1]

    def on_startup(self, context: dict | None = None) -> None:
        previous = self._latest_previous_file()
        if previous:
            self.refresh_summary(previous)
        event = {"event": "startup"}
        if context:
            event["context"] = context
        self.append_event(event)

    def on_shutdown(self) -> None:
        self.append_event({"event": "shutdown"})

    @staticmethod
    def _ensure_utf8_bom(path: Path) -> None:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(codecs.BOM_UTF8)
            return
        raw = path.read_bytes()
        if raw.startswith(codecs.BOM_UTF8):
            return
        path.write_bytes(codecs.BOM_UTF8 + raw)

    @staticmethod
    def _read_text(path: Path) -> str:
        return path.read_text(encoding="utf-8-sig", errors="replace")

    @staticmethod
    def _write_text(path: Path, content: str) -> None:
        path.write_text(content, encoding="utf-8-sig")

    def append_event(self, event: dict) -> None:
        log_path = self._today_file()
        self._ensure_utf8_bom(log_path)
        payload = {
            "ts": self._now_local().isoformat(),
            **event,
        }
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False))
            f.write("\n")

    @staticmethod
    def _strip_summary_block(raw: str) -> str:
        text = raw.lstrip("\ufeff")
        if not text.startswith(SUMMARY_START):
            return text
        end_pos = text.find(SUMMARY_END)
        if end_pos == -1:
            return text
        body = text[end_pos + len(SUMMARY_END) :]
        return body.lstrip("\r\n")

    @staticmethod
    def _parse_events(raw_body: str) -> list[dict]:
        events: list[dict] = []
        for line in raw_body.splitlines():
            item = line.strip()
            if not item or not item.startswith("{"):
                continue
            try:
                parsed = json.loads(item)
            except Exception:
                continue
            if isinstance(parsed, dict):
                events.append(parsed)
        return events

    @staticmethod
    def _extract_keywords(text: str) -> list[str]:
        lowered = text.lower()
        counter = Counter()
        for term in DOMAIN_TERMS:
            if term in lowered:
                counter[term] += 2
        for token in TOKEN_RE.findall(text):
            tok = token.strip().lower()
            if len(tok) < 2:
                continue
            if tok in STOPWORDS:
                continue
            counter[tok] += 1
        return [w for w, _ in counter.most_common(20)]

    def _build_summary(self, log_path: Path, events: list[dict]) -> str:
        asks = [e for e in events if str(e.get("event", "")) == "ask"]
        startups = [e for e in events if str(e.get("event", "")) == "startup"]
        shutdowns = [e for e in events if str(e.get("event", "")) == "shutdown"]

        mode_counter = Counter()
        model_counter = Counter()
        keyword_counter = Counter()
        ref_counter = Counter()
        image_count = 0
        recent_questions: list[str] = []

        for ask in asks:
            mode = str(ask.get("mode", "")).strip() or "unknown"
            mode_counter[mode] += 1

            llm = ask.get("llm", {})
            if isinstance(llm, dict):
                model = str(llm.get("model", "")).strip() or str(llm.get("used", "")).strip() or "unknown"
            else:
                model = "unknown"
            model_counter[model] += 1

            if bool(ask.get("has_image", False)):
                image_count += 1

            question = str(ask.get("question", "")).strip()
            if question:
                recent_questions.append(question)

            merged_text = " ".join(
                [
                    question,
                    str(ask.get("used_query", "")),
                    " ".join([str(x) for x in ask.get("style_preferences", []) if x]),
                ]
            )
            for kw in self._extract_keywords(merged_text):
                keyword_counter[kw] += 1

            refs = ask.get("reference_titles", [])
            if isinstance(refs, list):
                for title in refs:
                    t = str(title).strip()
                    if t:
                        ref_counter[t] += 1

        mode_text = " | ".join([f"{k}:{v}" for k, v in mode_counter.most_common()]) or "无"
        model_text = " | ".join([f"{k}:{v}" for k, v in model_counter.most_common(5)]) or "无"
        keyword_text = "、".join([k for k, _ in keyword_counter.most_common(12)]) or "无"
        refs_text = "、".join([k for k, _ in ref_counter.most_common(5)]) or "无"

        lines = [
            SUMMARY_START,
            f"生成时间: {self._now_local().isoformat()}",
            f"日志日期: {log_path.stem}",
            f"事件统计: 全部{len(events)} | 问答{len(asks)} | 启动{len(startups)} | 关闭{len(shutdowns)}",
            f"图片问答次数: {image_count}",
            f"模式分布: {mode_text}",
            f"模型分布: {model_text}",
            f"关键词: {keyword_text}",
            f"高频资料: {refs_text}",
            "会话摘要:",
        ]

        if asks:
            lines.append(f"- 当日以 {mode_counter.most_common(1)[0][0]} 模式为主，已累计 {len(asks)} 次问答。")
            if keyword_counter:
                lines.append(f"- 关注主题集中在：{ '、'.join([k for k, _ in keyword_counter.most_common(5)]) }。")
            if ref_counter:
                lines.append(f"- 常用资料包括：{ '、'.join([k for k, _ in ref_counter.most_common(3)]) }。")
        else:
            lines.append("- 本日志暂无 ask 事件，主要是启动或维护记录。")

        lines.append("最近问题:")
        if recent_questions:
            for i, q in enumerate(recent_questions[-5:], start=1):
                lines.append(f"{i}. {q}")
        else:
            lines.append("无")

        lines.append(SUMMARY_END)
        return "\n".join(lines)

    def refresh_summary(self, log_path: Path) -> None:
        if not log_path.exists():
            return
        self._ensure_utf8_bom(log_path)
        raw = self._read_text(log_path)
        body = self._strip_summary_block(raw)
        events = self._parse_events(body)
        summary = self._build_summary(log_path, events)
        clean_body = body.lstrip("\r\n")
        if clean_body and not clean_body.endswith("\n"):
            clean_body += "\n"
        final_text = summary + "\n\n" + clean_body
        self._write_text(log_path, final_text)
