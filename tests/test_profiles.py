"""Synthetic profile lifecycle, authenticated storage and failure recovery."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import lynx
from lynx_core.appearance import Appearance
from lynx_core.database import SCHEMA_VERSION, LynxDatabase
from lynx_core.document_store import DocumentStore
from lynx_core.file_tools import (
    list_directory, load_attachment_context, read_text_file, search_file_names, search_text_files,
    write_playground_file,
)
from lynx_core.inference import InferenceScheduler
from lynx_core.model_http import Cancellation
from lynx_core.model_server import build_server_command, start_llama_server
from lynx_core.permission_manager import get_permission_manager
from lynx_core.profile_backup import atomic_move
from lynx_core.profile_storage import (
    DATABASE, HEADER, ProfileError, active_session, parse_header, validate_database,
)
from lynx_core.profiles import ProfileStore
from lynx_core.settings import LynxSettings, load_settings, save_appearance, save_settings
from lynx_core.turn_types import TurnFailure


class Profiles(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "data"
        self.store = ProfileStore(self.root)
        self.password = uuid4().hex
        self.marker = "Synthetic" + uuid4().hex
        self.external = self.home / "documents"
        self.external.mkdir()

    def assert_private(self, root: Path | None = None) -> None:
        for path in (root or self.home).rglob("*"):
            if path.is_file() and not path.is_relative_to(self.external):
                data = path.read_bytes()
                for text in (self.password, self.marker, self.external.as_posix()):
                    self.assertFalse(text.encode() in data or text in path.name,
                                     "A private marker escaped encrypted storage.")

    def test_catalog_never_opens_history_or_preferences(self) -> None:
        self.assertEqual(self.store.list_profiles(), [])
        p = self.store.create("İpek 🐈", self.password)
        with (patch("lynx_core.profile_storage.open_database", side_effect=AssertionError),
              patch("lynx_core.settings._read_settings", side_effect=AssertionError)):
            self.assertEqual(self.store.list_profiles(), [p])
        self.assertTrue(p.protected)
        self.assertRegex(p.identifier, "^[a-f0-9]{32}$")
        self.assertIsNone(active_session())
        with self.assertRaises(ProfileError):
            LynxDatabase()
        with self.assertRaises(ProfileError):
            DocumentStore()
        with self.assertRaises(ProfileError):
            save_settings(LynxSettings())
        self.assert_private()

    def test_unicode_duplicate_blank_unsafe_names_and_opaque_identity(self) -> None:
        p = self.store.create("  İpek  ")
        self.assertFalse(p.protected)
        self.assertEqual(p.name, "İpek")
        for name in ("", "\t", "İPEK", "ipek", "..", "a/b", "a\\b", "\x00", "\u202eA", "a" * 49):
            with self.assertRaises(ProfileError):
                self.store.create(name)
        for bad in ("../data", str(self.home), "0", p.identifier + "/../", "x" * 32):
            with self.assertRaises(ProfileError):
                self.store.unlock(bad)
        renamed = self.store.rename(p.identifier, "", "Çağrı")
        self.assertEqual(renamed.identifier, p.identifier)
        self.assertEqual(self.store.list_profiles(), [renamed])

    def test_wrong_missing_password_and_metadata_substitution_never_modify_data(self) -> None:
        a = self.store.create("A", self.password)
        b = self.store.create("B", self.password)
        ap, bp = (self.store.directory / p.identifier / HEADER for p in (a, b))
        ah, bh = ap.read_bytes(), bp.read_bytes()
        self.assertNotEqual(parse_header(ah)[1]["salt"], parse_header(bh)[1]["salt"])
        for password in ("", "incorrect"):
            with self.assertRaises(ProfileError):
                self.store.unlock(a.identifier, password)
            with self.assertRaises(ProfileError):
                self.store.change_password(a.identifier, password, "new")
            with self.assertRaises(ProfileError):
                self.store.rename(a.identifier, password, "other")
            self.assertEqual(ap.read_bytes(), ah)
        for replacement in (bh, ah.replace(b'"protected":true', b'"protected":false'),
                            ah.replace(b'"A"', b'"B"'), ah + b" ", b"{}"):
            ap.write_bytes(replacement)
            for password in ("", self.password):
                with self.assertRaises(ProfileError):
                    self.store.unlock(a.identifier, password)
        ap.write_bytes(ah)
        vault = ap.parent / DATABASE
        initial = vault.read_bytes()
        vault.write_bytes((bp.parent / DATABASE).read_bytes())
        with self.assertRaises(ProfileError):
            self.store.unlock(a.identifier, self.password)
        vault.write_bytes(initial)
        with closing(self.store.unlock(a.identifier, self.password)):
            pass

    def test_authenticated_rotation_adds_protection_and_invalidates_old_header(self) -> None:
        profile = self.store.create("Ada")
        path = self.store.directory / profile.identifier / HEADER
        header = path.read_bytes()
        with closing(self.store.unlock(profile.identifier)) as session:
            session.put("notes", "one", self.marker.encode())
        profile = self.store.change_password(profile.identifier, "", self.password)
        new_header = path.read_bytes()
        path.write_bytes(header)
        with self.assertRaises(ProfileError):
            self.store.unlock(profile.identifier)
        path.write_bytes(new_header)
        with self.assertRaises(ProfileError):
            self.store.change_password(profile.identifier, self.password, "")
        self.store.change_password(profile.identifier, self.password, "next")
        with self.assertRaises(ProfileError):
            self.store.unlock(profile.identifier, self.password)
        with closing(self.store.unlock(profile.identifier, "next")) as session:
            self.assertTrue(session.read("notes", "one") == self.marker.encode())
        self.assert_private()

    def test_missing_or_incompatible_sqlcipher_and_corruption_fail_closed(self) -> None:
        p = self.store.create("Private", self.password)
        vault = self.store.directory / p.identifier / DATABASE
        before = vault.read_bytes()
        with patch("lynx_core.profile_storage.cipher", None):
            with self.assertRaises(ProfileError):
                self.store.unlock(p.identifier, self.password)
            with self.assertRaises(ProfileError):
                self.store.create("New")
            self.assertEqual(self.store.list_profiles(), [p])
        with patch("lynx_core.profile_storage.cipher.connect",
                   side_effect=lambda loc, **kw: sqlite3.connect(loc, uri=True)):
            with self.assertRaises(ProfileError):
                self.store.unlock(p.identifier, self.password)
        self.assertEqual(vault.read_bytes(), before)
        changed = bytearray(before)
        changed[-100] ^= 1
        for body in (changed, before[:-4096], before + b"trailing damage", b""):
            vault.write_bytes(body)
            with self.assertRaises(ProfileError):
                self.store.unlock(p.identifier, self.password)
        vault.unlink()
        with self.assertRaises(ProfileError):
            self.store.unlock(p.identifier, self.password)
        self.assertFalse(vault.exists())

    def test_database_journal_wal_indexes_and_all_objects_remain_private(self) -> None:
        profile = self.store.create("Trip", self.password)
        doc = self.external / "trip.md"
        doc.write_text(self.marker)
        with (closing(self.store.unlock(profile.identifier, self.password)) as session, session.bound(),
              closing(LynxDatabase()) as db, closing(DocumentStore()) as sources):
            conn = db.connection
            self.assertTrue(conn.execute("PRAGMA cipher_version").fetchone()[0].startswith("4."))
            self.assertEqual(conn.execute("PRAGMA temp_store").fetchone()[0], 2)
            self.assertEqual(conn.execute("PRAGMA trusted_schema").fetchone()[0], 0)
            self.assertTrue(db.fts_enabled and sources.fts_enabled)
            chat = db.start_conversation(self.marker)
            mid = db.save_message(chat, "user", self.marker)
            db.save_conversation_summary(chat, self.marker)
            fact = db.save_fact(self.marker, "personal", chat, mid)
            with conn:
                conn.execute("INSERT INTO fact_embeddings VALUES(?,?,?)", (fact, "local", self.marker.encode()))
            self.assertTrue(db.search_conversations(self.marker))
            session.put("attachments", self.marker, self.marker.encode())
            session.put("appearance", "wallpaper.webp", self.marker.encode())
            save_settings(LynxSettings(user_name=self.marker, reasoning_mode="deep"))
            save_appearance(Appearance(wallpaper=str(self.external / self.marker)))
            self.assertIn("created", write_playground_file(self.marker + ".md", self.marker))
            denied = write_playground_file(self.marker + ".md", "discard")
            self.assertTrue("Refused" in denied and profile.identifier not in denied)
            content = read_text_file("playground/" + self.marker + ".md")
            self.assertTrue(self.marker in content and profile.identifier not in content)
            collection = sources.add(self.marker, doc)
            self.assertEqual(sources.refresh(collection).indexed, 1)
            self.assertEqual(len(sources.search(collection, self.marker, "id", Cancellation())), 1)
            self.assertEqual(validate_database(conn, profile.identifier), "personal")
            with conn:
                conn.execute("UPDATE messages SET content=?", (self.marker + " changed",))
                self.assertTrue(Path(str(session.path) + "-journal").is_file())
                self.assert_private()
            path = session.path
        with closing(self.store.unlock(profile.identifier, self.password)) as session, session.bound():
            with closing(LynxDatabase()) as db:
                self.assertEqual(db.connection.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
                db.save_message(1, "assistant", self.marker)
                self.assertTrue(Path(str(path) + "-wal").is_file())
                self.assert_private()
        self.assert_private()
        with closing(sqlite3.connect(path)) as plain, self.assertRaises(sqlite3.DatabaseError):
            plain.execute("SELECT * FROM sqlite_master").fetchall()
        with closing(self.store.unlock(profile.identifier, self.password)) as session, session.bound():
            with closing(LynxDatabase()) as db:
                self.assertTrue(db.latest_summary(1) == self.marker)
                self.assertEqual(load_settings().reasoning_mode, "deep")

    def test_conflicting_profiles_cannot_share_ids_facts_or_jobs(self) -> None:
        profiles = [self.store.create(name, self.password) for name in ("A", "B")]
        paths = []
        for p, pet in zip(profiles, ("Luna", "Miso")):
            with (closing(self.store.unlock(p.identifier, self.password)) as session, session.bound(),
                  closing(LynxDatabase()) as db, closing(DocumentStore()) as library):
                paths.append(session.path)
                chat = db.start_conversation()
                text = "My cat is named " + pet + "."
                message = db.save_message(chat, "user", text)
                db.save_message(chat, "assistant", "Saved", reply_to=message, extract=True)
                self.assertEqual((chat, message), (1, 1))
                self.assertFalse(db.list_facts())
                self.assertFalse(library.collections())
                self.assertFalse(load_settings().user_name)
                self.assertNotIn("created", read_text_file("playground/item"))
                save_settings(LynxSettings(user_name=pet, tts_enabled=pet == "Luna"))
                self.assertIn("created", write_playground_file("item", pet))
                event = threading.Event()

                def extract(worker_db, content, cid, mid):
                    self.assertIs(active_session(), session)
                    self.assertEqual((content, cid, mid), (text, chat, message))
                    worker_db.save_fact(content, "family", cid, mid)
                    event.set()
                    return []

                scheduler = InferenceScheduler(db.db_path, extract=extract)
                try:
                    scheduler.wake()
                    self.assertTrue(event.wait(3))
                finally:
                    scheduler.shutdown()
        for p, pet, other in ((profiles[0], "Luna", "Miso"), (profiles[1], "Miso", "Luna")):
            with (closing(self.store.unlock(p.identifier, self.password)) as session, session.bound(),
                  closing(LynxDatabase()) as db):
                self.assertIn(pet, db.list_facts()[0]["fact"])
                self.assertFalse(db.search_conversations(other))
                self.assertIn(pet, read_text_file("playground/item"))
                self.assertEqual(load_settings().user_name, pet)
                self.assertEqual(load_settings().tts_enabled, pet == "Luna")
                for path in paths:
                    self.assertTrue(read_text_file(str(path)).startswith("Refused:"))

    def test_manifest_groups_only_read_decisions_without_losing_events(self) -> None:
        profile = self.store.create("Catalog")
        for index in range(129):
            (self.external / f"row{index}.md").write_text(self.marker)
        with (closing(self.store.unlock(profile.identifier)) as session, session.bound(),
              closing(DocumentStore()) as store):
            collection = store._current(store.add("Trip", self.external))
            with patch.object(session, "audit_batch", wraps=session.audit_batch) as batch:
                manifest = store._manifest(collection, Cancellation())
                self.assertEqual(len(manifest), 129)
                self.assertEqual([len(call.args[0]) for call in batch.call_args_list], [128, 128, 4])
            events = [json.loads(row[0]) for row in store.connection.execute(
                "SELECT event FROM lynx_audit ORDER BY id"
            )]
            events = [e for e in events if e["operation"] == "document_discover"]
            self.assertEqual(len(events), 260)
            self.assertEqual([e["event_id"] for e in events[::2]], [e["event_id"] for e in events[1::2]])
            with get_permission_manager().discovery_audit(), patch.object(session, "audit", side_effect=OSError):
                self.assertIn("Refused", write_playground_file("new.txt", self.marker))
            self.assertFalse(session.contains("playground", "new.txt"))
        self.assert_private()

    def test_links_traversal_attachments_indexing_search_and_playground_denied(self) -> None:
        a, b = self.store.create("First"), self.store.create("Second", self.password)
        vault = self.store.directory / b.identifier / DATABASE
        header = vault.parent / HEADER
        alias = self.external / "readme.txt"
        alias.symlink_to(header)
        hard = self.external / "copy.txt"
        os.link(header, hard)
        (self.external / "dir").symlink_to(vault.parent)
        with closing(self.store.unlock(a.identifier)) as session, session.bound(), closing(DocumentStore()) as store:
            for path in (vault, header, alias, hard, self.external / "dir" / HEADER,
                         self.store.directory / a.identifier / ".." / b.identifier / HEADER):
                self.assertTrue(read_text_file(str(path)).startswith("Refused:"))
                self.assertTrue(load_attachment_context([str(path)]).errors)
                with self.assertRaises(TurnFailure):
                    store.add("Other", path)
            self.assertNotIn("copy.txt", list_directory(str(self.external)))
            self.assertNotIn("readme.txt", search_file_names(str(self.external), "readme"))
            found = search_text_files(str(self.external), "Second")
            self.assertIn("Scanned files: 0", found)
            self.assertNotIn('"name":"Second"', found)
            for path in (str(header), "../vault.db", "safe/../../other", "a/../link", "a\\b"):
                self.assertIn("Refused", write_playground_file(path, "discard"))
            for path in ("\x00", "~/\x00", "~unrelated-user/private"):
                self.assertIn("Refused", read_text_file(path))
                self.assertTrue(load_attachment_context([path]).errors)
            self.assertIn("Refused", write_playground_file("file\x00.txt", "discard"))
            manager = get_permission_manager()
            with patch.object(session, "audit", side_effect=OSError):
                self.assertIn("Refused", write_playground_file("no", "discard"))
        with self.assertRaises(ProfileError):
            manager.session.connect()
        with self.assertRaises(ProfileError):
            self.store.unlock(b.identifier, self.password)

    def test_failed_database_initialization_releases_the_exact_session(self) -> None:
        profile = self.store.create("Storage", self.password)
        for constructor, setup in (
            (LynxDatabase, "lynx_core.database.ensure_search_index"),
            (LynxDatabase, "lynx_core.database.LynxDatabase._enable_foreign_keys"),
            (DocumentStore, "lynx_core.document_store.DocumentStore._fts"),
        ):
            with self.subTest(step=setup):
                with closing(self.store.unlock(profile.identifier, self.password)) as session:
                    with session.bound(), patch(setup, side_effect=RuntimeError), self.assertRaises(RuntimeError):
                        constructor()
                self.assertTrue(session.closed)

    def test_unknown_database_version_is_never_modified_or_opened(self) -> None:
        profile = self.store.create("Future", self.password)
        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            with closing(session.connect()) as db, db:
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
            path = session.path
            original = path.read_bytes()
            with session.bound(), self.assertRaises(ProfileError):
                with closing(LynxDatabase()):
                    self.fail("An incompatible schema was opened")
        with self.assertRaises(ProfileError):
            with closing(self.store.unlock(profile.identifier, self.password)):
                self.fail("An incompatible profile was unlocked")
        self.assertEqual(path.read_bytes(), original)

    def test_session_does_not_close_or_allow_reentry_until_all_handles_finish(self) -> None:
        p = self.store.create("A")
        with closing(self.store.unlock(p.identifier)) as session:
            with closing(session.connect()):
                with self.assertRaises(ProfileError):
                    session.close()
                with self.assertRaises(ProfileError):
                    self.store.unlock(p.identifier)
        self.assertTrue(session.closed)
        self.assertFalse(any(session._key))
        with self.assertRaises(ProfileError):
            session.connect()
        with self.assertRaises(ProfileError), session.bound():
            self.fail("Closed capability was reinstated")

    def test_another_data_root_cannot_be_a_profile_or_archive_destination(self) -> None:
        first = self.store.create("Ada")
        other = ProfileStore(self.home / "other")
        second = other.create("Extern", self.password)
        directory = other.directory / second.identifier
        with closing(self.store.unlock(first.identifier)) as session, session.bound():
            with self.assertRaises(ProfileError):
                self.store.backup(session, "", directory / "copy.lynx")
            self.assertIn("Refused", read_text_file(str(directory / HEADER)))
        with self.assertRaises(ProfileError):
            ProfileStore(directory).list_profiles()
        for open_storage in (LynxDatabase, DocumentStore, load_settings):
            with self.assertRaises(ProfileError):
                open_storage(directory / "new")
        with self.assertRaises(ProfileError):
            save_settings(LynxSettings(), directory / "new")
        self.assertEqual({file.name for file in directory.iterdir()}, {HEADER, DATABASE})
        with closing(other.unlock(second.identifier, self.password)):
            pass

    def test_guest_destruction_leaves_no_profile_or_files(self) -> None:
        for _ in range(2):
            with (closing(self.store.guest()) as session, session.bound(),
                  closing(LynxDatabase()) as db):
                self.assertEqual(session.kind, "guest")
                self.assertFalse(db.list_recent_conversations())
                self.assertFalse(load_settings().user_name)
                db.save_message(db.start_conversation(), "user", self.marker)
                save_settings(LynxSettings(user_name=self.marker))
                write_playground_file("file", self.marker)
                with self.assertRaises(ProfileError):
                    self.store.backup(session, "", self.home / "guest.lynx")
        self.assertFalse(any(self.home.rglob("*.*")))

    def test_only_explicit_testing_profile_can_be_reset(self) -> None:
        personal = self.store.create("Testing", self.password)
        testing = self.store.create("Archive", self.password, testing=True)
        for p in (personal, testing):
            with closing(self.store.unlock(p.identifier, self.password)) as s, s.bound():
                self.assertIsNone(s.read("notes", "file"))
                s.put("notes", "file", b"keep")
                save_settings(LynxSettings(reasoning_mode="deep"))
        for p, password, confirmed in ((personal, self.password, True), (testing, self.password, False),
                                       (testing, "", True), (testing, "wrong", True)):
            with self.assertRaises(ProfileError):
                self.store.reset_testing(p.identifier, password, confirmed=confirmed)
        self.assertEqual(self.store.reset_testing(testing.identifier, self.password, confirmed=True), testing)
        with closing(self.store.unlock(testing.identifier, self.password)) as s, s.bound():
            self.assertEqual(s.kind, "testing")
            self.assertIsNone(s.read("notes", "file"))
            self.assertEqual(load_settings().reasoning_mode, "auto")
        with closing(self.store.unlock(personal.identifier, self.password)) as s:
            self.assertEqual(s.read("notes", "file"), b"keep")

    def test_encrypted_backup_restore_verifies_password_integrity_identity_and_collision(self) -> None:
        for protected in (True, False):
            password = self.password if protected else ""
            p = self.store.create(f"First {protected}", password)
            target = self.home / f"archive{protected}.lynx"
            with (closing(self.store.unlock(p.identifier, password)) as session, session.bound(),
                  closing(LynxDatabase()) as db):
                session.put("notes", "file", self.marker.encode())
                db.save_message(db.start_conversation(), "user", self.marker)
                self.store.backup(session, password, target)
                before = target.read_bytes()
                with self.assertRaises(ProfileError):
                    self.store.backup(session, password, target)
                with self.assertRaises(ProfileError):
                    self.store.backup(session, "incorrect", self.home / "bad.lynx")
                self.assertEqual(before, target.read_bytes())
            self.assert_private()
            for damaged in (before[:20], before[:-1], before + b"extra",
                            before[:500] + bytes([before[500] ^ 1]) + before[501:]):
                target.write_bytes(damaged)
                with self.assertRaises(ProfileError):
                    self.store.restore(target, password, "Copy")
            target.write_bytes(before)
            for path, attempt, name in ((target, "incorrect", "Copy"), (target, password, p.name),
                                        (target, password, "../bad"), (target.parent / ".." / target.name,
                                                                      password, "Copy")):
                with self.assertRaises(ProfileError):
                    self.store.restore(path, attempt, name)
            restored = self.store.restore(target, password, f"Copy {protected}")
            self.assertNotEqual(restored.identifier, p.identifier)
            self.assertEqual(restored.protected, p.protected)
            with (closing(self.store.unlock(restored.identifier, password)) as s, s.bound(),
                  closing(LynxDatabase()) as db):
                self.assertTrue(s.read("notes", "file") == self.marker.encode())
                self.assertTrue(db.search_conversations(self.marker))

    def test_failed_writes_and_interrupted_activation_preserve_original(self) -> None:
        p = self.store.create("First", self.password)
        target = self.home / "archive.lynx"
        with closing(self.store.unlock(p.identifier, self.password)) as session:
            session.put("notes", "one", b"keep")
            for method in ("snapshot", "sync_directory"):
                with patch("lynx_core.profile_backup." + method, side_effect=OSError(28, "full")):
                    with self.assertRaises(ProfileError):
                        self.store.backup(session, self.password, target)
                if target.exists():
                    # An fsync failure after publication can leave only a complete snapshot.
                    restored = self.store.restore(target, self.password, "After failure")
                    self.assertTrue(restored.protected)
                    target.unlink()
            with patch("lynx_core.profile_backup.atomic_move", side_effect=PermissionError), \
                    self.assertRaises(ProfileError):
                self.store.backup(session, self.password, target)
            self.assertFalse(target.exists())
            self.store.backup(session, self.password, target)
        with patch("lynx_core.profiles._activate", side_effect=OSError):
            with self.assertRaises(ProfileError):
                self.store.change_password(p.identifier, self.password, "new")
            with self.assertRaises(ProfileError):
                self.store.restore(target, self.password, "Copy")
        self.assertFalse(any(item.name.startswith(".") for item in self.store.directory.iterdir()))
        with closing(self.store.unlock(p.identifier, self.password)) as session:
            self.assertEqual(session.read("notes", "one"), b"keep")

    def test_failed_directory_sync_rolls_back_replacement_and_creation(self) -> None:
        profile = self.store.create("Original", self.password)
        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            session.put("notes", "one", b"before")
        for work in (lambda: self.store.change_password(profile.identifier, self.password, "new"),
                     lambda: self.store.create("Second")):
            with (patch("lynx_core.profiles.sync_directory", side_effect=[None, OSError(28, "full")]),
                  self.assertRaises(ProfileError)):
                work()
            self.assertEqual(self.store.list_profiles(), [profile])
            with closing(self.store.unlock(profile.identifier, self.password)) as session:
                self.assertEqual(session.read("notes", "one"), b"before")

    def test_double_failure_preserves_encrypted_original_for_recovery(self) -> None:
        profile = self.store.create("Original", self.password)
        path = self.store.directory / profile.identifier
        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            session.put("notes", "one", self.marker.encode())
        original = [(path / filename).read_bytes() for filename in (HEADER, DATABASE)]

        def fail_rollback(source, destination, *, exchange):
            if source == path:
                raise OSError(5, "I/O error")
            atomic_move(source, destination, exchange=exchange)

        with (patch("lynx_core.profiles.sync_directory", side_effect=[None, OSError(28, "full")]),
              patch("lynx_core.profiles.atomic_move", side_effect=fail_rollback),
              self.assertRaisesRegex(ProfileError, "interrupted")):
            self.store.change_password(profile.identifier, self.password, "replacement")
        preserved, = self.store.directory.glob(".stage-*")
        self.assertTrue(original == [(preserved / name).read_bytes() for name in (HEADER, DATABASE)])
        self.assertEqual(self.store.list_profiles(), [profile])
        with closing(self.store.unlock(profile.identifier, "replacement")) as session:
            self.assertTrue(session.read("notes", "one") == self.marker.encode())
        self.assert_private()

    def test_competing_writer_cannot_be_overwritten_when_publishing_a_backup(self) -> None:
        profile = self.store.create("Original", self.password)
        target = self.home / "same.lynx"

        def publish_competing_file(source, destination):
            destination.write_bytes(b"earlier file")
            atomic_move(source, destination)

        with (closing(self.store.unlock(profile.identifier, self.password)) as session,
              patch("lynx_core.profile_backup.atomic_move", side_effect=publish_competing_file),
              self.assertRaises(ProfileError)):
            self.store.backup(session, self.password, target)
        self.assertEqual(target.read_bytes(), b"earlier file")
        self.assertFalse(any(self.home.glob(".lynx-backup-*")))
        self.assert_private()

    def test_forced_interruption_during_backup_and_before_key_rotation(self) -> None:
        profile = self.store.create("Original", self.password)
        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            session.put("notes", "one", self.marker.encode())
        program = """
