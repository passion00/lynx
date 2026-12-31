"""Read-only schema-4 and Sources readers. Only application-owned SQL reaches the vault."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from itertools import islice, zip_longest
from pathlib import Path

from lynx_core.database import SCHEMA_VERSION, LynxDatabase
from lynx_core.document_search import index_text
from lynx_core.document_store import _FTS, _SCHEMA
from lynx_core.legacy_inventory import LegacyFile
from lynx_core.profile_backup import snapshot
from lynx_core.profile_storage import ProfileError

_CHAT = ("conversations", "messages", "conversation_summaries", "web_sources",
         "facts", "fact_terms", "fact_embeddings")
_DOCUMENTS = ("collections", "documents", "passages")
_SEQUENCE = ("conversations", "messages", "conversation_summaries", "web_sources", "facts")
_UNKNOWN = "Unsupported legacy schema structure. Preserve the original database for a compatible importer."
_MISMATCH = "Legacy records failed round-trip verification. Keep the originals."


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[str, ...]
    keys: tuple[str, ...]

    @property
    def fields(self) -> str:
        return ",".join(self.columns)

    def rows(self, db, *, rebuild: bool = False) -> Iterator[tuple]:
        extra = ""
        if rebuild and self.name == "passages":
            extra = ", (SELECT relative FROM documents d WHERE d.revision=passages.revision)"
        for record in db.execute(f"SELECT {self.fields}{extra} FROM {self.name} ORDER BY {','.join(self.keys)}"):
            row = tuple(record)
            if extra:
                # Rebuild v0.3 vocabulary for today's search, preserving the exact
                # original terms as part of the separate source snapshot.
                relative = row[-1]
                if not isinstance(relative, str) or not isinstance(row[-3], str):
                    raise ProfileError("Invalid legacy document reference or passage.")
                row = (*row[:-2], index_text(Path(relative).name, row[-3]))
            yield row


def _columns(db, name: str) -> dict:
    # table_info alone silently skips generated and hidden columns.
    return {r[1]: (r[2].upper(), r[5], r[6]) for r in db.execute(f"PRAGMA table_xinfo({name})")}


def _structure(db) -> dict:
    return {(r[0], r[1]): (r[2], r[3], r[4]) for r in db.execute(
        "SELECT type,name,tbl_name,rootpage,sql FROM sqlite_schema"
    )}


def _check_values(old, reference, name: str) -> None:
    """SQLite affinity alone does not exclude arbitrary blobs or missing required values."""
    invalid = []
    for _, column, kind, required, _, key, _ in reference.execute(f"PRAGMA table_xinfo({name})"):
        storage = ("integer", "real") if kind == "REAL" else (kind.lower(),)
        if not required and not key:
            storage += ("null",)
        # Only trusted table and column definitions reach these expressions.
        kinds = ",".join(f"'{value}'" for value in storage)
        invalid.append(f"typeof({column}) NOT IN ({kinds})")
    if old.execute(f"SELECT 1 FROM {name} WHERE {' OR '.join(invalid)} LIMIT 1").fetchone():
        raise ProfileError("Unsupported legacy record type or missing required field. Keep the originals.")


def _check_references(old, reference, name: str) -> None:
    # Older schema-4 upgrades may lack a constraint that fresh writers had.
    # Check the destination's relationships even when foreign_key_check on
    # the source has no way to see them. All SQL identifiers come from Lynx.
    def references(db) -> Counter:
        return Counter(tuple(row)[1:] for row in db.execute(f"PRAGMA foreign_key_list({name})"))

    expected, declared = references(reference), references(old)
    if declared - expected:
        raise ProfileError("Unsupported legacy schema references. Preserve the original database.")
    for _, parent, column, target, *_ in expected - declared:
        if target is None:
            target, = (field for field, spec in _columns(reference, parent).items() if spec[1])
        if old.execute(
            f"SELECT 1 FROM {name} c LEFT JOIN {parent} p ON p.{target}=c.{column} "
            f"WHERE c.{column} IS NOT NULL AND p.{target} IS NULL LIMIT 1"
        ).fetchone():
            raise ProfileError("Invalid legacy references. Keep the original for repair.")


def _preflight(old: sqlite3.Connection, chat: bool) -> tuple[Table, ...]:
    required = _CHAT if chat else _DOCUMENTS
    if old.execute("PRAGMA user_version").fetchone()[0] != (SCHEMA_VERSION if chat else 0):
        raise ProfileError("Expected Lynx chat schema 4." if chat else "Unsupported Sources index version.")
    if old.execute("PRAGMA application_id").fetchone()[0] != 0:
        raise ProfileError(_UNKNOWN)
    objects = _structure(old)
    if not all(("table", table) in objects for table in required):
        raise ProfileError("Required legacy tables are missing.")
    tables = []
    # Generate an independent allowlist from trusted definitions, including
    # the exact FTS5 virtual table, shadow tables, indexes and triggers. A
    # lookalike table or a prefix match is not evidence of a derived index.
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.row_factory = sqlite3.Row
        if chat:
            LynxDatabase(connection=reference, use_fts=("table", "lynx_search") in objects)
        else:
            reference.executescript(_SCHEMA)
            if ("table", "source_fts") in objects:
                reference.executescript(_FTS)
        known = _structure(reference)
        for key, (owner, page, sql) in objects.items():
            kind, name = key
            if key not in known or owner != known[key][0] or bool(page) != bool(known[key][1]):
                raise ProfileError(_UNKNOWN)
            if kind != "table" or name not in required:
                if sql != known[key][2]:
                    raise ProfileError(_UNKNOWN)
            elif not sql or re.search(r"\b(?:CHECK|COLLATE|GENERATED|STRICT)\b", sql, re.I):
                # In particular, reject unknown CHECK expressions before
                # integrity_check would evaluate them. No old writer used them.
                raise ProfileError(_UNKNOWN)
        for name in required:
            fields = _columns(reference, name)
            if _columns(old, name) != fields:
                raise ProfileError("Unsupported legacy columns, types or primary keys. No data was replaced.")
            _check_references(old, reference, name)
            _check_values(old, reference, name)
            keys = tuple(k for k in fields if fields[k][1])
            tables.append(Table(name, tuple(fields), keys))
        # Require the complete shadow set for a real virtual table. Do not
        # read a view, a generated column or an unknown virtual module.
        if any(kind == "table" and name not in required and name != "sqlite_sequence"
               and (kind, name) not in objects for kind, name in known):
            raise ProfileError(_UNKNOWN)
    if chat and ("table", "sqlite_sequence") in objects:
        counters = old.execute("SELECT name,seq FROM sqlite_sequence").fetchall()
        if (len({row[0] for row in counters}) != len(counters)
                or any(name not in _SEQUENCE or type(seq) is not int or seq < 0 for name, seq in counters)):
            raise ProfileError("Unsupported legacy sequence counters.")
    if old.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ProfileError("The legacy database failed its integrity check.")
    if old.execute("PRAGMA foreign_key_check").fetchone():
        raise ProfileError("Invalid legacy references. Keep the original for repair.")
    if not chat:
        for table, column in (("collections", "issues"), ("documents", "warnings")):
            for (value,) in old.execute(f"SELECT {column} FROM {table}"):
                try:
                    parsed = json.loads(value)
                    if not isinstance(parsed, list) or not all(isinstance(v, str) for v in parsed):
                        raise ValueError
                except (ValueError, TypeError, RecursionError):
                    raise ProfileError("Invalid legacy Sources metadata.") from None
    return tuple(tables)


@dataclass(repr=False)
class LegacyDatabase:
    source: sqlite3.Connection
    tables: tuple[Table, ...]
    chat: bool
    counters: list[tuple]

    def protected_copy(self) -> bytes:
        """Online backup of this same committed snapshot, kept in RAM until archive encryption."""
        pages = self.source.execute("PRAGMA page_count").fetchone()[0]
        page_size = self.source.execute("PRAGMA page_size").fetchone()[0]
        incomplete = "The independent legacy SQLite backup is incomplete."
        with closing(sqlite3.connect(":memory:")) as copied:
            if not hasattr(copied, "serialize"):
                raise ProfileError("Legacy backup requires SQLite database serialization support.")
            copied.execute("PRAGMA temp_store=MEMORY")
            copied.execute("PRAGMA trusted_schema=OFF")
            snapshot(self.source, copied)
            if (_structure(copied) != _structure(self.source)
                    or copied.execute("PRAGMA integrity_check").fetchall() != [("ok",)]):
                raise ProfileError(incomplete)
            self.verify(copied, original=True)
            image = copied.serialize()
            if len(image) != pages * page_size or not image.startswith(b"SQLite format 3\0"):
                raise ProfileError(incomplete)
            return image

    def copy_into(self, db) -> None:
        for table in self.tables:
            values = ",".join("?" for _ in table.columns)
            rows = table.rows(self.source, rebuild=True)
            while batch := list(islice(rows, 128)):
                db.executemany(f"INSERT INTO {table.name}({table.fields}) VALUES({values})", batch)
        if self.chat:
            # A minimal upgraded table need not have had AUTOINCREMENT.
            db.execute("DELETE FROM sqlite_sequence")
            db.executemany("INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)", self.counters)

    def verify(self, db, *, allow_new: bool = False, original: bool = False) -> None:
        """Compare each field, including IDs, blobs, nulls and provenance. Counts alone are insufficient."""
        for table in self.tables:
            expected = table.rows(self.source, rebuild=not original)
            if allow_new:
                # New chats and other unrelated additions need not prevent
                # cleanup, but every imported row still has to be intact.
                where = " AND ".join(k + "=?" for k in table.keys)
                indices = [table.columns.index(k) for k in table.keys]
                for row in expected:
                    saved = db.execute(f"SELECT {table.fields} FROM {table.name} WHERE {where}",
                                       tuple(row[i] for i in indices)).fetchone()
                    if saved is None or tuple(saved) != row:
                        raise ProfileError(_MISMATCH)
            elif any(a != b for a, b in zip_longest(expected, table.rows(db))):
                raise ProfileError(_MISMATCH)
        if self.chat and (not original or ("table", "sqlite_sequence") in _structure(db)):
            # A full upgrade from pre-AUTOINCREMENT tables has no sequence
            # table in the independent original image. The vault always does.
            actual = {r[0]: r[1] for r in db.execute("SELECT name,seq FROM sqlite_sequence")}
            if (any(actual.get(name, -1) < seq for name, seq in self.counters)
                    or not allow_new and actual != dict(self.counters)):
                raise ProfileError(_MISMATCH)


@contextmanager
def read_legacy_database(item: LegacyFile, *, wal: bool) -> Iterator[LegacyDatabase]:
    """Hold a read transaction across preflight, conversion and independent backup."""
    chat = item.name == "lynx.db"
    location = item.path.as_uri() + "?mode=ro"
    # Avoid creating WAL sidecars on a quiescent, previously checkpointed
    # database. Never ignore an existing WAL, even if a writer is still open.
    if not wal:
        location += "&immutable=1"
    try:
        # The caller verifies all pinned inputs together immediately before
        # publication or cleanup, which may deliberately remove this name.
        with item.open(check_after=False), closing(sqlite3.connect(location, uri=True, timeout=5)) as old:
            item.check(item.path.lstat())
            old.execute("PRAGMA trusted_schema=OFF")
            old.execute("PRAGMA query_only=ON")
            old.execute("PRAGMA temp_store=MEMORY")
            old.execute("BEGIN")
            tables = _preflight(old, chat)
            counters = []
            if chat and ("table", "sqlite_sequence") in _structure(old):
                counters = old.execute("SELECT name,seq FROM sqlite_sequence ORDER BY rowid").fetchall()
            yield LegacyDatabase(old, tables, chat, counters)
    except sqlite3.Error:
        raise ProfileError("Unsupported or damaged legacy SQLite database. Check the format and integrity.") from None
