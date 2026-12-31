"""Bind verified historical passages to specific vault notes, never to disk reads."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from lynx_core.document_access import Root, Snapshot, denied, document_names_allowed, unavailable
from lynx_core.isolated import DOCUMENT_TYPES, MAX_BYTES, run_isolated
from lynx_core.legacy_inventory import LegacyFile, LegacyInventory
from lynx_core.model_http import Cancellation
from lynx_core.permission_manager import PermissionKind, PermissionManager
from lynx_core.profile_storage import ProfileError, ProfileSession, active_session
from lynx_core.turn_types import TurnFailure

PRIVATE_ISSUE = (
    "Private playground source could not be verified. Keep the originals. Check the note in a "
    "separate restore or repeat adoption from a consistent copy with the correct project selected."
)


def _playground(path: Path) -> Path | None:
    # This is a reason to *deny* access. The spelling alone never selects a
    # file for import, grants a vault read or identifies a cleanup target.
    return next((base for base in (path, *path.parents) if base.name == "playground"), None)


@dataclass(frozen=True, repr=False)
class VaultNote:
    path: str
    name: str
    identity: str
    directory: bool
    stamp: str
    digest: str

    def read(self, manager: PermissionManager, root: Root, relative: str, cancel: Cancellation,
             *, expected: str, operation: str) -> Snapshot:
        cancel.check()
        session = manager.session
        if (session is None or session is not active_session()
                or root.identity != self.identity or root.directory != self.directory
                or str(root.target(relative)) != self.path or expected and self.stamp != expected):
            raise unavailable()
        # Only the virtual name goes to the permission manager. No fallback
        # to the old path, even on a missing note or a failed digest check.
        decision = manager.check(PermissionKind.READ, "playground/" + self.name, operation)
        status = "failed"
        try:
            if not decision.allowed or manager.private_note(decision.resolved_target) != self.name:
                raise denied()
            body = session.read("playground", self.name)
            cancel.check()
            if (not isinstance(body, bytes) or len(body) > MAX_BYTES
                    or hashlib.sha256(body).hexdigest() != self.digest):
                raise unavailable()
            status = "success"
            return Snapshot(body, self.stamp, self.digest)
        finally:
            manager.record_outcome(decision, status)


@dataclass(repr=False)
class SourceBindings:
    roots: set[Path] = field(default_factory=set)
    notes: dict[str, dict[str, VaultNote | None]] = field(default_factory=dict)

    @property
    def incomplete(self) -> bool:
        return any(None in entries.values() for entries in self.notes.values())

    def private(self, path: Path) -> bool:
        return any(parent in self.roots for parent in (path, *path.parents))

    def encode(self) -> bytes:
        data = {
            "roots": sorted(str(root) for root in self.roots),
            "notes": {key: {relative: vars(note) if note else None for relative, note in entries.items()}
                      for key, entries in self.notes.items()},
        }
        return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()

    @classmethod
    def load(cls, session: ProfileSession) -> SourceBindings:
        raw = session.read("legacy", "sources")
        if raw is None:
            # Older vaults and separate restores have no binding evidence.
            # Preserve the index and report the problem without guessing a
            # correspondence from a basename or reopening a plaintext file.
            with closing(session.connect()) as db:
                return _old_bindings(db)
        try:
            data = json.loads(raw)
            result = cls({Path(value) for value in data["roots"]})
            if any(not root.is_absolute() or ".." in root.parts or root.name != "playground"
                   for root in result.roots):
                raise ValueError
            for key, records in data["notes"].items():
                result.notes[key] = {}
                for relative, record in records.items():
                    note = VaultNote(**record) if record is not None else None
                    if note:
                        name = Path(note.name)
                        if (type(note.directory) is not bool or not isinstance(note.identity, str)
                                or name.is_absolute() or not name.name or not document_names_allowed(name.parts)
                                or name.suffix.lower()[1:] not in DOCUMENT_TYPES
                                or not any(str(root / name) == note.path for root in result.roots)):
                            raise ValueError
                    result.notes[key][relative] = note
            if result.encode() != raw:
                raise ValueError
            return result
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
            raise ProfileError("Invalid private source bindings. Keep the originals and verify a backup.") from None


def _old_bindings(db) -> SourceBindings:
    if (db.execute("SELECT 1 FROM lynx_objects WHERE category IN "
                   "('legacy','legacy_cleanup','legacy_snapshot','playground') LIMIT 1").fetchone()
            and db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' "
                           "AND name='collections'").fetchone()):
        return bind_sources(db)
    return SourceBindings()


def initialize_source_bindings(db) -> None:
    """Record the private collections known at creation or at an older restore."""
    if db.execute("SELECT 1 FROM lynx_objects WHERE category='legacy' AND name='sources'").fetchone():
        return
    # Check before restore strips any migration metadata. An older archive
    # may have lost both its notes and its permission log. An explicit empty
    # set also distinguishes a fresh profile from an old adoption, even if
    # the user later selects an external folder called playground.
    unbound = _old_bindings(db)
    db.execute("INSERT INTO lynx_objects VALUES('legacy','sources',?)", (unbound.encode(),))


def _same_passages(db, revision: str, item: LegacyFile, digest: str) -> bool:
    # The legacy index is untrusted. A correct source digest alone does not
    # establish that its cached passages and locations came from that note.
    kind = item.path.suffix.lower()[1:]
    if (kind not in DOCUMENT_TYPES or item.stamp[2] > MAX_BYTES
            or not document_names_allowed(Path(item.name).parts[1:])):
        return False
    try:
        parsed = run_isolated(kind, item.content(digest), Cancellation())
    except TurnFailure:
        return False
    rows = db.execute("SELECT position,location,text FROM passages WHERE revision=? ORDER BY position",
                      (revision,))
    for index, part in enumerate(parsed["passages"]):
        row = rows.fetchone()
        if row is None or tuple(row) != (index, part["location"], part["text"]):
            return False
    return rows.fetchone() is None


def bind_sources(db, review: LegacyInventory | None = None, files: tuple[LegacyFile, ...] = (),
                 digests: dict[str, str] | None = None) -> SourceBindings:
    """Match exact selected paths, identities, revisions, bytes and parsed passages."""
    result = SourceBindings()
    identities = {}
    if review:
        result.roots.update((*review.playgrounds, *review.unavailable))
        identities = {path: f"{device}:{inode}" for path, device, inode in review.directories}
    if db is None:
        return result
    selected = {item.path: item for item in files if item.name.startswith("playground/")}
    rows = db.execute(
        """SELECT c.id,c.root,c.directory,c.identity,d.relative,d.stamp,d.digest,d.revision
           FROM collections c LEFT JOIN documents d ON d.collection_id=c.id"""
    )
    for key, raw, directory, identity, relative, stamp, digest, revision in rows:
        root = Root(Path(raw), bool(directory), identity)
        try:
            path = root.target(relative) if relative is not None else None
        except TurnFailure:
            path = None
        base = _playground(path or root.path)
        if base is None:
            continue
        if base.is_absolute() and ".." not in base.parts:
            result.roots.add(base)
        entries = result.notes.setdefault(key, {})
        entries[relative or ""] = None
        item = selected.get(path) if path is not None else None
        if (not item or not relative or not digests or str(root.path) != raw
                or str(Path(relative)) != relative or directory not in (0, 1)
                or digest != digests[item.name] or stamp != ":".join(map(str, item.stamp))):
            continue
        # A folder selection must still be that directory. A single file
        # must still be the exact file, including its location in the tree.
        expected = identities.get(root.path) if directory else ":".join(map(str, item.stamp[:2]))
        if identity != expected or not _same_passages(db, revision, item, digest):
            continue
        entries[relative] = VaultNote(str(path), item.name.removeprefix("playground/"),
                                      identity, bool(directory), stamp, digest)
    return result
