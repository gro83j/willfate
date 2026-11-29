from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


NEVER_DELETE_KINDS = {
    "user_message",
    "final_assistant_reply",
    "upload",
    "ocr_result",
    "personal_memory",
    "profile",
    "official_report",
    "report",
    "conversation_history",
}
RECYCLABLE_KINDS = {
    "internal_trace",
    "handoff_draft",
    "handoff_package_draft",
    "scheduler_log",
    "dispatch_log",
    "retry_log",
    "worker_temp_dir",
    "transient_cache",
    "model_runtime_trace",
}
FORBIDDEN_KINDS = {"recycle_bin", "shared_skill", "shared_knowledge", "global_prompt"}


@dataclass(frozen=True)
class RetentionDecision:
    resource_kind: str
    category: str
    action: str
    reason: str
    monthly_bucket: str | None = None


def monthly_recycle_bucket(now: datetime | None = None) -> str:
    now = now or datetime.now()
    return f"{now.year:04d}-{now.month:02d}"


def classify_artifact(
    resource_kind: str,
    *,
    path: str | Path | None = None,
    now: datetime | None = None,
) -> RetentionDecision:
    kind = resource_kind.strip().lower()
    path_text = str(path or "")
    if "回收区" in path_text:
        return RetentionDecision(
            resource_kind=kind,
            category="forbidden",
            action="manual_only",
            reason="recycle area is only for administrator-managed cleanup",
        )
    if kind in NEVER_DELETE_KINDS:
        return RetentionDecision(
            resource_kind=kind,
            category="never_delete",
            action="preserve",
            reason="user privacy, final answer, memory, profile, upload, OCR, or report must be retained",
        )
    if kind in RECYCLABLE_KINDS:
        return RetentionDecision(
            resource_kind=kind,
            category="recyclable",
            action="move_to_monthly_recycle_area",
            reason="internal transient runtime artifact; do not delete user assets",
            monthly_bucket=monthly_recycle_bucket(now),
        )
    if kind in FORBIDDEN_KINDS:
        return RetentionDecision(
            resource_kind=kind,
            category="forbidden",
            action="deny_web_mutation",
            reason="shared/global assets are not mutable from user web sessions",
        )
    return RetentionDecision(
        resource_kind=kind,
        category="review_required",
        action="hold",
        reason="unknown artifact kind requires explicit administrator classification",
    )
