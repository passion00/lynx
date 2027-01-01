"""One fresh protected desktop per review example, including history and mock speech."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from lynx_core import evidence_audit, tool_execution
from lynx_core.turn_types import FailureKind, TurnFailure, Verification
from tests import test_diary_changes as cases
from tests import test_evidence_actions as actions
from tests import test_measurement_context as diary


class DiaryActions(unittest.TestCase):
    # Reuse the single-window fixture, including the callback, history,
    # citation, network, inference and speech argument assertions.
    setUp = actions.EvidenceActions.setUp
    release = actions.EvidenceActions.release
    wait = actions.EvidenceActions.wait
    settled = actions.EvidenceActions.settled
    one_window = actions.EvidenceActions.one_window
    create = actions.EvidenceActions.create
    enter = actions.EvidenceActions.enter
    lock = actions.EvidenceActions.lock
    open_shell = actions.EvidenceActions.open_shell
    turn = actions.EvidenceActions.turn
    assert_question_only = actions.EvidenceActions.assert_question_only

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = actions.desktop.QApplication.instance() or actions.desktop.QApplication([])

    def check_walk(self, change: str, *, fts: bool, turkish: bool = False, both: bool = False) -> None:
        question, rows = (diary.TR_WALK, cases.TR) if turkish else (diary.WALK, cases.EN)
        body, report, details = self.turn(question, (*rows, change), fts=fts)
        selected = rows if both else rows[:1]
        expression = "7 + 11 = 18 km" if both else "7 = 7 km"
        self.assertFalse(report.clarification)
        self.assertEqual(report.results[2].inputs, selected)
        self.assertEqual(report.results[2].operations, ("sum",))
        self.assertEqual(report.evidence_verification, Verification.VERIFIED)
        self.assertEqual(report.arithmetic_verification, Verification.VERIFIED)
        self.assertEqual(report.answer_verification, Verification.VERIFIED)
        self.assertIn("Selected records\n" + "\n".join(selected), details)
        for text in (body, details):
            self.assertIn(expression, text)
            self.assertNotIn(change, text)
            if not both:
                self.assertNotIn("18 km", text)
                self.assertNotIn("11 km", text)

    def check_question(self, question: str, rows: tuple[str, ...], *, fts: bool) -> None:
        body, report, details = self.turn(question, rows, fts=fts)
        self.assert_question_only(body, report, details)
        self.assertEqual(body.count("?"), 1)
        self.assertEqual(report.evidence_verification, Verification.INCONCLUSIVE)
        self.assertEqual(report.arithmetic_verification, Verification.UNCHECKED)
        for text in (body, details):
            for value in ("7 km", "11 km", "18 km"):
                self.assertNotIn(value, text)

    def test_051_cancelled_after_missing_bus(self) -> None:
        self.check_walk("- Cancelled after I missed the bus.", fts=True)

    def test_051_cancelled_status_after_missing_bus(self) -> None:
        self.check_walk("- Status: cancelled after I missed the bus.", fts=False)

    def test_051_turkish_reason_before_cancellation(self) -> None:
        self.check_walk("- Otobüsü kaçırdığım için iptal ettim.", fts=True, turkish=True)

    def test_051_turkish_denial_of_this_walk(self) -> None:
        self.check_walk("- Bu yürüyüşü yapmadım.", fts=False, turkish=True)

    def test_051_unmarked_duplicate_has_no_verified_subtotal(self) -> None:
        with patch.object(tool_execution, "calculate", side_effect=AssertionError) as worker:
            self.check_question(diary.WALK, (*cases.EN, "- Duplicate entry."), fts=False)
            worker.assert_not_called()

    def test_051_turkish_duplicate_has_no_verified_subtotal(self) -> None:
        with patch.object(tool_execution, "calculate", side_effect=AssertionError) as worker:
            self.check_question(diary.TR_WALK, (*cases.TR, "- Mükerrer kayıt."), fts=True)
            worker.assert_not_called()

    def test_051_uncertain_walk_never_reaches_calculation_history_or_speech_as_a_total(self) -> None:
        with patch.object(tool_execution, "calculate", side_effect=AssertionError) as worker:
            self.check_question(diary.WALK, (*cases.EN, "Not sure."), fts=False)
            worker.assert_not_called()

    def test_051_parenthetical_weather_control(self) -> None:
        self.check_walk("- Cancelled (rain).", fts=False)

    def test_051_clock_control(self) -> None:
        self.check_walk("- Cancelled at 8:00.", fts=True)

    def test_051_turkish_clock_control(self) -> None:
        self.check_walk("- Saat 8'de iptal edildi.", fts=False, turkish=True)

    def test_051_explicit_because_control(self) -> None:
        self.check_walk("- Cancelled because I missed the bus.", fts=True)

    def test_051_unrelated_cancelled_bus_preserves_both_operands(self) -> None:
        self.check_walk("- The bus was cancelled.", fts=False, both=True)

    def test_051_late_audit_veto_discards_even_the_corrected_answer(self) -> None:
        audit = evidence_audit.audit_records
        proposals = []

        def veto(question, raw, proposal, **kwargs):
            verdict = audit(question, raw, proposal, **kwargs)
            proposals.append((proposal.inputs, proposal.request.expression))
            if len(proposals) == 2:
                raise TurnFailure(FailureKind.AMBIGUOUS, "Which records are current?")
            return verdict

        with patch.object(evidence_audit, "audit_records", side_effect=veto):
            self.check_question(diary.WALK, (*cases.EN, "Cancelled after the meeting ran late."), fts=True)
        self.assertEqual(proposals, [(cases.EN[:1], "7")] * 2)
