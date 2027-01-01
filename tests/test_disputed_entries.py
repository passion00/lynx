"""Scope challenges for bilingual diary entries, independent of model and search rank."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from lynx_core import evidence, evidence_audit
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, Verification
from tests import test_diary_changes as diary
from tests import test_record_calculations as indexed
from tests.desktop_cases import ALL, CLEAN, CONFLICTS, EXCLUDE, GROUP, PAIR


class DisputedEntries(unittest.TestCase):
    def proposal(self, question, rows, split=False):
        passages, raw = diary.split_source(rows, split)
        with patch.object(evidence_audit, "audit_records", side_effect=AssertionError):
            return evidence.passage_calculation(question, "sum", passages, surroundings=raw)

    def test_selector_dated_exclusion_respects_day_and_input_order(self) -> None:
        for question, pair, note, amount in EXCLUDE:
            for order in (pair, pair[::-1]) if "missed" not in note else (pair,):
                with self.subTest(question=question, note=note, rows=order):
                    selected = self.proposal(question, (*order, note), split=True)
                    self.assertEqual((selected.expected, selected.inputs), (amount, pair[:1]))
                    self.assertEqual(selected.request.expression, str(amount))

    def test_selector_conflicting_duplicates_need_clarification(self) -> None:
        for question, pair, note in CONFLICTS:
            with self.subTest(question=question, note=note):
                with self.assertRaises(TurnFailure) as raised:
                    self.proposal(question, (*pair, note))
                self.assertIn(raised.exception.kind, (FailureKind.AMBIGUOUS, FailureKind.MISSING))

    def test_selector_preserves_the_clean_group_and_never_counts_a_disputed_pair(self) -> None:
        self.assertEqual(self.proposal(ALL, GROUP).expected, 19)
        for note in PAIR:
            with self.subTest(note=note):
                try:
                    selected = self.proposal(ALL, (*GROUP, note))
                except TurnFailure as error:
                    self.assertIn(error.kind, (FailureKind.AMBIGUOUS, FailureKind.MISSING))
                    self.assertNotRegex(str(error), r"[=\d]")
                else:
                    self.assertEqual((selected.expected, selected.inputs), (5, GROUP[:1]))

    def test_auditor_rejects_intact_but_misinterpreted_raw_entries_without_selector(self) -> None:
        for question, pair, note in (
            *((q, pair, note) for q, pair, note, _ in EXCLUDE),
            *CONFLICTS,
            *((ALL, GROUP, note) for note in PAIR),
        ):
            rows = (*pair, note)
            with self.subTest(note=note, question=question):
                proposal = diary.disguised(question, rows, len(pair), split=True)
                self.assertEqual(proposal.inputs, pair)
                request = evidence.record_question(question, "sum", set())
                raw = diary.split_source(rows, True)[1]
                with (patch("lynx_core.measurement_context._annotation", side_effect=AssertionError),
                      patch.object(evidence, "contextual_records", side_effect=AssertionError),
                      self.assertRaises(TurnFailure) as raised):
                    evidence_audit.audit_records(request, raw, proposal)
                self.assertEqual(raised.exception.kind, FailureKind.AMBIGUOUS)

    def test_integrated_controls_exclusions_conflicts_and_actors_on_both_indexes(self) -> None:
        probe = indexed.RecordCalculations()
        for fts in (True, False):
            for question, rows, selected, total in (
                *((q, pair, pair, amount) for q, pair, amount in CLEAN),
                *((q, (*pair, note), pair[:1], amount) for q, pair, note, amount in EXCLUDE),
                *((q, (*pair, note), (), None) for q, pair, note in CONFLICTS),
                *((ALL, (*GROUP, note), GROUP[:1], 5) for note in PAIR),
            ):
                with self.subTest(fts=fts, question=question, rows=rows):
                    result = probe.ask("\n".join(rows), question, fts=fts)
                    report = result.report
                    if total is None or (question == ALL and rows != GROUP and report.clarification):
                        self.assertTrue(report.clarification, result.answer)
                        self.assertIn("?", result.answer)
                        self.assertNotRegex(result.answer, r"[\d=]")
                        self.assertNotIn(Tool.CALCULATOR, report.successful_tools)
                        self.assertFalse(any(r.inputs for r in report.results))
                        self.assertEqual(report.answer_verification, Verification.UNCHECKED)
                        self.assertEqual(report.evidence_verification, Verification.INCONCLUSIVE)
                    else:
                        self.assertEqual(report.answer_verification, Verification.VERIFIED, result.answer)
                        self.assertEqual(report.results[2].inputs, selected)
                        unit = "kg" if "kg" in rows[0] else "km"
                        self.assertIn(f"= {total} {unit}\n", result.answer)

    def test_plural_subject_in_turkish_and_unrelated_group_cancellations(self) -> None:
        from tests.desktop_cases import OTHER_TR, PEOPLE

        for question, pair, related, unrelated in (
            (OTHER_TR, PEOPLE, "İkisi de yürüyüşlerini iptal etti.", "İkisi de toplantılarını iptal etti."),
            (ALL, GROUP, "He and she both cancelled their walks.", "They both cancelled their meetings."),
        ):
            with self.subTest(question=question):
                self.assertEqual(self.proposal(question, (*pair, unrelated)).inputs, pair)
                with self.assertRaises(TurnFailure):
                    self.proposal(question, (*pair, related))
                rows = (*pair, related)
                forged = diary.disguised(question, rows, len(pair), split=False)
                original = diary.split_source(rows, False)[1]
                with self.assertRaises(TurnFailure):
                    evidence_audit.audit_records(evidence.record_question(question, "sum", set()), original, forged)

    def test_same_route_or_irrelevant_fee_is_not_a_duplicate_or_omission(self) -> None:
        from tests.desktop_cases import EN, WALK_EN

        for note in ("Tuesday's bus ticket doesn't count.", "The same route as Monday's.",
                     "I do not count steps.", "They both cancelled their meetings."):
            with self.subTest(note=note):
                lines = (*EN, note)
                selected = self.proposal(WALK_EN, lines)
                self.assertEqual(selected.inputs, EN)
                raw = diary.split_source(lines, False)[1]
                self.assertEqual(evidence_audit.audit_records(evidence.record_question(WALK_EN, "sum", set()),
                                                             raw, selected), Verification.VERIFIED)

    def test_turkish_ambiguity_question_mentions_records_in_turkish(self) -> None:
        from tests.desktop_cases import TR, WALK_TR
        selected = self.proposal(WALK_TR, TR)
        self.assertEqual(selected.expected, 18)
        for status in ("Aynı kaydı bir kez daha girdim.", "Mükerrer kayıt."):
            with self.subTest(status=status):
                with self.assertRaises(TurnFailure) as raised:
                    self.proposal(WALK_TR, (*TR, status))
                self.assertIn("hangi", str(raised.exception).lower())
                self.assertIn("kayd", str(raised.exception).lower())
                self.assertNotRegex(str(raised.exception), r"[=\d]")

    def test_denied_exclusions_do_not_remove_the_record(self) -> None:
        from tests.desktop_cases import EN, TR, WALK_EN, WALK_TR

        for q, pair, notes in (
            (WALK_EN, EN, ("Don't ignore Tuesday's entry.", "Tuesday's entry does count.",
                           "Tuesday's record is not a duplicate.", "Tuesday's entry was not excluded.",
                           "Do not exclude Tuesday's entry.", "Don't omit Tuesday's entry.",
                           "This is not the same walk as Monday's.")),
            (WALK_TR, TR, ("Salı kaydını atlama.", "Salı günü de say.", "Salı kaydı mükerrer değil.")),
        ):
            for note in notes:
                with self.subTest(note=note):
                    rows = (*pair, note)
                    proposal = self.proposal(q, rows, split=True)
                    self.assertEqual((proposal.inputs, proposal.expected), (pair, 18))
                    request = evidence.record_question(q, "sum", set())
                    original = diary.split_source(rows, True)[1]
                    self.assertEqual(evidence_audit.audit_records(request, original, proposal),
                                     Verification.VERIFIED)

    def test_retraction_must_be_bound_to_the_named_day_even_if_total_looks_valid(self) -> None:
        from dataclasses import replace
        from lynx_core.record_evidence import labels
        from tests.desktop_cases import EN, TR, WALK_EN, WALK_TR

        for question, pair, wrong, true in (
            (WALK_EN, EN, "Monday's entry doesn't count.", "Tuesday's entry doesn't count."),
            (WALK_TR, TR, "Pazartesi günkü kaydı hesaba katma.", "Salı günkü kaydı hesaba katma."),
        ):
            with self.subTest(true=true):
                proposal = self.proposal(question, (*pair, wrong), split=True)
                raw = diary.split_source((*pair, true), True)[1]
                first, second, note = proposal.journal
                self.assertEqual(proposal.inputs, pair[1:])
                self.assertEqual(note.targets, (raw[0].key,))
                rebound = replace(note, span=raw[2].span, fingerprint=raw[2].fingerprint,
                                  labels=labels(raw[2]), subject=frozenset({"tuesday"}))
                forged = replace(proposal, journal=(replace(first, annotations=(rebound,)), second, rebound))
                request = evidence.record_question(question, "sum", set())
                with self.assertRaises(TurnFailure):
                    evidence_audit.audit_records(request, raw, forged)
