"""Additional read-only boundary for explicitly selected document collections."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from lynx_core.isolated import DOCUMENT_TYPES, MAX_BYTES
from lynx_core.model_http import Cancellation
from lynx_core.paths import DATA_DIR, PROJECT_ROOT
from lynx_core.permission_manager import PermissionKind, PermissionManager
from lynx_core.turn_types import FailureKind, TurnFailure

MAX_FILES = 500
MAX_ENTRIES = 5000
_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_CREDENTIAL = re.compile(
    r"(?:^|[._ -])(?:credentials?|secrets?|passwords?|passwd|tokens?|private[-_ ]?key|"
    r"api[-_ ]?keys?|access[-_ ]?keys?|id_(?:rsa|dsa|ecdsa|ed25519)|auth|cookies?|netrc|"
    r"keyring|kubeconfig|oauth|service[-_ ]?account)(?:[._ -]|$)", re.I
)
_INTERNAL = {"venv", "virtualenv", "__pycache__", "site-packages", "node_modules"}


def denied(message: str = "Access denied by document policy.") -> TurnFailure:
    return TurnFailure(FailureKind.DENIED, message)


def unavailable() -> TurnFailure:
    return TurnFailure(FailureKind.STALE, "Source unavailable or changed. Refresh Sources.")


def document_names_allowed(parts: tuple[str, ...]) -> bool:
    return not any(part.startswith(".") or part.lower() in _INTERNAL or not part.isprintable()
                   or "\\" in part or _CREDENTIAL.search(part) for part in parts)


@dataclass(frozen=True)
class Root:
    path: Path = field(repr=False)
    directory: bool
    identity: str

    def target(self, relative: str) -> Path:
        name = Path(relative)
        if not relative or name.is_absolute() or ".." in name.parts or "." == relative:
            raise denied()
        if self.directory:
            return self.path / name
        if name != Path(self.path.name):
            raise denied()
        return self.path


@dataclass(frozen=True)
class Entry:
    relative: str = field(repr=False)
    stamp: str = ""
    reason: str = ""


@dataclass(frozen=True)
class Snapshot:
    body: bytes = field(repr=False)
    stamp: str
    digest: str


def _identity(info: os.stat_result) -> str:
    return f"{info.st_dev}:{info.st_ino}"


def _stamp(info: os.stat_result) -> str:
    return f"{_identity(info)}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def _validate(info: os.stat_result, path: Path) -> None:
    if stat.S_ISDIR(info.st_mode):
        return
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise denied("Only regular, unlinked files are allowed.")
    if path.suffix.lower()[1:] not in DOCUMENT_TYPES:
        raise TurnFailure(FailureKind.UNSUPPORTED, "Only TXT, Markdown, PDF and DOCX are supported.")
    if info.st_size > MAX_BYTES:
        raise TurnFailure(FailureKind.LIMIT, "File exceeds 10 MiB.")


class DocumentAccess:
    def __init__(self, manager: PermissionManager, profile: Path = DATA_DIR):
        self.manager = manager
        self.private = (profile.resolve(), DATA_DIR, PROJECT_ROOT / "data",
                        manager.home_dir / "lynx" / "data")

    def _policy(self, path: Path) -> None:
        if (not path.is_absolute() or ".." in path.parts or not path.name
                or self.manager.home_dir.is_relative_to(path)
                or any(path.is_relative_to(directory) for directory in self.private)):
            raise denied("Choose a project below your home, outside private Lynx storage.")
        # HOME itself may live beneath a hidden directory. Apply the name
        # filter to everything below the home boundary, including parents of
        # the selection. External volumes have no such boundary before /.
        home = self.manager.home_dir
        parts = path.relative_to(home).parts if path.is_relative_to(home) else path.parts[1:]
        if not document_names_allowed(parts):
            raise denied("Hidden, credential and environment paths are excluded.")

    @contextmanager
    def _open(
        self, path: Path, operation: str, root: Root | None = None
    ) -> Iterator[tuple[int, os.stat_result]]:
        """Audit each use and walk from / without following any path component."""
        try:
            decision = self.manager.check(PermissionKind.READ, path, operation)
        except (OSError, RuntimeError, ValueError) as error:
            raise denied() from error
        status = "failed"
        descriptor = None
        try:
            self._policy(path)
            if not decision.allowed or decision.resolved_target != path:
                raise denied("Permission denied or symbolic link.")
            if root and not (path == root.path or root.directory and path.is_relative_to(root.path)):
                raise denied()
            descriptor = os.open("/", _FLAGS | os.O_DIRECTORY)
            for index, part in enumerate(path.parts[1:], 1):
                last = index == len(path.parts) - 1
                before = os.stat(part, dir_fd=descriptor, follow_symlinks=False)
                if not stat.S_ISDIR(before.st_mode):
                    if not last:
                        raise denied("Linked or invalid directory.")
                    _validate(before, path)
                flags = _FLAGS if last else _FLAGS | os.O_DIRECTORY
                new = os.open(part, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = new
                info = os.fstat(descriptor)
                if _identity(before) != _identity(info):
                    raise unavailable()
                if root and root.directory and index == len(root.path.parts) - 1:
                    if _identity(info) != root.identity:
                        raise unavailable()
                if stat.S_ISDIR(info.st_mode):
                    try:
                        os.stat("pyvenv.cfg", dir_fd=descriptor, follow_symlinks=False)
                    except FileNotFoundError:
                        pass
                    else:
                        raise denied("Virtual environments are excluded.")
            _validate(info, path)
            yield descriptor, info
            status = "success"
        except (OSError, ValueError) as error:
            raise unavailable() from error
        finally:
            if descriptor is not None:
                os.close(descriptor)
            self.manager.record_outcome(decision, status)

    def select(self, path: Path) -> Root:
        if not path.is_absolute() or ".." in path.parts:
            raise denied("Choose an absolute path without traversal.")
        with self._open(path, "document_select") as (_, info):
            return Root(path, stat.S_ISDIR(info.st_mode), _identity(info))

    def discover(self, root: Root, cancel: Cancellation) -> Iterator[Entry]:
        """Bound the traversal itself, including skipped directories and files."""
        pending = [root.path]
        files = visited = 0
        while pending:
            cancel.check()
            path = pending.pop()
            relative = str(path.relative_to(root.path)) if root.directory else path.name
            try:
                with self._open(path, "document_discover", root) as (fd, info):
                    if stat.S_ISDIR(info.st_mode):
                        if not root.directory:
                            raise unavailable()
                        children = []
                        with os.scandir(fd) as entries:
                            for item in entries:
                                cancel.check()
                                if visited >= MAX_ENTRIES:
                                    break
                                visited += 1
                                children.append(path / item.name)
                        pending.extend(sorted(children, reverse=True))
                        continue
                    stamp = _stamp(info)
                if files >= MAX_FILES:
                    yield Entry(relative, reason=f"Collection limit of {MAX_FILES} files.")
                    continue
                files += 1
                yield Entry(relative, stamp)
            except TurnFailure as error:
                yield Entry(relative, reason=str(error))
        if visited >= MAX_ENTRIES:
            yield Entry("", reason=f"Discovery stopped at {MAX_ENTRIES} entries.")

    def read(
        self, root: Root, relative: str, cancel: Cancellation, *, expected: str = "",
        operation: str = "document_read",
    ) -> Snapshot:
        path = root.target(relative)
        cancel.check()
        with self._open(path, operation, root) as (fd, info):
            stamp = _stamp(info)
            if not stat.S_ISREG(info.st_mode) or expected and stamp != expected:
                raise unavailable()
            data = bytearray()
            while len(data) <= MAX_BYTES:
                cancel.check()
                block = os.read(fd, min(65536, MAX_BYTES + 1 - len(data)))
                if not block:
                    break
                data.extend(block)
            if (len(data) != info.st_size or _stamp(os.fstat(fd)) != stamp
                    or _stamp(path.stat(follow_symlinks=False)) != stamp):
                raise unavailable()
            return Snapshot(bytes(data), stamp, hashlib.sha256(data).hexdigest())
