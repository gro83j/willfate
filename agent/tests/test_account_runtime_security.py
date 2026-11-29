from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

import pytest

from fortune_agents.account_assets import AccountAssetError, AccountAssetResolver
from fortune_agents.audit_log import build_audit_event
from fortune_agents.config import HANDOFF_TOKEN_THRESHOLDS
from fortune_agents.context_pack import UserContextPackBuilder
from fortune_agents.job_queue import JobRecord, JobState, ProviderCooldown, should_cooldown_provider
from fortune_agents.model_router import (
    DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD,
    GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD,
    handoff_threshold_for_model,
    route_task,
)
from fortune_agents.orchestrator import DestinyStudioAgentSystem
from fortune_agents.resource_guard import ResourceGuard
from fortune_agents.retention import classify_artifact


def _resolver(tmp_path: Path) -> AccountAssetResolver:
    root = tmp_path / "accounts"
    for account_id in ("001", "002"):
        (root / account_id).mkdir(parents=True)
    (root / "回收区").mkdir()
    return AccountAssetResolver(root)


def test_account_assets_accept_only_001_to_010_and_named_subdirs(tmp_path: Path) -> None:
    resolver = _resolver(tmp_path)

    assets = resolver.assets_for("001")

    assert assets.root == (tmp_path / "accounts" / "001").resolve(strict=False)
    assert assets.memory == assets.root / "memory"
    assert assets.logs == assets.root / "logs"
    assert assets.traces == assets.root / "traces"
    assert assets.snapshots == assets.root / "snapshots"
    assert assets.uploads == assets.root / "uploads"
    assert assets.self_improving == assets.root / "self-improving"

    with pytest.raises(AccountAssetError):
        resolver.assets_for("011")
    with pytest.raises(AccountAssetError):
        resolver.assets_for("invalid_999")
    with pytest.raises(AccountAssetError):
        resolver.assets_for("回收区")


def test_account_assets_reject_path_traversal_recycle_and_absolute_paths(tmp_path: Path) -> None:
    resolver = _resolver(tmp_path)

    safe = resolver.resolve_area_path("001", "memory", "notes/today.json")
    assert safe == (tmp_path / "accounts" / "001" / "memory" / "notes" / "today.json").resolve(
        strict=False
    )

    with pytest.raises(AccountAssetError):
        resolver.resolve_area_path("001", "memory", "../logs/leak.json")
    with pytest.raises(AccountAssetError):
        resolver.resolve_area_path("001", "memory", "../../002/memory/private.json")
    with pytest.raises(AccountAssetError):
        resolver.resolve_area_path("001", "memory", r"X:\sandbox_user\Desktop\a.txt")
    with pytest.raises(AccountAssetError):
        resolver.resolve_area_path("001", "memory", "回收区/old.txt")


