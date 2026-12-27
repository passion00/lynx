from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from lynx_core.database import LynxDatabase
from lynx_core.diagnostics import Diagnostics
from lynx_core.settings import LynxSettings, save_settings
from lynx_gui import LynxMainWindow
from tests.local_http import server


class MeasurementTests(unittest.TestCase):
    def test_numeric_only_per_turn_and_session_counts(self):
        metrics = Diagnostics()
        with patch(
            "lynx_core.diagnostics.time.monotonic", side_effect=[5.0, 5.7, 9.0, 11.0, 12.0]
        ):
            metrics.begin()
            metrics.foreground_request()
            metrics.visible()
            metrics.visible()
            metrics.memory(0.012)
            metrics.context(256, 1024, True)
            metrics.generated(3.9, 8.2)
            metrics.finish()
            metrics.background_request()
            first = metrics.snapshot()
            self.assertAlmostEqual(first.first_visible_s, 0.7)
            self.assertEqual(first.total_s, 4.0)
            self.assertEqual(first.generation_s, 3.9)
            self.assertEqual(first.memory_ms, 12.0)
            self.assertEqual(first.tokens_per_second, 8.2)
            self.assertIn("25.0%", first.display())
            self.assertTrue(
                all(
                    value is None or type(value) in (int, float, bool)
                    for value in vars(first).values()
                )
            )
            metrics.begin()
            metrics.finish(interrupted=True)
            second = metrics.snapshot()
            self.assertEqual(second.background_requests, 1)
            self.assertEqual(second.foreground_requests, 0)
            self.assertTrue(second.interrupted)
            self.assertIsNone(second.first_visible_s)
            self.assertIsNone(second.tokens_per_second)


class GuiSchedulingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate):
        deadline = monotonic() + 4
        while monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            sleep(0.003)
        self.fail("Timed out waiting for GUI or scheduler")

    def test_new_foreground_preempts_real_http_and_background_writes_only_to_source(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def reply(handler, payload):
            if handler.path == "/apply-template":
                return handler.respond({"prompt": "formatted"})
            if handler.path == "/tokenize":
                return handler.respond({"tokens": [1] * 24})
            if payload.get("stream"):
                calls.append("foreground")
                handler.stream()
                handler.event(content="Ready.")
                # The server's actual count supersedes the preflight tokenizer.
                handler.wfile.write(b'data: {"choices":[],"usage":{"prompt_tokens":25}}\n\n')
                handler.wfile.write(b"data: [DONE]\n\n")
                return
            if "extractor" in payload["messages"][0]["content"]:
                calls.append("facts")
                if not started.is_set():
                    started.set()
                    release.wait(5)
                    return
                text = "FACT|family|The user's cat is named Luna."
            else:
                calls.append("title")
                text = "Cat care"
            handler.respond({"choices": [{"message": {"content": text}}]})

        with tempfile.TemporaryDirectory() as temp, server(reply) as port:
            path = Path(temp)
            db = LynxDatabase(path / "test.db")
            settings_path = path / "settings.json"
            save_settings(LynxSettings(port=port), settings_path)
            with patch("lynx_core.settings.SETTINGS_PATH", settings_path):
                with (
                    patch("lynx_gui.LynxDatabase", return_value=db),
                    patch.object(LynxMainWindow, "start_server_in_background"),
                ):
                    window = LynxMainWindow()
                try:
                    window.on_server_ready()
                    first = window.active_conversation_id
                    window.input_box.setText("My cat is named Luna.")
                    window.send_message()
                    self.wait(lambda: started.is_set() and window.send_button.isEnabled())
                    self.assertEqual(calls, ["foreground", "facts"])
                    self.assertEqual(window.diagnostics.snapshot().foreground_requests, 1)
                    self.assertEqual(len(db.get_conversation_messages(first)), 2)
                    window.start_new_conversation()
                    second = window.active_conversation_id
                    window.input_box.setText("Hello")
                    window.send_message()
                    self.wait(
                        lambda: window.send_button.isEnabled() and window.scheduler.idle
                    )
                    self.assertEqual(
                        calls, ["foreground", "facts", "foreground", "facts", "title"]
                    )
                    self.assertEqual(db.get_conversation(first)["title"], "Cat care")
                    self.assertEqual(db.get_conversation(second)["title"], "Hello")
                    self.assertEqual(db.list_facts()[0]["source_conversation_id"], first)
                    self.assertNotIn("Luna", window.chat_screen.toPlainText())
                    stats = window.diagnostics.snapshot()
                    self.assertEqual(stats.background_requests, 3)
                    self.assertEqual(stats.foreground_requests, 1)
                    self.assertEqual(stats.prompt_tokens, 25)
                    self.assertLessEqual(stats.first_visible_s, stats.total_s)
                    self.assertNotIn("Luna", stats.display())
                    self.assertIn("25 /", window.context_label.text())
                finally:
                    release.set()
                    self.wait(lambda: not window._threads)
                    window.scheduler.shutdown()
                    window.deleteLater()
                    db.close()
