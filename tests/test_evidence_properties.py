"""Generated diaries with expected decisions defined by construction, no database or worker."""

from __future__ import annotations

import random
import unittest
from collections.abc import Iterator
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from unittest.mock import patch

from lynx_core import evidence, evidence_audit
from lynx_core.document_search import Passage
from lynx_core.record_evidence import (
    MAX_PER_LINE, Change, Completion, Correction, Disposition, Exactness, Observation, Reason, SourceRecord,
)
from lynx_core.turn_types import Citation, FailureKind, TurnFailure, Verification

# activity label, English infinitive and past, Turkish label, possessive,
# first person relative, first person past, third person past
_ACTIVITIES = (
    ("walking", "walk", "walked", "yürüyüş", "yürüyüşü", "yürüdüğüm", "yürüdüm", "yürüdü"),
    ("running", "run", "ran", "koşu", "koşusu", "koştuğum", "koştum", "koştu"),
    ("swimming", "swim", "swam", "yüzme", "yüzmesi", "yüzdüğüm", "yüzdüm", "yüzdü"),
    ("driving", "drive", "drove", "sürüş", "sürüşü", "sürdüğüm", "sürdüm", "sürdü"),
)


def generated_cases() -> Iterator[tuple[str, str, int | None]]:
    """Yield (question, source, exact kilometres or None for a required clarification)."""
    rng = random.Random(500)
    for activity, verb, past, label, possessive, relative, mine, theirs in _ACTIVITIES:
        for turkish in (False, True):
            for a in rng.sample(range(2, 24), 4):
                b = rng.randrange(25, 80)
                hour = rng.randrange(6, 12)
                if turkish:
                    question = f"Notlarımda {relative} toplam mesafe nedir?"
                    forms = (
                        (f"Pazartesi {label} mesafesi: {a} km", f"Salı {label} mesafesi: {b} km"),
                        (f"Pazartesi {a} km {mine}.", f"Salı günü tam {b} km {mine}."),
                        (f"Pazartesi: {a} km {label}", f"Salı: {b} km {label}"),
                        (f"Pazartesi sabahı {a} km {mine}.", f"Salı akşamı {b} km {mine}."),
                        (f"Pazartesi {hour}:00 Kuzey {label} mesafesi: {a} km",
                         f"Salı saat 17:30 Güney {label} mesafesi: {b} km"),
                    )
                    header, neutral = "# Kayıtlar", "Notlar:"
                    reason = rng.choice(("yağmur", "sis", "dolu", "köprü kapalı"))
                    time = f"Saat {hour}’de"
                    cancelled = "İptal edildi."
                    other = f"Salı {b} km {theirs}."
                    goal = f"Salı {label} mesafesi hedefi: {b} km"
                    named = f"Salı {possessive} iptal edildi."
                    unrelated = f"Salı toplantısı saat {hour}'de iptal edildi."
                    different = "Salı koşusu iptal edildi." if verb != "run" else "Salı yüzmesi iptal edildi."
                    done, uncertain = "Durum: tamamlandı", "Henüz tamamlanmadı."
                    vague = f"{possessive.capitalize()} iptal edildi."
                    postponed = "- 15 gün ertelendi."
                    qualified = (
                        f"Salı {label} mesafesi: neredeyse {b} km",
                        f"Salı {label} mesafesi: en fazla {b} km",
                        f"Salı toplam {label} mesafesi: {b} km",
                        f"Salı {label} mesafesi:",
                    )
                    parent = "## Tahminler"
                else:
                    question = f"In my notes, how much distance did I {verb} in total?"
                    forms = (
                        (f"Monday {activity} distance: {a} km", f"Tuesday {activity} distance: {b} km"),
                        (f"On Monday I {past} exactly {a} km.", f"Tuesday: I {past} {b} km."),
                        (f"Monday: {a} km {activity}", f"Tuesday: {b} km {activity}"),
                        (f"Monday morning {verb}: {a} km", f"Tuesday evening {verb}: {b} km"),
                        (f"Monday {hour}:00 North {activity} distance: {a} km",
                         f"Tuesday at 17:30 South {activity} distance: {b} km"),
                    )
                    header, neutral = "# Diary", "Notes:"
                    reason = rng.choice(("rain", "hail", "fog", "bridge closed"))
                    time = f"at {hour}:30"
                    cancelled = "Cancelled."
                    other = f"On Tuesday she {past} {b} km."
                    goal = f"Tuesday {activity} distance goal: {b} km"
                    named = f"Tuesday’s {verb} was canceled."
                    unrelated = f"Tuesday's meeting was cancelled {time}."
                    different = "Tuesday's run was cancelled." if verb != "run" else "Tuesday's swim was cancelled."
                    done, uncertain = "Status: completed", "Not yet completed."
                    vague = f"The {verb} was cancelled."
                    postponed = "- Postponed until 15."
                    qualified = (
                        f"Tuesday {activity} distance: almost {b} km",
                        f"Tuesday {activity} distance: at most {b} km",
                        f"Tuesday total {activity} distance: {b} km",
                        f"Tuesday {activity} distance:",
                    )
                    parent = "## Rough estimates"
                timed = f"- {time} iptal edildi" if turkish else f"- Cancelled {time}"
                for first, second in forms:
                    # Keep exact controls beside their mutations. Only the
                    # placement and kind of change determine the expectation.
                    pair = (first, second)
                    for rows, expected in (
                        (pair, a + b),
                        ((header, second, first), a + b),
                        ((*pair, unrelated), a + b),
                        ((*pair, different), a + b),
                        ((*pair, done), a + b),
                        ((*pair, "- " + cancelled), a),
                        ((*pair, f"• {cancelled[:-1]} ({reason})."), a),
                        ((*pair, timed + "."), a),
                        ((header, *pair, f"{timed} ({reason})!"), a),
                        ((second, first, named), a),
                        ((first, other), a),
                        ((goal, first), a),
                        ((first, goal, done), None),
                        ((*pair, timed + "?"), None),
                        ((*pair, vague), None),
                        ((*pair, cancelled, done), None),
                        ((*pair, uncertain), None),
                        ((*pair, postponed), None),
                        ((first, parent, neutral, second), None),
                        *(((first, suspect), None) for suspect in qualified),
                    ):
                        yield question, "\n".join(rows), expected