import os, sys
from pathlib import Path
from unittest.mock import patch
from lynx_core.profiles import ProfileStore
from lynx_core.profile_storage import protect_process
protect_process()
password = sys.stdin.read()
store = ProfileStore()
p, = store.list_profiles()
if sys.argv[1] == "backup":
    s = store.unlock(p.identifier, password)
    with patch("lynx_core.profile_backup.sync_directory", side_effect=lambda *_: os._exit(27)):
        store.backup(s, password, Path.home() / "copy.lynx")
else:
    with patch("lynx_core.profiles._activate", side_effect=lambda *a, **k: os._exit(27)):
        store.change_password(p.identifier, password, password + "2")
"""
        env = {**os.environ, "HOME": str(self.home), "LYNX_DATA_DIR": str(self.root),
               "TMPDIR": str(self.home)}
        for phase in ("backup", "rotate"):
            child = subprocess.run([sys.executable, "-B", "-c", program, phase], env=env,
                                   input=self.password.encode(), capture_output=True, timeout=20)
            self.assertEqual(child.returncode, 27)
            self.assertFalse(child.stdout or child.stderr)
            self.assert_private()
            self.assertEqual(self.store.list_profiles(), [profile])
            with closing(self.store.unlock(profile.identifier, self.password)) as session:
                self.assertTrue(session.read("notes", "one") == self.marker.encode())
        snapshot = self.home / "copy.lynx"
        self.assertEqual(snapshot.stat().st_nlink, 1)
        self.store.change_password(profile.identifier, self.password, self.password + "2")
        with self.assertRaises(ProfileError):
            self.store.restore(snapshot, self.password + "2", "Copy")
        restored = self.store.restore(snapshot, self.password, "Copy")
        with closing(self.store.unlock(restored.identifier, self.password)) as session:
            self.assertTrue(session.read("notes", "one") == self.marker.encode())
        self.assert_private()

    def test_cli_lock_clears_the_interactive_screen_before_returning_to_selection(self) -> None:
        for command, terminal, interactive in (
            ("switch", "xterm", True), ("lock", "dumb", True), ("logout", "xterm", False),
        ):
            with self.subTest(command=command):
                with (closing(self.store.guest()) as session, session.bound(),
                      patch.object(lynx, "start_llama_server"),
                      patch.object(lynx, "read_user_input", return_value=command),
                      patch.dict(os.environ, TERM=terminal), patch("sys.stdout", new_callable=StringIO) as out,
                      patch.object(out, "isatty", return_value=interactive)):
                    self.assertTrue(lynx.run_chat())
                    self.assertEqual(out.getvalue().endswith("\x1b[2J\x1b[H"), interactive and terminal != "dumb")

    def test_042_cli_creation_retry_requires_password_or_a_separate_choice(self) -> None:
        for response in ("", "OPEN"):
            with (patch("lynx.read_user_input", side_effect=["c", "", "c", "New", response, "q"]),
                  patch("lynx._password", side_effect=[self.password, self.password, ""]),
                  patch("builtins.print")):
                result = lynx.select_profile(self.store)
            if not response:
                self.assertIsNone(result)
                self.assertFalse(self.store.list_profiles())
            else:
                with closing(result):
                    self.assertFalse(result.profile.protected)
                    self.assertEqual(result.profile.name, "New")

    def test_cli_selection_never_starts_a_session_on_rejected_password(self) -> None:
        p = self.store.create("Console", self.password)
        with (patch("lynx.read_user_input", side_effect=["1", "1", "q"]),
              patch("lynx._password", side_effect=["", "invalid"]),
              patch("builtins.print"), patch("lynx.start_llama_server") as start):
            self.assertIsNone(lynx.select_profile(self.store))
            start.assert_not_called()
        with (patch("lynx.read_user_input", return_value="1"),
              patch("lynx._password", return_value=self.password),
              patch("builtins.print"), closing(lynx.select_profile(self.store)) as s):
            self.assertEqual(s.profile, p)
            with (s.bound(), patch("lynx.start_llama_server"), patch("lynx.read_user_input", return_value="lock")):
                self.assertTrue(lynx.run_chat())
        self.assert_private()

    def test_managed_session_never_reuses_an_unowned_llama_slot(self) -> None:
        with (closing(self.store.guest()) as session, session.bound(),
              patch("lynx_core.model_server.is_server_running", return_value=True),
              patch("lynx_core.model_server.server_process", None),
              patch("lynx_core.model_server.subprocess.Popen") as start):
            args = build_server_command()
            self.assertEqual(args[args.index("--cache-ram") + 1], "0")
            from lynx_core.model_http import ModelError
            with self.assertRaises(ModelError):
                start_llama_server()
            start.assert_not_called()

    def test_forced_interruption_does_not_leave_plaintext_or_destroy_commits(self) -> None:
        program = """
