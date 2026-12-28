from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from lynx_core.conversation_titles import (
    TITLE_EXCERPT_MAX_CHARS,
    build_title_excerpt,
    generate_conversation_title_for_id,
    generate_semantic_title,
    sanitize_title,
)
from lynx_core.database import LynxDatabase
from lynx_core.settings import LynxSettings
from lynx_gui import LynxMainWindow, SendMessageWorker


class FakeResponse:
    def __init__(self, content: str):
        self.content = content

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"choices": [{"message": {"content": self.content}}]}


class ConversationTitleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.db = LynxDatabase(
            Path(self.temporary_directory.name) / "conversation-titles.db"
        )
        self.settings = LynxSettings()

    def tearDown(self) -> None:
        self.db.close()
        self.temporary_directory.cleanup()

    def _eligible_messages(self) -> list[dict]:
        return [
            {"role": "user", "content": "Help diagnose my 35M model validation loss"},
            {"role": "assistant", "content": "The gap suggests overfitting."},
        ]

    def test_new_conversation_starts_with_placeholder_title(self) -> None:
        conversation_id = self.db.start_conversation()
        conversation = self.db.get_conversation(conversation_id)
        self.assertEqual(conversation["title"], "New Conversation")
        self.assertEqual(conversation["title_source"], "automatic")

    def test_semantic_title_is_stored_without_modifying_messages(self) -> None:
        conversation_id = self.db.start_conversation()
        for message in self._eligible_messages():
            self.db.save_message(conversation_id, message["role"], message["content"])
        messages_before = self.db.get_conversation_messages(conversation_id)

        result = generate_conversation_title_for_id(
            self.db,
            conversation_id,
            settings=self.settings,
            request_post=lambda *args, **kwargs: FakeResponse(
                "35M Model Overfitting"
            ),
        )

        self.assertEqual(result.title, "35M Model Overfitting")
        self.assertEqual(
            self.db.get_conversation(conversation_id)["title"],
            "35M Model Overfitting",
        )
        self.assertEqual(
            self.db.get_conversation_messages(conversation_id), messages_before
        )
        self.assertEqual(len(messages_before), 2)

    def test_title_output_is_sanitized(self) -> None:
        self.assertEqual(sanitize_title('  "35M Model Overfitting"  '), "35M Model Overfitting")
        self.assertEqual(sanitize_title("Title: Lynx Permission System"), "Lynx Permission System")
        self.assertEqual(
            sanitize_title("  RTX 5090\n  Workstation   Plan. "),
            "RTX 5090 Workstation Plan",
        )

    def test_invalid_output_uses_first_message_fallback(self) -> None:
        result = generate_semantic_title(
            self._eligible_messages(),
            settings=self.settings,
            request_post=lambda *args, **kwargs: FakeResponse("---"),
        )
        self.assertTrue(result.used_fallback)
        self.assertTrue(result.title.startswith("Help diagnose my 35M model"))

    def test_request_failure_uses_fallback_without_raising(self) -> None:
        def fail(*args, **kwargs):
            raise TimeoutError("local model timed out")

        result = generate_semantic_title(
            self._eligible_messages(),
            settings=self.settings,
            request_post=fail,
        )
        self.assertTrue(result.used_fallback)
        self.assertNotEqual(result.title, "New Conversation")

    def test_excerpt_is_bounded_and_excludes_attachment_system_content(self) -> None:
        messages = [
            {"role": "system", "content": "SECRET ATTACHMENT CONTENT"},
            {"role": "user", "content": "Summarize my attached profile"},
            {"role": "assistant", "content": "It describes a software engineer." * 200},
        ]
        captured_payload = {}

        def capture(*args, **kwargs):
            captured_payload.update(kwargs["json"])
            return FakeResponse("Software Engineer Profile")

        result = generate_semantic_title(
            messages,
            settings=self.settings,
            request_post=capture,
        )
        prompt_text = captured_payload["messages"][1]["content"]
        self.assertEqual(result.title, "Software Engineer Profile")
        self.assertNotIn("SECRET ATTACHMENT CONTENT", prompt_text)
        self.assertLessEqual(len(build_title_excerpt(messages)), TITLE_EXCERPT_MAX_CHARS)

    def test_manual_title_is_not_overwritten(self) -> None:
        conversation_id = self.db.start_conversation()
        for message in self._eligible_messages():
            self.db.save_message(conversation_id, message["role"], message["content"])
        self.db.update_conversation_title(
            conversation_id,
            "My Custom Title",
            title_source="manual",
            preserve_manual=False,
        )

        result = generate_conversation_title_for_id(
            self.db,
            conversation_id,
            settings=self.settings,
            request_post=lambda *args, **kwargs: FakeResponse("Replacement Title"),
        )
        self.assertIsNone(result)
        self.assertEqual(
            self.db.get_conversation(conversation_id)["title"], "My Custom Title"
        )


class TitleMessagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def test_title_failure_does_not_discard_normal_answer(self) -> None:
        worker = SendMessageWorker(
            user_message="Question",
            active_messages=[
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Question"},
            ],
            conversation_id=1,
            current_message_id=1,
            should_generate_title=True,
            settings=LynxSettings(),
        )
        finished_values = []
        worker.finished.connect(lambda *values: finished_values.append(values))
        fake_db = Mock()

        with (
            patch("lynx_gui.LynxDatabase", return_value=fake_db),
            patch("lynx_gui.extract_and_store_facts", return_value=[]),
            patch("lynx_gui.run_autonomous_file_tool", return_value=None),
            patch(
                "lynx_gui.load_attachment_context",
                return_value=SimpleNamespace(context="", errors=[], warnings=[]),
            ),
            patch("lynx_gui.extract_wikipedia_query", return_value=""),
            patch("lynx_gui.retrieve_relevant_context", return_value=""),
            patch("lynx_gui.ask_model", return_value="Normal assistant answer"),
            patch("lynx_gui.generate_semantic_title", side_effect=RuntimeError("fail")),
        ):
            worker.run()

        self.assertEqual(finished_values[0][0], "Normal assistant answer")
        self.assertEqual(finished_values[0][3], "Question")

    def test_sidebar_reflects_title_saved_with_assistant_response(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = LynxDatabase(Path(temporary_directory) / "gui.db")
            conversation_id = database.start_conversation()
            database.save_message(conversation_id, "user", "Plan an RTX workstation")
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

            window.on_answer_ready(
                "Here is a workstation plan.",
                generated_title="RTX 5090 Workstation Plan",
            )
            labels = [
                window.conversation_list.item(row).text()
                for row in range(window.conversation_list.count())
                if window.conversation_list.item(row).data(Qt.ItemDataRole.UserRole)
                == conversation_id
            ]
            self.assertTrue(labels[0].startswith("RTX 5090 Workstation Plan"))
            self.assertEqual(len(database.get_conversation_messages(conversation_id)), 2)
            window.deleteLater()
            database.close()


if __name__ == "__main__":
    unittest.main()
