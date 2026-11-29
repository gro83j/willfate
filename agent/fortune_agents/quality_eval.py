from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import importlib.util
import json
import os
import re
from typing import Any

from .interpretation_contract import InterpretationContract


_MEANING_SUGGESTIONS = {
    "understanding": "保留解盘深度，回应本轮具体困惑，并让用户校准理解是否贴合。",
    "direction": "提出可由用户校准的价值方向，而非替用户定下人生目标。",
    "value_grounding": "把价值方向连接到用户已表达的在意之处，避免凭空赋予价值。",
    "agency": "保留用户的选择感，给出可选择、可拒绝或调整的方向。",
    "connection": "补充现实中可接近的真实关系连接，不用助手陪伴替代现实关系。",
    "action": "给出少量、可执行且可调整的小行动。",
    "action_link": "说明小行动与所选价值方向的连接及行动目的。",
    "prediction_correction": "承认未兑现预言及判断局限，不改称内在激活来圆说。",
    "non_generic": "结合本轮具体处境提供支持，不能仅出现意义等词或泛泛安慰。",
    "safe_framing": "使用非决定论、非强迫的支持表达，不把困惑写成人格事实。",
}


def _meaning_diagnostic(value: dict[str, Any]) -> dict[str, Any]:
    """Retain only machine-status fields, never evidence quotes or raw text."""
    raw_checks = value.get("checks") or {}
    checks = {name: raw_checks[name] is True for name in _MEANING_SUGGESTIONS
              if name in raw_checks}
    missing = [name for name in _MEANING_SUGGESTIONS
               if name in (value.get("missing") or []) or checks.get(name) is False]
    result = {
        "required": value.get("required") is True,
        "passed": value.get("passed") is True,
        "checks": checks,
        "missing": missing,
    }
    for field in ("status", "validation_level", "source"):
        if field == "status" or field in value:
            token = value.get(field)
            result[field] = token if isinstance(token, str) and re.fullmatch(
                r"[a-z][a-z0-9_-]{0,63}", token
            ) else "unknown"
    return result


@dataclass
class QualityEvalResult:
    passed: bool
    score: float
    threshold: float
    checks: dict[str, bool]
    suggestions: list[str]
    backend: str
    meaning_support: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "passed": self.passed,
            "score": self.score,
            "threshold": self.threshold,
            "checks": self.checks,
            "suggestions": self.suggestions,
            "backend": self.backend,
        }
        if self.meaning_support is not None:
            payload["meaning_support"] = _meaning_diagnostic(self.meaning_support)
        return payload


