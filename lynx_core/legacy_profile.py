"""Opt-in adoption and proof of complete, protected conversion. No discovery-time database reads."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import struct
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from lynx_core.database import LynxDatabase
from lynx_core.document_store import _SCHEMA
from lynx_core.legacy_database import LegacyDatabase, read_legacy_database
from lynx_core.legacy_inventory import CHANGED, DATABASES, LegacyFile, LegacyInventory, directory, inventory
from lynx_core.paths import PROJECT_ROOT
from lynx_core.private_sources import SourceBindings, bind_sources
from lynx_core.profile_backup import atomic_move
from lynx_core.profile_storage import DB_ERRORS, ProfileError, ProfileSession

_FORMAT = "lynx-legacy-042"
_PROOF = "No complete v0.4.2 migration proof. Keep the original files and the migration backup."
_RECOVERY = "Cleanup interrupted. Preserve remaining originals, hidden cleanup files and the verified backup."
MISSING_NOTES = (
    "The old audit is incomplete or shows more playground saves than files. "
    "Review the old project folder. If all available notes are listed, you can confirm "
    "a partial import. Cleanup will stay disabled."
)


def legacy_present(root: Path) -> bool:
    # Check only the names under the prepared data root. Never descend
    # through a possibly linked Sources directory while listing profiles.
    with os.scandir(root) as entries:
        return any(entry.name in {"lynx.db", "settings.json", "permission_audit.jsonl",
                                  "sources", "appearance", "attachments", "notes", "playground"}
                   for entry in entries)


def legacy_inventory(root: Path, project_root: Path | None = None) -> LegacyInventory:
    return inventory(root, PROJECT_ROOT, project_root)


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _lock_input(stream: BinaryIO, *, removing: bool = False) -> None:
    """Keep a writer from reserving SQLite's main file during immutable reads."""
    try:
        if removing:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Linux open-file-description locks survive other descriptors
        # closing. A whole-file read lock conflicts with SQLite's reserved
        # writer byte, even with BEGIN IMMEDIATE before a journal exists.
        fcntl.fcntl(stream, fcntl.F_OFD_SETLK,
                    struct.pack("@hhqqi4x", fcntl.F_RDLCK, os.SEEK_SET, 0, 0, 0))
    except (AttributeError, OSError):
        raise ProfileError("Cannot lock all legacy files. Stop writers and keep the originals.") from None


def _missing_notes(files: tuple[LegacyFile, ...]) -> bool:
    """The old path-free audit can warn about an omission, never locate a file."""
    audit = next((item for item in files if item.name == "permission_audit.jsonl"), None)
    if audit is None:
        return False
    available = sum(item.name.startswith("playground/") for item in files)
    pending: set[str] = set()
    with audit.open() as stream:
        while line := stream.readline(65537):
            if len(line) > 65536:
                return True
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                return True
            if not isinstance(entry, dict):
                return True
            if entry.get("operation") != "write_playground_file":
                continue
            # Both writers were create-only. A failed overwrite did not add
            # a file, but an allowed write with no outcome is inconclusive.
            event_id = entry.get("event_id")
            if not isinstance(event_id, str) or not event_id:
                return True
            if entry.get("event") == "decision":
                if entry.get("allowed") is False:
                    continue
                if entry.get("allowed") is not True or event_id in pending:
                    return True
                pending.add(event_id)
            elif entry.get("event") == "outcome" and event_id in pending:
                pending.remove(event_id)
                if entry.get("status") == "success":
                    available -= 1
                    if available < 0:
                        return True
                elif entry.get("status") != "failed":
                    return True
            else:
                return True
    return bool(pending)


def cleanup_supported(manifest: bytes) -> bool:
    """Older proofs cannot distinguish a guessed folder from an identified project."""
    try:
        proof = json.loads(manifest)
        if not isinstance(proof, dict) or proof.get("format") != _FORMAT:
            return False
        files = proof.get("files")
        return (proof.get("complete") is True and isinstance(files, dict) and bool(files)
                and isinstance(proof.get("snapshots"), dict)
                and isinstance(proof.get("locations"), dict) and isinstance(proof.get("sources"), str)
                and proof.get("selection") in ("none", "data", "project", "identified")
                and not any(db + suffix in files for db in DATABASES for suffix in ("-wal", "-shm")))
    except (TypeError, ValueError, RecursionError):
        return False