def _raw(document: str) -> tuple[SourceRecord, ...]:
    lines = (row.strip() for row in document.splitlines() if row.strip())
    return tuple(SourceRecord(("books", "revision", 7), i, line) for i, line in enumerate(lines, 1))


def _proposal(question: str, document: str) -> evidence.EvidenceCalculation:
    passage = Passage(Citation("turn", "books", "revision", 7, "Log"), document)
    return evidence.passage_calculation(question, evidence.requested_task(question), [passage])


class EvidenceProperties(unittest.TestCase):
    def test_050_bilingual_generated_decisions_and_exact_amounts(self) -> None:
        seen = set()
        supported = refused = 0
        for question, document, expected in generated_cases():
            with self.subTest(question=question, document=document):
                self.assertTrue(question.strip() and document.strip())
                self.assertNotIn((question, document), seen)
                seen.add((question, document))
                try:
                    proposal = _proposal(question, document)
                    result = evidence_audit.audit_records(
                        evidence.record_question(question, "sum", set()), _raw(document), proposal,
                    )
                except TurnFailure as failure:
                    self.assertIsNone(expected, str(failure))
                    self.assertIn(failure.kind, {FailureKind.AMBIGUOUS, FailureKind.MISSING})
                    self.assertIn("?", str(failure))
                    self.assertNotRegex(str(failure), r"\d|=")
                    refused += 1
                else:
                    self.assertIsNotNone(expected, "An uncertain document supplied operands")
                    self.assertEqual(result, Verification.VERIFIED)
                    self.assertEqual(proposal.expected, Fraction(expected))
                    self.assertEqual(proposal.request.unit, "km")
                    self.assertEqual(proposal.operations, ("sum",))
                    self.assertEqual(len(proposal.inputs), 2 if expected >= 25 else 1)
                    supported += 1
        self.assertGreaterEqual(len(seen), 2000)
        self.assertGreaterEqual(min(supported, refused), 800)
        self.assertEqual(len(seen), supported + refused)

    def test_050_clock_position_changes_neither_the_actor_nor_the_quantity(self) -> None:
        for question, first, second, change in (
            ("In my notes, how much distance did I walk in total?",
             "Monday at 8 o'clock walking distance: 4 km", "Tuesday walking distance: 10 km 17:30",
             "- Cancelled at 6 o'clock (storm)."),
            ("Notlarımda yürüdüğüm toplam mesafe nedir?",
             "Pazartesi saat 8'de 4 km yürüdüm.", "Salı yürüyüş mesafesi: 10 km 17:30",
             "- Saat 18'de iptal edildi (fırtına)."),
        ):
            request = evidence.record_question(question, "sum", set())
            for rows, selected, expected in (
                ((first, second), (first, second), 14),
                ((first, second, change), (first,), 4),
            ):
                with self.subTest(rows=rows):
                    document = "\n".join(rows)
                    proposal = _proposal(question, document)
                    self.assertEqual(proposal.inputs, selected)
                    self.assertEqual(proposal.expected, expected)
                    self.assertEqual(proposal.request.unit, "km")
                    self.assertEqual(evidence_audit.audit_records(request, _raw(document), proposal),
                                     Verification.VERIFIED)

    def test_050_journal_is_immutable_and_keeps_source_offsets_after_normalization(self) -> None:
        question = "Notlarımda yürüdüğüm toplam mesafe nedir?"
        document = "# Kayıtlar\nPazartesi 4,5 km yürüdüm.\nSalı 11 km yürüdüm.\n- Saat 8'de iptal edildi."
        proposal = _proposal(question, document)
        header, monday, tuesday, change = proposal.journal
        self.assertIsInstance(monday, Observation)
        self.assertEqual(monday.sections[0].span, header.span)
        self.assertEqual((monday.disposition, monday.exactness), (Disposition.INCLUDE, Exactness.EXACT))
        self.assertEqual(monday.days, {"monday"})
        self.assertEqual(monday.activities, {"walking"})
        self.assertEqual(monday.actor.value, "self")
        value, = monday.quantities
        self.assertEqual(value.value, Fraction(9, 2))
        self.assertEqual(value.unit.symbol, "km")
        row = document.splitlines()[1]
        self.assertEqual(row[value.span.start:value.span.end], "4,5 km")
        word = next(label for label in monday.labels if label.canonical == "walking")
        self.assertEqual(row[word.span.start:word.span.end], "yürüdüm")
        self.assertIsInstance(change, Correction)
        self.assertEqual(change.change, Change.RETRACT)
        self.assertEqual(change.targets, (tuesday.span.occurrence,))
        self.assertEqual(change.sections, tuesday.sections)
        self.assertEqual(change.quantities, ())
        self.assertEqual(tuesday.annotations, (change,))
        self.assertEqual(tuesday.reason, Reason.RETRACTION)
        self.assertEqual(tuesday.completion, Completion.RETRACTED)
        self.assertEqual(proposal.records[0].key, monday.span.occurrence)
        with self.assertRaises(FrozenInstanceError):
            tuesday.role = monday.role
        for value in (proposal, proposal.records, proposal.journal, change, monday.labels):
            self.assertNotIn("yürüdüm", repr(value))
            self.assertNotIn("Pazartesi", repr(value))

    def test_050_independent_proof_rejects_spurious_ownership_quantities_and_repetition(self) -> None:
        question = "In my notes, how much distance did I walk in total?"
        document = "Monday walking distance: 5 km\nTuesday walking distance: 8 km"
        proposal = _proposal(question, document)
        query = evidence.record_question(question, "sum", set())
        original, second = proposal.journal
        a, b = proposal.records
        amount, = original.quantities
        for altered in (
            replace(original, actor=type(original.actor).OTHER),
            replace(original, quantities=(replace(amount, value=Fraction(9)),)),
            replace(original, quantities=(replace(amount, span=replace(amount.span, start=0)),)),
            replace(original, days=frozenset({"friday"})),
            replace(original, activities=frozenset({"swimming"})),
            replace(original, subject=frozenset({"tuesday", "walking", "distance"})),
        ):
            forged = replace(proposal, journal=(altered, second), records=(replace(a, evidence=altered), b))
            with self.assertRaises(TurnFailure):
                evidence_audit.audit_records(query, _raw(document), forged)
        for malformed in (
            replace(proposal, records=(a, a), inputs=(a.text, a.text)),
            replace(proposal, records=(b,), inputs=(b.text,)),
            replace(proposal, records=(a, replace(b, position=3))),
            replace(proposal, request=replace(proposal.request, unit="m")),
            replace(proposal, day_keys=("monday", "tuesday")),
        ):
            with self.assertRaises(TurnFailure):
                evidence_audit.audit_records(query, _raw(document), malformed)

    def test_050_audit_needs_neither_selector_nor_annotation_helpers(self) -> None:
        question = "In my notes, how much distance did I walk in total?"
        document = "Monday walking distance: 5 km\nTuesday walking distance: 8 km\n- Cancelled (fog)."
        proposal = _proposal(question, document)
        request = evidence.record_question(question, "sum", set())
        for target in ("lynx_core.evidence.contextual_records", "lynx_core.measurement_context._annotation",
                       "lynx_core.record_selection.row_role", "lynx_core.record_selection.RecordScope.matches",
                       "lynx_core.record_selection.RecordSections.heading", "lynx_core.record_forms.record_actor"):
            self.enterContext(patch(target, side_effect=AssertionError("Shared semantic decision")))
        self.assertEqual(evidence_audit.audit_records(request, _raw(document), proposal), Verification.VERIFIED)
        with self.assertRaises(TurnFailure):
            evidence_audit.audit_records(request, _raw(document)[:-1], proposal)

    def test_050_unmarked_qualifiers_still_challenge_an_unqualified_proposal(self) -> None:
        examples = (
            ("In my notes, how much distance did I walk in total?",
             "Monday walking distance: 4 km\nTuesday walking distance: 10 km",
             ("Just a target.", "- Only a guess.", "At best.", "Subject to review.",
              "- (GPS drift).", "• [Sensor anomaly]", "For reference only.", "Needs verification.")),
            ("Notlarımda yürüdüğüm toplam mesafe nedir?",
             "Pazartesi 4 km yürüdüm.\nSalı 10 km yürüdüm.",
             ("Yalnızca bir hedef.", "- Üst sınır.", "Tahminen.", "Onay bekliyor.",
              "• (Konum hatası)", "* [Cihaz arızası]", "Yalnızca örnek.", "Kontrol gerekli.")),
        )
        for question, walks, changes in examples:
            request = evidence.record_question(question, "sum", set())
            for change in changes:
                with self.subTest(change=change):
                    document = walks + "\n" + change
                    with patch("lynx_core.measurement_context._annotation", return_value=None):
                        proposal = _proposal(question, document)
                    self.assertEqual(proposal.expected, 14)
                    with self.assertRaises(TurnFailure) as caught:
                        evidence_audit.audit_records(request, _raw(document), proposal)
                    self.assertEqual(caught.exception.kind, FailureKind.AMBIGUOUS)
                    self.assertNotRegex(str(caught.exception), r"\d|=")
            document = walks + "\nI almost forgot my walking shoes."
            proposal = _proposal(question, document)
            self.assertEqual(proposal.expected, 14)
            self.assertEqual(evidence_audit.audit_records(request, _raw(document), proposal),
                             Verification.VERIFIED)

    def test_050_an_over_budget_line_or_changed_annotation_cannot_certify_a_prefix(self) -> None:
        question = "In my notes, how much distance did I walk in total?"
        first = "Monday walking distance: 6 km"
        crowded = "Reference data: " + " ".join(str(i) for i in range(MAX_PER_LINE + 1))
        with self.assertRaises(TurnFailure) as caught:
            _proposal(question, first + "\n" + crowded)
        self.assertEqual(caught.exception.kind, FailureKind.AMBIGUOUS)
        self.assertNotRegex(str(caught.exception), r"\d|=")
        document = first + "\nTuesday walking distance: 5 km\n- Cancelled at 8:00."
        proposal = _proposal(question, document)
        request = evidence.record_question(question, "sum", set())
        for changed in ("- Completed at 8:00.", "- Cancelled at 9:00.", "- Cancelled (fog)."):
            raw = _raw(document.rsplit("\n", 1)[0] + "\n" + changed)
            with self.subTest(change=changed), self.assertRaises(TurnFailure):
                evidence_audit.audit_records(request, raw, proposal)

    def test_050_origin_and_operation_order_must_agree_even_when_the_numbers_do(self) -> None:
        prompt = "In my notes, subtract Tuesday from Monday, then halve the result."
        document = "Tuesday: 6 km\nMonday: 6 km"
        original = _proposal(prompt, document)
        request = evidence.record_question(prompt, "difference", set())
        self.assertEqual(original.expected, 0)
        self.assertEqual(evidence_audit.audit_records(request, _raw(document), original), Verification.VERIFIED)
        for forged in (
            replace(original, records=original.records[::-1], inputs=original.inputs[::-1]),
            replace(original, operations=original.operations[::-1]),
            replace(original, request=replace(original.request, expression="0")),
        ):
            with self.assertRaises(TurnFailure):
                evidence_audit.audit_records(request, _raw(document), forged)
