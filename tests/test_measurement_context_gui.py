"""Check protected profile history, speech routing and the visible verification report."""

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from tests import test_profile_gui as desktop
from tests import test_measurement_context as notes
from lynx_core.source_dialog import DetailsDialog, SourceAction, SourceJob
from lynx_core.turn import TurnServices
from lynx_core.turn_types import Tool, Verification


class MeasurementContextDesktop(unittest.TestCase):
    setUp = desktop.ProfileDesktop.setUp
    release = desktop.ProfileDesktop.release
    wait = desktop.ProfileDesktop.wait
    settled = desktop.ProfileDesktop.settled
    one_window = desktop.ProfileDesktop.one_window
    create = desktop.ProfileDesktop.create
    enter = desktop.ProfileDesktop.enter
    lock = desktop.ProfileDesktop.lock

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = desktop.QApplication.instance() or desktop.QApplication([])

    def open_shell(self) -> None:
        # Drain old views after the fixture installs its callback error guard.
        desktop.QCoreApplication.sendPostedEvents(None, desktop.QEvent.Type.DeferredDelete)
        desktop.ProfileDesktop.open_shell(self)

    def check_reply(
        self, question: str, rows: tuple[str, ...], *, filename: str = "diary.md",
        value: str = "", inputs: tuple[str, ...] = (),
    ) -> None:
        self.create(password=self.password)
        view = self.enter(password=self.password)
        view.show_chat()
        source = self.home / filename
        source.write_text("\n".join(rows), encoding="utf-8")
        view.sources_dialog.submit(SourceJob(SourceAction.ADD, name="Diary", path=source))
        self.wait(lambda: not view._threads, timeout=30)
        self.assertTrue(view.collection_id)
        view.input_box.setText(question)
        reject = Mock(side_effect=AssertionError("Unexpected inference or lookup"))
        with (patch("lynx_gui.TurnServices", side_effect=lambda **kw: TurnServices(
                planner=reject, wiki_lookup=reject, template=reject, **kw)),
              patch.object(view, "voice_enabled", True),
              patch.object(view, "tts_service") as speech):
            view.send_message()
            self.wait(lambda: not view._threads, timeout=30)
        reject.assert_not_called()
        self.ask.assert_not_called()
        prompt, reply = view.db.get_conversation_messages(view.active_conversation_id)
        self.assertEqual((prompt["role"], prompt["content"]), ("user", question))
        self.assertEqual(reply["role"], "assistant")
        self.assertFalse(reply["recall_allowed"])
        body = reply["content"]
        self.assertTrue(body.strip())
        speech.speak.assert_called_once_with(body)
        report = view._reports[reply["id"]]
        self.assertTrue(report.citations)
        for citation in report.citations:
            self.assertEqual((citation.turn_id, citation.filename), (report.turn_id, filename))
            self.assertIs(report.lookup(citation.handle), citation)
        view.chat.actions.click()
        panel = view.pages.current
        self.assertIsInstance(panel, DetailsDialog)
        details = panel.findChild(desktop.QPlainTextEdit).toPlainText()
        self.assertIn("Read · Source revision  ·  Verified", details)
        if value:
            self.assertFalse(report.clarification, body)
            self.assertEqual(report.answer_verification, Verification.VERIFIED)
            self.assertEqual(report.successful_tools, {Tool.SEARCH, Tool.READ, Tool.CALCULATOR, Tool.VERIFY})
            _, _, calculation, check = report.results
            self.assertEqual(calculation.inputs, inputs)
            self.assertEqual(calculation.operations, ("sum",))
            self.assertTrue(check.covers_question)
            self.assertEqual(check.verification, Verification.VERIFIED)
            self.assertIn("= " + value, body)
            self.assertIn("= " + value, details)
            self.assertIn("Answer  ·  Verified", details)
            self.assertIn("Verify  ·  Verified", details)
            self.assertIn("Selected records\n" + "\n".join(inputs), details)
            for excluded in set(rows) - set(inputs):
                self.assertNotIn(excluded, details)
        else:
            self.assertTrue(report.clarification, body)
            self.assertEqual(report.answer_verification, Verification.UNCHECKED)
            self.assertEqual(report.successful_tools, {Tool.SEARCH, Tool.READ})
            self.assertFalse(any(step.inputs or step.operations for step in report.results))
            self.assertIn("?", body)
            self.assertNotRegex(body, r"\d|=")
            self.assertIn("Answer  ·  Unchecked", details)
            for invalid in ("Answer  ·  Verified", "Selected records", "Calculator  ·  Evaluated",
                            "Verify  ·  Verified", "="):
                self.assertNotIn(invalid, details)
        self.one_window()
        self.lock()

    def test_044_clear_retraction_in_plain_text_leaves_only_its_confirmed_neighbor(self) -> None:
        self.check_reply(notes.WALK, (*notes.PAIR, "  - **Status:** cancelled"), filename="diary.txt",
                         value="4 km", inputs=notes.PAIR[:1])

    def test_044_turkish_past_tense_does_not_assign_someone_elses_walk_to_me(self) -> None:
        self.check_reply(notes.TR_WALK, ("Salı 10 km yürüdü.",))

    def test_044_exact_personal_walks_reach_history_speech_and_actions(self) -> None:
        rows = ("Pazartesi 4 km yürüdüm.", "Salı 10 km yürüdüm.")
        self.check_reply(notes.TR_WALK, rows, value="14 km", inputs=rows)

    def test_044_weight_ceiling_leaves_only_the_source_read_verified(self) -> None:
        self.check_reply(notes.WEIGHT, ("Monday weight: 2 kg", "Tuesday maximum weight: 3 kg"))

    def test_044_plain_notes_heading_cannot_end_an_estimated_section(self) -> None:
        self.check_reply(notes.WALK, (notes.MONDAY, "# Rough estimates", "Notes:", notes.TUESDAY))

    def test_044_route_length_does_not_publish_a_partial_distance(self) -> None:
        self.check_reply(notes.WALK, (notes.MONDAY, notes.ROUTE))
