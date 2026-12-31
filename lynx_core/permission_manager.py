"""Central permission policy and audit logging for Lynx tools."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
import json
import logging
import os
import stat
from pathlib import Path
import threading
import uuid

from lynx_core.paths import DATA_DIR, PROJECT_ROOT
from lynx_core.profile_storage import active_session, in_profile_storage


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
        self.session = active_session()
        self.standalone = home_dir is not None or audit_path is not None or playground_dir is not None
        self.private_roots = {DATA_DIR, PROJECT_ROOT / "data", PROJECT_ROOT / "playground"}
        self.bindings = None
        playground = playground_dir or project / "playground"
        if self.session:
            from lynx_core.private_sources import SourceBindings

            base = self.session.directory
            self.private_roots.add(self.session.root)
            self.bindings = SourceBindings.load(self.session)
            self.bindings.roots.update((PROJECT_ROOT / "playground", self.session.root / "playground"))
            if self.session.root.name == "data":
                self.bindings.roots.add(self.session.root.parent / "playground")
            self.private_roots.update(self.bindings.roots)
            playground = (base or self.session.root / "profiles" / self.session.profile.identifier) / "playground"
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
        self._discovery = threading.local()

    @contextmanager
    def discovery_audit(self) -> Iterator[None]:
        """Group only read-only discovery metadata on this thread and in this profile."""
        if not self.session or getattr(self._discovery, "events", None) is not None:
            yield
            return
        self._discovery.events = []
        try:
            yield
        finally:
            events = self._discovery.events
            del self._discovery.events
            if events:
                try:
                    self.session.audit_batch(events)
                except OSError:
                    LOGGER.warning("Private discovery audit unavailable")

    @staticmethod
    def _is_under(path: Path, base: Path) -> bool:
        try:
            path.relative_to(base)
            return True
        except ValueError:
            return False

    def _expand_and_resolve(self, target: str | Path) -> Path:
        text = str(target).strip().strip('"').strip("'")
        if self.session and (text == "playground" or text.startswith("playground/")):
            return self.playground_dir / Path(text).relative_to("playground")
        if text == "~":
            return self.home_dir
        if text.startswith("~/"):
            return (self.home_dir / text[2:]).resolve(strict=False)
        if text.startswith("~") or not text.isprintable():
            raise ValueError("Invalid local path.")
        return Path(text).resolve(strict=False)

    def private_note(self, path: Path) -> str | None:
        if self.session and path.is_relative_to(self.playground_dir) and ".." not in path.parts:
            return path.relative_to(self.playground_dir).as_posix()
        return None

    def _read_denial_reason(self, path: Path, *, asset: str = "") -> str | None:
        if self.session is not active_session() or (self.session and self.session.closed):
            return "profile is locked"
        if ".." in path.parts:
            return "path traversal is blocked"
        if self.private_note(path) is not None:
            return "private note" if asset else None
        if self.session and not asset and not self.session.file_access.reads:
            return "external file reads are disabled for this profile"
        shared = bool(asset and self.session and any(
            path.is_relative_to(root / asset)
            for root in (DATA_DIR, PROJECT_ROOT / "data", self.session.root)
        ))
        if (not shared and any(path.is_relative_to(root) for root in self.private_roots)
                or path.suffix.lower() == ".lynx" or in_profile_storage(path)):
            return "private Lynx storage is blocked"
        try:
            info = path.stat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                return "linked file is blocked"
        except OSError:
            pass
        for root in self.blocked_roots:
            if path == root or self._is_under(path, root):
                return f"special or virtual filesystem path is blocked: {path}"

        if path in self.sensitive_files:
            return f"sensitive credential file is blocked: {path}"

        for root in self.sensitive_roots:
            if path == root or self._is_under(path, root):
                return f"sensitive credential location is blocked: {path}"

        return None

    def permits_asset(self, target: Path, directory: str) -> bool:
        """Model and voice data can be shared. Never treat a vault or note as an asset."""
        if directory not in {"models", "voices"} or ".." in target.parts:
            return False
        try:
            resolved = target.expanduser().resolve(strict=False)
            return self._read_denial_reason(resolved, asset=directory) is None
        except (OSError, RuntimeError, ValueError):
            return False

    def is_read_path_permitted(self, target: str | Path) -> bool:
        """Return policy status without emitting an event, for search pruning."""

        try:
            if self.session and ".." in Path(target).parts:
                return False
            return self._read_denial_reason(self._expand_and_resolve(target)) is None
        except (OSError, RuntimeError, ValueError):
            return False

    def _resolve(self, kind: PermissionKind, target: str | Path) -> tuple[Path, bool, str]:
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
                allowed = (self._is_under(resolved, self.playground_dir)
                           and ".." not in original_target.parts and original_target.name != ""
                           and "\\" not in cleaned_target and cleaned_target.isprintable()
                           and (not self.session or active_session() is self.session
                                and not self.session.closed and resolved == self.playground_dir / original_target))
                reason = (
                    "path is inside the playground"
                    if allowed
                    else "output path escapes the playground"
                )
        else:
            resolved = self._expand_and_resolve(target)
            if kind is PermissionKind.READ:
                denial_reason = self._read_denial_reason(resolved)
                if self.session and ".." in original_target.parts:
                    denial_reason = "path traversal is blocked"
                allowed = denial_reason is None
                reason = denial_reason or "read access is allowed"
            else:
                allowed = False
                reason = "arbitrary filesystem writes are not permitted"

        return resolved, allowed, reason

    def check(
        self,
        kind: PermissionKind,
        target: str | Path,
        operation: str,
    ) -> PermissionDecision:
        """Deny malformed or unresolvable targets before attempting any file operation."""
        try:
            resolved, allowed, reason = self._resolve(kind, target)
        except (ValueError, RuntimeError, OSError):
            resolved, allowed, reason = self.home_dir, False, "invalid local path"
        if self.session and kind == PermissionKind.PLAYGROUND_WRITE and not self.session.file_access.writes:
            allowed = False
            reason = "new private notes are disabled for this profile"
        if (self.session is not active_session()
                or not self.session and not self.standalone
                or self.session and self.session.closed):
            allowed = False
            reason = "profile is locked"

        decision = PermissionDecision(
            kind=kind,
            operation=operation,
            resolved_target=resolved,
            allowed=allowed,
            reason=reason,
            audit_event_id=uuid.uuid4().hex,
            audit_recorded=False,
        )

        if reason == "profile is locked":
            return decision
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

        if self.session:
            pending = getattr(self._discovery, "events", None)
            if (pending is not None and decision.kind == PermissionKind.READ
                    and decision.operation == "document_discover"):
                pending.append(encoded)
                if len(pending) >= 128:
                    self._discovery.events = []
                    self.session.audit_batch(pending)
            else:
                # Writes always require their synchronous decision record.
                self.session.audit(encoded)
            return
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

    if session := active_session():
        if session.permissions is None:
            session.permissions = PermissionManager()
        return session.permissions
    global _default_permission_manager
    if _default_permission_manager is None:
        _default_permission_manager = PermissionManager()
    return _default_permission_manager
