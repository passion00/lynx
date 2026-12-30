"""Opt-in adoption of v0.2.1/v0.3.0 data. Never open legacy files during catalog listing."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from lynx_core.database import SCHEMA_VERSION, LynxDatabase
from lynx_core.document_search import index_text
from lynx_core.document_store import _SCHEMA
from lynx_core.paths import PROJECT_ROOT
from lynx_core.profile_storage import ProfileError, ProfileSession, private_file

_CHAT_TABLES = ("conversations", "messages", "conversation_summaries", "web_sources",
                "facts", "fact_terms", "fact_embeddings")
_DOCUMENT_TABLES = ("collections", "documents", "passages")
_DATABASES = ("lynx.db", "sources/index.sqlite3")
_CHANGED = "Legacy data changed. Close the old client and review the originals before continuing."


def legacy_present(root: Path) -> bool:
    return any((root / name).is_file() for name in (*_DATABASES, "settings.json"))


def _legacy_files(root: Path) -> dict[str, Path]:
    files = {}
    for name in (*_DATABASES, "settings.json", "permission_audit.jsonl"):
        path = root / name
        if path.exists() or path.is_symlink():
            private_file(path)
            files[name] = path
            if name in _DATABASES:
                for suffix in ("-journal", "-wal", "-shm"):
                    sidecar = path.with_name(path.name + suffix)
                    if sidecar.exists() or sidecar.is_symlink():
                        private_file(sidecar)
                        if suffix != "-shm":
                            files[name + suffix] = sidecar
    for category in ("appearance", "attachments", "notes", "playground"):
        base = root / category
        if category == "playground" and root == PROJECT_ROOT / "data":
            base = PROJECT_ROOT / category
        if base.is_symlink():
            raise ProfileError("Linked legacy directories cannot be adopted.")
        if not base.exists():
            continue
        if not base.is_dir():
            raise ProfileError("Invalid legacy folder.")
        for directory, children, names in base.walk(on_error=_failed_walk):
            for name in names:
                path = directory / name
                private_file(path)
                files[category + "/" + path.relative_to(base).as_posix()] = path
                if len(files) > 10000:
                    raise ProfileError("Too many legacy files. Keep the originals and review the folder.")
    return files


def _failed_walk(error: OSError) -> None:
    raise error


def _digest(files: dict[str, Path]) -> dict[str, str]:
    result = {}
    for name, path in files.items():
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
            result[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def _copy_database(path: Path, destination, tables: tuple[str, ...]) -> None:
    # Each legacy SQLite transaction is a consistent read, including committed
    # WAL data. Import known columns only, never schema SQL, views or triggers.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as old:
        old.execute("PRAGMA trusted_schema=OFF")
        old.execute("PRAGMA temp_store=MEMORY")
        old.execute("BEGIN")
        if old.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ProfileError("The legacy database failed its integrity check.")
        if old.execute("PRAGMA foreign_key_check").fetchone():
            raise ProfileError("Invalid legacy references. Keep the original for repair.")
        if tables == _CHAT_TABLES and old.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise ProfileError("Expected a Lynx v0.2.1 or v0.3.0 database (schema 4).")
        existing = {name for (name,) in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not set(tables) <= existing:
            raise ProfileError("Required legacy tables are missing.")
        with destination:
            destination.execute("BEGIN IMMEDIATE")
            destination.execute("PRAGMA defer_foreign_keys=ON")
            for table in tables:
                columns = [row[1] for row in destination.execute(f"PRAGMA table_info({table})")]
                original = {row[1] for row in old.execute(f"PRAGMA table_info({table})")}
                if original != set(columns):
                    raise ProfileError("Unknown legacy columns. No data has been replaced.")
                fields = ",".join(columns)
                placeholders = ",".join("?" for _ in columns)
                rows = old.execute(f"SELECT {fields} FROM {table}")
                while batch := rows.fetchmany(128):
                    destination.executemany(f"INSERT INTO {table}({fields}) VALUES({placeholders})", batch)
                if (destination.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                        != old.execute(f"SELECT count(*) FROM {table}").fetchone()[0]):
                    raise ProfileError("Legacy row validation failed.")
            if tables == _CHAT_TABLES and "sqlite_sequence" in existing:
                for table, seq in old.execute("SELECT name,seq FROM sqlite_sequence"):
                    if table in tables:
                        destination.execute("DELETE FROM sqlite_sequence WHERE name=?", (table,))
                        destination.execute("INSERT INTO sqlite_sequence VALUES(?,?)", (table, seq))
            if tables == _DOCUMENT_TABLES:
                passages = destination.execute(
                    "SELECT p.id,d.relative,p.text FROM passages p JOIN documents d USING(revision)"
                )
                while batch := passages.fetchmany(128):
                    destination.executemany("UPDATE passages SET terms=? WHERE id=?", [
                        (index_text(Path(relative).name, text), pid) for pid, relative, text in batch
                    ])


def import_legacy(root: Path, db) -> None:
    files = _legacy_files(root)
    before = _digest(files)
    if not files:
        raise ProfileError("No legacy data found.")
    LynxDatabase(connection=db)
    db.executescript(_SCHEMA)
    for name, tables in zip(_DATABASES, (_CHAT_TABLES, _DOCUMENT_TABLES)):
        if name in files:
            _copy_database(files[name], db, tables)
    with db:
        for name, path in files.items():
            if name.startswith(_DATABASES):
                continue
            if path.stat().st_size > 64 * 1024 * 1024:
                raise ProfileError("Legacy file exceeds the 64 MiB import limit. Review the originals.")
            content = path.read_bytes()
            if name == "settings.json":
                if not isinstance(json.loads(content), dict):
                    raise ProfileError("Invalid legacy preferences.")
                category, label = "settings", "desktop"
            elif name == "permission_audit.jsonl":
                category, label = "legacy", "audit"
            else:
                category, label = name.split("/", 1)
            db.execute("INSERT INTO lynx_objects VALUES(?,?,?)", (category, label, content))
        if _digest(_legacy_files(root)) != before:
            raise ProfileError(_CHANGED)
        db.execute("INSERT INTO lynx_objects VALUES('legacy_cleanup','manifest',?)",
                   (json.dumps(before, sort_keys=True).encode(),))


def cleanup_legacy(root: Path, session: ProfileSession, backup) -> None:
    """Only delete the exact verified migration inputs, never dereference stored paths."""
    manifest = session.read("legacy_cleanup", "manifest")
    saved = backup.execute(
        "SELECT content FROM lynx_objects WHERE category='legacy_cleanup' AND name='manifest'"
    ).fetchone()
    if not manifest or not saved or manifest != saved[0]:
        raise ProfileError("No matching verified migration backup.")
    files = _legacy_files(root)
    if _digest(files) != json.loads(manifest):
        raise ProfileError(_CHANGED)
    for path in files.values():
        path.unlink()
    for name in _DATABASES:
        if name in files:
            (root / (name + "-shm")).unlink(missing_ok=True)
    with closing(session.connect()) as db, db:
        db.execute("DELETE FROM lynx_objects WHERE category='legacy_cleanup'")
