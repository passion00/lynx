"""Upgrade a populated synthetic pre-0.2 profile without a model or user data."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from lynx_core.database import SCHEMA_VERSION, LynxDatabase
from lynx_core.memory_retriever import ranked_memories
from lynx_core.profile_storage import ProfileError
from lynx_core.profiles import ProfileStore


class MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "pre-upgrade.db"
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE conversations(
                  id INTEGER PRIMARY KEY, title TEXT, title_source TEXT,
                  started_at TEXT, updated_at TEXT, ended_at TEXT
                );
                CREATE TABLE messages(
                  id INTEGER PRIMARY KEY, conversation_id INTEGER, role TEXT,
                  content TEXT, created_at TEXT
                );
                CREATE TABLE facts(
                  id INTEGER PRIMARY KEY, category TEXT, fact TEXT,
                  source_conversation_id INTEGER, source_message_id INTEGER,
                  created_at TEXT, updated_at TEXT, confidence REAL, is_active INTEGER
                );
                CREATE TABLE conversation_summaries(
                  id INTEGER PRIMARY KEY, conversation_id INTEGER, summary TEXT, created_at TEXT
                );
                CREATE TABLE web_sources(
                  id INTEGER PRIMARY KEY, conversation_id INTEGER, source_type TEXT,
                  title TEXT, url TEXT, query TEXT, summary TEXT, fetched_at TEXT
                );
                INSERT INTO conversations VALUES
                  (9, 'Öykü', 'manual', '2026-01-01', '2026-01-03', NULL);
                INSERT INTO messages VALUES
                  (42, 9, 'user', 'Kedimin adı Luna. 🐈', '2026-01-02'),
                  (43, 9, 'assistant', 'Luna!', '2026-01-03');
                INSERT INTO facts VALUES
                  (7, 'family', 'My cat is named Luna.', 9, 42, '2026-01-02', NULL, 0.9, 1),
                  (8, 'family', 'Old information', NULL, NULL, '2025-01-02', NULL, 0.4, 0);
                INSERT INTO conversation_summaries VALUES (6, 9, 'A pet', '2026-01-03');
                INSERT INTO web_sources VALUES
                  (2, 9, 'wikipedia', 'Cat', NULL, 'Cat', 'A mammal', '2026-01-03');
            """)
            self.tables = {
                table: (
                    db.execute(f"SELECT * FROM {table}").fetchall(),
                    [r[1] for r in db.execute(f"PRAGMA table_info({table})")],
                )
                for (table,) in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }

    def check_original(self, db: sqlite3.Connection) -> None:
        for table, (original, fields) in self.tables.items():
            rows = db.execute(f"SELECT {','.join(fields)} FROM {table} ORDER BY id")
            self.assertEqual([tuple(r) for r in rows], original)
        self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_populated_profile_preserves_every_original_field_and_is_idempotent(self):
        for attempt in range(2):
            with closing(LynxDatabase(self.path)) as db:
                if attempt:
                    self.assertEqual(db.connection.total_changes, 0)
                self.check_original(db.connection)
                self.assertEqual(
                    db.connection.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION
                )
                self.assertEqual(len(db.search_conversations("luna")), 2)
                hit = ranked_memories(db, "Kedimin adı ne?")[0]
                self.assertEqual((hit.id, hit.conversation_id, hit.message_id), (7, 9, 42))
                self.assertEqual(db.latest_summary(9), "A pet")
                self.assertEqual(db.get_conversation(9)["title_source"], "manual")

    def test_interrupted_upgrade_rolls_back_schema_and_retries_cleanly(self):
        with (
            patch.object(LynxDatabase, "_index_fact", side_effect=sqlite3.OperationalError),
            self.assertRaises(sqlite3.OperationalError),
        ):
            LynxDatabase(self.path)
        with closing(sqlite3.connect(self.path)) as db:
            self.check_original(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            for table, (_, fields) in self.tables.items():
                self.assertEqual(
                    [r[1] for r in db.execute(f"PRAGMA table_info({table})")], fields
                )
        with closing(LynxDatabase(self.path)) as migrated:
            self.check_original(migrated.connection)
            self.assertEqual(len(migrated.list_active_facts()), 1)

    def test_delete_after_upgrade_detaches_records_without_foreign_key_actions(self):
        with closing(LynxDatabase(self.path)) as db:
            self.assertTrue(db.delete_conversation(9))
            fact = db.list_active_facts()[0]
            self.assertIsNone(fact["source_conversation_id"])
            self.assertIsNone(fact["source_message_id"])
            self.assertIsNone(db.list_recent_web_sources()[0]["conversation_id"])
            self.assertFalse(db.search_conversations("Luna"))

    def test_041_older_upgrade_without_sequences_or_declared_foreign_keys(self):
        home = self.path.parent.resolve()
        self.enterContext(patch("lynx_core.legacy_profile.PROJECT_ROOT", home))
        store = ProfileStore(home / "data")
        store.root.mkdir()
        legacy = self.path.rename(store.root / "lynx.db")
        with closing(LynxDatabase(legacy, use_fts=False)) as upgraded:
            db = upgraded.connection
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_sequence'").fetchone())
            with db:
                db.execute("UPDATE messages SET conversation_id=404 WHERE id=42")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            before = legacy.read_bytes()
            with (patch.object(store, "_stage", side_effect=AssertionError("late check")),
                  self.assertRaisesRegex(ProfileError, "references")):
                store.adopt("Ada")
            self.assertTrue(legacy.read_bytes() == before)
            with db:
                db.execute("UPDATE messages SET conversation_id=9 WHERE id=42")
        owner = store.adopt("Ada")
        archive, = (store.root / "backups").glob("*.lynx")
        for profile in (owner, store.restore(archive, "", "Copy")):
            with (closing(store.unlock(profile.identifier)) as session,
                  session.bound(), closing(LynxDatabase()) as restored):
                self.check_original(restored.connection)
                self.assertEqual(restored.save_message(9, "user", "next"), 44)
