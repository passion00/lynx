from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from lynx_core.database import LynxDatabase
from lynx_core.model_http import Cancellation, Cancelled, ModelError
from lynx_core.model_response import StreamingResponseParser, stream_chat_completion
from lynx_core.permission_manager import PermissionManager
from lynx_core.settings import LynxSettings, save_settings
from lynx_gui import LynxMainWindow
from tests.local_http import server


class StreamTests(unittest.TestCase):
    def test_all_tag_boundaries_and_unicode(self):
        source = "İlk<think>temporary</think> 👋 <THINK>özel</THINK>ışık"
        for cut in range(len(source)):
            parser = StreamingResponseParser()
            chunks = [parser.feed({"content": part}) for part in (source[:cut], source[cut:])]
            self.assertEqual("".join(chunk.content for chunk in chunks), "İlk 👋 ışık")
            self.assertEqual(parser.result().reasoning, "temporaryözel")
            self.assertEqual(parser.result().content, "İlk 👋 ışık")

    def test_reject_incomplete_streams_and_invalid_content(self):
        for last in (
            "",
            'data: {"error":"failed"}',
            'data: {"choices":[{"delta":{"content":42}}]}',
            'data: {"choices":[{"finish_reason":"length"}]}',
        ):
            response = Mock()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            response.iter_lines.return_value = [
                'data: {"choices":[{"delta":{"content":"unfinished"}}]}',
                last,
            ]
            with self.assertRaises(ModelError):
                stream_chat_completion(
                    [], LynxSettings(), request_post=Mock(return_value=response)
                )

    def test_cancel_before_request(self):
        token = Cancellation()
        token.cancel()
        post = Mock()
        with self.assertRaises(Cancelled):
            stream_chat_completion([], LynxSettings(), request_post=post, cancel=token)
        post.assert_not_called()

    def test_usage_from_real_sse_and_completed_answer(self):
        def reply(handler, data):
            handler.stream()
            handler.event(content="İstanbul")
            handler.wfile.write(
                b'data: {"choices":[],"usage":{"prompt_tokens":34,"completion_tokens":2},"timings":{"predicted_per_second":8.9}}\n\ndata: [DONE]\n\n'
            )

        with server(reply) as port:
            response = stream_chat_completion([], LynxSettings(port=port))
        self.assertEqual(response.content, "İstanbul")
        self.assertEqual(response.tokens_per_second, 8.9)
        self.assertEqual((response.prompt_tokens, response.completion_tokens), (34, 2))

    def test_interrupt_waiting_for_headers(self):
        entered = threading.Event()
        release = threading.Event()

        def wait(handler, data):
            entered.set()
            release.wait(3)

        with server(wait) as port:
            token = Cancellation()
            failures = []

            def run():
                try:
                    stream_chat_completion([], LynxSettings(port=port), cancel=token)
                except Cancelled:
                    failures.append("cancelled")

            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                token.cancel()
                thread.join(1)
                self.assertFalse(thread.is_alive())
                self.assertEqual(failures, ["cancelled"])
            finally:
                release.set()
                thread.join(3)


class StreamingGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate, seconds=3):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            sleep(0.003)
        self.fail("Timed out waiting for GUI")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.released = threading.Event()
        self.addCleanup(self.released.set)
        self.request_count = 0
        self.db = LynxDatabase(Path(temp.name) / "gui.db")
        self.addCleanup(self.db.close)
        self.enterContext(patch("lynx_core.appearance.DATA_DIR", Path(temp.name)))

        def reply(handler, payload):
            if handler.path != "/v1/chat/completions":
                handler.respond({}, 404)
                return
            self.request_count += 1
            handler.stream()
            handler.event(reasoning_content="temporary")
            handler.event(content="Merha")
            self.released.wait(3)
            try:
                handler.event(content="ba İstanbul 😊’s <b>text</b>.")
                handler.wfile.write(b"data: [DONE]\n\n")
            except (BrokenPipeError, ConnectionResetError):
                pass

        port = self.enterContext(server(reply))
        settings_path = Path(temp.name) / "settings.json"
        save_settings(LynxSettings(port=port, tts_enabled=True), settings_path)
        self.enterContext(patch("lynx_core.settings.SETTINGS_PATH", settings_path))
        self.tts = Mock()
        self.tts.availability_error.return_value = None
        with (
            patch("lynx_gui.LynxDatabase", return_value=self.db),
            patch("lynx_gui.TextToSpeechService", return_value=self.tts),
            patch.object(LynxMainWindow, "start_server_in_background"),
        ):
            self.window = LynxMainWindow()
        self.chat = self.window.active_conversation_id
        self.window.on_server_ready()
        self.window.show()
        self.window.home.new.click()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.released.set()
        if self.window._cancel:
            self.window._cancel.cancel()
        self.wait(lambda: not self.window._threads)
        self.window.scheduler.shutdown()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def send(self):
        self.window.input_box.setText("Merhaba!")
        self.window.send_message()
        self.wait(lambda: self.window._stream_start is not None)
        self.assertIn("LYNX\nMerha", self.window.chat_screen.toPlainText())
        self.assertTrue(self.window.stop_generation_button.isVisible())
        self.assertFalse(self.window.send_button.isVisible())
        self.assertTrue(self.window.stop_generation_button.isEnabled())
        self.assertEqual(self.window.thinking_panel.toPlainText(), "temporary")
        self.assertEqual(len(self.db.get_conversation_messages(self.chat)), 1)
        self.tts.speak.assert_not_called()

    def test_visible_before_done_no_duplicate_and_only_final_piper(self):
        self.send()
        self.released.set()
        self.wait(lambda: self.window.send_button.isEnabled())
        answer = "Merhaba İstanbul 😊's <b>text</b>."
        transcript = self.window.chat_screen.toPlainText()
        self.assertEqual(transcript.count(answer), 1)
        self.assertNotIn("temporary", transcript)
        self.assertEqual(self.window.thinking_panel.toPlainText(), "")
        self.assertEqual(self.db.get_conversation_messages(self.chat)[-1]["content"], answer)
        self.tts.speak.assert_called_once_with(answer)
        self.assertFalse(self.window.stop_generation_button.isEnabled())
        self.assertEqual(self.request_count, 1)

    def test_home_preserves_live_turn_and_cannot_redirect_reply(self):
        other = self.db.start_conversation("Other chat")
        self.send()
        window = self.window
        window.selected_file_paths = ["one.txt"]
        window.refresh_attachment_list()
        original = window.chat_screen.document()
        token = window._cancel
        window.chat.home.click()
        self.assertTrue(window.desktop.at_home)
        self.assertTrue(window.home.resume.hasFocus())
        self.assertFalse(window.home.new.isEnabled())
        window.home.new.click()
        window.load_conversation(other)
        window.home.resume.click()
        self.assertEqual(window.active_conversation_id, self.chat)

        def restyle():
            dialog = self.app.activeModalWidget()
            try:
                dialog.accent.setText("#FCB470")
                dialog.size_slider.setValue(112)
                dialog.apply.click()
            finally:
                if dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, restyle)
        window.appearance_action.trigger()
        # The offscreen plugin has no window manager to reactivate the parent.
        window.activateWindow()
        self.wait(window.isActiveWindow)
        self.assertEqual(window.settings.appearance.accent, "#FCB470")
        self.assertIs(window.tts_service, self.tts)
        self.tts.shutdown.assert_not_called()
        self.assertIs(original, window.chat_screen.document())
        self.assertFalse(token.event.is_set())
        self.assertEqual(window.selected_file_paths, ["one.txt"])
        self.assertEqual(window.thinking_panel.toPlainText(), "temporary")
        self.assertIn("LYNX\nMerha", window.chat_screen.toPlainText())
        self.assertTrue(window.stop_generation_button.isVisible())
        window.chat.home.click()
        self.released.set()
        self.wait(lambda: window.send_button.isEnabled())
        self.assertTrue(window.desktop.at_home)
        self.assertTrue(window.home.resume.hasFocus())
        self.assertEqual(self.db.get_conversation_messages(other), [])
        self.assertEqual(len(self.db.get_conversation_messages(self.chat)), 2)
        self.assertEqual(self.request_count, 1)
        self.tts.speak.assert_called_once()
        window.home.resume.click()
        self.assertEqual(window.selected_file_paths, [])
        self.assertFalse(window.thinking_panel.isVisible())
        text = window.chat_screen.toPlainText()
        positions = window.message_spans.copy()
        window.load_conversation(self.chat)
        self.assertEqual(window.message_spans, positions)
        self.assertEqual(window.chat_screen.toPlainText(), text)

    def test_stop_cancels_stalled_stream_and_preserves_attachments(self):
        self.send()
        self.window.selected_file_paths = ["example.txt"]
        self.window.stop_generation_button.click()
        self.wait(lambda: self.window.send_button.isEnabled(), seconds=1)
        self.assertEqual(len(self.db.get_conversation_messages(self.chat)), 1)
        self.assertEqual(self.window.selected_file_paths, ["example.txt"])
        self.assertIn("Generation stopped", self.window.chat_screen.toPlainText())
        self.assertEqual(self.window.thinking_panel.toPlainText(), "")
        self.tts.speak.assert_not_called()

    def test_full_attachment_is_retained_when_prompt_will_not_fit(self):
        directory = self.db.db_path.parent
        note = directory / "full.txt"
        note.write_text("large" * 1500)
        self.window.selected_file_paths = [str(note)]
        self.window.refresh_attachment_list()
        self.window.input_box.setText("Summarize my attachment.")
        with patch(
            "lynx_core.file_tools.get_permission_manager",
            return_value=PermissionManager(home_dir=directory),
        ):
            self.window.send_message()
            self.wait(lambda: self.window.send_button.isEnabled())
        self.assertEqual(self.window.selected_file_paths, [str(note)])
        self.assertEqual(self.request_count, 0)
        self.assertIn("full attachments", self.window.chat_screen.toPlainText())
        self.assertEqual(self.window.input_box.text(), "Summarize my attachment.")
        self.tts.speak.assert_not_called()

    def test_overflow_restores_unchanged_draft_without_inference(self):
        draft = "İstanbul" * 5000
        self.window.input_box.setText(draft)
        self.assertEqual(self.window.input_box.text(), draft)
        self.window.preview_context()
        self.assertIn("CONTEXT", self.window.context_label.text())
        self.window.send_message()
        self.wait(lambda: self.window.send_button.isEnabled())
        self.assertIn("Context limit", self.window.chat_screen.toPlainText())
        self.assertEqual(self.window.input_box.text(), draft)
        self.assertEqual(self.db.recent_history(self.chat), [])
        self.assertEqual(self.db.get_conversation_messages(self.chat)[0]["content"], draft)
        self.assertEqual(self.request_count, 0)
        self.tts.speak.assert_not_called()

    def test_immediate_sequential_turns_keep_one_reply_each(self):
        self.released.set()
        for _ in range(20):
            self.window.input_box.setText("Hello!")
            self.window.send_message()
            self.wait(lambda: self.window.send_button.isEnabled())
        self.wait(lambda: not self.window._threads)
        transcript = self.db.get_conversation_messages(self.chat)
        self.assertEqual([msg["role"] for msg in transcript], ["user", "assistant"] * 20)
        self.assertEqual(self.request_count, 20)
        self.assertEqual(self.tts.speak.call_count, 20)

    def test_close_cancels_turn_and_waits_for_threads(self):
        self.send()
        with patch("lynx_gui.QApplication.quit") as quit_app:
            self.window.request_shutdown()
            self.wait(lambda: not self.window._threads, seconds=2)
            quit_app.assert_called_once()
        self.assertTrue(self.window.scheduler.idle)
        self.tts.shutdown.assert_called_once()
        self.tts.speak.assert_not_called()
