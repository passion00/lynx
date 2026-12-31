from __future__ import annotations

import os
from pathlib import Path
from time import monotonic, sleep
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from lynx_core.database import LynxDatabase
from lynx_core.model_http import CHAT_ROUTE, ModelError
from lynx_core.model_response import ModelResponse
from lynx_core.settings import LynxSettings, load_settings, save_settings
from lynx_core.text_to_speech import (
    CODE_BLOCK_OMITTED,
    PiperSynthesizer,
    TextToSpeechService,
    find_installed_voice_models,
    normalize_text_for_speech,
)
from lynx_gui import SessionView, ModelSettingsDialog
from tests.local_http import server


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
    def test_default_voice_is_northern_english_male(self) -> None:
        self.assertTrue(
            LynxSettings().tts_voice_model.endswith(
                "en_GB-northern_english_male-medium.onnx"
            )
        )

    def test_installed_voice_discovery_requires_model_and_config(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            voice_directory = Path(temporary_directory)
            complete_model = voice_directory / "en_US-john-medium.onnx"
            complete_model.touch()
            Path(str(complete_model) + ".json").touch()
            (voice_directory / "incomplete.onnx").touch()

            models = find_installed_voice_models(
                "~/custom/male.onnx",
                voice_directory=voice_directory,
            )

        self.assertEqual(models[0], "~/custom/male.onnx")
        self.assertIn(str(complete_model), models)
        self.assertFalse(any("incomplete" in model for model in models))

    def test_voice_discovery_preserves_spelling_and_deduplicates_under_home(self) -> None:
        with tempfile.TemporaryDirectory() as home, patch.dict("os.environ", HOME=home):
            directory = Path(home) / "voices"
            directory.mkdir()
            for name in ("one.onnx", "two.onnx"):
                (directory / name).touch()
                (directory / (name + ".json")).touch()
            self.assertEqual(
                find_installed_voice_models("~/voices/one.onnx", voice_directory=directory),
                ["~/voices/one.onnx", str(directory / "two.onnx")],
            )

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
    def test_shutdown_interrupts_piper_between_sentences_and_releases_after_cleanup(self) -> None:
        voice = Mock()
        chunk = Mock(
            sample_rate=22050, sample_width=2, sample_channels=1, audio_int16_bytes=b"\x01\x00"
        )
        first = threading.Event()
        release = threading.Event()
        stopping = threading.Event()
        sentences = []

        def chunks(text, **kwargs):
            sentences.append(1)
            first.set()
            release.wait(2)
            yield chunk
            sentences.append(2)
            yield chunk

        voice.synthesize.side_effect = chunks
        synth = PiperSynthesizer("synthetic.onnx")
        synth._voice = voice
        # Stub both outputs of initialize so cancellation uses no native runtime.
        synth._synthesis_config = Mock()
        player = FakePlayer()
        player.stop = stopping.set
        service = TextToSpeechService(
            "synthetic.onnx", synthesizer=synth, audio_player=player
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(synth, "initialize"),
            patch("tempfile.tempdir", directory),
        ):
            self.assertTrue(service.speak("First sentence. Second sentence."))
            self.assertTrue(first.wait(2))
            stopping.clear()
            closing = threading.Thread(target=service.shutdown)
            closing.start()
            try:
                self.assertTrue(stopping.wait(1))
                self.assertIs(synth._voice, voice)
                self.assertFalse(service.speak("Cannot start during shutdown."))
                service.stop()
            finally:
                release.set()
                closing.join(3)
            self.assertFalse(closing.is_alive())
            self.assertIsNone(synth._voice)
            self.assertIsNone(synth._synthesis_config)
            self.assertEqual(sentences, [1])
            self.assertEqual(player.played, [])
            self.assertFalse(list(Path(directory).glob("lynx-tts-*.wav")))
        service.shutdown()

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

    def test_piper_receives_unicode_normalized_speech_text(self) -> None:
        synthesizer = FakeSynthesizer()
        player = FakePlayer()
        service = TextToSpeechService(
            "unused.onnx",
            synthesizer=synthesizer,
            audio_player=player,
        )
        try:
            service.speak("Nova’s Lynx—don’t break")
            self.assertTrue(player.played_event.wait(timeout=2))
            self.assertEqual(synthesizer.calls, ["Nova's Lynx-don't break"])
        finally:
            service.shutdown()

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
            patch("lynx_core.appearance.DATA_DIR", database.db_path.parent),
            patch("lynx_gui.LynxDatabase", return_value=database),
            patch("lynx_gui.load_settings", return_value=settings),
            patch("lynx_gui.TextToSpeechService", return_value=fake_tts),
            patch.object(SessionView, "start_server_in_background"),
        ):
            window = SessionView()
        return temporary_directory, database, window, fake_tts

    def test_settings_dialog_selects_an_installed_voice(self) -> None:
        settings = LynxSettings(tts_voice_model="~/voices/current.onnx")
        choices = [
            "~/voices/current.onnx",
            "~/voices/en_US-john-medium.onnx",
        ]
        with patch("lynx_gui.find_installed_voice_models", return_value=choices):
            dialog = ModelSettingsDialog(settings)
        dialog.tts_voice_model_input.setCurrentText(choices[1])
        updated = dialog.get_settings()
        self.assertEqual(updated.tts_voice_model, choices[1])
        dialog.deleteLater()

    def test_changing_voice_stops_and_replaces_tts_service(self) -> None:
        temporary, database, window, first_tts = self.make_window(
            voice_enabled=True
        )
        replacement = FakeGuiTtsService()
        new_settings = LynxSettings(
            tts_enabled=True,
            tts_voice_model="~/voices/en_US-john-medium.onnx",
        )
        try:
            with patch("lynx_gui.TextToSpeechService", return_value=replacement) as factory:
                window.configure_tts(new_settings)
            self.assertTrue(first_tts.shutdown_called)
            self.assertIs(window.tts_service, replacement)
            self.assertEqual(factory.call_args.args[0], new_settings.tts_voice_model)
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()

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

    def test_reasoning_is_ephemeral_and_never_persisted_or_spoken(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        try:
            reasoning = "Private model-generated reasoning"
            final_answer = "Only this final answer is persistent and spoken"
            window.on_reasoning_update(reasoning)
            self.assertEqual(window.thinking_panel.toPlainText(), reasoning)

            window.on_answer_ready(
                final_answer,
                generated_title="A Clean Conversation Title",
            )

            self.assertEqual(window.thinking_panel.toPlainText(), "")
            self.assertNotIn(reasoning, window.chat_screen.toPlainText())
            self.assertEqual(tts.spoken, [final_answer])
            stored = database.get_conversation_messages(
                window.active_conversation_id
            )
            self.assertEqual(stored[-1]["content"], final_answer)
            self.assertFalse(any(reasoning in message["content"] for message in stored))
            self.assertFalse(
                any(
                    reasoning in message["content"]
                    for message in window.memory.get_messages()
                )
            )
            self.assertFalse(
                any(
                    reasoning in message["content"]
                    for message in window.session_messages_for_summary
                )
            )
            self.assertNotIn(
                reasoning,
                database.get_conversation(window.active_conversation_id)["title"],
            )
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()

    def test_loading_history_never_speaks_restored_assistant_messages(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        try:
            old_id = database.start_conversation("Old chat")
            database.save_message(old_id, "assistant", "Historical response")
            window.thinking_panel.setPlainText("Previous ephemeral reasoning")
            window.load_conversation(old_id)
            self.assertIn("Historical response", window.chat_screen.toPlainText())
            self.assertEqual(window.thinking_panel.toPlainText(), "")
            self.assertEqual(tts.spoken, [])
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()

    def test_composer_and_header_actions(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        try:
            window.show()
            window.home.resume.click()
            for control in (window.input_box, window.browse_button, window.send_button,
                            window.stop_voice_button, window.voice_toggle_button):
                self.assertTrue(control.isVisible())
                self.assertTrue(control.accessibleName())
            window.stop_voice_button.click()
            self.assertEqual(tts.stop_calls, 1)
            self.assertFalse(window.shutting_down)
            window.chat.menu.click()
            self.assertTrue(window.exit_button.isVisible())
            self.assertEqual(window.exit_button.text(), "Exit")
        finally:
            window.hide()
            window.deleteLater()
            database.close()
            temporary.cleanup()

    def test_sending_new_request_clears_thinking_panel(self) -> None:
        temporary, database, window, _ = self.make_window(voice_enabled=False)
        release = threading.Event()
        deferred = []

        def background(handler, payload):
            if handler.path == CHAT_ROUTE:
                deferred.append(handler.path)
                handler.respond({"choices": [{"message": {"content": "NO_FACTS"}}]})
            else:
                handler.respond({}, 404)

        def generate(*args, **kwargs):
            kwargs["on_reasoning_delta"]("New reasoning")
            release.wait(3)
            return ModelResponse("New reasoning", "Completed")

        def wait_for(predicate):
            until = monotonic() + 5
            while not predicate() and monotonic() < until:
                self.application.processEvents()
                sleep(0.002)
            self.assertTrue(predicate())

        try:
            # Saving a completed turn wakes the real extraction and title
            # scheduler. Its own thread reads settings outside the foreground
            # patches and must use this test's loopback service as well.
            self.enterContext(patch("lynx_core.settings.SETTINGS_PATH", Path(temporary.name) / "settings.json"))
            window.settings.port = self.enterContext(server(background))
            save_settings(window.settings)
            window.thinking_panel.setPlainText("Old reasoning")
            window.input_box.setText("A new typed request")
            with (
                patch("lynx_gui.ask_model", side_effect=generate),
                patch("lynx_core.context_budget.request_json", side_effect=ModelError()),
                patch("lynx_core.reasoning.request_json", side_effect=ModelError()),
            ):
                window.send_message()
                self.assertEqual(window.thinking_panel.toPlainText(), "")
                wait_for(lambda: window.thinking_panel.toPlainText() == "New reasoning")
                release.set()
                wait_for(lambda: not window._threads and window.scheduler.idle)
                self.assertIn(CHAT_ROUTE, deferred)
                self.assertFalse(database.connection.execute(
                    "SELECT 1 FROM messages WHERE needs_facts OR needs_title"
                ).fetchone())
        finally:
            release.set()
            wait_for(lambda: not window._threads)
            window.scheduler.shutdown()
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

    def test_gui_normalizes_new_answer_before_display_storage_and_tts(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        try:
            window.on_answer_ready("Nova’s Lynx ð\x9f\x98\x8a")
            expected = "Nova's Lynx 😊"
            self.assertIn(expected, window.chat_screen.toPlainText())
            self.assertEqual(tts.spoken, [expected])
            stored = database.get_conversation_messages(
                window.active_conversation_id
            )[-1]["content"]
            self.assertEqual(stored, expected)
        finally:
            window.deleteLater()
            database.close()
            temporary.cleanup()

    def test_historical_mojibake_is_normalized_only_for_display(self) -> None:
        temporary, database, window, tts = self.make_window(voice_enabled=True)
        malformed = "Lynxâ\x80\x99s historical response"
        try:
            old_id = database.start_conversation("Unicode history")
            database.save_message(old_id, "assistant", malformed)
            window.load_conversation(old_id)
            self.assertIn("Lynx's historical response", window.chat_screen.toPlainText())
            stored = database.get_conversation_messages(old_id)[0]["content"]
            self.assertEqual(stored, malformed)
            self.assertEqual(tts.spoken, [])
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
