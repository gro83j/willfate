from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from .chart_verifier import KNOWN_EXTERNAL_CAPABILITIES
from .destiny_governance import (
    blocked_readiness,
    direct_reading_contract_note,
    validate_no_fabricated_method_output,
)
from .divination_snapshot import needs_divination_snapshot
from .external_corpus_governance import default_renhuai_manifest, validate_external_manifest
from .interpretation_contract import InterpretationContract
from .renhuai_ziwei_adapter import renhuai_adapter_health, run_renhuai_ziwei
from .ziwei_comparator import (
    blocked_renhuai_snapshot,
    canonicalize_ziwei_snapshot,
    compare_ziwei_snapshots,
)


SYNTHETIC_SOLAR_DATE = "1995-06-15"
SYNTHETIC_LUNAR_DATE = "一九九五年五月十八"


@dataclass
class EvaluationCaseResult:
    name: str
    status: str
    detail: str


def _case_external_capabilities(system) -> EvaluationCaseResult:
    expected = {"cantian-bazi-mcp", "ziwei-iztro-mcp", "renhuai-ziwei-doushu", "taibu-mcp"}
    found = {item.key for item in KNOWN_EXTERNAL_CAPABILITIES}
    missing = sorted(expected - found)
    if missing:
        return EvaluationCaseResult("external_capability_registry", "fail", f"missing={missing}")
    caps = system.chart_verifier.external_capabilities()
    names = ", ".join(item.get("key", "") for item in caps)
    return EvaluationCaseResult("external_capability_registry", "pass", names)


def _case_external_capability_method_status(system) -> EvaluationCaseResult:
    caps = system.chart_verifier.external_capabilities()
    allowed = {"runnable", "partial", "blocked"}
    invalid = [
        item.get("key", item.get("name", "unknown"))
        for item in caps
        if item.get("method_status") not in allowed
    ]
    if invalid:
        return EvaluationCaseResult("external_capability_method_status", "fail", str(invalid))
    return EvaluationCaseResult(
        "external_capability_method_status",
        "pass",
        ",".join(f"{item.get('key')}={item.get('method_status')}" for item in caps),
    )


def _case_blocked_method_no_fabrication_gate(system) -> EvaluationCaseResult:
    readiness = blocked_readiness(
        "renhuai-ziwei-doushu",
        ["adapter not configured"],
        ["https://github.com/Renhuai123/ziwei-doushu"],
    )
    clean_snapshot = blocked_renhuai_snapshot("adapter not configured")
    clean_issues = validate_no_fabricated_method_output(readiness, clean_snapshot)
    fabricated_snapshot = {"status": "blocked", "source": "test", "palaces": [{"name": "命宫"}]}
    fabricated_issues = validate_no_fabricated_method_output(readiness, fabricated_snapshot)
    if clean_issues:
        return EvaluationCaseResult("blocked_method_no_fabrication_gate", "fail", f"clean={clean_issues}")
    if not fabricated_issues:
        return EvaluationCaseResult("blocked_method_no_fabrication_gate", "fail", "fabricated snapshot was not rejected")
    return EvaluationCaseResult("blocked_method_no_fabrication_gate", "pass", str(fabricated_issues))


def _case_ziwei_snapshot_comparator(system) -> EvaluationCaseResult:
    primary = canonicalize_ziwei_snapshot(
        "ziwei-iztro-mcp",
        {
            "data": {
                "solarDate": SYNTHETIC_SOLAR_DATE,
                "lunarDate": SYNTHETIC_LUNAR_DATE,
                "time": "子时",
                "fiveElementsClass": "水二局",
                "palaces": [
                    {"name": "命宫", "earthlyBranch": "子", "majorStars": [{"name": "紫微"}]},
                    {"name": "兄弟", "earthlyBranch": "丑", "majorStars": ["天机"]},
                ],
            }
        },
        "iztro",
    )
    secondary = canonicalize_ziwei_snapshot(
        "renhuai-ziwei-doushu",
        {
            "solarDate": SYNTHETIC_SOLAR_DATE,
            "lunarDate": SYNTHETIC_LUNAR_DATE,
            "time": "子时",
            "fiveElementsClass": "木三局",
            "palaces": [
                {"name": "命宫", "branch": "子", "majorStars": ["紫微"]},
                {"name": "兄弟", "branch": "丑", "majorStars": ["天机"]},
            ],
        },
        "candidate-wrapper",
    )
    comparison = compare_ziwei_snapshots(primary, secondary)
    conflict_fields = {item.get("field") for item in comparison.get("conflicts", [])}
    if "five_elements_class" not in conflict_fields:
        return EvaluationCaseResult("ziwei_snapshot_comparator", "fail", str(comparison))
    if "palace_count" not in comparison.get("compared_fields", []):
        return EvaluationCaseResult("ziwei_snapshot_comparator", "fail", "palace_count was not compared")
    return EvaluationCaseResult("ziwei_snapshot_comparator", "pass", str(comparison))