def test_account_assets_reject_symlink_or_junction_escape(tmp_path: Path) -> None:
    resolver = _resolver(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "accounts" / "001" / "memory" / "out"
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable in this environment")

    with pytest.raises(AccountAssetError):
        resolver.resolve_area_path("001", "memory", "out/secret.txt")


def test_resource_guard_allows_only_account_scoped_memory_and_feedback(tmp_path: Path) -> None:
    guard = ResourceGuard(_resolver(tmp_path))

    allowed = guard.check_web_action(
        action="memory_upsert",
        account_id="001",
        resource_kind="memory",
        target="profile/preference.json",
    )
    assert allowed.allowed is True

    self_improving = guard.check_web_action(
        action="self_improving_feedback",
        account_id="001",
        resource_kind="self_improving",
        target="reply-quality.json",
    )
    assert self_improving.allowed is True

    assert guard.check_web_action(action="shell", account_id="001").code == "web_action_forbidden"
    assert (
        guard.check_web_action(
            action="memory_read",
            account_id="001",
            resource_kind="memory",
            target=r"X:\private\file.txt",
        ).code
        == "local_absolute_path_denied"
    )
    assert (
        guard.check_web_action(
            action="memory_read",
            account_id="001",
            resource_kind="memory",
            target="../../002/memory/private.json",
        ).code
        == "unsafe_account_relative_path"
    )
    assert (
        guard.check_web_action(
            action="feedback_read",
            account_id="001",
            resource_kind="feedback",
            target="回收区/2026-05/trace.jsonl",
        ).code
        == "recycle_area_denied"
    )
    assert (
        guard.check_web_action(
            action="feedback_read",
            account_id="001",
            resource_kind="feedback",
            target_account_id="002",
        ).code
        == "cross_account_access_denied"
    )


def test_bazi_year_career_question_routes_to_reading_mode() -> None:
    question = (
        "我的出生年月日时"
        "1996年5月18日，八字是身强，"
        "印杀相生，算下我2026年的年运，"
        "出生地点在西安，"
        "看下我现在适合做什么工作。"
    )

    assert DestinyStudioAgentSystem._is_reading_request(question, has_image=False) is True


def test_force_mode_routes_plain_followup_to_reading_mode() -> None:
    assert DestinyStudioAgentSystem._resolve_response_mode("事业呢", has_image=False, force_mode="reading") == "reading"
    assert DestinyStudioAgentSystem._resolve_response_mode("切回普通聊天", has_image=False, force_mode="chat") == "chat"


def test_breakthrough_mode_directive_is_chat_runtime_lens() -> None:
    assert DestinyStudioAgentSystem._normalize_breakthrough_mode(None) == ""
    assert DestinyStudioAgentSystem._normalize_breakthrough_mode("unknown") == ""
    assert DestinyStudioAgentSystem._normalize_breakthrough_mode("blindspot") == "blindspot"
    assert DestinyStudioAgentSystem._normalize_breakthrough_mode("blind-spot") == "blindspot"

    directive = DestinyStudioAgentSystem._breakthrough_directive("blindspot")

    assert "盲区追问" in directive
    assert "苏格拉底" in directive
    assert "卡尼曼" in directive
    assert "认知偏误" in directive
    assert "小实验" in directive
    assert DestinyStudioAgentSystem._breakthrough_directive("") == ""
    assert (
        DestinyStudioAgentSystem._resolve_response_mode(
            "I want to reflect on a decision.",
            has_image=False,
            force_mode="chat",
        )
        == "chat"
    )


def test_non_primary_context_pack_does_not_load_shared_primary_memory(tmp_path: Path) -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE profiles (profile_id TEXT PRIMARY KEY, payload_json TEXT)")
    conn.execute(
        "CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, tags TEXT, content TEXT, created_at TEXT)"
    )
    conn.execute(
        "INSERT INTO memories (kind, tags, content, created_at) VALUES (?, ?, ?, ?)",
        ("event_summary", "primary", "001 primary ecommerce and AI learning context", "2026-06-02T00:00:00Z"),
    )
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "primary_psychological_profile.md").write_text(
        "001 primary psychological profile",
        encoding="utf-8",
    )

    pack = UserContextPackBuilder(tmp_path, conn).build(profile_id="user:003", query="AI")

    assert pack.profile_id == "user:003"
    assert pack.psychological_profile == ""
    assert pack.current_state == []
    assert pack.stable_traits == []
    assert pack.preferences == []
    assert pack.emotional_patterns == []


def test_model_router_thresholds_and_no_brief_fallback_for_deep_tasks() -> None:
    assert GPT_56_TERRA_HANDOFF_TOKEN_THRESHOLD == 600_000
    assert DEEPSEEK_V4_PRO_HANDOFF_TOKEN_THRESHOLD == 400_000
    assert HANDOFF_TOKEN_THRESHOLDS["gpt-5.6-terra"] == 600_000
    assert HANDOFF_TOKEN_THRESHOLDS["deepseek-v4-pro"] == 400_000
    assert handoff_threshold_for_model("gpt-5.6-terra") == 600_000
    assert handoff_threshold_for_model("deepseek-v4-pro") == 400_000

    route = route_task(
        prompt="请做一个深度心理和命理整合分析",
        task_type="complex_question",
        complexity="high",
        risk_level="normal",
        gpt_available=False,
        deepseek_available=True,
    )

    assert route.primary_model == "gpt-5.6-terra"
    assert route.action == "queue_or_continue"
    assert route.fallback_behavior == "progress_handoff"
    assert route.can_degrade_to_deepseek_final is False
    assert "brief" not in route.fallback_behavior
    assert route.user_level_limit_applied is False
    assert route.task_cost_estimate_applied is False


