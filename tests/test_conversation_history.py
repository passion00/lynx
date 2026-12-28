from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from lynx_core.database import LynxDatabase, generate_conversation_title
from lynx_core.settings import LynxSettings
from lynx_gui import LynxMainWindow, build_active_memory_from_history


class ConversationHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temporary_directory.name) / "lynx.db"
        self.db = LynxDatabase(self.db_path)

    def tearDown(self) -> None:
        self.db.close()
        self.temporary_directory.cleanup()

    def test_create_conversation_and_retrieve_messages_in_order(self) -> None:
        conversation_id = self.db.start_conversation("New Conversation")
        self.db.save_message(conversation_id, "user", "First question")
        self.db.save_message(conversation_id, "assistant", "First answer")

        messages = self.db.get_conversation_messages(conversation_id)

        self.assertEqual(
            [(message["role"], message["content"]) for message in messages],
            [
                ("user", "First question"),
                ("assistant", "First answer"),
            ],
        )

    def test_second_conversation_does_not_mix_messages(self) -> None:
        first_id = self.db.start_conversation("First")
        second_id = self.db.start_conversation("Second")
        self.db.save_message(first_id, "user", "Only in first")
        self.db.save_message(second_id, "user", "Only in second")

        first_messages = self.db.get_conversation_messages(first_id)
        second_messages = self.db.get_conversation_messages(second_id)

        self.assertEqual([message["content"] for message in first_messages], ["Only in first"])
        self.assertEqual([message["content"] for message in second_messages], ["Only in second"])

    def test_recent_conversations_are_sorted_by_updated_at(self) -> None:
        first_id = self.db.start_conversation("First")
        second_id = self.db.start_conversation("Second")
        self.db.save_message(second_id, "user", "Second activity")
        self.db.save_message(first_id, "user", "Newest activity")

        conversations = self.db.list_recent_conversations()

        self.assertEqual([conversation["id"] for conversation in conversations], [first_id, second_id])

    def test_reopen_old_conversation_and_append_messages(self) -> None:
        first_id = self.db.start_conversation("First")
        second_id = self.db.start_conversation("Second")
        self.db.save_message(first_id, "user", "Old question")
        self.db.save_message(second_id, "user", "Other conversation")

        reopened = self.db.get_conversation_messages(first_id)
        self.assertEqual(reopened[0]["content"], "Old question")

        self.db.save_message(first_id, "user", "Continued question")
        self.db.save_message(first_id, "assistant", "Continued answer")
        messages = self.db.get_conversation_messages(first_id)

        self.assertEqual(
            [message["content"] for message in messages],
            ["Old question", "Continued question", "Continued answer"],
        )
        self.assertEqual(self.db.list_recent_conversations()[0]["id"], first_id)

    def test_history_persists_after_database_reopen(self) -> None:
        conversation_id = self.db.start_conversation("Persistent")
        self.db.save_message(conversation_id, "user", "Remember this message")
        self.db.save_message(conversation_id, "assistant", "It is stored")
        self.db.close()

        reopened_db = LynxDatabase(self.db_path)
        try:
            conversation = reopened_db.get_conversation(conversation_id)
            messages = reopened_db.get_conversation_messages(conversation_id)
        finally:
            reopened_db.close()

        self.db = LynxDatabase(self.db_path)
        self.assertEqual(conversation["title"], "Persistent")
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[-1]["content"], "It is stored")

    def test_title_generation_uses_first_useful_portion(self) -> None:
        self.assertEqual(generate_conversation_title("  Hello   Lynx  "), "Hello Lynx")
        self.assertEqual(generate_conversation_title("   \n\t  "), "New Conversation")

        long_message = "This is a deliberately long first user message for title generation"
        title = generate_conversation_title(long_message)
        self.assertLessEqual(len(title), 50)
        self.assertTrue(title.endswith("..."))
        self.assertTrue(long_message.startswith(title[:-3].rstrip()))

    def test_reopened_history_builds_isolated_bounded_context(self) -> None:
        first_history = [
            {"role": "user", "content": f"first-{index}"}
            for index in range(35)
        ]
        second_history = [{"role": "user", "content": "second-only"}]

        first_memory = build_active_memory_from_history(first_history).get_messages()
        second_memory = build_active_memory_from_history(second_history).get_messages()

        self.assertEqual(len(first_memory) - 1, 30)
        self.assertEqual(first_memory[1]["content"], "first-5")
        self.assertNotIn("second-only", [message["content"] for message in first_memory])
        self.assertEqual(second_memory[-1]["content"], "second-only")