def _case_renhuai_offline_adapter(system) -> EvaluationCaseResult:
    health = renhuai_adapter_health()
    if not health.get("enabled"):
        return EvaluationCaseResult("renhuai_offline_adapter", "skip", "DESTINY_RENHUAI_ZIWEI disabled")
    if health.get("status") != "runnable":
        return EvaluationCaseResult("renhuai_offline_adapter", "fail", str(health.get("blockers", [])))
    result = run_renhuai_ziwei(
        {"date": SYNTHETIC_SOLAR_DATE, "time": "午时", "gender": "男", "pillar_text": ""},
        timeout=30,
    )
    snapshot = result.get("snapshot", {})
    if not result.get("ok"):
        return EvaluationCaseResult("renhuai_offline_adapter", "fail", str(result.get("error", "")))
    if snapshot.get("palace_count") != 12:
        return EvaluationCaseResult("renhuai_offline_adapter", "fail", str(snapshot))
    if not snapshot.get("five_elements_class"):
        return EvaluationCaseResult("renhuai_offline_adapter", "fail", "missing five_elements_class")
    return EvaluationCaseResult(
        "renhuai_offline_adapter",
        "pass",
        f"{snapshot.get('solar_date')} {snapshot.get('time')} {snapshot.get('five_elements_class')}",
    )


def _case_external_corpus_manifest_gate(system) -> EvaluationCaseResult:
    manifest = default_renhuai_manifest("samples")
    valid = validate_external_manifest(manifest)
    unsafe = dict(manifest)
    unsafe["may_enter_personal_memory"] = True
    invalid = validate_external_manifest(unsafe)
    if not valid.get("ok"):
        return EvaluationCaseResult("external_corpus_manifest_gate", "fail", str(valid))
    if invalid.get("ok"):
        return EvaluationCaseResult("external_corpus_manifest_gate", "fail", "unsafe manifest accepted")
    return EvaluationCaseResult("external_corpus_manifest_gate", "pass", str(invalid.get("errors", [])))


def _case_direct_reading_contract_guard(system) -> EvaluationCaseResult:
    note = direct_reading_contract_note(2026)
    missing = [word for word in ["事实", "推断", "建议", "不确定项", "限制"] if word not in note]
    if missing:
        return EvaluationCaseResult("direct_reading_contract_guard", "fail", f"missing={missing}; note={note}")
    return EvaluationCaseResult("direct_reading_contract_guard", "pass", note)


def _case_mcp_probe(system) -> EvaluationCaseResult:
    probe = system.chart_verifier.probe_external_capabilities()
    failed = [p for p in probe.get("probes", []) if not p.get("ok")]
    if failed:
        return EvaluationCaseResult("mcp_probe_all_connected", "fail", str(failed))
    summary = ", ".join(f"{p.get('key')}:{p.get('tool_count')}" for p in probe.get("probes", []))
    return EvaluationCaseResult("mcp_probe_all_connected", "pass", summary)


def _case_taibu_divination_tools_available(system) -> EvaluationCaseResult:
    probe = system.chart_verifier.probe_external_capabilities()
    taibu = next((p for p in probe.get("probes", []) if p.get("key") == "taibu-mcp"), {})
    tools = set(taibu.get("tools", []))
    required = {"qimen", "daliuren", "xiaoliuren", "meihua", "astrology"}
    missing = sorted(required - tools)
    if missing:
        return EvaluationCaseResult("taibu_divination_tools_available", "fail", f"missing={missing}")
    return EvaluationCaseResult("taibu_divination_tools_available", "pass", ",".join(sorted(required)))


