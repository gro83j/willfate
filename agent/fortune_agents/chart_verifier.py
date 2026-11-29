from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
import re
from typing import Any

from .confirmed_charts import cached_ziwei_check, chart_refresh_requested
from .config import Settings
from .destiny_governance import readiness_from_capability
from .mcp_client import call_stdio_mcp_tool, list_stdio_mcp_tools
from .renhuai_ziwei_adapter import renhuai_adapter_health, run_renhuai_ziwei
from .ziwei_comparator import (
    blocked_renhuai_snapshot,
    canonicalize_ziwei_snapshot,
    compare_ziwei_snapshots,
    extract_iztro_payload_from_mcp_result,
)


@dataclass(frozen=True)
class ExternalCapability:
    key: str
    name: str
    kind: str
    role: str
    url: str
    command: str
    args: tuple[str, ...]
    primary_tool: str
    env_var: str
    install_hint: str
    notes: str
    protocol: str = "mcp_stdio"


KNOWN_EXTERNAL_CAPABILITIES: tuple[ExternalCapability, ...] = (
    ExternalCapability(
        key="cantian-bazi-mcp",
        name="Cantian Bazi MCP",
        kind="bazi",
        role="八字排盘交叉校验，重点看四柱、农历、公历、起运和子时规则。",
        url="https://github.com/cantian-ai/bazi-mcp",
        command="npx",
        args=("-y", "bazi-mcp"),
        primary_tool="getBaziDetail",
        env_var="DESTINY_CANTIAN_BAZI_MCP",
        install_hint='stdio: command=npx args=["-y", "bazi-mcp"]',
        notes="第二事实源；冲突时不得覆盖本地 bazi-analysis，必须显式列出差异。",
    ),
    ExternalCapability(
        key="ziwei-iztro-mcp",
        name="Ziwei MCP (Iztro)",
        kind="ziwei",
        role="紫微斗数排盘、宫位、星曜事实源。",
        url="https://github.com/wuunicorn/MCPIztro",
        command="npx",
        args=("-y", "@iflow-mcp/wuunicorn-ziwei-mcp-server"),
        primary_tool="calculate_ziwei",
        env_var="DESTINY_ZIWEI_MCP",
        install_hint='stdio: command=npx args=["-y", "@iflow-mcp/wuunicorn-ziwei-mcp-server"]',
        notes="已选用可握手的 iztro MCP。SiwuXue/ziwei-mcp 可作为后续备选，但本机探测未稳定响应。",
    ),
    ExternalCapability(
        key="renhuai-ziwei-doushu",
        name="Renhuai Ziwei Doushu Offline Adapter",
        kind="ziwei-offline",
        role="Renhuai/NiHaixia offline Ziwei chart candidate for field-level comparison against Iztro.",
        url="https://github.com/Renhuai123/ziwei-doushu",
        command="node",
        args=("adapters/renhuai/renhuai_ziwei_runner.cjs",),
        primary_tool="generateChart",
        env_var="DESTINY_RENHUAI_ZIWEI",
        install_hint="scripts/setup_renhuai_adapter.ps1 installs the pinned source clone and minimal node runtime.",
        notes="Offline adapter only; uses local source and minimal dependencies, never imports release sample data.",
        protocol="offline_adapter",
    ),
    ExternalCapability(
        key="taibu-mcp",
        name="Taibu MCP",
        kind="multi-divination",
        role="综合术数工具源，覆盖八字、紫微、六爻、梅花、奇门、大六壬、小六壬、塔罗、西占等。",
        url="https://github.com/hhszzzz/taibu",
        command="npx",
        args=("-y", "taibu-mcp"),
        primary_tool="bazi",
        env_var="DESTINY_TAIBU_MCP",
        install_hint='stdio: command=npx args=["-y", "taibu-mcp"]',
        notes="适合做多术数工具表面和第二套八字/紫微交叉校验；正式解释仍走解释契约。",
    ),
)


