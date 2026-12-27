"""Central permission policy and audit logging for Lynx tools."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
import json
import logging
import os
from pathlib import Path
import threading
import uuid

from lynx_core.paths import DATA_DIR, PROJECT_ROOT


LOGGER = logging.getLogger(__name__)


class PermissionKind(str, Enum):
    """Filesystem permission categories understood by Lynx."""

    READ = "read"
    PLAYGROUND_WRITE = "playground_write"
    FILESYSTEM_WRITE = "filesystem_write"


@dataclass(frozen=True)
class PermissionDecision:
    """One permission decision, including its audit correlation identifier."""

    kind: PermissionKind
    operation: str
    resolved_target: Path
    allowed: bool
    reason: str
    audit_event_id: str
    audit_recorded: bool


class PermissionManager:
    """Resolve tool paths, enforce local policy, and audit activity."""

    def __init__(
        self,
        *,
        home_dir: Path | None = None,
        playground_dir: Path | None = None,
        audit_path: Path | None = None,
        blocked_roots: tuple[Path, ...] | None = None,
    ) -> None:
        self.home_dir = (home_dir or Path.home()).resolve(strict=False)
        project = self.home_dir / "lynx" if home_dir is not None else PROJECT_ROOT
        data = project / "data" if home_dir is not None else DATA_DIR
        # Keep the final component literal. A linked playground must not move
        # the root of write authority somewhere else.
        playground = playground_dir or project / "playground"
        self.playground_dir = playground.parent.resolve(strict=False) / playground.name
        self.audit_path = audit_path or data / "permission_audit.jsonl"
        self.blocked_roots = tuple(
            root.resolve(strict=False)
            for root in (
                blocked_roots
                or (Path("/proc"), Path("/sys"), Path("/dev"), Path("/run"))
            )
        )
        self.sensitive_roots = tuple(
            (self.home_dir / relative).resolve(strict=False)
            for relative in (
                ".ssh",
                ".gnupg",
                ".aws",
                ".config/gcloud",
                ".kube",
            )
        )
        self.sensitive_files = {
            (self.home_dir / ".netrc").resolve(strict=False),
            (self.home_dir / ".pypirc").resolve(strict=False),
        }
        self._audit_lock = threading.Lock()

    @staticmethod
    def _is_under(path: Path, base: Path) -> bool:
        try:
            path.relative_to(base)
            return True
        except ValueError:
            return False

    def _expand_and_resolve(self, target: str | Path) -> Path:
        text = str(target).strip().strip('"').strip("'")
        if text == "~":
            return self.home_dir
        if text.startswith("~/"):
            return (self.home_dir / text[2:]).resolve(strict=False)
        return Path(text).expanduser().resolve(strict=False)

    def _read_denial_reason(self, path: Path) -> str | None:
        for root in self.blocked_roots:
            if path == root or self._is_under(path, root):
                return f"special or virtual filesystem path is blocked: {path}"

        if path in self.sensitive_files:
            return f"sensitive credential file is blocked: {path}"

        for root in self.sensitive_roots:
            if path == root or self._is_under(path, root):
                return f"sensitive credential location is blocked: {path}"

        return None

    def is_read_path_permitted(self, target: str | Path) -> bool:
        """Return policy status without emitting an event, for search pruning."""

        try:
            path = self._expand_and_resolve(target)
        except (OSError, RuntimeError, ValueError):
            return False
        return self._read_denial_reason(path) is None

    def check(
        self,
        kind: PermissionKind,
        target: str | Path,
        operation: str,
    ) -> PermissionDecision:
        """Make and audit a permission decision."""

        cleaned_target = str(target).strip().strip('"').strip("'")
        original_target = Path(cleaned_target)
        if not cleaned_target:
            resolved = self.playground_dir if kind is PermissionKind.PLAYGROUND_WRITE else self.home_dir
            allowed = False
            reason = "no target path was provided"
        elif kind is PermissionKind.PLAYGROUND_WRITE:
            if original_target.is_absolute():
                resolved = original_target.resolve(strict=False)
                allowed = False
                reason = "playground output path must be relative"
            else:
                resolved = (self.playground_dir / original_target).resolve(strict=False)
                allowed = self._is_under(resolved, self.playground_dir)
                reason = (
                    "path is inside the playground"
                    if allowed
                    else "output path escapes the playground"
                )
        else:
            resolved = self._expand_and_resolve(target)
            if kind is PermissionKind.READ:
                denial_reason = self._read_denial_reason(resolved)
                allowed = denial_reason is None
                reason = denial_reason or "read access is allowed"
            else:
                allowed = False
                reason = "arbitrary filesystem writes are not permitted"

        decision = PermissionDecision(
            kind=kind,
            operation=operation,
            resolved_target=resolved,
            allowed=allowed,
            reason=reason,
            audit_event_id=uuid.uuid4().hex,
            audit_recorded=False,
        )

        try:
            self._write_event(decision, event="decision")
            return replace(decision, audit_recorded=True)
        except OSError as error:
            LOGGER.warning("Could not write Lynx permission audit event (%s)", type(error).__name__)
            if kind is not PermissionKind.READ and allowed:
                return replace(
                    decision,
                    allowed=False,
                    reason=f"permission audit unavailable; write denied: {error}",
                )
            return decision

    def record_outcome(
        self,
        decision: PermissionDecision,
        status: str,
        detail: str | None = None,
    ) -> None:
        """Append the outcome associated with an audited decision."""

        if not decision.audit_recorded:
            return
        try:
            self._write_event(decision, event="outcome", status=status, detail=detail)
        except OSError as error:
            LOGGER.warning("Could not write Lynx permission outcome event (%s)", type(error).__name__)

    def _write_event(
        self,
        decision: PermissionDecision,
        *,
        event: str,
        status: str | None = None,
        detail: str | None = None,
    ) -> None:
        record: dict[str, object] = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event_id": decision.audit_event_id,
            "event": event,
            "permission": decision.kind.value,
            "operation": decision.operation,
            "allowed": decision.allowed,
            "reason": decision.reason.split(":", 1)[0],
        }
        if status is not None:
            record["status"] = status
        if detail is not None:
            record["detail"] = detail

        encoded = (
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")

        with self._audit_lock:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(
                self.audit_path,
                os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                0o600,
            )
            try:
                os.fchmod(descriptor, 0o600)
                remaining = memoryview(encoded)
                while remaining:
                    written = os.write(descriptor, remaining)
                    if written == 0:
                        raise OSError("audit log write returned zero bytes")
                    remaining = remaining[written:]
            finally:
                os.close(descriptor)


_default_permission_manager: PermissionManager | None = None


def get_permission_manager() -> PermissionManager:
    """Return the process-wide default permission manager."""

    global _default_permission_manager
    if _default_permission_manager is None:
        _default_permission_manager = PermissionManager()
    return _default_permission_manager