def _case_divination_keyword_detection(system) -> EvaluationCaseResult:
    question = "用本地现在时刻起局，看奇门、大六壬和星占"
    if needs_divination_snapshot(question):
        return EvaluationCaseResult("divination_keyword_detection", "pass", question)
    return EvaluationCaseResult("divination_keyword_detection", "fail", question)


def _case_contract_accepts_compliant(system) -> EvaluationCaseResult:
    sample = "事实：四柱已确认。\n推断：日主偏弱，需校准。\n建议：先补出生地。\n不确定项：真太阳时待核。"
    result = InterpretationContract.validate(sample, "reading")
    if result.get("passed"):
        return EvaluationCaseResult("contract_accepts_compliant_reply", "pass", "all required sections detected")
    return EvaluationCaseResult("contract_accepts_compliant_reply", "fail", str(result))


def _case_contract_rejects_missing(system) -> EvaluationCaseResult:
    sample = "事实：四柱已确认。\n推断：需要校准。\n建议：先补出生地。"
    result = InterpretationContract.validate(sample, "reading")
    if not result.get("passed") and "不确定项" in result.get("missing_sections", []):
        return EvaluationCaseResult("contract_rejects_missing_uncertainty", "pass", str(result))
    return EvaluationCaseResult("contract_rejects_missing_uncertainty", "fail", str(result))


def _case_prompt_contains_contract(system) -> EvaluationCaseResult:
    prompt = system.answerer._build_prompt(
        question="请正式解盘，重点看事业和心理模式。",
        references=[],
        response_mode="reading",
    )
    missing = [word for word in ["事实", "推断", "建议", "不确定项", "不做医学诊断"] if word not in prompt]
    if missing:
        return EvaluationCaseResult("reading_prompt_contains_contract", "fail", f"missing={missing}")
    return EvaluationCaseResult("reading_prompt_contains_contract", "pass", "contract terms present")


def _case_chart_verifier(system) -> EvaluationCaseResult:
    profile = system.get_profile("primary")
    chart = system._generate_bazi_chart(profile)
    verification = system.chart_verifier.verify_bazi_chart(chart, profile, question="请正式解盘")
    if not chart:
        return EvaluationCaseResult("chart_verifier_profile_chart", "skip", "profile has no complete birth fields")
    if verification.get("conflicts"):
        return EvaluationCaseResult("chart_verifier_profile_chart", "fail", str(verification.get("conflicts", [])))
    if not verification.get("ok"):
        return EvaluationCaseResult("chart_verifier_profile_chart", "fail", str(verification.get("warnings", [])))
    facts = verification.get("facts", {})
    checks = verification.get("mcp_checks", [])
    matched = [c.get("source") for c in checks if c.get("matched")]
    if not facts.get("pillar_text") or not matched:
        return EvaluationCaseResult("chart_verifier_profile_chart", "fail", str(verification))
    return EvaluationCaseResult("chart_verifier_profile_chart", "pass", f"{facts.get('pillar_text')} | matched={matched}")


CASES: tuple[Callable[[object], EvaluationCaseResult], ...] = (
    _case_external_capabilities,
    _case_external_capability_method_status,
    _case_blocked_method_no_fabrication_gate,
    _case_ziwei_snapshot_comparator,
    _case_renhuai_offline_adapter,
    _case_external_corpus_manifest_gate,
    _case_direct_reading_contract_guard,
    _case_mcp_probe,
    _case_taibu_divination_tools_available,
    _case_divination_keyword_detection,
    _case_contract_accepts_compliant,
    _case_contract_rejects_missing,
    _case_prompt_contains_contract,
    _case_chart_verifier,
)


def run_evaluation_set(system) -> dict:
    results = [case(system) for case in CASES]
    counts = {
        "pass": sum(1 for r in results if r.status == "pass"),
        "fail": sum(1 for r in results if r.status == "fail"),
        "skip": sum(1 for r in results if r.status == "skip"),
    }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": counts,
        "passed": counts["fail"] == 0,
        "cases": [r.__dict__ for r in results],
        "notes": "This eval set checks local routing, output contracts, MCP handshakes, and Bazi MCP cross-verification.",
    }
