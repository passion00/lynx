"""Synthetic desktop checks with no model, socket, real profile or audio device."""

from __future__ import annotations

import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from lynx_core.database import LynxDatabase
from lynx_core.profiles import ProfileStore
from lynx_core.model_http import ModelError, check_cancelled
from lynx_core.model_response import ModelResponse
from lynx_core.permission_manager import PermissionManager
from lynx_core.settings import LynxSettings, load_settings, save_settings
from lynx_core.source_dialog import DetailsDialog, ExcerptDialog, SourceAction, SourceJob
from lynx_core.turn_types import Mode
from lynx_gui import SessionView, ModelSettingsDialog


class ReasoningGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate, maximum=5) -> None:
        end = monotonic() + maximum
        while monotonic() < end:
            self.app.processEvents()
            if predicate():
                return
            sleep(0.003)
        self.fail("Timed out waiting for Qt work")

    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.home / "private"
        self.notes = self.home / "notes"
        self.notes.mkdir()
        self.path = self.notes / "İstanbul uzun çalışma belgesi örneği.txt"
        self.path.write_text("Çizim dersi İzmir'de yapılacak.\n", encoding="utf-8")
        store = ProfileStore(self.profile)
        identity = store.create("Demo")
        session = self.enterContext(closing(store.unlock(identity.identifier)))
        self.enterContext(session.bound())
        self.manager = PermissionManager(home_dir=self.home, audit_path=self.profile / "audit.jsonl")
        self.enterContext(patch("lynx_core.appearance.DATA_DIR", self.profile))
        self.enterContext(patch("lynx_core.document_store.DATA_DIR", self.profile))
        self.enterContext(patch("lynx_core.document_store.get_permission_manager", return_value=self.manager))
        self.enterContext(patch("lynx_core.reasoning.request_json", side_effect=ModelError()))
        self.enterContext(patch("lynx_core.context_budget.request_json", side_effect=ModelError()))
        self.ask = self.enterContext(patch("lynx_gui.ask_model",
                                           return_value=ModelResponse("Private", "İzmir")))
        self.tts = Mock()
        self.tts.availability_error.return_value = None
        self.enterContext(patch("lynx_gui.TextToSpeechService", return_value=self.tts))
        self.extract = self.enterContext(patch("lynx_gui.extract_and_store_facts", return_value=[]))
        self.title = self.enterContext(patch("lynx_gui.generate_semantic_title"))
        self.title.return_value.title = "Synthetic"
        save_settings(LynxSettings(reasoning_mode="auto", tts_enabled=True))
        self.db = LynxDatabase()
        self.addCleanup(self.db.close)
        with (patch("lynx_gui.LynxDatabase", return_value=self.db),
              patch.object(SessionView, "start_server_in_background")):
            self.window = SessionView()
        self.addCleanup(self.close_window)
        self.window.on_server_ready()
        self.window.show()
        self.window.show_chat()
        self.app.processEvents()

    def close_window(self) -> None:
        if self.window._cancel:
            self.window._cancel.cancel()
        self.window._stop_index()
        self.wait(lambda: not self.window._threads)
        self.window.scheduler.shutdown()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def add_notes(self, expected_files: int = 1) -> None:
        win = self.window
        win.sources_button.click()
        dialog = win.sources_dialog
        self.wait(lambda: not dialog.busy)
        dialog.add_folder.click()
        win.pages.current.path.setText(str(self.notes))
        win.pages.current.choose.click()
        win.pages.current.entry.setText("İş projesi")
        win.pages.current.confirm.click()
        self.wait(lambda: not dialog.busy)
        self.assertTrue(win.collection_id, dialog.notice.text())
        self.assertEqual(dialog.items.count(), 1)
        self.assertEqual(dialog.active.count, expected_files)
        count = "1 file" if expected_files == 1 else f"{expected_files} files"
        self.assertIn(f"{count} ·", win.sources_button.toolTip())
        dialog.use.click()

    def send(self, text: str) -> None:
        self.window.input_box.setText(text)
        self.window.send_button.click()
        self.wait(lambda: not self.window._turn and not self.window._threads)

    def test_session_override_survives_home_and_default_saves_without_restart(self) -> None:
        win = self.window
        win.mode_selector.setCurrentText("Instant")
        win.input_box.setText("Merhaba")
        win.show_home()
        win.home.resume.click()
        self.assertEqual(win.mode_selector.currentText(), "Instant")
        self.assertEqual(load_settings().reasoning_mode, "auto")
        self.assertEqual(win.input_box.text(), "Merhaba")
        self.assertEqual(win.settings.reasoning_mode, "auto")
        with patch.object(win, "restart_server_in_background") as restart:
            win.open_model_settings_dialog()
            editor = win.pages.current.content
            editor.mode_input.select_mode("deep")
            editor.accept()
        restart.assert_not_called()
        self.assertEqual(load_settings().reasoning_mode, "deep")
        self.assertEqual(win.mode_selector.currentText(), "Deep")
        dialog = ModelSettingsDialog(load_settings(), win)
        self.assertEqual(dialog.mode_input.currentText(), "Deep")
        dialog.mode_input.setCurrentText("Instant")
        self.assertEqual(dialog.get_settings().reasoning_mode, "instant")
        dialog.deleteLater()

    def test_mode_identifiers_are_independent_of_display_text(self) -> None:
        dialog = ModelSettingsDialog(load_settings(), self.window)
        for selector in (dialog.mode_input, self.window.mode_selector):
            selector.select_mode(Mode.DEEP)
            selector.setItemText(selector.currentIndex(), "Derin")
        self.assertEqual(dialog.get_settings().reasoning_mode, "deep")
        self.send("Hello!")
        self.assertEqual(self.ask.call_args.kwargs["settings"].reasoning_mode, "deep")
        dialog.deleteLater()

    def test_mode_snapshot_and_stop_survive_home_during_stream(self) -> None:
        win = self.window
        received = []
        release = threading.Event()

        def stream(*args, **kwargs):
            received.append(kwargs["settings"].reasoning_mode)
            kwargs["on_content_delta"]("Synthetic first words")
            while not release.wait(0.005):
                check_cancelled()
            return ModelResponse("", "Done")

        self.ask.side_effect = stream
        win.input_box.setText("Hello!")
        win.mode_selector.setCurrentText("Instant")
        win.send_message()
        win.mode_selector.setCurrentText("Deep")
        self.wait(lambda: "Synthetic first" in win.chat_screen.toPlainText())
        win.show_home()
        win.home.resume.click()
        self.assertTrue(win.stop_generation_button.isVisible())
        self.assertEqual(received, ["instant"])
        win.stop_generation_button.click()
        self.wait(lambda: not win._threads)
        self.assertEqual(win.input_box.text(), "Hello!")
        self.assertEqual(len(self.db.get_conversation_messages(win.active_conversation_id)), 1)
        self.tts.speak.assert_not_called()
        self.assertIn("Partial text was not saved", win.chat_screen.toPlainText())

    def test_collection_controls_and_independent_lifecycle(self) -> None:
        win = self.window
        self.assertIsNone(win.collection_id)
        self.add_notes()
        first = win.collection_id
        win.input_box.setText("Draft")
        win.show_home()
        win.home.resume.click()
        self.assertEqual(win.collection_id, first)
        win.open_sources()
        dialog = win.sources_dialog
        self.wait(lambda: not dialog.busy)
        dialog.rename.click()
        win.pages.current.entry.setText("Matematik")
        win.pages.current.confirm.click()
        self.wait(lambda: not dialog.busy)
        self.assertEqual(dialog.active.name, "Matematik")
        dialog.disable.click()
        self.wait(lambda: not dialog.busy)
        self.assertIsNone(win.collection_id)
        self.assertFalse(dialog.use.isEnabled())
        dialog.disable.click()
        self.wait(lambda: not dialog.busy)
        dialog.clear.click()
        self.wait(lambda: not dialog.busy)
        self.assertEqual(dialog.current().count, 0)
        dialog.refresh.click()
        self.wait(lambda: not dialog.busy)
        self.assertEqual(dialog.current().count, 1)
        dialog.submit(SourceJob(SourceAction.REMOVE, first))
        self.wait(lambda: not dialog.busy)
        self.assertEqual(dialog.items.count(), 0)
        self.assertEqual(win.input_box.text(), "Draft")
        self.assertTrue(win.send_button.isEnabled())
        self.assertIsNone(win._cancel)

    def test_back_to_back_jobs_work_off_thread_and_deliver_on_gui(self) -> None:
        from lynx_core.source_dialog import SourceWorker

        gui_thread = threading.get_ident()
        executions, deliveries = [], []
        original = SourceWorker._execute

        def observed(worker, store):
            executions.append(threading.get_ident())
            return original(worker, store)

        win = self.window
        dialog = win.sources_dialog
        dialog.selected.connect(lambda _: deliveries.append(threading.get_ident()))
        with patch.object(SourceWorker, "_execute", observed):
            for _ in range(20):
                dialog.submit(SourceJob(SourceAction.LIST))
                self.wait(lambda: not dialog.busy)
            self.wait(lambda: not win._threads)
        self.assertEqual(len(executions), 20)
        self.assertNotIn(gui_thread, executions)
        self.assertEqual(deliveries, [gui_thread] * 20)
        self.assertIsNone(win._cancel)

    def test_deselect_during_index_and_stop_queued_removal(self) -> None:
        win = self.window
        dialog = win.sources_dialog
        entered, release = threading.Event(), threading.Event()

        def blocked(task, data, cancel, **kwargs):
            entered.set()
            while not release.wait(0.01):
                cancel.check()
            return {"passages": [{"text": "New", "location": "line 1"}], "warnings": []}

        with patch("lynx_core.document_store.run_isolated", side_effect=blocked):
            dialog.submit(SourceJob(SourceAction.ADD, name="Drafts", path=self.notes))
            self.wait(entered.is_set)
            dialog.none.click()
            release.set()
            self.wait(lambda: not dialog.busy)
            self.assertIsNone(win.collection_id)
            self.assertEqual(dialog.items.count(), 1)
            release.clear()
            for remove in (False, True):
                entered.clear()
                self.path.write_text(f"Modified {remove}")
                dialog.refresh.click()
                self.wait(entered.is_set)
                if remove:
                    dialog.submit(SourceJob(SourceAction.REMOVE, dialog.current().id))
                else:
                    dialog.stop.click()
                self.wait(lambda: not dialog.busy and not win._threads)
                if not remove:
                    self.assertIn("stopped", dialog.notice.text())
            self.assertEqual(dialog.items.count(), 0)

    def test_long_untrusted_excerpt_label_and_unicode_highlight(self) -> None:
        label = "<img src='file:///absent'>" + "Ö" * 180 + ".txt"
        dialog = ExcerptDialog(label, "İzmir\r\nTest 🌱", self.window)
        self.window.resize(720, 460)
        self.window.pages.present(dialog)
        self.app.processEvents()
        excerpt = dialog.findChild(QPlainTextEdit)
        self.assertIn("🌱", excerpt.textCursor().selectedText())
        self.assertLessEqual(dialog.width(), 720)
        dialog.close()

    def test_immediate_exercise_selection_uses_only_the_filename_in_history(self) -> None:
        self.path.write_text("Exercise 3: x^2=9\nSolution: x = 3")
        (self.notes / "Second.md").write_text("Exercise 3: x^2=9\nSolution: x = 4")
        self.add_notes(expected_files=2)
        self.send("Find exercise 3 in the notes and check my solution.")
        self.assertIsNotNone(self.window._choice)
        self.window.show_home()
        self.window.home.resume.click()
        self.send("Second.md")
        self.assertIsNone(self.window._choice)
        messages = self.db.get_conversation_messages(self.window.active_conversation_id)
        self.assertEqual(messages[-2]["content"], "Second.md")
        self.assertIn("Contradicted", messages[-1]["content"])
        self.ask.assert_not_called()

    def test_source_answer_has_real_click_target_and_read_only_excerpt(self) -> None:
        self.add_notes()
        win = self.window
        self.send("Seçili belgelerde çizim dersini ara.")
        self.assertIn("İzmir", win.chat_screen.toPlainText())
        self.assertTrue(win.chat.actions.isEnabled())
        win.chat.actions.click()
        self.assertTrue(win.findChild(DetailsDialog).isVisible())
        win.pages.back()
        report = next(iter(win._reports.values()))
        citation = report.citations[0]
        self.assertIn(citation.label, win.chat_screen.toPlainText())
        win.resize(1000, 680)
        self.app.processEvents()
        cursor = win.chat_screen.document().find(citation.label)
        self.assertFalse(cursor.isNull())
        cursor.setPosition(cursor.selectionStart() + 2)
        point = win.chat_screen.cursorRect(cursor).center()
        QTest.mouseClick(win.chat_screen.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.wait(lambda: win.findChild(ExcerptDialog) is not None)
        dialog = win.findChild(ExcerptDialog)
        excerpt = dialog.findChild(QPlainTextEdit)
        self.assertTrue(excerpt.isReadOnly())
        self.assertIn("Çizim", excerpt.textCursor().selectedText())
        self.tts.speak.assert_called_once_with("İzmir")
        self.extract.assert_not_called()
        self.title.assert_not_called()
        messages = self.db.get_conversation_messages(win.active_conversation_id)
        self.assertEqual(messages[-1]["content"], "İzmir")
        self.assertFalse(messages[-1]["recall_allowed"])
        self.assertNotIn("İzmir", str(self.db.recent_history(win.active_conversation_id)))
        self.assertNotIn(str(self.notes), str(messages))
        self.assertNotIn("Çizim", win.diagnostics.snapshot().display())
        self.assertNotIn("Private", str(messages))

    def test_false_and_expired_links_never_open_a_file(self) -> None:
        self.add_notes()
        win = self.window
        self.send("Search the notes for İzmir.")
        citation = next(iter(win._reports.values())).citations[0]
        self.path.unlink()
        win.open_citation(citation.handle)
        self.wait(lambda: not win._threads)
        self.assertIn("unavailable", win.findChild(ExcerptDialog).findChild(QPlainTextEdit)
                      .toPlainText().lower())
        with patch.object(win, "_start_worker") as start:
            win.open_citation("fake")
            start.assert_not_called()

    def test_one_turn_source_and_its_excerpt_leave_no_disk_index(self) -> None:
        win = self.window
        win.selected_file_paths = [str(self.path)]
        win.refresh_attachment_list()
        win.chat.search_attachments.setChecked(True)
        self.send("Find İzmir in the attached notes")
        citation = next(iter(win._reports.values())).citations[0]
        self.assertIsNotNone(citation.attachment)
        win.open_citation(citation.handle)
        self.wait(lambda: not win._threads)
        viewer = win.findChild(ExcerptDialog).findChild(QPlainTextEdit)
        self.assertIn("Çizim", viewer.toPlainText())
        self.assertFalse((self.profile / "sources").exists())

    def test_failures_keep_draft_and_selected_passage_inputs(self) -> None:
        win = self.window
        self.path.write_bytes(b"\x00\xff")
        win.selected_file_paths = [str(self.path)]
        win.refresh_attachment_list()
        win.chat.search_attachments.setChecked(True)
        self.send("Search for signal.")
        self.assertEqual(win.input_box.text(), "Search for signal.")
        self.assertEqual(win.selected_file_paths, [str(self.path)])
        self.assertTrue(win.chat.search_attachments.isChecked())
        self.assertTrue(win.retry_button.isHidden())
        self.tts.speak.assert_not_called()
        self.ask.assert_not_called()

    def test_controls_do_not_displace_composer_stop_or_context(self) -> None:
        win = self.window
        win.selected_file_paths = [str(self.path)]
        win.refresh_attachment_list()
        win.chat.set_source("Öğrenci çalışma notları " * 4, "Local index")
        for width, height in ((720, 460), (900, 650), (1366, 768)):
            win.resize(width, height)
            self.app.processEvents()
            controls = (win.chat.home, win.mode_selector, win.sources_button, win.chat.actions,
                        win.chat.local, win.chat.voice, win.chat.settings)
            for first, second in zip(controls, controls[1:]):
                self.assertLess(first.geometry().right(), second.x())
                self.assertTrue(second.accessibleName())
                self.assertTrue(win.chat.rect().contains(second.geometry()))
            self.assertGreater(win.input_box.width(), width // 3)
            self.assertTrue(win.chat.search_attachments.isVisible())
            self.assertTrue(win.context_label.isVisible())
            self.assertTrue(win.stop_voice_button.isVisible())
            self.assertLess(win.chat.content.geometry().bottom(), win.footer.y())

    def test_math_uses_no_model_and_exposes_operations(self) -> None:
        self.send("Check x² − 4 = 0, x = 3")
        self.ask.assert_not_called()
        report = next(iter(self.window._reports.values()))
        self.assertEqual(report.decision.effective, Mode.DEEP)
        self.assertIn("Auto chose Deep", self.window.chat.actions.toolTip())
        self.assertEqual(len(report.results), 2)
        self.assertIn("Contradicted", self.window.chat_screen.toPlainText())
        self.assertEqual(self.tts.speak.call_count, 1)
