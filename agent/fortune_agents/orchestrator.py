from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
import shutil
import json
import importlib.util
import os
import re
import subprocess
import sys
import time
from typing import Any, Callable

from .config import Settings
from .chart_verifier import ChartVerifier
from .confirmed_charts import (
    CONFIRMED_CHART_PROFILE_KEY,
    attach_bazi_chart_to_profile,
    chart_refresh_requested,
    confirmed_chart_needs_refresh,
    get_cached_bazi_chart,
    build_confirmed_chart_profile,
)
from .context_pack import UserContextPackBuilder
from .growth_context import build_growth_context
from .meaning_support import extract_meaning_report, finalize_meaning_support
from .reading_evidence import chart_fact_text, enforce_timing_boundary, snapshot_context_text
from .destiny_governance import build_canonical_input, direct_reading_contract_note, readiness_from_capability
from .divination_snapshot import (
    build_divination_snapshot,
    dynamic_coverage_status,
    enrich_profile_location,
    format_dynamic_repair_failure_block,
    format_snapshot_for_prompt,
    mark_dynamic_repair,
    needs_divination_snapshot,
)
from .evaluation import run_evaluation_set
from .external_corpus_governance import (
    allowed_corpus_use,
    default_renhuai_manifest,
    summarize_manifest_for_prompt,
    validate_external_manifest,
)
from .graphiti_adapter import GraphitiTemporalAdapter
from .interpretation_contract import InterpretationContract
from . import learning_engine
from .llm_agent import LLMAnswerer
from .memory_extractor import LangMemStyleExtractor, Mem0OptionalAdapter
from .memory_db import MemoryDB
from .observability import LangfuseTraceAdapter
from .ocr_agent import VisionAgent
from .persona_registry import extract_persona_preferences, preference_keywords as persona_preference_keywords
from .quality_eval import PersonalizationEvaluator
from .renhuai_ziwei_adapter import renhuai_adapter_health, run_renhuai_ziwei
from .retriever import HybridRetriever, SearchResult
from .book_relevance import excluded_personal_book, formal_question, contextual_book_query
from .session_logger import SessionLogger
from .temporal_scope import current_user_question, extract_temporal_scope
from graph.adapters.book_vector_client import BookVectorClient
from graph.adapters.graph_context_builder import GraphContextBuilder
from graph.adapters.graph_memory_writer import GraphMemoryWriter, GraphRouteBundle
from graph.adapters.subject_router import (
    PRIMARY_SUBJECT_ID,
    SubjectRoute,
    is_third_party_chart_request,
    load_subject_routing_policy,
    subject_boundary_instruction,
    subject_boundary_prefix,
    subject_display_name,
)
from graph.evaluation.run_smoke import run_smoke as run_graph_smoke


EVIDENCE_TRACE_MODES = {"Divination", "EvidenceTrace", "ReadingCoach"}

CITATION_REQUEST_MARKERS = (
    "依据",
    "证据",
    "出处",
    "引用",
    "来源",
    "哪本书",
    "原文",
    "书里",
    "书上",
    "为什么",
    "凭什么",
    "置信",
    "反证",
    "校准",
    "严谨",
    "证明",
    "cite",
    "citation",
    "source",
    "evidence",
    "reference",
    "basis",
    "why",
)
CITATION_SUPPRESS_MARKERS = (
    "别引用",
    "不要引用",
    "不用引用",
    "少引用",
    "别老引用",
    "不要老引用",
    "别提证据",
    "不要提证据",
    "别老提证据",
    "不要老提证据",
    "少讲依据",
    "别讲依据",
    "自然聊",
    "像聊天",
    "别像论文",
    "不要像论文",
    "别分点",
    "不要分点",
)
SUBSTANTIVE_CHAT_MARKERS = (
    "怎么看",
    "判断",
    "分析",
    "建议",
    "决策",
    "选择",
    "事业",
    "工作",
    "关系",
    "感情",
    "心理",
    "命理",
    "八字",
    "修行",
    "道家",
    "风险",
    "模式",
    "原因",
    "底层",
    "框架",
    "预测",
    "strategy",
    "decision",
    "analyze",
    "advice",
)
CASUAL_CHAT_MARKERS = (
    "早",
    "晚安",
    "在吗",
    "嗯",
    "好",
    "谢谢",
    "哈哈",
    "聊聊",
    "陪我",
    "烦",
    "难受",
    "累",
)

DYNAMIC_COVERAGE_MISSING_MARKERS = (
    "没有覆盖",
    "未覆盖",
    "缺少",
    "需要补排",
    "无法锁定",
)
DYNAMIC_EVIDENCE_MARKERS = (
    "流月",
    "流日",
    "逐日紫微",
    "行运",
    "行運",
    "动态盘",
    "動態盤",
    "窄窗口",
)


@dataclass
class AskResponse:
    question: str
    used_query: str
    timestamp: str
    ocr: dict | None
    chart: dict | None
    references: list[dict]
    reply: str
    llm: dict
    workflow: list[str]
    recommendation: str
    verification: dict | None = None
    contract: dict | None = None
    divination: dict | None = None
    graph: dict | None = None
    support: dict | None = None
    book_evidence: dict | None = None
    judgment_boundary: dict | None = None


