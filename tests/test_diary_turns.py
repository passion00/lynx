"""Indexed ForegroundTurn regressions with isolated profiles and fault injection."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from lynx_core import evidence_audit, tool_execution
from lynx_core.calculation import calculate
from lynx_core.document_parser import PASSAGE_CHARS
from lynx_core.document_store import DocumentStore
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, TurnOutput, Verification
from tests import test_diary_changes as cases
from tests import test_measurement_context as diary
from tests import test_record_calculations as indexed
from tests import test_verified_records as assertions


class DiaryTurns(unittest.TestCase):
    def setUp(self) -> None:
        self.probe = indexed.RecordCalculations()
        network = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network")))
        self.addCleanup(network.assert_not_called)

    def supported(self, result: TurnOutput, value: str, inputs: tuple[str, ...],
                  names: tuple[str, ...] = ("route.md",), steps: tuple[str, ...] = ("sum",)) -> None:
        assertions.VerifiedRecords.assert_verified(self, result, value, inputs, steps, names)
        self.assertTrue(result.report.indexed_records)
        self.assertEqual(result.report.evidence_verification, Verification.VERIFIED)
        self.assertEqual(result.report.arithmetic_verification, Verification.VERIFIED)

    def question(self, result: TurnOutput, *names: str) -> None:
        assertions.VerifiedRecords.assert_unresolved(self, result, *names)
        self.assertEqual(result.answer.count("?"), 1)
        self.assertEqual(result.report.evidence_verification, Verification.INCONCLUSIVE)
        self.assertEqual(result.report.arithmetic_verification, Verification.UNCHECKED)
        self.assertEqual(result.report.answer_verification, Verification.UNCHECKED)

    def test_051_review_on_both_search_engines_and_storage_modes_with_older_terms(self) -> None:
        modes = set()
        with patch("lynx_core.document_store.index_text", return_value="legacy vocabulary"):
            for fts, session in self.probe.storage_modes():
                modes.add((fts, session is not None))
                for question, rows, change, supported in (
                    (diary.WALK, cases.EN, "- Cancelled after I missed the bus.", True),
                    (diary.WALK, cases.EN, "- Status: cancelled after I missed the bus.", True),
                    (diary.TR_WALK, cases.TR, "- Otobüsü kaçırdığım için iptal ettim.", True),
                    (diary.TR_WALK, cases.TR, "- Bu yürüyüşü yapmadım.", True),
                    (diary.TR_WALK, cases.TR, "- Mükerrer kayıt.", False),
                    (diary.WALK, cases.EN, "- Duplicate entry.", False),
                ):
                    with self.subTest(fts=fts, protected=bool(session), change=change):
                        body = "\n".join(rows).ljust(PASSAGE_CHARS - 1) + "\n" + change
                        result = self.probe.ask({"log.txt": body}, question, fts=fts, session=session)
                        if supported:
                            self.supported(result, "7 km", rows[:1], ("log.txt",))
                        else:
                            self.question(result, "log.txt")
                        self.assertNotIn("18 km", result.answer)
                        self.assertNotIn(change, repr(result))
        self.assertEqual(modes, {(True, True), (True, False), (False, True), (False, False)})

    def test_051_compared_dated_denials_have_the_same_surviving_operand(self) -> None:
        for fts, change in ((True, "- Salı günü yürümedim."), (False, "- Salı günkü yürüyüşü yapmadım.")):
            text = "\n".join(reversed(diary.TR_PAIR)) + "\n" + "Background information.\n" * 50
            with self.subTest(change=change):
                result = self.probe.ask(text + change, diary.TR_WALK, fts=fts)
                self.supported(result, "4 km", diary.TR_PAIR[:1])
                self.assertNotIn("14 km", result.answer)

    def test_051_plain_and_tagged_warnings_stop_before_arithmetic_across_fields(self) -> None:
        with patch.object(tool_execution, "calculate", side_effect=AssertionError("Arithmetic")) as worker:
            for question, rows, warning in (
                (diary.WEIGHT, cases.WEIGHTS, "Duplicate entry."),
                (diary.WEIGHT, cases.WEIGHTS, "• This entry was duplicated."),
                (diary.DURATION, cases.HOURS, "The second entry is a duplicate."),
                (diary.DURATION, cases.HOURS, "Mükerrer kayıt."),
                (diary.TR_WALK, cases.TR, "**Durum:** mükerrer kayıt."),
                (diary.WALK, cases.EN, "- Status: duplicate entry."),
                (diary.WALK, cases.EN, cases.EN[1]),
                (diary.TR_WALK, cases.TR, "1) Yanlış kayıt."),
            ):
                with self.subTest(warning=warning):
                    result = self.probe.ask("\n".join((*rows, warning)), question, fts=False)
                    self.question(result, "route.md")
            worker.assert_not_called()

    def test_051_unranked_warning_or_retraction_stays_in_the_originating_file(self) -> None:
        for change in ("- Cancelled after I missed the train.", "Duplicate entry.", "Bu kayıt hatalı."):
            with self.subTest(change=change):
                files = {"walks.txt": "\n".join(cases.EN), "other.txt": change}
                self.supported(self.probe.ask(files, diary.WALK), "18 km", cases.EN, ("walks.txt",))
        files = {"m.txt": cases.EN[0], "t.txt": "Duplicate entry.\n" + cases.EN[1]}
        self.question(self.probe.ask(files, diary.WALK), "m.txt", "t.txt")
        result = self.probe.ask(files, "In m.txt, how much distance did I walk in total?")
        self.supported(result, "7 km", cases.EN[:1], ("m.txt",))

    def test_051_distinct_fields_and_sections_limit_the_reach_of_a_warning(self) -> None:
        text = "# Diary\n" + "\n".join(cases.EN) + "\n# Measurements\n" + "\n".join(cases.WEIGHTS)
        result = self.probe.ask(text + "\n- Duplicate entry.", diary.WALK)
        self.supported(result, "18 km", cases.EN)
        self.question(self.probe.ask(text + "\n- Duplicate entry.", diary.WEIGHT), "route.md")
        self.question(self.probe.ask(text + "\nTuesday's walking entry is invalid.", diary.WALK),
                      "route.md")

    def test_051_misclassified_changes_still_face_the_raw_auditor(self) -> None:
        for prompt, rows, change in (
            (diary.WALK, cases.EN, "Cancelled after I missed the train."),
            (diary.TR_WALK, cases.TR, "Bu yürüyüşü yapmadım."),
            (diary.WALK, cases.EN, "Duplicate entry."),
            (diary.WALK, cases.EN, "Not sure."),
        ):
            with (self.subTest(change=change), patch("lynx_core.measurement_context._annotation", return_value=None),
                  patch.object(evidence_audit, "audit_records", wraps=evidence_audit.audit_records) as audit,
                  patch.object(tool_execution, "calculate", side_effect=AssertionError("Arithmetic")) as worker):
                result = self.probe.ask("\n".join((*rows, change)), prompt)
                self.question(result, "route.md")
                audit.assert_called_once()
                proposal = audit.call_args.args[2]
                self.assertEqual(proposal.inputs, rows)
                self.assertEqual(proposal.expected, 18)
                worker.assert_not_called()

    def test_051_a_lost_warning_at_either_inventory_read_cannot_publish_an_answer(self) -> None:
        # A missing line in both selector passes must be caught by original
        # passage coverage. Dropping a real retraction only after arithmetic
        # must also revoke the first, correctly calculated value.
        inventory = DocumentStore.record_inventory
        for late, change in ((False, "Duplicate entry."), (True, "Cancelled after I missed the train.")):
            omit = not late

            def damaged(store, *args, **kwargs):
                for row in inventory(store, *args, **kwargs):
                    if not omit or row[-1] != change:
                        yield row

            def compute(request, *args, **kwargs):
                nonlocal omit
                self.assertEqual((request.expression, request.unit), ("7", "km"))
                omit = True
                return calculate(request, *args, **kwargs)

            with (self.subTest(late=late), patch.object(DocumentStore, "record_inventory", damaged),
                  patch.object(tool_execution, "calculate", side_effect=compute) as worker):
                result = self.probe.ask("\n".join((*cases.EN, change)), diary.WALK)
                self.assertEqual(worker.call_count, int(late))
                self.question(result, "route.md")

    def test_051_rebinding_precedes_grouping_conversion_and_final_source_revocation(self) -> None:
        other = "Monday driving distance: 5 km"
        last = "Wednesday walking distance: 8 km"
        records = (*cases.EN, other, last)
        source = "\n".join((*records, "Tuesday's walk was cancelled after the meeting ran late."))
        question = "In my notes, what is my average distance per day in meters, then add 2 m."
        result = self.probe.ask(source, question)
        self.supported(result, "10002 m", (cases.EN[0], other, last),
                       steps=("sum by day", "mean", "convert km → m", "add 2 m"))
        self.assertIn("Monday 12 km", result.answer)
        self.assertNotIn("Tuesday", result.answer)
        with self.assertRaises(TurnFailure) as caught:
            self.probe.ask(source, question, change="route.md")
        self.assertEqual(caught.exception.kind, FailureKind.STALE)
        report = self.probe.turn.report()
        self.assertFalse(report.citations or report.successful_tools)
        for status in (report.evidence_verification, report.arithmetic_verification, report.answer_verification):
            self.assertEqual(status, Verification.UNCHECKED)
        self.assertFalse(any(step.inputs or step.operations or "=" in step.detail for step in report.results))

    def test_051_arithmetic_only_direct_and_symbolic_results_keep_distinct_checks(self) -> None:
        result = self.probe.ask("Average distance: 6 km\nAverage distance: 10 km",
                                "In my notes, find average distance per day.")
        self.assertIn("= 8 km", result.answer)
        self.assertEqual(result.report.evidence_verification, Verification.INCONCLUSIVE)
        self.assertEqual(result.report.arithmetic_verification, Verification.VERIFIED)
        self.assertEqual(result.report.answer_verification, Verification.INCONCLUSIVE)
        with patch.object(evidence_audit, "audit_records", side_effect=AssertionError):
            plain = self.probe.ask(None, "Calculate (12-4)/2.")
            self.assertIn("= 4", plain.answer)
            equation = self.probe.ask("Exercise 5: y^2 = 9\nSolution: y = 2",
                                      "Check y=3 for exercise 5 in my notes.")
            self.assertIn("residual 0", equation.answer)
            self.assertIn(Tool.SYMBOLIC, equation.report.successful_tools)
            for output in (plain, equation):
                self.assertFalse(output.report.indexed_records)
                self.assertEqual(output.report.evidence_verification, Verification.UNCHECKED)
                self.assertEqual(output.report.answer_verification, Verification.VERIFIED)
