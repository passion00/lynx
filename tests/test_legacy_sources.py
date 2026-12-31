"""Private v0.3 collections in synthetic installations and separate restores."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from lynx_core.database import LynxDatabase
from lynx_core.document_store import DocumentStore
from lynx_core.file_tools import read_text_file_content, write_playground_file
from lynx_core.model_http import Cancellation
from lynx_core.permission_manager import PermissionManager
from lynx_core.profile_backup import read_backup, write_backup
from lynx_core.profile_storage import FileAccess, ProfileError
from lynx_core.profiles import ProfileStore
from lynx_core.turn_types import Mode, ModeDecision, Tool, ToolResult, TurnFailure, TurnReport


class LegacySources(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.home / "installation"
        self.project.mkdir()
        self.enterContext(patch("lynx_core.legacy_profile.PROJECT_ROOT", self.project))
        self.password = uuid4().hex
        self.content = "Pazartesi yayla gezisi 8 km " + uuid4().hex
        self.note = self.project / "playground/trips/route.md"
        self.external = self.home / "route.md"

    def install(self, *, custom: bool = False, fts: bool = True) -> None:
        root = self.home / "separate/catalog" if custom else self.project / "data"
        self.store = ProfileStore(root)
        with closing(LynxDatabase(root / "lynx.db")) as db:
            db.save_message(db.start_conversation(), "user", "Bilingual records")
        manager = PermissionManager(home_dir=self.home, playground_dir=self.project / "playground",
                                    audit_path=root / "permission_audit.jsonl")
        write_playground_file("trips/route.md", self.content, permission_manager=manager)
        self.assertEqual(self.note.read_text(), self.content)
        self.external.write_text("Isparta yayla tatili")
        self.index = root / "sources/index.sqlite3"
        with closing(DocumentStore(self.index, manager=manager, use_fts=fts)) as store:
            self.inside = store.add("Note", self.note)
            self.folder = store.add("Folder", self.project / "playground")
            self.outside = store.add("External", self.external)
            for key in (self.inside, self.folder, self.outside):
                self.assertEqual(store.refresh(key).indexed, 1)
                self.assertEqual(len(store.search(key, "yayla", "before", Cancellation())), 1)

    def adopt(self, **choices):
        review = self.store.legacy_inventory()
        profile = self.store.adopt("First", self.password, inventory=review, **choices)
        self.archive, = (self.store.root / "backups").glob("*.lynx")
        restored = self.store.restore(self.archive, self.password, "Restored")
        self.assertNotEqual(profile.identifier, restored.identifier)
        return profile, restored

    def check_search(self, store, *, private: bool) -> None:
        entries = {item.id: item for item in store.collections()}
        self.assertEqual(set(entries), {self.inside, self.folder, self.outside})
        self.assertFalse(entries[self.outside].issues)
        cancel = Cancellation()
        external, = store.search(self.outside, "yayla", "after", cancel)
        self.assertEqual(external.text, self.external.read_text())
        with patch.object(store.access, "read", side_effect=AssertionError("Opened a disk source")):
            for key in (self.inside, self.folder):
                hits = store.search(key, "yayla", "after", cancel)
                if private:
                    self.assertFalse(entries[key].issues)
                    hit, = hits
                    self.assertEqual(hit.text, self.content)
                    self.assertEqual(hit.citation.filename, "route.md")
                    self.assertEqual(store.read(hit.citation, "after", cancel), self.content)
                    store.revalidate([hit], "after", cancel)
                    self.assertEqual(len(store.search(key, "yayla", "complete", cancel,
                                                      require_complete=True)), 1)
                else:
                    self.assertFalse(hits)
                    self.assertIn("Keep the originals", " ".join(entries[key].issues))
                    with self.assertRaises(TurnFailure):
                        store.search(key, "yayla", "after", cancel, require_complete=True)
                    with self.assertRaises(TurnFailure):
                        list(store.record_inventory([key], set(), cancel))

    def test_042_bound_notes_search_in_both_copies_after_verified_cleanup(self) -> None:
        self.install()
        original = self.index.read_bytes()
        profile, restored = self.adopt()
        self.assertEqual(self.index.read_bytes(), original)
        self.assertEqual(self.note.read_text(), self.content)
        with (closing(self.store.unlock(profile.identifier, self.password)) as session, session.bound(),
              closing(DocumentStore()) as docs):
            self.check_search(docs, private=True)
            self.assertTrue(read_text_file_content(str(self.note)).is_error)
            self.assertEqual(read_text_file_content("playground/trips/route.md").content, self.content)
            with self.assertRaises(TurnFailure):
                docs.add("Plaintext", self.note)
            self.store.cleanup_legacy(session, self.password, confirmed=True)
            self.assertFalse(self.note.exists())
            self.assertFalse(self.index.exists())
            self.assertTrue(self.external.exists())
        for item in (profile, restored):
            with closing(self.store.unlock(item.identifier, self.password)) as session, session.bound():
                for fts in (True, False):
                    with closing(DocumentStore(use_fts=fts)) as docs:
                        self.assertEqual(docs.fts_enabled, fts)
                        self.check_search(docs, private=True)
                        self.assertEqual(docs.refresh(self.inside).unchanged, 1)
                        docs.clear(self.folder)
                        self.assertFalse(docs.search(self.folder, "yayla", "x", Cancellation()))
                        self.assertEqual(docs.refresh(self.folder).indexed, 1)
                        self.check_search(docs, private=True)
        for path in (*self.store.directory.rglob("*"), self.archive):
            if path.is_file():
                self.assertNotIn(self.content.encode(), path.read_bytes())

    def test_042_custom_root_retry_switch_lock_and_current_note_freshness(self) -> None:
        self.install(custom=True, fts=False)
        with (patch("lynx_core.profiles.write_backup", side_effect=OSError("interrupted")),
              self.assertRaises(ProfileError)):
            self.store.adopt("First", self.password)
        self.assertFalse(self.store.list_profiles())
        self.assertEqual(self.note.read_text(), self.content)
        profile, restored = self.adopt()
        self.note.write_text("plaintext replacement yayla")
        with (closing(self.store.unlock(profile.identifier, self.password)) as first, first.bound(),
              closing(DocumentStore(use_fts=False)) as docs):
            self.check_search(docs, private=True)
            self.assertTrue(read_text_file_content(str(self.note)).is_error)
            reference = docs.search(self.inside, "yayla", "live", Cancellation())[0].citation
            report = TurnReport("live", ModeDecision(Mode.AUTO, Mode.INSTANT, "Source lookup"),
                                (ToolResult("live", "read", Tool.READ, "", citations=(reference,)),))
            self.assertEqual(docs.open_citation(report, reference.handle, Cancellation()), self.content)
            with (closing(self.store.unlock(restored.identifier, self.password)) as other, other.bound(),
                  closing(DocumentStore()) as restored_docs):
                with self.assertRaises(TurnFailure):
                    docs.search(self.inside, "yayla", "live", Cancellation())
                with self.assertRaises(TurnFailure):
                    restored_docs.read(reference, "live", Cancellation())
                with self.assertRaises(TurnFailure):
                    restored_docs.open_citation(report, reference.handle, Cancellation())
                self.check_search(restored_docs, private=True)
            first.set_file_access(FileAccess(False, False))
            self.assertFalse(docs.search(self.outside, "yayla", "live", Cancellation()))
            self.assertEqual(docs.read(reference, "live", Cancellation()), self.content)
            first.set_file_access(FileAccess())
            first.put("playground", "trips/route.md", b"changed yayla", replace=True)
            with self.assertRaises(TurnFailure):
                docs.read(reference, "live", Cancellation())
            self.check_search(docs, private=False)
            with closing(first.connect()) as db, db:
                db.execute("DELETE FROM lynx_objects WHERE category='playground'")
            self.check_search(docs, private=False)
            first.put("playground", "trips/route.md", self.content.encode())
            self.check_search(docs, private=True)
        self.assertTrue(first.closed)
        with self.assertRaises(ProfileError):
            DocumentStore()
        with (closing(self.store.unlock(profile.identifier, self.password)) as unlocked, unlocked.bound(),
              closing(DocumentStore()) as current):
            with self.assertRaises(TurnFailure):
                current.read(reference, "live", Cancellation())
            self.check_search(current, private=True)
        with (closing(self.store.guest()) as guest, guest.bound(), closing(DocumentStore()) as empty):
            self.assertFalse(empty.collections())
            with self.assertRaises(TurnFailure):
                empty.read(reference, "live", Cancellation())

    def test_042_ordinary_external_selection_is_not_reclassified_on_next_unlock(self) -> None:
        catalog = ProfileStore(self.home / "personal")
        person = catalog.create("First", self.password)
        external = self.home / "garden/playground/trips/route.md"
        external.parent.mkdir(parents=True)
        external.write_text("External yayla itinerary")
        archive = self.home / "garden.lynx"
        with closing(catalog.unlock(person.identifier, self.password)) as session, session.bound():
            write_playground_file("trips/route.md", self.content)
            with closing(DocumentStore()) as docs:
                key = docs.add("Garden", external)
                self.assertEqual(docs.refresh(key).indexed, 1)
            catalog.backup(session, self.password, archive)
        copy = catalog.restore(archive, self.password, "Separate")
        for profile in (person, copy):
            with (closing(catalog.unlock(profile.identifier, self.password)) as session,
                  session.bound(), closing(DocumentStore()) as docs):
                collection, = docs.collections()
                self.assertFalse(collection.issues)
                hit, = docs.search(key, "yayla", "trip", Cancellation())
                self.assertEqual(hit.text, external.read_text())
                self.assertEqual(session.read("playground", "trips/route.md"), self.content.encode())
                session.set_file_access(FileAccess(False, False))
                self.assertFalse(docs.search(key, "yayla", "trip", Cancellation()))

    def test_042_forged_passage_is_flagged_in_live_and_restored_sources(self) -> None:
        self.install(custom=True, fts=False)
        with closing(sqlite3.connect(self.index)) as old, old:
            old.execute("UPDATE passages SET text='incorrect yayla' WHERE revision IN "
                        "(SELECT revision FROM documents WHERE collection_id<>?)", (self.outside,))
        for item in self.adopt():
            with closing(self.store.unlock(item.identifier, self.password)) as session, session.bound():
                with closing(DocumentStore()) as docs:
                    self.check_search(docs, private=False)
                    self.assertTrue(docs.refresh(self.inside).issues)
                    docs.clear(self.folder)
                with closing(DocumentStore(use_fts=False)) as docs:
                    self.check_search(docs, private=False)
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
        self.assertTrue(self.index.exists())
        self.assertEqual(self.note.read_text(), self.content)

    def test_042_malformed_reference_and_wrong_folder_identity_cannot_authorize_a_note(self) -> None:
        self.install()
        with closing(sqlite3.connect(self.index)) as old, old:
            old.execute("UPDATE documents SET relative='renamed.md' WHERE collection_id=?", (self.inside,))
            old.execute("UPDATE collections SET identity='0:0' WHERE id=?", (self.folder,))
        for item in self.adopt():
            with (closing(self.store.unlock(item.identifier, self.password)) as session, session.bound(),
                  closing(DocumentStore()) as docs):
                self.check_search(docs, private=False)
                self.assertEqual(session.read("playground", "trips/route.md"), self.content.encode())
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
        self.assertTrue(self.index.exists())
        self.assertEqual(self.note.read_text(), self.content)

    def test_042_missing_source_and_same_name_in_a_different_root_cannot_rebind(self) -> None:
        self.install()
        alternate = self.store.root / "playground/trips/route.md"
        alternate.parent.mkdir(parents=True)
        alternate.write_text(self.content)
        with self.assertRaisesRegex(ProfileError, "Choose"):
            self.store.adopt("First", self.password)
        for profile in self.adopt(playground=self.store.root / "playground"):
            with (closing(self.store.unlock(profile.identifier, self.password)) as session, session.bound(),
                  closing(DocumentStore()) as docs):
                self.assertEqual(session.read("playground", "trips/route.md"), self.content.encode())
                self.check_search(docs, private=False)
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
        self.assertEqual(self.note.read_bytes(), alternate.read_bytes())

    def test_042_absent_private_file_retains_collections_and_persistent_issue(self) -> None:
        self.install()
        moved = self.note.rename(self.home / "saved.md")
        with self.assertRaisesRegex(ProfileError, "partial import"):
            self.store.adopt("First", self.password)
        for profile in self.adopt(allow_missing_notes=True):
            with (closing(self.store.unlock(profile.identifier, self.password)) as session, session.bound(),
                  closing(DocumentStore()) as docs):
                self.check_search(docs, private=False)
                self.assertIsNone(session.read("playground", "trips/route.md"))
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
        self.assertEqual(moved.read_text(), self.content)

    def test_042_missing_archive_bindings_prevent_cleanup_and_surface_on_older_restore(self) -> None:
        self.install()
        profile, _ = self.adopt()
        modified = self.home / "copy.lynx"
        with read_backup(self.archive, self.password, self.store.directory) as (identity, db):
            with db:
                self.assertEqual(db.execute("DELETE FROM lynx_objects WHERE category='legacy' "
                                            "AND name='sources'").rowcount, 1)
            write_backup(db, identity, self.password, modified)
        os.replace(modified, self.archive)
        with closing(self.store.unlock(profile.identifier, self.password)) as session:
            with self.assertRaisesRegex(ProfileError, "proof"):
                self.store.cleanup_legacy(session, self.password, confirmed=True)
        older = self.store.restore(self.archive, self.password, "Older copy")
        with (closing(self.store.unlock(older.identifier, self.password)) as session, session.bound(),
              closing(DocumentStore()) as docs):
            self.check_search(docs, private=False)
            self.assertTrue(read_text_file_content(str(self.note)).is_error)
        self.assertEqual(self.note.read_text(), self.content)

    def test_042_restore_keeps_unresolved_sources_when_old_copy_lacks_audit_and_note(self) -> None:
        self.install(custom=True)
        self.adopt()
        previous = self.home / "previous.lynx"
        with read_backup(self.archive, self.password, self.store.directory) as (identity, db):
            with db:
                db.execute("DELETE FROM lynx_objects WHERE category IN "
                           "('legacy','playground','legacy_snapshot','legacy_archive')")
                db.execute("UPDATE lynx_objects SET content=? WHERE category='legacy_cleanup'", (b"{}",))
            write_backup(db, identity, self.password, previous)
        restored = self.store.restore(previous, self.password, "Earlier")
        for fts in (True, False):
            with (closing(self.store.unlock(restored.identifier, self.password)) as session,
                  session.bound(), closing(DocumentStore(use_fts=fts)) as docs):
                self.assertFalse(session.contains("legacy_cleanup", "manifest"))
                self.assertIsNone(session.read("playground", "trips/route.md"))
                self.check_search(docs, private=False)
                self.assertTrue(read_text_file_content(str(self.note)).is_error)
                with self.assertRaises(ProfileError):
                    self.store.cleanup_legacy(session, self.password, confirmed=True)
        self.assertEqual(self.note.read_text(), self.content)
