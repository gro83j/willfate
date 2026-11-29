from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

from .account_assets import (
    AccountAssetError,
    AccountAssetResolver,
    RECYCLE_DIR_NAME,
)


DENIED_WEB_ACTIONS = {
    "shell",
    "powershell",
    "python",
    "subprocess",
    "file_read",
    "file_write",
    "file_delete",
    "file_move",
    "directory_list",
    "directory_explore",
    "path_probe",
    "image_generate",
    "image_write",
    "image_generate_to_disk",
    "snapshot_export",
    "pre_upgrade_snapshot",
    "ingest_books",
    "ask_with_local_image",
}
ALLOWED_WEB_ACTIONS = {
    "memory_read",
    "memory_search",
    "memory_upsert",
    "memory_delete",
    "feedback_create",
    "feedback_read",
    "feedback_update",
    "feedback_delete",
    "self_improving_feedback",
}
ACTION_RESOURCE_KIND = {
    "memory_read": "memory",
    "memory_search": "memory",
    "memory_upsert": "memory",
    "memory_delete": "memory",
    "feedback_create": "feedback",
    "feedback_read": "feedback",
    "feedback_update": "feedback",
    "feedback_delete": "feedback",
    "self_improving_feedback": "self_improving",
}
LOCAL_DRIVE_PATTERN = re.compile(r"^[A-Za-z]:[\\/]")
ACCOUNT_IN_PATH_PATTERN = re.compile(r"(?:^|[\\/])accounts[\\/](00[1-9]|010)(?:[\\/]|$)", re.I)


@dataclass(frozen=True)
class GuardDecision:
    allowed: bool
    code: str
    message: str
    action: str
    account_id: str | None = None
    resource_kind: str | None = None
    sanitized_target: str | None = None
    details: dict[str, str] = field(default_factory=dict)

    @classmethod
    def allow(
        cls,
        *,
        action: str,
        account_id: str,
        resource_kind: str,
        sanitized_target: str | None = None,
    ) -> "GuardDecision":
        return cls(
            allowed=True,
            code="allowed_account_scoped_action",
            message="allowed account-scoped memory or feedback action",
            action=action,
            account_id=account_id,
            resource_kind=resource_kind,
            sanitized_target=sanitized_target,
        )

    @classmethod
    def deny(
        cls,
        *,
        code: str,
        message: str,
        action: str,
        account_id: str | None = None,
        resource_kind: str | None = None,
        sanitized_target: str | None = None,
        details: dict[str, str] | None = None,
    ) -> "GuardDecision":
        return cls(
            allowed=False,
            code=code,
            message=message,
            action=action,
            account_id=account_id,
            resource_kind=resource_kind,
            sanitized_target=sanitized_target,
            details=details or {},
        )


class ResourceGuard:
    """Policy gate for web-originated actions.

    The web surface is intentionally logical: users may mutate their own memory
    and feedback records, but they cannot request arbitrary local paths.
    """

    def __init__(self, resolver: AccountAssetResolver | None = None) -> None:
        self.resolver = resolver or AccountAssetResolver()

    def check_web_action(
        self,
        *,
        action: str,
        account_id: str,
        resource_kind: str | None = None,
        target: str | Path | None = None,
        target_account_id: str | None = None,
    ) -> GuardDecision:
        action = action.strip().lower()
        resource_kind = (resource_kind or ACTION_RESOURCE_KIND.get(action) or "").strip().lower()

        try:
            self.resolver.validate_account_id(account_id)
        except AccountAssetError as exc:
            return GuardDecision.deny(
                code="invalid_account",
                message=str(exc),
                action=action,
                account_id=account_id,
                resource_kind=resource_kind or None,
            )

        if target_account_id and target_account_id != account_id:
            return GuardDecision.deny(
                code="cross_account_access_denied",
                message="web actions cannot access another account namespace",
                action=action,
                account_id=account_id,
                resource_kind=resource_kind or None,
                details={"target_account_id": target_account_id},
            )

        if action in DENIED_WEB_ACTIONS:
            return GuardDecision.deny(
                code="web_action_forbidden",
                message="web users cannot invoke local file, shell, image, or maintenance actions",
                action=action,
                account_id=account_id,
                resource_kind=resource_kind or None,
            )

        target_denial = self._deny_target_if_unsafe(
            action=action,
            account_id=account_id,
            resource_kind=resource_kind,
            target=target,
        )
        if target_denial:
            return target_denial

        if action not in ALLOWED_WEB_ACTIONS:
            return GuardDecision.deny(
                code="unknown_web_action_denied",
                message="web action is not in the account-scoped allowlist",
                action=action,
                account_id=account_id,
                resource_kind=resource_kind or None,
            )

        expected_kind = ACTION_RESOURCE_KIND[action]
        if resource_kind != expected_kind:
            return GuardDecision.deny(
                code="resource_kind_mismatch",
                message="action is only allowed for its account-scoped resource kind",
                action=action,
                account_id=account_id,
                resource_kind=resource_kind or None,
                details={"expected_resource_kind": expected_kind},
            )

        return GuardDecision.allow(
            action=action,
            account_id=account_id,
            resource_kind=resource_kind,
            sanitized_target=self._sanitize_target(target),
        )

    def _deny_target_if_unsafe(
        self,
        *,
        action: str,
        account_id: str,
        resource_kind: str,
        target: str | Path | None,
    ) -> GuardDecision | None:
        if target is None:
            return None
        raw = str(target).strip()
        sanitized = self._sanitize_target(target)
        if not raw:
            return None
        if RECYCLE_DIR_NAME in Path(raw).parts or RECYCLE_DIR_NAME in raw:
            return GuardDecision.deny(
                code="recycle_area_denied",
                message="web users cannot access the recycle area",
                action=action,
                account_id=account_id,
                resource_kind=resource_kind or None,
                sanitized_target=sanitized,
            )
        if Path(raw).is_absolute() or LOCAL_DRIVE_PATTERN.match(raw):
            return GuardDecision.deny(
                code="local_absolute_path_denied",
                message="web users cannot submit C/D/E/F or other local absolute paths",
                action=action,
                account_id=account_id,
                resource_kind=resource_kind or None,
                sanitized_target=sanitized,
            )
        account_match = ACCOUNT_IN_PATH_PATTERN.search(raw)
        if account_match and account_match.group(1) != account_id:
            return GuardDecision.deny(
                code="cross_account_path_denied",
                message="target path references another account",
                action=action,
                account_id=account_id,
                resource_kind=resource_kind or None,
                sanitized_target=sanitized,
                details={"target_account_id": account_match.group(1)},
            )
        if resource_kind in {"memory", "feedback", "self_improving"}:
            try:
                area = "self_improving" if resource_kind == "self_improving" else resource_kind
                self.resolver.resolve_area_path(account_id, area, raw)
            except AccountAssetError as exc:
                return GuardDecision.deny(
                    code="unsafe_account_relative_path",
                    message=str(exc),
                    action=action,
                    account_id=account_id,
                    resource_kind=resource_kind,
                    sanitized_target=sanitized,
                )
        return None

    @staticmethod
    def _sanitize_target(target: str | Path | None) -> str | None:
        if target is None:
            return None
        raw = str(target)
        if len(raw) <= 96:
            return raw
        return raw[:48] + "...<redacted>..." + raw[-24:]
