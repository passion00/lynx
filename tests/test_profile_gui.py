"""Real Qt navigation, SQLCipher and session boundaries with synthetic local inputs."""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import Mock, patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QHelpEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QPushButton

from lynx_core.database import LynxDatabase
from lynx_core.document_store import DocumentStore
from lynx_core.model_http import ModelError
from lynx_core.model_response import ModelResponse
from lynx_core.panels import PathPicker, SettingsPage
from lynx_core.profile_backup import read_backup
from lynx_core.profile_storage import ProfileError, active_session
from lynx_core.profiles import ProfileStore
from lynx_core.settings import load_settings, save_settings
from lynx_core.source_dialog import DetailsDialog, SourceAction, SourceJob
from lynx_core.text_to_speech import TextToSpeechService
from lynx_core.turn import TurnServices
from lynx_gui import LynxMainWindow, SessionView


class ProfileDesktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("lynx_core.legacy_profile.PROJECT_ROOT", self.home))
        self.store = ProfileStore(self.home / "profiles-home")
        self.password = uuid4().hex
        self.marker = "Synthetic" + uuid4().hex
        self.callback_errors = []
        self.enterContext(patch.object(
            sys, "excepthook", lambda kind, value, tb: self.callback_errors.append(kind.__name__)
        ))
        self.start = self.enterContext(patch("lynx_gui.start_llama_server"))
        self.stop = self.enterContext(patch("lynx_gui.stop_llama_server"))
        self.summarize = self.enterContext(patch("lynx_gui.summarize_and_store_current_conversation"))
        self.ask = self.enterContext(patch("lynx_gui.ask_model", return_value=ModelResponse("", "OK")))
        self.extract = self.enterContext(patch("lynx_gui.extract_and_store_facts", return_value=[]))
        self.enterContext(patch("lynx_gui.generate_semantic_title")).return_value.title = "Example"
        for module in ("context_budget", "reasoning"):
            self.enterContext(patch(f"lynx_core.{module}.request_json", side_effect=ModelError()))
        self.open_shell()

    def open_shell(self) -> None:
        self.window = LynxMainWindow(self.store)
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()
        self.addCleanup(self.release, self.window)

    def release(self, window) -> None:
        if window.isVisible():
            window.request_exit()
            self.wait(lambda: not window.isVisible())
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertIsNone(active_session())
        self.assertEqual(self.callback_errors, [])

    def wait(self, predicate, timeout=8) -> None:
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            sleep(0.003)
        self.fail(f"Qt work did not settle. Callback errors {self.callback_errors}")

    def settled(self) -> None:
        self.wait(lambda: not self.window.busy)
        self.assertEqual(self.callback_errors, [])

    def one_window(self) -> None:
        self.app.processEvents()
        self.assertIsNone(self.app.activeModalWidget())
        self.assertEqual([w for w in self.app.topLevelWidgets() if w.isVisible()], [self.window])

    def create(self, name="İpek", *, password="", testing=False):
        win = self.window
        win.picker.create.click()
        form = win.pages.current
        form.name.setText(name)
        form.testing.setChecked(testing)
        form.new.setText(password)
        form.confirm.setText(password)
        form.apply.click()
        self.settled()
        self.assertIsNone(win.pages.current)
        self.assertIsNone(win.view)
        self.assertIsNone(active_session())
        return win.picker.names.currentItem().data(Qt.ItemDataRole.UserRole)

    def enter(self, name="İpek", password=""):
        win = self.window
        picker = win.picker
        item, = picker.names.findItems(name, Qt.MatchFlag.MatchExactly)
        picker.names.setCurrentItem(item)
        QTest.keyClick(picker.names, Qt.Key.Key_Return)
        if password:
            form = win.pages.current
            self.assertEqual(form.password.echoMode(), QLineEdit.EchoMode.Password)
            form.password.setText(password)
            QTest.keyClick(form.password, Qt.Key.Key_Return)
        self.settled()
        self.assertIsNotNone(win.view)
        self.wait(lambda: not win.view._threads and win.view.scheduler.idle)
        self.assertEqual(win.session.profile.name, name)
        self.assertIs(active_session(), win.session)
        self.one_window()
        return win.view

    def lock(self) -> None:
        win = self.window
        session = win.session
        win.lock_button.click()
        self.assertTrue(win.wait.isVisible())
        self.assertFalse(win.view.isVisible())
        self.settled()
        self.assertTrue(session.closed)
        self.assertIsNone(win.session)
        self.assertIsNone(win.view)
        self.assertTrue(win.picker.isVisible())
        self.assertIsNone(active_session())
        self.one_window()

    def security(self):
        view = self.window.view
        view.show_settings()
        page = view.pages.current
        page.list.setCurrentRow(page.categories.index("Privacy & security"))
        self.one_window()
        return page.content

    def test_first_run_fullscreen_toggle_minimize_keyboard_navigation_and_exit(self):
        win = self.window
        self.start.assert_not_called()
        self.assertIsNone(active_session())
        self.assertTrue(win.isFullScreen())
        self.assertTrue(win.picker.create.hasFocus())
        self.assertEqual(win.picker.names.count(), 0)
        self.assertFalse(win.picker.adopt.isVisible())
        self.assertFalse(win.lock_button.isVisible())
        self.one_window()
        for control in (win.toggle, win.minimize, win.exit):
            self.assertTrue(control.isVisible())
            self.assertTrue(control.accessibleName())
            self.assertTrue(win.rect().contains(control.mapTo(win, control.rect().center())))
        QTest.mouseClick(win.toggle, Qt.MouseButton.LeftButton)
        self.wait(lambda: not win.isFullScreen())
        self.assertGreaterEqual(win.width(), 400)
        QTest.keyClick(win, Qt.Key.Key_F11)
        self.wait(win.isFullScreen)
        win.minimize.click()
        self.wait(win.isMinimized)
        win.showFullScreen()
        win.activateWindow()
        self.app.processEvents()
        QTest.keyClick(win.picker.create, Qt.Key.Key_Return)
        form = win.pages.current
        self.assertTrue(form.name.hasFocus())
        self.app.processEvents()
        for entry in (form.name, form.new, form.confirm):
            self.assertGreaterEqual(entry.height(), entry.fontMetrics().height() + 12)
        self.assertIn("permanently", " ".join(label.text() for label in form.findChildren(
            type(win.status))))
        QTest.keyClick(form.name, Qt.Key.Key_Escape)
        self.assertTrue(win.isFullScreen())
        self.assertTrue(win.picker.isVisible())
        self.assertFalse(self.store.list_profiles())
        win.picker.exit.click()
        self.wait(lambda: not win.isVisible())

    def test_password_confirmation_failed_unlock_lock_restart_and_no_early_history(self):
        win = self.window
        win.picker.create.click()
        form = win.pages.current
        form.name.setText("Özge")
        form.new.setText(self.password)
        form.apply.click()
        self.assertIn("match", form.notice.text())
        self.assertFalse(self.store.list_profiles())
        form.cancel.click()
        self.create(password=self.password)
        item = win.picker.names.currentItem()
        self.assertFalse(item.icon().isNull())
        with (patch("lynx_gui.load_settings", side_effect=AssertionError) as settings,
              patch("lynx_gui.LynxDatabase", side_effect=AssertionError) as database):
            QTest.mouseClick(win.picker.names.viewport(), Qt.MouseButton.LeftButton,
                             pos=win.picker.names.visualItemRect(item).center())
            form = win.pages.current
            form.apply.click()
            self.assertTrue(form.notice.text())
            form.password.setText("incorrect")
            form.apply.click()
            self.settled()
            self.assertIn("password", form.notice.text().lower())
            self.assertFalse(form.password.text())
            self.assertIsNone(win.view)
            self.assertIsNone(active_session())
            self.start.assert_not_called()
            settings.assert_not_called()
            database.assert_not_called()
            form.cancel.click()
        view = self.enter(password=self.password)
        view.db.save_message(view.active_conversation_id, "user", self.marker)
        view.input_box.setText("Disposable draft")
        view.show_settings()
        self.lock()
        self.assertFalse(any(self.marker in label.text() for label in win.findChildren(type(win.status))))
        win.exit.click()
        self.wait(lambda: not win.isVisible())
        with patch("lynx_gui.LynxDatabase", side_effect=AssertionError):
            self.open_shell()
        self.assertIsNone(self.window.view)
        self.assertTrue(self.window.isFullScreen())
        restored = self.enter(password=self.password)
        restored.show_chat()
        self.assertIn(self.marker, restored.chat_screen.toPlainText())
        self.assertFalse(restored.input_box.text())

    def test_same_ids_switch_preferences_facts_and_guest_disposal(self):
        win = self.window
        self.create("Ada")
        self.create("Ece")
        first = self.enter("Ada")
        chat = first.active_conversation_id
        mid = first.db.save_message(chat, "user", self.marker)
        first.db.save_fact("My cat is named Luna.", "family", chat, mid)
        settings = load_settings()
        settings.reasoning_mode = "deep"
        settings.tts_volume = 1.25
        save_settings(settings)
        win.session.put("playground", "private.txt", self.marker.encode())
        self.lock()
        second = self.enter("Ece")
        self.assertEqual(chat, second.active_conversation_id)
        self.assertEqual(mid, second.db.save_message(chat, "user", "Other"))
        self.assertFalse(second.db.search_conversations(self.marker))
        self.assertFalse(second.db.list_facts())
        self.assertEqual(second.settings.reasoning_mode, "auto")
        self.assertEqual(second.settings.tts_volume, 1.0)
        self.assertIsNone(win.session.read("playground", "private.txt"))
        second.db.save_fact("My cat is named Sky.", "family", chat, mid)
        self.lock()
        profiles = self.store.list_profiles()
        for iteration in range(2):
            win.picker.guest.click()
            self.wait(lambda: win.view and not win.view._threads)
            self.assertEqual(win.session.kind, "guest")
            self.assertFalse(win.view.db.list_facts())
            self.assertFalse(win.view.db.search_conversations(self.marker))
            win.view.db.save_message(win.view.active_conversation_id, "user", self.marker)
            self.assertFalse(self.security().actions)
            self.lock()
        self.assertEqual(self.store.list_profiles(), profiles)
        first = self.enter("Ada")
        self.assertIn("Luna", first.db.list_facts()[0]["fact"])
        self.assertEqual(first.settings.reasoning_mode, "deep")
        self.assertEqual(first.settings.tts_volume, 1.25)

    def test_authenticated_rename_rotation_testing_reset_and_personal_containment(self):
        win = self.window
        personal = self.create("Testing")
        self.enter("Testing")
        self.assertNotIn("Reset", self.security().actions)
        self.lock()
        test = self.create("Scratch", testing=True, password=self.password)
        view = self.enter("Scratch", self.password)
        view.db.save_message(view.active_conversation_id, "user", self.marker)
        self.security().actions["Rename"].click()
        form = view.pages.current
        form.name.setText("Deneme")
        form.password.setText("wrong")
        form.apply.click()
        self.settled()
        self.assertIs(win.view, view)
        self.assertIn("password", form.notice.text())
        form.password.setText(self.password)
        form.apply.click()
        self.wait(lambda: not win.busy and win.view is None)
        view = self.enter("Deneme", self.password)
        self.assertEqual(win.session.profile.identifier, test.identifier)
        self.security().actions["Change password"].click()
        form = view.pages.current
        changed = uuid4().hex
        form.password.setText(self.password)
        form.new.setText(changed)
        form.confirm.setText(changed)
        form.apply.click()
        self.wait(lambda: not win.busy and win.view is None)
        with self.assertRaises(ProfileError):
            self.store.unlock(test.identifier, self.password)
        view = self.enter("Deneme", changed)
        self.security().actions["Reset"].click()
        form = view.pages.current
        form.password.setText(changed)
        form.apply.click()
        self.assertIn("Confirm", form.notice.text())
        self.assertTrue(view.db.search_conversations(self.marker))
        form.consent.click()
        form.apply.click()
        self.wait(lambda: not win.busy and win.view is None)
        view = self.enter("Deneme", changed)
        self.assertEqual(win.session.profile.identifier, test.identifier)
        self.assertFalse(view.db.search_conversations(self.marker))
        self.assertIn(personal, self.store.list_profiles())

    def test_inline_backup_restore_and_legacy_adoption(self):
        self.window.request_exit()
        self.wait(lambda: not self.window.isVisible())
        original = self.store.root / "lynx.db"
        with closing(LynxDatabase(original)) as db:
            db.save_message(db.start_conversation(), "user", self.marker)
        self.open_shell()
        win = self.window
        self.assertTrue(win.picker.adopt.isVisible())
        for option in (win.picker.create, win.picker.restore):
            option.click()
            choice = win.pages.current
            choice.name.setText("Other")
            choice.apply.click()
            self.assertIn("adopt", choice.notice.text())
            self.assertTrue(choice.consent.hasFocus())
            self.assertFalse(win.busy)
            self.assertTrue(self.store.has_legacy())
            choice.cancel.click()
        win.picker.adopt.click()
        form = win.pages.current
        form.name.setText("İpek")
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        form.apply.click()
        self.settled()
        self.assertTrue(original.exists())
        view = self.enter(password=self.password)
        self.assertTrue(view.db.search_conversations(self.marker))
        security = self.security()
        self.assertIn("Clean up originals", security.actions)
        security.actions["Backup"].click()
        form = view.pages.current
        destination = self.home / "out.lynx"
        form.path.setText(str(destination))
        form.password.setText(self.password)
        form.apply.click()
        self.settled()
        self.assertTrue(destination.exists())
        self.assertNotIn(self.marker.encode(), destination.read_bytes())
        self.lock()
        win.picker.restore.click()
        form = win.pages.current
        form.browse()
        browser = win.pages.current
        self.assertIsInstance(browser, PathPicker)
        backups = self.store.root / "backups"
        (backups / "unrelated.txt").write_text("irrelevant")
        browser.populate(backups)
        self.assertEqual(browser.items.count(), 1)
        browser.items.setCurrentRow(0)
        browser.choose.click()
        self.assertIs(win.pages.current, form)
        self.assertTrue(form.path.text().endswith(".lynx"))
        self.one_window()
        form.path.setText(str(destination))
        form.name.setText("Restored")
        form.password.setText(self.password)
        form.apply.click()
        self.settled()
        view = self.enter("Restored", self.password)
        self.assertTrue(view.db.search_conversations(self.marker))
        self.assertNotIn("Clean up originals", self.security().actions)
        self.assertTrue(original.exists())

    def test_041_inline_inventory_choice_cancel_and_unknown_fact_display(self):
        project = self.home / "former installation"
        original = self.store.root / "lynx.db"
        with closing(sqlite3.connect(original)) as connection:
            connection.executescript("""
                CREATE TABLE facts(id INTEGER PRIMARY KEY, fact TEXT);
                INSERT INTO facts VALUES(45, 'My cat is named Luna.');
            """)
        with closing(LynxDatabase(original)) as db:
            self.assertIsNone(db.list_facts()[0]["created_at"])
        before = original.read_bytes()
        for place in (project, self.store.root):
            (place / "playground").mkdir(parents=True)
            (place / "playground/one.txt").write_text(place.name)
        win = self.window
        win.picker.refresh()

        def review():
            win.picker.adopt.click()
            form = win.pages.current
            form.project.setText(str(project))
            self.assertIsNone(form.review)
            form.review_button.click()
            self.assertEqual(form.inventory_items.count(), 3)
            self.assertEqual(form.playground.count(), 3)
            self.assertFalse(form.playground.currentData())
            self.one_window()
            return form

        form = review()
        form.name.setText("İpek")
        form.apply.click()
        self.assertFalse(win.busy)
        self.assertIn("Choose", form.notice.text())
        form.cancel.click()
        self.assertFalse(self.store.list_profiles())
        self.assertFalse((self.store.root / "backups").exists())
        self.assertTrue(original.read_bytes() == before)
        form = review()
        form.playground.setCurrentIndex(form.playground.findData(str(project / "playground")))
        form.name.setText("İpek")
        form.apply.click()
        self.settled()
        view = self.enter()
        self.assertEqual(win.session.read("playground", "one.txt"), project.name.encode())
        view.memory_action.trigger()
        manager = view.pages.current
        manager.search.setText("Luna")
        self.assertEqual(manager.table.item(0, 3).text(), "unknown")
        self.assertIn("Created unknown", manager.detail.toPlainText())
        self.assertTrue(original.read_bytes() == before)

    def test_041_partial_playground_requires_new_consent_after_inventory_review(self):
        from lynx_core.file_tools import write_playground_file
        from lynx_core.permission_manager import PermissionManager

        playground = self.home / "playground"
        audit = self.store.root / "permission_audit.jsonl"
        manager = PermissionManager(home_dir=self.home, playground_dir=playground, audit_path=audit)
        for name in ("first.txt", "second.txt"):
            write_playground_file(name, "Deneme", permission_manager=manager)
        (playground / "second.txt").rename(self.home / "separate.txt")
        win = self.window
        win.picker.refresh()
        win.picker.adopt.click()
        form = win.pages.current
        form.name.setText("Deneme")
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        self.assertTrue(form.consent.isHidden())
        form.apply.click()
        self.settled()
        self.assertTrue(form.consent.isVisible())
        self.assertIn("old project folder", form.notice.text())
        self.assertEqual(form.new.text(), "")
        self.assertEqual(form.confirm.text(), "")
        self.assertFalse(self.store.list_profiles())
        form.consent.setChecked(True)
        form.review_button.click()
        self.assertFalse(form.consent.isChecked())
        form.cancel.click()
        self.one_window()
        self.assertFalse(self.store.list_profiles())
        self.assertFalse((self.store.root / "backups").exists())
        self.assertEqual((playground / "first.txt").read_text(), "Deneme")
        self.assertEqual((self.home / "separate.txt").read_text(), "Deneme")

    def adoption_form(self, *, missing: bool = False):
        from lynx_core.file_tools import write_playground_file
        from lynx_core.permission_manager import PermissionManager

        with closing(LynxDatabase(self.store.root / "lynx.db")) as db:
            db.save_message(db.start_conversation(), "user", "Synthetic chat")
        playground = self.home / "playground"
        manager = PermissionManager(home_dir=self.home, playground_dir=playground,
                                    audit_path=self.store.root / "permission_audit.jsonl")
        write_playground_file("day.md", self.marker, permission_manager=manager)
        if missing:
            write_playground_file("lost.md", "second", permission_manager=manager)
            (playground / "lost.md").rename(self.home / "elsewhere.md")
        self.window.picker.refresh()
        self.window.picker.adopt.click()
        return self.window.pages.current

    def retry_blocked(self, form) -> None:
        form.apply.click()
        self.settled()
        self.assertIs(self.window.pages.current, form)
        self.assertFalse(self.store.list_profiles())
        self.assertFalse(list((self.store.root / "backups").glob("*.lynx")))
        for entry in (form.new, form.confirm):
            self.assertFalse(entry.text())
            self.assertFalse(entry.isUndoAvailable())
        self.assertIn("password", form.notice.text().lower())
        self.assertTrue(form.unprotected.isVisible())
        self.assertFalse(form.unprotected.isChecked())
        self.one_window()

    def check_adoption_password(self, password: str) -> None:
        profile, = self.store.list_profiles()
        archive, = (self.store.root / "backups").glob("*.lynx")
        self.assertEqual(profile.protected, bool(password))
        for attempt in ({"", "incorrect", self.password} - {password}):
            with self.assertRaises(ProfileError), closing(self.store.unlock(profile.identifier, attempt)):
                self.fail("Unexpected access to the live profile")
            with self.assertRaises(ProfileError), read_backup(archive, attempt, self.store.directory):
                self.fail("Unexpected access to the migration backup")
        with closing(self.store.unlock(profile.identifier, password)) as session:
            self.assertEqual(session.read("playground", "day.md"), self.marker.encode())
        with read_backup(archive, password, self.store.directory) as (identity, copy):
            self.assertEqual(identity, profile)
            self.assertEqual(copy.execute("SELECT content FROM lynx_objects WHERE category='playground' "
                                          "AND name='day.md'").fetchone()[0], self.marker.encode())
        self.assertEqual((self.home / "playground/day.md").read_text(), self.marker)
        self.assertNotIn(self.marker.encode(), archive.read_bytes())

    def test_042_correcting_name_and_repeated_errors_require_fresh_protection(self):
        form = self.adoption_form()
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        self.retry_blocked(form)
        form.name.setText("Ada")
        self.retry_blocked(form)
        form.new.setText(self.password)
        form.confirm.setText("incorrect")
        self.retry_blocked(form)
        self.assertIn("match", form.notice.text())
        self.retry_blocked(form)
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        form.apply.click()
        self.settled()
        self.assertIsNone(self.window.pages.current)
        self.check_adoption_password(self.password)

    def test_042_partial_import_consent_cannot_clear_protection(self):
        form = self.adoption_form(missing=True)
        form.name.setText("Test")
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        self.retry_blocked(form)
        self.assertIn("partial import", form.notice.text())
        self.assertTrue(form.consent.isVisible())
        form.consent.click()
        self.retry_blocked(form)
        self.assertTrue(form.consent.isChecked())
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        form.apply.click()
        self.settled()
        self.check_adoption_password(self.password)
        self.assertEqual((self.home / "elsewhere.md").read_text(), "second")
        self.enter("Test", self.password)
        self.assertNotIn("Clean up originals", self.security().actions)

    def test_042_failed_archive_write_and_scope_changes_reset_passwordless_consent(self):
        form = self.adoption_form()
        form.name.setText("First")
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        with patch("lynx_core.profiles.write_backup", side_effect=OSError("interrupted")) as failed:
            self.retry_blocked(form)
        failed.assert_called_once()
        self.assertEqual((self.home / "playground/day.md").read_text(), self.marker)
        self.retry_blocked(form)
        form.unprotected.click()
        self.assertTrue(form.unprotected.isChecked())
        form.omit.click()
        self.assertFalse(form.unprotected.isChecked())
        form.omit.click()
        self.retry_blocked(form)
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        form.apply.click()
        self.settled()
        self.check_adoption_password(self.password)

    def test_042_path_change_and_opt_out_are_separate_decisions(self):
        form = self.adoption_form()
        form.name.setText("Example")
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        form.project.setText(str(self.home / "wrong project"))
        form.review_button.click()
        self.assertIsNone(form.review)
        self.assertFalse(form.new.text() or form.confirm.text())
        form.project.setText(str(self.home))
        form.review_button.click()
        self.assertIsNotNone(form.review)
        self.retry_blocked(form)
        form.unprotected.click()
        form.new.setText(self.password)
        self.assertFalse(form.unprotected.isChecked())
        form.new.clear()
        self.retry_blocked(form)
        form.unprotected.click()
        self.assertTrue(form.unprotected.isChecked())
        form.apply.click()
        self.settled()
        self.check_adoption_password("")

    def test_042_cancelled_adoption_and_fresh_blank_password_form(self):
        form = self.adoption_form()
        form.confirm.setText(self.password)
        self.retry_blocked(form)
        form.new.setText(self.password)
        form.cancel.click()
        self.assertFalse(form.new.text() or form.confirm.text())
        self.assertFalse(self.store.list_profiles())
        self.assertFalse((self.store.root / "backups").exists())
        self.window.picker.adopt.click()
        fresh = self.window.pages.current
        self.assertFalse(fresh.protection_requested)
        self.assertTrue(fresh.unprotected.isHidden())
        fresh.name.setText("New")
        fresh.apply.click()
        self.settled()
        self.check_adoption_password("")

    def test_042_create_profile_protection_survives_validation_and_resets_on_cancel(self):
        win = self.window
        win.picker.create.click()
        form = win.pages.current
        form.name.setText("../invalid")
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        self.retry_blocked(form)
        form.name.setText("New")
        self.retry_blocked(form)
        form.new.setText(self.password)
        form.confirm.setText(self.password)
        form.apply.click()
        self.settled()
        profile, = self.store.list_profiles()
        self.assertTrue(profile.protected)
        for wrong in ("", "wrong"):
            with self.assertRaises(ProfileError):
                self.store.unlock(profile.identifier, wrong)
        self.enter("New", self.password)
        self.lock()
        win.picker.create.click()
        other = win.pages.current
        other.new.setText(self.password)
        other.cancel.click()
        self.assertFalse(self.create("Open").protected)
        win.picker.create.click()
        other = win.pages.current
        other.name.setText("Scratch")
        other.new.setText(self.password)
        other.apply.click()
        self.assertTrue(other.unprotected.isVisible())
        other.unprotected.click()
        other.testing.setChecked(True)
        other.apply.click()
        self.settled()
        self.enter("Scratch")
        self.assertEqual(win.session.kind, "testing")
        self.assertFalse(win.session.profile.protected)

    def test_042_inline_sole_suggestion_requires_choice_and_can_be_omitted(self):
        self.window.request_exit()
        self.wait(lambda: not self.window.isVisible())
        self.store = ProfileStore(self.home / "other" / "data")
        with closing(LynxDatabase(self.store.root / "lynx.db")) as db:
            db.save_message(db.start_conversation(), "user", "Keep this")
        sibling = self.store.root.parent / "playground/foreign.md"
        sibling.parent.mkdir()
        sibling.write_text(self.marker)
        self.open_shell()
        self.window.picker.adopt.click()
        form = self.window.pages.current
        self.assertTrue(form.playground.isVisible())
        self.assertFalse(form.playground.currentData())
        self.assertTrue(form.omit.isVisible())
        form.name.setText("Owner")
        form.apply.click()
        self.assertIn("Choose", form.notice.text())
        self.assertFalse(self.window.busy)
        self.assertFalse(self.store.list_profiles())
        form.playground.setCurrentIndex(1)
        form.omit.click()
        self.assertFalse(form.playground.currentData())
        self.assertFalse(form.playground.isEnabled())
        form.apply.click()
        self.settled()
        self.enter("Owner")
        self.assertIsNone(self.window.session.read("playground", "foreign.md"))
        self.assertNotIn("Clean up originals", self.security().actions)
        self.assertEqual(sibling.read_text(), self.marker)
        self.one_window()

    def test_042_unresolved_private_collection_has_a_visible_notice_before_cleanup(self):
        from lynx_core.permission_manager import PermissionManager

        note = self.home / "playground/field.md"
        note.parent.mkdir()
        note.write_text(self.marker)
        manager = PermissionManager(home_dir=self.home, audit_path=self.store.root / "permission_audit.jsonl")
        index = self.store.root / "sources/index.sqlite3"
        with closing(DocumentStore(index, manager=manager)) as old:
            key = old.add("Old notes", note)
            self.assertEqual(old.refresh(key).indexed, 1)
        note.write_text("Edited since indexing")
        self.store.adopt("First", self.password)
        self.window.picker.refresh()
        view = self.enter("First", self.password)
        view.show_chat()
        view.open_sources()
        panel = view.sources_dialog
        self.wait(lambda: not panel.busy)
        self.assertEqual(panel.current().id, key)
        self.assertTrue(panel.issues.isVisible())
        self.assertIn("Keep the originals", panel.issues.toPlainText())
        self.assertNotIn(self.marker, panel.issues.toPlainText())
        view.pages.back()
        self.assertNotIn("Clean up originals", self.security().actions)
        self.assertEqual(note.read_text(), "Edited since indexing")
        self.one_window()

    def test_settings_navigation_file_selection_preview_and_inline_errors(self):
        win = self.window
        self.create()
        view = self.enter()
        win.toggle.click()
        for width, height in ((533, 460), (720, 460), (1366, 768)):
            win.resize(width, height)
            self.app.processEvents()
            self.assertEqual(win.width(), width)
            self.assertEqual(win.height(), height)
            view.home.settings.click()
            page = view.pages.current
            self.assertIsInstance(page, SettingsPage)
            self.assertEqual(page.list.currentItem().text(), "General")
            for index, name in enumerate(page.categories):
                page.list.setCurrentRow(index)
                self.app.processEvents()
                self.assertIsNotNone(page.content)
                self.assertTrue(page.content.isVisible(), name)
                self.assertTrue(win.rect().contains(win.toggle.mapTo(win, win.toggle.rect().center())))
                if name == "Appearance":
                    if width == 533:
                        self.assertGreater(page.content.preview.y(), page.content.accent.y())
                    if width == 1366:
                        self.assertGreater(page.content.preview.x(), page.content.accent.x())
                    page.content.accent.setText("#88FF77")
                    page.content.refresh_preview()
                    self.assertEqual(view.desktop.look.accent, "#88FF77")
                if name == "Model & reasoning":
                    self.assertEqual(view.desktop.look.accent, "#36E5F6")
                    editor = page.content
                    editor.mode_input.showPopup()
                    self.one_window()
                    view.pages.back()
                    editor.max_response_tokens_input.setValue(4096)
                    editor.accept()
                    self.assertIn("context", editor.notice.text().lower())
                    self.assertTrue(editor.isVisible())
                if name == "Sources":
                    self.wait(lambda: not view._threads)
                self.one_window()
            QTest.keyClick(page.list, Qt.Key.Key_Escape)
            self.assertTrue(view.home.isVisible())
        view.show_chat()
        attachment = self.home / "İzmir.txt"
        attachment.write_text("Sample attachment.")
        view.input_box.setText("Draft")
        view.browse_button.click()
        picker = view.pages.current
        self.assertIsInstance(picker, PathPicker)
        self.one_window()
        picker.path.setText(str(win.session.path))
        picker.choose.click()
        self.assertIs(view.pages.current, picker)
        picker.path.setText(str(attachment))
        picker.choose.click()
        self.assertEqual(view.selected_file_paths, [str(attachment)])
        view.chat.settings.click()
        self.one_window()
        view.pages.back()
        self.assertEqual(view.input_box.text(), "Draft")
        self.assertEqual(view.selected_file_paths, [str(attachment)])

    def test_model_and_voice_browse_only_local_shared_assets_and_cancel_changes(self):
        self.create()
        view = self.enter()
        session = self.window.session
        original = load_settings()
        (self.home / "wrong.txt").write_text("Wrong extension")
        for category, folder, filename in (
            ("Model & reasoning", "models", "test.gguf"), ("Voice", "voices", "test.onnx"),
        ):
            with self.subTest(category=category):
                root = self.store.root / folder
                root.mkdir()
                shared = root / filename
                shared.write_bytes(b"Synthetic asset placeholder")
                alias = self.home / filename
                alias.symlink_to(session.path)
                external = self.home / ("other-" + filename)
                external.write_bytes(b"External asset placeholder")
                view._settings(category)
                editor = view.pages.current.content
                control = editor.model_browse if folder == "models" else editor.voice_browse
                self.assertTrue(control.isVisible())
                control.click()
                picker = view.pages.current
                self.assertIsInstance(picker, PathPicker)
                self.one_window()
                for forbidden in (alias, session.path, self.store.root / "profiles", self.home / "wrong.txt"):
                    picker.path.setText(str(forbidden))
                    picker.choose.click()
                    self.assertIs(view.pages.current, picker)
                    self.assertFalse(picker.paths)
                picker.populate(root)
                self.assertEqual(picker.items.count(), 1)
                picker.items.setCurrentRow(0)
                picker.choose.click()
                self.assertEqual(picker.paths, [str(shared)])
                self.assertIs(view.pages.current.content, editor)
                control.click()
                picker = view.pages.current
                picker.path.setText(str(external))
                picker.choose.click()
                selected = editor.get_settings()
                self.assertEqual(selected.model_name if folder == "models" else selected.tts_voice_model,
                                 str(external))
                view.pages.back()
                self.assertEqual(load_settings(), original)
                self.one_window()

    def test_compact_chat_keeps_turn_controls_separate_and_history_usable(self):
        self.create()
        view = self.enter()
        win = self.window
        win.toggle.click()
        view.show_chat()
        view.input_box.setText(self.marker)
        chat = view.chat
        controls = [chat.menu, chat.home, chat.mode, chat.sources, chat.actions, chat.voice, chat.settings]
        for width, height in ((400, 340), (533, 460), (720, 460), (911, 512), (1366, 768)):
            with self.subTest(size=(width, height)):
                win.resize(width, height)
                self.app.processEvents()
                self.assertEqual((win.width(), win.height()), (width, height))
                for i, control in enumerate(controls):
                    self.assertTrue(control.isVisible())
                    self.assertGreaterEqual(control.width(), 30)
                    self.assertTrue(chat.rect().contains(control.geometry()))
                    self.assertFalse(control.geometry().intersects(chat.content.geometry()))
                    for peer in controls[:i]:
                        self.assertFalse(control.geometry().intersects(peer.geometry()),
                                         (control.accessibleName(), peer.accessibleName()))
                self.assertTrue(chat.sources.text())
                chat.menu.click()
                self.app.processEvents()
                self.assertTrue(chat.history.isVisible())
                self.assertTrue(view.conversation_search.hasFocus())
                self.assertTrue(chat.rect().contains(chat.history.geometry()))
                self.assertGreaterEqual(chat.history.conversations.height(), 52)
                if chat.content.isVisible():
                    self.assertGreater(view.input_box.width(), 50)
                QTest.keyClick(view.conversation_search, Qt.Key.Key_Escape)
                self.assertTrue(chat.content.isVisible())
                self.assertFalse(chat.history.isVisible())
                self.assertEqual(view.input_box.text(), self.marker)
                self.one_window()

    def test_invalid_legacy_settings_can_be_repaired_one_category_at_a_time(self):
        self.create()
        view = self.enter()
        old = load_settings()
        old.semantic_enabled = True
        old.embedding_endpoint = "invalid"
        old.max_response_tokens = old.context_size
        save_settings(old)
        view._settings("Memory")
        editor = view.pages.current.content
        editor.accept()
        self.assertIn("loopback", editor.notice.text().lower())
        editor.semantic_input.setChecked(False)
        editor.accept()
        self.assertIsNone(view.pages.current)
        self.assertFalse(load_settings().semantic_enabled)
        self.assertEqual(load_settings().max_response_tokens, old.context_size)
        view._settings("Model & reasoning")
        editor = view.pages.current.content
        editor.max_response_tokens_input.setValue(128)
        editor.accept()
        self.assertIsNone(view.pages.current)
        self.assertEqual(load_settings().max_response_tokens, 128)
        self.one_window()

    def test_indexed_calculation_actions_show_verified_answer_revision_rows_and_order(self):
        self.create()
        view = self.enter()
        view.show_chat()
        notes = self.home / "project.txt"
        notes.write_text("Monday distance: 12 km\nTuesday distance: 4 km")
        view.sources_dialog.submit(SourceJob(SourceAction.ADD, name="Example", path=notes))
        self.wait(lambda: not view._threads)
        self.assertTrue(view.collection_id)
        view.input_box.setText("In my notes, find the total distance in meters, then add 2 m.")
        planner = Mock(side_effect=AssertionError("Unplanned inference"))
        with patch("lynx_gui.TurnServices", side_effect=lambda **kw: TurnServices(planner=planner, **kw)):
            view.send_message()
            self.wait(lambda: not view._threads)
        planner.assert_not_called()
        self.ask.assert_not_called()
        view.chat.actions.click()
        dialog = view.pages.current
        self.assertIsInstance(dialog, DetailsDialog)
        text = dialog.findChild(QPlainTextEdit).toPlainText()
        for fragment in ("Answer  ·  Verified", "Source revision", "Selected records",
                         "12 km", "4 km", "Steps", "→"):
            self.assertIn(fragment, text)
        self.one_window()
        self.lock()
        self.assertNotIn(b"Monday distance", next(self.store.directory.glob("*/vault.db")).read_bytes())

    def test_041_details_distinguish_checked_arithmetic_from_an_unresolved_daily_answer(self):
        from lynx_core.turn_types import Mode, ModeDecision, Tool, ToolResult, TurnReport, Verification

        decision = ModeDecision(Mode.AUTO, Mode.INSTANT, "Local calculation")
        check = ToolResult("turn", "check", Tool.VERIFY, "Which day does each measurement belong to?",
                           Verification.VERIFIED, covers_question=False)
        dialog = DetailsDialog(TurnReport("turn", decision, (check,)), self.window)
        text = dialog.findChild(QPlainTextEdit).toPlainText()
        self.assertIn("Answer  ·  Inconclusive", text)
        self.assertIn("Arithmetic only  ·  Verified", text)
        self.assertIn(check.detail, text)
        self.one_window()

    def test_041_sources_reopen_rename_deferred_delete_switch_and_exit(self):
        """Use a real dispatcher so posted paint, focus, thread and deletion events interleave."""
        def run_until(condition):
            loop = QEventLoop()
            deadline = QTimer()
            deadline.setSingleShot(True)
            deadline.timeout.connect(loop.quit)
            poll = QTimer()
            poll.timeout.connect(lambda: loop.quit() if condition() else None)
            deadline.start(8000)
            poll.start(0)
            loop.exec()
            poll.stop()
            deadline.stop()
            self.assertTrue(condition())
            self.assertFalse(self.callback_errors)

        self.create("First")
        self.create("Second")
        view = self.enter("First")
        win = self.window
        view.show_chat()
        panel = view.sources_dialog
        for _ in range(20):
            panel.submit(SourceJob(SourceAction.LIST))
            run_until(lambda: not panel.busy)
            self.assertFalse(view._threads)
        source = self.home / "İstanbul uzun çalışma belgesi örneği.txt"
        source.write_text("Çizim dersi İzmir'de yapılacak.")
        view.open_sources()
        run_until(lambda: not panel.busy)
        panel.submit(SourceJob(SourceAction.ADD, name="İş projesi", path=source))
        run_until(lambda: not panel.busy)
        owner = panel.parentWidget()
        panel.use.click()
        view.input_box.setText("Draft")
        for iteration in range(8):
            view.show_home()
            view.home.resume.click()
            if iteration % 2:
                view._settings("Sources")
            else:
                view.open_sources()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            run_until(lambda: not panel.busy)
            self.assertTrue(panel.isVisible())
            self.assertIs(panel.parentWidget(), owner)
            panel.rename.click()
            name = f"Matematik {iteration}"
            view.pages.current.entry.setText(name)
            view.pages.current.confirm.click()
            run_until(lambda: not panel.busy)
            self.assertEqual(panel.active.name, name)
            self.assertEqual(panel.current().name, name)
            (panel.close if iteration % 3 else panel.use.click)()
            self.assertFalse(panel.isVisible())
            self.assertIsNone(view.pages.current)
            self.one_window()
        self.assertEqual(view.input_box.text(), "Draft")
        view.open_sources()
        win.lock_button.click()
        run_until(lambda: not win.busy)
        self.assertFalse(view._threads)
        other = self.enter("Second")
        other.open_sources()
        run_until(lambda: not other.sources_dialog.busy)
        self.assertEqual(other.sources_dialog.items.count(), 0)
        self.assertIsNone(other.collection_id)
        other.pages.back()
        other.open_sources()
        win.request_exit()
        run_until(lambda: not win.isVisible())
        self.assertFalse(other._threads)
        self.assertTrue(other._shutdown_complete)
        self.assertIsNone(active_session())

    def test_hints_and_edit_commands_are_inline_and_cleared_on_lock(self):
        self.create()
        view = self.enter()
        view.show_chat()
        editor = view.input_box
        editor.setText("Inline draft")
        center = editor.rect().center()
        self.app.sendEvent(editor, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, center,
                                                    editor.mapToGlobal(center)))
        panel = view.pages.current
        self.assertEqual(panel.windowTitle(), "Edit text")
        self.one_window()
        select, = (item for item in panel.findChildren(QPushButton) if item.text() == "Select all")
        select.click()
        self.assertIsNone(view.pages.current)
        self.assertEqual(editor.selectedText(), "Inline draft")
        self.app.sendEvent(editor, QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, center,
                                                    editor.mapToGlobal(center)))
        panel = view.pages.current
        cut, = (item for item in panel.findChildren(QPushButton) if item.text() == "Cut")
        cut.click()
        self.assertFalse(editor.text())
        editor.undo()
        self.assertEqual(editor.text(), "Inline draft")
        editor.setToolTip(self.marker)
        self.app.sendEvent(editor, QHelpEvent(QEvent.Type.ToolTip, center, editor.mapToGlobal(center)))
        hint = self.window.interaction.hint
        self.assertTrue(hint.isVisible() and hint.text() == self.marker)
        self.assertTrue(self.window.rect().contains(hint.geometry()))
        self.one_window()
        self.lock()
        self.assertFalse(hint.isVisible() or hint.text())

    def test_switch_cancels_stream_indexing_and_late_completion_before_reusing_ids(self):
        win = self.window
        self.create("A")
        self.create("B")
        view = self.enter("A")
        session = win.session
        pending, release = threading.Event(), threading.Event()
        entered = threading.Event()
        self.addCleanup(release.set)

        def stream(*args, **kwargs):
            kwargs["on_content_delta"](self.marker)
            pending.set()
            release.wait(4)
            return ModelResponse("", "Delayed private answer")

        def index(store, collection, cancel, progress):
            entered.set()
            cancel.event.wait(4)
            cancel.check()

        self.ask.side_effect = stream
        view.show_chat()
        view.input_box.setText("Hello!")
        view.send_message()
        self.wait(lambda: pending.is_set() and self.marker in view.chat_screen.toPlainText())
        view.chat.settings.click()
        self.assertIsNotNone(view.pages.current)
        notes = self.home / "index.txt"
        notes.write_text("Private.")
        with patch.object(DocumentStore, "refresh", index):
            view.sources_dialog.submit(SourceJob(SourceAction.ADD, name="File", path=notes))
            self.wait(entered.is_set)
            win.lock_button.click()
            self.assertTrue(win.wait.isVisible())
            self.assertFalse(win.picker.isVisible())
            self.assertTrue(view._cancel.event.is_set())
            self.assertTrue(view._source_cancel.event.is_set())
            self.assertFalse(session.closed)
            self.assertTrue(win.busy)
            release.set()
            self.settled()
        self.assertTrue(session.closed)
        self.summarize.assert_not_called()
        second = self.enter("B")
        self.assertEqual(second.active_conversation_id, view.active_conversation_id)
        self.assertFalse(second.db.search_conversations(self.marker))
        self.assertFalse(second.db.search_conversations("Delayed"))
        self.assertFalse(second.collection_id)
        self.assertFalse(second.input_box.text())
        self.lock()
        first = self.enter("A")
        rows = first.db.get_conversation_messages(first.active_conversation_id)
        self.assertEqual([row["role"] for row in rows], ["user"])

    def test_deferred_write_is_settled_before_switch_and_speech_stops_immediately(self):
        win = self.window
        self.create("A")
        self.create("B")
        view = self.enter("A")
        old_session = win.session
        entered, release = threading.Event(), threading.Event()
        playing, stopped = threading.Event(), threading.Event()
        observations = []
        self.addCleanup(release.set)

        def delayed_write(db, message, chat_id, message_id):
            entered.set()
            release.wait(4)
            observations.append(active_session())
            db.save_fact("My cat is named Luna.", "family", chat_id, message_id)

        def synthesize(text, output, **kwargs):
            output.write_bytes(text.encode())

        def play(path, cancelled):
            observations.append(path.parent)
            playing.set()
            while not cancelled():
                sleep(0.003)
            stopped.set()

        synth, player = Mock(), Mock()
        synth.synthesize.side_effect = synthesize
        synth.availability_error.return_value = player.availability_error.return_value = None
        player.play.side_effect = play
        view.tts_service.shutdown()
        service = TextToSpeechService("", synthesizer=synth, audio_player=player)
        view.tts_service = service
        service.speak(self.marker)
        self.wait(playing.is_set)
        self.extract.side_effect = delayed_write
        chat = view.active_conversation_id
        mid = view.db.save_message(chat, "user", "My cat is named Luna.")
        view.db.save_message(chat, "assistant", "OK", reply_to=mid, extract=True)
        view.scheduler.wake()
        self.wait(entered.is_set)
        win.lock_button.click()
        self.wait(stopped.is_set)
        self.assertTrue(win.busy)
        self.assertFalse(win.picker.isVisible())
        self.assertFalse(old_session.closed)
        release.set()
        self.settled()
        self.assertEqual(observations, [Path("/proc/self/fd"), old_session])
        self.assertTrue(old_session.closed)
        self.assertFalse(service._thread.is_alive())
        second = self.enter("B")
        self.assertEqual(second.active_conversation_id, chat)
        self.assertEqual(mid, second.db.save_message(chat, "user", "My cat is named Sky."))
        self.assertFalse(second.db.list_facts())
        for file in self.home.rglob("*"):
            if file.is_file():
                self.assertNotIn(self.marker.encode(), file.read_bytes())

    def test_failed_workspace_construction_releases_private_resources_and_allows_retry(self):
        win = self.window
        self.create(password=self.password)
        for step in ("lynx_core.database.LynxDatabase.desktop_conversation",
                     "lynx_gui.SessionView.refresh_conversation_sidebar",
                     "lynx_gui.SessionView.start_server_in_background"):
            with self.subTest(step=step):
                with patch(step, side_effect=RuntimeError):
                    QTest.keyClick(win.picker.names, Qt.Key.Key_Return)
                    form = win.pages.current
                    form.password.setText(self.password)
                    form.apply.click()
                    self.settled()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.assertIsNone(win.session)
                self.assertIsNone(active_session())
                self.assertIsNone(win.view)
                self.assertEqual(win.findChildren(SessionView), [])
                self.assertTrue(win.picker.isVisible())
                self.one_window()
        self.start.assert_not_called()
        self.enter(password=self.password)
        self.lock()

    def test_unfinished_storage_job_and_cleanup_failure_block_new_login(self):
        win = self.window
        self.create()
        view = self.enter()
        session = win.session
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def operation():
            started.set()
            release.wait(4)
            session.check()

        win._start(operation, self.fail, self.fail)
        self.wait(started.is_set)
        with patch.object(view.tts_service, "shutdown", side_effect=OSError):
            win.lock()
            self.wait(lambda: view._shutdown_complete)
            self.assertFalse(session.closed)
            self.assertFalse(win.picker.isVisible())
            release.set()
            self.wait(lambda: win._failed and win.job is None)
        self.assertTrue(session.closed)
        self.assertTrue(win.wait.isVisible())
        self.assertFalse(win.picker.isVisible())
        self.assertIn("failed", win.wait.text())
        win.guest()
        self.assertIsNone(win.session)
        win.exit.click()
        self.wait(lambda: not win.isVisible())

    def test_custom_asset_is_private_transactional_and_available_after_original_moves(self):
        from PySide6.QtGui import QColor, QImage
        from lynx_core.appearance import BUNDLED, CUSTOM_WALLPAPER

        self.create(password=self.password)
        view = self.enter(password=self.password)
        original = self.home / (self.marker + ".png")
        image = QImage(180, 120, QImage.Format.Format_RGB32)
        image.fill(QColor("#11AABB"))
        image.setText("Description", self.marker)
        self.assertTrue(image.save(str(original)))
        for save in (False, True):
            view.open_appearance_dialog()
            editor = view.pages.current.content
            editor.browse.click()
            picker = view.pages.current
            picker.path.setText(str(original))
            picker.choose.click()
            self.assertEqual(view.desktop.art.image.size(), image.size())
            if save:
                editor.apply.click()
                self.assertEqual(view.desktop.art.path, CUSTOM_WALLPAPER)
            else:
                editor.cancel.click()
                self.assertFalse(self.window.session.contains("appearance", "custom"))
                self.assertEqual(view.desktop.art.path, BUNDLED)
        original.unlink()
        self.lock()
        for file in self.home.rglob("*"):
            if file.is_file():
                self.assertNotIn(self.marker.encode(), file.read_bytes())
                self.assertNotIn(self.marker, file.name)
        view = self.enter(password=self.password)
        self.assertEqual(view.desktop.art.path, CUSTOM_WALLPAPER)
        self.assertEqual(view.desktop.art.image.size(), image.size())
        self.assertEqual(view.desktop.art.image.pixelColor(10, 10).name(), "#11aabb")

    def test_local_speaker_label_and_permissions_apply_cancel_restart_and_isolate(self):
        from lynx_core.file_tools import load_attachment_context, read_text_file, write_playground_file
        from lynx_core.turn_types import TurnFailure

        self.create("A")
        self.create("B")
        view = self.enter("A")
        file = self.home / "paper.txt"
        file.write_text(self.marker)
        self.assertIn("created", write_playground_file("one.txt", self.marker))
        for save in (False, True):
            view.show_settings()
            editor = view.pages.current.content
            editor.label.setText("Duru")
            (editor.apply if save else editor.cancel).click()
            self.assertEqual(load_settings().user_name, "Duru" if save else "")
            view._settings("Files & permissions")
            editor = view.pages.current.content
            editor.reads.click()
            editor.writes.click()
            (editor.apply if save else editor.cancel).click()
            self.assertEqual(self.marker in read_text_file(str(file)), not save)
        self.lock()
        view = self.enter("A")
        view.show_chat()
        view.append_user_message("Example")
        view.append_lynx_message("Merhaba")
        text = view.chat_screen.toPlainText()
        self.assertIn("DURU\nExample", text)
        self.assertIn("LYNX\nMerhaba", text)
        self.assertTrue(load_attachment_context([str(file)]).errors)
        self.assertIn(self.marker, read_text_file("playground/one.txt"))
        self.assertIn("Refused", write_playground_file("two.txt", self.marker))
        with closing(DocumentStore()) as index, self.assertRaises(TurnFailure):
            index.add("Other", file)
        self.lock()
        other = self.enter("B")
        self.assertFalse(other.settings.user_name)
        self.assertIn(self.marker, read_text_file(str(file)))
        self.assertIn("created", write_playground_file("two.txt", self.marker))
        self.assertNotIn(self.marker, read_text_file("playground/one.txt"))
