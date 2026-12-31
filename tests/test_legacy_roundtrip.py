"""Disposable reproductions of the 8da7a70 and ad0eac6 writers. No historical code runs."""

from __future__ import annotations

import hashlib
import json
import os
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
from lynx_core.file_tools import read_text_file_content, write_playground_file
from lynx_core.legacy_inventory import LegacyFile
from lynx_core.legacy_profile import cleanup_supported
from lynx_core.memory_retriever import ranked_memories
from lynx_core.model_http import Cancellation
from lynx_core.permission_manager import PermissionKind, PermissionManager
from lynx_core.profile_backup import read_backup, write_backup
from lynx_core.profile_storage import DATABASE, HEADER, ProfileError
from lynx_core.profiles import ProfileStore
from lynx_core.settings import load_settings


class LegacyRoundTrip(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.home / "old installation"
        self.project.mkdir()
        self.root = self.home / "other" / "custom"
        self.root.mkdir(parents=True)
        self.enterContext(patch("lynx_core.legacy_profile.PROJECT_ROOT", self.project))
        self.marker = "Deneme" + uuid4().hex
        self.password = uuid4().hex

    def install(self, *, sources: bool = False, minimal: bool = False, fts: bool = True) -> None:
        self.store = ProfileStore(self.root)
        self.history = self.root / "lynx.db"
        # The other tables, migrations and triggers are shared with both releases.
        # Recreate the original NOT NULL writer independently of the new destination.
        with closing(sqlite3.connect(self.history)) as db, db:
            if minimal:
                db.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, fact TEXT)")
                db.execute("INSERT INTO facts VALUES(17, 'My cat is named Luna.')")
            else:
                db.execute("""
                    CREATE TABLE facts(
                        id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT, fact TEXT NOT NULL,
                        source_conversation_id INTEGER, source_message_id INTEGER,
                        created_at TEXT NOT NULL, updated_at TEXT, confidence REAL DEFAULT 1.0,
                        is_active INTEGER DEFAULT 1,
                        FOREIGN KEY(source_conversation_id) REFERENCES conversations(id) ON DELETE SET NULL,
                        FOREIGN KEY(source_message_id) REFERENCES messages(id) ON DELETE SET NULL
                    )
                """)
        with closing(LynxDatabase(self.history, use_fts=fts)) as db:
            self.assertEqual(db.connection.execute("PRAGMA user_version").fetchone()[0], 4)
            chat = db.start_conversation("Kedim · My cat")
            msg = db.save_message(chat, "user", "Kedimin adı Luna. " + self.marker)
            db.save_message(chat, "assistant", "I remember.", reply_to=msg, title=True)
            db.save_conversation_summary(chat, "Luna bir kedi.")
            db.save_web_source("wiki", "Kedi", "A cat", query="cat", conversation_id=chat)
            with db.connection:
                if minimal:
                    self.assertIsNone(db.list_facts()[0]["created_at"])
                    db.connection.execute(
                        "UPDATE facts SET source_conversation_id=?, source_message_id=? WHERE id=17",
                        (chat, msg),
                    )
                    fact = 17
                else:
                    fact = db.save_fact("My cat is named Luna.", "family", chat, msg)
                db.connection.execute("INSERT INTO fact_embeddings VALUES(?,?,?)",
                                      (fact, "local", struct.pack("<ff", 0.25, 0.75)))
            self.expected = {
                table: [dict(row) for row in db.connection.execute(f"SELECT * FROM {table}")]
                for table in ("conversations", "messages", "conversation_summaries", "web_sources",
                              "facts", "fact_terms", "fact_embeddings", "sqlite_sequence")
            }
            # Freeze the two writers' persistent field sets independently
            # of the importer's reference schema and compare actual values below.
            columns = {
                "conversations": "id title title_source started_at updated_at ended_at",
                "messages": "id conversation_id role content created_at recall_allowed needs_facts needs_title",
                "conversation_summaries": "id conversation_id summary created_at recall_allowed",
                "web_sources": "id conversation_id source_type title url query summary fetched_at",
                "facts": ("id category fact source_conversation_id source_message_id created_at updated_at "
                          "confidence is_active memory_key superseded_by"),
                "fact_terms": "term fact_id",
                "fact_embeddings": "fact_id provider vector",
            }
            for table, fields in columns.items():
                self.assertCountEqual(self.expected[table][0], fields.split())
        settings = {"user_name": "Öykü"}
        if sources:
            settings["reasoning_mode"] = "deep"
            self.external = self.home / "route.md"
            self.external.write_text("Pazartesi yürüyüş mesafesi: 8 km", encoding="utf-8")
            manager = PermissionManager(home_dir=self.home, audit_path=self.root / "permission_audit.jsonl")
            with closing(DocumentStore(self.root / "sources/index.sqlite3", manager=manager,
                                       use_fts=fts)) as store:
                self.collection = store.add("Dersler", self.external)
                self.assertEqual(store.refresh(self.collection).indexed, 1)
                # ad0eac6 indexed weekday aliases, before distance and activity aliases.
                with store.connection:
                    store.connection.execute(
                        "UPDATE passages SET terms=?", ("8 km mesafe mesafesi monday pazarte route yuruyus",)
                    )
                    if store.fts_enabled:
                        store.connection.execute("INSERT INTO source_fts(source_fts) VALUES('rebuild')")
                self.documents = {
                    table: [tuple(row) for row in store.connection.execute(f"SELECT * FROM {table}")]
                    for table in ("collections", "documents", "passages")
                }
        (self.root / "settings.json").write_text(json.dumps(settings))
        # Both permission managers chose PROJECT_ROOT/playground even with LYNX_DATA_DIR set.
        self.note = self.project / "playground" / "gezi" / "İzmir.txt"
        self.audit = self.root / "permission_audit.jsonl"
        manager = PermissionManager(home_dir=self.home, audit_path=self.audit,
                                    playground_dir=self.project / "playground")
        self.note_text = "Yarın · tomorrow " + self.marker
        write_playground_file("gezi/İzmir.txt", self.note_text, permission_manager=manager)
        self.assertTrue(self.note.read_text(encoding="utf-8") == self.note_text)
        self.assertIn(b"write_playground_file", self.audit.read_bytes())
        self.originals = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

    def unchanged(self) -> None:
        for path, data in self.originals.items():
            self.assertTrue(path.read_bytes() == data)

    def check_copies(self, *, sources: bool = False, minimal: bool = False,
                     playground: Path | None = None) -> None:
        review = self.store.legacy_inventory()
        self.assertEqual(review.playgrounds, (self.project / "playground",))
        self.assertIn("playground/gezi/İzmir.txt", review.names)
        profile = self.store.adopt("İpek", self.password, inventory=review, playground=playground)
        archive, = (self.root / "backups").glob("*.lynx")
        with self.assertRaises(ProfileError):
            self.store.restore(archive, "wrong", "Copy")
        with self.assertRaises(ProfileError):
            self.store.unlock(profile.identifier, "wrong")
        with read_backup(archive, self.password, self.store.directory) as (_, backup):
            # The archive also carries the independent, consistent source snapshots.
            snapshots = dict(backup.execute(
                "SELECT name,content FROM lynx_objects WHERE category='legacy_snapshot'"
            ))
            self.assertEqual(set(snapshots), {"lynx.db", "sources/index.sqlite3"} if sources else {"lynx.db"})
            self.assertTrue(snapshots["lynx.db"].startswith(b"SQLite format 3\0"))
            self.assertIn(self.marker.encode(), snapshots["lynx.db"])
            for name, content in snapshots.items():
                with closing(sqlite3.connect(":memory:")) as original:
                    original.deserialize(content)
                    original.row_factory = sqlite3.Row
                    if name == "lynx.db":
                        for table, expected in self.expected.items():
                            rows = original.execute(f"SELECT * FROM {table}")
                            self.assertCountEqual([dict(r) for r in rows], expected)
                    else:
                        for table, expected in self.documents.items():
                            rows = original.execute(f"SELECT * FROM {table}")
                            self.assertCountEqual([tuple(r) for r in rows], expected)
        restored = self.store.restore(archive, self.password, "Copy")
        for item in (profile, restored):
            with (closing(self.store.unlock(item.identifier, self.password)) as session, session.bound(),
                  closing(LynxDatabase()) as db):
                self.assertTrue(session.read("playground", "gezi/İzmir.txt") == self.note.read_bytes())
                self.assertTrue(session.read("legacy", "audit") == self.audit.read_bytes())
                self.assertIsNone(session.read("legacy_snapshot", "lynx.db"))
                self.assertEqual(session.contains("legacy_cleanup", "manifest"), item == profile)
                for table, expected in self.expected.items():
                    actual = [dict(row) for row in db.connection.execute(f"SELECT * FROM {table}")]
                    self.assertCountEqual(actual, expected)
                self.assertTrue(db.search_conversations(self.marker))
                self.assertTrue(read_text_file_content("playground/gezi/İzmir.txt").content == self.note_text)
                self.assertEqual(load_settings().user_name, "Öykü")
                self.assertEqual(load_settings().reasoning_mode, "deep" if sources else "auto")
                if sources:
                    with closing(DocumentStore()) as index:
                        for table, expected in self.documents.items():
                            rows = [tuple(r) for r in index.connection.execute(f"SELECT * FROM {table}")]
                            if table == "passages":  # Only the derived terms can change.
                                rows = [row[:-1] for row in rows]
                                expected = [row[:-1] for row in expected]
                            self.assertCountEqual(rows, expected)
                        self.assertTrue(index.search(self.collection, "walking distance", "id", Cancellation()))
                if minimal:
                    fact, = db.list_facts("Luna")
                    self.assertIsNone(fact["created_at"])
                    self.assertIsNone(fact["updated_at"])
                    hit = ranked_memories(db, "Kedimin adı ne?")[0]
                    self.assertEqual((hit.id, hit.conversation_id, hit.message_id), (17, 1, 1))
        for path in (*self.store.directory.rglob("*"), archive):
            if path.is_file():
                self.assertFalse(self.marker.encode() in path.read_bytes())
        self.unchanged()

    def test_041_custom_data_021_project_note_and_independent_restore(self) -> None:
        self.install()
        self.check_copies()

    def test_041_default_030_project_note_and_document_restore(self) -> None:
        self.root = self.project / "data"
        self.root.mkdir()
        self.install(sources=True)
        self.check_copies(sources=True)

    def test_041_moved_default_021_without_fts(self) -> None:
        self.root = self.project / "data"
        self.root.mkdir()
        self.install(fts=False)
        destination = self.home / "new project"
        destination.mkdir()
        with patch("lynx_core.legacy_profile.PROJECT_ROOT", destination):
            # The previous fixture treated the sole sibling of data/ as
            # consent. Check refusal first, then exercise the full round trip.
            with self.assertRaisesRegex(ProfileError, "Choose"):
                self.store.adopt("İpek", self.password, inventory=self.store.legacy_inventory())
            self.assertFalse(self.store.list_profiles())
            self.assertFalse((self.root / "backups").exists())
            self.unchanged()
            self.check_copies(playground=self.project / "playground")

    def test_042_unrelated_sibling_refusal_and_omission_never_read_it(self) -> None:
        root = self.home / "foreign" / "data"
        store = ProfileStore(root)
        with closing(LynxDatabase(root / "lynx.db")) as db:
            db.save_message(db.start_conversation(), "user", self.marker)
        other = root.parent / "playground" / "unrelated.txt"
        other.parent.mkdir()
        other.write_bytes(b"Unrelated bytes")
        before = (root / "lynx.db").read_bytes()
        original = LegacyFile.open

        def monitored(item, **options):
            self.assertNotEqual(item.path, other, "An unselected file was opened")
            return original(item, **options)

        with patch.object(LegacyFile, "open", monitored):
            review = store.legacy_inventory()
            self.assertTrue(review.needs_choice)
            self.assertEqual(review.origin(other.parent), "suggested")
            for options in ({}, {"inventory": review}, {"inventory": review, "allow_missing_notes": True},
                            {"inventory": review, "playground": other.parent, "omit_playground": True}):
                with self.assertRaises(ProfileError):
                    store.adopt("First", self.password, **options)
                self.assertFalse(store.list_profiles())
                self.assertFalse((root / "backups").exists())
            profile = store.adopt("First", self.password, inventory=review, omit_playground=True)
            archive, = (root / "backups").glob("*.lynx")
            restored = store.restore(archive, self.password, "Separate")
            for copy in (profile, restored):
                with closing(store.unlock(copy.identifier, self.password)) as session, session.bound():
                    self.assertIsNone(session.read("playground", other.name))
                    with closing(LynxDatabase()) as db:
                        self.assertTrue(db.search_conversations(self.marker))
                    for project in (None, other.parent.parent):
                        with self.assertRaises(ProfileError):
                            store.cleanup_legacy(session, self.password, confirmed=True, project_root=project)
        self.assertEqual(other.read_bytes(), b"Unrelated bytes")
        self.assertEqual((root / "lynx.db").read_bytes(), before)

    def test_042_selection_and_matching_audit_count_do_not_prove_ownership(self) -> None:
        self.root = self.project / "data"
        self.root.mkdir()
        self.install()
        with patch("lynx_core.legacy_profile.PROJECT_ROOT", self.home / "new"):
            review = self.store.legacy_inventory()
            with self.assertRaises(ProfileError):
                self.store.adopt("A", inventory=review)
            selected = self.project / "playground"
            profile = self.store.adopt("A", inventory=review, playground=selected)
            archive, = (self.root / "backups").glob("*.lynx")
            for copy in (profile, self.store.restore(archive, "", "Another")):
                with closing(self.store.unlock(copy.identifier)) as session:
                    self.assertEqual(session.read("playground", "gezi/İzmir.txt"), self.originals[self.note])
                    if copy == profile:
                        proof = session.read("legacy_cleanup", "manifest")
                        self.assertEqual(json.loads(proof)["selection"], "suggested")
                        self.assertFalse(cleanup_supported(proof))
                    for parent in (None, self.project):
                        with self.assertRaises(ProfileError):
                            self.store.cleanup_legacy(session, "", confirmed=True, project_root=parent)
            self.unchanged()

    def test_042_unsafe_suggestion_can_only_be_left_out(self) -> None:
        self.root = self.home / "unrelated" / "data"
        self.root.mkdir(parents=True)
        self.store = ProfileStore(self.root)
        (self.root / "settings.json").write_text("{}")
        candidate = self.root.parent / "playground"
        outside = self.home / "outside"
        outside.mkdir()
        file = outside / "note.md"
        file.write_text(self.marker)
        candidate.symlink_to(outside, target_is_directory=True)
        review = self.store.legacy_inventory()
        self.assertEqual(review.unavailable, (candidate,))
        self.assertFalse(review.playgrounds)
        self.assertNotIn("playground/note.md", review.names)
        with self.assertRaises(ProfileError):
            self.store.legacy_inventory(project_root=self.root.parent)
        with self.assertRaises(ProfileError):
            self.store.adopt("A", inventory=review, playground=candidate)
        profile = self.store.adopt("A", inventory=review, omit_playground=True)
        with closing(self.store.unlock(profile.identifier)) as session:
            self.assertIsNone(session.read("playground", file.name))
            with self.assertRaises(ProfileError):
                self.store.cleanup_legacy(session, "", confirmed=True)
        self.assertTrue(candidate.is_symlink())
        self.assertEqual(file.read_text(), self.marker)

    def test_042_identified_moved_project_must_match_again_at_cleanup(self) -> None:
        self.root = self.project / "data"
        self.root.mkdir()
        self.install()
        another = self.home / "unrelated" / "playground" / "gezi" / self.note.name
        another.parent.mkdir(parents=True)
        another.write_text("other note")
        with patch("lynx_core.legacy_profile.PROJECT_ROOT", self.home / "new"):
            review = self.store.legacy_inventory(project_root=self.project)
            self.assertEqual(review.origin(self.project / "playground"), "identified")
            owner = self.store.adopt("Owner", self.password, inventory=review)
            archive, = (self.root / "backups").glob("*.lynx")
            restored = self.store.restore(archive, self.password, "Copy")
            with closing(self.store.unlock(owner.identifier, self.password)) as session:
                for parent in (None, self.home / "unrelated"):
                    with self.assertRaises(ProfileError):
                        self.store.cleanup_legacy(session, self.password, confirmed=True, project_root=parent)
                    self.unchanged()
                self.store.cleanup_legacy(session, self.password, confirmed=True, project_root=self.project)
            self.assertFalse(self.note.exists())
            self.assertFalse(self.history.exists())
            self.assertEqual(another.read_text(), "other note")
            with closing(self.store.unlock(restored.identifier, self.password)) as session:
                self.assertEqual(session.read("playground", "gezi/İzmir.txt"), self.originals[self.note])

    def test_042_previous_proofs_in_both_authenticated_copies_are_ineligible(self) -> None:
        self.install()
        profile = self.store.adopt("Owner", self.password)
        archive, = (self.root / "backups").glob("*.lynx")
        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            proof = json.loads(session.read("legacy_cleanup", "manifest"))
            self.assertTrue(proof["complete"])
            old = {key: proof[key] for key in ("complete", "files", "snapshots")}
            old.update(format="lynx-legacy-041", directories=proof["locations"]["directories"],
                       roots=[item[0] for item in proof["locations"]["roots"]])
            for data in ({name: entry[-1] for name, entry in old["files"].items()}, old):
                content = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
                self.assertFalse(cleanup_supported(content))
                session.put("legacy_cleanup", "manifest", content, replace=True)
                replacement = self.home / "previous.lynx"
                with read_backup(archive, self.password, self.store.directory) as (identity, db):
                    with db:
                        db.execute("DELETE FROM lynx_objects WHERE category='legacy_archive'")
                        db.execute("UPDATE lynx_objects SET content=? WHERE category='legacy_cleanup'", (content,))
                    write_backup(db, identity, self.password, replacement)
                os.replace(replacement, archive)
                with self.assertRaisesRegex(ProfileError, "proof"):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
                self.unchanged()

    def test_042_files_only_cleanup_needs_the_complete_migration_archive(self) -> None:
        store = ProfileStore(self.root)
        settings = self.root / "settings.json"
        settings.write_text(json.dumps({"user_name": "Deniz"}))
        original = self.project / "playground/note.txt"
        original.parent.mkdir()
        original.write_text(self.marker)
        owner = store.adopt("First", self.password)
        archive, = (self.root / "backups").glob("*.lynx")
        saved = archive.read_bytes()
        ordinary = self.home / "ordinary.lynx"
        incomplete = self.home / "incomplete.lynx"
        with read_backup(archive, self.password, store.directory) as (identity, db):
            self.assertFalse(db.execute("SELECT 1 FROM lynx_objects WHERE category='legacy_snapshot'").fetchall())
            with db:
                self.assertEqual(db.execute("DELETE FROM lynx_objects WHERE category='playground'").rowcount, 1)
            write_backup(db, identity, self.password, incomplete)
        with closing(store.unlock(owner.identifier, self.password)) as session:
            store.backup(session, self.password, ordinary)
            for replacement in (ordinary, incomplete):
                os.replace(replacement, archive)
                with self.assertRaises(ProfileError):
                    store.cleanup_legacy(session, self.password, confirmed=True)
                self.assertEqual(original.read_text(), self.marker)
                self.assertTrue(settings.is_file())
            archive.write_bytes(saved)
            separate = store.restore(archive, self.password, "Copy")
            store.cleanup_legacy(session, self.password, confirmed=True)
        self.assertFalse(settings.exists() or original.exists())
        with closing(store.unlock(separate.identifier, self.password)) as restored:
            self.assertEqual(restored.read("playground", original.name), self.marker.encode())
            self.assertEqual(json.loads(restored.read("settings", "desktop"))["user_name"], "Deniz")
            self.assertFalse(restored.contains("legacy_archive", "inventory"))
            self.assertFalse(restored.contains("legacy_cleanup", "manifest"))

    def test_042_pending_rollback_mode_writer_blocks_adoption_until_closed(self) -> None:
        self.install()
        review = self.store.legacy_inventory()
        with closing(sqlite3.connect(self.history)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.assertFalse(self.history.with_name("lynx.db-journal").exists())
            with self.assertRaisesRegex(ProfileError, "lock"):
                self.store.adopt("Owner", self.password, inventory=review)
            writer.rollback()
        self.assertFalse(self.store.list_profiles())
        self.assertFalse((self.root / "backups").exists())
        self.unchanged()
        self.check_copies()

    def test_042_cleanup_refuses_writer_alias_and_same_bytes_at_new_identity(self) -> None:
        self.install()
        profile = self.store.adopt("Owner")
        with closing(self.store.unlock(profile.identifier)) as session:
            with closing(sqlite3.connect(self.history)) as writer:
                writer.execute("BEGIN IMMEDIATE")
                with self.assertRaisesRegex(ProfileError, "lock"):
                    self.store.cleanup_legacy(session, "", confirmed=True)
                writer.rollback()
            self.unchanged()
            alias = self.home / "alias.txt"
            os.link(self.note, alias)
            with self.assertRaises(ProfileError):
                self.store.cleanup_legacy(session, "", confirmed=True)
            self.note.unlink()
            self.note.write_bytes(alias.read_bytes())
            with (patch.object(LegacyFile, "open", side_effect=AssertionError("Opened a replacement")),
                  self.assertRaises(ProfileError)):
                self.store.cleanup_legacy(session, "", confirmed=True)
            self.assertEqual(alias.read_bytes(), self.originals[self.note])
            self.unchanged()

    def test_042_rollback_does_not_overwrite_concurrent_recreation(self) -> None:
        self.install()
        owner = self.store.adopt("Owner")
        unlink = os.unlink
        recreated = False

        def write_during_unlink(path, *args, **kwargs):
            nonlocal recreated
            unlink(path, *args, **kwargs)
            if str(path).startswith(".lynx-cleanup-") and not recreated:
                recreated = True
                self.note.write_text("new version")

        with closing(self.store.unlock(owner.identifier)) as session:
            with (patch("lynx_core.legacy_profile.os.unlink", side_effect=write_during_unlink),
                  self.assertRaisesRegex(ProfileError, "interrupted")):
                self.store.cleanup_legacy(session, "", confirmed=True)
            self.assertTrue(recreated)
            self.assertTrue(session.contains("legacy_cleanup", "manifest"))
        self.assertEqual(self.note.read_text(), "new version")
        hidden, = self.note.parent.glob(".lynx-cleanup-*")
        self.assertEqual(hidden.read_bytes(), self.originals[self.note])
        self.assertEqual(self.history.read_bytes(), self.originals[self.history])

    def test_041_custom_030_without_fts_explicit_moved_root_cleanup(self) -> None:
        self.install(sources=True, fts=False)
        destination = self.home / "new project"
        destination.mkdir()
        with patch("lynx_core.legacy_profile.PROJECT_ROOT", destination):
            with self.assertRaisesRegex(ProfileError, "old project folder"):
                self.store.adopt("Owner", self.password)
            self.assertFalse(self.store.list_profiles())
            self.unchanged()
            review = self.store.legacy_inventory(project_root=self.project)
            self.assertIn("playground/gezi/İzmir.txt", review.names)
            profile = self.store.adopt("Owner", self.password, inventory=review)
            archive, = (self.root / "backups").glob("*.lynx")
            recovered = self.store.restore(archive, self.password, "Restored")
            with closing(self.store.unlock(profile.identifier, self.password)) as session:
                self.assertTrue(session.read("playground", "gezi/İzmir.txt") == self.note.read_bytes())
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
                self.unchanged()
                self.store.cleanup_legacy(session, self.password, confirmed=True, project_root=self.project)
            self.assertFalse(self.history.exists())
            self.assertFalse(self.note.exists())
            self.assertTrue(self.external.exists())
            with (closing(self.store.unlock(recovered.identifier, self.password)) as session,
                  session.bound(), closing(DocumentStore()) as sources):
                self.assertTrue(read_text_file_content("playground/gezi/İzmir.txt").content == self.note_text)
                self.assertTrue(sources.search(self.collection, "walking distance", "id", Cancellation()))

    def test_041_acknowledged_missing_playground_never_grants_cleanup(self) -> None:
        self.install()
        with patch("lynx_core.legacy_profile.PROJECT_ROOT", self.home):
            review = self.store.legacy_inventory()
            self.assertFalse(review.playgrounds)
            with self.assertRaisesRegex(ProfileError, "playground"):
                self.store.adopt("Owner", allow_missing_notes=True)
            profile = self.store.adopt("Owner", inventory=review, allow_missing_notes=True)
            with closing(self.store.unlock(profile.identifier)) as session:
                self.assertFalse(json.loads(session.read("legacy_cleanup", "manifest"))["complete"])
                with self.assertRaisesRegex(ProfileError, "proof"):
                    self.store.cleanup_legacy(session, "", confirmed=True)
            self.unchanged()

    def test_041_one_remaining_note_does_not_prove_every_save_was_imported(self) -> None:
        self.install()
        playground = self.project / "playground"
        manager = PermissionManager(home_dir=self.home, audit_path=self.audit, playground_dir=playground)
        write_playground_file("second.txt", "İkinci not", permission_manager=manager)
        archived_note = (playground / "second.txt").rename(self.home / "separate.txt")
        review = self.store.legacy_inventory()
        self.assertIn("playground/gezi/İzmir.txt", review.names)
        with self.assertRaisesRegex(ProfileError, "old project folder"):
            self.store.adopt("Owner", inventory=review)
        self.assertFalse(self.store.list_profiles())
        self.assertFalse((self.root / "backups").exists())
        owner = self.store.adopt("Owner", inventory=review, allow_missing_notes=True)
        archive, = (self.root / "backups").glob("*.lynx")
        restored = self.store.restore(archive, "", "Restored")
        for profile in (owner, restored):
            with closing(self.store.unlock(profile.identifier)) as session:
                self.assertEqual(session.read("playground", "gezi/İzmir.txt"), self.originals[self.note])
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, "", confirmed=True)
        self.assertEqual(archived_note.read_text(encoding="utf-8"), "İkinci not")
        self.assertEqual(self.note.read_bytes(), self.originals[self.note])
        self.assertEqual(self.history.read_bytes(), self.originals[self.history])

    def test_041_failed_writes_and_interrupted_saves_have_different_inventory_risks(self) -> None:
        from lynx_core.legacy_profile import prepare_legacy

        self.install()
        manager = PermissionManager(home_dir=self.home, audit_path=self.audit,
                                    playground_dir=self.project / "playground")
        write_playground_file("gezi/İzmir.txt", "duplicate", permission_manager=manager)
        write_playground_file("../escape.txt", "outside", permission_manager=manager)
        self.assertEqual(self.note.read_bytes(), self.originals[self.note])
        self.assertFalse((self.project / "escape.txt").exists())
        with prepare_legacy(self.root, self.store.legacy_inventory()) as prepared:
            self.assertFalse(prepared.missing_notes)
            self.assertTrue(json.loads(prepared.manifest())["complete"])

        pending = manager.check(PermissionKind.PLAYGROUND_WRITE, "unfinished.txt", "write_playground_file")
        self.assertTrue(pending.allowed and pending.audit_recorded)
        with self.assertRaisesRegex(ProfileError, "old project folder"):
            self.store.adopt("Owner", inventory=self.store.legacy_inventory())
        self.assertFalse(self.store.list_profiles())
        self.assertFalse((self.root / "backups").exists())

    def test_041_minimal_facts_upgraded_to_four_unknown_dates_and_provenance(self) -> None:
        self.install(minimal=True, fts=False)
        self.check_copies(minimal=True)

    def test_041_moved_installation_and_duplicate_names_need_an_explicit_choice(self) -> None:
        self.install(sources=True)
        other = self.root / "playground/gezi/İzmir.txt"
        other.parent.mkdir(parents=True)
        other.write_text("different")
        new_project = self.home / "new"
        new_project.mkdir()
        with patch("lynx_core.legacy_profile.PROJECT_ROOT", new_project):
            review = self.store.legacy_inventory(project_root=self.project)
            self.assertCountEqual(review.playgrounds, [self.project / "playground", self.root / "playground"])
            with self.assertRaisesRegex(ProfileError, "Choose"):
                self.store.adopt("İpek", inventory=review)
            self.assertFalse(self.store.list_profiles())
            self.unchanged()
            profile = self.store.adopt("İpek", inventory=review, playground=self.project / "playground")
            archive, = (self.root / "backups").glob("*.lynx")
            restored = self.store.restore(archive, "", "Second")
            for copy in (profile, restored):
                with closing(self.store.unlock(copy.identifier)) as session:
                    self.assertTrue(session.read("playground", "gezi/İzmir.txt") == self.note.read_bytes())
                    with self.assertRaises(ProfileError):
                        self.store.cleanup_legacy(session, "", confirmed=True, project_root=self.project)
            self.assertEqual(other.read_text(), "different")
            self.unchanged()

    def test_041_reject_custom_notes_and_unexpected_persistent_schema_before_staging(self) -> None:
        self.install(sources=True)
        for database, sql in (
            (self.history, "CREATE TABLE custom_notes(note TEXT); INSERT INTO custom_notes VALUES('özel')"),
            (self.history, "CREATE TABLE lynx_search_extra(id INTEGER)"),
            (self.history, "ALTER TABLE facts ADD COLUMN extra TEXT"),
            (self.history, "ALTER TABLE facts ADD COLUMN hidden AS (fact) VIRTUAL"),
            (self.history, "CREATE VIEW extra AS SELECT * FROM facts"),
            (self.history, "CREATE TRIGGER hidden AFTER INSERT ON facts BEGIN DELETE FROM facts; END"),
            (self.root / "sources/index.sqlite3", "CREATE TABLE custom_notes(note TEXT)"),
            (self.root / "sources/index.sqlite3", "ALTER TABLE passages ADD COLUMN extra TEXT"),
        ):
            with self.subTest(sql=sql):
                with closing(sqlite3.connect(database)) as db:
                    db.executescript(sql)
                before = database.read_bytes()
                with (patch.object(self.store, "_stage", side_effect=AssertionError("late rejection")),
                      self.assertRaisesRegex(ProfileError, "schema|table|column|structure") as caught):
                    self.store.adopt("Owner")
                self.assertNotIn("özel", str(caught.exception))
                self.assertNotIn(str(self.home), str(caught.exception))
                self.assertTrue(database.read_bytes() == before)
                self.assertFalse(self.store.list_profiles())
                database.write_bytes(self.originals[database])

    def test_041_invalid_inventory_and_replacement_after_review_stop_adoption(self) -> None:
        self.install()
        for parent in (self.project / ".." / "old installation", Path("relative"), self.home / "missing"):
            with self.assertRaises(ProfileError):
                self.store.legacy_inventory(project_root=parent)
        for path in (self.root / "unexpected.txt", self.root / "sources/extra.sqlite3"):
            path.parent.mkdir(exist_ok=True)
            path.write_text("extra")
            with self.assertRaises(ProfileError):
                self.store.adopt("One")
            path.unlink()
        link = self.note.parent / "other"
        link.symlink_to(self.home, target_is_directory=True)
        with self.assertRaises(ProfileError):
            self.store.adopt("One")
        link.unlink()
        os.link(self.note, link)
        with self.assertRaises(ProfileError):
            self.store.adopt("One")
        link.unlink()
        review = self.store.legacy_inventory()
        self.note.write_text("changed")
        with self.assertRaisesRegex(ProfileError, "changed"):
            self.store.adopt("One", inventory=review)
        self.assertFalse(self.store.list_profiles())

    def test_041_changed_during_archive_write_or_incomplete_copy_never_activates(self) -> None:
        from lynx_core import profiles

        self.install()
        write = profiles.write_backup

        def changed(*args, **kwargs):
            write(*args, **kwargs)
            self.note.write_text("changed during backup")

        with (patch.object(profiles, "write_backup", changed), self.assertRaises(ProfileError)):
            self.store.adopt("One")
        self.assertFalse(self.store.list_profiles())
        self.assertEqual(self.note.read_text(), "changed during backup")
        self.assertTrue(self.history.read_bytes() == self.originals[self.history])

        def omit(source, *args, **kwargs):
            with source:
                source.execute("DELETE FROM lynx_objects WHERE category='playground'")
            write(source, *args, **kwargs)

        with (patch.object(profiles, "write_backup", omit), self.assertRaises(ProfileError)):
            self.store.adopt("Two")
        self.assertFalse(self.store.list_profiles())
        self.assertTrue(self.note.exists())
        self.assertFalse(list((self.root / "backups").glob("*.lynx")))

    def test_041_truncated_serialized_database_is_rejected_before_staging(self) -> None:
        from functools import partial

        class IncompleteImage(sqlite3.Connection):
            def serialize(self, *, name: str = "main") -> bytes:
                return super().serialize(name=name)[:-1]

        self.install()
        connect = partial(sqlite3.connect, factory=IncompleteImage)
        with (patch("lynx_core.legacy_database.sqlite3.connect", connect),
              patch.object(self.store, "_stage", side_effect=AssertionError("late rejection")),
              self.assertRaisesRegex(ProfileError, "backup is incomplete")):
            self.store.adopt("Owner", self.password)
        self.assertFalse(self.store.list_profiles())
        self.assertFalse((self.root / "backups").exists())
        self.unchanged()

    def test_041_cleanup_demands_complete_live_and_archived_proof(self) -> None:
        self.install()
        profile = self.store.adopt("Owner", self.password)
        archive, = (self.root / "backups").glob("*.lynx")
        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            proof = session.read("legacy_cleanup", "manifest")

            def blocked() -> None:
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
                self.unchanged()

            old = {p.relative_to(self.root).as_posix(): hashlib.sha256(data).hexdigest()
                   for p, data in self.originals.items() if p.is_relative_to(self.root)}
            session.put("legacy_cleanup", "manifest", json.dumps(old, sort_keys=True).encode(), replace=True)
            # Even matching old flat manifests cannot prove completeness.
            alternative = self.home / "duplicate.lynx"
            self.store.backup(session, self.password, alternative)
            complete = archive.read_bytes()
            archive.write_bytes(alternative.read_bytes())
            blocked()
            session.put("legacy_cleanup", "manifest", proof, replace=True)
            # An ordinary backup has the vault proof but lacks the source snapshots.
            ordinary = self.home / "ordinary.lynx"
            self.store.backup(session, self.password, ordinary)
            archive.write_bytes(ordinary.read_bytes())
            blocked()
            archive.write_bytes(complete)
            extra = self.note.parent / "late.txt"
            extra.write_text("new")
            blocked()
            extra.unlink()
            with closing(session.connect()) as db, db:
                db.execute("DELETE FROM lynx_objects WHERE category='playground'")
            blocked()
            session.put("playground", "gezi/İzmir.txt", self.note.read_bytes())
            archive.write_bytes(complete[:-17])
            blocked()
            with self.assertRaises(ProfileError):
                self.store.restore(archive, self.password, "Invalid")
            self.assertEqual(self.store.list_profiles(), [profile])
            archive.write_bytes(complete)
            self.store.cleanup_legacy(session, self.password, confirmed=True)
            self.assertFalse(self.note.exists())
            self.assertFalse(self.history.exists())
            self.assertTrue(archive.exists())

    def test_041_database_extensions_and_late_backup_replacement_block_cleanup(self) -> None:
        from lynx_core import legacy_profile

        self.install()
        profile = self.store.adopt("Owner", self.password)
        archive, = (self.root / "backups").glob("*.lynx")
        move = legacy_profile._Removal.move

        def swap(removal):
            move(removal)
            if removal.item.name == "lynx.db":
                new = archive.with_suffix(".tmp")
                new.write_bytes(archive.read_bytes())
                os.replace(new, archive)

        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            with patch.object(legacy_profile._Removal, "move", swap), self.assertRaises(ProfileError):
                self.store.cleanup_legacy(session, self.password, confirmed=True)
            self.unchanged()
            self.assertTrue(session.contains("legacy_cleanup", "manifest"))
            with closing(sqlite3.connect(self.history)) as db, db:
                db.execute("CREATE TABLE custom_notes(note TEXT)")
                db.execute("INSERT INTO custom_notes VALUES('Önemli')")
            with self.assertRaisesRegex(ProfileError, "schema"):
                self.store.cleanup_legacy(session, self.password, confirmed=True)
            with closing(sqlite3.connect(self.history)) as db:
                self.assertEqual(db.execute("SELECT note FROM custom_notes").fetchone(), ("Önemli",))

    def test_041_authenticated_but_incomplete_backup_or_missing_proof_blocks_cleanup(self) -> None:
        self.install()
        profile = self.store.adopt("Owner", self.password)
        archive, = (self.root / "backups").glob("*.lynx")
        # Simulate a faulty conversion with valid authentication and matching
        # manifests, including the full original image, but one missing record.
        incomplete = self.home / "incomplete.lynx"
        with read_backup(archive, self.password, self.store.directory) as (identity, db):
            with db:
                self.assertEqual(db.execute("DELETE FROM fact_embeddings").rowcount, 1)
            write_backup(db, identity, self.password, incomplete)
        original = archive.read_bytes()
        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            archive.write_bytes(incomplete.read_bytes())
            with self.assertRaisesRegex(ProfileError, "round-trip"):
                self.store.cleanup_legacy(session, self.password, confirmed=True)
            self.unchanged()
            archive.write_bytes(original)
            with closing(session.connect()) as live, live:
                live.execute("DELETE FROM lynx_objects WHERE category='legacy_cleanup'")
            with self.assertRaisesRegex(ProfileError, "proof"):
                self.store.cleanup_legacy(session, self.password, confirmed=True)
            self.unchanged()

    def test_041_matching_manifests_cannot_attest_to_their_own_incomplete_snapshot(self) -> None:
        self.install()
        owner = self.store.adopt("Owner", self.password)
        archive, = (self.root / "backups").glob("*.lynx")
        damaged = self.home / "incomplete-image.lynx"
        with read_backup(archive, self.password, self.store.directory) as (identity, db):
            # Simulate a converter that recorded the checksum of a truncated
            # image. The converted tables, authentication and both proofs agree.
            manifest = json.loads(db.execute(
                "SELECT content FROM lynx_objects WHERE category='legacy_cleanup'"
            ).fetchone()[0])
            short = db.execute(
                "SELECT content FROM lynx_objects WHERE category='legacy_snapshot' AND name='lynx.db'"
            ).fetchone()[0][:4096]
            manifest["snapshots"]["lynx.db"] = hashlib.sha256(short).hexdigest()
            proof = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
            with db:
                db.execute("UPDATE lynx_objects SET content=? WHERE category='legacy_snapshot' AND name='lynx.db'",
                           (short,))
                db.execute("UPDATE lynx_objects SET content=? WHERE category='legacy_cleanup'", (proof,))
            write_backup(db, identity, self.password, damaged)
        os.replace(damaged, archive)
        with closing(self.store.unlock(owner.identifier, self.password)) as session:
            session.put("legacy_cleanup", "manifest", proof, replace=True)
            with self.assertRaisesRegex(ProfileError, "proof"):
                self.store.cleanup_legacy(session, self.password, confirmed=True)
        self.unchanged()

    def test_041_commit_changed_at_activation_rolls_back_destination(self) -> None:
        from lynx_core import profiles

        self.install()
        publish = profiles.atomic_move

        def change(stage, destination, **kwargs):
            publish(stage, destination, **kwargs)
            if destination.parent == self.store.directory and stage.name.startswith(".stage-"):
                self.note.write_text("newer")

        with patch.object(profiles, "atomic_move", change), self.assertRaisesRegex(ProfileError, "changed"):
            self.store.adopt("One")
        self.assertEqual(self.note.read_text(), "newer")
        self.assertFalse(self.store.list_profiles())
        self.assertFalse(list(self.store.directory.iterdir()))

    def test_041_wal_commits_and_sequence_survive_separate_restore(self) -> None:
        self.install()
        with closing(sqlite3.connect(self.history)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            writer.execute("UPDATE messages SET content='committed Türkçe' WHERE id=1")
            writer.execute("UPDATE sqlite_sequence SET seq=401 WHERE name='messages'")
            writer.commit()
            writer.execute("UPDATE messages SET content='not committed' WHERE id=1")
            profile = self.store.adopt("WAL", self.password)
            archive, = (self.root / "backups").glob("*.lynx")
            # Open the original SQLite image alone without the writer's WAL or
            # the converted profile. Only this isolated synthetic fixture is plaintext.
            with (read_backup(archive, self.password, self.store.directory) as (_, backup),
                  tempfile.TemporaryDirectory(dir=self.home) as empty):
                image = Path(empty) / "recovered.db"
                image.write_bytes(backup.execute(
                    "SELECT content FROM lynx_objects WHERE category='legacy_snapshot' AND name='lynx.db'"
                ).fetchone()[0])
                with closing(sqlite3.connect(image.as_uri() + "?immutable=1", uri=True)) as independent:
                    self.assertEqual(independent.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                    self.assertEqual(independent.execute("SELECT content FROM messages WHERE id=1").fetchone(),
                                     ("committed Türkçe",))
                    self.assertEqual(independent.execute(
                        "SELECT seq FROM sqlite_sequence WHERE name='messages'"
                    ).fetchone(), (401,))
            restored = self.store.restore(archive, self.password, "Recovered")
            with closing(self.store.unlock(profile.identifier, self.password)) as session:
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
            writer.rollback()
        for copy in (profile, restored):
            with (closing(self.store.unlock(copy.identifier, self.password)) as session,
                  session.bound(), closing(LynxDatabase()) as db):
                self.assertEqual(db.get_conversation_messages(1)[0]["content"], "committed Türkçe")
                self.assertTrue(db.search_conversations("Türkçe"))
                self.assertFalse(db.search_conversations("not committed"))
                self.assertEqual(db.save_message(1, "user", "next"), 402)

    def test_041_interrupted_cleanup_restores_all_pinned_originals(self) -> None:
        self.install()
        profile = self.store.adopt("Owner")
        unlink = os.unlink
        removed = 0

        def fail_second(path, *args, **kwargs):
            nonlocal removed
            if str(path).startswith(".lynx-cleanup-"):
                removed += 1
                if removed == 2:
                    raise OSError("interrupted")
            return unlink(path, *args, **kwargs)

        with closing(self.store.unlock(profile.identifier)) as session:
            with patch("lynx_core.legacy_profile.os.unlink", side_effect=fail_second), self.assertRaises(ProfileError):
                self.store.cleanup_legacy(session, "", confirmed=True)
            self.assertEqual(removed, 2)
            self.assertTrue(session.contains("legacy_cleanup", "manifest"))
        self.unchanged()
        self.assertFalse(list(self.home.rglob(".lynx-cleanup-*")))

    def test_041_archive_unreadable_or_restore_activation_interrupted(self) -> None:
        from lynx_core import profiles

        self.install(sources=True)
        with patch("lynx_core.profiles.read_backup", side_effect=ProfileError("invalid")), self.assertRaises(ProfileError):
            self.store.adopt("Owner")
        self.assertFalse(self.store.list_profiles())
        self.unchanged()
        profile = self.store.adopt("Owner")
        backup = self.root / "backups" / f"legacy-{profile.identifier}.lynx"
        with patch("lynx_core.profiles._activate", side_effect=OSError), self.assertRaises(ProfileError):
            self.store.restore(backup, "", "Restored")
        self.assertEqual(self.store.list_profiles(), [profile])
        publish = profiles.atomic_move
        for filename in (DATABASE, HEADER):
            def replace_file(stage, destination, **kwargs):
                publish(stage, destination, **kwargs)
                if stage.name.startswith(".stage-"):
                    path = destination / filename
                    other = destination / "replacement"
                    other.write_bytes(path.read_bytes())
                    os.replace(other, path)

            with (self.subTest(filename=filename), patch.object(profiles, "atomic_move", replace_file),
                  self.assertRaisesRegex(ProfileError, "changed during activation")):
                self.store.restore(backup, "", "Restored")
            self.assertEqual(self.store.list_profiles(), [profile])
        self.assertFalse(list(self.store.directory.glob(".stage-*")))
        self.unchanged()
