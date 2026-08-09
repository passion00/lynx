from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from lynx_core.database import LynxDatabase
from lynx_core.settings import LynxSettings, load_settings, save_settings
from lynx_core.text_to_speech import (
    CODE_BLOCK_OMITTED,
    PiperSynthesizer,
    TextToSpeechService,
    normalize_text_for_speech,
)
from lynx_gui import LynxMainWindow


class FakeSynthesizer:
    def __init__(self, *, error: str | None = None):
        self.error = error
        self.calls: list[str] = []
        self.paths: list[Path] = []
        self.shutdown_called = False
        self.started = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def availability_error(self) -> str | None:
        return self.error

    def initialize(self) -> None:
        if self.error:
            raise RuntimeError(self.error)

    def synthesize(self, text, output_path, *, volume, length_scale) -> None:
        self.calls.append(text)
        self.paths.append(output_path)
        self.started.set()
        self.release.wait(timeout=2)
        output_path.write_bytes(b"RIFF-fake-wave")

    def shutdown(self) -> None:
        self.shutdown_called = True


class FakePlayer:
    def __init__(self):
        self.played: list[Path] = []
        self.stop_calls = 0
        self.played_event = threading.Event()

    def availability_error(self) -> str | None:
        return None

    def play(self, audio_path, cancelled) -> None:
        if not cancelled():
            self.played.append(audio_path)
            self.played_event.set()

    def stop(self) -> None:
        self.stop_calls += 1