class ConversationMigrationTests(unittest.TestCase):
    def test_existing_conversations_receive_updated_at_without_data_loss(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            db_path = Path(temporary_directory) / "legacy.db"
            connection = sqlite3.connect(db_path)
            connection.executescript(
                """
                CREATE TABLE conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT,
                    started_at TEXT NOT NULL,
                    ended_at TEXT
                );
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                INSERT INTO conversations (title, started_at)
                VALUES ('Legacy conversation', '2026-01-01T10:00:00');
                INSERT INTO messages (conversation_id, role, content, created_at)
                VALUES (1, 'user', 'Legacy message', '2026-01-02T10:00:00');
                """
            )
            connection.commit()
            connection.close()

            database = LynxDatabase(db_path)
            try:
                conversation = database.get_conversation(1)
                messages = database.get_conversation_messages(1)
            finally:
                database.close()

            self.assertEqual(conversation["title"], "Legacy conversation")
            self.assertEqual(conversation["title_source"], "automatic")
            self.assertEqual(conversation["updated_at"], "2026-01-02T10:00:00")
            self.assertEqual(messages[0]["content"], "Legacy message")


class ConversationSidebarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def test_open_saved_conversation_and_start_new_chat(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = LynxDatabase(Path(temporary_directory) / "gui.db")
            first_id = database.start_conversation("First chat")
            database.save_message(first_id, "user", "First question")
            database.save_message(first_id, "assistant", "First answer")
            second_id = database.start_conversation("Second chat")
            database.save_message(second_id, "user", "Second question")

            with (
                patch("lynx_core.appearance.DATA_DIR", database.db_path.parent),
                patch("lynx_gui.LynxDatabase", return_value=database),
                patch(
                    "lynx_gui.load_settings",
                    return_value=LynxSettings(tts_enabled=False),
                ),
                patch.object(LynxMainWindow, "start_server_in_background"),
            ):
                window = LynxMainWindow()

            self.assertEqual(window.active_conversation_id, second_id)

            first_item = next(
                window.conversation_list.item(row)
                for row in range(window.conversation_list.count())
                if window.conversation_list.item(row).data(
                    Qt.ItemDataRole.UserRole
                )
                == first_id
            )
            window.selected_file_paths = ["/tmp/temporary-attachment.txt"]
            window.refresh_attachment_list()
            window.open_conversation_item(first_item)

            self.assertEqual(window.active_conversation_id, first_id)
            self.assertIn("First question", window.chat_screen.toPlainText())
            self.assertIn("First answer", window.chat_screen.toPlainText())
            self.assertNotIn("Second question", window.chat_screen.toPlainText())
            self.assertEqual(window.selected_file_paths, [])
            self.assertEqual(
                window.memory.get_messages()[-1]["content"],
                "First answer",
            )
            self.assertNotIn(
                "Second question",
                [
                    message["content"]
                    for message in window.session_messages_for_summary
                ],
            )

            previous_id = window.active_conversation_id
            window.start_new_conversation()

            self.assertNotEqual(window.active_conversation_id, previous_id)
            self.assertEqual(window.chat_screen.toPlainText(), "")
            self.assertEqual(window.memory.message_count(), 0)
            self.assertIsNotNone(
                database.get_conversation(window.active_conversation_id)
            )

            window.deleteLater()
            database.close()


if __name__ == "__main__":
    unittest.main()