def test_model_router_high_risk_never_auto_degrades_to_deepseek_final() -> None:
    route = route_task(
        prompt="正式解盘，请给最终判断",
        task_type="formal_reading",
        complexity="high",
        risk_level="critical",
        gpt_available=False,
        deepseek_available=True,
    )

    assert route.primary_model == "gpt-5.6-terra"
    assert route.action == "queue_or_continue"
    assert route.can_degrade_to_deepseek_final is False
    assert route.fallback_behavior == "progress_handoff"


def test_model_router_deepseek_assist_scope() -> None:
    route = route_task(
        prompt="把检索关键词改写得更好",
        task_type="retrieval_rewrite",
        complexity="low",
        risk_level="normal",
        gpt_available=True,
        deepseek_available=True,
    )

    assert route.primary_model == "deepseek-v4-pro"
    assert route.route_kind == "deepseek_assist"
    assert route.can_degrade_to_deepseek_final is False


def test_job_record_expired_stuck_and_provider_cooldown() -> None:
    now = datetime(2026, 5, 24, 8, 0, tzinfo=timezone.utc)
    job = JobRecord(
        job_id="job-1",
        user_id="001",
        session_id="s1",
        worker_id="w1",
        lease_expires_at=now - timedelta(seconds=1),
        heartbeat_at=now - timedelta(minutes=5),
        state=JobState.RUNNING,
        provider="openai",
        model="gpt-5.5",
    )

    assert job.is_expired(now) is True
    assert job.is_stuck(now) is True
    assert should_cooldown_provider(
        consecutive_failures=2,
        last_failure_at=now - timedelta(minutes=1),
        now=now,
    )

    cooldown = ProviderCooldown(provider="openai", until=now + timedelta(minutes=2), reason="timeout")
    assert cooldown.is_active(now) is True


def test_retention_classifier_preserves_user_assets_and_recycles_only_runtime_artifacts() -> None:
    assert classify_artifact("user_message").category == "never_delete"
    assert classify_artifact("final_assistant_reply").action == "preserve"
    assert classify_artifact("personal_memory").category == "never_delete"

    trace = classify_artifact("handoff_draft", now=datetime(2026, 5, 24))
    assert trace.category == "recyclable"
    assert trace.action == "move_to_monthly_recycle_area"
    assert trace.monthly_bucket == "2026-05"

    recycle = classify_artifact("internal_trace", path=r"X:\willfate_workspace\shared-memory\accounts\回收区\x")
    assert recycle.category == "forbidden"
    assert recycle.action == "manual_only"


def test_audit_event_redacts_sensitive_payload_and_chains_hash() -> None:
    event1 = build_audit_event(
        event_type="security_decision",
        severity="warn",
        account_id="001",
        session_id="s1",
        action="memory_read",
        allowed=False,
        code="cross_account_access_denied",
        payload={"prompt": "我的完整隐私问题", "target_account_id": "002"},
        occurred_at=datetime(2026, 5, 24, tzinfo=timezone.utc),
    )
    event2 = build_audit_event(
        event_type="security_decision",
        severity="info",
        account_id="001",
        session_id="s1",
        action="feedback_create",
        allowed=True,
        code="allowed_account_scoped_action",
        payload={"reply": "完整回复内容", "rating": "bad"},
        prev_hash=event1.event_hash,
        occurred_at=datetime(2026, 5, 24, 0, 1, tzinfo=timezone.utc),
    )

    assert event1.payload["prompt"]["redacted"] is True  # type: ignore[index]
    assert "我的完整隐私问题" not in event1.to_json_line()
    assert event2.prev_hash == event1.event_hash
    assert event2.event_hash
