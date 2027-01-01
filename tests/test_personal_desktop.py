"""End-to-end protection of synthetic personal replies across the desktop boundary."""

from __future__ import annotations

import threading
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from lynx_core.fact_extractor import extract_and_store_facts
from lynx_core.memory_text import fold
from lynx_core.model_http import check_cancelled
from lynx_core.model_response import ModelResponse
from lynx_core.turn_types import Verification
from tests import test_evidence_actions as desktop
from tests.desktop_cases import EN_EYES, EYES, INTRO, NAMES
from tests.test_personal_recall import BAD_FACT, GUESS


class PersonalDesktop(unittest.TestCase):
    setUp = desktop.EvidenceActions.setUp
    release = desktop.EvidenceActions.release
    wait = desktop.EvidenceActions.wait
    settled = desktop.EvidenceActions.settled
    one_window = desktop.EvidenceActions.one_window
    create = desktop.EvidenceActions.create
    enter = desktop.EvidenceActions.enter
    lock = desktop.EvidenceActions.lock
    open_shell = desktop.EvidenceActions.open_shell

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def open_profile(self, name: str):
        self.create(name, password=self.password, testing=True)
        view = self.enter(name, self.password)
        view.home.new.click()
        self.assertIsNone(view.collection_id)
        self.assertFalse(view.selected_file_paths)
        self.assertEqual(view.settings.memory_top_k, 4)
        self.assertEqual(view.mode_selector.currentData(), "auto")

        def model(messages, **kwargs):
            reply = GUESS if "?" in messages[-1]["content"] else "OK"
            if emit := kwargs.get("on_content_delta"):
                emit(reply[:15])
                emit(reply[15:])
            return ModelResponse("", reply)

        self.ask.side_effect = model
        self.extract.side_effect = extract_and_store_facts
        return view

    def send(self, view, text: str) -> str:
        speech = Mock()
        with (patch.object(view, "voice_enabled", True), patch.object(view, "tts_service", speech),
              patch.object(view, "on_content_update", wraps=view.on_content_update) as updates):
            view.input_box.setText(text)
            view.send_button.click()
            self.assertTrue(view._turn)
            self.wait(lambda: not view._turn)
        user, reply = view.db.get_conversation_messages(view.active_conversation_id)[-2:]
        self.assertEqual((user["role"], user["content"]), ("user", text))
        self.assertEqual(reply["role"], "assistant")
        answer = reply["content"]
        self.assertIn(answer, view.chat_screen.toPlainText())
        speech.speak.assert_called_once_with(answer)
        streamed = "".join(call.args[0] for call in updates.call_args_list)
        self.assertNotRegex(fold(streamed + answer), r"sari|yellow")
        if answer == "OK":
            self.assertEqual(streamed, answer)
        self.assertEqual(view._reports[reply["id"]].answer_verification, Verification.UNCHECKED)
        return fold(answer)

    def test_background_preemption_and_actual_reply_channels(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def block_then_guess(*args, **kwargs):
            started.set()
            while not release.wait(0.005):
                check_cancelled()
            return BAD_FACT

        view = self.open_profile("Example")
        with patch("lynx_core.fact_extractor._call_fact_model", side_effect=block_then_guess):
            try:
                self.send(view, INTRO)
                self.wait(started.is_set)
                original = view.active_conversation_id
                view.start_new_conversation()
                self.assertNotEqual(view.active_conversation_id, original)
                self.assertRegex(self.send(view, NAMES), "kedi.*atlas.*baba.*kemal")
                self.assertIn("bilmiyorum", self.send(view, EYES))
                self.assertFalse(view.db.list_facts())
            finally:
                release.set()
            self.wait(lambda: view.scheduler.idle)
            self.assertFalse(view.db.list_facts("yellow"))
            for mode in ("auto", "instant", "deep"):
                view.mode_selector.select_mode(mode)
                view.start_new_conversation()
                self.assertRegex(self.send(view, NAMES), "kedi.*atlas.*baba.*kemal")
                self.assertIn("bilmiyorum", self.send(view, EYES))
                self.assertIn("3", self.send(view, "Kedim kaç yaşında?"))
            self.send(view, "Atlas'ın gözleri yeşil.")
            self.wait(lambda: view.scheduler.idle)
            view.start_new_conversation()
            self.assertIn("green", self.send(view, EN_EYES))
            self.lock()

    def test_zero_cross_chat_and_another_encrypted_profile(self) -> None:
        with patch("lynx_core.fact_extractor._call_fact_model", return_value=BAD_FACT):
            view = self.open_profile("One")
            self.send(view, "My cat is named Rana. She has blue eyes.")
            self.wait(lambda: view.scheduler.idle)
            view.start_new_conversation()
            self.assertIn("blue", self.send(view, EN_EYES))
            self.assertIn("rana", self.send(view, "What is my cat's name?"))
            view.settings.memory_top_k = 0
            view.start_new_conversation()
            self.assertIn("bilmiyorum", self.send(view, EYES))
            self.assertNotIn("rana", self.send(view, "Kedimin adı ne?"))
            self.send(view, "My cat has green eyes.")
            self.assertIn("green", self.send(view, EN_EYES))
            self.lock()
            other = self.open_profile("Two")
            self.assertIn("bilmiyorum", self.send(other, EYES))
            self.assertNotIn("rana", self.send(other, "Kedimin adı ne?"))
            self.send(other, "Kedimin adı Ilgın. Gözleri kahverengi.")
            self.wait(lambda: other.scheduler.idle)
            other.start_new_conversation()
            self.assertIn("brown", self.send(other, EN_EYES))
            self.lock()

    def test_declaration_confirmations_do_not_reassign_relatives_or_negate_preferences(self) -> None:
        view = self.open_profile("Confirmation")
        self.ask.side_effect = None
        self.ask.return_value = ModelResponse("", "Your cat's father is Turan. You don't like orange.")
        with patch("lynx_core.fact_extractor._call_fact_model", return_value=BAD_FACT):
            response = self.send(view, "Kedimin ismi Zümrüt. Altı yaşında. Babamın adı Turan.")
            self.assertRegex(response, r"kedinin adi zumrut.*kedin 6 yasinda.*babanin adi turan")
            self.assertNotIn("babasi", response)
            self.assertIn("en sevdigin renk turuncu", self.send(view, "Favori rengim turuncu."))
            corrected = self.send(view, "Correction, my cat has blue eyes.")
            self.assertRegex(corrected, r"your cat's eye color is blue")
            self.assertNotIn("son", corrected)
            self.assertFalse(self.ask.called)
            self.wait(lambda: view.scheduler.idle)
            view.start_new_conversation()
            self.assertIn("mavi", self.send(view, EYES))
            self.assertIn("orange", self.send(view, "What is my favorite color?"))
            self.lock()

    def test_mixed_statements_and_other_requests_still_stream(self) -> None:
        view = self.open_profile("Streaming")
        with patch("lynx_core.fact_extractor._call_fact_model", return_value="NO_FACTS"):
            self.assertEqual("ok", self.send(view, "My cat is named Foam. Tell me a short story."))
            self.assertEqual("ok", self.send(view, "Make a list of three games."))
            self.wait(lambda: view.scheduler.idle)
            self.assertIn("foam", self.send(view, "What is my cat's name?"))
            self.lock()

    def test_aliased_correction_is_current_even_in_its_acknowledgement(self) -> None:
        view = self.open_profile("SameTurn")
        with patch("lynx_core.fact_extractor._call_fact_model", return_value="NO_FACTS"):
            self.send(view, "My cat is named Rust.")
            self.wait(lambda: view.scheduler.idle)
            view.start_new_conversation()
            message = "Rust has green eyes. Correction, my cat has blue eyes."
            answer = self.send(view, message)
            self.assertIn("blue", answer)
            self.assertNotIn("green", answer)
            self.wait(lambda: view.scheduler.idle)
            self.assertFalse(any("green" in row["fact"] for row in view.db.list_active_facts()))
            answer = self.send(view, "Rust has blue eyes. My dog has green eyes.")
            self.assertIn("rust's eye color is blue", answer)
            self.assertIn("your dog's eye color is green", answer)
            self.wait(lambda: view.scheduler.idle)
            self.lock()
