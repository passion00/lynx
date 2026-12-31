"""Bounded inventory of explicitly selected legacy storage. Never follow a stored path."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from lynx_core.paths import PROJECT_ROOT
from lynx_core.profile_storage import ProfileError, in_profile_storage

DATABASES = ("lynx.db", "sources/index.sqlite3")
CHANGED = "Legacy data changed. Close the old client and review the inventory again."
_UNSAFE = "Unsafe legacy path. Use local folders and regular files without links or traversal."
_UNEXPECTED = "Unexpected legacy file or directory. Preserve the originals and review the data folder."
_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
_LIMIT = 64 * 1024 * 1024
_SIDECARS = ("-wal", "-shm", "-journal")
_SEPARATE = {"profiles", "backups", "models", "voices"}
_DATA_FILES = {"settings.json", "permission_audit.jsonl"}
_FOLDERS = {"appearance", "attachments", "notes", "sources"}


@contextmanager
def directory(path: Path) -> Iterator[int]:
    """Pin the parent chain for each operation, including across directory replacement."""
    if (not path.is_absolute() or ".." in path.parts or in_profile_storage(path)
            or not str(path).isprintable() or path.anchor != "/"):
        raise ProfileError(_UNSAFE)
    fd = os.open("/", _DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, _DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    except (NotADirectoryError, PermissionError):
        raise ProfileError(_UNSAFE) from None
    finally:
        os.close(fd)


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ProfileError(_UNSAFE)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True, repr=False)
class LegacyFile:
    name: str
    path: Path
    stamp: tuple[int, ...]

    @property
    def database_file(self) -> bool:
        return self.name in DATABASES or any(
            self.name == db + suffix for db in DATABASES for suffix in _SIDECARS
        )

    @property
    def object_key(self) -> tuple[str, str]:
        if self.name == "settings.json":
            return "settings", "desktop"
        if self.name == "permission_audit.jsonl":
            return "legacy", "audit"
        category, label = self.name.split("/", 1)
        return category, label

    @contextmanager
    def open(self, *, check_after: bool = True) -> Iterator[BinaryIO]:
        with directory(self.path.parent) as parent:
            fd = os.open(self.path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                self.check(os.fstat(fd))
                yield stream
                if check_after:
                    self.check(os.fstat(fd))

    def check(self, info: os.stat_result) -> None:
        current = _stamp(info)
        # SQLite changes shared-memory lock bytes while reading a WAL. They
        # carry no committed data. Still pin the identity and reject aliases.
        if self.database_file and self.name.endswith("-shm"):
            current = current[:2]
        if self.stamp != current:
            raise ProfileError(CHANGED)

    def digest(self) -> str:
        if self.database_file and self.name.endswith("-shm"):
            return "sqlite-locks"
        with self.open() as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def content(self, digest: str) -> bytes:
        with self.open() as stream:
            content = stream.read(_LIMIT + 1)
        if len(content) > _LIMIT or hashlib.sha256(content).hexdigest() != digest:
            raise ProfileError(CHANGED)
        return content


def _origin(base: Path, root: Path, project: Path, project_root: Path | None) -> str:
    """A filename or a matching audit count cannot identify an installation."""
    if base == project / "playground":
        return "project"
    if project_root is not None and base == project_root / "playground":
        return "identified"
    if root == project / "data" and base == root / "playground":
        return "data"
    return "suggested"


@dataclass(frozen=True, repr=False)
class LegacyInventory:
    root: Path
    project_root: Path | None
    files: tuple[LegacyFile, ...]
    playgrounds: tuple[Path, ...]
    directories: tuple[tuple[Path, int, int], ...]
    project: Path = PROJECT_ROOT
    unavailable: tuple[Path, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self.files)

    def origin(self, base: Path) -> str:
        return _origin(base, self.root, self.project, self.project_root)

    @property
    def needs_choice(self) -> bool:
        return (bool(self.unavailable) or len(self.playgrounds) > 1
                or any(self.origin(base) == "suggested" for base in self.playgrounds))

    def select(self, playground: Path | None, *, omit_playground: bool = False) -> tuple[LegacyFile, ...]:
        if omit_playground and playground is not None:
            raise ProfileError("Choose a playground or omit it, not both.")
        if self.needs_choice and playground is None and not omit_playground:
            raise ProfileError("Choose the original playground or explicitly leave playground files out.")
        if playground is not None and playground not in self.playgrounds:
            raise ProfileError("Choose a playground from the reviewed inventory.")
        selected = tuple(item for item in self.files if not item.name.startswith("playground/")
                         or not omit_playground and (playground is None or item.path.is_relative_to(playground)))
        if not selected:
            raise ProfileError("No legacy files selected.")
        return selected


def inventory(root: Path, project: Path, project_root: Path | None = None, *,
              moved: dict[Path, LegacyFile] | None = None) -> LegacyInventory:
    """List metadata only. Do not read chat contents, parse files or consult permission logs."""
    files = []
    playgrounds = []
    unavailable = []
    directories = []
    visited = set()
    budget = 10_000
    candidates = [project / "playground"]
    if project_root is not None:
        candidates.append(project_root / "playground")
    candidates.append(root / "playground")
    if root.name == "data":
        candidates.append(root.parent / "playground")

    def scan(base: Path, prefix: str) -> None:
        nonlocal budget
        with directory(base) as parent:
            identity = os.fstat(parent)
            key = identity.st_dev, identity.st_ino
            if key in visited or len(Path(prefix).parts) > 128:
                raise ProfileError(_UNSAFE)
            visited.add(key)
            directories.append((base, *key))
            with os.scandir(parent) as entries:
                for entry in entries:
                    budget -= 1
                    if budget < 0:
                        raise ProfileError("More than 10,000 legacy entries. Review the originals.")
                    label = entry.name
                    if not label.isprintable() or "\\" in label or label.strip() != label:
                        raise ProfileError(_UNSAFE)
                    path, name = base / label, prefix + label
                    info = entry.stat(follow_symlinks=False)
                    folder = stat.S_ISDIR(info.st_mode)
                    if stat.S_ISLNK(info.st_mode):
                        raise ProfileError(_UNSAFE)
                    # Only the in-flight cleanup supplies this map. A hidden
                    # file from any earlier attempt is an unexpected input.
                    if moved and path in moved:
                        original = moved[path]
                        if original.path.parent != base or _stamp(info)[:4] != original.stamp[:4]:
                            raise ProfileError(CHANGED)
                        files.append(original)
                        continue
                    if not prefix and label in _SEPARATE | {"playground"}:
                        if not folder:
                            raise ProfileError(_UNEXPECTED)
                        continue
                    if folder:
                        if (not prefix and label not in _FOLDERS) or prefix in ("appearance/", "sources/"):
                            raise ProfileError(_UNEXPECTED)
                        scan(path, name + "/")
                        continue
                    stamp = _stamp(info)
                    item = LegacyFile(name, path, stamp)
                    if item.database_file:
                        if name.endswith("-journal"):
                            raise ProfileError("Close the old client and resolve its rollback journal first.")
                        if name.endswith("-shm"):
                            item = LegacyFile(name, path, stamp[:2])
                    elif (not prefix and name not in _DATA_FILES or prefix == "sources/"
                          or prefix == "appearance/" and name != "appearance/wallpaper.webp"
                          or path.suffix.lower() == ".lynx" or label.startswith(".lynx-cleanup-")):
                        raise ProfileError(_UNEXPECTED)
                    elif info.st_size > _LIMIT:
                        raise ProfileError("A legacy file exceeds the 64 MiB import limit.")
                    files.append(item)

    scan(root, "")
    for base in dict.fromkeys(candidates):
        if (root.is_relative_to(base) or base.is_relative_to(root) and base != root / "playground"
                or in_profile_storage(base) or ".." in base.parts or not base.is_absolute()):
            raise ProfileError(_UNSAFE)
        manual = project_root is not None and base == project_root / "playground"
        suggested = _origin(base, root, project, project_root) == "suggested"
        start, folders = len(files), len(directories)
        try:
            try:
                with directory(base):
                    pass
            except FileNotFoundError:
                if manual:
                    raise ProfileError("The selected old project has no playground folder.") from None
                continue
            scan(base, "playground/")
        except (OSError, ProfileError):
            if not suggested:
                raise
            # An untrusted suggestion may itself be a link or contain
            # unreadable entries. Never offer a partial list for selection.
            del files[start:]
            del directories[folders:]
            unavailable.append(base)
            continue
        playgrounds.append(base)

    names = {item.name for item in files}
    for db in DATABASES:
        if db not in names and any(db + suffix in names for suffix in _SIDECARS):
            raise ProfileError("Legacy SQLite sidecars have no matching database.")
        if (db + "-wal" in names) != (db + "-shm" in names):
            raise ProfileError("Incomplete SQLite sidecars. Close the old client and use a consistent copy.")
    if not files and moved is None:
        raise ProfileError("No legacy data found.")
    return LegacyInventory(root, project_root, tuple(sorted(files, key=lambda item: str(item.path))),
                           tuple(playgrounds), tuple(sorted(directories)), project, tuple(unavailable))
