"""Offline checks of the two persistent desktop pages and the transcript."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from lynx_core.database import LynxDatabase
from lynx_core.memory_dialog import MemoryManager
from lynx_core.model_http import Cancellation
from lynx_core.settings import LynxSettings
from lynx_gui import LynxMainWindow, ModelSettingsDialog


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = LynxDatabase(root / "test.db")
        self.addCleanup(self.db.close)
        self.enterContext(patch("lynx_core.appearance.DATA_DIR", root))
        self.settings = LynxSettings()
        self.enterContext(patch("lynx_core.settings.SETTINGS_PATH", root / "settings.json"))
        self.enterContext(patch("lynx_gui.load_settings", return_value=self.settings))
        self.start = self.enterContext(
            patch.object(LynxMainWindow, "start_server_in_background")
        )
        self.ask = self.enterContext(patch("lynx_gui.ask_model"))

    def window(self) -> LynxMainWindow:
        with patch("lynx_gui.LynxDatabase", return_value=self.db):
            win = LynxMainWindow()
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.hide)
        self.addCleanup(win.scheduler.shutdown)
        self.addCleanup(win.search_timer.stop)
        self.addCleanup(win.context_timer.stop)
        win.show()
        win.activateWindow()
        self.app.processEvents()
        return win

    def test_keyboard_defaults_mouse_and_scoped_editing_during_startup(self) -> None:
        win = self.window()
        self.assertTrue(win.desktop.at_home)
        self.assertFalse(win.home.resume.isEnabled())
        self.assertTrue(win.home.new.hasFocus())
        self.assertFalse(win.send_button.isEnabled())
        self.assertTrue(win.home.exit.isEnabled())
        QTest.keyClick(win.home.new, Qt.Key.Key_Up)
        self.assertTrue(win.home.exit.hasFocus())
        QTest.keyClick(win.home.exit, Qt.Key.Key_Down)
        QTest.keyClick(win.home.new, Qt.Key.Key_Tab)
        self.assertTrue(win.home.history.hasFocus())
        QTest.keyClick(win.home.history, Qt.Key.Key_Return)
        self.assertFalse(win.desktop.at_home)
        self.assertTrue(win.conversation_search.hasFocus())
        QTest.keyClicks(win.conversation_search, "hello")
        self.assertEqual(win.conversation_search.text(), "hello")
        QTest.keyClick(win.conversation_search, Qt.Key.Key_Escape)
        self.assertFalse(win.chat.history.isVisible())
        self.assertTrue(win.input_box.hasFocus())
        QTest.keyClicks(win.input_box, "Draft")
        QTest.keyClick(win.input_box, Qt.Key.Key_Left)
        self.assertEqual(win.input_box.cursorPosition(), 4)
        QTest.keyClick(win.input_box, Qt.Key.Key_Escape)
        self.assertTrue(win.desktop.at_home)
        self.assertTrue(win.home.resume.hasFocus())
        QTest.mouseClick(win.home.resume, Qt.MouseButton.LeftButton)
        self.assertTrue(win.input_box.hasFocus())
        self.assertEqual(win.input_box.text(), "Draft")
        win.chat.home.click()
        win.on_server_ready()
        self.assertTrue(win.home.resume.hasFocus())
        self.start.assert_called_once()
        self.ask.assert_not_called()

    def test_restart_and_retry_during_startup_keep_one_lifecycle(self) -> None:
        win = self.window()
        win._cancel = cancel = Cancellation()
        scheduler = win.scheduler
        with (
            patch.object(ModelSettingsDialog, "exec", return_value=QDialog.DialogCode.Accepted),
            patch.object(
                ModelSettingsDialog, "get_settings", return_value=LynxSettings(port=34789)
            ),
            patch.object(win, "_start_worker") as start,
        ):
            win.model_action.trigger()
            self.assertTrue(cancel.event.is_set())
            start.assert_not_called()
            win.on_server_error("Cancelled startup")
            start.assert_called_once()
            self.assertIs(start.call_args.args[0].scheduler, scheduler)
            self.assertTrue(start.call_args.args[0].restart)
            win.on_server_error("Unavailable")
            self.assertTrue(win.retry_button.isVisible())
            self.assertIn("UNAVAILABLE", win.status_label.text())
            self.assertTrue(win.home.exit.isEnabled())
            win.retry_button.click()
            self.assertEqual(start.call_count, 2)
            self.assertTrue(win.retry_button.isHidden())
            self.assertIn("RESTART", win.status_label.text())
        win.on_server_ready()
        self.assertFalse(win.footer.bars.timer.isActive())

    def test_continue_prefers_history_and_new_chat_reuses_blank(self) -> None:
        saved = self.db.start_conversation("A conversation")
        self.db.save_message(saved, "user", "A saved message")
        empty = self.db.start_conversation()
        win = self.window()
        self.assertEqual(win.active_conversation_id, saved)
        self.assertTrue(win.home.resume.hasFocus())
        win.home.new.click()
        self.assertEqual(win.active_conversation_id, empty)
        for _ in range(3):
            win.chat.home.click()
            win.home.new.click()
        self.assertEqual(len(self.db.list_recent_conversations()), 2)
        self.assertEqual(win.chat_screen.toPlainText(), "")

    def test_long_chat_draft_attachments_scroll_and_jump_survive_navigation(self) -> None:
        chat = self.db.start_conversation()
        for i in range(200):
            self.db.save_message(chat, "assistant", f"Result {i} 🐾\nİstanbul")
        win = self.window()
        self.assertFalse(win.message_spans)
        win.home.resume.click()
        QTest.qWait(180)
        self.assertEqual(len(win.message_spans), 200)
        bar = win.chat_screen.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())
        target = list(win.message_spans)[36]
        win.navigate_to_message(target, "istanbul")
        self.assertEqual(win.chat_screen.textCursor().selectedText(), "İstanbul")
        win.input_box.setText("Draft 🐈")
        win.selected_file_paths = ["one.txt", "two.txt"]
        win.refresh_attachment_list()
        win.attachment_list.setCurrentRow(1)
        self.app.processEvents()
        position = bar.value()
        self.assertGreater(position, 0)
        self.assertLess(position, bar.maximum())
        document = win.chat_screen.document()
        revision = document.revision()
        for _ in range(3):
            win.chat.home.click()
            self.app.processEvents()
            win.home.resume.click()
            self.app.processEvents()
        self.assertIs(win.chat_screen.document(), document)
        self.assertEqual(document.revision(), revision)
        self.assertEqual(position, bar.value())
        self.assertEqual(win.chat_screen.textCursor().selectedText(), "İstanbul")
        self.assertEqual(win.input_box.text(), "Draft 🐈")
        self.assertEqual(win.selected_file_paths, ["one.txt", "two.txt"])
        self.assertEqual(win.attachment_list.currentRow(), 1)
        center = win.chat_screen.viewport().rect().center()
        original = win.chat_screen.cursorForPosition(center).blockNumber()
        win.resize(1050, 700)
        QTest.qWait(220)
        center = win.chat_screen.viewport().rect().center()
        self.assertLessEqual(
            abs(win.chat_screen.cursorForPosition(center).blockNumber() - original), 2
        )
        self.assertEqual(win.chat_screen.textCursor().selectedText(), "İstanbul")
        self.ask.assert_not_called()

    def test_control_m_opens_source_in_chat_from_home(self) -> None:
        chat = self.db.start_conversation("Example")
        message = self.db.save_message(chat, "user", "🐈 The cat is named Luna.")
        self.db.save_fact("The cat is named Luna.", "family", chat, message)
        win = self.window()

        def jump(dialog) -> int:
            dialog.source_button.click()
            return QDialog.DialogCode.Accepted

        with patch.object(MemoryManager, "exec", jump):
            QTest.keyClick(win, Qt.Key.Key_M, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(win.desktop.at_home)
        self.assertIn("Luna", win.chat_screen.textCursor().selectedText())

    def test_plain_text_and_document_offsets_match_after_reload_and_resize(self) -> None:
        chat = self.db.start_conversation("<script>")
        source = self.db.save_message(chat, "user", "🐈 <img src='invalid'>\r\n<em>İzmir</em>")
        win = self.window()
        win.home.resume.click()
        win._turn = (chat, source, "Hi")
        win._cancel = Cancellation()
        win.on_content_update("😺 <b>Ş")
        win.on_content_update("irin</b>\nA’B")
        win.on_answer_ready("😺 <b>Şirin</b>\nA’B")
        self.app.processEvents()
        reply = self.db.get_conversation_messages(chat)[-1]["id"]
        text = win.chat_screen.toPlainText()
        self.assertIn("😺 <b>Şirin</b>\nA'B", text)
        self.assertIn("<img src='invalid'>", text)
        win.navigate_to_message(reply, "sirin")
        self.assertEqual(win.chat_screen.textCursor().selectedText(), "Şirin")
        self.assertFalse(win.chat_screen.textCursor().charFormat().isAnchor())
        positions = win.message_spans.copy()
        win.resize(1366, 768)
        self.app.processEvents()
        self.assertEqual(win.chat_screen.textCursor().selectedText(), "Şirin")
        before = win.chat_screen.textCursor().charFormat()
        win.load_conversation(chat)
        self.assertEqual(win.chat_screen.toPlainText(), text)
        self.assertEqual(win.message_spans, positions)
        win.navigate_to_message(source, "izmir")
        self.assertEqual(win.chat_screen.textCursor().selectedText(), "İzmir")
        win.navigate_to_message(reply, "sirin")
        self.assertEqual(win.chat_screen.textCursor().charFormat(), before)
        win.navigate_to_message(reply)
        cursor = win.chat_screen.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        self.assertEqual(cursor.blockFormat().leftMargin(), win.chat_screen._gutter)

    def test_split_crlf_preserves_streamed_text_and_search_offsets(self) -> None:
        chat = self.db.start_conversation()
        source = self.db.save_message(chat, "user", "Show two lines")
        win = self.window()
        win.home.resume.click()
        win._turn = (chat, source, "Show two lines")
        win._cancel = Cancellation()
        chunks = ("First\r", "\n", "🐾 Şirin")
        for chunk in chunks:
            win.on_content_update(chunk)
        text = win.chat_screen.toPlainText()
        self.assertTrue(text.endswith("First\n🐾 Şirin"))
        win.on_answer_ready("".join(chunks))
        reply = self.db.get_conversation_messages(chat)[-1]["id"]
        spans = win.message_spans.copy()
        win.navigate_to_message(reply, "sirin")
        self.assertEqual(win.chat_screen.textCursor().selectedText(), "Şirin")
        win.load_conversation(chat)
        self.assertEqual(win.chat_screen.toPlainText(), text)
        self.assertEqual(win.message_spans, spans)

    def test_cache_geometry_context_and_busy_animation(self) -> None:
        win = self.window()
        win.on_context_update(512, 2048, 400, True, 3)
        self.assertEqual(win.footer.meter.fraction, 0.25)
        self.assertIn("≈512", win.context_label.text())
        self.assertIn("400 tokens reserved", win.context_label.toolTip())
        self.assertIn("3 older items", win.footer.meter.toolTip())
        self.assertTrue(win.footer.bars.timer.isActive())
        win.hide()
        self.assertFalse(win.footer.bars.timer.isActive())
        win.show()
        win.showMinimized()
        self.app.processEvents()
        win.footer.set_status("Restarting…", busy=True)
        self.assertFalse(win.footer.bars.timer.isActive())
        win.showNormal()
        self.app.processEvents()
        self.assertTrue(win.footer.bars.timer.isActive())
        win.on_server_ready()
        for width, height in ((720, 460), (720, 510), (900, 650), (1366, 768), (1920, 1080)):
            win.resize(width, height)
            win.show_home()
            self.app.processEvents()
            self.assertEqual(win.width(), width)
            self.assertTrue(win.home.rect().contains(win.home.exit.geometry()))
            self.assertLess(win.home.settings.geometry().right(), width * 0.61)
            self.assertLess(win.home.exit.geometry().bottom(), win.footer.y())
            ratio = win.desktop.devicePixelRatioF()
            first = win.desktop.art.frame(win.size(), ratio, win.desktop.look, True)
            self.assertEqual(first.devicePixelRatioF(), ratio)
            self.assertEqual(first.size(), win.size() * ratio)
            win.show_chat()
            self.app.processEvents()
            self.assertGreater(win.input_box.width(), width / 3)
            self.assertLess(win.chat.content.geometry().bottom(), win.footer.y())
            self.assertLess(win.footer.status.geometry().right(), win.context_label.x())
            self.assertIs(
                first, win.desktop.art.frame(win.size(), ratio, win.desktop.look, True)
            )
        changed = 1.5 if ratio == 1 else 1.0
        rescaled = win.desktop.art.frame(win.size(), changed, win.desktop.look, True)
        self.assertIsNot(first, rescaled)
        self.assertEqual(rescaled.devicePixelRatioF(), changed)
        self.assertEqual(rescaled.size(), win.size() * changed)
        self.assertFalse(win.footer.bars.timer.isActive())