class ChartVerifier:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        raw_timeout = os.getenv("DESTINY_MCP_TIMEOUT", "30").strip()
        try:
            self.mcp_timeout = max(8, int(raw_timeout))
        except ValueError:
            self.mcp_timeout = 30
        self.auto_verify = os.getenv("DESTINY_MCP_AUTO_VERIFY", "true").strip().lower() not in {
            "0",
            "false",
            "no",
            "n",
        }

    @staticmethod
    def _load_preview(chart_block: dict[str, Any]) -> dict[str, Any]:
        raw = chart_block.get("preview", "")
        if isinstance(raw, dict):
            return raw
        if not isinstance(raw, str) or not raw.strip():
            return {}
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _enabled(env_var: str) -> bool:
        value = str(os.getenv(env_var, "")).strip().lower()
        return value not in {"0", "false", "no", "n", "disabled", "off"}

    def external_capabilities(self, question: str = "") -> list[dict[str, Any]]:
        q = str(question or "")
        q_lower = q.lower()
        rows: list[dict[str, Any]] = []
        for item in KNOWN_EXTERNAL_CAPABILITIES:
            relevant = True
            if item.kind.startswith("ziwei"):
                relevant = any(marker in q for marker in ["紫微", "斗数"]) or "ziwei" in q_lower or not q
            elif item.kind == "multi-divination":
                relevant = any(k in q for k in ["六爻", "梅花", "奇门", "紫微", "综合", "多术数", "八字"]) or not q
            if item.protocol == "offline_adapter":
                health = renhuai_adapter_health()
                enabled = bool(health.get("enabled"))
                blockers = list(health.get("blockers", []))
                warnings = list(health.get("warnings", []))
                if not relevant:
                    warnings.append("current question does not require this method; kept as a candidate capability")
                if not enabled:
                    status = "blocked"
                elif health.get("status") == "runnable" and relevant:
                    status = "runnable"
                elif health.get("status") == "runnable":
                    status = "partial"
                else:
                    status = "blocked"
                readiness = readiness_from_capability(
                    {
                        "method": item.key,
                        "status": status,
                        "blockers": blockers,
                        "warnings": warnings,
                        "facts_available": health.get("facts_available", []) if enabled and health.get("ok") else [],
                        "provenance": health.get("provenance", [item.url]),
                    }
                )
                rows.append(
                    {
                        **asdict(item),
                        "args": list(item.args),
                        "enabled": enabled,
                        "configured": bool(health.get("configured")),
                        "relevant": relevant,
                        "run_status": health.get("status", "blocked"),
                        "method_status": readiness.status.value,
                        "blockers": readiness.blockers,
                        "warnings": readiness.warnings,
                        "facts_available": readiness.facts_available,
                        "provenance": readiness.provenance,
                        "repo_path": health.get("repo_path", ""),
                        "node_modules": health.get("node_modules", ""),
                        "pinned_commit": health.get("pinned_commit", ""),
                        "actual_commit": health.get("actual_commit", ""),
                        "license": health.get("license", ""),
                    }
                )
                continue
            enabled = self._enabled(item.env_var)
            status = "runnable" if enabled and relevant else "partial" if enabled else "blocked"
            blockers = [] if enabled else [f"{item.env_var} disabled by environment"]
            warnings = [] if relevant else ["当前问题未命中该方法；仅作为候选能力保留。"]
            readiness = readiness_from_capability(
                {
                    "method": item.key,
                    "status": status,
                    "blockers": blockers,
                    "warnings": warnings,
                    "facts_available": [item.primary_tool] if enabled else [],
                    "provenance": [item.url],
                }
            )
            rows.append(
                {
                    **asdict(item),
                    "args": list(item.args),
                    "enabled": enabled,
                    "configured": True,
                    "relevant": relevant,
                    "run_status": "ready" if enabled else "disabled_by_env",
                    "method_status": readiness.status.value,
                    "blockers": readiness.blockers,
                    "warnings": readiness.warnings,
                    "facts_available": readiness.facts_available,
                    "provenance": readiness.provenance,
                }
            )
        return rows

    def probe_external_capabilities(self) -> dict[str, Any]:
        probes: list[dict[str, Any]] = []
        for item in KNOWN_EXTERNAL_CAPABILITIES:
            if item.protocol == "offline_adapter":
                health = renhuai_adapter_health()
                probes.append(
                    {
                        "key": item.key,
                        "name": item.name,
                        "ok": bool(health.get("ok")),
                        "status": health.get("status", "blocked"),
                        "tool_count": 1 if health.get("ok") else 0,
                        "tools": [item.primary_tool] if health.get("ok") else [],
                        "error": "; ".join(health.get("blockers", [])),
                        "repo_path": health.get("repo_path", ""),
                        "actual_commit": health.get("actual_commit", ""),
                    }
                )
                continue
            if not self._enabled(item.env_var):
                probes.append({"key": item.key, "ok": False, "status": "disabled_by_env"})
                continue
            result = list_stdio_mcp_tools(
                server=item.key,
                command=item.command,
                args=item.args,
                timeout=self.mcp_timeout,
            )
            tools = []
            if result.ok and isinstance(result.result, dict):
                tools = [str(t.get("name", "")) for t in result.result.get("tools", []) if isinstance(t, dict)]
            probes.append(
                {
                    "key": item.key,
                    "name": item.name,
                    "ok": result.ok,
                    "tool_count": len(tools),
                    "tools": tools[:16],
                    "error": result.error,
                }
            )
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "passed": all(p.get("ok") for p in probes),
            "probes": probes,
        }

    @staticmethod
    def _pillar_text(preview: dict[str, Any]) -> str:
        pillars = preview.get("pillars", {})
        if not isinstance(pillars, dict):
            return ""
        parts = [str(pillars.get(k, "")).strip() for k in ["year", "month", "day", "time"]]
        return " ".join([p for p in parts if p])

    @staticmethod
    def _extract_birth_parts(date_text: str, time_text: str) -> dict[str, int] | None:
        date_match = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(date_text or "").strip())
        time_match = re.match(r"^(\d{2}):(\d{2})$", str(time_text or "").strip())
        if not date_match or not time_match:
            return None
        year, month, day = [int(x) for x in date_match.groups()]
        hour, minute = [int(x) for x in time_match.groups()]
        return {"year": year, "month": month, "day": day, "hour": hour, "minute": minute}

    @staticmethod
    def _gender_number(gender: str) -> int:
        return 0 if "女" in str(gender or "") else 1

    @staticmethod
    def _gender_en(gender: str) -> str:
        return "female" if "女" in str(gender or "") else "male"

    @staticmethod
    def _extract_text_content(result: dict[str, Any] | None) -> str:
        if not isinstance(result, dict):
            return ""
        content = result.get("content", [])
        if not isinstance(content, list):
            return ""
        texts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(str(item.get("text", "")))
        return "\n".join([t for t in texts if t])

    @staticmethod
    def _parse_json_text(text: str) -> Any:
        raw = str(text or "").strip()
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    @staticmethod
    def _taibu_pillar_text(result: dict[str, Any] | None) -> str:
        if not isinstance(result, dict):
            return ""
        structured = result.get("structuredContent")
        if not isinstance(structured, dict):
            return ""
        pillars = structured.get("四柱", [])
        if not isinstance(pillars, list):
            return ""
        parts = [str(p.get("干支", "")).strip() for p in pillars if isinstance(p, dict)]
        return " ".join([p for p in parts if p])

    def _run_cantian_bazi(self, facts: dict[str, Any]) -> dict[str, Any]:
        parts = self._extract_birth_parts(str(facts.get("date", "")), str(facts.get("time", "")))
        if not parts:
            return {"source": "cantian-bazi-mcp", "ok": False, "error": "missing birth parts"}
        local_pillars = str(facts.get("pillar_text", "")).strip()
        solar_datetime = (
            f"{parts['year']:04d}-{parts['month']:02d}-{parts['day']:02d}"
            f"T{parts['hour']:02d}:{parts['minute']:02d}:00+08:00"
        )
        result = call_stdio_mcp_tool(
            server="cantian-bazi-mcp",
            command="npx",
            args=("-y", "bazi-mcp"),
            tool="getBaziDetail",
            arguments={
                "solarDatetime": solar_datetime,
                "gender": self._gender_number(str(facts.get("gender", ""))),
                "eightCharProviderSect": 2,
            },
            timeout=self.mcp_timeout,
        )
        text = self._extract_text_content(result.result)
        payload = self._parse_json_text(text)
        pillar_text = str(payload.get("八字", "")).strip() if isinstance(payload, dict) else ""
        return {
            "source": "cantian-bazi-mcp",
            "tool": "getBaziDetail",
            "ok": result.ok,
            "matched": bool(pillar_text and pillar_text == local_pillars),
            "pillar_text": pillar_text,
            "day_master": str(payload.get("日主", "")).strip() if isinstance(payload, dict) else "",
            "start_luck_date": (
                str(payload.get("大运", {}).get("起运日期", "")).strip()
                if isinstance(payload, dict) and isinstance(payload.get("大运"), dict)
                else ""
            ),
            "error": result.error,
        }

    def _run_taibu_bazi(self, facts: dict[str, Any]) -> dict[str, Any]:
        parts = self._extract_birth_parts(str(facts.get("date", "")), str(facts.get("time", "")))
        if not parts:
            return {"source": "taibu-mcp", "ok": False, "error": "missing birth parts"}
        local_pillars = str(facts.get("pillar_text", "")).strip()
        result = call_stdio_mcp_tool(
            server="taibu-mcp",
            command="npx",
            args=("-y", "taibu-mcp"),
            tool="bazi",
            arguments={
                "gender": self._gender_en(str(facts.get("gender", ""))),
                "birthYear": parts["year"],
                "birthMonth": parts["month"],
                "birthDay": parts["day"],
                "birthHour": parts["hour"],
                "birthMinute": parts["minute"],
                "calendarType": "solar",
                "detailLevel": "default",
            },
            timeout=self.mcp_timeout,
        )
        pillar_text = self._taibu_pillar_text(result.result)
        return {
            "source": "taibu-mcp",
            "tool": "bazi",
            "ok": result.ok,
            "matched": bool(pillar_text and pillar_text == local_pillars),
            "pillar_text": pillar_text,
            "error": result.error,
        }

    def _run_ziwei_probe(self, facts: dict[str, Any]) -> dict[str, Any]:
        parts = self._extract_birth_parts(str(facts.get("date", "")), str(facts.get("time", "")))
        if not parts:
            return {"source": "ziwei-iztro-mcp", "ok": False, "error": "missing birth parts"}
        result = call_stdio_mcp_tool(
            server="ziwei-iztro-mcp",
            command="npx",
            args=("-y", "@iflow-mcp/wuunicorn-ziwei-mcp-server"),
            tool="calculate_ziwei",
            arguments={
                "birthday": f"{parts['year']:04d}-{parts['month']:02d}-{parts['day']:02d}",
                "hour": parts["hour"],
                "gender": "女" if "女" in str(facts.get("gender", "")) else "男",
                "type": "solar",
                "language": "zh-CN",
            },
            timeout=self.mcp_timeout,
        )
        data = extract_iztro_payload_from_mcp_result(result.result if isinstance(result.result, dict) else {})
        snapshot = canonicalize_ziwei_snapshot("ziwei-iztro-mcp", {"data": data} if data else {}, "iztro")
        if self._enabled("DESTINY_RENHUAI_ZIWEI"):
            renhuai_result = run_renhuai_ziwei(facts, timeout=self.mcp_timeout)
            renhuai_snapshot = renhuai_result.get("snapshot", blocked_renhuai_snapshot("Renhuai adapter returned no snapshot"))
        else:
            renhuai_result = {
                "ok": False,
                "status": "blocked",
                "error": "DESTINY_RENHUAI_ZIWEI disabled by environment",
                "health": renhuai_adapter_health(),
            }
            renhuai_snapshot = blocked_renhuai_snapshot("DESTINY_RENHUAI_ZIWEI disabled by environment")
        renhuai_comparison = compare_ziwei_snapshots(snapshot, renhuai_snapshot)
        return {
            "source": "ziwei-iztro-mcp",
            "tool": "calculate_ziwei",
            "ok": result.ok and bool(data),
            "solar_date": snapshot.get("solar_date", ""),
            "lunar_date": snapshot.get("lunar_date", ""),
            "time": snapshot.get("time", ""),
            "five_elements_class": snapshot.get("five_elements_class", ""),
            "palace_count": snapshot.get("palace_count", 0),
            "ziwei_snapshot": snapshot,
            "renhuai_candidate": renhuai_snapshot,
            "renhuai_comparison": renhuai_comparison,
            "renhuai_ok": bool(renhuai_result.get("ok")),
            "renhuai_status": renhuai_result.get("status", "blocked"),
            "renhuai_error": renhuai_result.get("error", ""),
            "error": result.error,
        }

    def _run_external_checks(
        self,
        facts: dict[str, Any],
        question: str,
        *,
        profile: dict[str, Any] | None = None,
        prefer_cache: bool = False,
    ) -> list[dict[str, Any]]:
        if not self.auto_verify:
            return [{"source": "all", "ok": False, "skipped": True, "error": "DESTINY_MCP_AUTO_VERIFY disabled"}]
        question_text = str(question or "")
        needs_ziwei_probe = any(marker in question_text for marker in ["紫微", "斗数", "ziwei", "Ziwei"])
        checks: list[dict[str, Any]] = []
        cached_ziwei = cached_ziwei_check(profile or {}, question) if needs_ziwei_probe else None
        if prefer_cache:
            if cached_ziwei:
                checks.append(cached_ziwei)
            return checks
        if self._enabled("DESTINY_CANTIAN_BAZI_MCP"):
            checks.append(self._run_cantian_bazi(facts))
        if self._enabled("DESTINY_TAIBU_MCP"):
            checks.append(self._run_taibu_bazi(facts))
        if cached_ziwei:
            checks.append(cached_ziwei)
        elif needs_ziwei_probe and self._enabled("DESTINY_ZIWEI_MCP"):
            checks.append(self._run_ziwei_probe(facts))
        return checks

    def verify_bazi_chart(
        self,
        chart_block: dict[str, Any] | None,
        profile: dict[str, Any],
        question: str = "",
    ) -> dict[str, Any]:
        ts = datetime.now(timezone.utc).isoformat()
        if not chart_block:
            return {
                "ok": False,
                "status": "no_chart",
                "generated_at": ts,
                "facts": {},
                "assumptions": [],
                "warnings": ["当前没有可校验的本地排盘结果。"],
                "conflicts": [],
                "external_sources": self.external_capabilities(question),
                "mcp_checks": [],
            }

        preview = self._load_preview(chart_block)
        payload = chart_block.get("payload", {}) if isinstance(chart_block.get("payload"), dict) else {}
        provided_pillars = bool(profile.get('four_pillars_only') and payload.get('profile_fact_only'))
        facts = {
            "local_engine": "user_provided_four_pillars" if provided_pillars else "bazi-analysis/scripts/bazi_chart.py",
            "local_source": chart_block.get("source", ""),
            "date": chart_block.get("date", ""),
            "time": chart_block.get("time", ""),
            "gender": chart_block.get("gender", ""),
            "solar": preview.get("solar", ""),
            "lunar": preview.get("lunar", ""),
            "pillars": preview.get("pillars", {}),
            "pillar_text": self._pillar_text(preview),
            "day_master": preview.get("day_master", ""),
            "wuxing_count": preview.get("wuxing_count", {}),
            "start_solar": payload.get("yun", {}).get("start_solar", "") if isinstance(payload.get("yun"), dict) else "",
        }

        assumptions: list[str] = []
        warnings: list[str] = []
        if str(profile.get("true_solar_time") or "").strip():
            assumptions.append("优先使用 profile.true_solar_time 作为出生时间。")
        elif str(profile.get("gregorian_birth") or "").strip():
            assumptions.append("使用 profile.gregorian_birth；真太阳时未单独确认。")
        else:
            warnings.append("profile 中没有公历出生时间，可能只来自手工八字字段或 OCR。")
        if not str(profile.get("birth_place") or "").strip():
            warnings.append("出生地缺失，无法复核真太阳时、时区和地域边界。")
        if not facts["pillar_text"]:
            warnings.append("本地排盘未形成完整四柱文本。")
        if not chart_block.get("ok"):
            warnings.append(str(chart_block.get("error", "本地排盘失败。")))

        prefer_cached_checks = bool(chart_block.get("cache_hit")) and not chart_refresh_requested(question)
        if prefer_cached_checks:
            warnings.append("使用 confirmed_chart_profile 中已确认的命盘缓存；未重复调用外部排盘校验。")

        if provided_pillars:
            warnings.append("本轮采用用户提供的四柱，仅按四柱事实分析；未据出生日期独立排盘，也不补造出生地点、起运或大运。")

        mcp_checks = [] if provided_pillars else self._run_external_checks(
            facts,
            question,
            profile=profile,
            prefer_cache=prefer_cached_checks,
        )
        conflicts: list[dict[str, Any]] = []
        for check in mcp_checks:
            if check.get("ok") and check.get("pillar_text") and check.get("matched") is False:
                conflicts.append(
                    {
                        "source": check.get("source", ""),
                        "field": "pillar_text",
                        "local": facts.get("pillar_text", ""),
                        "external": check.get("pillar_text", ""),
                    }
                )
            renhuai_comparison = check.get("renhuai_comparison")
            if isinstance(renhuai_comparison, dict) and renhuai_comparison.get("status") == "conflict":
                warnings.append(
                    "Renhuai offline Ziwei adapter differs from Iztro; inspect renhuai_comparison before interpretation."
                )
        if conflicts:
            warnings.append("外部 MCP 与本地排盘存在差异，正式解读必须先解释冲突。")

        return {
            "ok": bool(chart_block.get("ok")) and not conflicts,
            "status": (
                "provided_four_pillars" if provided_pillars else "cached_confirmed_profile"
                if prefer_cached_checks
                else "local_and_mcp_verified" if chart_block.get("ok") and mcp_checks and not conflicts else (
                    "mcp_conflict" if conflicts else "local_verified"
                )
            ),
            "generated_at": ts,
            "facts": facts,
            "assumptions": assumptions,
            "warnings": warnings,
            "conflicts": conflicts,
            "external_sources": self.external_capabilities(question),
            "mcp_checks": mcp_checks,
            "disclosure": (
                "四柱来自用户明确提供的资料，未调用出生日期排盘工具重新生成；出生时刻、地点与起运资料须另行确认。"
                if provided_pillars else
                "命盘事实以本地 bazi-analysis 为主；Cantian/Taibu/Ziwei MCP 作为交叉校验。"
                "若外部源与本地源冲突，不得静默覆盖，必须先列出差异。"
            ),
        }

    @staticmethod
    def format_for_prompt(verification: dict[str, Any] | None) -> str:
        if not verification:
            return "无"
        facts = verification.get("facts", {}) if isinstance(verification.get("facts"), dict) else {}
        source_bits = []
        for source in verification.get("external_sources", []):
            if not isinstance(source, dict):
                continue
            status = "ready" if source.get("enabled") else "disabled"
            source_bits.append(f"{source.get('name', '')}({status})")
        checks = []
        for check in verification.get("mcp_checks", []):
            if not isinstance(check, dict):
                continue
            checks.append(
                {
                    "source": check.get("source", ""),
                    "ok": check.get("ok", False),
                    "matched": check.get("matched", None),
                    "pillar_text": check.get("pillar_text", ""),
                    "solar_date": check.get("solar_date", ""),
                    "lunar_date": check.get("lunar_date", ""),
                    "five_elements_class": check.get("five_elements_class", ""),
                    "palace_count": check.get("palace_count", ""),
                    "renhuai_comparison_status": (
                        check.get("renhuai_comparison", {}).get("status", "")
                        if isinstance(check.get("renhuai_comparison"), dict)
                        else ""
                    ),
                    "renhuai_ok": check.get("renhuai_ok", None),
                    "renhuai_status": check.get("renhuai_status", ""),
                    "renhuai_error": check.get("renhuai_error", ""),
                    "error": check.get("error", ""),
                }
            )
        payload = {
            "status": verification.get("status", ""),
            "local_engine": facts.get("local_engine", ""),
            "pillar_text": facts.get("pillar_text", ""),
            "day_master": facts.get("day_master", ""),
            "assumptions": verification.get("assumptions", []),
            "warnings": verification.get("warnings", []),
            "external_sources": source_bits,
            "mcp_checks": checks,
            "conflicts": verification.get("conflicts", []),
        }
        return json.dumps(payload, ensure_ascii=False)