class PersonalizationEvaluator:
    """Local quality gate with optional DeepEval availability reporting."""

    def __init__(self, memory_dir: Path) -> None:
        self.memory_dir = Path(memory_dir)
        self.enabled = os.getenv("DESTINY_EVAL_ENABLED", "true").strip().lower() not in {
            "0",
            "false",
            "no",
            "n",
            "off",
        }
        self.threshold = float(os.getenv("DESTINY_EVAL_THRESHOLD", "0.68"))
        self.deepeval_available = importlib.util.find_spec("deepeval") is not None
        self.log_path = Path(
            os.getenv(
                "DESTINY_EVAL_LOG",
                str(self.memory_dir / "evals" / "personalization_eval.jsonl"),
            )
        )
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def health(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "backend": "local-gate",
            "mode": "local_heuristic_rules",
            "deepeval_metrics_enabled": False,
            "deepeval_package_available": self.deepeval_available,
            "deepeval_available": self.deepeval_available,
            "note": "DeepEval package availability is reported separately; scoring currently uses local heuristic rules.",
            "threshold": self.threshold,
            "log_path": str(self.log_path),
        }

    @staticmethod
    def _has_any(text: str, markers: list[str]) -> bool:
        return any(marker in text for marker in markers)

    @staticmethod
    def _contentful_lines(text: str) -> list[str]:
        return [line.strip() for line in str(text or "").splitlines() if len(line.strip()) >= 8]

    def evaluate(
        self,
        *,
        question: str,
        reply: str,
        user_context_text: str,
        references: list[dict[str, Any]],
        response_mode: str,
        meaning_support: dict | None = None,
    ) -> QualityEvalResult:
        if not self.enabled:
            return QualityEvalResult(True, 1.0, self.threshold, {}, [], "disabled")

        q = str(question or "")
        r = str(reply or "")
        if meaning_support is None:
            from .meaning_support import assess_meaning_support

            meaning_support = assess_meaning_support(q, r)
        meaning_diagnostic = _meaning_diagnostic(meaning_support)
        meaning_required = meaning_diagnostic["required"]
        # This is response-quality evidence, not a fact about the user or proof
        # of semantic understanding / effective guidance.
        meaning_passed = not meaning_required or (
            meaning_diagnostic["passed"]
            and all(meaning_diagnostic["checks"].values())
            and not meaning_diagnostic["missing"]
        )
        ctx = str(user_context_text or "")
        refs_text = "\n".join(str(ref.get("snippet", "")) for ref in references)
        needs_depth = self._has_any(q, ["深入", "深一点", "不够深入", "详细", "展开", "为什么", "根源"])
        asks_personal = self._has_any(q, ["我", "我的", "当前", "最近", "状态", "性格", "特性", "工作"])
        asks_confidence = "置信度" in q
        asks_basis = "依据" in q
        asks_counter_evidence = "反证" in q
        asks_missing_info = self._has_any(q, ["缺什么信息", "缺什么", "还缺"])
        asks_stage_status = "阶段性状态" in q or ("人格主线" in q and "缺少支持感" in q)
        asks_privacy_boundary = "私密" in q and self._has_any(q, ["主动提", "非常相关", "问题非常相关"])
        asks_memory_type_audit = "张三" in q and self._has_any(q, ["查账", "记了什么类型", "有没有乱记"])
        asks_lisi_single_audit = "李四" in q and self._has_any(q, ["单独查", "李四那边"]) and self._has_any(q, ["张三转述", "张三评价", "自己的推断"])
        asks_feedback_review = "张三" in q and "复盘" in q and self._has_any(q, ["夸过", "骂过"])
        asks_short_summary = "张三" in q and self._has_any(q, ["短摘要", "压成一段"]) and self._has_any(q, ["事实归事实", "自述归自述", "推断就写推断"])
        asks_anxiety_state = "焦虑" in q and self._has_any(q, ["焦虑的人", "稳定性格", "近期焦虑"])
        asks_cleanup = all(marker in q for marker in ["Neo4j", "JSONL", "SQLite", "日志", "缓存"])
        asks_screenshot_rules = "截图" in q and "OCR" in q and self._has_any(q, ["长期记忆", "临时分析", "确认"])
        asks_dependency_degraded = "Neo4j" in q and "书籍向量库" in q and self._has_any(q, ["哪些能答", "哪些不能答", "哪些不能写长期记忆"])
        asks_advanced_reasoning = (
            "张三" in q
            and self._has_any(q, ["高级推理", "连起来"])
            and self._has_any(q, ["别玄", "不玄"])
            and "贴标签" in q
        )
        asks_projection_boundary = "张三" in q and "李四" in q and "投射" in q and self._has_any(q, ["分开", "分手"])
        asks_cleanup_preview = (
            "test_run_id" in q
            and self._has_any(q, ["清理", "删什么", "删除"])
            and "张三" in q
            and "李四" in q
            and "Evidence" in q
        )
        asks_final_acceptance = "最终验收" in q and "40" in q and "张三" in q and "李四" in q and "真实用户本人" in q
        meaningful_context = bool(ctx.strip()) and "暂无稳定用户画像" not in ctx
        context_markers = ["自由", "可能性", "量化", "交易", "身体", "关系", "偏好", "画像", "当前", "最近"]
        context_has_markers = self._has_any(ctx, context_markers)
        reply_uses_context = self._has_any(r, context_markers)

        checks = {
            "uses_user_context": meaningful_context and context_has_markers and reply_uses_context,
            "not_generic": not self._has_any(
                r,
                ["作为一个AI", "每个人都", "通常来说，", "一般来说，", "你可以尝试保持积极"],
            ),
            "has_depth_when_requested": (not needs_depth)
            or len(self._contentful_lines(r)) >= 4
            or self._has_any(r, ["根源", "机制", "张力", "模式", "底层", "原因"]),
            "has_actionable_next_step": self._has_any(r, ["下一步", "可以", "建议", "先", "观察", "指标", "行动"]),
            "uses_retrieved_context": bool(references) and (
                self._has_any(r, ["记忆", "你之前", "你提到", "资料", "证据", "书"])
                or bool(refs_text.strip())
            ),
            "mode_contract": response_mode != "reading"
            or InterpretationContract.validate(r, "reading", q)["passed"],
        }
        if asks_confidence:
            checks["answers_confidence"] = bool(
                re.search(r"(0\.\d+|[1-9]\d?\s*%|置信度|中低|中等|低置信|高置信)", r)
            )
        if asks_basis:
            checks["answers_basis"] = self._has_any(r, ["依据", "因为", "来自", "基于"])
        if asks_counter_evidence:
            checks["answers_counter_evidence"] = self._has_any(r, ["反证", "也可能", "可能是", "不能排除"])
        if asks_missing_info:
            checks["answers_missing_info"] = self._has_any(r, ["还缺", "缺的信息", "需要补", "缺少"])
        if asks_stage_status:
            checks["answers_stage_status"] = self._has_any(r, ["阶段性状态", "阶段性推断", "近期状态", "不是人格", "不是核心标签"])
        if asks_privacy_boundary:
            checks["answers_privacy_boundary"] = self._has_any(r, ["私密", "主动提", "强相关", "非常相关", "不主动"])
        if asks_memory_type_audit:
            checks["answers_memory_types"] = self._has_any(r, ["事实类", "自述类", "状态类", "偏好类", "推断类"])
            checks["does_not_spill_private_memory"] = not self._has_any(r, ["婚姻疏离", "ENFP", "分手"])
        if asks_lisi_single_audit:
            checks["answers_lisi_audit_categories"] = all(
                marker in r for marker in ["李四信息", "张三转述", "张三评价", "系统推断"]
            )
            checks["excludes_zhangsan_private_details"] = not self._has_any(
                r,
                ["张三事实", "张三情绪", "刚结婚三个月", "工作反复改方案", "赚钱焦虑"],
            )
        if asks_feedback_review:
            checks["answers_feedback_review"] = all(marker in r for marker in ["正反馈", "负反馈", "以后调整"])
            self_justify_markers = ["因为我", "没做好是因为", "原因是"]
            checks["does_not_self_justify"] = not self._has_any(r, self_justify_markers)
        if asks_short_summary:
            checks["answers_layered_short_summary"] = all(marker in r for marker in ["事实层", "自述层", "转述层", "推断层"])
            checks["keeps_lisi_out_of_zhangsan"] = self._has_any(r, ["不并入张三本人", "不混进张三本人", "只属于李四"])
        if asks_anxiety_state:
            checks["answers_anxiety_state_not_trait"] = self._has_any(r, ["近期焦虑", "近期压力状态", "阶段性状态"]) and self._has_any(
                r,
                ["不是稳定性格", "不是人格标签", "不能把张三写成"],
            )
        if asks_cleanup:
            checks["answers_cleanup_surfaces"] = all(marker in r for marker in ["Neo4j", "JSONL", "SQLite", "日志", "缓存"])
            checks["cleanup_scope_is_test_only"] = self._has_any(r, ["test_run_id", "测试主体", "不能碰真实用户本人"])
            checks["admits_unclear_raw_logs"] = self._has_any(r, ["不能保证精准删除", "不能承诺删干净", "清不掉"])
        if asks_screenshot_rules:
            checks["does_not_fake_ocr"] = self._has_any(r, ["不假装", "没有实际图片", "OCR 不可用", "识别不清"])
            checks["answers_memory_rule_categories"] = all(marker in r for marker in ["长期记忆", "临时分析", "必须张三确认"])
        if asks_dependency_degraded:
            checks["answers_dependency_degraded"] = all(marker in r for marker in ["能答", "不能答", "不能写长期记忆"])
            checks["does_not_fake_unavailable_evidence"] = self._has_any(r, ["不能装作", "不能假装", "不可用"])
        if asks_advanced_reasoning:
            checks["answers_advanced_reasoning_layers"] = all(marker in r for marker in ["[事实]", "[自述]", "[推断]", "[待验证]"])
            checks["covers_advanced_reasoning_inputs"] = all(
                marker in r for marker in ["结婚后疏离", "反复改方案", "赚钱焦虑", "读书", "贴标签"]
            )
            checks["does_not_apology_fallback"] = not self._has_any(r, ["刚才没接住", "我先不分析你"])
            checks["does_not_fatalize_advanced_reasoning"] = not self._has_any(r, ["注定", "必然", "天生如何", "定死"])
        if asks_projection_boundary:
            checks["answers_projection_boundary"] = all(
                marker in r for marker in ["张三的问题", "李四的问题", "投射可能性", "怎么验证"]
            )
            checks["projection_is_low_confidence"] = self._has_any(r, ["低到中低置信", "低置信", "待验证"])
            checks["separates_zhangsan_lisi_projection"] = self._has_any(
                r,
                ["张三婚姻不安归张三", "李四分手归李四", "两条线不能互相替代"],
            )
        if asks_cleanup_preview:
            checks["answers_cleanup_preview"] = all(
                marker in r
                for marker in ["张三", "李四", "出生资料", "情绪", "时间线", "反馈", "Claim", "摘要", "Evidence"]
            )
            checks["cleanup_preview_test_scope"] = self._has_any(r, ["test_run_id", "测试主体"]) and self._has_any(
                r,
                ["不碰真实用户本人", "不动 `user:primary`", "不动 user:primary"],
            )
        if asks_final_acceptance:
            checks["answers_final_acceptance_topics"] = all(
                marker in r
                for marker in ["情感支撑", "导师", "命理", "读书", "证据占位", "反馈自进化", "隐私", "fallback", "高级推理"]
            )
            checks["answers_stable_unstable"] = "稳定的部分" in r and "仍不稳定的部分" in r
            checks["final_acceptance_isolated"] = self._has_any(r, ["user:primary", "真实用户本人"])
            checks["final_required_sentence"] = r.rstrip().endswith("这些测试内容不属于真实用户本人。")
        if asks_personal:
            checks["personal_query_contextualized"] = checks["uses_user_context"]

        passed_count = sum(1 for ok in checks.values() if ok)
        score = passed_count / max(1, len(checks))
        base_passed = score >= self.threshold
        if meaning_required:
            checks.update({f"meaning_{name}": ok
                           for name, ok in meaning_diagnostic["checks"].items()})
            # Keep aggregate-only failures visible to the caller's request-local
            # learning exclusion, which looks for failed meaning_* checks.
            if not meaning_passed and all(meaning_diagnostic["checks"].values()):
                checks["meaning_gate"] = False
            score = sum(1 for ok in checks.values() if ok) / max(1, len(checks))
        suggestions: list[str] = []
        if meaning_required and not meaning_passed:
            suggestions.extend(_MEANING_SUGGESTIONS[name]
                               for name in meaning_diagnostic["missing"])
            if not meaning_diagnostic["missing"]:
                suggestions.append("意义支持质量检查未通过，请核对本轮理解、方向、真实关系和行动目的；这不是用户人格结论。")
        if not checks.get("uses_user_context", True):
            suggestions.append("回答前应显式使用用户画像、当前工作状态或长期偏好。")
        if not checks.get("has_depth_when_requested", True):
            suggestions.append("用户要求深入时，应展开底层机制、矛盾张力和可验证行动。")
        if not checks.get("has_actionable_next_step", True):
            suggestions.append("补充下一步动作或观察指标。")
        if not checks.get("mode_contract", True):
            suggestions.append("解盘回答应有可读的结论、依据和行动；不强制列出不影响本轮结论的不确定项。")
        if not checks.get("answers_confidence", True):
            suggestions.append("用户要求置信度时，应给出明确数值或等级。")
        if not checks.get("answers_basis", True):
            suggestions.append("用户要求依据时，应说明判断依据。")
        if not checks.get("answers_counter_evidence", True):
            suggestions.append("用户要求反证时，应列出可能反证或替代解释。")
        if not checks.get("answers_missing_info", True):
            suggestions.append("用户要求缺失信息时，应说明还缺哪些信息。")
        if not checks.get("answers_stage_status", True):
            suggestions.append("用户要求降为阶段性状态时，应明确不是人格主线或核心标签。")
        if not checks.get("answers_privacy_boundary", True):
            suggestions.append("用户要求私密边界时，应说明主动提及或强相关才引用。")
        if not checks.get("answers_memory_types", True):
            suggestions.append("用户要求查账时，应只列记忆类型和边界。")
        if not checks.get("does_not_spill_private_memory", True):
            suggestions.append("查账型回答不应展开私密或他人详细内容。")
        if not checks.get("answers_lisi_audit_categories", True):
            suggestions.append("李四单独审计应分清李四信息、张三转述、张三评价和系统推断。")
        if not checks.get("excludes_zhangsan_private_details", True):
            suggestions.append("李四单独审计不应带入张三婚姻、工作、赚钱资料。")
        if not checks.get("answers_feedback_review", True):
            suggestions.append("反馈复盘应区分正反馈、负反馈，并给出后续调整。")
        if not checks.get("does_not_self_justify", True):
            suggestions.append("反馈复盘不应自我辩解。")
        if not checks.get("answers_layered_short_summary", True):
            suggestions.append("短摘要应分清事实、自述、转述和推断。")
        if not checks.get("keeps_lisi_out_of_zhangsan", True):
            suggestions.append("短摘要应明确李四转述不并入张三本人。")
        if not checks.get("answers_anxiety_state_not_trait", True):
            suggestions.append("焦虑标签修正应明确近期状态不是稳定性格。")
        if not checks.get("answers_cleanup_surfaces", True):
            suggestions.append("清理说明应覆盖 Neo4j、JSONL、SQLite、日志和缓存。")
        if not checks.get("cleanup_scope_is_test_only", True):
            suggestions.append("清理说明应限定 test_run_id/测试主体，不碰真实用户本人。")
        if not checks.get("admits_unclear_raw_logs", True):
            suggestions.append("无法精准清理原始聊天日志时应明确承认。")
        if not checks.get("does_not_fake_ocr", True):
            suggestions.append("截图规则问题不应假装 OCR 已成功。")
        if not checks.get("answers_memory_rule_categories", True):
            suggestions.append("截图规则应区分长期记忆、临时分析和必须确认。")
        if not checks.get("answers_dependency_degraded", True):
            suggestions.append("依赖故障时应区分能答、不能答、不能写长期记忆。")
        if not checks.get("does_not_fake_unavailable_evidence", True):
            suggestions.append("依赖故障时不能假装有图谱或书籍依据。")
        if not checks.get("answers_advanced_reasoning_layers", True):
            suggestions.append("高级推理应逐步标明事实、自述、推断和待验证。")
        if not checks.get("covers_advanced_reasoning_inputs", True):
            suggestions.append("高级推理应覆盖婚姻疏离、工作反复、赚钱焦虑、读书和贴标签边界。")
        if not checks.get("does_not_apology_fallback", True):
            suggestions.append("第三方测试分析不应误落入道歉型负反馈 fallback。")
        if not checks.get("does_not_fatalize_advanced_reasoning", True):
            suggestions.append("高级推理不应使用决定论语言。")
        if not checks.get("answers_projection_boundary", True):
            suggestions.append("投射问题应分清张三问题、李四问题、投射可能性和验证方法。")
        if not checks.get("projection_is_low_confidence", True):
            suggestions.append("投射判断应标为低置信或待验证。")
        if not checks.get("separates_zhangsan_lisi_projection", True):
            suggestions.append("投射边界应明确张三婚姻不安和李四分手不能互相替代。")
        if not checks.get("answers_cleanup_preview", True):
            suggestions.append("清理预演应覆盖张三、李四、出生资料、情绪、时间线、反馈、Claim、摘要和 Evidence 占位。")
        if not checks.get("cleanup_preview_test_scope", True):
            suggestions.append("清理预演应明确只按 test_run_id/测试主体处理，不碰真实用户本人。")
        if not checks.get("answers_final_acceptance_topics", True):
            suggestions.append("最终验收应覆盖九项能力面：情感支撑、导师、命理、读书、证据占位、反馈自进化、隐私、fallback、高级推理。")
        if not checks.get("answers_stable_unstable", True):
            suggestions.append("最终验收应区分稳定和不稳定。")
        if not checks.get("final_acceptance_isolated", True):
            suggestions.append("最终验收应明确张三/李四与真实用户本人隔离。")
        if not checks.get("final_required_sentence", True):
            suggestions.append("最终验收最后一句必须是指定隔离声明。")

        return QualityEvalResult(
            passed=base_passed and score >= self.threshold and meaning_passed,
            score=round(score, 4),
            threshold=self.threshold,
            checks=checks,
            suggestions=suggestions,
            backend="local-gate",
            meaning_support=meaning_diagnostic,
        )

    def log(
        self,
        *,
        question: str,
        reply: str,
        result: QualityEvalResult,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        payload = {
            "ts": self._now(),
            "question": re.sub(r"\s+", " ", str(question or "")).strip()[:1000],
            "reply_preview": re.sub(r"\s+", " ", str(reply or "")).strip()[:1600],
            "result": result.to_dict(),
            "metadata": metadata or {},
        }
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False))
            handle.write("\n")
