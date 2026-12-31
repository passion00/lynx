"""Exercise upgrade, verification, explicit cleanup and rollback only on disposable data."""

from __future__ import annotations

import json
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from lynx_core.database import LynxDatabase
from lynx_core.document_store import DocumentStore
from lynx_core.model_http import Cancellation
from lynx_core.permission_manager import PermissionManager
from lynx_core.profile_storage import ProfileError
from lynx_core.profiles import ProfileStore
from lynx_core.settings import load_settings


class LegacyAdoption(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("lynx_core.legacy_profile.PROJECT_ROOT", self.home))
        self.root = self.home / "data"
        self.root.mkdir()
        self.catalog = ProfileStore(self.root)
        self.marker = "Legacy" + uuid4().hex
        self.password = uuid4().hex

    def install(self, *, sources: bool) -> dict[Path, bytes]:
        with closing(LynxDatabase(self.root / "lynx.db")) as db:
            cid = db.start_conversation(self.marker)
            mid = db.save_message(cid, "user", self.marker)
            db.save_message(cid, "assistant", "Tamam.", reply_to=mid, title=True)
            db.save_conversation_summary(cid, self.marker)
            db.save_web_source("wiki", "Synthetic", self.marker, query=self.marker, conversation_id=cid)
            fact = db.save_fact(self.marker, "family", cid, mid)
            with db.connection:
                db.connection.execute(
                    "INSERT INTO fact_embeddings(fact_id,provider,vector) VALUES(?,?,?)",
                    (fact, "synthetic", struct.pack("<fff", 0.0, 0.25, 0.5)),
                )
            self.originals = {
                table: [dict(row) for row in db.connection.execute(f"SELECT * FROM {table}")]
                for table in ("conversations", "messages", "facts", "conversation_summaries",
                              "web_sources", "fact_terms", "fact_embeddings")
            }
            self.assertTrue(all(self.originals.values()))
        settings = {"user_name": "İpek", "appearance": {"font_scale": 115}, "tts_enabled": True,
                    "model_name": "shared.gguf", "extra": self.marker}
        if sources:
            settings["reasoning_mode"] = "deep"
            file = self.home / "project.md"
            file.write_text("Pazartesi yürüyüş mesafesi: 8 km")
            manager = PermissionManager(home_dir=self.home, audit_path=self.root / "permission_audit.jsonl")
            with closing(DocumentStore(self.root / "sources/index.sqlite3", manager=manager)) as store:
                self.collection = store.add(self.marker, file)
                self.assertEqual(store.refresh(self.collection).indexed, 1)
        (self.root / "settings.json").write_text(json.dumps(settings))
        for name in ("appearance/wallpaper.webp", "playground/one.txt", "attachments/two.txt", "notes/t.txt"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(self.marker)
        return {item: item.read_bytes() for item in self.root.rglob("*") if item.is_file()}

    def check_originals(self, originals: dict[Path, bytes]) -> None:
        for path, content in originals.items():
            self.assertTrue(path.read_bytes() == content, "Legacy bytes changed during adoption.")

    def check_import(self, identifier: str, password: str, *, sources: bool) -> None:
        with (closing(self.catalog.unlock(identifier, password)) as s, s.bound(),
              closing(LynxDatabase()) as db):
            self.assertEqual(s.kind, "personal")
            for table, records in self.originals.items():
                copied = [dict(r) for r in db.connection.execute(f"SELECT * FROM {table}")]
                self.assertTrue(records == copied, "A source field or provenance changed.")
            self.assertTrue(db.search_conversations(self.marker))
            self.assertEqual(load_settings().reasoning_mode, "deep" if sources else "auto")
            self.assertEqual(load_settings().appearance.font_scale, 115)
            self.assertEqual(load_settings().user_name, "İpek")
            self.assertTrue(load_settings().tts_enabled)
            self.assertEqual(load_settings().model_name, "shared.gguf")
            self.assertTrue(self.marker.encode() in s.read("settings", "desktop"))
            for category, key in (("playground", "one.txt"), ("appearance", "wallpaper.webp"),
                                  ("attachments", "two.txt"), ("notes", "t.txt")):
                self.assertTrue(s.read(category, key) == self.marker.encode())
            if sources:
                self.assertTrue(s.read("legacy", "audit"))
                with closing(DocumentStore()) as store:
                    self.assertEqual(store.collections()[0].id, self.collection)
                    self.assertTrue(store.search(self.collection, "walking distance", "id", Cancellation()))

    def test_021_preserves_all_rows_and_preferences_unprotected(self) -> None:
        self.assertFalse(self.catalog.has_legacy())
        files = self.install(sources=False)
        self.assertTrue(self.catalog.has_legacy())
        p = self.catalog.adopt("İpek")
        self.assertFalse(p.protected)
        self.assertFalse(self.catalog.has_legacy())
        self.check_import(p.identifier, "", sources=False)
        self.check_originals(files)
        with self.assertRaises(ProfileError):
            self.catalog.adopt("Twice")

    def test_030_encrypted_import_verified_backup_and_deliberate_cleanup(self) -> None:
        files = self.install(sources=True)
        p = self.catalog.adopt("İpek", self.password)
        self.check_originals(files)
        self.check_import(p.identifier, self.password, sources=True)
        archive, = (self.root / "backups").glob("*.lynx")
        for path in self.root.rglob("*"):
            if path.is_file() and path not in files:
                self.assertFalse(self.marker.encode() in path.read_bytes() or self.password.encode() in path.read_bytes())
        duplicate = self.catalog.restore(archive, self.password, "Recovered")
        self.check_import(duplicate.identifier, self.password, sources=True)
        with closing(self.catalog.unlock(p.identifier, self.password)) as session:
            for password, confirm in (("", True), ("wrong", True), (self.password, False)):
                with self.assertRaises(ProfileError):
                    self.catalog.cleanup_legacy(session, password, confirmed=confirm)
            self.check_originals(files)
            self.catalog.cleanup_legacy(session, self.password, confirmed=True)
        self.assertTrue(all(not path.exists() for path in files))
        self.assertTrue(archive.exists())
        self.assertTrue((self.home / "project.md").exists())
        self.check_import(p.identifier, self.password, sources=True)

    def test_unreadable_source_or_interruption_leaves_original_retryable(self) -> None:
        files = self.install(sources=True)
        for target in ("import_legacy", "write_backup", "_activate"):
            module = "legacy_profile" if target == "import_legacy" else "profiles"
            with patch(f"lynx_core.{module}.{target}", side_effect=OSError(28, "full")):
                with self.assertRaises(ProfileError):
                    self.catalog.adopt("Ada", self.password)
            self.check_originals(files)
            self.assertTrue(self.catalog.has_legacy())
            self.assertEqual(self.catalog.list_profiles(), [])
        p = self.catalog.adopt("Ada", self.password)
        self.check_import(p.identifier, self.password, sources=True)

    def test_changed_original_or_backup_never_authorizes_cleanup(self) -> None:
        files = self.install(sources=False)
        p = self.catalog.adopt("Ada", self.password)
        with closing(self.catalog.unlock(p.identifier, self.password)) as session:
            settings = self.root / "settings.json"
            settings.write_text("{}")
            with self.assertRaises(ProfileError):
                self.catalog.cleanup_legacy(session, self.password, confirmed=True)
            settings.write_bytes(files[settings])
            archive, = (self.root / "backups").glob("*.lynx")
            archive.write_bytes(archive.read_bytes()[:-1])
            with self.assertRaises(ProfileError):
                self.catalog.cleanup_legacy(session, self.password, confirmed=True)
        self.check_originals(files)

    def test_unknown_schema_links_and_malformed_settings_do_not_activate(self) -> None:
        files = self.install(sources=False)
        settings = self.root / "settings.json"
        settings.write_bytes(b"{")
        with self.assertRaises(ProfileError):
            self.catalog.adopt("Ada")
        settings.write_bytes(files[settings])
        alias = self.root / "notes" / "linked"
        alias.symlink_to(settings)
        with self.assertRaises(ProfileError):
            self.catalog.adopt("Ada")
        alias.unlink()
        with closing(sqlite3.connect(self.root / "lynx.db")) as db:
            db.execute("PRAGMA user_version=9")
        with self.assertRaises(ProfileError):
            self.catalog.adopt("Ada")
        self.assertEqual(self.catalog.list_profiles(), [])

    def test_adoption_includes_committed_wal_rows_and_excludes_open_transaction(self) -> None:
        original = self.root / "lynx.db"
        with closing(LynxDatabase(original)) as writer:
            writer.connection.execute("PRAGMA journal_mode=WAL")
            chat = writer.start_conversation("Committed")
            writer.save_message(chat, "user", self.marker)
            writer.connection.execute("UPDATE messages SET content='uncommitted'")
            self.assertTrue(Path(str(original) + "-wal").exists())
            profile = self.catalog.adopt("Ada", self.password)
            writer.connection.rollback()
        with (closing(self.catalog.unlock(profile.identifier, self.password)) as session,
              session.bound(), closing(LynxDatabase()) as db):
            self.assertTrue(db.get_conversation_messages(chat)[0]["content"] == self.marker)
            self.assertFalse(db.search_conversations("uncommitted"))

    def test_original_cleanup_after_rotation_requires_current_and_migration_password(self) -> None:
        files = self.install(sources=False)
        profile = self.catalog.adopt("Ada", self.password)
        current = uuid4().hex
        self.catalog.change_password(profile.identifier, self.password, current)
        with closing(self.catalog.unlock(profile.identifier, current)) as session:
            for password, original in ((current, "incorrect"), (self.password, self.password)):
                with self.assertRaises(ProfileError):
                    self.catalog.cleanup_legacy(session, password, confirmed=True, backup_password=original)
                self.check_originals(files)
            self.catalog.cleanup_legacy(session, current, confirmed=True, backup_password=self.password)
        self.assertTrue(all(not path.exists() for path in files))
