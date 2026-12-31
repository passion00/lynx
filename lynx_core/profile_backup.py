"""Single-file encrypted snapshots. No archive filenames or extraction paths to trust."""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import os
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from time import monotonic

from lynx_core.profile_storage import (
    DATABASE, MAX_HEADER, Profile, ProfileError, in_profile_storage, open_database, private_file, unwrap,
    validate_database, wrap,
)

MAGIC = b"LYNX-BACKUP-1\n"
_CHUNK = 1024 * 1024


def atomic_move(source: Path, destination: Path, *, exchange: bool = False, directory_fd: int = -100) -> None:
    """Linux renameat2 with RENAME_NOREPLACE or an explicit RENAME_EXCHANGE."""
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(directory_fd, os.fsencode(source), directory_fd, os.fsencode(destination),
              2 if exchange else 1):
        raise OSError(ctypes.get_errno(), "Could not publish storage.")


def sync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def snapshot(source, target) -> None:
    """SQLite's online backup API copies one consistent database, including WAL commits."""
    deadline = monotonic() + 180

    def check(status: int, remaining: int, total: int) -> None:
        if monotonic() > deadline:
            raise ProfileError("Backup timed out. Stop active work before retrying.")

    source.backup(target, pages=256, progress=check, sleep=0.05)


def archive_path(path: Path, root: Path) -> Path:
    if (not path.is_absolute() or ".." in path.parts or not path.name
            or path.parent.resolve(strict=True) != path.parent
            or path.is_relative_to(root / "profiles") or in_profile_storage(path)
            or path.suffix.lower() != ".lynx"):
        raise ProfileError("Choose an absolute .lynx file outside profile storage without links.")
    return path


def storage_stamp(path: Path) -> tuple[int, ...]:
    """Bind publication to the identity and modification times of a checked file."""
    private_file(path)
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def write_backup(source, profile: Profile, password: str, destination: Path, *,
                 legacy_snapshots: dict[str, bytes] | None = None) -> None:
    if destination.exists() or destination.is_symlink():
        raise ProfileError("Choose a new backup filename. Existing files are never replaced.")
    with tempfile.TemporaryDirectory(prefix=".lynx-backup-", dir=destination.parent) as temp:
        snapshot_path = Path(temp) / DATABASE
        key = os.urandom(32)
        with closing(open_database(snapshot_path, key, create=True)) as target:
            snapshot(source, target)
            if legacy_snapshots is not None:
                # Preserve original SQLite pages only in the protected migration
                # archive. Even an installation with no database needs an
                # archive distinct from an ordinary backup of the live vault.
                with target:
                    proof = target.execute("SELECT content FROM lynx_objects WHERE category='legacy_cleanup' "
                                           "AND name='manifest'").fetchone()
                    if not proof:
                        raise ProfileError("Cannot create a migration archive without the inventory proof.")
                    target.execute("INSERT INTO lynx_objects VALUES('legacy_archive','inventory',?)",
                                   (hashlib.sha256(proof[0]).digest(),))
                    target.executemany("INSERT INTO lynx_objects VALUES('legacy_snapshot',?,?)",
                                       list(legacy_snapshots.items()))
            validate_database(target, profile.identifier)
            target.execute("PRAGMA journal_mode=DELETE")
        with snapshot_path.open("rb") as data:
            digest = hashlib.file_digest(data, "sha256").digest()
            header = wrap(profile, password, key, digest=digest)
            data.seek(0)
            packed = Path(temp) / "archive"
            with os.fdopen(os.open(packed, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as out:
                out.write(MAGIC + len(header).to_bytes(2, "big") + header)
                while chunk := data.read(_CHUNK):
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
        # A crash after publication must leave only one link to the archive.
        atomic_move(packed, destination)
        sync_directory(destination.parent)


@contextmanager
def read_backup(path: Path, password: str, private: Path) -> Iterator[tuple[Profile, object]]:
    """Authenticate a bounded header, the exact ciphertext, pages and identity before import."""
    private_file(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        if src.read(len(MAGIC)) != MAGIC:
            raise ProfileError("Invalid backup format.")
        size = int.from_bytes(src.read(2), "big")
        if not 0 < size <= MAX_HEADER:
            raise ProfileError("Invalid backup header.")
        profile, key, expected = unwrap(src.read(size), password, backup=True)
        with tempfile.TemporaryDirectory(prefix=".lynx-restore-", dir=private) as temp:
            copy = Path(temp) / DATABASE
            digest = hashlib.sha256()
            with copy.open("xb") as target:
                while chunk := src.read(_CHUNK):
                    digest.update(chunk)
                    target.write(chunk)
            if not hmac.compare_digest(digest.digest(), expected):
                raise ProfileError("Backup integrity check failed. No profile restored.")
            with closing(open_database(copy, key)) as verified:
                if validate_database(verified, profile.identifier) == "guest":
                    raise ProfileError("A guest session cannot be restored.")
                yield profile, verified