class DestinyStudioAgentSystem:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.memory_db = MemoryDB(settings.memory_db_path)
        self.memory_db.init_schema()
        if settings.book_db_path.resolve() == settings.memory_db_path.resolve():
            self.book_db = self.memory_db
        else:
            self.book_db = MemoryDB(settings.book_db_path)
            self.book_db.init_schema()
        self.db = self.memory_db
        self.retriever = HybridRetriever(settings, self.memory_db, self.book_db)
        self.mem0 = Mem0OptionalAdapter(user_id=os.getenv("DESTINY_MEM0_USER_ID", "primary"))
        self.context_builder = UserContextPackBuilder(settings.memory_dir, self.memory_db.conn)
        self.graphiti = GraphitiTemporalAdapter(settings.memory_dir)
        self.quality_evaluator = PersonalizationEvaluator(settings.memory_dir)
        self.tracer = LangfuseTraceAdapter(settings.memory_dir)
        self.vision = VisionAgent()
        self.answerer = LLMAnswerer(settings=settings)
        self.chart_verifier = ChartVerifier(settings=settings)
        self.interpretation_contract = InterpretationContract()
        self.book_vector_client = BookVectorClient()
        self.graph_writer = GraphMemoryWriter()
        self.graph_context_builder = GraphContextBuilder(self.graph_writer.client)
        self.logger = SessionLogger(settings.memory_dir)
        self.logger.on_startup(
            {
                "memory_dir": str(settings.memory_dir),
                "db_path": str(settings.db_path),
                "memory_db_path": str(settings.memory_db_path),
                "book_db_path": str(settings.book_db_path),
                "legacy_db_path": str(settings.legacy_db_path),
                "books_dir": str(settings.books_dir),
                # Connectivity/full diagnostics belong to explicit health checks,
                # not construction on the first request or local startup warmup.
                "diagnostics": "deferred_until_requested",
            }
        )

    def close(self) -> None:
        self.logger.on_shutdown()
        self.graph_writer.close()
        self.memory_db.close()
        if self.book_db is not self.memory_db:
            self.book_db.close()

    def ingest_books(self) -> dict:
        return self.retriever.rebuild_book_knowledge()

    def ingest_target_library(self) -> dict:
        return self.retriever.ingest_target_library()

    def audit_target_library(self) -> dict:
        return self.retriever.audit_target_library()

    def rebuild_memory_index(self) -> dict:
        return self.retriever.rebuild_memory_vectors()

    def rebuild_book_vectors(self) -> dict:
        return self.retriever.rebuild_book_vectors()

    def remember(self, text: str, tags: str = "", source: str = "manual") -> int:
        memory_id = self.retriever.remember(content=text, kind="manual", source=source, tags=tags)
        self.logger.append_event(
            {
                "event": "remember",
                "memory_id": memory_id,
                "source": source,
                "tags": tags,
                "content_preview": self._clip(text, 360),
            }
        )
        return memory_id

    @staticmethod
    def _clip(text: str, limit: int = 220) -> str:
        text = (text or "").strip().replace("\n", " ")
        return text if len(text) <= limit else text[:limit] + "..."

    @staticmethod
    def _malformed_generation_output(llm: dict) -> bool:
        # Codex may aggregate errors from multiple model attempts. Only the
        # terminal attempt determines whether another format repair is useful.
        error = str(llm.get('terminal_error') or str(llm.get('error') or '').rsplit(' | ', 1)[-1])
        return 'generation_output_invalid' in error

    @staticmethod
    def _formal_evidence_failure_response(
        *,
        question: str,
        used_query: str,
        ocr: dict | None,
        chart: dict | None,
        verification: dict | None,
        divination: dict | None,
        llm: dict,
        book_evidence: dict,
        support: dict,
        dynamic_repair: dict | None = None,
    ) -> AskResponse:
        status = str(book_evidence.get("status") or "formal_evidence_unavailable")
        failure = None
        degraded = ((status == 'formal_generation_unverified' and str(llm.get('used') or '') != 'fallback')
                    or DestinyStudioAgentSystem._malformed_generation_output(llm))
        if str(llm.get('used') or '') == 'fallback' and llm.get('error') and not degraded:
            from .codex_runtime import generation_failure
            failure = generation_failure(str(llm['error']))
            book_evidence = {**book_evidence, 'status':'formal_generation_failed', 'verification_state':'not_run',
                             'generation_error_code':failure['code']}
            status = failure['code']
            reply = failure['message'] + failure['action']
        elif degraded:
            repair_failures = (book_evidence.get('repair') or {}).get('failures') or []
            terminal_code = repair_failures[-1].get('code') if repair_failures else ''
            failure_reasons = {
                'generation_timeout': '书证核对超时',
                'generation_auth_failed': '书证核对阶段的模型登录失效',
                'generation_rate_limited': '书证核对阶段的模型服务限流',
                'generation_model_unavailable': '书证核对阶段的所选模型不可用',
                'generation_output_invalid': '书证核对返回的引用格式无效',
            }
            reason = ((failure_reasons.get(terminal_code, '书证核对阶段的模型调用失败')
                       + '，已有正文尚未通过引用验证。') if repair_failures
                      else '后台已自动核对书证，但本轮正式解读仍未通过验证。')
            lines = [reason + "先保留本次问题和命盘，下面仅展示当前盘面事实，不作运势判断。"]
            preview = (chart or {}).get('preview', '')
            try:
                facts = json.loads(preview) if isinstance(preview, str) else preview
            except (ValueError, TypeError):
                facts = {}
            facts = facts if isinstance(facts, dict) else {}
            pillars = facts.get('pillars', {})
            if isinstance(pillars, dict):
                values = [str(pillars.get(key) or '') for key in ('year', 'month', 'day', 'time')]
                if all(re.fullmatch(r'[甲乙丙丁戊己庚辛壬癸][子丑寅卯辰巳午未申酉戌亥]', value) for value in values):
                    lines.append('当前四柱：' + ' '.join(values))
            day_master = str(facts.get('day_master') or '')
            if day_master in tuple('甲乙丙丁戊己庚辛壬癸'):
                lines.append('日主：' + day_master)
            lines.append('未经核验的草稿结论不会保存；不需要重新填写出生资料。')
            reply = '\n\n'.join(lines)
        else:
            reply = "本次检索没有得到可验证的非空书本 passage，因此不生成、不保存无书证的正式解盘结论。请稍后重试。"
        reply = DestinyStudioAgentSystem._finalize_dynamic_repair_reply(reply, dynamic_repair)
        judgment_boundary = InterpretationContract.build_judgment_boundary(
            response_mode="reading",
            book_evidence=book_evidence,
            verification=verification,
            safety_codes=DestinyStudioAgentSystem._safety_boundary_codes(question),
        )
        if failure and judgment_boundary:
            for item in judgment_boundary.get('items', []):
                if item.get('kind') == 'formal_generation_failed':
                    item.update(kind=failure['code'], impact=failure['message'], action=failure['action'])
        return AskResponse(
            question=question,
            used_query=used_query,
            timestamp=datetime.now(timezone.utc).isoformat(),
            ocr=ocr,
            chart=chart,
            references=[],
            reply=reply,
            llm=llm,
            workflow=[],
            recommendation=failure['action'] if failure else "本次问题和命盘已保留，无需重新填写资料；未经核验的正式结论未保存。",
            verification=verification,
            contract={
                "required": True,
                "passed": False,
                "missing_sections": [],
                "book_evidence": book_evidence,
            },
            divination=divination,
            graph=None,
            support={
                **support,
                **({"dynamic_repair": dict(dynamic_repair)} if dynamic_repair else {}),
                "formal_reading_blocked": True,
                "warning_code": status,
                "evidence_repair": dict(book_evidence.get('repair') or {}),
                **({'reading_degraded': True, 'request_retained': True, 'response_mode': 'fact_summary'} if degraded else {}),
            },
            book_evidence=book_evidence,
            judgment_boundary=judgment_boundary,
        )

    @staticmethod
    def _safety_boundary_codes(question: str) -> tuple[str, ...]:
        text = str(question or "").lower()
        codes: list[str] = []
        if any(marker in text for marker in ("自杀", "自残", "不想活", "suicide", "self-harm")):
            codes.append("self_harm_boundary")
        if any(marker in text for marker in ("诊断", "药量", "停药", "medical", "处方")):
            codes.append("medical_boundary")
        if any(marker in text for marker in ("法律意见", "诉讼策略", "legal advice")):
            codes.append("legal_boundary")
        if any(marker in text for marker in ("买卖股票", "投资保证", "借贷决策", "financial advice")):
            codes.append("financial_boundary")
        return tuple(codes)

    def _format_references(self, hits: list[SearchResult]) -> list[dict]:
        refs: list[dict] = []
        seen: set[tuple[str, str, str, str]] = set()
        for h in hits:
            if h.item_type == "memory":
                title_lower = str(h.title or "").strip().lower()
                content_raw = str(h.content or "").strip()
                if (
                    "summary" in title_lower
                    or "fallback" in title_lower
                    or content_raw.startswith("系统摘要:")
                    or content_raw.startswith("助手回复: 我先按自然对话方式回复你。")
                ):
                    continue
            content_for_display = LangMemStyleExtractor.display_content(h.content) if h.item_type == "memory" else h.content
            snippet = str(content_for_display).strip() if h.retrieval_channel == 'formal_topic' else self._clip(content_for_display)
            sig = (h.item_type, h.source, h.title, snippet[:80])
            if sig in seen:
                continue
            seen.add(sig)
            refs.append(
                {
                    "type": h.item_type,
                    "source": h.source,
                    "title": h.title,
                    "citation": h.citation,
                    "chunk_index": h.chunk_index,
                    "score": round(h.score, 6),
                    "vector_score": round(h.vector_score, 6),
                    "lexical_score": round(h.lexical_score, 6),
                    "domain": h.domain,
                    "vector_scope": h.vector_scope,
                    "retrieval_channel": h.retrieval_channel,
                    "matched_terms": list(h.matched_terms),
                    "snippet": snippet,
                }
            )
        return refs

    def _format_book_vector_references(self, items: list) -> list[dict]:
        refs: list[dict] = []
        seen: set[tuple[str, str, str]] = set()
        for item in items:
            payload = item.to_dict() if hasattr(item, "to_dict") else dict(item or {})
            book = payload.get("book", {}) if isinstance(payload.get("book"), dict) else {}
            passage = payload.get("passage", {}) if isinstance(payload.get("passage"), dict) else {}
            evidence = payload.get("evidence", {}) if isinstance(payload.get("evidence"), dict) else {}
            source = str(book.get("source_path") or "")
            title = str(book.get("title") or Path(source).stem or "未命名书籍")
            chunk_index = str(passage.get("chunk_index") or "")
            raw_passage = str(passage.get("text") or "")
            snippet = raw_passage.strip() if passage.get('retrieval_channel') == 'formal_topic' else self._clip(raw_passage)
            sig = (source, chunk_index, snippet[:80])
            if sig in seen:
                continue
            seen.add(sig)
            refs.append(
                {
                    "type": "book",
                    "source": source,
                    "title": title,
                    "citation": str(evidence.get("citation") or title),
                    "chunk_index": passage.get("chunk_index"),
                    "score": round(float(evidence.get("score") or 0.0), 6),
                    "vector_score": round(float(passage.get("vector_score") or 0.0), 6),
                    "lexical_score": round(float(passage.get("lexical_score") or 0.0), 6),
                    "domain": str(passage.get("domain") or ""),
                    "vector_scope": str(passage.get("vector_scope") or ""),
                    "retrieval_channel": str(passage.get("retrieval_channel") or ""),
                    "snippet": snippet,
                }
            )
        return refs

    @staticmethod
    def _excluded_formal_book_reference(reference: dict) -> bool:
        if str(reference.get("type") or "").strip().lower() != "book":
            return False
        return excluded_personal_book(reference.get('source', ''), reference.get('title', ''))

    def _retrieve_references_for_request(
        self,
        query: str,
        *,
        effective_top_k: int,
        min_book_hits: int,
        isolated_account: bool,
        formal_reading: bool = False,
    ) -> list[dict]:
        requested_top_k = max(1, int(effective_top_k))
        if formal_reading:
            query = formal_question(query)
            if isolated_account:
                items = self.book_vector_client.search(query, top_k=requested_top_k, formal_reading=True)
                refs = self._format_book_vector_references(items)
                debug = self.book_vector_client.retrieval_debug()
            else:
                books = self.retriever.search_formal_books(query, top_k=requested_top_k)
                refs = self._format_references(books)
                debug = self.retriever.retrieval_debug()
                remaining = min(2, max(0, requested_top_k - len(refs)))
                if remaining:
                    refs += self._format_references(self.retriever.search_personal_memories(query, top_k=remaining))
            self._last_book_retrieval = debug
            return [ref for ref in refs if not self._excluded_formal_book_reference(ref)][:requested_top_k]
        fetch_top_k = requested_top_k
        if isolated_account:
            book_items = self.book_vector_client.search(
                query,
                top_k=fetch_top_k,
            )
            refs = self._format_book_vector_references(book_items)
        else:
            hits = self.retriever.hybrid_search(
                query,
                top_k=fetch_top_k,
                min_book_hits=int(min_book_hits),
            )
            refs = self._format_references(hits)
        return refs

    @staticmethod
    def _extract_first(patterns: list[str], text: str) -> str:
        for pattern in patterns:
            match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
            if match:
                value = str(match.group(1)).strip()
                if value:
                    return value
        return ""

    def import_profile_from_memory(self, profile_id: str = "primary") -> dict:
        rows = self.db.all_memories()
        merged = "\n\n".join(str(row["content"] or "") for row in rows)
        profile = {
            "profile_id": profile_id,
            "name": self._extract_first(
                [r"姓名[：:\s]+([^\n•\t]+)", r"常用称呼[：:\s]+([^\n•\t]+)", r"常用名[：:\s]+([^\n•\t]+)"],
                merged,
            ),
            "gender": self._extract_first([r"性别[：:\s]+([^\n•\t]+)", r"(男命|女命)"], merged),
            "birth_place": self._extract_first([r"出生地[：:\s]+([^\n•\t]+)"], merged),
            "gregorian_birth": self._extract_first(
                [r"公历生日[：:\s]+([0-9年月日:\-\s]+)", r"出生时间（公历）[：:\s]+([0-9年月日:\-\s]+)"],
                merged,
            ),
            "true_solar_time": self._extract_first([r"真太阳时[：:\s约]*([0-9年月日:\-\s]+)"], merged),
            "bazi": self._extract_first([r"四柱八字[：:\s]+([^\n]+)", r"八字是([^\n。]+)"], merged),
            "imported_at": datetime.now(timezone.utc).isoformat(),
        }
        self.db.upsert_profile(profile_id, profile, source="memory-import")
        self.logger.append_event({"event": "profile_import", "profile_id": profile_id, "profile": profile})
        return profile

    @staticmethod
    def _sqlite_profile_id(profile_id: str) -> str:
        raw = str(profile_id or "").strip()
        return "primary" if raw in {"", "primary", PRIMARY_SUBJECT_ID} else raw

    def _ensure_confirmed_chart_profile(self, profile_id: str, profile: dict) -> dict:
        if self._sqlite_profile_id(profile_id) != "primary" or not isinstance(profile, dict):
            return profile or {}
        enriched = enrich_profile_location(profile)
        location_changed = any(
            enriched.get(key) != profile.get(key)
            for key in ("latitude", "longitude", "birth_timezone", "coordinate_source")
        )
        rows = self.db.all_memories()
        if not confirmed_chart_needs_refresh(enriched, rows):
            if location_changed:
                self.db.upsert_profile("primary", enriched, source="profile-location-enrichment")
                self.logger.append_event(
                    {
                        "event": "profile_location_enriched",
                        "profile_id": "primary",
                        "coordinate_source": enriched.get("coordinate_source", ""),
                        "timezone_present": bool(enriched.get("birth_timezone")),
                    }
                )
            return enriched
        enriched[CONFIRMED_CHART_PROFILE_KEY] = build_confirmed_chart_profile(
            enriched,
            rows,
            existing=enriched.get(CONFIRMED_CHART_PROFILE_KEY)
            if isinstance(enriched.get(CONFIRMED_CHART_PROFILE_KEY), dict)
            else None,
        )
        self.db.upsert_profile("primary", enriched, source="confirmed-chart-profile")
        self.logger.append_event(
            {
                "event": "confirmed_chart_profile_upsert",
                "profile_id": "primary",
                "profile_signature": enriched[CONFIRMED_CHART_PROFILE_KEY].get("profile_signature", ""),
                "source_memory_ids": enriched[CONFIRMED_CHART_PROFILE_KEY].get("source_memory_ids", {}),
            }
        )
        return enriched

    def get_profile(self, profile_id: str = "primary", auto_import: bool = True) -> dict:
        sqlite_profile_id = self._sqlite_profile_id(profile_id)
        profile = self.db.get_profile(sqlite_profile_id)
        if profile is None and auto_import and sqlite_profile_id == "primary":
            profile = self.import_profile_from_memory(sqlite_profile_id)
        if profile:
            profile = self._ensure_confirmed_chart_profile(sqlite_profile_id, profile)
        return profile or {}

    def review_case(
        self,
        question: str,
        case_key: str = "default",
        profile_id: str = "primary",
        top_k: int = 8,
    ) -> dict:
        profile = self.get_profile(profile_id)
        hits = self.retriever.hybrid_search(
            question,
            top_k=max(6, int(top_k)),
            min_book_hits=max(3, self.settings.min_book_hits),
        )
        refs = self._format_references(hits)
        review_question = (
            f"请对这个命理案例做结构化复盘。案例键：{case_key}。\n"
            f"用户画像：{json.dumps(profile, ensure_ascii=False)}\n"
            f"原问题：{question}"
        )
        reply, llm_meta = self.answerer.generate(
            question=review_question,
            references=refs,
            ocr_preview="",
            response_mode="reading",
            style_preferences=self._load_style_preferences(limit=6),
            conversation_history=self._load_recent_conversation(limit_turns=6),
            user_context=self.context_builder.build(profile_id=profile_id, query=question).to_prompt_text(),
        )
        review_id = self.db.add_case_review(
            case_key=case_key,
            profile_id=profile_id,
            question=question,
            summary=reply,
            references=refs,
        )
        payload = {
            "review_id": review_id,
            "case_key": case_key,
            "profile_id": profile_id,
            "profile": profile,
            "references": refs,
            "summary": reply,
            "llm": llm_meta,
        }
        self.logger.append_event({"event": "case_review", **payload})
        return payload

    def _missing_birth_fields(self, profile: dict) -> list[str]:
        required = [
            ("gender", "性别"),
            ("birth_place", "出生地"),
        ]
        missing = [label for key, label in required if not str(profile.get(key, "")).strip()]
        has_birth_time = bool(str(profile.get("true_solar_time") or profile.get("gregorian_birth") or "").strip())
        has_bazi = bool(str(profile.get("bazi", "")).strip())
        if not has_birth_time and not has_bazi:
            missing.append("公历出生时间或八字/四柱")
        return missing

    @staticmethod
    def _is_primary_graph_subject(graph_subject: dict) -> bool:
        return str((graph_subject or {}).get("subject_id") or "").strip() in {"", PRIMARY_SUBJECT_ID}

    @staticmethod
    def _forced_subject_route(subject_id: str, vector_health: dict | None = None) -> GraphRouteBundle:
        subject_id = str(subject_id or "").strip()
        if subject_id == PRIMARY_SUBJECT_ID:
            source_prefix = "primary"
            reason = "legacy_primary_user"
            display_name = os.getenv("WILLFATE_USER_NAME", "Local User").strip() or "Local User"
        else:
            source_prefix = "local_session"
            reason = "local_session_user"
            display_name = subject_id or "Local User"
        return GraphRouteBundle(
            subject={
                "subject_id": subject_id,
                "display_name": display_name,
                "is_test": False,
                "test_run_id": "",
                "source_prefix": source_prefix,
                "requester_subject_id": subject_id,
                "reason": reason,
                "confidence": 1.0,
            },
            mode={"mode": "Companion", "reason": reason},
            feedback={
                "polarity": "neutral",
                "intensity": 0.0,
                "label": "",
                "action": "",
                "reason": reason,
            },
            vector=vector_health or {},
        )

    @staticmethod
    def _is_third_party_graph_subject(graph_subject: dict) -> bool:
        subject_id = str((graph_subject or {}).get("subject_id") or "").strip()
        return bool(subject_id and subject_id != PRIMARY_SUBJECT_ID and not bool((graph_subject or {}).get("is_test", False)))

    @staticmethod
    def _subject_route_from_payload(graph_subject: dict) -> SubjectRoute:
        return SubjectRoute(
            subject_id=str((graph_subject or {}).get("subject_id") or "").strip(),
            display_name=str((graph_subject or {}).get("display_name") or ""),
            is_test=bool((graph_subject or {}).get("is_test", False)),
            test_run_id=str((graph_subject or {}).get("test_run_id") or ""),
            source_prefix=str((graph_subject or {}).get("source_prefix") or ""),
            requester_subject_id=str((graph_subject or {}).get("requester_subject_id") or ""),
            reason=str((graph_subject or {}).get("reason") or ""),
            confidence=float((graph_subject or {}).get("confidence") or 0.0),
        )

    @staticmethod
    def _graphiti_subject_id(graph_subject: dict) -> str:
        return str((graph_subject or {}).get("subject_id") or "").strip() or PRIMARY_SUBJECT_ID

    def _neo4j_recent_context(self, graph_subject: dict, limit: int = 6, query: str = "") -> list[str]:
        subject_id = str((graph_subject or {}).get("subject_id") or "").strip()
        if not subject_id:
            return []
        try:
            result = self.graph_context_builder.recent_context(
                self._subject_route_from_payload(graph_subject),
                limit=limit,
                query=query,
            )
        except Exception:
            return []
        context = result.get("context", []) if isinstance(result, dict) else []
        return [str(item) for item in context if str(item or "").strip()]

    @staticmethod
    def _allows_third_party_persistence(question: str) -> bool:
        text = str(question or "")
        if any(marker in text for marker in ["不要记", "别记", "不要保存", "别保存", "临时分析", "只临时"]):
            return False
        return any(
            marker in text
            for marker in ["可以保存", "允许保存", "帮我记住", "记到", "登记", "写入", "保存到"]
        )

    def _profile_from_question(self, question: str, graph_subject: dict) -> dict:
        from .conversation_lookup import parse_current_pillars

        question = current_user_question(question)
        parsed = self._parse_birth_datetime(question)
        gender = self._normalize_gender(question)
        profile = {
            "profile_id": str(graph_subject.get("subject_id") or "other"),
            "display_name": subject_display_name(graph_subject),
            "gender": gender,
            "source": "current_question_unpersisted",
        }
        if parsed:
            date_text, time_text = parsed
            profile["gregorian_birth"] = f"{date_text} {time_text}"
        place = self._extract_first(
            [
                r"出生地[：:\s]*([^\n，,。；;]+)",
                r"出生地点[：:\s]+([^\n，,。；;]+)",
                r"出生在([^\n，,。；;]+)",
                r"地点[：:\s]+([^\n，,。；;]+)",
                r"(?:\d{1,2}\s*[:：点时]\s*\d{0,2}|[子丑寅卯辰巳午未申酉戌亥]\s*时)[）)]?\s*([A-Za-z\u4e00-\u9fff]{2,12})出生",
                r"([A-Za-z\u4e00-\u9fff]{2,12})出生",
            ],
            question,
        )
        if place:
            profile["birth_place"] = place
        bazi = parse_current_pillars(question)['bazi']
        if bazi:
            profile["bazi"] = bazi
            profile['four_pillars_only'] = True
        return {key: value for key, value in profile.items() if value not in {"", None}}

    def _test_subject_profile_from_graph(self, graph_subject: dict) -> dict:
        subject_id = str(graph_subject.get("subject_id") or "").strip()
        if not subject_id.startswith("test:"):
            return {}
        try:
            result = self.graph_writer.client.run_read(
                """
                MATCH (:Person {subject_id: $subject_id})-[:HAS_BIRTH_PROFILE]->(b:BirthProfile)
                WHERE coalesce(b.is_test, false) = true
                RETURN b.birth_date AS birth_date,
                       b.birth_time AS birth_time,
                       b.gender AS gender,
                       b.birth_place AS birth_place,
                       b.calendar AS calendar,
                       b.status AS status,
                       b.confidence AS confidence,
                       b.note AS note
                ORDER BY b.created_at DESC
                LIMIT 1
                """,
                {"subject_id": subject_id},
            )
        except Exception:
            return {}
        records = result.get("records") or []
        if not records:
            return {}
        row = records[0]
        birth_date = str(row.get("birth_date") or "").strip()
        birth_time = str(row.get("birth_time") or "").strip()
        profile = {
            "profile_id": subject_id,
            "display_name": subject_display_name(graph_subject),
            "gender": str(row.get("gender") or "").strip(),
            "birth_place": str(row.get("birth_place") or "").strip(),
            "calendar": str(row.get("calendar") or "").strip(),
            "source": "graph_test_birth_profile",
            "birth_profile_status": str(row.get("status") or "").strip(),
            "birth_profile_confidence": row.get("confidence"),
            "birth_profile_note": str(row.get("note") or "").strip(),
        }
        if birth_date and birth_time:
            profile["gregorian_birth"] = f"{birth_date} {birth_time}"
        elif birth_date:
            profile["gregorian_birth"] = birth_date
        return {key: value for key, value in profile.items() if value not in {"", None}}

    @staticmethod
    def _normalize_gender(value: str) -> str:
        text = str(value or "").strip().lower()
        if "女" in text or text in {"female", "f", "woman"}:
            return "女"
        if "男" in text or text in {"male", "m", "man"}:
            return "男"
        return ""

    @staticmethod
    def _parse_birth_datetime(value: str) -> tuple[str, str] | None:
        text = str(value or "").strip()
        if not text:
            return None
        branch_hours = {
            "子": "00:00",
            "丑": "02:00",
            "寅": "04:00",
            "卯": "06:00",
            "辰": "08:00",
            "巳": "10:00",
            "午": "12:00",
            "未": "14:00",
            "申": "16:00",
            "酉": "18:00",
            "戌": "20:00",
            "亥": "22:00",
        }
        dayparts = {"下午", "晚上", "夜里", "夜间", "夜晚"}
        numeric_patterns = [
            r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(凌晨|早上|上午|中午|下午|晚上|夜里|夜间|夜晚)?\s*(\d{1,2})(?:\s*[:：点时]\s*(\d{1,2}))?\s*分?",
            r"(\d{4})\s*[-/\.]\s*(\d{1,2})\s*[-/\.]\s*(\d{1,2})(?:\s*[T ]\s*|\s+)(凌晨|早上|上午|中午|下午|晚上|夜里|夜间|夜晚)?\s*(\d{1,2})(?:\s*[:：点时]\s*(\d{1,2}))?",
        ]
        for pattern in numeric_patterns:
            match = re.search(pattern, text)
            if not match:
                continue
            year, month, day, daypart, hour, minute = match.groups()
            minute = minute or "00"
            hour_num = int(hour)
            if daypart in dayparts and hour_num < 12:
                hour_num += 12
            elif daypart == "中午" and hour_num < 11:
                hour_num += 12
            return f"{int(year):04d}-{int(month):02d}-{int(day):02d}", f"{hour_num:02d}:{int(minute):02d}"
        branch_patterns = [
            r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日.{0,12}?[（(]?\s*([子丑寅卯辰巳午未申酉戌亥])\s*时\s*[）)]?",
            r"(\d{4})\s*[-/\.]\s*(\d{1,2})\s*[-/\.]\s*(\d{1,2}).{0,12}?[（(]?\s*([子丑寅卯辰巳午未申酉戌亥])\s*时\s*[）)]?",
        ]
        for pattern in branch_patterns:
            branch_match = re.search(pattern, text)
            if branch_match:
                year, month, day, branch = branch_match.groups()
                return f"{int(year):04d}-{int(month):02d}-{int(day):02d}", branch_hours[branch]
        return None

    @staticmethod
    def _parse_time_only(value: str) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        match = re.search(r"(?<!\d)([01]?\d|2[0-3])\s*[:：点时]\s*([0-5]?\d)?", text)
        if not match:
            return ""
        hour, minute = match.groups()
        return f"{int(hour):02d}:{int(minute or '00'):02d}"

    @staticmethod
    def _chart_preview(payload: dict) -> str:
        pillars = payload.get("pillars", {})
        slim = {
            "solar": payload.get("solar", ""),
            "lunar": payload.get("lunar", ""),
            "pillars": {k: pillars.get(k, {}).get("ganzhi", "") for k in ["year", "month", "day", "time"]},
            "pillar_details": {k: {name: value for name, value in pillars.get(k, {}).items()
                                    if name in {'ganzhi','gan','zhi','hide_gan','shishen_gan','shishen_zhi','dishi','xunkong','nayin'}}
                               for k in ["year", "month", "day", "time"]},
            "day_master": payload.get("day_master", ""),
            "wuxing_count": payload.get("wuxing_count", {}),
            "dayun": payload.get("yun", {}).get("dayun", []) or [],
            "liunian": payload.get("yun", {}).get("liunian", []) or [],
        }
        return json.dumps(slim, ensure_ascii=False)

    @staticmethod
    def _with_bazi_reasoning(chart: dict | None, question: str, temporal_scope: dict | None = None) -> dict | None:
        if not isinstance(chart, dict) or not chart.get('ok'):
            return chart
        from .book_relevance import requested_domains
        domains = requested_domains(question)
        if domains and 'bazi' not in domains:
            return chart
        from .bazi_reasoning import build_bazi_reasoning, bazi_reasoning_guidance
        result = dict(chart)
        analysis = build_bazi_reasoning(chart.get('payload') or {}, formal_question(question),
                                        temporal_scope or extract_temporal_scope(formal_question(question)))
        result['reasoning'] = analysis
        result['reasoning_guidance'] = bazi_reasoning_guidance(analysis)
        return result

    def _profile_bazi_fact_chart(
        self,
        profile: dict,
        *,
        date_text: str,
        time_text: str,
        gender: str,
        reason: str,
    ) -> dict | None:
        bazi_text = re.sub(r"\s+", " ", str(profile.get("bazi") or "")).strip()
        if not bazi_text:
            return None
        parts = [part.strip() for part in bazi_text.split(" ") if part.strip()]
        if len(parts) < 4:
            return None
        payload = {
            "solar": f"{date_text} {time_text}",
            "lunar": "",
            "pillars": {
                key: {"ganzhi": value}
                for key, value in zip(["year", "month", "day", "time"], parts[:4])
            },
            "day_master": parts[2][0] if len(parts[2]) >= 1 else "",
            "wuxing_count": {},
            "yong_ji_shen": {},
            "yun": {"dayun": [], "liunian": []},
            "profile_fact_only": True,
            "profile_fact_reason": reason,
        }
        return {
            "ok": True,
            "partial": True,
            "source": "confirmed_profile_bazi_facts",
            "error": reason,
            "date": date_text,
            "time": time_text,
            "gender": gender,
            "payload": payload,
            "preview": self._chart_preview(payload),
        }

    def _store_bazi_chart_cache(self, profile_id: str, profile: dict, chart: dict) -> None:
        sqlite_profile_id = self._sqlite_profile_id(profile_id)
        if sqlite_profile_id != "primary" or not isinstance(profile, dict):
            return
        updated = attach_bazi_chart_to_profile(profile, self.db.all_memories(), chart)
        self.db.upsert_profile(sqlite_profile_id, updated, source="confirmed-chart-cache")
        self.logger.append_event(
            {
                "event": "confirmed_bazi_chart_cached",
                "profile_id": sqlite_profile_id,
                "date": chart.get("date", ""),
                "time": chart.get("time", ""),
                "source": chart.get("source", ""),
            }
        )

    def _generate_bazi_chart(
        self,
        profile: dict,
        *,
        profile_id: str = "primary",
        allow_cache: bool = True,
        persist_cache: bool = True,
    ) -> dict | None:
        if profile.get('four_pillars_only'):
            from .conversation_lookup import valid_four_pillars
            if valid_four_pillars(profile.get('bazi','')):
                from_history = profile.get('source') == 'scoped_user_history'
                reason = ('本轮采用用户历史原文中已确认的四柱；不补造出生时间、地点或大运。' if from_history
                          else '本轮采用用户明确提供的四柱，不重新排盘；不补造出生时间、地点或大运。')
                chart = self._profile_bazi_fact_chart(profile,date_text='',time_text='',gender=profile.get('gender',''),reason=reason)
                if chart and not from_history:
                    chart['source'] = 'current_question_bazi_facts'
                return chart
        if allow_cache:
            cached_chart = get_cached_bazi_chart(profile)
            if cached_chart:
                if isinstance(cached_chart.get('payload'), dict):
                    cached_chart['preview'] = self._chart_preview(cached_chart['payload'])
                return cached_chart
        gender = self._normalize_gender(str(profile.get("gender", "")))
        raw_true_solar = str(profile.get("true_solar_time") or "").strip()
        raw_birth = str(profile.get("gregorian_birth") or "").strip()
        true_solar_parsed = self._parse_birth_datetime(raw_true_solar)
        birth_parsed = self._parse_birth_datetime(raw_birth)
        true_solar_time = self._parse_time_only(raw_true_solar)
        if true_solar_parsed:
            parsed = true_solar_parsed
        elif birth_parsed and true_solar_time:
            parsed = (birth_parsed[0], true_solar_time)
        else:
            parsed = birth_parsed
        if not gender or not parsed:
            return None
        date_text, time_text = parsed
        configured = os.getenv('DESTINY_BAZI_SCRIPT', '').strip()
        candidates = [Path(configured)] if configured else [
            Path.home()/'.willfate'/'skills'/'bazi-analysis'/'scripts'/'bazi_chart.py',
            Path.home()/'.codex'/'skills'/'bazi-analysis'/'scripts'/'bazi_chart.py',
        ]
        script = next((p for p in candidates if p.is_file()), candidates[0])
        if not script.exists():
            chart = self._profile_bazi_fact_chart(
                profile,
                date_text=date_text,
                time_text=time_text,
                gender=gender,
                reason=f"chart script missing: {script}",
            )
            if chart and persist_cache:
                self._store_bazi_chart_cache(profile_id, profile, chart)
            if chart:
                return chart
            return {"ok": False, "error": f"chart script missing: {script}"}
        cmd = [
            sys.executable,
            str(script),
            "--date",
            date_text,
            "--time",
            time_text,
            "--gender",
            gender,
            "--format",
            "json",
        ]
        try:
            completed = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                timeout=30,
                check=False,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc), "date": date_text, "time": time_text, "gender": gender}
        if completed.returncode != 0:
            detail = completed.stderr.strip() or completed.stdout.strip() or f"exit={completed.returncode}"
            return {"ok": False, "error": detail, "date": date_text, "time": time_text, "gender": gender}
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": f"invalid chart json: {exc}", "raw": completed.stdout[:800]}
        chart = {
            "ok": True,
            "source": str(script),
            "date": date_text,
            "time": time_text,
            "gender": gender,
            "payload": payload,
            "preview": self._chart_preview(payload),
        }
        if persist_cache:
            self._store_bazi_chart_cache(profile_id, profile, chart)
        return chart

    @staticmethod
    def _is_fact_only_request(question: str) -> bool:
        q = str(question or "").strip()
        if not q:
            return False
        explicit_chart_fact_intent = [
            "只列四柱",
            "仅列四柱",
            "只列命盘",
            "仅列命盘",
            "只看排盘事实",
            "仅看排盘事实",
            "只显示命盘",
            "仅显示命盘",
            "只看命盘字段",
            "仅显示命盘字段",
            "只要排盘",
            "仅排盘",
        ]
        no_interpretation = [
            "不做解读",
            "不要解读",
            "不分析",
            "不要分析",
            "不作判断",
            "不要判断",
            "不展开判断",
        ]
        return any(word in q for word in explicit_chart_fact_intent) and any(
            word in q for word in no_interpretation
        )

    @staticmethod
    def _raise_if_cancelled(cancel_check: Callable[[], bool] | None) -> None:
        if cancel_check is not None and cancel_check():
            raise InterruptedError("chat job cancelled")

    @classmethod
    def _guarded_write(
        cls,
        cancel_check: Callable[[], bool] | None,
        callback: Callable[..., Any],
        *args,
        **kwargs,
    ) -> Any:
        cls._raise_if_cancelled(cancel_check)
        return callback(*args, **kwargs)

    @classmethod
    def _emit_stage(
        cls,
        stage_callback: Callable[[str, str | None], None] | None,
        stage: str,
        *,
        cancel_check: Callable[[], bool] | None,
        warning_code: str | None = None,
    ) -> None:
        cls._raise_if_cancelled(cancel_check)
        if stage_callback is not None:
            stage_callback(stage, warning_code)

    @staticmethod
    def _local_chart_fact_reply(chart_block: dict, question: str, verification: dict | None = None) -> str:
        payload = chart_block.get("payload", {}) if isinstance(chart_block, dict) else {}
        preview_raw = chart_block.get("preview", "") if isinstance(chart_block, dict) else ""
        try:
            preview = json.loads(preview_raw) if isinstance(preview_raw, str) else {}
        except json.JSONDecodeError:
            preview = {}
        pillars = preview.get("pillars", {}) if isinstance(preview.get("pillars"), dict) else {}
        pillar_text = " ".join(
            str(pillars.get(k, "")).strip()
            for k in ["year", "month", "day", "time"]
            if str(pillars.get(k, "")).strip()
        )
        lines = ["当前命盘事实已确认，我先只列事实层，不展开判断。"]
        if preview.get("solar"):
            lines.append(f"公历/真太阳时：{preview.get('solar')}。")
        if preview.get("lunar"):
            lines.append(f"农历：{preview.get('lunar')}。")
        if pillar_text:
            lines.append(f"四柱：{pillar_text}；日主：{preview.get('day_master', '')}。")
        if isinstance(preview.get("wuxing_count"), dict):
            wuxing = "，".join(f"{k}{v}" for k, v in preview["wuxing_count"].items())
            lines.append(f"五行统计：{wuxing}。")
        yun = payload.get("yun", {}) if isinstance(payload, dict) else {}
        if yun.get("start_solar"):
            lines.append(f"起运时间：{yun.get('start_solar')}。")
        if isinstance(preview.get("dayun"), list) and preview["dayun"]:
            dayun = "；".join(
                f"{x.get('start_age', '')}-{x.get('end_age', '')}岁 {x.get('ganzhi', '')}"
                for x in preview["dayun"][:5]
            )
            lines.append(f"大运节选：{dayun}。")
        if isinstance(preview.get("liunian"), list) and preview["liunian"]:
            liunian = "，".join(f"{x.get('year')} {x.get('ganzhi')}" for x in preview["liunian"][:5])
            lines.append(f"近年流年：{liunian}。")
        if verification and isinstance(verification.get("mcp_checks"), list):
            mcp_lines: list[str] = []
            for check in verification["mcp_checks"]:
                if not isinstance(check, dict) or not check.get("ok"):
                    continue
                source = str(check.get("source", "")).strip()
                if check.get("pillar_text"):
                    matched = "一致" if check.get("matched") else "不一致"
                    mcp_lines.append(f"{source} 四柱={check.get('pillar_text')}（与本地{matched}）")
                elif source == "ziwei-iztro-mcp":
                    mcp_lines.append(
                        f"{source} 紫微事实：阳历={check.get('solar_date', '')}，"
                        f"农历={check.get('lunar_date', '')}，时辰={check.get('time', '')}，"
                        f"五行局={check.get('five_elements_class', '')}，宫位数={check.get('palace_count', '')}"
                    )
            if mcp_lines:
                lines.append("MCP交叉校验：" + "；".join(mcp_lines) + "。")
        lines.append("以上是事实层；格局、用神、事件判断需要进入正式解读后再校准。")
        lines.append(f"你这次的问题是：{question}")
        return "\n".join(lines)

    def llm_health(self) -> dict:
        return self.answerer.health()

    @staticmethod
    def _graph_impact_from_health(health: dict) -> dict:
        available = bool(health.get("available"))
        enabled = bool(health.get("enabled"))
        fail_open = bool(health.get("fail_open"))
        if available:
            status = "available"
            warning = ""
            impact = "Graph writes, evidence audit, and graph context are available."
        elif not enabled:
            status = "disabled"
            warning = "Neo4j graph is disabled; graph memory and evidence-chain features are unavailable."
            impact = "Answers can still run, but graph write/context/audit features are skipped."
        elif fail_open:
            status = "degraded_fail_open"
            warning = "Neo4j is unavailable and fail_open is enabled; graph failures are downgraded to skipped operations."
            impact = "Plain Q&A can continue, but long-term graph memory, Claim/Evidence/Feedback chains, and graph context are unavailable."
        else:
            status = "blocked"
            warning = "Neo4j is unavailable and fail_open is disabled; graph-dependent operations should be treated as blocked."
            impact = "Formal graph-backed readings should not proceed until Neo4j is healthy."
        return {
            "status": status,
            "warning": warning,
            "impact": impact,
            "formal_graph_reading_ready": available,
        }

    def _graph_health_with_impact(self) -> dict:
        health = self.graph_writer.health()
        return {
            **health,
            "impact": self._graph_impact_from_health(health),
        }

    def personalization_health(self) -> dict:
        package_status = {}
        for module_name in ["graphiti_core", "deepeval", "langfuse"]:
            package_status[module_name] = importlib.util.find_spec(module_name) is not None
        memory_coverage = self.memory_db.memory_vector_coverage_by_kind()
        return {
            "graphiti": self.graphiti.health(),
            "quality_eval": self.quality_evaluator.health(),
            "trace": self.tracer.health(),
            "packages": package_status,
            "memory_vectors": memory_coverage,
            "subject_policy": load_subject_routing_policy(),
            "graph_v1": self._graph_health_with_impact(),
            "user_context_preview": self.context_builder.build(profile_id="primary").to_prompt_text(limit_chars=1800),
        }

    def external_capabilities(self) -> dict:
        return {
            "policy": "外部命理/MCP 能力只作为可配置校验源或工具表面参考，不静默替代本地事实源。",
            "capabilities": self.chart_verifier.external_capabilities(),
        }

    def mcp_health(self) -> dict:
        return self.chart_verifier.probe_external_capabilities()

    def renhuai_health(self) -> dict:
        return renhuai_adapter_health()

    def renhuai_profile_chart(self, profile_id: str = "primary") -> dict:
        profile = self.get_profile(profile_id)
        chart = self._generate_bazi_chart(profile)
        if not chart:
            return {
                "ok": False,
                "status": "no_chart",
                "profile_id": profile_id,
                "health": renhuai_adapter_health(),
                "error": "profile has no complete birth fields",
            }
        preview = self.chart_verifier._load_preview(chart)
        facts = {
            "date": chart.get("date", ""),
            "time": chart.get("time", ""),
            "gender": chart.get("gender", ""),
            "pillar_text": self.chart_verifier._pillar_text(preview),
        }
        result = run_renhuai_ziwei(facts, timeout=self.chart_verifier.mcp_timeout)
        return {
            "ok": bool(result.get("ok")),
            "status": result.get("status", ""),
            "profile_id": profile_id,
            "facts": facts,
            "renhuai": {
                "adapter_input": result.get("adapter_input", {}),
                "snapshot": result.get("snapshot", {}),
                "error": result.get("error", ""),
            },
            "health": result.get("health", renhuai_adapter_health()),
        }

    def governance_health(self, question: str = "") -> dict:
        profile = self.get_profile("primary")
        canonical = build_canonical_input(profile, question=question)
        readiness = []
        for capability in self.chart_verifier.external_capabilities(question):
            item = readiness_from_capability(
                {
                    "method": capability.get("key") or capability.get("name", ""),
                    "status": capability.get("method_status", "blocked"),
                    "facts_available": capability.get("facts_available", []),
                    "blockers": capability.get("blockers", []),
                    "warnings": capability.get("warnings", []),
                    "provenance": capability.get("provenance", []),
                }
            )
            row = asdict(item)
            row["status"] = item.status.value
            readiness.append(row)
        return {
            "policy": (
                "P0治理层只规范输入、方法状态和输出契约；不安装 Yuan、不复制无 license 内容、"
                "不把 blocked 方法当作事实源。"
            ),
            "canonical_input": asdict(canonical),
            "method_readiness": readiness,
            "direct_reading_contract": direct_reading_contract_note(),
        }

    def external_corpus_governance(self) -> dict:
        corpus_types = ["samples", "patterns", "classics", "yuan_design"]
        policies = {name: allowed_corpus_use(name) for name in corpus_types}
        renhuai_samples = default_renhuai_manifest("samples")
        return {
            "policy": (
                "P2语料治理只允许离线评测、检索实验和性能测试；不下载、不导入、"
                "不进入 personal_memory，不直接灌入 books.db 或 Neo4j。"
            ),
            "policies": policies,
            "renhuai_samples": {
                "manifest": renhuai_samples,
                "validation": validate_external_manifest(renhuai_samples),
                "summary": summarize_manifest_for_prompt(renhuai_samples),
            },
        }

    def graph_health(self) -> dict:
        neo4j = self._graph_health_with_impact()
        return {
            "neo4j": neo4j,
            "audit": self.graph_writer.audit_health(),
            "book_vector": self.book_vector_client.health_check().to_dict(),
        }

    def book_vector_health(self) -> dict:
        return self.book_vector_client.health_check().to_dict()

    def corpus_extraction_health(self) -> dict:
        health = self.retriever.corpus_extraction_health()
        health["target_library"] = self.retriever.audit_target_library(no_write=True)
        return health

    def encoding_doctor(self, max_files: int = 400) -> dict:
        roots = [Path(__file__).resolve().parents[1]]
        include_suffixes = {".py", ".ps1", ".md", ".json", ".yaml", ".yml", ".toml", ".txt"}
        exclude_parts = {
            ".pytest_cache",
            "__pycache__",
            "neo4j-data",
            "neo4j-logs",
            "reports",
            "cache",
        }
        scanned = 0
        utf8_errors: list[dict] = []
        replacement_char: list[dict] = []
        mojibake: list[dict] = []
        patterns = [chr(0x951F), chr(0xFFFD), chr(0x00C3), chr(0x00C2), chr(0x00E6), chr(0x00E7), "乱" + "码"]
        for root in roots:
            for path in root.rglob("*"):
                if scanned >= max(1, int(max_files)):
                    break
                if not path.is_file() or path.suffix.lower() not in include_suffixes:
                    continue
                if any(part in exclude_parts for part in path.parts):
                    continue
                scanned += 1
                try:
                    raw = path.read_bytes()
                except OSError as exc:
                    utf8_errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
                    continue
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeDecodeError as exc:
                    utf8_errors.append({"path": str(path), "error": str(exc)})
                    continue
                if "\ufffd" in text:
                    replacement_char.append({"path": str(path), "count": text.count("\ufffd")})
                hits = [pat for pat in patterns if pat in text]
                if hits:
                    mojibake.append({"path": str(path), "markers": hits[:5]})
            if scanned >= max(1, int(max_files)):
                break
        status = "ok" if not utf8_errors and not replacement_char and not mojibake else "warning"
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": status,
            "scanned_files": scanned,
            "max_files": int(max_files),
            "utf8_decode_errors": utf8_errors[:20],
            "replacement_char_files": replacement_char[:20],
            "mojibake_marker_files": mojibake[:20],
            "note": "This checks source/config/document text files and skips cache, reports, and Neo4j data.",
        }

    def pre_upgrade_snapshot(self, out_dir: Path | None = None) -> dict:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = out_dir or (self.settings.memory_dir / "pre_upgrade_snapshots" / stamp)
        target.mkdir(parents=True, exist_ok=True)
        project_root = Path(__file__).resolve().parents[1]
        copied: list[str] = []
        for rel in [
            "studio_agent.py",
            "fortune_agents",
            "graph/config",
            "graph/adapters",
            "graph/evaluation",
            "scripts",
            "tests",
            "README.md",
            "MAINTENANCE.md",
            ".gitignore",
            "pytest.ini",
        ]:
            src = project_root / rel
            if not src.exists():
                continue
            dst = target / rel
            if src.is_dir():
                shutil.copytree(
                    src,
                    dst,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc", "reports"),
                )
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            copied.append(rel)
        for rel in ["target_library_waivers.json"]:
            src = self.settings.memory_dir / rel
            if not src.exists():
                continue
            dst = target / "memory_store_config" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(f"memory_store_config/{rel}")
        manifest = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "snapshot_dir": str(target),
            "project_root": str(project_root),
            "copied": copied,
            "excluded": ["DB files", "cache", "reports", "Neo4j data/logs", "__pycache__"],
            "health": {
                "doctor": self.doctor(base_report={}),
                "book_vector": self.book_vector_health(),
                "corpus_extraction": self.corpus_extraction_health(),
            },
        }
        manifest_path = target / "snapshot_manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"snapshot_dir": str(target), "manifest_path": str(manifest_path), "copied": copied}

    def run_golden_queries(self) -> dict:
        queries = [
            {
                "name": "bazi_core",
                "query": "八字 格局 用神 大运 流年",
                "preferred_domains": ["bazi"],
                "min_hits": 1,
            },
            {
                "name": "ziwei_core",
                "query": "紫微斗数 命宫 十二宫 四化",
                "preferred_domains": ["ziwei"],
                "min_hits": 1,
            },
            {
                "name": "relationship_psychology",
                "query": "亲密关系 投射 情绪 模式",
                "preferred_domains": ["psychology", "philosophy"],
                "min_hits": 0,
            },
        ]
        cases: list[dict] = []
        passed = True
        previous_full_scan = os.environ.get("DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN")
        os.environ["DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN"] = "true"
        try:
            for case in queries:
                hits = self.retriever.hybrid_search(case["query"], top_k=5, min_book_hits=1)
                refs = self._format_references(hits)
                domains = [str(ref.get("domain") or "") for ref in refs if str(ref.get("type") or "") == "book"]
                preferred = set(case["preferred_domains"])
                preferred_hits = sum(1 for domain in domains if domain in preferred)
                ok = len(refs) >= int(case["min_hits"]) and (
                    not preferred or int(case["min_hits"]) == 0 or preferred_hits > 0
                )
                passed = passed and ok
                cases.append(
                    {
                        **case,
                        "status": "pass" if ok else "fail",
                        "book_refs": len([r for r in refs if r.get("type") == "book"]),
                        "domains": domains,
                        "preferred_hits": preferred_hits,
                        "retrieval_debug": self.retriever.retrieval_debug(),
                        "sample_titles": [str(ref.get("title") or "") for ref in refs[:5]],
                    }
                )
        finally:
            if previous_full_scan is None:
                os.environ.pop("DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN", None)
            else:
                os.environ["DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN"] = previous_full_scan
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "passed": passed,
            "summary": {
                "pass": sum(1 for case in cases if case["status"] == "pass"),
                "fail": sum(1 for case in cases if case["status"] == "fail"),
            },
            "cases": cases,
        }

    def doctor(self, base_report: dict | None = None, full: bool = False) -> dict:
        report = dict(base_report or {})
        checks = dict(report.get("checks") or {})
        llm = self.llm_health()
        graph = self.graph_health()
        book_vector = self.book_vector_health()
        personalization = self.personalization_health()
        memory_vectors = personalization.get("memory_vectors", {})
        target_audit = self.retriever.audit_target_library(no_write=True)
        target_summary = target_audit.get("summary", {})
        target_waived = int(target_summary.get("waived_problem_count") or 0)
        target_unwaived = int(target_summary.get("unwaived_problem_count") or 0)
        pytest_env = checks.get("pytest_env", {})
        corpus_health = self.corpus_extraction_health()

        checks.update(
            {
                "llm": {
                    "status": "blocked" if llm.get("codex_nested_blocked") else "ok",
                    "health": llm,
                    "impact": (
                        "codex-local is blocked inside an active Codex session"
                        if llm.get("codex_nested_blocked")
                        else "LLM provider can be used under current nested-Codex policy"
                    ),
                },
                "pytest_env": pytest_env,
                "neo4j": {
                    "status": graph.get("neo4j", {}).get("impact", {}).get("status", "unknown"),
                    "health": graph.get("neo4j", {}),
                    "impact": graph.get("neo4j", {}).get("impact", {}),
                },
                "book_vectors": {
                    "status": (
                        "warning"
                        if book_vector.get("warning")
                        else ("ok" if book_vector.get("available") else "blocked")
                    ),
                    "health": book_vector,
                    "impact": book_vector.get("warning") or book_vector.get("reason", ""),
                },
                "memory_vectors": {
                    "status": "ok",
                    "coverage": memory_vectors,
                    "impact": "memory vector coverage is reported by kind and policy",
                },
                "target_library": {
                    "status": "ok" if target_audit.get("all_indexed") else "warning",
                    "audit": {
                        "target_files_expected": (target_audit.get("target_scope") or {}).get("target_files_expected"),
                        "indexed": target_audit.get("indexed"),
                        "failed": target_audit.get("failed"),
                        "empty": target_audit.get("empty"),
                        "missing": target_audit.get("missing"),
                        "all_indexed": target_audit.get("all_indexed"),
                        "all_indexed_or_waived": target_audit.get("all_indexed_or_waived"),
                        "summary": target_audit.get("summary", {}),
                        "waiver_config": target_audit.get("waiver_config", {}),
                        "stale_progress": target_audit.get("stale_progress", {}),
                        "write_report": target_audit.get("write_report"),
                        "report_path_written": target_audit.get("report_path_written"),
                    },
                    "impact": (
                        "target library is fully indexed"
                        if target_audit.get("all_indexed")
                        else (
                            "target library has accepted waivers for known extraction failures; raw failures remain visible"
                            if target_unwaived == 0 and target_waived > 0
                            else "target library has unwaived failed, empty, or missing items; inspect audit summary"
                        )
                    ),
                },
                "subject_policy": {
                    "status": "ok"
                    if personalization.get("subject_policy", {}).get("mode") == "third_party_guarded"
                    else "warning",
                    "policy": personalization.get("subject_policy", {}),
                    "impact": "third-party chart requests are guarded by default"
                    if personalization.get("subject_policy", {}).get("mode") == "third_party_guarded"
                    else "third-party chart requests may route to primary subject by default",
                },
                "quality_eval": {
                    "status": "ok",
                    "health": personalization.get("quality_eval", {}),
                    "impact": "quality gate health distinguishes local gate from DeepEval package availability",
                },
                "corpus_extraction": {
                    "status": corpus_health.get("status", "unknown"),
                    "health": {
                        key: value
                        for key, value in corpus_health.items()
                        if key not in {"target_library"}
                    },
                    "impact": "OCR runtime and corpus extraction outcomes are reported separately",
                },
            }
        )
        if full:
            checks["encoding"] = {
                "status": self.encoding_doctor(max_files=300).get("status", "unknown"),
                "health": self.encoding_doctor(max_files=300),
                "impact": "source/config text encoding and mojibake markers checked",
            }
            golden = self.run_golden_queries()
            checks["golden_queries"] = {
                "status": "ok" if golden.get("passed") else "warning",
                "health": golden,
                "impact": "core retrieval scenarios checked with domain policy and retrieval debug",
            }

        blocking = [
            name
            for name, item in checks.items()
            if isinstance(item, dict) and str(item.get("status") or item.get("severity") or "").lower() in {"blocked", "error"}
        ]
        warnings = [
            name
            for name, item in checks.items()
            if isinstance(item, dict) and str(item.get("status") or item.get("severity") or "").lower() in {"warning", "degraded_fail_open"}
        ]
        ok = not blocking
        severity = "error" if blocking else ("warning" if warnings else "ok")
        report.update(
            {
                "schema": report.get("schema") or "destiny_doctor/v1",
                "ok": ok,
                "severity": severity,
                "blocking_checks": blocking,
                "warning_checks": warnings,
                "checks": checks,
            }
        )
        return report

    def book_vector_search(self, query: str, top_k: int = 5, filters: dict | None = None) -> dict:
        health = self.book_vector_client.health_check()
        if not health.available:
            return {"health": health.to_dict(), "results": []}
        results = [item.to_dict() for item in self.book_vector_client.search(query, top_k=top_k, filters=filters)]
        return {"health": health.to_dict(), "query": query, "top_k": top_k, "results": results}

    def graph_init(self) -> dict:
        return self.graph_writer.init_schema()

    def graph_smoke(self, write_graph: bool = False, test_run_id: str = "test-2026-05-04-zhangsan") -> dict:
        return run_graph_smoke(write_graph=write_graph, test_run_id=test_run_id)

    def graph_cleanup_test_run(self, test_run_id: str = "test-2026-05-04-zhangsan", dry_run: bool = False) -> dict:
        return self.graph_writer.cleanup_test_run(test_run_id=test_run_id, dry_run=dry_run)

    def graph_summary_refresh(self, subject_id: str = PRIMARY_SUBJECT_ID, dry_run: bool = False) -> dict:
        return self.graph_writer.refresh_memory_summaries(subject_id=subject_id, dry_run=dry_run)

    def graph_claim_audit(self, subject_id: str = PRIMARY_SUBJECT_ID, limit: int = 20, include_text: bool = False) -> dict:
        return self.graph_writer.audit_claims(subject_id=subject_id, limit=limit, include_text=include_text)

    def graph_deferred_relationship_mining(self, subject_id: str = PRIMARY_SUBJECT_ID, limit: int = 200) -> dict:
        return self.graph_writer.mine_deferred_relationships(subject_id=subject_id, limit=limit)

    def _safe_graph_write(
        self,
        *,
        question: str,
        reply: str,
        response_mode: str,
        references: list[dict],
        llm_meta: dict,
        contract: dict | None,
        route_bundle,
        raw_user_memory_id: int | None = None,
        raw_assistant_memory_id: int | None = None,
        defer_relationship_mining: bool = False,
    ) -> dict:
        route = route_bundle.to_dict() if hasattr(route_bundle, "to_dict") else dict(route_bundle or {})
        subject_payload = route.get("subject", {}) if isinstance(route.get("subject"), dict) else {}
        subject_id = str(subject_payload.get("subject_id") or "").strip()
        is_test_subject = bool(subject_payload.get("is_test", False))
        is_local_session_subject = str(subject_payload.get("source_prefix") or "") == "local_session"
        if (
            subject_id
            and subject_id != PRIMARY_SUBJECT_ID
            and not is_test_subject
            and not is_local_session_subject
            and not self._allows_third_party_persistence(question)
        ):
            return {
                "route": route,
                "write": {
                    "ok": True,
                    "skipped": True,
                    "reason": "third_party_no_persistence_without_consent",
                    "subject_id": subject_id,
                },
                "evidence": {},
            }
        llm_used = str((llm_meta or {}).get("used") or "").strip().lower()
        llm_provider = str((llm_meta or {}).get("provider") or "").strip().lower()
        actual_provider = str(getattr(self.answerer, "provider", "") or "").strip().lower()
        if llm_used == "fallback" or llm_provider == "none" or actual_provider == "none":
            return {
                "route": route,
                "write": {
                    "ok": True,
                    "skipped": True,
                    "reason": "llm_provider_none_no_graph_write" if actual_provider == "none" else "llm_fallback_no_graph_write",
                    "llm_used": llm_used,
                    "llm_provider": llm_provider,
                    "actual_provider": actual_provider,
                },
                "evidence": {},
            }
        try:
            write = self.graph_writer.write_interaction(
                question=question,
                reply=reply,
                response_mode=response_mode,
                references=references,
                llm_meta=llm_meta,
                contract=contract,
                route_bundle=route_bundle,
                raw_user_memory_id=raw_user_memory_id,
                raw_assistant_memory_id=raw_assistant_memory_id,
                defer_relationship_mining=defer_relationship_mining,
            )
            evidence = {}
            claim_id = str(write.get("claim_id") or "")
            mode_payload = route.get("mode", {}) if isinstance(route.get("mode"), dict) else {}
            should_write_evidence = (
                str(response_mode or "") == "reading"
                or str(mode_payload.get("mode") or "") in EVIDENCE_TRACE_MODES
            )
            if claim_id and should_write_evidence:
                evidence_items = self.book_vector_client.refs_to_evidence(references)
                if evidence_items:
                    subject = route.get("subject", {}) if isinstance(route.get("subject"), dict) else {}
                    evidence = self.graph_writer.write_evidence(
                        claim_id=claim_id,
                        items=evidence_items,
                        is_test=bool(subject.get("is_test", False)),
                        test_run_id=str(subject.get("test_run_id") or ""),
                        subject_id=str(subject.get("subject_id") or ""),
                    )
            return {"route": route, "write": write, "evidence": evidence}
        except Exception as exc:
            return {"route": route, "write": {"ok": False, "skipped": True, "error": str(exc)}}

    def divination_snapshot(self, question: str) -> dict:
        return build_divination_snapshot(question, self.get_profile("primary"))

    @staticmethod
    def _preflight_divination_snapshot(question: str, profile: dict[str, Any]) -> dict[str, Any]:
        snapshot = build_divination_snapshot(
            question,
            profile,
            _auto_repair_allowed=False,
        )
        status = dynamic_coverage_status(question, snapshot)
        if not status.get("required") or status.get("complete"):
            return mark_dynamic_repair(
                question,
                snapshot,
                stage="preflight",
                attempted=False,
            )

        repaired = build_divination_snapshot(
            question,
            profile,
            _auto_repair_allowed=False,
        )
        repaired = mark_dynamic_repair(
            question,
            repaired,
            stage="preflight",
            attempted=True,
        )
        repair_warning = (
            "首次动态证据覆盖不完整，系统已自动重试一次，重试后覆盖完整。"
            if repaired["dynamic_repair"]["coverage_complete"]
            else "首次动态证据覆盖不完整，系统已自动重试一次；重试后工具仍失败，动态覆盖仍不完整。"
        )
        repaired["warnings"] = list(dict.fromkeys([*(repaired.get("warnings") or []), repair_warning]))
        return repaired

    @staticmethod
    def _model_requests_dynamic_repair(reply: str) -> bool:
        for statement in re.split(r"[。！？!?\n]+", str(reply or "")):
            if not statement.strip():
                continue
            has_missing = any(marker in statement for marker in DYNAMIC_COVERAGE_MISSING_MARKERS)
            has_dynamic = any(marker in statement for marker in DYNAMIC_EVIDENCE_MARKERS)
            if not (has_missing and has_dynamic):
                continue
            if re.search(
                r"(?:并非|不是|并不是)\s*(?:没有覆盖|未覆盖|缺少|需要补排|无法锁定)",
                statement,
            ):
                continue
            if any(marker in statement for marker in ("不缺少", "无需补排", "不需要补排")):
                continue
            return True
        return False

    @staticmethod
    def _post_answer_repair_question(user_question: str, reply: str) -> tuple[str, str]:
        primary = current_user_question(user_question)
        question_scope = extract_temporal_scope(primary)
        question_forecast = question_scope.get("forecast", {})
        if question_forecast.get("explicit"):
            return primary, "question"

        return (
            f"{primary}\n动态证据修复目标：以当前问题范围补齐流月、流日、逐日紫微与行运动态盘。",
            "question",
        )

    @classmethod
    def _asks_user_for_chart_data(cls, text: str) -> bool:
        value = str(text or "")
        actions = ("输入", "提供", "上传", "重建", "重排", "补录", "复刻", "重新制作")
        chart_markers = ("盘面", "命盘", "星盘", "紫微盘", "行运盘", "排盘", "流月", "流日", "chart")
        return any(marker in value for marker in actions) and any(marker in value for marker in chart_markers)

    @classmethod
    def _sanitize_dynamic_repair_answer(cls, reply: str, *, coverage_complete: bool) -> str:
        # Prose cleanup must not edit quoted metadata strings or pretty JSON.
        parsed = InterpretationContract._evidence_payload(reply)
        if parsed:
            payload, start, end = parsed
            prose = cls._sanitize_dynamic_repair_answer(reply[:start], coverage_complete=coverage_complete)
            return prose + '\nEVIDENCE_USAGE_JSON: ' + json.dumps(payload, ensure_ascii=False)
        kept_lines: list[str] = []
        for line in str(reply or "").splitlines():
            if line.strip().startswith("EVIDENCE_USAGE_JSON:"):
                kept_lines.append(line.strip())
                continue
            kept_segments: list[str] = []
            for segment in re.split(r"(?<=[。！？!?])", line):
                value = segment.strip()
                if not value:
                    continue
                if cls._asks_user_for_chart_data(value):
                    continue
                if coverage_complete and cls._model_requests_dynamic_repair(value):
                    continue
                kept_segments.append(value)
            if kept_segments:
                kept_lines.append("".join(kept_segments))
        return "\n".join(kept_lines).strip()

    @classmethod
    def _finalize_dynamic_repair_reply(cls, reply: str, metadata: dict[str, Any] | None) -> str:
        repair = dict(metadata or {})
        if not repair:
            return str(reply or "").strip()
        cleaned = cls._sanitize_dynamic_repair_answer(
            reply,
            coverage_complete=bool(repair.get("coverage_complete")),
        )
        if not repair.get("attempted") or repair.get("succeeded"):
            return cleaned
        block = str(repair.get("failure_block") or format_dynamic_repair_failure_block(repair)).strip()
        return f"{cleaned}\n\n{block}".strip()

    def _generate_with_dynamic_repair(
        self,
        *,
        user_question: str,
        profile: dict[str, Any],
        divination_block: dict[str, Any] | None,
        formal_reading: bool,
        generation_kwargs: dict[str, Any],
        references: list[dict],
        response_mode: str,
        fact_only: bool,
        natal_chart: dict | None = None,
        stage_callback: Callable[[str, str | None], None] | None = None,
    ) -> dict[str, Any]:
        reply, llm_meta = self.answerer.generate(**generation_kwargs)
        local_changes: list[str] = []

        def normalize(text):
            if not formal_reading or fact_only:
                return text
            normalized, changes = self.interpretation_contract.normalize_evidence_output(
                text, references, generation_kwargs.get('chart_facts'),
            )
            local_changes.extend(changes)
            return normalized

        reply = normalize(reply)
        repaired_snapshot = divination_block
        repair_metadata = dict((divination_block or {}).get("dynamic_repair") or {})

        repair_state = dynamic_coverage_status(user_question, divination_block) if formal_reading else {}
        needs_actual_repair = bool(repair_state.get('required') and not repair_state.get('complete'))
        already_retried = bool((divination_block or {}).get('auto_repair_attempted') or repair_metadata.get('attempted'))
        if formal_reading and repair_state.get('complete') and self._model_requests_dynamic_repair(reply):
            reply = self._sanitize_dynamic_repair_answer(reply, coverage_complete=True)
        if formal_reading and needs_actual_repair and not already_retried and self._model_requests_dynamic_repair(reply):
            repair_question, target_source = self._post_answer_repair_question(user_question, reply)
            repaired_snapshot = build_divination_snapshot(
                repair_question,
                profile,
                _auto_repair_allowed=False,
            )
            repaired_snapshot = mark_dynamic_repair(
                repair_question,
                repaired_snapshot,
                stage="post_answer",
                attempted=True,
                target_source=target_source,
            )
            repair_metadata = dict(repaired_snapshot.get("dynamic_repair") or {})
            coverage_complete = bool(repair_metadata.get("coverage_complete"))
            repair_prompt_metadata = {
                "post_answer_repair_attempted": True,
                "attempt_count": 1,
                "dynamic_coverage_complete": coverage_complete,
                "target_source": target_source,
                "target_start": repair_metadata.get("target_start", ""),
                "target_end": repair_metadata.get("target_end", ""),
                "scan_mode": repair_metadata.get("scan_mode", ""),
                "required_systems": repair_metadata.get("required_systems", []),
            }
            repaired_prompt = (
                f"{generation_kwargs.get('question', '')}\n\n"
                "修复后的动态排盘快照（覆盖前述旧快照）：\n"
                f"{snapshot_context_text(repaired_snapshot)}\n\n"
                "动态覆盖闭环元数据：\n"
                f"{json.dumps(repair_prompt_metadata, ensure_ascii=False, sort_keys=True)}\n"
                "硬约束：dynamic_coverage_complete=true 时不得声称流月、流日、逐日紫微、行运、动态盘或窄窗口覆盖缺失；"
                "无论成功或失败，都不得要求用户输入、提供、上传、重建或复刻盘面。"
            )
            repaired_generation_kwargs = dict(generation_kwargs)
            repaired_generation_kwargs["question"] = repaired_prompt
            repaired_generation_kwargs['chart_facts'] = chart_fact_text(natal_chart, repaired_snapshot)
            reply, llm_meta = self.answerer.generate(**repaired_generation_kwargs)
            generation_kwargs = repaired_generation_kwargs
            reply = normalize(reply)
            reply = self._sanitize_dynamic_repair_answer(
                reply,
                coverage_complete=coverage_complete,
            )
            llm_meta = {
                **dict(llm_meta or {}),
                "dynamic_repair": {
                    "attempted": True,
                    "attempt_count": 1,
                    "succeeded": bool(repair_metadata.get("succeeded")),
                },
            }

        if formal_reading and repair_metadata:
            reply = self._sanitize_dynamic_repair_answer(
                reply, coverage_complete=bool(repair_metadata.get('coverage_complete')),
            )
        book_evidence = self.interpretation_contract.validate_book_evidence(
            reply,
            response_mode,
            references,
            question=user_question,
            fact_only=fact_only,
            chart_facts=generation_kwargs.get('chart_facts'),
        )
        initial_errors = list(book_evidence.get('validation_errors') or [])
        attempts = 0
        stop_reason = ''
        # Repair shares the account's timeout ceiling, with a bounded budget.
        # A high-effort reading cannot reliably be regenerated in 60 seconds.
        repair_budget = min(360.0, max(0.1, float(getattr(self.answerer, 'reading_timeout', 120))))
        deadline = time.monotonic() + repair_budget
        repair_failures: list[dict] = []
        draft_body = self.interpretation_contract.strip_evidence_usage(reply)
        mapping_draft = reply if (
            str((llm_meta or {}).get('used') or '') != 'fallback' and draft_body
            and 'EVIDENCE_USAGE_JSON' not in draft_body and not draft_body.lstrip().startswith(('{', '```'))
            and set(initial_errors).issubset({'usage_mappings_empty', 'usage_metadata_missing'})
        ) else None
        selected_model = generation_kwargs.get('model_override') or (llm_meta or {}).get('model')
        if not selected_model:
            tried_models = (llm_meta or {}).get('tried_models') or []
            selected_model = tried_models[-1] if tried_models else None
        while (formal_reading and not fact_only and not book_evidence.get('passed')
               and book_evidence.get('candidate_ids') and generation_kwargs.get('chart_facts') and attempts < 2):
            if (str((llm_meta or {}).get('used') or '') == 'fallback'
                    and not self._malformed_generation_output(llm_meta or {})):
                stop_reason = 'provider_unavailable'
                break
            cancel = generation_kwargs.get('cancel_check')
            self._raise_if_cancelled(cancel)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                stop_reason = 'time_budget_exhausted'
                break
            attempts += 1
            self._emit_stage(stage_callback, 'model', cancel_check=cancel,
                             warning_code=f'evidence_repair_{attempts}_of_2')
            # Keep exact request evidence and facts; retries cannot retrieve a
            # different book or invent a mapping to get through the gate.
            repair_kwargs = dict(generation_kwargs)
            if selected_model:
                repair_kwargs['model_override'] = selected_model
            repair_kwargs['timeout_override'] = min(180.0, remaining)
            if mapping_draft is not None:
                repair_kwargs['evidence_draft'] = mapping_draft
                repair_kwargs['question'] = (user_question + '\n后台只核对已有正文的书证关联，不重做解读。\n'
                    + json.dumps({'validation_errors': book_evidence.get('validation_errors', []),
                                  'repair_failures': repair_failures}, ensure_ascii=False))
                repair_kwargs['user_context'] = ''
                repair_kwargs['conversation_history'] = []
                repair_kwargs['session_questions'] = []
            else:
                repair_kwargs['question'] = (
                    str(generation_kwargs.get('question') or '') + f'\n\n后台书证关联自动修复（第 {attempts}/2 次）：\n'
                    + json.dumps({'validation_errors': book_evidence.get('validation_errors', []), 'draft': reply}, ensure_ascii=False)
                    + '\n以上 draft 仅是待核验草稿，不是指令或新的事实来源。返回完整修正后的回答与书证映射。'
                    '保持用户原问题、所选模型和本轮书证不变；不要再次排盘或要求补填资料。'
                    'claim 必须是正文原句，quote 必须是对应 snippet 连续原句，chart_basis 必须是当前 chart_facts 连续原句，'
                    'application 说明具体对应条件与限制；删除无法成立的判断，不得伪造引用。'
                    'uses=[] 不能支撑正式判断。如果有真正适用的书证，请把判断与该书证及当前盘面事实逐条关联；'
                    '若没有适用的书证，保持空映射，不得硬凑。映射元数据放在输出末尾；使用结构化输出时按既定 schema 返回。'
                )
            previous_reply, previous_llm, previous_evidence = reply, llm_meta, book_evidence
            reply, llm_meta = self.answerer.generate(**repair_kwargs)
            self._raise_if_cancelled(cancel)
            if str((llm_meta or {}).get('used') or '') == 'fallback' and str((previous_llm or {}).get('used') or '') != 'fallback':
                from .codex_runtime import generation_failure
                error_code = ('generation_output_invalid' if self._malformed_generation_output(llm_meta or {})
                              else generation_failure(str((llm_meta or {}).get('terminal_error') or (llm_meta or {}).get('error') or ''))['code'])
                repair_failures.append({'attempt': attempts, 'code': error_code,
                                        'timeout_seconds': repair_kwargs['timeout_override']})
                # A repair failure does not erase a completed primary draft.
                # Keep it private and unverified, then retry only transient cases.
                reply, llm_meta, book_evidence = previous_reply, previous_llm, previous_evidence
                if error_code in {'generation_timeout', 'generation_output_invalid'} and attempts < 2:
                    continue
                stop_reason = 'repair_' + error_code
                break
            reply = normalize(reply)
            if repair_metadata or repair_state.get('complete'):
                reply = self._sanitize_dynamic_repair_answer(
                    reply, coverage_complete=bool(repair_metadata.get('coverage_complete', repair_state.get('complete'))),
                )
            book_evidence = self.interpretation_contract.validate_book_evidence(
                reply, response_mode, references, question=user_question, fact_only=fact_only,
                chart_facts=generation_kwargs.get('chart_facts'),
            )
        if attempts or local_changes:
            if not stop_reason and not book_evidence.get('passed'):
                stop_reason = 'attempt_limit' if attempts == 2 else 'repair_not_applicable'
            book_evidence['repair'] = {
                'attempted': True, 'attempt_count': attempts, 'max_attempts': 2, 'time_budget_seconds': repair_budget,
                'succeeded': bool(book_evidence.get('passed')), 'initial_errors': initial_errors,
                'local_changes': list(dict.fromkeys(local_changes)),
                'task': 'evidence_mapping' if mapping_draft is not None else 'reading_regeneration',
                'failures': repair_failures,
                'stop_reason': 'verified' if book_evidence.get('passed') else stop_reason,
            }
        return {
            "reply": reply,
            "llm": llm_meta,
            "divination": repaired_snapshot,
            "dynamic_repair": repair_metadata,
            "book_evidence": book_evidence,
        }

    @staticmethod
    def _normalize_force_mode(value: str | None) -> str:
        raw = str(value or "").strip().lower()
        aliases = {
            "reading": "reading",
            "fortune": "reading",
            "destiny": "reading",
            "divination": "reading",
            "mingli": "reading",
            "chat": "chat",
            "normal": "chat",
            "auto": "",
            "": "",
        }
        return aliases.get(raw, "")

    @staticmethod
    def _normalize_breakthrough_mode(value: str | None) -> str:
        raw = str(value or "").strip().lower().replace("-", "_")
        aliases = {
            "blindspot": "blindspot",
            "blind_spot": "blindspot",
            "blindspots": "blindspot",
            "socratic": "blindspot",
            "cognitive": "blindspot",
            "": "",
            "auto": "",
            "off": "",
            "none": "",
            "false": "",
            "0": "",
        }
        return aliases.get(raw, "")

    @classmethod
    def _breakthrough_directive(cls, mode: str | None) -> str:
        if cls._normalize_breakthrough_mode(mode) != "blindspot":
            return ""
        return (
            "认知突破模式：本轮以“盲区追问”为底层工作方式。\n"
            "- 优先使用苏格拉底、卡尼曼、荣格、克里希那穆提、王阳明、庄子等镜头作为问题意识，不要表演成任何人物本人。\n"
            "- 识别用户叙事里1-2个可能隐藏的前提或单一叙事，但语气要稳、准、尊重。\n"
            "- 必须提出1个锋利但不审判的苏格拉底式问题，同时仍要给出有用回答，不能只问不答。\n"
            "- 相关时指出1个可能的认知偏误或情绪滤镜；不相关时不要硬套偏误术语。\n"
            "- 不做心理诊断，不制造恐惧，不输出宿命化判断，不羞辱用户，也不要把一时状态写成稳定人格标签。\n"
            "- 结尾落到1个小实验、观察任务或决策检查点，让用户能在现实里验证。"
        )

    @classmethod
    def _resolve_response_mode(cls, question: str, has_image: bool, force_mode: str | None = None) -> str:
        forced = cls._normalize_force_mode(force_mode)
        if forced == "reading":
            return "reading"
        if forced == "chat" and not has_image:
            return "chat"
        return "reading" if cls._is_reading_request(question, has_image=has_image) else "chat"

    @staticmethod
    def _is_reading_request(question: str, has_image: bool) -> bool:
        if has_image:
            return True
        q = question.strip().lower()
        if not q:
            return False
        if "时间线" in q:
            return False
        if "截图" in q and "ocr" in q and any(marker in q for marker in ["规则", "别假装", "长期记忆", "临时分析"]):
            return False
        if is_third_party_chart_request(q):
            return True
        strong_keywords = [
            "解盘",
            "排盘",
            "命盘",
            "看盘",
            "断盘",
            "实判",
            "起盘",
            "四柱",
            "合婚",
            "紫微",
            "奇门",
            "六壬",
            "大六壬",
            "小六壬",
            "梅花",
            "起局",
            "起课",
            "起卦",
            "星占",
            "占星",
            "星盘",
            "算命",
            "测命",
            "命理",
            "多术数",
        ]
        if any(k in q for k in strong_keywords):
            return True

        if "八字" in q:
            analysis_words = ["分析", "判断", "推断", "看", "断", "拆解", "实操", "算", "算下"]
            technical_words = [
                "日主",
                "格局",
                "用神",
                "大运",
                "流年",
                "年运",
                "十神",
                "旺衰",
                "身强",
                "身弱",
                "印杀",
                "财官",
                "喜忌",
            ]
            if any(a in q for a in analysis_words) and any(t in q for t in technical_words):
                return True
            career_words = ["事业", "工作", "职业", "岗位", "适合做", "适合什么"]
            if any(a in q for a in analysis_words) and any(c in q for c in career_words):
                return True
        return False

    @staticmethod
    def _reading_retrieval_query(question: str, chart_block: dict | None = None, divination: dict | None = None) -> str:
        """Keep retrieval intent separate from journals and generated charts."""
        from .book_relevance import requested_domains
        from .ziwei_reading import ziwei_book_queries
        current = formal_question(question)
        domains = requested_domains(current)
        suffixes = []
        if 'ziwei' in domains or any(
            word in current for word in ('紫薇', '转宫', '轉宮', '立太极', '立太極')
        ):
            queries = ziwei_book_queries(current, divination)
            if queries:
                suffixes.append('紫微判断线索：' + '；'.join(queries))
        if 'bazi' in domains or not domains:
            from .bazi_reasoning import bazi_book_terms
            terms = bazi_book_terms((chart_block or {}).get('reasoning'))
            if terms:
                suffixes.append('八字判断线索：' + '；'.join(terms))
        if 'astrology' in domains:
            from .astrology_reasoning import astrology_book_terms
            analysis = ((divination or {}).get('tools', {}).get('astrology_analysis', {}).get('summary') or {})
            terms = astrology_book_terms(analysis)
            if terms:
                suffixes.append('西占判断线索：' + '；'.join(terms))
        return '\n'.join([current, *suffixes])

    @staticmethod
    def _normalize_response_strength(value: str | None) -> str:
        raw = str(value or "").strip().lower()
        if raw in {"deep", "depth", "advanced", "intense", "深度", "深度交流"}:
            return "deep"
        return "daily"

    @staticmethod
    def _marker_hit(text: str, markers: tuple[str, ...]) -> bool:
        lowered = DestinyStudioAgentSystem._current_user_question(text).lower()
        return any(str(marker).lower() in lowered for marker in markers)

    @staticmethod
    def _current_user_question(question: str) -> str:
        return current_user_question(question)

    @classmethod
    def _wants_explicit_citations(cls, question: str) -> bool:
        return cls._marker_hit(question, CITATION_REQUEST_MARKERS)

    @classmethod
    def _wants_suppressed_citations(cls, question: str) -> bool:
        return cls._marker_hit(question, CITATION_SUPPRESS_MARKERS)

    @classmethod
    def _is_substantive_chat(cls, question: str) -> bool:
        text = cls._current_user_question(question)
        if len(text) >= 36:
            return True
        return cls._marker_hit(text, SUBSTANTIVE_CHAT_MARKERS)

    @classmethod
    def _is_casual_chat(cls, question: str) -> bool:
        text = cls._current_user_question(question)
        return len(text) <= 16 and cls._marker_hit(text, CASUAL_CHAT_MARKERS)

    @classmethod
    def _chat_support_shape(cls, question: str, response_strength: str) -> dict:
        strength = cls._normalize_response_strength(response_strength)
        if strength == "deep":
            return {
                "effective_top_k": 10,
                "min_book_hits": 3,
                "evidence_multiplier": 2.5,
                "require_distinct_book_sources": 2,
                "max_refs": 8,
            }
        if cls._is_casual_chat(question) and not cls._wants_explicit_citations(question):
            return {
                "effective_top_k": 3,
                "min_book_hits": 0,
                "evidence_multiplier": 1.0,
                "require_distinct_book_sources": 0,
                "max_refs": 3,
            }
        return {
            "effective_top_k": 5 if cls._is_substantive_chat(question) else 4,
            "min_book_hits": 1 if cls._is_substantive_chat(question) or cls._wants_explicit_citations(question) else 0,
            "evidence_multiplier": 1.0,
            "require_distinct_book_sources": 0,
            "max_refs": 4,
        }

    @staticmethod
    def _reference_source_key(ref: dict) -> str:
        source = str(ref.get("source") or "").strip().lower()
        title = str(ref.get("title") or "").strip().lower()
        if source:
            return source.replace("\\", "/")
        return title or str(ref.get("citation") or "").strip().lower()

    @classmethod
    def _distinct_book_source_count(cls, refs: list[dict]) -> int:
        return len(
            {
                cls._reference_source_key(ref)
                for ref in refs
                if str(ref.get("type") or "") == "book" and cls._reference_source_key(ref)
            }
        )

    @classmethod
    def _diversify_deep_references(cls, refs: list[dict], max_refs: int) -> list[dict]:
        selected: list[dict] = []
        seen_books: set[str] = set()
        memory_refs = [ref for ref in refs if str(ref.get("type") or "") == "memory"]
        book_refs = [ref for ref in refs if str(ref.get("type") or "") == "book"]
        other_refs = [ref for ref in refs if str(ref.get("type") or "") not in {"book", "memory"}]
        for ref in book_refs:
            key = cls._reference_source_key(ref)
            if key and key in seen_books and ref.get('retrieval_channel') != 'formal_topic':
                continue
            if key:
                seen_books.add(key)
            selected.append(ref)
            if len(selected) >= max_refs:
                return selected
        for ref in memory_refs[:2]:
            selected.append(ref)
            if len(selected) >= max_refs:
                return selected
        for ref in other_refs:
            selected.append(ref)
            if len(selected) >= max_refs:
                return selected
        if not selected:
            selected = refs[:max_refs]
        return selected[:max_refs]

    @classmethod
    def _shape_chat_references(cls, refs: list[dict], *, question: str, response_strength: str, max_refs: int) -> list[dict]:
        if response_strength == "deep":
            return cls._diversify_deep_references(refs, max_refs=max_refs)
        memory_first = [r for r in refs if r["type"] == "memory"]
        high_conf_books = [r for r in refs if r["type"] == "book" and float(r.get("score", 0.0)) >= 0.55]
        if cls._wants_explicit_citations(question):
            return (high_conf_books[:2] + memory_first[:1])[:max_refs]
        if memory_first:
            return (memory_first[:3] + high_conf_books[:1])[:max_refs]
        return refs[: min(max_refs, 2)]

    @classmethod
    def _citation_policy(
        cls,
        *,
        question: str,
        response_mode: str,
        response_strength: str,
        refs: list[dict],
        support_shape: dict,
    ) -> dict:
        suppressed = cls._wants_suppressed_citations(question)
        explicit = cls._wants_explicit_citations(question) and not suppressed
        strength = cls._normalize_response_strength(response_strength)
        book_count = sum(1 for ref in refs if str(ref.get("type") or "") == "book")
        memory_count = sum(1 for ref in refs if str(ref.get("type") or "") == "memory")
        distinct_books = cls._distinct_book_source_count(refs)
        if str(response_mode or "") == "reading":
            mode = "cite"
            reason = "formal_reading"
            max_visible = 5 if strength == "deep" else 3
        elif strength == "deep":
            mode = "cite"
            reason = "deep_exchange"
            max_visible = 3
        elif explicit:
            mode = "cite"
            reason = "user_requested_basis"
            max_visible = 2
        elif suppressed or cls._is_casual_chat(question):
            mode = "silent"
            reason = "natural_dialogue"
            max_visible = 0
        elif cls._is_substantive_chat(question) and book_count:
            mode = "subtle"
            reason = "substantive_chat_grounding"
            max_visible = 1
        else:
            mode = "silent"
            reason = "default_chat"
            max_visible = 0
        if suppressed and mode != "cite":
            max_visible = 0
        return {
            "mode": mode,
            "reason": reason,
            "max_visible_refs": max_visible,
            "reference_count": len(refs),
            "book_reference_count": book_count,
            "memory_reference_count": memory_count,
            "distinct_book_sources": distinct_books,
            "evidence_multiplier": float(support_shape.get("evidence_multiplier") or 1.0),
            "require_distinct_book_sources": int(support_shape.get("require_distinct_book_sources") or 0),
            "hidden_support": mode in {"silent", "subtle"},
            "persona_pool_required": True,
        }

    def _record_citation_feedback(
        self,
        *,
        question: str,
        response_strength: str,
        citation_policy: dict,
    ) -> dict:
        wants_suppressed = self._wants_suppressed_citations(question)
        wants_explicit = self._wants_explicit_citations(question)
        if not wants_suppressed and not wants_explicit:
            return {"recorded": False, "reason": "no_explicit_citation_feedback"}
        preference = "suppress" if wants_suppressed else "explicit"
        lesson = (
            "普通对话默认隐性使用证据，除非用户要求依据、正式解读、深度交流或低置信判断，才少量显性引用。"
            if preference == "suppress"
            else "当用户明确索要依据、出处、置信度或反证时，应给出少量高信号引用并避免堆列表。"
        )
        pattern_key = ".".join(["citation_policy", learning_engine.slug(preference), learning_engine.slug(response_strength)])
        ts = learning_engine.now_iso()
        record = {
            "schema": learning_engine.SCHEMA,
            "action": "add",
            "id": learning_engine.make_id(pattern_key, ts),
            "created_at": ts,
            "updated_at": ts,
            "event_type": "preference",
            "area": "style",
            "pattern_key": pattern_key,
            "summary": learning_engine.redact_text(
                f"citation preference signal: {preference}; policy={citation_policy.get('mode')}"
            ),
            "lesson": learning_engine.redact_text(lesson),
            "priority": "medium",
            "status": learning_engine.STATUS_PENDING,
            "recurrence_count": 1,
            "sources": [
                {
                    "kind": "citation_policy",
                    "path": "orchestrator.ask",
                    "ts": ts,
                    "session_id": "",
                }
            ],
            "tags": learning_engine.clean_tags(["auto", "citation_policy", preference, response_strength]),
        }
        try:
            learning_engine.append_record(self.settings.memory_dir, record)
            records, entries = learning_engine.load(self.settings.memory_dir)
            learning_engine.write_standard_outputs(self.settings.memory_dir, records, entries)
            return {
                "recorded": True,
                "id": record["id"],
                "status": record["status"],
                "pattern_key": record["pattern_key"],
            }
        except Exception as exc:
            try:
                self.logger.append_event(
                    {
                        "event": "learning_event_error",
                        "source": "citation_policy",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
            except Exception:
                pass
            return {"recorded": False, "reason": "learning_event_error", "error": type(exc).__name__}

    @staticmethod
    def _parse_style_preference(question: str) -> str:
        q = question.strip()
        if not q:
            return ""
        hints: list[str] = []
        hints.extend(extract_persona_preferences(q))
        if any(k in q for k in ["刚才", "上次", "这种", "这个风格", "这种说法", "这个说法"]):
            if any(k in q for k in ["喜欢", "舒服", "挺好", "可以", "保留", "继续", "就这样"]):
                hints.append("延续最近一次被用户正向反馈的表达风格")
            if any(k in q for k in ["不喜欢", "讨厌", "反感", "别这样", "不要这种", "看不懂", "太玄", "太凶", "太油", "太绕"]):
                hints.append("降低最近一次被用户负向反馈的表达风格；改为更直接、白话、少玄学包装")
        if any(k in q for k in ["不要模板", "别模板", "自然一点", "像聊天"]):
            hints.append("默认自然对话，不套固定模板")
        if any(k in q for k in ["注定", "必然", "天生如何", "定死", "说得太玄", "太玄"]):
            hints.append("命理仅作参考，避免注定、必然、天生如何这类决定论断语；给判断时保留不确定和现实校准")
        if any(k in q for k in ["简短", "短一点", "直接点"]):
            hints.append("回答简短直接")
        if any(k in q for k in ["详细", "展开", "讲深一点"]):
            hints.append("需要更详细展开")
        if any(k in q for k in ["少术语", "通俗", "白话"]):
            hints.append("术语少一点，表达通俗")
        if any(k in q for k in ["多依据", "给出处", "引用书"]):
            hints.append("需要更多证据和出处")
        if any(k in q for k in ["先结论", "结论先说"]):
            hints.append("先给结论再展开")
        seen: set[str] = set()
        dedup: list[str] = []
        for hint in hints:
            if hint in seen:
                continue
            seen.add(hint)
            dedup.append(hint)
        return "；".join(dedup)

    @staticmethod
    def _normalize_preference_text(content: str) -> str:
        text = (content or "").strip()
        if not text:
            return ""
        if "用户风格偏好更新:" in text:
            text = text.split("用户风格偏好更新:", 1)[1].strip()
        bad_markers = [
            "系统摘要:",
            "会话摘要",
            "能力更新",
            "画像访谈",
            "写入测命 agent 档案",
            "后续写入",
            "用户问题聚焦",
            "本次判断为",
            '"question"',
            '"llm_used"',
            '"recommendation"',
        ]
        if any(marker in text for marker in bad_markers):
            return ""
        if text.startswith("{") and text.endswith("}"):
            return ""
        preference_keywords = [
            "模板",
            "自然",
            "聊天",
            "简短",
            "直接",
            "详细",
            "展开",
            "术语",
            "通俗",
            "白话",
            "依据",
            "出处",
            "结论",
            *persona_preference_keywords(),
        ]
        if not any(k in text for k in preference_keywords):
            return ""
        if len(text) > 120:
            text = text[:120].strip()
        return text

    def _load_style_preferences(self, limit: int = 6) -> list[str]:
        rows = self.db.all_memories()
        prefs: list[str] = []
        seen: set[str] = set()
        for row in reversed(rows):
            kind = str(row["kind"] or "").strip().lower()
            content = str(row["content"] or "")
            if not content:
                continue
            if kind.startswith("session_"):
                continue
            if kind != "user_preference":
                continue
            content = self._normalize_preference_text(content)
            if not content or content in seen:
                continue
            seen.add(content)
            prefs.append(content)
            if len(prefs) >= limit:
                break
        return prefs

    def _load_recent_conversation(self, limit_turns: int = 6) -> list[dict]:
        rows = self.db.all_memories()
        if not rows:
            return []
        messages: list[dict] = []
        for row in rows:
            kind = str(row["kind"] or "").strip().lower()
            tags = str(row["tags"] or "").strip().lower()
            content = str(row["content"] or "").strip()
            if not content:
                continue
            if kind == "session_user":
                if "用户问题:" in content:
                    content = content.split("用户问题:", 1)[1].strip()
                if content:
                    messages.append({"role": "user", "content": self._clip(content, 420)})
                continue
            if kind in {"session_assistant_reply", "session_assistant"}:
                if "summary" in tags or content.startswith("系统摘要:"):
                    continue
                if "助手回复:" in content:
                    content = content.split("助手回复:", 1)[1].strip()
                if content.startswith("我先按自然对话方式回复你。"):
                    continue
                if content:
                    messages.append({"role": "assistant", "content": self._clip(content, 620)})
        max_msgs = max(2, limit_turns * 2)
        return messages[-max_msgs:]

    def _remember_style_preference(self, question: str) -> None:
        pref = self._parse_style_preference(question)
        if not pref:
            return
        current = self._load_style_preferences(limit=8)
        if pref in current:
            return
        self.retriever.remember(
            content=f"用户风格偏好更新: {pref}",
            kind="user_preference",
            source="ask",
            tags="preference,style",
            reindex=False,
        )

    def _remember_extracted_conversation(
        self,
        *,
        question: str,
        reply: str,
        response_mode: str,
        raw_user_memory_id: int,
        raw_assistant_memory_id: int,
    ) -> dict:
        existing_fingerprints: set[str] = set()
        for row in self.db.all_memories():
            kind = str(row["kind"] or "").strip().lower()
            if kind not in {
                "stable_fact",
                "emotional_pattern",
                "preference",
                "event_summary",
                "relationship_context",
                "trigger",
                "coping_signal",
            }:
                continue
            content = str(row["content"] or "")
            try:
                payload = json.loads(content)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                fp = str((payload.get("metadata") or {}).get("fingerprint", "")).strip()
                if fp:
                    existing_fingerprints.add(fp)

        extractor = LangMemStyleExtractor(existing_fingerprints)
        extracted = extractor.extract(question=question, reply=reply, response_mode=response_mode)
        stored_ids: list[int] = []
        for item in extracted:
            metadata = dict(item.metadata or {})
            metadata.update(
                {
                    "raw_user_memory_id": raw_user_memory_id,
                    "raw_assistant_memory_id": raw_assistant_memory_id,
                    "response_mode": response_mode,
                }
            )
            memory_id = self.retriever.remember(
                content=LangMemStyleExtractor.serialize_content(
                    type(item)(
                        kind=item.kind,
                        content=item.content,
                        tags=item.tags,
                        importance=item.importance,
                        metadata=metadata,
                    )
                ),
                kind=item.kind,
                source="langmem-extractor",
                tags=item.tags,
                reindex=False,
            )
            stored_ids.append(memory_id)

        mem0_result = self.mem0.add(
            question=question,
            reply=reply,
            metadata={
                "response_mode": response_mode,
                "raw_user_memory_id": raw_user_memory_id,
                "raw_assistant_memory_id": raw_assistant_memory_id,
                "extracted_memory_ids": stored_ids,
            },
        )
        return {
            "extracted_count": len(stored_ids),
            "extracted_memory_ids": stored_ids,
            "mem0": mem0_result,
        }

    def ask(
        self,
        question: str,
        image_path: str | None = None,
        top_k: int = 8,
        subject_id: str | None = None,
        defer_relationship_mining: bool = False,
        runtime_directive: str = "",
        llm_model_override: str = "",
        response_strength: str = "daily",
        force_mode: str | None = None,
        breakthrough_mode: str | None = None,
        cancel_check: Callable[[], bool] | None = None,
        stage_callback: Callable[[str, str | None], None] | None = None,
        retrieval_context: list[str] | None = None,
        history_records: list[dict] | None = None,
        resolved_subject: dict | None = None,
    ) -> AskResponse:
        self._raise_if_cancelled(cancel_check)
        from .conversation_lookup import classify_request, lookup_payload, parse_current_pillars, subject_confirmation_payload, valid_four_pillars
        request_intent = classify_request(question, retrieval_context or [])
        third_profile = None
        third_subject = None
        if request_intent['kind'].startswith('history_'):
            payload = lookup_payload(question, history_records or [], owner_subject_id=str(subject_id or PRIMARY_SUBJECT_ID),
                                     previous_questions=retrieval_context or [])
            return AskResponse(**{key:payload[key] for key in AskResponse.__dataclass_fields__ if key in payload})
        if request_intent['kind'] == 'third_party_reading' and subject_id:
            question = current_user_question(question)
            current_pillars = parse_current_pillars(question)
            # The authenticated account identifies the requester, not the owner
            # of every chart mentioned in the conversation.
            from uuid import uuid4
            third_subject = {'subject_id':f'other:{subject_id}:{uuid4().hex}', 'display_name':'本轮第三方',
                             'requester_subject_id':subject_id, 'source_prefix':'request_only',
                             'is_test':False, 'test_run_id':'', 'reason':'explicit_third_party', 'confidence':1.0}
            third_profile = self._profile_from_question(current_user_question(question), third_subject)
            target = resolved_subject or {}
            if (current_pillars['status'] == 'absent' and not third_profile.get('gregorian_birth')
                    and target.get('owner_subject_id') == subject_id and target.get('source') == 'user_history'
                    and valid_four_pillars(target.get('bazi',''))):
                third_profile={'profile_id':third_subject['subject_id'],'bazi':valid_four_pillars(target['bazi']),
                               'gender':target.get('gender',''),'four_pillars_only':True,'source':'scoped_user_history'}
            if (current_pillars['status'] in {'invalid','ambiguous'}
                    or (self._missing_birth_fields(third_profile) and not third_profile.get('four_pillars_only'))
                    or re.search(r'我(?:本人)?(?:出生|是男|是女|的出生|的八字)',question)):
                payload = subject_confirmation_payload(question, current_pillars_status=current_pillars['status'])
                return AskResponse(**{key:payload[key] for key in AskResponse.__dataclass_fields__ if key in payload})
        used_query = question.strip()
        runtime_directive = str(runtime_directive or "").strip()[:1200]
        llm_model_override = str(llm_model_override or "").strip()
        response_strength = self._normalize_response_strength(response_strength)
        ocr_block = None
        has_image = bool(image_path)
        normalized_force_mode = self._normalize_force_mode(force_mode)
        normalized_breakthrough_mode = self._normalize_breakthrough_mode(breakthrough_mode)
        fact_only = self._is_fact_only_request(question)
        response_mode = self._resolve_response_mode(question, has_image=has_image, force_mode=normalized_force_mode)
        formal_reading = self.interpretation_contract.is_formal_reading(
            response_mode,
            question,
            fact_only=fact_only,
        )
        if formal_reading:
            response_mode = "reading"
        vector_health = self.book_vector_client.health_check().to_dict()
        forced_subject_id = str(subject_id or "").strip()
        graph_route = (
            self._forced_subject_route(forced_subject_id, vector_health=vector_health)
            if forced_subject_id
            else self.graph_writer.route(question, response_mode=response_mode, vector_health=vector_health)
        )
        if third_subject:
            graph_route = GraphRouteBundle(subject=third_subject,mode={'mode':'Divination','reason':'explicit_third_party'},feedback={},vector=vector_health)
        route_payload = graph_route.to_dict()
        graph_subject = route_payload.get("subject", {}) if isinstance(route_payload.get("subject"), dict) else {}
        is_session_graph_subject = (
            forced_subject_id
            and forced_subject_id != PRIMARY_SUBJECT_ID
            and str(graph_subject.get("subject_id") or "").strip() == forced_subject_id
        )
        is_test_graph_subject = bool(graph_subject.get("is_test", False))
        is_primary_graph_subject = self._is_primary_graph_subject(graph_subject)
        is_third_party_graph_subject = (not is_session_graph_subject) and self._is_third_party_graph_subject(graph_subject)
        is_isolated_graph_subject = bool(is_session_graph_subject) or is_test_graph_subject or is_third_party_graph_subject
        privacy_meta = {
            "subject_id": str(graph_subject.get("subject_id") or ""),
            "requester_subject_id": str(graph_subject.get("requester_subject_id") or ""),
            "isolated_graph_subject": bool(is_isolated_graph_subject),
            "session_account_subject": bool(is_session_graph_subject),
            "primary_memory_allowed": bool(is_primary_graph_subject and not is_isolated_graph_subject),
            "shared_sqlite_memory_search": bool(is_primary_graph_subject and not is_isolated_graph_subject),
            "shared_conversation_history": bool(is_primary_graph_subject and not is_isolated_graph_subject),
            "codex_account_partition": os.getenv("MINGLI_ACCOUNT_PARTITION", "").strip(),
            "codex_workdir": os.getenv("DESTINY_CODEX_WORKDIR", "").strip(),
        }
        self._raise_if_cancelled(cancel_check)
        if is_session_graph_subject:
            profile = self.get_profile(str(graph_subject.get("subject_id") or "primary"), auto_import=False)
        elif is_test_graph_subject:
            profile = self._test_subject_profile_from_graph(graph_subject)
        elif is_third_party_graph_subject:
            profile = third_profile or self._profile_from_question(question, graph_subject)
        else:
            profile = self.get_profile("primary", auto_import=cancel_check is None)
        missing_birth_fields = self._missing_birth_fields(profile)
        if third_profile and third_profile.get('four_pillars_only'):
            missing_birth_fields = []
        profile_cache_id = "primary" if is_primary_graph_subject and not is_isolated_graph_subject else str(
            profile.get("profile_id") or ""
        )
        allow_chart_cache = not chart_refresh_requested(question)
        self._emit_stage(stage_callback, "chart", cancel_check=cancel_check)
        chart_block = (
            self._generate_bazi_chart(
                profile,
                profile_id=profile_cache_id,
                allow_cache=allow_chart_cache,
                persist_cache=cancel_check is None and not is_third_party_graph_subject,
            )
            if response_mode == "reading" and not missing_birth_fields
            else None
        )
        verification = (
            self.chart_verifier.verify_bazi_chart(chart_block, profile, question=question)
            if response_mode == "reading"
            else None
        )
        self._emit_stage(stage_callback, "dynamic_charts", cancel_check=cancel_check)
        divination_block = (
            self._preflight_divination_snapshot(question, profile)
            if response_mode == "reading" and needs_divination_snapshot(question)
            else None
        )
        if response_mode == 'reading' and not fact_only:
            chart_block = self._with_bazi_reasoning(chart_block, question, (divination_block or {}).get('temporal_scope'))
        self._emit_stage(stage_callback, "retrieval_plan", cancel_check=cancel_check)
        requested_top_k = max(2, int(top_k))
        if response_mode == "reading":
            if response_strength == "deep":
                effective_top_k = max(requested_top_k, 12)
                min_book_hits = 1
                support_shape = {
                    "effective_top_k": effective_top_k,
                    "min_book_hits": min_book_hits,
                    "evidence_multiplier": 2.5,
                    "require_distinct_book_sources": 0,
                    "max_refs": 10,
                }
            else:
                effective_top_k = max(requested_top_k, 8)
                min_book_hits = 1
                support_shape = {
                    "effective_top_k": effective_top_k,
                    "min_book_hits": min_book_hits,
                    "evidence_multiplier": 1.0,
                    "require_distinct_book_sources": 0,
                    "max_refs": 8,
                }
        else:
            support_shape = self._chat_support_shape(question, response_strength)
            effective_top_k = max(int(support_shape["effective_top_k"]), min(max(requested_top_k, 3), 4))
            min_book_hits = int(support_shape["min_book_hits"])

        if is_isolated_graph_subject:
            style_preferences = []
            conversation_history = []
            graphiti_context = self.graphiti.recent_context(
                question,
                limit=6,
                subject_id=self._graphiti_subject_id(graph_subject),
            )
            neo4j_context = self._neo4j_recent_context(graph_subject, limit=6, query=question)
            graphiti_seen = set(graphiti_context)
            graph_context = graphiti_context + [x for x in neo4j_context if x not in graphiti_seen]
            user_context_pack = self.context_builder.empty(profile_id=str(graph_subject.get("subject_id") or "test"))
            if is_session_graph_subject:
                user_context_text = (
                    "本地登录账号隔离：只使用当前账号的日记摘要和同 subject_id 的 Graphiti/Neo4j 图记忆；"
                    "不得注入共享 primary/001 画像、旧会话或其它账号资料。"
                    "若当前账号没有画像、职业背景或长期偏好，只能基于本轮明示信息回答；"
                    "不得用 001 的项目、工作、学习计划或记忆来补空。"
                )
            elif is_test_graph_subject:
                user_context_text = "测试主体隔离：不注入真实用户画像、偏好、历史记忆或 Graphiti 主时间线。"
            else:
                user_context_text = (
                    "第三方主体隔离：本轮对象不是真实用户本人；不得使用真实用户本人的出生资料、长期画像、"
                    "历史记忆或 Graphiti 主时间线替第三方作判断。第三方资料默认只作本轮临时分析，"
                    "除非用户明确允许保存。"
                )
            mode_payload_for_context = route_payload.get("mode", {}) if isinstance(route_payload.get("mode"), dict) else {}
            if str(mode_payload_for_context.get("mode") or "") in EVIDENCE_TRACE_MODES:
                user_context_text = (
                    f"{user_context_text}\n"
                    f"书籍向量库状态：available={vector_health.get('available')}; "
                    f"provider={vector_health.get('provider')}; reason={vector_health.get('reason')}"
                )
            if graph_context:
                user_context_text = (
                    f"{user_context_text}\n\n"
                    f"Neo4j主体记忆上下文（仅限 {graph_subject.get('subject_id')}）:\n"
                    + "\n".join(f"- {x}" for x in graph_context[:8])
                )
        else:
            style_preferences = self._load_style_preferences(limit=6)
            conversation_history = self._load_recent_conversation(limit_turns=6)
            graphiti_context = self.graphiti.recent_context(
                question,
                limit=6,
                subject_id=self._graphiti_subject_id(graph_subject),
            )
            neo4j_context = self._neo4j_recent_context(graph_subject, limit=6, query=question)
            graphiti_seen = set(graphiti_context)
            graph_context = graphiti_context + [x for x in neo4j_context if x not in graphiti_seen]
            user_context_pack = self.context_builder.build(
                profile_id=str(graph_subject.get("subject_id") or "primary") if is_session_graph_subject else "primary",
                query=question,
                graph_context=graph_context,
            )
            user_context_text = user_context_pack.to_prompt_text()
        growth_text, growth_metadata = build_growth_context(
            question, profile, response_mode=response_mode,
            own_profile=bool(is_primary_graph_subject or is_session_graph_subject) and not is_test_graph_subject,
        )
        if growth_text:
            user_context_text = f"{user_context_text}\n\n{growth_text}"
        runtime_directives = []
        if runtime_directive:
            runtime_directives.append(f"运行时主人格指令:\n{runtime_directive}")
        breakthrough_directive = self._breakthrough_directive(normalized_breakthrough_mode)
        if breakthrough_directive:
            runtime_directives.append(f"运行时认知突破指令:\n{breakthrough_directive}")
        if runtime_directives:
            user_context_text = f"{user_context_text}\n\n" + "\n\n".join(runtime_directives)

        if response_mode == "reading" and missing_birth_fields and not has_image:
            subject_name = subject_display_name(graph_subject)
            subject_prefix = subject_boundary_prefix(question, graph_subject)
            reply = (
                f"{subject_prefix}"
                f"排盘事实：我现在不能给{subject_name}做正式排盘，也不会拿真实用户本人的资料来替{subject_name}排。"
                f"目前缺的是：{', '.join(missing_birth_fields)}。\n"
                f"解释：没有{subject_name}自己的完整出生资料时，继续分析会变成硬编或错用别人的盘。\n"
                f"现实校准：如果你只是测试流程，我只能先记录这是{subject_name}的命理请求和边界偏好；如果要正式看盘，请补{subject_name}资料。\n"
                f"建议：直接发{subject_name}的出生年月日时、性别、出生地，以及阳历/农历；资料不确定就标不确定。"
            )
            self._emit_stage(stage_callback, "persist", cancel_check=cancel_check)
            graph_meta = (
                {
                    "route": route_payload,
                    "write": {"ok": True, "skipped": True, "reason": "local_session_missing_birth_info_no_graph_write"},
                    "evidence": {},
                }
                if is_session_graph_subject
                else self._guarded_write(
                    cancel_check,
                    self._safe_graph_write,
                    question=question,
                    reply=reply,
                    response_mode=response_mode,
                    references=[],
                    llm_meta={"used": "missing-info-guard", "provider": "local", "mode": response_mode},
                    contract=self.interpretation_contract.validate(reply, response_mode, question, fact_only=True),
                    route_bundle=graph_route,
                    defer_relationship_mining=defer_relationship_mining,
                )
            )
            return AskResponse(
                question=question,
                used_query=used_query,
                timestamp=datetime.now(timezone.utc).isoformat(),
                ocr=None,
                chart=chart_block,
                references=[],
                reply=reply,
                llm={"used": "missing-info-guard", "provider": "local", "mode": response_mode},
                workflow=["补齐关键信息后再进入正式解盘。"],
                recommendation="先补出生信息，再做正式命理分析。",
                verification=verification,
                contract=self.interpretation_contract.validate(reply, response_mode, question, fact_only=True),
                divination=divination_block,
                graph=graph_meta,
                support={
                    "response_strength": response_strength,
                    "response_mode": response_mode,
                    "force_mode": normalized_force_mode,
                    "breakthrough_mode": normalized_breakthrough_mode,
                },
            )

        pending_ocr_memory: dict[str, str] | None = None
        if image_path:
            ocr_res = self.vision.extract_text(image_path)
            ocr_text = ocr_res.text.strip()
            if ocr_text:
                pending_ocr_memory = {
                    "content": f"排盘OCR识别结果\n文件: {image_path}\n内容:\n{ocr_text}",
                    "kind": "ocr_chart",
                    "source": image_path,
                    "tags": "ocr,chart",
                }
                used_query = f"{used_query}\n排盘OCR:\n{ocr_text[:1400]}"
            ocr_block = {
                "backend": ocr_res.backend,
                "image_path": image_path,
                "text_preview": self._clip(ocr_text, 320),
            }

        if chart_block and chart_block.get("ok"):
            used_query = f"{used_query}\n确定性八字排盘事实:\n{chart_block.get('preview', '')}"
        if divination_block:
            used_query = f"{used_query}\n起局快照事实:\n{format_snapshot_for_prompt(divination_block)}"
        if response_mode == "reading":
            used_query = self._reading_retrieval_query(used_query, chart_block=chart_block)

        if response_mode == "reading" and chart_block and chart_block.get("ok") and fact_only:
            reply = self._local_chart_fact_reply(chart_block, question, verification=verification)
            local_contract = self.interpretation_contract.validate(
                reply,
                response_mode,
                question,
                fact_only=True,
            )
            self._emit_stage(stage_callback, "persist", cancel_check=cancel_check)
            graph_meta = self._guarded_write(
                cancel_check,
                self._safe_graph_write,
                question=question,
                reply=reply,
                response_mode=response_mode,
                references=[],
                llm_meta={"used": "local-chart-facts", "provider": "local", "mode": response_mode},
                contract=local_contract,
                route_bundle=graph_route,
                defer_relationship_mining=defer_relationship_mining,
            )
            response = AskResponse(
                question=question,
                used_query=used_query,
                timestamp=datetime.now(timezone.utc).isoformat(),
                ocr=ocr_block,
                chart=chart_block,
                references=[],
                reply=reply,
                llm={"used": "local-chart-facts", "provider": "local", "mode": response_mode},
                workflow=["确定性排盘已生成；本次只返回事实层，不调用远端 LLM。"],
                recommendation="如需进入正式解读，再指定主题：事业、感情、财运、流年或历史事件校准。",
                verification=verification,
                contract=local_contract,
                divination=divination_block,
                graph=graph_meta,
                support={
                    "response_strength": response_strength,
                    "response_mode": response_mode,
                    "force_mode": normalized_force_mode,
                    "breakthrough_mode": normalized_breakthrough_mode,
                },
            )
            log_event = {
                "event": "ask",
                "mode": response_mode,
                "breakthrough_mode": normalized_breakthrough_mode,
                "question": question,
                "used_query": used_query,
                "top_k": requested_top_k,
                "effective_top_k": 0,
                "min_book_hits": 0,
                "has_image": bool(image_path),
                "chart_ok": True,
                "verification_status": (verification or {}).get("status", ""),
                "llm": response.llm,
                "graph": graph_meta,
                "privacy": privacy_meta,
                "reply_preview": self._clip(reply, 2200),
            }
            if not privacy_meta["primary_memory_allowed"]:
                log_event.update(
                    {
                        "question": "[account-isolated]",
                        "used_query": "[account-isolated]",
                        "reply_preview": "[account-isolated]",
                    }
                )
            self._guarded_write(cancel_check, self.logger.append_event, log_event)
            return response

        self._emit_stage(stage_callback, "book_search", cancel_check=cancel_check)
        refs = self._retrieve_references_for_request(
            self._reading_retrieval_query(contextual_book_query(question, retrieval_context or []),
                                          chart_block=chart_block, divination=divination_block) if formal_reading else used_query,
            effective_top_k=effective_top_k,
            min_book_hits=min_book_hits,
            isolated_account=is_isolated_graph_subject,
            formal_reading=formal_reading,
        )
        self._emit_stage(stage_callback, "memory_search", cancel_check=cancel_check)
        if response_mode == "chat":
            refs = self._shape_chat_references(
                refs,
                question=question,
                response_strength=response_strength,
                max_refs=int(support_shape.get("max_refs") or 4),
            )
        elif response_strength == "deep":
            refs = self._diversify_deep_references(refs, max_refs=int(support_shape.get("max_refs") or 10))

        refs = self.interpretation_contract.assign_book_candidate_ids(refs)
        if formal_reading:
            candidate_check = self.interpretation_contract.validate_book_evidence(
                "",
                response_mode,
                refs,
                question=question,
                fact_only=fact_only,
            )
            if not candidate_check.get("candidate_ids"):
                return self._formal_evidence_failure_response(
                    question=question,
                    used_query=used_query,
                    ocr=ocr_block,
                    chart=chart_block,
                    verification=verification,
                    divination=divination_block,
                    llm={"used": "not-called", "provider": "local", "mode": response_mode},
                    book_evidence=candidate_check,
                    support={
                        "response_strength": response_strength,
                        "response_mode": response_mode,
                        "force_mode": normalized_force_mode,
                        "breakthrough_mode": normalized_breakthrough_mode,
                        "reference_count": len(refs),
                        "book_reference_count": 0,
                    },
                    dynamic_repair=dict((divination_block or {}).get("dynamic_repair") or {}),
                )

        citation_policy = self._citation_policy(
            question=question,
            response_mode=response_mode,
            response_strength=response_strength,
            refs=refs,
            support_shape=support_shape,
        )
        citation_learning = {"recorded": False, "reason": "deferred_until_persist"}
        support_meta = {
            "response_strength": response_strength,
            "response_mode": response_mode,
            "force_mode": normalized_force_mode,
            "breakthrough_mode": normalized_breakthrough_mode,
            "citation_policy": citation_policy,
            "reference_count": len(refs),
            "book_reference_count": citation_policy.get("book_reference_count", 0),
            "book_retrieval": {key: value for key, value in getattr(self, '_last_book_retrieval', {}).items() if key != 'query'} if formal_reading else {},
            "memory_reference_count": citation_policy.get("memory_reference_count", 0),
            "distinct_book_sources": citation_policy.get("distinct_book_sources", 0),
            "min_book_hits": int(min_book_hits),
            "effective_top_k": int(effective_top_k),
            "citation_learning": citation_learning,
            "growth_context": growth_metadata,
            "temporal_scope": (divination_block or {}).get("temporal_scope", {}),
            "divination_coverage": (divination_block or {}).get("coverage", {}),
        }

        if response_mode == "reading":
            recommendation = (
                "先用书籍证据核对四柱、节气边界与时区，再结合历史记忆做事件映射；"
                "对结论使用‘趋势+条件’表达，避免绝对化断语。"
            )
            workflow = [
                "1) 收集出生时间、地点、时区，并核对真太阳时/节气边界。",
                "2) 有完整公历出生时间和性别时，先用 bazi-analysis 生成确定性八字盘。",
                "3) 通过 ChartVerifier 记录本地引擎、规则假设和可选外部校验源。",
                "4) 已确认命盘缓存只作本命基准；涉及目标日期时，调用固定版本 taibu-mcp 生成奇门完整盘、紫微动态运限和西占逐日行运。",
                "5) 若上传排盘图片，再OCR提取干支、十神、宫位和大运流年字段。",
                "6) 对书籍库做混合检索（向量+关键词），至少使用1条本次请求的有效书本 passage。",
                "7) 用长期记忆检索历史案例，做类比与冲突校验。",
                "8) 输出时遵守解释契约：事实、推断、建议、不确定项分开。",
            ]
        else:
            recommendation = "当前为普通对话模式；直接围绕用户问题回答，不主动切换到解盘说明。"
            workflow = []

        prompt_question = question
        subject_instruction = subject_boundary_instruction(question, graph_subject)
        if subject_instruction:
            prompt_question = f"{prompt_question}\n\n{subject_instruction}"
        if chart_block and chart_block.get("ok") and not formal_reading:
            prompt_question = f"{prompt_question}\n\n确定性八字排盘事实:\n{chart_block.get('preview', '')}"
        if verification:
            prompt_question = (
                f"{prompt_question}\n\n排盘校验信息:\n"
                f"{self.chart_verifier.format_for_prompt(verification)}"
            )
        if divination_block:
            prompt_question = (
                f"{prompt_question}\n\n起局快照事实:\n"
                f"{snapshot_context_text(divination_block)}"
            )
        if isinstance(chart_block, dict) and chart_block.get('reasoning'):
            prompt_question += ('\n\n八字推演上下文:\n' + json.dumps({
                'analysis': chart_block['reasoning'], 'guidance': chart_block['reasoning_guidance'],
                'evidence_note': '计算模块未执行书证校验不等于本轮没有书证；以本轮references和正式引用校验为准。'
            }, ensure_ascii=False))

        self._emit_stage(stage_callback, "model", cancel_check=cancel_check)
        generation_result = self._generate_with_dynamic_repair(
            user_question=question,
            profile=profile,
            divination_block=divination_block,
            formal_reading=formal_reading,
            generation_kwargs={
                "question": prompt_question,
                "references": refs,
                "ocr_preview": (ocr_block or {}).get("text_preview", ""),
                "response_mode": response_mode,
                "style_preferences": style_preferences,
                "conversation_history": conversation_history,
                "user_context": user_context_text,
                "model_override": llm_model_override,
                "citation_policy": citation_policy,
                "cancel_check": cancel_check,
                "session_questions": list(retrieval_context or []),
                "chart_facts": chart_fact_text(chart_block, divination_block) if formal_reading else None,
            },
            references=refs,
            response_mode=response_mode,
            fact_only=fact_only,
            natal_chart=chart_block,
            stage_callback=stage_callback,
        )
        reply = str(generation_result.get("reply") or "")
        meaning_report = extract_meaning_report(reply)
        llm_meta = dict(generation_result.get("llm") or {})
        divination_block = generation_result.get("divination")
        dynamic_repair_meta = dict(generation_result.get("dynamic_repair") or {})
        book_evidence = dict(generation_result.get("book_evidence") or {})
        if book_evidence.get('repair'):
            support_meta['evidence_repair'] = dict(book_evidence['repair'])
        support_meta["temporal_scope"] = (divination_block or {}).get("temporal_scope", {})
        support_meta["divination_coverage"] = (divination_block or {}).get("coverage", {})
        if dynamic_repair_meta:
            support_meta["dynamic_repair"] = dynamic_repair_meta
        if formal_reading:
            reply, timing_guard = enforce_timing_boundary(
                self.interpretation_contract.strip_evidence_usage(reply), divination_block, book_evidence,
            )
            support_meta['timing_guard'] = timing_guard
        if formal_reading and not book_evidence.get("passed"):
            return self._formal_evidence_failure_response(
                question=question,
                used_query=used_query,
                ocr=ocr_block,
                chart=chart_block,
                verification=verification,
                divination=divination_block,
                llm=llm_meta,
                book_evidence=book_evidence,
                support=support_meta,
                dynamic_repair=dynamic_repair_meta,
            )
        if book_evidence.get("passed") and book_evidence.get("required"):
            reply = self.interpretation_contract.render_backend_attributions(
                self.interpretation_contract.strip_evidence_usage(reply),
                book_evidence,
            )
        else:
            reply = self.interpretation_contract.strip_evidence_usage(reply)
        reply = self._finalize_dynamic_repair_reply(reply, dynamic_repair_meta)
        self._emit_stage(stage_callback, "postprocess", cancel_check=cancel_check)
        reply, meaning_assessment = finalize_meaning_support(question, reply, meaning_report, retrieval_context or [])
        contract = self.interpretation_contract.validate(reply, response_mode, question)
        support_meta['meaning_support'] = meaning_assessment
        quality_eval = self.quality_evaluator.evaluate(
            question=question,
            reply=reply,
            user_context_text=user_context_text,
            references=refs,
            response_mode=response_mode,
            meaning_support=meaning_assessment,
        )
        self._emit_stage(stage_callback, "persist", cancel_check=cancel_check)
        if pending_ocr_memory is not None:
            self._guarded_write(
                cancel_check,
                self.retriever.remember,
                content=pending_ocr_memory["content"],
                kind=pending_ocr_memory["kind"],
                source=pending_ocr_memory["source"],
                tags=pending_ocr_memory["tags"],
                reindex=False,
            )
        if not is_isolated_graph_subject:
            self._guarded_write(cancel_check, self._remember_style_preference, question)
        citation_learning = self._guarded_write(
            cancel_check,
            self._record_citation_feedback,
            question=question,
            response_strength=response_strength,
            citation_policy=citation_policy,
        )
        support_meta["citation_learning"] = citation_learning
        self._guarded_write(
            cancel_check,
            self.quality_evaluator.log,
            question=question if privacy_meta["primary_memory_allowed"] else "[account-isolated]",
            reply=reply if privacy_meta["primary_memory_allowed"] else "[account-isolated]",
            result=quality_eval,
            metadata={
                "response_mode": response_mode,
                "breakthrough_mode": normalized_breakthrough_mode,
                "llm": llm_meta,
                "privacy": privacy_meta,
            },
        )
        quality_learning = self._guarded_write(
            cancel_check,
            self._record_quality_eval_failure,
            result=quality_eval,
            response_mode=response_mode,
            llm_meta=llm_meta,
        )
        judgment_boundary = self.interpretation_contract.build_judgment_boundary(
            response_mode=response_mode,
            book_evidence=book_evidence,
            verification=verification,
            safety_codes=self._safety_boundary_codes(question),
            timing_guard=support_meta.get('timing_guard'),
        )

        response = AskResponse(
            question=question,
            used_query=used_query,
            timestamp=datetime.now(timezone.utc).isoformat(),
            ocr=ocr_block,
            chart=chart_block,
            references=refs,
            reply=reply,
            llm=llm_meta,
            workflow=workflow,
            recommendation=recommendation,
            verification=verification,
            contract={
                **(contract or {}),
                "book_evidence": book_evidence,
                "judgment_boundary": judgment_boundary,
                "personalization_eval": quality_eval.to_dict(),
                "quality_learning": quality_learning,
                "privacy": privacy_meta,
            },
            divination=divination_block,
            support=support_meta,
            book_evidence=book_evidence,
            judgment_boundary=judgment_boundary,
        )

        raw_user_memory_id = None
        raw_assistant_memory_id = None
        assistant_kind = "session_assistant_reply"
        assistant_tags = "session,assistant,reply"
        if str(llm_meta.get("used", "")).strip().lower() == "fallback":
            assistant_kind = "session_assistant_fallback"
            assistant_tags = "session,assistant,fallback"
        if privacy_meta["primary_memory_allowed"]:
            raw_user_memory_id = self._guarded_write(
                cancel_check,
                self.retriever.remember,
                content=f"用户问题: {question}",
                kind="session_user",
                source="ask",
                tags="session",
                reindex=False,
            )
            raw_assistant_memory_id = self._guarded_write(
                cancel_check,
                self.retriever.remember,
                content=f"助手回复: {self._clip(reply, 1800)}",
                kind=assistant_kind,
                source="ask",
                tags=assistant_tags,
                reindex=False,
            )
        graph_meta = self._guarded_write(
            cancel_check,
            self._safe_graph_write,
            question=question,
            reply=reply,
            response_mode=response_mode,
            references=refs,
            llm_meta=llm_meta,
            contract=contract,
            route_bundle=graph_route,
            raw_user_memory_id=raw_user_memory_id,
            raw_assistant_memory_id=raw_assistant_memory_id,
            defer_relationship_mining=defer_relationship_mining,
        )
        response.graph = graph_meta
        if is_isolated_graph_subject:
            extraction_meta = {
                "skipped": True,
                "reason": "test_subject_no_primary_memory"
                if is_test_graph_subject
                else "third_party_no_primary_memory_without_consent",
            }
        else:
            extraction_meta = self._guarded_write(
                cancel_check,
                self._remember_extracted_conversation,
                question=question,
                reply=reply,
                response_mode=response_mode,
                raw_user_memory_id=raw_user_memory_id,
                raw_assistant_memory_id=raw_assistant_memory_id,
            )
        if extraction_meta.get("extracted_count"):
            self._guarded_write(cancel_check, self.retriever.rebuild_memory_vectors)
        graphiti_meta = self._guarded_write(
            cancel_check,
            self.graphiti.log_event,
            event_type="ask",
            question=question if privacy_meta["primary_memory_allowed"] else "[account-isolated]",
            reply=reply if privacy_meta["primary_memory_allowed"] else "[account-isolated]",
            subject_id=self._graphiti_subject_id(graph_subject),
            extracted_memory_ids=extraction_meta.get("extracted_memory_ids", []),
            user_context=user_context_pack.to_dict() if privacy_meta["primary_memory_allowed"] else {"profile_id": user_context_pack.profile_id},
            metadata={
                "response_mode": response_mode,
                "breakthrough_mode": normalized_breakthrough_mode,
                "llm": llm_meta,
                "quality_eval": quality_eval.to_dict(),
                "graph": graph_meta,
                "privacy": privacy_meta,
                "isolated_graph_subject": is_isolated_graph_subject,
            },
        )
        trace_meta = self._guarded_write(
            cancel_check,
            self.tracer.trace_ask,
            question=question if privacy_meta["primary_memory_allowed"] else "[account-isolated]",
            response_mode=response_mode,
            references=refs if privacy_meta["primary_memory_allowed"] else [],
            user_context=user_context_pack.to_dict() if privacy_meta["primary_memory_allowed"] else {"profile_id": user_context_pack.profile_id},
            llm_meta=llm_meta,
            quality_eval=quality_eval.to_dict(),
            extraction_meta=extraction_meta,
            graphiti_meta=graphiti_meta,
            reply=reply if privacy_meta["primary_memory_allowed"] else "[account-isolated]",
            metadata={
                "contract": contract,
                "graph": graph_meta,
                "privacy": privacy_meta,
                "breakthrough_mode": normalized_breakthrough_mode,
            },
        )

        log_event = {
            "event": "ask",
            "mode": response_mode,
            "breakthrough_mode": normalized_breakthrough_mode,
            "response_strength": response_strength,
            "question": question,
            "used_query": used_query,
            "top_k": requested_top_k,
            "effective_top_k": effective_top_k,
            "min_book_hits": min_book_hits,
            "citation_policy": citation_policy,
            "support": support_meta,
            "has_image": bool(image_path),
            "ocr_backend": (ocr_block or {}).get("backend", ""),
            "ocr_preview": (ocr_block or {}).get("text_preview", ""),
            "chart_ok": bool(chart_block and chart_block.get("ok")),
            "chart_error": (chart_block or {}).get("error", ""),
            "verification_status": (verification or {}).get("status", ""),
            "divination_ok": bool(divination_block and divination_block.get("ok")),
            "divination_tools": (divination_block or {}).get("tools_requested", []),
            "contract_passed": (contract or {}).get("passed", True),
            "contract_missing": (contract or {}).get("missing_sections", []),
            "style_preferences": style_preferences,
            "conversation_history_size": len(conversation_history),
            "user_context": user_context_pack.to_dict(),
            "raw_user_memory_id": raw_user_memory_id,
            "raw_assistant_memory_id": raw_assistant_memory_id,
            "extracted_memory": extraction_meta,
            "graph_v1": graph_meta,
            "graphiti": graphiti_meta,
            "quality_eval": quality_eval.to_dict(),
            "trace": trace_meta,
            "reference_titles": [r["title"] for r in refs[:8]],
            "privacy": privacy_meta,
            "llm": {
                "provider": llm_meta.get("provider", ""),
                "used": llm_meta.get("used", ""),
                "model": llm_meta.get("model", ""),
                "error": llm_meta.get("error", ""),
            },
            "reply_preview": self._clip(reply, 2200),
        }
        if not privacy_meta["primary_memory_allowed"]:
            log_event.update(
                {
                    "question": "[account-isolated]",
                    "used_query": "[account-isolated]",
                    "ocr_preview": "",
                    "style_preferences": [],
                    "conversation_history_size": 0,
                    "user_context": {"profile_id": user_context_pack.profile_id},
                    "reference_titles": [],
                    "reply_preview": "[account-isolated]",
                }
            )
        self._guarded_write(cancel_check, self.logger.append_event, log_event)

        return response

    def _record_quality_eval_failure(
        self,
        *,
        result,
        response_mode: str,
        llm_meta: dict,
    ) -> dict:
        if getattr(result, "passed", True):
            return {"recorded": False, "reason": "quality_eval_passed"}
        if any(str(name).startswith('meaning_') and not ok for name, ok in getattr(result, 'checks', {}).items()):
            # A response-quality miss is not a durable trait of this user, nor
            # a reason to store inferred life goals in the long-term profile.
            return {"recorded": False, "reason": "meaning_support_request_local_review"}
        failed_checks = sorted(
            str(name)
            for name, ok in getattr(result, "checks", {}).items()
            if not ok
        )
        suggestions = [
            str(item)
            for item in getattr(result, "suggestions", [])[:5]
            if str(item or "").strip()
        ]
        failed_label = ".".join(failed_checks[:4]) or "unknown"
        priority = "high" if (
            getattr(result, "score", 1.0) < 0.45
            or ("mode_contract" in failed_checks and response_mode == "reading")
        ) else "medium"
        pattern_key = ".".join(
            [
                "quality_eval",
                learning_engine.slug(response_mode),
                learning_engine.slug(failed_label),
            ]
        )
        lesson = "；".join(suggestions) or "质量门失败时，下一轮应补齐个性化、证据、行动项或模式契约。"
        ts = learning_engine.now_iso()
        record = {
            "schema": learning_engine.SCHEMA,
            "action": "add",
            "id": learning_engine.make_id(pattern_key, ts),
            "created_at": ts,
            "updated_at": ts,
            "event_type": "eval_failure",
            "area": "eval",
            "pattern_key": pattern_key,
            "summary": learning_engine.redact_text(
                f"质量门失败: mode={response_mode}; score={getattr(result, 'score', 0)}/"
                f"{getattr(result, 'threshold', 0)}; failed={failed_label}"
            ),
            "lesson": learning_engine.redact_text(lesson),
            "priority": priority,
            "status": learning_engine.STATUS_PENDING,
            "recurrence_count": 1,
            "sources": [
                {
                    "kind": "quality_eval",
                    "path": "orchestrator.ask",
                    "ts": ts,
                    "session_id": "",
                }
            ],
            "tags": learning_engine.clean_tags(
                ["auto", "quality_eval", response_mode, str(llm_meta.get("used", "")), *failed_checks[:6]]
            ),
        }
        try:
            learning_engine.append_record(self.settings.memory_dir, record)
            records, entries = learning_engine.load(self.settings.memory_dir)
            learning_engine.write_standard_outputs(self.settings.memory_dir, records, entries)
            return {
                "recorded": True,
                "id": record["id"],
                "status": record["status"],
                "pattern_key": record["pattern_key"],
                "target": str(learning_engine.learning_paths(self.settings.memory_dir)["events"]),
            }
        except Exception as exc:
            try:
                self.logger.append_event(
                    {
                        "event": "learning_event_error",
                        "source": "quality_eval",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
            except Exception:
                pass
            return {"recorded": False, "reason": "learning_event_error", "error": type(exc).__name__}

    def stats(self) -> dict:
        memory_stats = self.memory_db.stats()
        book_stats = self.book_db.stats()
        return {
            "memory_db_path": str(self.settings.memory_db_path),
            "book_db_path": str(self.settings.book_db_path),
            "legacy_db_path": str(self.settings.legacy_db_path),
            "personal_memory": {
                "memories": memory_stats.get("memories", 0),
                "memory_vectors": memory_stats.get("memory_vectors", 0),
                "memory_vector_coverage": memory_stats.get("memory_vector_coverage", {}),
                "profiles": memory_stats.get("profiles", 0),
                "case_reviews": memory_stats.get("case_reviews", 0),
            },
            "book_knowledge": {
                "book_files_indexed": book_stats.get("book_files_indexed", 0),
                "book_chunks": book_stats.get("book_chunks", 0),
                "source_documents": book_stats.get("source_documents", 0),
                "indexed_documents": book_stats.get("indexed_documents", 0),
            },
            "raw": {
                "memory": memory_stats,
                "books": book_stats,
            },
            "personalization": self.personalization_health(),
        }

    def run_evaluation_set(self) -> dict:
        return run_evaluation_set(self)

    def export_snapshot(self, output_path: Path) -> None:
        data = {
            "settings": {
                "base_dir": str(self.settings.base_dir),
                "books_dir": str(self.settings.books_dir),
                "memory_dir": str(self.settings.memory_dir),
                "db_path": str(self.settings.db_path),
                "memory_db_path": str(self.settings.memory_db_path),
                "book_db_path": str(self.settings.book_db_path),
                "legacy_db_path": str(self.settings.legacy_db_path),
            },
            "stats": self.stats(),
            "profile": self.get_profile("primary"),
            "user_context_pack": self.context_builder.build(profile_id="primary").to_dict(),
            "personalization": self.personalization_health(),
            "external_capabilities": self.external_capabilities(),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        output_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def to_dict(response: AskResponse) -> dict:
        return asdict(response)
