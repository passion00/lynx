from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from lynx_core.database import LynxDatabase
from lynx_core.memory_dialog import FactEditor, MemoryManager
from lynx_core.memory_retriever import retrieve_relevant_context
from lynx_core.settings import LynxSettings
from lynx_gui import LynxMainWindow, ModelSettingsDialog


class MemoryGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = LynxDatabase(Path(folder.name) / "gui.db")
        self.addCleanup(self.db.close)
        self.enterContext(patch("lynx_core.appearance.DATA_DIR", Path(folder.name)))
        self.chat = self.db.start_conversation("Pets")
        self.user = self.db.save_message(self.chat, "user", "🐈 My cat is named Luna.")
        self.db.save_message(self.chat, "assistant", "Luna is a lovely name.")
        self.fact = self.db.save_fact("The cat is named Luna.", "family", self.chat, self.user)
        self.other = self.db.start_conversation("Another chat")
        self.db.save_message(self.other, "user", "Today's question")
        with (
            patch("lynx_gui.LynxDatabase", return_value=self.db),
            patch("lynx_gui.load_settings", return_value=LynxSettings()),
            patch.object(LynxMainWindow, "start_server_in_background"),
        ):
            self.window = LynxMainWindow()
        self.window.set_input_enabled(True)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.scheduler.shutdown)

    def manager(self):
        dialog = MemoryManager(self.db, self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_source_navigation_and_dates(self):
        def source(dialog):
            dialog.source_button.click()
            return QDialog.DialogCode.Accepted

        dialog = self.manager()
        detail = dialog.detail.toPlainText()
        for label in ("Pets", "Created", "Modified", "Confidence", f"message {self.user}"):
            self.assertIn(label, detail)
        with patch.object(MemoryManager, "exec", source):
            self.window.memory_action.trigger()
        self.assertEqual(self.window.active_conversation_id, self.chat)
        self.assertIn("Luna", self.window.chat_screen.textCursor().selectedText())

    def test_manual_add_edit_filter_disable_and_reactivate(self):
        dialog = self.manager()

        def submit(editor):
            editor.category.setCurrentText("project")
            editor.text.setPlainText("I build toy trains.")
            return QDialog.DialogCode.Accepted

        with patch.object(FactEditor, "exec", submit):
            dialog.add_button.click()
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertIn("2 active", dialog.stats.text())
        dialog.category.setCurrentIndex(dialog.category.findData("project"))
        self.assertIn("trains", dialog.selected()["fact"])
        self.assertFalse(dialog.source_button.isEnabled())
        dialog.search.setText("Luna")
        self.assertFalse(dialog.edit_button.isEnabled())
        dialog.category.setCurrentIndex(0)
        self.assertEqual(dialog.table.rowCount(), 1)
        dialog.toggle_button.click()
        self.assertEqual(dialog.toggle_button.text(), "Reactivate")
        self.assertFalse(retrieve_relevant_context(self.db, "cat name"))
        dialog.toggle_button.click()
        self.assertIn("Luna", retrieve_relevant_context(self.db, "cat name"))
        with patch.object(FactEditor, "exec", submit):
            dialog.edit_button.click()
        self.assertEqual(self.db.list_facts("Luna"), [])
        self.assertEqual(len(self.db.list_facts("trains")), 2)

    def test_conflicts_and_forget_confirmation(self):
        self.db.save_fact("My cat is named Sky.", "family")
        self.db.save_fact("I prefer tea.", "preference")
        dialog = self.manager()
        dialog.conflicts.click()
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertIn("Superseded", [dialog.table.item(i, 2).text() for i in range(2)])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            dialog.forget_button.click()
        self.assertEqual(len(self.db.list_facts()), 3)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog.forget_button.click()
        self.assertEqual(len(self.db.list_facts()), 2)

    def test_forget_invalidates_in_memory_context_keeps_draft_and_transcript(self):
        self.window.load_conversation(self.chat)
        self.window.input_box.setText("draft")

        def forget(dialog):
            dialog.forget_button.click()
            return QDialog.DialogCode.Accepted

        with (
            patch.object(MemoryManager, "exec", forget),
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
        ):
            self.window.open_memory_manager()
        self.assertEqual(self.window.input_box.text(), "draft")
        self.assertFalse(self.window.memory.message_count())
        self.assertEqual(self.window.session_messages_for_summary, [])
        self.assertIn("Luna", self.window.chat_screen.toPlainText())
        self.assertEqual(len(self.db.search_conversations("Luna")), 2)
        self.assertEqual(retrieve_relevant_context(self.db, "cat name"), "")
        self.window.load_conversation(self.chat)
        self.assertFalse(self.window.memory.message_count())

    def test_sidebar_highlight_jump_rename_and_confirmed_delete(self):
        window = self.window
        window.conversation_search.setText("luna")
        window.refresh_conversation_sidebar()
        self.assertEqual(window.conversation_list.count(), 2)
        for index in range(2):
            item = window.conversation_list.item(index)
            label = window.conversation_list.itemWidget(item)
            self.assertIn("background-color", label.text())
            self.assertEqual(item.data(Qt.ItemDataRole.UserRole), self.chat)
            window.conversation_list.setCurrentItem(item)
            window.open_conversation_item(item)
            self.assertEqual(window.active_conversation_id, self.chat)
            self.assertEqual(window.chat_screen.textCursor().selectedText(), "Luna")
        window.conversation_search.clear()
        window.refresh_conversation_sidebar()
        with patch("lynx_gui.QInputDialog.getText", return_value=("Chosen", True)):
            window.rename_button.click()
        self.assertEqual(self.db.get_conversation(self.chat)["title_source"], "manual")
        self.assertEqual(self.db.get_conversation(self.chat)["title"], "Chosen")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            window.delete_button.click()
        self.assertIsNotNone(self.db.get_conversation(self.chat))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            window.delete_button.click()
        self.assertIsNone(self.db.get_conversation(self.chat))
        self.assertEqual(window.active_conversation_id, self.other)
        self.assertNotIn("Luna", window.chat_screen.toPlainText())

    def test_settings_memory_round_trip(self):
        dialog = ModelSettingsDialog(LynxSettings())
        self.addCleanup(dialog.deleteLater)
        dialog.semantic_input.setChecked(True)
        dialog.embedding_model_input.setText("local-test")
        dialog.memory_top_k_input.setValue(8)
        updated = dialog.get_settings()
        self.assertTrue(updated.semantic_enabled)
        self.assertEqual(updated.embedding_model, "local-test")
        self.assertEqual(updated.memory_top_k, 8)