def _locations(review: LegacyInventory) -> dict:
    # These hashes can only reject a fresh, locally obtained inventory.
    # Never construct a path or select a folder from archived metadata.
    return {
        "project": _hash(os.fsencode(review.project)),
        "identified": _hash(os.fsencode(review.project_root)) if review.project_root else None,
        "roots": [[_hash(os.fsencode(path)), review.origin(path)] for path in review.playgrounds],
        "directories": [[_hash(os.fsencode(path)), device, inode]
                        for path, device, inode in review.directories],
    }


@dataclass(repr=False)
class Migration:
    review: LegacyInventory
    files: tuple[LegacyFile, ...]
    digests: dict[str, str]
    databases: dict[str, LegacyDatabase]
    snapshots: dict[str, bytes]
    missing_notes: bool
    selection: str
    sources: SourceBindings

    def manifest(self) -> bytes:
        # Bind roots, identities, committed data and independent snapshots.
        # Never use a path read from a manifest as filesystem authority.
        proof = {
            "format": _FORMAT,
            "complete": (not self.review.needs_choice and not self.missing_notes
                         and self.selection != "omitted" and not self.sources.incomplete),
            "selection": self.selection,
            "locations": _locations(self.review),
            "sources": _hash(self.sources.encode()),
            "files": {item.name: [_hash(os.fsencode(item.path)), item.stamp, self.digests[item.name]]
                      for item in self.files},
            "snapshots": {name: _hash(content) for name, content in self.snapshots.items()},
        }
        return json.dumps(proof, sort_keys=True, separators=(",", ":")).encode()

    def check(self) -> None:
        if (legacy_inventory(self.review.root, self.review.project_root) != self.review
                or any(item.digest() != self.digests[item.name] for item in self.files)):
            raise ProfileError(CHANGED)

    def verify(self, db, *, archive: bool = False, allow_new: bool = False) -> None:
        row = db.execute("SELECT content FROM lynx_objects WHERE category='legacy_cleanup' "
                         "AND name='manifest'").fetchone()
        if not row or row[0] != self.manifest():
            raise ProfileError(_PROOF)
        for database in self.databases.values():
            database.verify(db, allow_new=allow_new)
        binding = db.execute("SELECT content FROM lynx_objects WHERE category='legacy' "
                             "AND name='sources'").fetchone()
        if not binding or binding[0] != self.sources.encode():
            raise ProfileError(_PROOF)
        for item in self.files:
            if item.database_file:
                continue
            row = db.execute("SELECT content FROM lynx_objects WHERE category=? AND name=?",
                             item.object_key).fetchone()
            if not row or _hash(row[0]) != self.digests[item.name]:
                raise ProfileError("An imported file is missing or changed. Keep the originals.")
        if archive:
            seal = db.execute("SELECT content FROM lynx_objects WHERE category='legacy_archive' "
                              "AND name='inventory'").fetchone()
            if not seal or seal[0] != hashlib.sha256(self.manifest()).digest():
                raise ProfileError(_PROOF)
            stored = {r[0]: _hash(r[1]) for r in db.execute(
                "SELECT name,content FROM lynx_objects WHERE category='legacy_snapshot'"
            )}
            if stored.keys() != self.databases.keys() or stored != {
                name: _hash(content) for name, content in self.snapshots.items()
            }:
                raise ProfileError(_PROOF)


