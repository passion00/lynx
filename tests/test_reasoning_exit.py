"""Real Qt exits with offline transports and real disposable tool processes."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from time import sleep
from unittest.mock import Mock, patch


def run_window(action: str) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from lynx_core.database import LynxDatabase
    from lynx_core.profiles import ProfileStore
    from lynx_core.model_http import ModelError, check_cancelled
    from lynx_core.source_dialog import SourceAction, SourceJob
    from lynx_gui import SessionView

    app = QApplication([])
    began = threading.Event()
    children = []
    start_child = subprocess.Popen

    def start(*args, **kwargs):
        child = start_child(*args, **kwargs)
        children.append(child)
        began.set()
        return child

    def blocked(*args, **kwargs):
        if action == "stream":
            kwargs["on_content_delta"]("Unfinished answer")
        began.set()
        while True:
            check_cancelled()
            sleep(0.005)

    voice = Mock()
    store = ProfileStore()
    profile = store.create("Test")
    with (
        closing(store.unlock(profile.identifier)) as session,
        session.bound(),
        patch("lynx_gui.start_llama_server"),
        patch("lynx_gui.stop_llama_server"),
        patch("lynx_gui.TextToSpeechService", return_value=voice),
        patch("lynx_gui.ask_model", side_effect=blocked),
        patch("lynx_core.model_response.request_json", side_effect=blocked),
        patch("lynx_core.context_budget.request_json", side_effect=ModelError()),
        patch("lynx_core.reasoning.request_json", side_effect=ModelError()),
        patch("lynx_core.isolated.subprocess.Popen", side_effect=start),
    ):
        win = SessionView()
        win.show()
        win.show_chat()
        win.voice_enabled = True
        chat = win.active_conversation_id
        sent = False
        notes = Path.home() / "Synthetic"
        notes.mkdir()
        (notes / "test.md").write_text("# Title\n" + "Sample example\n" * 3000)

        def drive() -> None:
            nonlocal sent
            if win.shutting_down:
                return
            if not sent:
                if win._threads or not win.send_button.isEnabled():
                    return
                sent = True
                if action == "index":
                    win.sources_dialog.submit(SourceJob(SourceAction.ADD, name="Test", path=notes))
                    return
                win.input_box.setText({
                    "plan": "Calculate twice 3 plus 4",
                    "algebra": "Solve x^2 - 1 = 0",
                    "stream": "Hello!",
                }[action])
                win.send_message()
            elif began.is_set():
                if action == "stream" and "Unfinished" not in win.chat_screen.toPlainText():
                    return
                win.close()
                win.request_shutdown()

        timer = QTimer()
        timer.timeout.connect(drive)
        timer.start(8)
        QTimer.singleShot(6500, lambda: app.exit(11))
        code = app.exec()
        timer.stop()
        if code or not win._shutdown_complete or win._threads or not win.scheduler.idle:
            return 12
        if action in ("index", "algebra") and not children:
            return 13
        if any(child.returncode is None for child in children):
            return 14
        if voice.speak.called or voice.shutdown.call_count != 1:
            return 15
        with closing(LynxDatabase()) as db:
            rows = db.get_conversation_messages(chat)
            if len(rows) != (0 if action == "index" else 1) or any(row["role"] != "user" for row in rows):
                return 16
    return 0


class ReasoningExitTests(unittest.TestCase):
    def check_exit(self, action: str) -> None:
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            env = dict(os.environ, HOME=home, LYNX_DATA_DIR=str(root / "profile"),
                       QT_QPA_PLATFORM="offscreen")
            for key in ("CONFIG_HOME", "DATA_HOME", "CACHE_HOME", "STATE_HOME", "RUNTIME_DIR"):
                env[f"XDG_{key}"] = str(root / key)
            Path(env["XDG_RUNTIME_DIR"]).mkdir(mode=0o700)
            result = subprocess.run([sys.executable, "-m", "tests.test_reasoning_exit", action],
                                    capture_output=True, text=True, timeout=12, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("QThread: Destroyed", result.stderr)

    def test_close_while_indexing(self) -> None:
        self.check_exit("index")

    def test_close_during_planning(self) -> None:
        self.check_exit("plan")

    def test_close_while_server_streams(self) -> None:
        self.check_exit("stream")

    def test_close_while_calculating(self) -> None:
        self.check_exit("algebra")


if __name__ == "__main__":
    sys.exit(run_window(sys.argv[1]))
