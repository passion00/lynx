"""Exercise real Qt shutdown in child processes with a hard parent timeout."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import Mock, patch

from tests.local_http import server


def _run_window(action: str) -> int:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    import lynx_gui
    from lynx_core import model_server
    from lynx_core.database import LynxDatabase
    from lynx_core.profiles import ProfileStore
    from lynx_core.model_http import check_cancelled
    from lynx_core.settings import LynxSettings, save_settings
    from lynx_core.text_to_speech import TextToSpeechService

    app = QApplication([])
    starting = threading.Event()
    pending = threading.Event()
    playing = threading.Event()
    release = threading.Event()
    completed = action in {"skip", "deadline", "failure", "piper"}

    def start() -> None:
        starting.set()
        while action in {"startup", "cleanup"}:
            check_cancelled()
            sleep(0.005)

    def respond(handler, payload: dict) -> None:
        if handler.path != "/v1/chat/completions":
            handler.respond({}, 404)
        elif payload.get("stream"):
            handler.stream()
            handler.event(reasoning_content="transient")
            if action == "stream":
                handler.event(content="incomplete")
                release.wait(15)
            else:
                handler.event(content="Hello there")
                handler.wfile.write(b"data: [DONE]\n\n")
        elif action == "failure":
            handler.respond({}, 500)
        elif action in {"skip", "deadline", "background"}:
            pending.set()
            release.wait(15)  # No response headers. The client must interrupt the socket.
        else:
            handler.respond({"choices": [{"message": {"content": "Summary"}}]})

    def play(path: Path, cancelled) -> None:
        playing.set()
        while not cancelled():
            sleep(0.005)

    with ExitStack() as stack:
        settings = LynxSettings(tts_enabled=True)
        if completed or action in {"stream", "background"}:
            settings.port = stack.enter_context(server(respond))
        stack.callback(release.set)
        store = ProfileStore()
        profile = store.create("Test")
        session = stack.enter_context(closing(store.unlock(profile.identifier)))
        stack.enter_context(session.bound())
        if completed or action in {"stream", "background"}:
            # This fixture owns exactly one synthetic loopback server, until stack exit.
            session.model_alive = lambda host, port: (host, port) == ("127.0.0.1", settings.port)
            session.model_token = os.urandom(32).hex()
        save_settings(settings)
        if action in {"background", "history"}:
            with closing(LynxDatabase()) as db:
                chat = db.start_conversation()
                user = db.save_message(chat, "user", "My cat is named Luna.")
                db.save_message(
                    chat, "assistant", "OK", reply_to=user, extract=action == "background"
                )
                if action == "history":
                    db.end_conversation(chat)

        # A real, harmless owned child. EOF also stops it if the parent timeout fires.
        if action == "startup":
            child = stack.enter_context(
                subprocess.Popen(
                    [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                    stdin=subprocess.PIPE,
                )
            )
            model_server.server_process = child
        synth = Mock()
        synth.availability_error.return_value = None
        player = Mock()
        player.availability_error.return_value = None
        player.play.side_effect = play
        voice = TextToSpeechService("", synthesizer=synth, audio_player=player)
        voice.shutdown = Mock(wraps=voice.shutdown)
        stack.enter_context(patch("lynx_gui.TextToSpeechService", return_value=voice))
        stack.enter_context(patch("lynx_gui.start_llama_server", side_effect=start))
        stop_server = stack.enter_context(
            patch("lynx_gui.stop_llama_server", wraps=model_server.stop_llama_server)
        )
        summarize = stack.enter_context(
            patch(
                "lynx_gui.summarize_and_store_current_conversation",
                wraps=lynx_gui.summarize_and_store_current_conversation if completed else None,
            )
        )
        if action == "deadline":
            stack.enter_context(patch("lynx_gui.SUMMARY_DEADLINE_MS", 350))
        window = lynx_gui.SessionView()
        close_db = window.db.close
        if action == "cleanup":
            # finished() is emitted before native cleanup. Simulate a finalizer
            # waiting for an event queued *after* the GUI's finished handler.
            startup_thread = next(iter(window._threads))
            responded = threading.Event()
            blocked = threading.Event()

            def acknowledge() -> None:
                if startup_thread in window._threads and not window._shutdown_started:
                    responded.set()

            def slow_cleanup() -> None:
                QTimer.singleShot(0, window, acknowledge)
                if not responded.wait(1.5):
                    blocked.set()

            startup_thread.finished.connect(slow_cleanup, Qt.ConnectionType.DirectConnection)

        def check_close() -> None:
            if window._threads or window._shutdown_complete or not window.scheduler.idle:
                raise AssertionError("Cleanup was marked complete too early")
            close_db()

        window.db.close = Mock(side_effect=check_close)
        window.scheduler.shutdown = Mock(wraps=window.scheduler.shutdown)
        window.show()
        window.activateWindow()
        sent = False
        closing_at = None
        saw_skip = False

        def drive() -> None:
            nonlocal sent, closing_at, saw_skip
            if closing_at is not None:
                if window.skip_summary_button.isVisible() and pending.is_set():
                    saw_skip = True
                    if action == "skip":
                        window.skip_summary_button.click()
                return
            if action in {"startup", "cleanup"}:
                if not starting.is_set():
                    return
            elif not sent:
                ready = pending.is_set() if action == "background" else window.scheduler.idle
                if window._threads or not window.send_button.isEnabled() or not ready:
                    return
            if completed or action == "stream":
                if not sent:
                    sent = True
                    window.home.new.click()
                    window.input_box.setText("Hello!")
                    window.send_button.click()
                    return
                if completed and (window._threads or not playing.is_set()):
                    return
                if action == "stream" and "incomplete" not in window.chat_screen.toPlainText():
                    return
            if action in {"chat", "shortcut"}:
                window.home.new.click()
            if action == "history":
                window.home.resume.click()
                if len(window.message_spans) != 2:
                    app.exit(13)
                    return
                window.chat.home.click()
                window.show_diagnostics()
                window.pages.back()
            if action == "skip":
                window.chat.home.click()
            if not window.desktop.at_home and action != "shortcut":
                window.chat.menu.click()
            closing_at = monotonic()
            if action == "close":
                window.close()
            elif action == "quit":
                app.quit()
            elif action == "shortcut":
                QTest.keyClick(window, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier)
            elif action == "alt":
                QTest.keyClick(window, Qt.Key.Key_F4, Qt.KeyboardModifier.AltModifier)
            else:
                button = window.home.exit if window.desktop.at_home else window.exit_button
                if not button.isVisible():
                    app.exit(12)
                    return
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            # A repeated close during cleanup must leave the window alive.
            if not window.shutting_down or window.close() or not window.isVisible():
                app.exit(2)

        timer = QTimer()
        timer.timeout.connect(drive)
        timer.start(10)
        result = app.exec()
        timer.stop()
        if result:
            return result
        print(closing_at, monotonic(), flush=True)
        stop_server.assert_called_once()
        window.db.close.assert_called_once()
        window.scheduler.shutdown.assert_called_once()
        voice.shutdown.assert_called_once()
        synth.shutdown.assert_called_once()
        if voice._thread is not None and voice._thread.is_alive():
            return 3
        if window.isVisible() or window._threads or not window._shutdown_complete:
            return 4
        if not window.scheduler.idle or model_server.server_process is not None:
            return 5
        if action == "startup" and child.poll() is None:
            return 6
        if action == "cleanup" and (blocked.is_set() or not responded.is_set()):
            return 14
        if completed:
            summarize.assert_called_once()
            synth.synthesize.assert_called_once()
        else:
            summarize.assert_not_called()
            synth.synthesize.assert_not_called()
        if action in {"skip", "deadline"} and not saw_skip:
            return 7
        with closing(LynxDatabase()) as db:
            chat = window.active_conversation_id
            if not db.get_conversation(chat)["ended_at"]:
                return 8
            if bool(db.latest_summary(chat)) != (action == "piper"):
                return 9
            if action == "stream" and [
                m["role"] for m in db.get_conversation_messages(chat)
            ] != ["user"]:
                return 10
            if (
                action == "background"
                and not db.connection.execute(
                    "SELECT 1 FROM messages WHERE needs_facts"
                ).fetchone()
            ):
                return 11
        return 0


class GuiExitTests(unittest.TestCase):
    def run_exit_check(self, action: str) -> tuple[float, float]:
        with tempfile.TemporaryDirectory() as folder:
            env = {
                **os.environ,
                "HOME": folder,
                "XDG_CONFIG_HOME": str(Path(folder) / "config"),
                "XDG_CACHE_HOME": str(Path(folder) / "cache"),
                "LYNX_DATA_DIR": str(Path(folder) / "data"),
                "QT_QPA_PLATFORM": "offscreen",
            }
            try:
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "from tests.test_gui_exit import _run_window; "
                        "import sys; sys.exit(_run_window(sys.argv[1]))",
                        action,
                    ],
                    check=False,
                    cwd=Path(__file__).resolve().parents[1],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=12,
                )
                exited = monotonic()
            except subprocess.TimeoutExpired:
                self.fail(f"Lynx did not exit after {action}")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn("QThread: Destroyed", result.stderr)
            clicked, returned = map(float, result.stdout.split())
            return returned - clicked, exited - clicked

    def test_exit_after_idle_startup(self) -> None:
        self.run_exit_check("exit")

    def test_chat_panel_exit_after_idle_startup(self) -> None:
        self.run_exit_check("chat")

    def test_idle_history_with_diagnostics_does_not_trigger_summary(self) -> None:
        self.run_exit_check("history")

    def test_application_quit_uses_same_cleanup(self) -> None:
        self.run_exit_check("quit")

    def test_title_bar_close_exits_after_idle_startup(self) -> None:
        self.run_exit_check("close")

    def test_keyboard_shortcuts(self) -> None:
        for action in ("shortcut", "alt"):
            with self.subTest(action=action):
                self.run_exit_check(action)

    def test_cancel_startup_and_reap_only_owned_server(self) -> None:
        self.run_exit_check("startup")

    def test_gui_remains_responsive_until_native_worker_cleanup_finishes(self) -> None:
        self.run_exit_check("cleanup")

    def test_cancel_partial_stream_without_storing_or_speaking(self) -> None:
        self.run_exit_check("stream")

    def test_cancel_background_and_keep_pending_work(self) -> None:
        self.run_exit_check("background")

    def test_completed_turn_and_playback_cleanup(self) -> None:
        self.run_exit_check("piper")

    def test_failed_skipped_and_stalled_summary(self) -> None:
        for action in ("failure", "skip", "deadline"):
            with self.subTest(action=action):
                self.run_exit_check(action)


if __name__ == "__main__":
    unittest.main()