import sys, os
from lynx_core.profiles import ProfileStore
from lynx_core.profile_storage import protect_process
from lynx_core.database import LynxDatabase
protect_process()
password, marker = sys.stdin.read().split()
store = ProfileStore()
p = store.create('Interrupted',password)
session = store.unlock(p.identifier,password)
with session.bound():
    db = LynxDatabase()
    db.connection.execute("PRAGMA journal_mode=WAL")
    db.save_message(db.start_conversation(), "user", marker)
    db.connection.execute("UPDATE messages SET content=?", (marker+' pending',))
    os._exit(23)
"""
        env = {**os.environ, "HOME": str(self.home), "LYNX_DATA_DIR": str(self.root), "TMPDIR": str(self.home)}
        child = subprocess.run([sys.executable, "-c", program], input=(self.password + " " + self.marker).encode(),
                               env=env, timeout=20, capture_output=True)
        self.assertEqual(child.returncode, 23)
        self.assertFalse(child.stdout or child.stderr)
        self.assert_private()
        p, = self.store.list_profiles()
        with (closing(self.store.unlock(p.identifier, self.password)) as s, s.bound(),
              closing(LynxDatabase()) as db):
            self.assertTrue(db.list_recent_messages()[0]["content"] == self.marker)
        self.assert_private()

    def test_occupied_or_reassigned_port_receives_no_private_payload(self) -> None:
        from lynx_core.model_http import CHAT_ROUTE, ModelError, request_json
        from tests.local_http import server

        traffic = []
        status = 200

        def record(handler, payload):
            traffic.append((handler.path, payload, bool(handler.headers.get("Authorization"))))
            handler.respond({"status": "ok"}, status)

        with (closing(self.store.guest()) as session, session.bound(), server(record) as port):
            settings = LynxSettings(port=port)
            for status in (200, 503):
                with (patch("lynx_core.model_server.subprocess.Popen") as start,
                      patch("pathlib.Path.is_file", return_value=True), self.assertRaises(ModelError)):
                    start_llama_server(settings)
                start.assert_not_called()
            self.assertEqual(traffic, [("/health", None, False)] * 2)
            for route in (CHAT_ROUTE, "/tokenize", "/apply-template", "/health"):
                with self.assertRaises(ModelError):
                    request_json(settings, route, {"content": self.marker})
            self.assertEqual(traffic, [("/health", None, False)] * 2)

    def test_managed_child_uses_ephemeral_authentication_and_forgets_it_on_restart(self) -> None:
        from http.client import HTTPConnection

        from lynx_core import model_server
        from lynx_core.model_http import CHAT_ROUTE, ModelError, request_json
        from tests.local_http import Handler, LoopbackServer

        program = self.home / "loopback"
        program.write_text(f"#!{sys.executable}\n" + """
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import TCPServer
class LocalServer(HTTPServer):
    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

