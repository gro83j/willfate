from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import re

from .config import default_home_dir


ACCOUNT_ID_PATTERN = re.compile(r"^(?:primary|local|00[1-9]|010)$")
VALID_ACCOUNT_IDS = ("primary", "local", *(f"{i:03d}" for i in range(1, 11)))
DEFAULT_ACCOUNTS_ROOT = Path(
    os.getenv("DESTINY_ACCOUNTS_ROOT", str(default_home_dir() / "memory_store" / "accounts"))
).expanduser()
RECYCLE_DIR_NAME = "回收区"


class AccountAssetError(ValueError):
    """Raised when an account asset path is outside the supported boundary."""


@dataclass(frozen=True)
class AccountAssets:
    account_id: str
    root: Path
    memory: Path
    logs: Path
    traces: Path
    snapshots: Path
    uploads: Path
    self_improving: Path
    feedback: Path
    handoff: Path
    temp: Path
    cache: Path

    def as_dict(self) -> dict[str, str]:
        return {
            "account_id": self.account_id,
            "root": str(self.root),
            "memory": str(self.memory),
            "logs": str(self.logs),
            "traces": str(self.traces),
            "snapshots": str(self.snapshots),
            "uploads": str(self.uploads),
            "self_improving": str(self.self_improving),
            "feedback": str(self.feedback),
            "handoff": str(self.handoff),
            "temp": str(self.temp),
            "cache": str(self.cache),
        }


class AccountAssetResolver:
    """Resolve per-account storage without accepting arbitrary local paths."""

    AREAS = {
        "memory": "memory",
        "logs": "logs",
        "traces": "traces",
        "snapshots": "snapshots",
        "uploads": "uploads",
        "self_improving": "self-improving",
        "feedback": "feedback",
        "handoff": "handoff",
        "temp": "temp",
        "cache": "cache",
    }

    def __init__(self, accounts_root: Path | str | None = None) -> None:
        resolved_default = Path(
            os.getenv("DESTINY_ACCOUNTS_ROOT", str(default_home_dir() / "memory_store" / "accounts"))
        ).expanduser()
        self.accounts_root = Path(accounts_root) if accounts_root is not None else resolved_default
        self._accounts_root_resolved = self.accounts_root.resolve(strict=False)

    def validate_account_id(self, account_id: str) -> str:
        if account_id not in VALID_ACCOUNT_IDS or not ACCOUNT_ID_PATTERN.fullmatch(account_id):
            raise AccountAssetError(f"unsupported_account:{account_id!r}")
        return account_id

    def assets_for(self, account_id: str, *, create: bool = False) -> AccountAssets:
        account_id = self.validate_account_id(account_id)
        root = self._resolve_under_root(self.accounts_root / account_id, self.accounts_root)
        if root.name == RECYCLE_DIR_NAME or RECYCLE_DIR_NAME in root.parts:
            raise AccountAssetError("recycle_area_is_not_an_account")
        assets = AccountAssets(
            account_id=account_id,
            root=root,
            memory=root / self.AREAS["memory"],
            logs=root / self.AREAS["logs"],
            traces=root / self.AREAS["traces"],
            snapshots=root / self.AREAS["snapshots"],
            uploads=root / self.AREAS["uploads"],
            self_improving=root / self.AREAS["self_improving"],
            feedback=root / self.AREAS["feedback"],
            handoff=root / self.AREAS["handoff"],
            temp=root / self.AREAS["temp"],
            cache=root / self.AREAS["cache"],
        )
        if create:
            for path in assets.as_dict().values():
                if path != account_id:
                    Path(path).mkdir(parents=True, exist_ok=True)
        return assets

    def resolve_area_path(
        self,
        account_id: str,
        area: str,
        relative_path: str | Path = "",
        *,
        create_parent: bool = False,
    ) -> Path:
        if area not in self.AREAS:
            raise AccountAssetError(f"unsupported_area:{area!r}")
        if self._is_absolute_local_path(relative_path):
            raise AccountAssetError("absolute_paths_are_not_allowed")
        if self._contains_recycle_part(relative_path):
            raise AccountAssetError("recycle_area_is_forbidden")

        assets = self.assets_for(account_id)
        area_root = getattr(assets, area)
        relative = Path(relative_path)
        candidate = area_root / relative
        resolved = self._resolve_under_root(candidate, area_root)
        self._assert_no_existing_parent_escapes(resolved, assets.root)
        if create_parent:
            resolved.parent.mkdir(parents=True, exist_ok=True)
        return resolved

    def is_within_account(self, account_id: str, path: str | Path) -> bool:
        try:
            assets = self.assets_for(account_id)
            resolved = Path(path).resolve(strict=False)
            return self._is_relative_to(resolved, assets.root)
        except (OSError, AccountAssetError):
            return False

    def _resolve_under_root(self, candidate: Path, root: Path) -> Path:
        if self._contains_recycle_part(candidate):
            raise AccountAssetError("recycle_area_is_forbidden")
        resolved_candidate = candidate.resolve(strict=False)
        resolved_root = root.resolve(strict=False)
        if not self._is_relative_to(resolved_candidate, resolved_root):
            raise AccountAssetError("path_escapes_account_root")
        return resolved_candidate

    def _assert_no_existing_parent_escapes(self, path: Path, account_root: Path) -> None:
        resolved_account_root = account_root.resolve(strict=False)
        current = path
        existing_parents: list[Path] = []
        while current != current.parent:
            existing_parents.append(current)
            if current == resolved_account_root:
                break
            current = current.parent
        for parent in reversed(existing_parents):
            if not parent.exists():
                continue
            resolved_parent = parent.resolve(strict=True)
            if not self._is_relative_to(resolved_parent, resolved_account_root):
                raise AccountAssetError("symlink_or_junction_escapes_account_root")

    @staticmethod
    def _is_relative_to(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False

    @staticmethod
    def _contains_recycle_part(path: str | Path) -> bool:
        return RECYCLE_DIR_NAME in Path(path).parts

    @staticmethod
    def _is_absolute_local_path(path: str | Path) -> bool:
        raw = str(path).strip()
        if not raw:
            return False
        parsed = Path(raw)
        if parsed.is_absolute():
            return True
        return bool(re.match(r"^[A-Za-z]:[\\/]", raw))
