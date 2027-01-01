"""Selector and raw-source challenges, without a database, worker or model."""

from __future__ import annotations

import random
import unittest
from collections.abc import Iterator
from dataclasses import replace
from itertools import product
from unittest.mock import patch

from lynx_core import evidence, evidence_audit
from lynx_core.document_search import Passage
from lynx_core.record_evidence import (
    Change, Completion, Correction, Disposition, Observation, SourceRecord, labels, quantities,
)
from lynx_core.record_forms import Actor
from lynx_core.turn_types import Citation, FailureKind, TurnFailure, Verification
from tests import test_evidence_properties as properties
from tests import test_measurement_context as diary


EN = ("Monday walking distance: 7 km", "Tuesday walking distance: 11 km")
TR = ("Pazartesi yürüyüş mesafesi: 7 km", "Salı yürüyüş mesafesi: 11 km")
WEIGHTS = ("Monday weight: 2 kg", "Tuesday weight: 3 kg")
HOURS = ("Monday duration: 2 hours", "Tuesday duration: 3 hours")


def disguised(question: str, rows: tuple[str, ...], index: int, split: bool) -> evidence.EvidenceCalculation:
    """Forge only the interpretation. Keep the raw line, tokens, coverage and identity."""
    clean = (*rows[:index], "Clear skies.", *rows[index + 1:])
    passages, context = split_source(clean, split)
    proposal = evidence.passage_calculation(question, "sum", passages, surroundings=context)
    raw = split_source(rows, split)[1][index]
    journal = list(proposal.journal)
    journal[index] = replace(journal[index], span=raw.span, fingerprint=raw.fingerprint,
                             labels=labels(raw), quantities=quantities(raw))
    return replace(proposal, journal=tuple(journal))


def split_source(rows: tuple[str, ...], split: bool) -> tuple[list[Passage], tuple[SourceRecord, ...]]:
    """Keep the annotation in the inventory, sometimes outside the ranked passage."""
    body = "\n".join(rows)
    raw = properties._raw(body)
    if split:
        body = "\n".join(rows[:-1])
        raw = (*raw[:-1], SourceRecord(("books", "revision", 8), 1, rows[-1]))
    return [Passage(Citation("turn", "books", "revision", 7, "Log"), body)], raw


def generated_changes() -> Iterator[tuple[str, tuple[str, ...], bool, tuple[str, ...], int | None]]:
    """Construct two trips, then vary who withdrew which trip, independently of the grammar."""
    rng = random.Random(501)
    # English verb, Turkish noun, first-person relative, past, and negative.
    actions = (
        ("walk", "yürüyüş", "yürüdüğüm", "yürüdüm", "yürümedim"),
        ("run", "koşu", "koştuğum", "koştum", "koşmadım"),
        ("swim", "yüzme", "yüzdüğüm", "yüzdüm", "yüzmedim"),
        ("drive", "sürüş", "sürdüğüm", "sürdüm", "sürmedim"),
    )
    reasons = (
        ("I missed the bus", "bus", "Otobüsü kaçırdığım için", "Otobüs"),
        ("I missed the train", "train", "Treni kaçırınca", "Tren"),
        ("the meeting ran late", "meeting", "Toplantı uzadığı için", "Toplantı"),
    )
    switches = (False, True)
    for action, reason, tr, variant, reverse, split in product(
        actions, reasons, switches, switches, switches, switches,
    ):
        verb, noun, relative, past, negative = action
        cause, event, why, other = reason
        a, b = rng.sample(range(2, 95), 2)
        if tr:
            question = f"Notlarımda {relative} toplam mesafe nedir?"
            monday = f"Pazartesi {noun} mesafesi: {a} km"
            tuesday = f"Salı {b} km {past}."
            changes = (
                (f"• {why} iptal ettim.", "last"),
                (f"{why} Salı {noun} iptal edildi.", "tuesday"),
                (f"{other} iptal edildi.", "other"),
                (f"Salı günü {negative}.", "tuesday"),
                (f"Salı günü {negative[:-1]}.", "other"),
                ("- Mükerrer kayıt.", "disputed"),
            )
            if variant:
                ascii_letters = str.maketrans("çğıöşüİÖÜŞÇĞ", "cgiosuIOUSCG")
                changes = tuple((text.translate(ascii_letters).upper(), role) for text, role in changes)
        else:
            question = f"In my notes, how much distance did I {verb} in total?"
            monday = f"Monday {verb}: {a} km"
            tuesday = f"Tuesday {verb}: {b} km"
            spelling = "canceled" if variant else "cancelled"
            changes = (
                (f"- Status: {spelling} after {cause}.", "last"),
                (f"After {cause}, I {spelling} Tuesday's {verb}.", "tuesday"),
                (f"The {event} was {spelling}.", "other"),
                (f"I didn't {verb} on Tuesday.", "tuesday"),
                (f"She did not {verb} on Tuesday.", "other"),
                ("1. **Invalid entry.**", "disputed"),
            )
        pair = (tuesday, monday) if reverse else (monday, tuesday)
        expectations = {
            "other": (pair, a + b),
            "last": (pair[:1], b if reverse else a),
            "tuesday": ((monday,), a),
            "disputed": ((), None),
        }
        for status, role in changes:
            selected, total = expectations[role]
            yield question, (*pair, status), split, selected, total