class TextNormalizationTests(unittest.TestCase):
    def test_markdown_and_fenced_code_are_normalized(self) -> None:
        visible = """### Result

The server runs on `127.0.0.1:8081`.

```python
print("hello")
```

See https://example.com/a/very/long/path.
"""
        speech = normalize_text_for_speech(visible)

        self.assertIn("Result", speech)
        self.assertIn(CODE_BLOCK_OMITTED, speech)
        self.assertNotIn("print", speech)
        self.assertNotIn("```", speech)
        self.assertNotIn("https://", speech)
        self.assertIn("port 8081", speech)
        self.assertEqual(visible.splitlines()[0], "### Result")

    def test_speech_length_is_bounded_without_changing_input(self) -> None:
        visible = "word " * 200
        speech = normalize_text_for_speech(visible, max_chars=100)
        self.assertLessEqual(len(speech), 100)
        self.assertEqual(visible, "word " * 200)

    def test_voice_settings_persist_locally(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            settings_path = Path(temporary_directory) / "settings.json"
            settings = LynxSettings(
                tts_enabled=True,
                tts_voice_model="voices/custom.onnx",
                tts_volume=0.75,
                tts_length_scale=1.2,
                tts_max_speech_chars=2500,
            )
            save_settings(settings, settings_path)
            restored = load_settings(settings_path)
        self.assertTrue(restored.tts_enabled)
        self.assertEqual(restored.tts_voice_model, "voices/custom.onnx")
        self.assertEqual(restored.tts_volume, 0.75)
        self.assertEqual(restored.tts_length_scale, 1.2)
        self.assertEqual(restored.tts_max_speech_chars, 2500)


class TextToSpeechServiceTests(unittest.TestCase):
    def test_missing_voice_model_is_reported_without_loading_piper(self) -> None:
        synthesizer = PiperSynthesizer("/missing/voice.onnx")
        self.assertIn("voice model not found", synthesizer.availability_error())

    def test_speak_runs_synthesis_and_playback_on_single_worker(self) -> None:
        synthesizer = FakeSynthesizer()
        player = FakePlayer()
        service = TextToSpeechService(
            "unused.onnx",
            synthesizer=synthesizer,
            audio_player=player,
        )
        try:
            self.assertTrue(service.speak("A normal assistant response"))
            self.assertTrue(player.played_event.wait(timeout=2))
            self.assertEqual(synthesizer.calls, ["A normal assistant response"])
            self.assertEqual(len(player.played), 1)
        finally:
            service.shutdown()
        self.assertTrue(synthesizer.shutdown_called)
        self.assertTrue(all(not path.exists() for path in synthesizer.paths))

    def test_new_response_cancels_previous_without_overlapping_playback(self) -> None:
        synthesizer = FakeSynthesizer()
        synthesizer.release.clear()
        player = FakePlayer()
        service = TextToSpeechService(
            "unused.onnx",
            synthesizer=synthesizer,
            audio_player=player,
        )
        try:
            service.speak("First response")
            self.assertTrue(synthesizer.started.wait(timeout=2))
            service.speak("Newest response")
            synthesizer.release.set()
            self.assertTrue(player.played_event.wait(timeout=2))
            self.assertEqual(synthesizer.calls, ["First response", "Newest response"])
            self.assertEqual(len(player.played), 1)
        finally:
            service.shutdown()

    def test_stop_cancels_pending_speech_and_shutdown_cleans_resources(self) -> None:
        synthesizer = FakeSynthesizer()
        player = FakePlayer()
        service = TextToSpeechService(
            "unused.onnx",
            synthesizer=synthesizer,
            audio_player=player,
        )
        service.stop()
        self.assertGreaterEqual(player.stop_calls, 1)
        service.shutdown()
        self.assertTrue(synthesizer.shutdown_called)


class FakeGuiTtsService:
    def __init__(self, *args, **kwargs):
        self.spoken: list[str] = []
        self.stop_calls = 0
        self.shutdown_called = False
        self.error: str | None = None
        self.raise_on_speak = False

    def availability_error(self) -> str | None:
        return self.error

    def speak(self, text: str) -> bool:
        if self.raise_on_speak:
            raise RuntimeError("playback failed")
        self.spoken.append(text)
        return True

    def stop(self) -> None:
        self.stop_calls += 1

    def shutdown(self) -> None:
        self.shutdown_called = True


class GuiVoiceRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication([])

    def make_window(self, *, voice_enabled: bool):
        temporary_directory = tempfile.TemporaryDirectory()
        database = LynxDatabase(Path(temporary_directory.name) / "tts-gui.db")
        conversation_id = database.start_conversation()
        database.save_message(conversation_id, "user", "Current question")
        settings = LynxSettings(tts_enabled=voice_enabled)
        fake_tts = FakeGuiTtsService()
        with (
            patch("lynx_gui.LynxDatabase", return_value=database),
            patch("lynx_gui.load_settings", return_value=settings),
            patch("lynx_gui.TextToSpeechService", return_value=fake_tts),
            patch.object(LynxMainWindow, "start_server_in_background"),
        ):
            window = LynxMainWindow()
        return temporary_directory, database, window, fake_tts

    def test_voice_off_does_not_speak_new_reply(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=False)
        try:
            window.on_answer_ready("Silent assistant response")
            self.assertEqual(tts.spoken, [])
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()

    def test_voice_on_speaks_only_new_normal_assistant_reply(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        try:
            window.append_user_message("Another user message")
            window.append_system_message("Internal tool message")
            window.on_answer_ready(
                "New assistant response",
                file_tool_title="Read file",
                generated_title="Generated Conversation Title",
            )
            self.assertEqual(tts.spoken, ["New assistant response"])
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()

    def test_loading_history_never_speaks_restored_assistant_messages(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        try:
            old_id = database.start_conversation("Old chat")
            database.save_message(old_id, "assistant", "Historical response")
            window.load_conversation(old_id)
            self.assertIn("Historical response", window.chat_screen.toPlainText())
            self.assertEqual(tts.spoken, [])
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()

    def test_tts_failure_preserves_visible_and_stored_assistant_text(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        try:
            tts.raise_on_speak = True
            original = "The original **assistant** response remains intact."
            window.on_answer_ready(original)
            self.assertIn(original, window.chat_screen.toPlainText())
            self.assertEqual(
                database.get_conversation_messages(window.active_conversation_id)[-1]["content"],
                original,
            )
            self.assertIn("Voice output unavailable", window.chat_screen.toPlainText())
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()

    def test_stop_voice_and_shutdown_call_service_cleanup(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        try:
            window.stop_voice()
            self.assertEqual(tts.stop_calls, 1)
            window.tts_service.shutdown()
            self.assertTrue(tts.shutdown_called)
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()


if __name__ == "__main__":
    unittest.main()
