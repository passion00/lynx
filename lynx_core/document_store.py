"""Private, rebuildable document cache. One connection in the calling worker."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from lynx_core.document_access import DocumentAccess, Entry, Root, Snapshot, unavailable
from lynx_core.document_search import (
    MAX_CANDIDATES, MAX_HITS, MAX_KEYWORDS, MAX_QUERY, Passage, index_text, named_files, ranked_rows, terms,
)
from lynx_core.isolated import DOCUMENT_TYPES, run_isolated
from lynx_core.memory_text import fold
from lynx_core.model_http import Cancellation
from lynx_core.paths import DATA_DIR
from lynx_core.profile_storage import (
    OPERATIONAL_ERRORS, ProfileError, active_session, in_profile_storage,
)
from lynx_core.permission_manager import PermissionManager, get_permission_manager
from lynx_core.private_sources import PRIVATE_ISSUE, SourceBindings
from lynx_core.turn_types import (
    Citation,
    FailureKind,
    TemporarySource,
    TurnFailure,
    TurnReport,
    identifier,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS collections (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, root TEXT NOT NULL, directory INTEGER NOT NULL,
    identity TEXT NOT NULL, enabled INTEGER DEFAULT 1, epoch INTEGER DEFAULT 0,
    refreshed TEXT DEFAULT '', issues TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS documents (
    revision TEXT PRIMARY KEY, collection_id TEXT NOT NULL REFERENCES collections ON DELETE CASCADE,
    relative TEXT NOT NULL, stamp TEXT NOT NULL, digest TEXT NOT NULL, warnings TEXT NOT NULL,
    UNIQUE(collection_id,relative)
);
CREATE TABLE IF NOT EXISTS passages (
    id INTEGER PRIMARY KEY, revision TEXT NOT NULL REFERENCES documents ON DELETE CASCADE,
    position INTEGER NOT NULL, location TEXT NOT NULL, text TEXT NOT NULL, terms TEXT NOT NULL,
    UNIQUE(revision,position)
);
"""
_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS source_fts USING fts5(
    terms, content='passages', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS source_added AFTER INSERT ON passages BEGIN
    INSERT INTO source_fts(rowid,terms) VALUES(new.id,new.terms);
END;
CREATE TRIGGER IF NOT EXISTS source_removed AFTER DELETE ON passages BEGIN
    INSERT INTO source_fts(source_fts,rowid,terms) VALUES('delete',old.id,old.terms);
END;
"""


@dataclass(frozen=True)
class Collection:
    id: str
    name: str
    enabled: bool
    count: int
    refreshed: str
    issues: tuple[str, ...]


@dataclass(frozen=True)
class IndexReport:
    indexed: int
    unchanged: int
    issues: tuple[str, ...]


def _root(row: sqlite3.Row) -> Root:
    return Root(Path(row["root"]), bool(row["directory"]), row["identity"])


_INCOMPLETE = "Previously indexed source unavailable for calculations."


def _unavailable_names(collection: sqlite3.Row) -> set[str]:
    """Carry a refresh notice across retries without retaining any stale passage."""
    return {
        issue.rsplit(" · ", 1)[0] for issue in json.loads(collection["issues"])
        if issue.endswith(_INCOMPLETE)
    }


def _name(value: str) -> str:
    name = value.strip()
    if not 1 <= len(name) <= 80 or not name.isprintable() or "/" in name or "\\" in name:
        raise TurnFailure(FailureKind.INVALID, "Choose a name of 1–80 characters without slashes.")
    return name


class DocumentStore:
    def __init__(
        self, path: Path | None = None, *, manager: PermissionManager | None = None,
        use_fts: bool = True, temporary: bool = False,
    ):
        self.temporary = temporary
        self._manifests: dict[str, tuple[int, frozenset[str], dict[str, str]]] = {}
        self.access = DocumentAccess(manager or get_permission_manager(),
                                     path.parent if path else DATA_DIR)
        session = active_session()
        self._authority = session.source_authority if session else None
        self._bindings = (self.access.manager.bindings if session and not temporary
                          and self.access.manager.session is session else SourceBindings())
        if temporary:
            self.connection = sqlite3.connect(":memory:", timeout=2)
            self.connection.row_factory = sqlite3.Row
        elif session:
            if path is not None:
                raise ProfileError("Cannot open an external index in this profile.")
            self.connection = session.connect()
        else:
            if (path is None or path.resolve().is_relative_to(DATA_DIR / "profiles")
                    or in_profile_storage(path.resolve())):
                raise ProfileError("Unlock a profile before opening sources.")
            path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
            # Create privately even if the profile pre-dates the Sources feature.
            if path.parent.is_symlink():
                raise TurnFailure(FailureKind.DENIED, "The index directory cannot be a link.")
            flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
            descriptor = os.open(path, flags, 0o600)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise TurnFailure(FailureKind.DENIED, "The index requires a private regular file.")
            finally:
                os.close(descriptor)
            self.connection = sqlite3.connect(path, timeout=2)
            self.connection.row_factory = sqlite3.Row
        self.fts_enabled = False
        try:
            self.connection.execute("PRAGMA foreign_keys=ON")
            self.connection.execute("PRAGMA secure_delete=ON")
            self.connection.execute("PRAGMA temp_store=MEMORY")
            self.connection.executescript(_SCHEMA)
            if use_fts:
                self._fts()
        except BaseException:
            self.close()
            raise

    def _fts(self) -> None:
        built = self.connection.execute(
            "SELECT count(*) FROM sqlite_master "
            "WHERE name IN ('source_fts','source_added','source_removed')"
        ).fetchone()[0] == 3
        try:
            self.connection.executescript(_FTS)
            self.connection.execute("SELECT rowid FROM source_fts LIMIT 0")
            if not built:
                with self.connection:
                    self.connection.execute("INSERT INTO source_fts(source_fts) VALUES('rebuild')")
            if sqlite3.sqlite_version_info >= (3, 42, 0) and not built:
                with self.connection:
                    self.connection.execute(
                        "INSERT INTO source_fts(source_fts, rank) VALUES('secure-delete', 1)"
                    )
            self.fts_enabled = True
        except OPERATIONAL_ERRORS as error:
            if "no such module" not in str(error):
                raise
            # A cache made on an FTS build may be reopened without that module.
            # Disable triggers so refresh and eviction still work. Rebuild on return.
            self.connection.executescript("""
                DROP TRIGGER IF EXISTS source_added;
                DROP TRIGGER IF EXISTS source_removed;
            """)

    def close(self) -> None:
        self.connection.close()

    def _check_owner(self) -> None:
        session = active_session()
        if self._authority is not (session.source_authority if session else None):
            raise unavailable()

    def _read_source(self, collection: str, root: Root, relative: str, cancel: Cancellation,
                     *, expected: str, operation: str = "document_read") -> Snapshot:
        self._check_owner()
        notes = self._bindings.notes.get(collection, {})
        if relative in notes:
            note = notes[relative]
            if note is None:
                raise unavailable()
            return note.read(self.access.manager, root, relative, cancel,
                             expected=expected, operation=operation)
        if self._bindings.private(root.target(relative)):
            raise unavailable()
        return self.access.read(root, relative, cancel, expected=expected, operation=operation)

    def _discover(self, collection: str, root: Root, cancel: Cancellation) -> Iterator[Entry]:
        if not self._bindings.private(root.path):
            yield from self.access.discover(root, cancel)
        # An adopted folder can only rediscover its verified, originally
        # selected notes. Other notes created later remain outside its grant.
        for relative, note in self._bindings.notes.get(collection, {}).items():
            cancel.check()
            try:
                if not note:
                    raise unavailable()
                note.read(self.access.manager, root, relative, cancel,
                          expected=note.stamp, operation="document_discover")
                yield Entry(relative, note.stamp)
            except TurnFailure:
                yield Entry(relative, reason=PRIVATE_ISSUE)

    def _private_issue(self, row, cancel: Cancellation) -> bool:
        notes = self._bindings.notes.get(row["id"], {})
        if not notes:
            return self._bindings.private(_root(row).path)
        root = _root(row)
        with self.access.manager.discovery_audit():
            for relative, note in notes.items():
                if note is None:
                    return True
                try:
                    note.read(self.access.manager, root, relative, cancel,
                              expected=note.stamp, operation="document_discover")
                except TurnFailure:
                    return True
        return False

    def collections(self) -> list[Collection]:
        self._check_owner()
        rows = self.connection.execute(
            """SELECT c.*, count(d.revision) AS count FROM collections c
               LEFT JOIN documents d ON c.id=d.collection_id
               GROUP BY c.id ORDER BY c.name COLLATE NOCASE, c.id"""
        ).fetchall()
        result = []
        for row in rows:
            issues = json.loads(row["issues"])
            if self._private_issue(row, Cancellation()) and not any(PRIVATE_ISSUE in issue for issue in issues):
                issues.insert(0, PRIVATE_ISSUE)
            result.append(Collection(row["id"], row["name"], bool(row["enabled"]), row["count"],
                                     row["refreshed"], tuple(issues)))
        return result

    def add(self, name: str, path: Path) -> str:
        self._check_owner()
        root = self.access.select(path)
        if self.temporary and root.directory:
            raise TurnFailure(FailureKind.DENIED, "Attach individual documents.")
        collection_id = identifier()
        with self.connection:
            self.connection.execute(
                "INSERT INTO collections(id,name,root,directory,identity) VALUES(?,?,?,?,?)",
                (collection_id, _name(name), str(root.path), root.directory, root.identity),
            )
        return collection_id

    def rename(self, collection_id: str, name: str) -> None:
        self._check_owner()
        with self.connection:
            self.connection.execute("UPDATE collections SET name=? WHERE id=?",
                                    (_name(name), collection_id))

    def enable(self, collection_id: str, enabled: bool) -> None:
        self._check_owner()
        with self.connection:
            self.connection.execute("UPDATE collections SET enabled=?, epoch=epoch+1 WHERE id=?",
                                    (enabled, collection_id))

    def clear(self, collection_id: str) -> None:
        self._check_owner()
        with self.connection:
            self.connection.execute(
                "UPDATE collections SET epoch=epoch+1, refreshed='', issues='[]' WHERE id=?",
                (collection_id,),
            )
            self.connection.execute("DELETE FROM documents WHERE collection_id=?", (collection_id,))

    def remove(self, collection_id: str) -> None:
        self._check_owner()
        with self.connection:
            self.connection.execute("DELETE FROM collections WHERE id=?", (collection_id,))

    def _current(self, collection_id: str, epoch: int | None = None) -> sqlite3.Row:
        self._check_owner()
        row = self.connection.execute(
            "SELECT * FROM collections WHERE id=? AND enabled=1", (collection_id,)
        ).fetchone()
        if row is None or (epoch is not None and row["epoch"] != epoch):
            raise unavailable()
        return row

    @contextmanager
    def _write(self, check: Callable[[], None]) -> Iterator[None]:
        # Validate the epoch under the write lock, never across parsing or I/O.
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            check()
            yield
            check()

    def _index(
        self, collection: str, root: Root, entry: Entry, check: Callable[[], None],
        cancel: Cancellation,
    ) -> tuple[bool, list[str]]:
        relative = entry.relative
        old = self.connection.execute(
            "SELECT stamp, warnings FROM documents WHERE collection_id=? AND relative=?",
            (collection, relative),
        ).fetchone()
        if old and old["stamp"] == entry.stamp:
            return False, json.loads(old["warnings"])
        source = self._read_source(collection, root, relative, cancel, expected=entry.stamp)
        name = Path(relative).name
        parsed = run_isolated(Path(name).suffix[1:].lower(), source.body, cancel,
                              still_current=check)
        revision = identifier()
        values = []
        for index, passage in enumerate(parsed["passages"]):
            if index % 64 == 0:
                check()
            text = passage["text"]
            values.append((revision, index, passage["location"], text, index_text(name, text)))
        # Reject replacements made while the disposable process was parsing.
        current = self._read_source(collection, root, relative, cancel, expected=source.stamp)
        if current.digest != source.digest:
            raise unavailable()
        with self._write(check):
            self.connection.execute("DELETE FROM documents WHERE collection_id=? AND relative=?",
                                    (collection, relative))
            self.connection.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                (revision, collection, relative, source.stamp, source.digest, json.dumps(parsed["warnings"])),
            )
            self.connection.executemany(
                "INSERT INTO passages(revision,position,location,text,terms) VALUES(?,?,?,?,?)",
                values,
            )
        return True, parsed["warnings"]

    def refresh(
        self, collection_id: str, cancel: Cancellation | None = None,
        progress: Callable[[int], None] | None = None,
    ) -> IndexReport:
        self._check_owner()
        cancel = cancel or Cancellation()
        cancel.check()
        with self.connection:
            # Indexing commits one document at a time. Excerpts can use these
            # revisions, but no set of hits is complete until the final commit.
            self.connection.execute(
                "UPDATE collections SET epoch=epoch+1, refreshed='' WHERE id=? AND enabled=1",
                (collection_id,),
            )
            row = self._current(collection_id)
        root = _root(row)
        epoch = row["epoch"]

        def check() -> None:
            cancel.check()
            self._current(collection_id, epoch)

        retained: set[str] = set()
        previous = {item[0] for item in self.connection.execute(
            "SELECT relative FROM documents WHERE collection_id=?", (collection_id,)
        )}
        unavailable_names = _unavailable_names(row)
        issues = []

        def skipped(relative: str, name: str, reason: str) -> None:
            # A failed read or traversal differs from a deletion confirmed
            # by a successful directory scan. Evict the text in either case.
            if (name in unavailable_names or relative in previous or relative in {"", "."}
                    or any(path.startswith(relative + "/") for path in previous)):
                reason += " " + _INCOMPLETE
            issues.append(f"{name} · {reason}")

        updated = 0
        for entry in self._discover(collection_id, root, cancel):
            check()
            name = Path(entry.relative).name
            if not name.isprintable() or not name:
                name = "Entry"
            if entry.reason:
                skipped(entry.relative, name, entry.reason)
                continue
            try:
                changed, warnings = self._index(collection_id, root, entry, check, cancel)
            except TurnFailure as error:
                check()
                skipped(entry.relative, name, str(error))
                continue
            updated += int(changed)
            retained.add(entry.relative)
            issues.extend(f"{name} · {warning}" for warning in warnings)
            if progress:
                progress(len(retained))
        with self._write(check):
            self.connection.executemany(
                "DELETE FROM documents WHERE collection_id=? AND relative=?",
                [(collection_id, relative) for relative in previous - retained],
            )
            self.connection.execute(
                "UPDATE collections SET refreshed=?, issues=? WHERE id=?",
                (datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 json.dumps(issues), collection_id),
            )
        return IndexReport(updated, len(retained) - updated, tuple(issues))

    def _fresh(self, row: sqlite3.Row, cancel: Cancellation, operation: str) -> None:
        snapshot = self._read_source(row["collection_id"], _root(row), row["relative"], cancel,
                                     expected=row["stamp"], operation=operation)
        if snapshot.digest != row["digest"] or not self.connection.execute(
            """SELECT 1 FROM documents d JOIN collections c ON c.id=d.collection_id
               WHERE c.enabled AND c.id=? AND d.revision=?""",
            (row["collection_id"], row["revision"]),
        ).fetchone():
            raise unavailable()

    def _manifest(
        self, collection: sqlite3.Row, cancel: Cancellation, names: frozenset[str] = frozenset(),
    ) -> dict[str, str]:
        """Detect newly added or replaced files, including previously unranked ones."""
        manifest = {}
        with self.access.manager.discovery_audit():
            for entry in self._discover(collection["id"], _root(collection), cancel):
                if entry.reason and (not entry.relative or "limit" in entry.reason.lower()):
                    raise unavailable()
                path = Path(entry.relative)
                if path.suffix.lower()[1:] in DOCUMENT_TYPES and (not names or fold(path.name) in names):
                    manifest[entry.relative] = entry.stamp
        return manifest

    def filenames(self, collection_id: str) -> tuple[str, ...]:
        # Identical basenames can occur in different subdirectories.
        self._check_owner()
        return tuple(Path(row[0]).name for row in self.connection.execute(
            "SELECT relative FROM documents WHERE collection_id=?", (collection_id,)
        ))

    def record_inventory(
        self, collections: list[str], filenames: set[str], cancel: Cancellation,
    ) -> Iterator[tuple[str, str, int, str]]:
        """Stream the unranked evidence, without MATCH, cached tokens, a row selector or a hit cap."""
        for collection in collections:
            cancel.check()
            current = self._current(collection)
            if self._private_issue(current, cancel):
                raise unavailable()
            epoch = current["epoch"]
            for revision, relative, passage_id, text in self.connection.execute(
                """SELECT d.revision, d.relative, p.id, p.text
                   FROM documents d JOIN passages p ON p.revision=d.revision
                   WHERE d.collection_id=? ORDER BY d.relative, p.position""", (collection,),
            ):
                cancel.check()
                if filenames and Path(relative).name not in filenames:
                    continue
                for row in text.splitlines():
                    self._check_owner()
                    if row.strip():
                        yield collection, revision, passage_id, row.strip()
            self._current(collection, epoch)

    def search(
        self, collection_id: str, query: str, turn_id: str, cancel: Cancellation,
        *, limit: int = MAX_HITS, require_complete: bool = False,
        require_days: frozenset[str] = frozenset(),
        require_labels: frozenset[str] = frozenset(),
        row_filter: Callable[[str], bool] | None = None,
        field_terms: frozenset[str] = frozenset(),
    ) -> list[Passage]:
        cancel.check()
        collection = self._current(collection_id)
        if require_complete and (not collection["refreshed"] or self._private_issue(collection, cancel)):
            raise unavailable()
        if require_complete and (len(query) > MAX_QUERY or len(terms(query)) > MAX_KEYWORDS):
            raise TurnFailure(FailureKind.AMBIGUOUS,
                              "Which shorter set of files or labels should I calculate from?")
        if require_complete and (missing := _unavailable_names(collection)):
            names = {Path(item[0]).name for item in self.connection.execute(
                "SELECT relative FROM documents WHERE collection_id=?", (collection_id,)
            )}
            selected, covered = named_files(query, names | missing)
            if not selected or not covered or selected & missing:
                raise unavailable()
        epoch = collection["epoch"]
        if require_complete and (collection["directory"] or self.temporary):
            known = dict(self.connection.execute(
                "SELECT relative, stamp FROM documents WHERE collection_id=?", (collection_id,)
            ))
            selected, _ = named_files(query, {Path(name).name for name in known})
            # A new file with the same basename makes a previously unique
            # selection ambiguous. Changes to unrelated names stay out of scope.
            scope = frozenset(fold(name) for name in selected)
            current = self._manifest(collection, cancel, scope)
            if any(known.get(name) != stamp for name, stamp in current.items() if stamp or scope):
                raise unavailable()
            self._manifests[collection_id] = epoch, scope, current
        limit = min(MAX_HITS, max(1, limit))
        ranked = ranked_rows(self.connection, collection_id, query, self.fts_enabled, cancel,
                             require_complete=require_complete, require_days=require_days,
                             require_labels=require_labels, row_filter=row_filter, field_terms=field_terms)
        hits: list[Passage] = []
        checked: dict[str, bool] = {}
        seen = set()
        for score, row in ranked:
            cancel.check()
            revision = row["revision"]
            if revision not in checked:
                try:
                    self._fresh(row, cancel, "document_search")
                    checked[revision] = True
                except TurnFailure as error:
                    if require_complete:
                        raise unavailable() from error
                    checked[revision] = False
            # Collapse repeated excerpts only. Identical records at different
            # positions can each contribute to a calculation.
            key = (revision, " ".join(row["text"].split()))
            if not checked[revision] or (not require_complete and key in seen):
                continue
            seen.add(key)
            name = Path(row["relative"]).name
            attachment = None
            if self.temporary:
                attachment = TemporarySource(row["root"], row["stamp"], row["digest"], row["position"])
            citation = Citation(turn_id, collection_id, revision, row["id"],
                                f"{name} · {row['location']}", attachment=attachment, filename=name,
                                authority=self._authority)
            hits.append(Passage(citation, row["text"], score, epoch if require_complete else None))
            if len(hits) >= limit + int(require_complete):
                break
        self._current(collection_id, epoch if require_complete else None)
        # A ranked prefix is suitable for quoting excerpts. It cannot establish
        # a total if other matching records might have been left out.
        if require_complete and (len(hits) > limit or len(ranked) >= MAX_CANDIDATES):
            raise TurnFailure(FailureKind.AMBIGUOUS,
                              "More records may match. Which files or labels should I calculate from?")
        return hits

    def revalidate(self, passages: list[Passage], turn_id: str, cancel: Cancellation) -> None:
        """Check each revision, then make sure the set of matches is still current."""
        epochs = set()
        for passage in passages:
            if self.read(passage.citation, turn_id, cancel) != passage.text:
                raise unavailable()
            if passage.epoch is not None:
                epochs.add((passage.citation.collection_id, passage.epoch))
        if self.temporary and epochs:
            # Each attachment is its own collection. A file with no initial
            # hits can gain a matching row before the answer is checked.
            epochs.update((key, manifest[0]) for key, manifest in self._manifests.items())
        for collection_id, epoch in epochs:
            collection = self._current(collection_id, epoch)
            if collection_id in self._manifests:
                original, scope, current = self._manifests[collection_id]
                if original != epoch or self._manifest(collection, cancel, scope) != current:
                    raise unavailable()
                self._current(collection_id, epoch)

    def read(self, citation: Citation, turn_id: str, cancel: Cancellation) -> str:
        cancel.check()
        self._check_owner()
        if citation.turn_id != turn_id or citation.authority is not self._authority:
            raise unavailable()
        row = self.connection.execute(
            """SELECT p.text, p.location, d.*, c.root, c.directory, c.identity
               FROM passages p JOIN documents d ON d.revision=p.revision
               JOIN collections c ON d.collection_id=c.id
               WHERE c.id=? AND c.enabled AND p.id=? AND p.revision=?""",
            (citation.collection_id, citation.passage_id, citation.revision),
        ).fetchone()
        if not row or citation.label != f"{Path(row['relative']).name} · {row['location']}":
            raise unavailable()
        self._fresh(row, cancel, "document_open")
        return row["text"]

    def open_citation(self, report: TurnReport, handle: str, cancel: Cancellation) -> str:
        self._check_owner()
        citation = report.lookup(handle)
        if not citation or citation.authority is not self._authority:
            raise unavailable()
        attachment = citation.attachment
        if not attachment:
            return self.read(citation, report.turn_id, cancel)
        # Temporary indexes die with the turn. Re-open just the selected file
        # and verify its exact revision before showing a one-turn excerpt.
        path = Path(attachment.path)
        root = self.access.select(path)
        source = self.access.read(root, path.name, cancel, expected=attachment.stamp,
                                  operation="attachment_passage_open")
        if source.digest != attachment.digest:
            raise unavailable()
        passages = run_isolated(path.suffix[1:].lower(), source.body, cancel)["passages"]
        if not 0 <= attachment.position < len(passages):
            raise unavailable()
        part = passages[attachment.position]
        if citation.label != f"{path.name} · {part['location']}":
            raise unavailable()
        self.access.read(root, path.name, cancel, expected=attachment.stamp,
                         operation="attachment_passage_open")
        return part["text"]