@contextmanager
def prepare_legacy(root: Path, review: LegacyInventory, playground: Path | None = None, *,
                   allow_missing_notes: bool = False, omit_playground: bool = False) -> Iterator[Migration]:
    """Preflight every input before staging anything. Keep both SQLite read snapshots pinned."""
    if review != legacy_inventory(root, review.project_root):
        raise ProfileError(CHANGED)
    files = review.select(playground, omit_playground=omit_playground)
    selection = "omitted" if omit_playground else "none"
    if review.playgrounds and not omit_playground:
        selection = review.origin(playground or review.playgrounds[0])
    missing_notes = _missing_notes(files)
    if missing_notes and allow_missing_notes is not True:
        raise ProfileError(MISSING_NOTES)
    with ExitStack() as stack:
        # A WAL reader uses SQLite's own snapshot protocol. For a quiescent
        # database, acquire the lock before even opening it for hashing.
        names = {item.name for item in files}
        for item in files:
            if item.name in DATABASES and item.name + "-wal" not in names:
                _lock_input(stack.enter_context(item.open(check_after=False)))
        digests = {item.name: item.digest() for item in files}
        databases = {}
        for item in files:
            if item.name in DATABASES:
                databases[item.name] = stack.enter_context(
                    read_legacy_database(item, wal=item.name + "-wal" in digests)
                )
            elif item.name == "settings.json":
                try:
                    if not isinstance(json.loads(item.content(digests[item.name])), dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    raise ProfileError("Invalid legacy preferences. Expected a JSON object.") from None
        # On cleanup, reconstruct the expected images from the checked
        # originals as well. The archive cannot supply its own expected hash.
        try:
            snapshots = {name: db.protected_copy() for name, db in databases.items()}
        except (OverflowError, MemoryError):
            raise ProfileError("Not enough memory for a complete legacy SQLite snapshot.") from None
        documents = databases.get("sources/index.sqlite3")
        sources = bind_sources(documents.source if documents else None, review, files, digests)
        migration = Migration(review, files, digests, databases, snapshots, missing_notes, selection, sources)
        migration.check()
        yield migration


def import_legacy(migration: Migration, db) -> None:
    LynxDatabase(connection=db, use_fts=False)
    db.executescript(_SCHEMA)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("PRAGMA defer_foreign_keys=ON")
            for database in migration.databases.values():
                database.copy_into(db)
            for item in migration.files:
                if not item.database_file:
                    content = item.content(migration.digests[item.name])
                    db.execute("INSERT INTO lynx_objects VALUES(?,?,?)", (*item.object_key, content))
            db.execute("INSERT INTO lynx_objects VALUES('legacy','sources',?)",
                       (migration.sources.encode(),))
            db.execute("INSERT INTO lynx_objects VALUES('legacy_cleanup','manifest',?)",
                       (migration.manifest(),))
            migration.verify(db)
    except DB_ERRORS:
        raise ProfileError("Unsupported legacy values or references. The schema cannot round-trip safely.") from None
    # Build the contentless index from verified data using only our own triggers.
    LynxDatabase(connection=db)
    migration.check()


@dataclass(repr=False)
class _Removal:
    item: LegacyFile
    parent: int
    stream: BinaryIO
    temporary: Path
    moved: bool = False
    removed: bool = False
    changed_at: int | None = None

    def move(self) -> None:
        source = Path(self.item.path.name)
        self.item.check(os.stat(source, dir_fd=self.parent, follow_symlinks=False))
        atomic_move(source, self.temporary, directory_fd=self.parent)
        self.moved = True
        self.changed_at = os.fstat(self.stream.fileno()).st_ctime_ns
        self.check_identity()

    def check_identity(self) -> None:
        info = os.stat(self.temporary, dir_fd=self.parent, follow_symlinks=False)
        if ((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != self.item.stamp[:4]
                or info.st_nlink != 1 or info.st_ctime_ns != self.changed_at):
            raise ProfileError(CHANGED)

    def check_bytes(self, digest: str) -> None:
        self.stream.seek(0)
        if hashlib.file_digest(self.stream, "sha256").hexdigest() != digest:
            raise ProfileError(CHANGED)
        info = os.fstat(self.stream.fileno())
        if ((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != self.item.stamp[:4]
                or info.st_nlink != int(not self.removed)):
            raise ProfileError(CHANGED)

    def rollback(self) -> None:
        if self.removed:
            # Even after an unlink the pinned descriptor still owns the bytes.
            # Recreate only a missing file, never overwrite a concurrent writer.
            self.stream.seek(0)
            flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_EXCL
            with os.fdopen(os.open(self.temporary, flags, 0o600, dir_fd=self.parent), "wb") as target:
                shutil.copyfileobj(self.stream, target)
                target.flush()
                os.fsync(target.fileno())
        if self.moved:
            atomic_move(self.temporary, Path(self.item.path.name), directory_fd=self.parent)


def _remove_verified(review: LegacyInventory, session: ProfileSession, backup,
                     check_backup: Callable[[], None]) -> None:
    """Lock each input before reopening any database. Roll back without replacing files."""
    with ExitStack() as stack:
        removals = []
        parents = {}
        for item in review.files:
            if item.path.parent not in parents:
                parents[item.path.parent] = stack.enter_context(directory(item.path.parent))
            parent = parents[item.path.parent]
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            stream = stack.enter_context(os.fdopen(os.open(item.path.name, flags, dir_fd=parent), "rb"))
            item.check(os.fstat(stream.fileno()))
            _lock_input(stream, removing=True)
            removals.append(_Removal(item, parent, stream, Path(".lynx-cleanup-" + uuid4().hex)))
        migration = stack.enter_context(prepare_legacy(review.root, review))
        migration.verify(backup, archive=True)
        migration.check()
        with closing(session.connect()) as live:
            try:
                with live:
                    live.execute("BEGIN IMMEDIATE")
                    migration.verify(live, allow_new=True)
                    check_backup()
                    for removal in removals:
                        removal.move()
                    for removal in removals:
                        removal.check_bytes(migration.digests[removal.item.name])
                    moved = {r.item.path.parent / r.temporary: r.item for r in removals}
                    if inventory(review.root, PROJECT_ROOT, review.project_root, moved=moved) != review:
                        raise ProfileError(CHANGED)
                    check_backup()
                    for removal in removals:
                        removal.check_identity()
                        os.unlink(removal.temporary, dir_fd=removal.parent)
                        removal.removed = True
                    for parent in parents.values():
                        os.fsync(parent)
                    check_backup()
                    # No new originals, directory swaps, aliases or writes
                    # through still-open descriptors during the unlink pass.
                    if inventory(review.root, PROJECT_ROOT, review.project_root, moved={}) != replace(review, files=()):
                        raise ProfileError(CHANGED)
                    for removal in removals:
                        removal.check_bytes(migration.digests[removal.item.name])
                    check_backup()
                    live.execute("DELETE FROM lynx_objects WHERE category='legacy_cleanup'")
            except BaseException:
                failed = False
                for removal in reversed(removals):
                    try:
                        removal.rollback()
                    except OSError:
                        failed = True
                if failed:
                    raise ProfileError(_RECOVERY) from None
                raise


def cleanup_legacy(root: Path, session: ProfileSession, backup, *, check_backup: Callable[[], None],
                   project_root: Path | None = None) -> None:
    manifest = session.read("legacy_cleanup", "manifest")
    saved = backup.execute("SELECT content FROM lynx_objects WHERE category='legacy_cleanup' "
                           "AND name='manifest'").fetchone()
    if not manifest or not saved or manifest != saved[0] or not cleanup_supported(manifest):
        raise ProfileError(_PROOF)
    review = legacy_inventory(root, project_root)
    proof = json.loads(manifest)
    if review.needs_choice or proof.get("locations") != _locations(review):
        raise ProfileError(_PROOF)
    if any(item.database_file and item.name not in DATABASES for item in review.files):
        raise ProfileError("SQLite sidecars are present. Keep the originals and close the old client.")
    # Reject replacements before opening a newly discovered file, even
    # if its name and byte count happen to match a previously adopted note.
    files = proof["files"]
    if set(files) != set(review.names) or any(
        not isinstance(files[item.name], list)
        or files[item.name][:2] != [_hash(os.fsencode(item.path)), list(item.stamp)]
        for item in review.files
    ):
        raise ProfileError("Legacy files or database schema changed. Keep the originals.")
    _remove_verified(review, session, backup, check_backup)