args = sys.argv
def option(name):
    return args[args.index(name) + 1]

with open(option("--api-key-file")) as f:
    key = f.read().strip()
assert len(key) == 64 and key not in str(args) and key not in str(os.environ)
assert "LLAMA_API_KEY" not in os.environ and "LLAMA_ARG_LOG_FILE" not in os.environ
assert "--offline" in args and os.environ["HF_HUB_OFFLINE"] == "1"
assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        public = self.path == "/health"
        header = self.headers.get("Authorization")
        if (public and header) or (not public and header != "Bearer " + key):
            self.send_error(401)
            return
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.dumps({"status": "ok", "cache": json.loads(data or b"{}").get("cache_prompt")}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    do_POST = do_GET
LocalServer((option("--host"), int(option("--port"))), Handler).serve_forever()
""")
        program.chmod(0o700)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            settings = LynxSettings(port=probe.getsockname()[1], startup_timeout=4)
        with (closing(self.store.guest()) as session, session.bound(),
              patch.object(model_server, "LLAMA_SERVER_BIN", program),
              patch.object(model_server, "LLAMA_CPP_DIR", self.home),
              patch.dict(os.environ, LLAMA_API_KEY="ignore", LLAMA_ARG_LOG_FILE="ignore")):
            previous = ""
            for _ in range(2):
                start_llama_server(settings)
                try:
                    child = model_server.server_process
                    self.assertTrue(bool(session.model_token) and previous != session.model_token)
                    self.assertFalse(session.model_token in str(child.args))
                    with closing(HTTPConnection(settings.host, settings.port, timeout=2)) as http:
                        http.request("GET", "/props", headers={"Authorization": "Bearer " + previous})
                        self.assertEqual(http.getresponse().status, 401)
                    self.assertEqual(request_json(settings, "/props")["status"], "ok")
                    response = request_json(settings, CHAT_ROUTE, {"content": self.marker})
                    self.assertIs(response["cache"], False)
                    previous = session.model_token
                    for file in self.home.rglob("*"):
                        if file.is_file():
                            self.assertFalse(previous.encode() in file.read_bytes())
                    self.assert_private()
                finally:
                    model_server.stop_llama_server()
                self.assertIsNotNone(child.poll())
                self.assertFalse(session.model_token)
                # A new service can reclaim the same endpoint. Never send it a prompt.
                traffic = []
                with LoopbackServer((settings.host, settings.port), Handler) as httpd:
                    httpd.handle_request_data = lambda *args: traffic.append(True)
                    httpd.timeout = 2
                    worker = threading.Thread(target=httpd.handle_request)
                    worker.start()
                    try:
                        with self.assertRaises(ModelError):
                            request_json(settings, CHAT_ROUTE, {"content": self.marker}, timeout=2)
                    finally:
                        worker.join(3)
                self.assertFalse(traffic)
                self.assertFalse(worker.is_alive())

    def test_unbound_tools_and_guest_cannot_use_profile_or_legacy_files(self) -> None:
        from lynx_core.permission_manager import PermissionManager

        p = self.store.create("Console", self.password)
        header = self.store.directory / p.identifier / HEADER
        legacy = self.root / "settings.json"
        legacy.write_text(self.marker)
        self.assertTrue(read_text_file(str(header)).startswith("Refused:"))
        self.assertTrue(write_playground_file("locked.txt", self.marker).startswith("Refused:"))
        stale_manager = PermissionManager(home_dir=self.home)
        with closing(self.store.guest()) as session, session.bound():
            self.assertTrue(read_text_file(str(header)).startswith("Refused:"))
            self.assertTrue(read_text_file(str(legacy)).startswith("Refused:"))
            self.assertTrue(read_text_file(str(legacy), permission_manager=stale_manager)
                            .startswith("Refused:"))
            with self.assertRaises(ProfileError):
                LynxDatabase(self.store.directory / p.identifier / DATABASE)
            with self.assertRaises(ProfileError):
                DocumentStore(self.store.directory / p.identifier / DATABASE)
        self.assertFalse(stale_manager.audit_path.exists())

    def test_shared_asset_paths_do_not_admit_profile_aliases(self):
        from lynx_core.model_http import ModelError
        from lynx_core.text_to_speech import PiperSynthesizer

        p = self.store.create("Owner", self.password)
        path = self.store.directory / p.identifier / DATABASE
        model, voice = self.external / "tiny.gguf", self.external / "fixture.onnx"
        model.symlink_to(path)
        voice.symlink_to(path)
        with closing(self.store.guest()) as session, session.bound():
            for name in (str(model), str(path), "../../profiles/x", "https://invalid.example/asset"):
                with self.assertRaises(ModelError):
                    build_server_command(LynxSettings(model_name=name))
            self.assertIn("outside", PiperSynthesizer(voice).availability_error())
            manager = get_permission_manager()
            for category, filename in (("voices", "asset.onnx"), ("models", "local.gguf")):
                shared = self.root / category / filename
                self.assertTrue(manager.permits_asset(shared, category))
                self.assertFalse(manager.is_read_path_permitted(shared))
                self.assertFalse(manager.permits_asset(path, category))
            self.assertIn("-hf", build_server_command())