class DiaryChanges(unittest.TestCase):
    def setUp(self) -> None:
        network = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network")))
        self.addCleanup(network.assert_not_called)

    def checked(
        self, question: str, rows: tuple[str, ...], selected: tuple[str, ...], total: int,
        *, split: bool = False, unit: str = "km",
    ) -> evidence.EvidenceCalculation:
        passages, raw = split_source(rows, split)
        result = evidence.passage_calculation(question, "sum", passages, surroundings=raw)
        self.assertEqual(result.inputs, selected)
        self.assertEqual(result.expected, total)
        self.assertEqual(result.operations, ("sum",))
        self.assertEqual(result.request.unit, unit)
        self.assertEqual(tuple(r.key for r in result.records),
                         tuple(r.key for r in raw if r.text in selected))
        self.assertEqual(evidence_audit.audit_records(
            evidence.record_question(question, "sum", set()), raw, result,
        ), Verification.VERIFIED)
        return result

    def refused(self, question: str, rows: tuple[str, ...]) -> None:
        with self.assertRaises(TurnFailure) as caught:
            properties._proposal(question, "\n".join(rows))
        self.assertIn(caught.exception.kind, (FailureKind.AMBIGUOUS, FailureKind.MISSING))
        self.assertEqual(str(caught.exception).count("?"), 1)
        self.assertNotRegex(str(caught.exception), r"[\d=]")

    def vetoed(self, question: str, rows: tuple[str, ...], index: int, *, split: bool = False,
               selected: tuple[str, ...] | None = None) -> None:
        proposal = disguised(question, rows, index, split)
        _, raw = split_source(rows, split)
        self.assertEqual(proposal.inputs, selected if selected is not None else rows[:index] + rows[index + 1:])
        self.assertIsInstance(proposal.journal[index], Observation)
        self.assertEqual(proposal.journal[index].disposition, Disposition.CONTEXT)
        for record, item in zip(raw, proposal.journal, strict=True):
            self.assertEqual((record.span, record.fingerprint), (item.span, item.fingerprint))
            self.assertEqual(labels(record), item.labels)
        request = evidence.record_question(question, "sum", set())
        with (patch("lynx_core.measurement_context._annotation", side_effect=AssertionError),
              patch("lynx_core.evidence.contextual_records", side_effect=AssertionError),
              self.assertRaises(TurnFailure) as caught):
            evidence_audit.audit_records(request, raw, proposal)
        self.assertEqual(caught.exception.kind, FailureKind.AMBIGUOUS)
        self.assertNotRegex(str(caught.exception), r"[\d=]")

    def test_051_selector_alone_binds_the_review_retractions_and_refuses_warnings(self) -> None:
        with patch.object(evidence_audit, "audit_records", side_effect=AssertionError):
            for question, pair, status in (
                (diary.WALK, EN, "- Cancelled after I missed the bus."),
                (diary.WALK, EN, "- Status: cancelled after I missed the bus."),
                (diary.TR_WALK, TR, "- Otobüsü kaçırdığım için iptal ettim."),
                (diary.TR_WALK, TR, "- Bu yürüyüşü yapmadım."),
            ):
                with self.subTest(status=status):
                    proposal = properties._proposal(question, "\n".join((*pair, status)))
                    self.assertEqual((proposal.inputs, proposal.request.expression), (pair[:1], "7"))
                    first, second, correction = proposal.journal
                    self.assertEqual(first.disposition, Disposition.INCLUDE)
                    self.assertEqual(second.completion, Completion.RETRACTED)
                    self.assertEqual(second.annotations, (correction,))
                    self.assertIsInstance(correction, Correction)
                    self.assertEqual(correction.change, Change.RETRACT)
                    self.assertEqual(correction.targets, (second.span.occurrence,))
                    self.assertEqual(correction.quantities, ())
            self.refused(diary.WALK, (*EN, "- Duplicate entry."))
            self.refused(diary.TR_WALK, (*TR, "- Mükerrer kayıt."))

    def test_051_independent_auditor_vetoes_an_intact_but_neutralized_line(self) -> None:
        for question, pair, changes in (
            (diary.WALK, EN, ("- Cancelled after I missed the bus.",
                              "- Status: cancelled after I missed the bus.", "- Duplicate entry.",
                              "After missing my train, I canceled it.", "The meeting ran late, so I cancelled.",
                              "I didn't walk on Tuesday.", "I did not take this walk.",
                              "This entry was duplicated.", "The second entry is a duplicate.")),
            (diary.TR_WALK, TR, ("- Otobüsü kaçırdığım için iptal ettim.", "- Bu yürüyüşü yapmadım.",
                                 "- Mükerrer kayıt.", "Salı günü yürümedim.", "Salı günkü yürüyüşü yapmadım.",
                                 "Bu yürüyüş gerçekleşmedi.", "Bu kayıt hatalı.", "Yanlış kayıt.")),
            (diary.WEIGHT, WEIGHTS, ("* Invalid entry.", "Mistaken entry.", "This was entered twice.")),
            (diary.DURATION, HOURS, ("1) **Erroneous record.**", "Durum: mükerrer kayıt.")),
        ):
            for change in changes:
                with self.subTest(change=change):
                    self.vetoed(question, (*pair, change), 2)

    def test_051_auditor_rejects_a_retraction_rebound_to_the_wrong_occurrence(self) -> None:
        for question, pair, wrong, actual in (
            (diary.WALK, EN, "Monday's walk was cancelled.", "Tuesday's walk was cancelled."),
            (diary.TR_WALK, TR, "Pazartesi günü yürümedim.", "Salı günü yürümedim."),
        ):
            with self.subTest(actual=actual):
                proposal = properties._proposal(question, "\n".join((*pair, wrong)))
                raw = properties._raw("\n".join((*pair, actual)))
                first, second, event = proposal.journal
                self.assertEqual(proposal.inputs, pair[1:])
                self.assertEqual(event.targets, (raw[0].key,))
                rebound = replace(event, span=raw[2].span, fingerprint=raw[2].fingerprint,
                                  labels=labels(raw[2]), subject=frozenset({"walking", "tuesday"}))
                forged = replace(proposal, journal=(replace(first, annotations=(rebound,)), second, rebound))
                request = evidence.record_question(question, "sum", set())
                with self.assertRaises(TurnFailure) as caught:
                    evidence_audit.audit_records(request, raw, forged)
                self.assertEqual(caught.exception.kind, FailureKind.AMBIGUOUS)

    def test_051_subject_and_reason_can_change_places_without_swapping_records(self) -> None:
        for question, pair, changes in (
            (diary.WALK, EN, (
                "Canceled after I missed the train.", "• **Status:** cancelled after the meeting ran late.",
                "I missed the bus, so I cancelled it.", "After I missed the train, I called it off.",
                "Cancelled (my appointment ran late).", "(Cancelled at 8:00 because I missed the bus.)",
                "Tuesday’s walk was cancelled after she missed the train.",
                "After I missed the train, I cancelled Tuesday's walk.",
                "Cancelled so I could catch the bus.", "Cancelled because the bus was delayed.",
                "After missing my train, I had to cancel.", "Cancelled due to missing the bus.",
                "I called Tuesday's walk off after the meeting ran over.",
            )),
            (diary.TR_WALK, TR, (
                "Treni kaçırınca iptal ettim.", "• Durum: toplantı uzadığı için iptal edildi.",
                "İptal ettim çünkü otobüsü kaçırdım.", "Salı yürüyüşümü treni kaçırdığım için iptal ettim.",
                "Randevu sarktığı için Salı yürüyüşü iptal edildi.", "Saat 8'de iptal edildi (yağmur).",
            )),
        ):
            for change in changes:
                with self.subTest(change=change):
                    self.checked(question, (*pair, change), pair[:1], 7, split=True)

    def test_051_an_unexplained_noun_cannot_prove_an_unrelated_subject(self) -> None:
        for status in ("Cancelled (bus).", "Cancelled (the bus broke down).", "Cancelled for the train."):
            with self.subTest(status=status):
                self.refused(diary.WALK, (*EN, status))
                self.vetoed(diary.WALK, (*EN, status), 2)

    def test_051_a_time_clause_cannot_supply_the_object_of_a_later_verb(self) -> None:
        for lead in ("After her appointment", "Following the meeting", "Because of the train",
                     "Since the bus broke down", "The train broke down so"):
            status = f"{lead} I cancelled"
            with self.subTest(lead=lead):
                rows = (*EN, status + " it.")
                self.checked(diary.WALK, rows, EN[:1], 7, split=True)
                self.vetoed(diary.WALK, rows, 2, split=True)
                self.checked(diary.WALK, (*EN, status + " the meeting."), EN, 18)

    def test_051_an_explicit_day_before_an_inset_cause_beats_adjacency(self) -> None:
        for reason in ("after I missed my bus", "when the meeting ran late"):
            rows = (*EN[::-1], f"On Tuesday, {reason}, I cancelled.")
            with self.subTest(reason=reason):
                proposal = self.checked(diary.WALK, rows, EN[:1], 7, split=True)
                self.assertEqual(proposal.journal[-1].subject, {"tuesday"})
                self.assertEqual(proposal.journal[-1].targets, (proposal.journal[0].span.occurrence,))
                self.vetoed(diary.WALK, rows, 2, split=True)

    def test_051_an_inserted_reason_keeps_the_explicit_subject_in_reversed_order(self) -> None:
        for question, pair, status, unrelated in (
            (diary.WALK, EN, "Tuesday's walk, after I missed the train, was cancelled.",
             "Tuesday's meeting, after I missed the train, was cancelled."),
            (diary.WALK, EN, "Tuesday's walk (my appointment ran late) was cancelled.",
             "Tuesday's train (my appointment ran late) was cancelled."),
            (diary.WALK, EN, "I cancelled Tuesday's walk (I missed my train).",
             "I cancelled the meeting (I missed my train)."),
            (diary.TR_WALK, TR, "Salı yürüyüşü yağmur nedeniyle iptal edildi.",
             "Salı toplantısı yağmur nedeniyle iptal edildi."),
            (diary.TR_WALK, TR, "Salı yürüyüşü (treni kaçırdığım için) iptal edildi.",
             "Salı toplantısı (treni kaçırdığım için) iptal edildi."),
            (diary.TR_WALK, TR, "Salı yürüyüşümü otobüsü kaçırdığım için iptal ettim.",
             "Otobüsü kaçırdığım için Salı toplantısını iptal ettim."),
        ):
            with self.subTest(status=status):
                order = pair[::-1]
                self.checked(question, (*order, status), pair[:1], 7, split=True)
                self.checked(question, (*order, unrelated), order, 18)
                self.vetoed(question, (*order, status), 2)

    def test_051_the_actual_cancelled_subject_or_an_ordinary_comment_leaves_both(self) -> None:
        for question, pair, changes in (
            (diary.WALK, EN, (
                "The bus was cancelled.", "The meeting was canceled after I missed the train.",
                "I cancelled the appointment.", "Tuesday’s train was cancelled at 8:00.",
                "The bus service was cancelled.", "Alex's Tuesday walk was cancelled.",
                "After I missed the bus, I cancelled the meeting.", "I didn't attend the meeting.",
                "Tuesday’s swim was cancelled because the bus was late.", "The meeting ran late.",
                "I missed my train.", "I had a duplicate key made.", "My bus ticket was invalid.",
                "Duplicate entry for the swimming activity.", "I did this walk.", "No duplicate entries.",
                "The entry was not duplicated.", "This entry isn't a duplicate.",
                "I didn't buy walking shoes.", "I didn't take my walking shoes.",
                "I did go for this walk.", "I took that walk.", "I called the meeting off.",
                "The bus wasn't cancelled.", "I didn't finish my homework.", "I didn't skate on Tuesday.",
            )),
            (diary.TR_WALK, TR, (
                "Otobüs iptal edildi.", "Treni iptal ettim.", "Salı günkü randevuyu iptal ettim.",
                "Tren seferi iptal edildi.", "Deniz'in Salı yürüyüşü iptal edildi.",
                "Otobüsü kaçırdığım için toplantıyı iptal ettim.", "Bu koşuyu yapmadım.",
                "Salı günü yüzmedim.", "Bu yürüyüşü yaptım.", "Yanlış bilet aldım.",
            )),
        ):
            for change in changes:
                with self.subTest(change=change):
                    self.checked(question, (*pair, change), pair, 18)

    def test_051_a_personal_denial_does_not_jump_over_a_different_participant(self) -> None:
        everyone = "In my notes, what is the total walking distance for everyone?"
        mine = "On Monday I walked 7 km."
        hers = "On Tuesday she walked 11 km."
        shared = (mine, hers)
        self.checked(diary.WALK, (*shared, "I did not do this walk."), (mine,), 7)
        self.checked(everyone, (*shared, "I did not do this walk."), shared, 18)
        self.checked(everyone, (*shared, "He didn't walk on Tuesday."), shared, 18)
        self.checked(everyone, (*shared, "She didn't walk on Tuesday."), (mine,), 7)
        self.checked(everyone, (*shared, "I didn't walk on Monday."), (hers,), 11)

    def test_051_the_person_cancelling_need_not_own_the_walk(self) -> None:
        everyone = "In my notes, what is the total walking distance for everyone?"
        his = "On Monday he walked 7 km."
        hers = "On Tuesday she walked 11 km."
        for pair in ((his, hers), (hers, his)):
            for change, keep, distance in (("He cancelled her walk.", his, 7),
                                           ("She cancelled his walk.", hers, 11)):
                with self.subTest(pair=pair, change=change):
                    self.checked(everyone, (*pair, change), (keep,), distance, split=True)
                    self.vetoed(everyone, (*pair, change), 2)
            # There is no walk by her on Monday or by him on Tuesday.
            self.checked(everyone, (*pair, "He cancelled her Monday walk."), pair, 18)
            self.checked(everyone, (*pair, "She cancelled his Tuesday walk."), pair, 18)

    def test_051_a_separate_measurement_does_not_own_a_named_activity(self) -> None:
        self.checked(diary.WEIGHT, (*WEIGHTS, "The swimming entry is invalid."), WEIGHTS, 5, unit="kg")
        rows = (*EN, WEIGHTS[1], "Tuesday's walk was cancelled.")
        self.checked(diary.WALK, rows, EN[:1], 7)

    def test_051_a_qualifier_cannot_supply_a_field_via_a_search_alias(self) -> None:
        for prompt, pair in ((diary.WALK, diary.PAIR), (diary.WEIGHT, WEIGHTS), (diary.DURATION, HOURS)):
            for qualifier in ("Not sure.", "- **Status:** not quite sure.", "(I'm not entirely sure.)"):
                rows = (*pair, qualifier)
                with self.subTest(prompt=prompt, qualifier=qualifier):
                    with patch.object(evidence_audit, "audit_records", side_effect=AssertionError):
                        self.refused(prompt, rows)
                    self.vetoed(prompt, rows, 2, split=True)

    def test_051_an_explicit_duration_field_survives_the_same_folding(self) -> None:
        for warning in ("Salı süre kaydı hatalı.", "Sali sure kaydi hatali."):
            rows = (*HOURS, *EN, warning)
            with self.subTest(warning=warning):
                self.checked(diary.WALK, rows, EN, 18, split=True)
                self.refused(diary.DURATION, rows)
                self.vetoed(diary.DURATION, rows, 4, selected=HOURS, split=True)

    def test_051_a_warning_before_a_section_reading_needs_a_clear_scope(self) -> None:
        walks = ("# Walking", *EN)
        weights = ("# Weight", "Duplicate entry.", *WEIGHTS)
        for rows in ((*walks, *weights), (*weights, *walks)):
            with self.subTest(rows=rows):
                self.checked(diary.WALK, rows, EN, 18)
                self.refused(diary.WEIGHT, rows)
        for title in ("# Notes", "# Measurements"):
            self.refused(diary.WALK, (*walks, title, "Invalid entry.", *WEIGHTS))
        # A heading without any supporting weight record cannot establish
        # that the warning is about weights.
        self.refused(diary.WALK, (*walks, "# Weight", "Duplicate entry."))

    def test_051_an_ordinal_warning_does_not_default_to_the_last_field(self) -> None:
        for change in ("The second entry is a duplicate.", "İkinci kayıt hatalı."):
            rows = (*EN, WEIGHTS[1], change)
            with self.subTest(change=change):
                self.refused(diary.WALK, rows)
                self.vetoed(diary.WALK, rows, 3, selected=EN)
        self.checked(diary.WALK, (*EN, WEIGHTS[1], "This entry was duplicated."), EN, 18)

    def test_051_a_mixed_change_cannot_be_assigned_only_to_an_intervening_weight(self) -> None:
        for prompt, pair, status in (
            (diary.WALK, EN, "The train was cancelled, so I did not walk on Tuesday."),
            (diary.TR_WALK, TR, "Otobüs iptal edildi, bu yüzden Salı günü yürümedim."),
            (diary.WALK, EN, "The meeting was cancelled. Tuesday's walking entry is invalid."),
        ):
            rows = (*pair, WEIGHTS[1], status)
            with self.subTest(status=status):
                self.refused(prompt, rows)
                self.vetoed(prompt, rows, 3, split=True, selected=pair)

    def test_051_inflection_and_demonstratives_preserve_the_owner_and_activity(self) -> None:
        for change in ("Bu yürüyüşü yapmadım.", "O yürüyüşe çıkmadım.", "O günkü yürüyüşü yapmadım.", "Yürümedim.",
                       "Yürüyemedim.", "Bu yürüyüşümü gerçekleştirmedim.", "SALI GUNKU YURUYUSU YAPMADIM."):
            with self.subTest(change=change):
                proposal = self.checked(diary.TR_WALK, (*TR, change), TR[:1], 7, split=True)
                event = proposal.journal[-1]
                self.assertEqual(event.actor, Actor.SELF)
                self.assertIn("walking", event.subject)
                self.assertEqual(event.span.occurrence.passage, 8)
                self.assertEqual(event.targets, (proposal.journal[1].span.occurrence,))
        for change in ("Yapmadım.", "Gerçekleşmedi.", "Bu yürüyüş gerçekleşmedi."):
            self.checked(diary.TR_WALK, (*TR, change), TR[:1], 7)
        for change in ("I didn’t do that walk.", "I did not walk.", "I didn't go for this walk.",
                       "This walk did not take place.", "I didn't participate in this walk.",
                       "I never took that walk.", "No walking on Tuesday.", "I haven't taken this walk."):
            self.checked(diary.WALK, (*EN, change), EN[:1], 7)

    def test_051_qualifiers_on_the_warning_do_not_reassign_its_subject(self) -> None:
        for change in ("Duplicate entry after the meeting ran late.",
                       "After her train was delayed, this entry was duplicated.",
                       "The train was cancelled, so I didn't finish this walk.",
                       "The bus was cancelled. This entry is invalid.",
                       "I couldn't finish this walk.", "I have not completed Tuesday's walk."):
            with self.subTest(change=change):
                self.refused(diary.WALK, (*EN, change))
                self.vetoed(diary.WALK, (*EN, change), 2)

    def test_051_inability_depends_on_which_action_was_denied(self) -> None:
        for prompt, pair, absent, unclear, unrelated in (
            (diary.WALK, EN,
             ("I was unable to walk on Tuesday.", "I didn't get to do Tuesday's walk.",
              "I wasn't able to take Tuesday's walk."),
             ("I was unable to finish this walk.", "I wasn't able to complete this walk.",
              "I couldn't cancel this walk."),
             ("I was unable to attend the meeting.", "I couldn't cancel the meeting.",
              "She wasn't able to walk on Tuesday.")),
            (diary.TR_WALK, TR,
             ("Salı günkü yürüyüş gerçekleşemedi.", "Salı yürüyüşü yapılamadı.",
              "Salı yürüyüşe gidemedim."),
             ("Bu yürüyüş tamamlanamadı.", "İptal edemedim.", "İptal edilemedi."),
             ("Salı toplantısı gerçekleşemedi.", "Toplantıyı iptal edemedim.",
              "Otobüs iptal edilmedi.", "Salı yürüyüşe gidemedi.")),
        ):
            for statement in absent:
                rows = (*pair[::-1], statement)
                with self.subTest(statement=statement):
                    self.checked(prompt, rows, pair[:1], 7, split=True)
                    self.vetoed(prompt, rows, 2)
            for statement in unclear:
                with self.subTest(statement=statement):
                    self.refused(prompt, (*pair, statement))
                    self.vetoed(prompt, (*pair, statement), 2)
            for statement in unrelated:
                with self.subTest(statement=statement):
                    self.checked(prompt, (*pair, statement), pair, 18)

    def test_051_dated_denials_can_point_past_another_day_and_another_owner(self) -> None:
        for question, pair, other, denials in (
            (diary.WALK, EN, "On Tuesday she walked 13 km.",
             ("I didn't walk on Tuesday.", "I did not do Tuesday's walk.")),
            (diary.TR_WALK, TR, "Salı 13 km yürüdü.",
             ("Salı günü yürümedim.", "Salı günkü yürüyüşü yapmadım.", "Sali yuruyusumu yapmadim.")),
        ):
            for denial in denials:
                for order in ((pair[1], other, pair[0]), (other, *pair)):
                    with self.subTest(denial=denial, order=order):
                        result = self.checked(question, (*order, denial), pair[:1], 7, split=True)
                        event = result.journal[-1]
                        self.assertEqual(event.subject, {"walking", "tuesday"})
                        self.assertEqual(event.actor, Actor.SELF)
                        self.assertEqual(event.targets, (result.journal[order.index(pair[1])].span.occurrence,))
        for denial in ("She didn't walk on Tuesday.", "Her Tuesday walk was cancelled."):
            self.checked(diary.WALK, (*EN, denial), EN, 18)
        for denial in ("Salı günü yürümedi.", "Bu yürüyüşü yapmadı.", "Salı günü koşmadım."):
            self.checked(diary.TR_WALK, (*TR, denial), TR, 18)

    def test_051_ambiguous_negated_and_conflicting_statuses_do_not_authorize_a_subset(self) -> None:
        for question, rows in (
            (diary.WALK, (EN[1], "Cancelled after I missed my train.")),
            (diary.TR_WALK, (TR[1], "Bu yürüyüşü yapmadım.")),
            (diary.WALK, (*EN, "The walk was cancelled after I missed my train.")),
            (diary.WALK, (*EN, "Tuesday swim: 4 km", "Tuesday was cancelled after the meeting ran late.")),
            (diary.WALK, (*EN, "Cancelled after I missed the bus?", "Status: completed.")),
            (diary.WALK, (*EN, "I didn't finish the walk.")),
            (diary.WALK, (*EN, "I did not cancel this walk.")),
            (diary.WALK, (*EN, "The bus was cancelled, so I did not walk.")),
            (diary.WALK, (*EN, "I did not do this walk.", "I did this walk.")),
            (diary.WALK, (*EN, "I didn't take that walk.", "I took that walk.")),
            (diary.TR_WALK, (*TR, "İptal edilmedi.")),
            (diary.TR_WALK, (*TR, "Salı günü yürümedim.", "Durum: tamamlandı.")),
            (diary.TR_WALK, (*TR, "Bu yürüyüşü yapmadım.", "Bu yürüyüşü yaptım.")),
            (diary.TR_WALK, (*TR, "Bu yürüyüşü tamamlamadım.")),
        ):
            with self.subTest(rows=rows):
                self.refused(question, rows)

    def test_051_plain_warnings_before_between_and_after_independent_measurements(self) -> None:
        for question, pair in ((diary.WALK, EN), (diary.TR_WALK, TR),
                               (diary.WEIGHT, WEIGHTS), (diary.DURATION, HOURS)):
            for change in ("Duplicate entry.", "The second entry is a duplicate.", "This entry was duplicated.",
                           "Status: duplicate entry.", "1. **Incorrect record.**", "• (Invalid entry.)",
                           "Mistaken entry.", "Erroneous entry.", "Entered by mistake.", "Double entry.",
                           "This entry is not valid.", "This entry isn't a duplicate but it is wrong.",
                           "Bu kayıt geçerli değil.",
                           "Mükerrer kayıt.", "Yanlış kayıt.", "Bu kayıt hatalı.", "Bu kayıt geçersiz.",
                           "2) __Mukerrer kayit.__", "Durum: mükerrer kayıt."):
                for position in range(3):
                    rows = (*pair[:position], change, *pair[position:])
                    with self.subTest(rows=rows):
                        self.refused(question, rows)
                        self.vetoed(question, rows, position)

    def test_051_a_warning_on_the_quantity_line_cannot_be_erased_by_preserving_its_value(self) -> None:
        for question, pair, warning in (
            (diary.WALK, EN, "Duplicate entry"), (diary.TR_WALK, TR, "Yanlış kayıt"),
            (diary.WEIGHT, WEIGHTS, "Invalid entry"), (diary.DURATION, HOURS, "Erroneous record"),
        ):
            proposal = properties._proposal(question, "\n".join(pair))
            request = evidence.record_question(question, "sum", set())
            for marked in (f"{warning}: {pair[1]}", f"{pair[1]} ({warning})"):
                with self.subTest(marked=marked):
                    rows = (pair[0], marked)
                    self.refused(question, rows)
                    raw = properties._raw("\n".join(rows))
                    first, second = proposal.journal
                    updated = replace(second, span=raw[1].span, fingerprint=raw[1].fingerprint,
                                      labels=labels(raw[1]), quantities=quantities(raw[1]))
                    self.assertEqual(updated.quantities[0].value, second.quantities[0].value)
                    forged = replace(proposal, journal=(first, updated), inputs=rows,
                                     records=(proposal.records[0], replace(raw[1], evidence=updated)))
                    with self.assertRaises(TurnFailure) as caught:
                        evidence_audit.audit_records(request, raw, forged)
                    self.assertEqual(caught.exception.kind, FailureKind.AMBIGUOUS)

    def test_051_occurrence_identity_distinguishes_equal_days_from_repeated_rows(self) -> None:
        for question, pair, unit in ((diary.WALK, EN, "km"), (diary.WEIGHT, WEIGHTS, "kg"),
                                    (diary.DURATION, HOURS, "h")):
            equal = (pair[0], pair[0].replace("Monday", "Tuesday"))
            self.checked(question, equal, equal, 14 if pair == EN else 4, unit=unit)
            self.refused(question, (*pair, pair[1]))
            self.refused(question, (*equal, "- Duplicate entry."))

    def test_051_generated_changes_cross_subjects_causes_forms_people_and_passage_edges(self) -> None:
        count = 0
        for question, rows, split, selected, total in generated_changes():
            with self.subTest(question=question, rows=rows, split=split):
                if total is None:
                    passages, raw = split_source(rows, split)
                    with self.assertRaises(TurnFailure) as caught:
                        evidence.passage_calculation(question, "sum", passages, surroundings=raw)
                    self.assertEqual(caught.exception.kind, FailureKind.AMBIGUOUS)
                    self.assertNotRegex(str(caught.exception), r"[\d=]")
                else:
                    self.checked(question, rows, selected, total, split=split)
                if len(selected) < 2:
                    self.vetoed(question, rows, 2, split=split)
                count += 1
        self.assertEqual(count, 4 * 3 * 2**4 * 6)
