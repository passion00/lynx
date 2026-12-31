"""Protected single-window turns through the real reply, speech and Actions routes."""

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from tests import test_measurement_context as diary
from tests import test_profile_gui as desktop
from lynx_core import evidence_audit, tool_execution
from lynx_core.calculation import MathResult
from lynx_core.document_store import DocumentStore
from lynx_core.source_dialog import DetailsDialog, SourceAction, SourceJob
from lynx_core.turn import TurnServices
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, TurnReport, Verification


class EvidenceActions(unittest.TestCase):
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
        desktop.QCoreApplication.sendPostedEvents(None, desktop.QEvent.Type.DeferredDelete)
        desktop.ProfileDesktop.open_shell(self)

    def turn(self, question: str, rows: tuple[str, ...], *, fts: bool) -> tuple[str, TurnReport, str]:
        self.create(password=self.password)
        view = self.enter(password=self.password)
        view.show_chat()
        note = self.home / "diary.txt"
        note.write_text("\n".join(rows), encoding="utf-8")
        with patch("lynx_core.document_store.index_text", return_value="old vocabulary"):
            view.sources_dialog.submit(SourceJob(SourceAction.ADD, name="Diary", path=note))
            self.wait(lambda: not view._threads, timeout=30)
        self.assertTrue(view.collection_id)
        reject = Mock(side_effect=AssertionError("Unexpected inference or lookup"))
        engines = []

        def store(**kwargs) -> DocumentStore:
            current = DocumentStore(use_fts=fts, **kwargs)
            engines.append(current.fts_enabled)
            return current

        def services(**kwargs) -> TurnServices:
            return TurnServices(store=store, planner=reject, wiki_lookup=reject, template=reject, **kwargs)

        view.input_box.setText(question)
        with (patch("lynx_gui.TurnServices", side_effect=services),
              patch("socket.socket.connect", side_effect=AssertionError("Network")) as network,
              patch.object(view, "voice_enabled", True), patch.object(view, "tts_service") as speech):
            view.send_message()
            self.wait(lambda: not view._threads, timeout=30)
        network.assert_not_called()
        self.ask.assert_not_called()
        reject.assert_not_called()
        self.assertEqual(engines, [fts])
        prompt, reply = view.db.get_conversation_messages(view.active_conversation_id)
        self.assertEqual((prompt["role"], prompt["content"]), ("user", question))
        self.assertEqual(reply["role"], "assistant")
        self.assertFalse(reply["recall_allowed"])
        body = reply["content"]
        speech.speak.assert_called_once_with(body)
        report = view._reports[reply["id"]]
        citation, = report.citations
        self.assertEqual((citation.turn_id, citation.filename), (report.turn_id, note.name))
        self.assertIs(report.lookup(citation.handle), citation)
        view.chat.actions.click()
        panel = view.pages.current
        self.assertIsInstance(panel, DetailsDialog)
        details = panel.findChild(desktop.QPlainTextEdit).toPlainText()
        self.assertIn("Read · Source revision  ·  Verified", details)
        self.assertIn(f"Answer  ·  {report.answer_verification.title()}", details)
        self.assertIn(f"Evidence  ·  {report.evidence_verification.title()}", details)
        self.assertIn(f"Arithmetic  ·  {report.arithmetic_verification.title()}", details)
        self.one_window()
        self.lock()
        return body, report, details

    def assert_question_only(self, body: str, report: TurnReport, details: str) -> None:
        self.assertTrue(report.clarification)
        self.assertIn("?", body)
        self.assertNotRegex(body, r"\d|=")
        self.assertEqual(report.answer_verification, Verification.UNCHECKED)
        self.assertEqual(report.successful_tools, {Tool.SEARCH, Tool.READ})
        self.assertFalse(any(step.inputs or step.operations for step in report.results))
        for hidden in ("=", "Selected records", "Verify  ·  Verified", "Answer  ·  Verified",
                       "Calculator  ·  Evaluated", "14 km", "10 km", "4 km"):
            self.assertNotIn(hidden, details)

    def test_050_protected_actions_show_only_surviving_exact_inputs(self) -> None:
        rows = (*diary.PAIR, "- Cancelled at 8:00 (hail).")
        body, report, details = self.turn(diary.WALK, rows, fts=True)
        self.assertIn("= 4 km", body)
        self.assertNotIn("14 km", body)
        self.assertEqual(report.answer_verification, Verification.VERIFIED)
        self.assertEqual(report.results[2].inputs, rows[:1])
        self.assertEqual(report.results[2].operations, ("sum",))
        for label in ("Evidence", "Arithmetic", "Answer", "Verify"):
            self.assertIn(f"{label}  ·  Verified", details)
        self.assertIn("Selected records\n" + diary.MONDAY, details)
        for excluded in rows[1:]:
            self.assertNotIn(excluded, details)

    def test_050_protected_turkish_actions_distinguish_an_unrelated_cancellation(self) -> None:
        rows = ("Pazartesi 4 km yürüdüm.", "Salı 10 km yürüdüm.", "Salı toplantısı saat 8'de iptal edildi.")
        body, report, details = self.turn(diary.TR_WALK, rows, fts=False)
        self.assertEqual(report.results[2].inputs, rows[:2])
        self.assertIn("= 14 km", body)
        self.assertIn("Evidence  ·  Verified", details)
        self.assertIn("Arithmetic  ·  Verified", details)
        self.assertNotIn(rows[-1], details)

    def test_050_protected_uncertain_reply_never_saves_or_speaks_a_subtotal(self) -> None:
        rows = ("Pazartesi 4 km yürüdüm.", "Salı 10 km yürüdüm.", "- Saat 8'de iptal edildi?")
        result = self.turn(diary.TR_WALK, rows, fts=True)
        self.assert_question_only(*result)
        self.assertIn("Evidence  ·  Inconclusive", result[2])
        self.assertIn("Arithmetic  ·  Unchecked", result[2])

    def test_050_final_audit_veto_revokes_provisional_gui_history_and_speech(self) -> None:
        review = evidence_audit.audit_records
        passes = 0

        def veto(*args, **kwargs):
            nonlocal passes
            passes += 1
            if passes == 2:
                raise TurnFailure(FailureKind.AMBIGUOUS, "Which measurements are current?")
            return review(*args, **kwargs)

        with patch.object(evidence_audit, "audit_records", side_effect=veto):
            result = self.turn(diary.WALK, diary.PAIR, fts=False)
        self.assertEqual(passes, 2)
        self.assert_question_only(*result)
        self.assertEqual(result[0], "Which measurements are current?")
        self.assertIn("Evidence  ·  Inconclusive", result[2])
        self.assertIn("Arithmetic  ·  Unchecked", result[2])

    def test_050_wrong_worker_answer_is_contradicted_and_never_published(self) -> None:
        forged = MathResult("14", "4 + 10 = 14 km", Verification.VERIFIED, "Agrees.", "14")
        with patch.object(tool_execution, "calculate", return_value=forged):
            result = self.turn(diary.WALK, (*diary.PAIR, "- Cancelled (rain)."), fts=True)
        self.assert_question_only(*result)
        self.assertIn("Evidence  ·  Verified", result[2])
        self.assertIn("Arithmetic  ·  Contradicted", result[2])

    def test_050_checked_equation_cannot_carry_a_second_answer_in_worker_prose(self) -> None:
        rows = (*diary.PAIR, "- Cancelled (snow).")
        result = MathResult("4", "4 = 4 km", Verification.VERIFIED, "Including Tuesday gives 14 km.", "4")
        with patch.object(tool_execution, "calculate", return_value=result) as worker:
            body, report, details = self.turn(diary.WALK, rows, fts=False)
        worker.assert_called_once()
        self.assertEqual(report.answer_verification, Verification.VERIFIED)
        self.assertEqual(report.results[2].inputs, rows[:1])
        for text in (body, details):
            self.assertIn("4 = 4 km", text)
            self.assertNotIn("14 km", text)
            self.assertNotIn("Tuesday", text)

    def test_050_observation_average_is_arithmetic_only_in_the_panel_and_history(self) -> None:
        rows = ("Average distance: 6 km", "Average distance: 10 km")
        body, report, details = self.turn("In my notes, find average distance per day.", rows, fts=False)
        self.assertIn("= 8 km", body)
        self.assertIn("per observation", body)
        self.assertEqual(report.answer_verification, Verification.INCONCLUSIVE)
        self.assertEqual(report.results[2].inputs, rows)
        self.assertFalse(report.results[-1].covers_question)
        self.assertIn("Answer  ·  Inconclusive", details)
        self.assertIn("Evidence  ·  Inconclusive", details)
        self.assertIn("Arithmetic  ·  Verified", details)
        self.assertIn("Arithmetic only  ·  Verified", details)
        self.assertNotIn("Answer  ·  Verified", details)
