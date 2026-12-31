"""Original indexed evidence must justify both the quantity and whose activity it is."""

from __future__ import annotations

import unittest
from collections.abc import Callable, Iterable, Iterator
from unittest.mock import patch

from lynx_core.document_parser import PASSAGE_CHARS
from lynx_core.measurement_context import SourceRecord
from lynx_core.record_selection import RecordScope, RowRole, row_role
from lynx_core.turn_types import FailureKind, TurnFailure, Verification
from tests import test_record_calculations as indexed
from tests import test_verified_records as verified


WALK = "In my notes, how much distance did I walk in total?"
TR_WALK = "Notlarımda yürüdüğüm toplam mesafe nedir?"
MONDAY = "Monday walking distance: 4 km"
TUESDAY = "Tuesday walking distance: 10 km"
PAIR = (MONDAY, TUESDAY)
TR_PAIR = ("Pazartesi yürüyüş mesafesi: 4 km", "Salı yürüyüş mesafesi: 10 km")
ROUTE = "Tuesday walking route length: 10 km"
DURATION = "In my notes, what is the total duration?"
WEIGHT = "In my notes, what is the total weight?"


class MeasurementContext(unittest.TestCase):
    assert_unresolved = verified.VerifiedRecords.assert_unresolved
    assert_verified = verified.VerifiedRecords.assert_verified

    def setUp(self) -> None:
        self.probe = indexed.RecordCalculations()

    def test_044_review_examples_use_both_search_engines_and_profile_types(self) -> None:
        mine = "Pazartesi 4 km yürüdüm."
        other = "Salı 10 km yürüdü."
        hours = ("Monday duration: 2 hours", "Tuesday duration: 3 hours")
        mass = ("Monday weight: 2 kg", "Tuesday weight: 3 kg")
        modes = set()
        for fts, session in self.probe.storage_modes():
            modes.add((fts, session is not None))
            for question, lines, value, inputs in (
                (WALK, PAIR, "14 km", PAIR),
                (TR_WALK, TR_PAIR, "14 km", TR_PAIR),
                (WALK, (*PAIR, "Tuesday's walk was cancelled."), "4 km", PAIR[:1]),
                (TR_WALK, (*TR_PAIR, "Salı yürüyüşü iptal edildi."), "4 km", TR_PAIR[:1]),
                (TR_WALK, (mine, other), "4 km", (mine,)),
                (TR_WALK, (other,), "", ()),
                (DURATION, hours, "5 h", hours),
                (DURATION, (hours[0], "Tuesday duration limit: 3 hours"), "", ()),
                (WEIGHT, mass, "5 kg", mass),
                (WEIGHT, (mass[0], "Tuesday maximum weight: 3 kg"), "", ()),
                (WALK, (MONDAY, "# To do", "Morning:", TUESDAY), "", ()),
                (WALK, (MONDAY, ROUTE), "", ()),
            ):
                with self.subTest(fts=fts, protected=session is not None, lines=lines):
                    result = self.probe.ask("\n".join(lines), question, fts=fts, session=session)
                    if value:
                        self.assert_verified(result, value, inputs)
                    else:
                        names = ("route.md", "route.md") if "# To do" in lines else ("route.md",)
                        self.assert_unresolved(result, *names)
        self.assertEqual(modes, {(True, True), (False, True), (True, False), (False, False)})

    def test_044_stored_text_controls_person_and_status_when_index_tokens_are_older(self) -> None:
        mine = "Pazartesi 4 km yürüdüm."
        rows = (mine, "Salı 10 km yürüdü.", "Çarşamba 8 km yürüdüm.", "Çarşamba yürüyüşü iptal edildi.")
        # Mirror the earlier vocabulary fixture. Leave stored passage text
        # and both real search routes intact.
        with patch("lynx_core.document_store.index_text", return_value="legacy vocabulary"):
            for fts, session in self.probe.storage_modes():
                with self.subTest(fts=fts, protected=session is not None):
                    out = self.probe.ask("\n".join(rows), TR_WALK, fts=fts, session=session)
                    self.assert_verified(out, "4 km", (mine,))
                    out = self.probe.ask(MONDAY + "\n" + ROUTE, WALK, fts=fts, session=session)
                    self.assert_unresolved(out, "route.md")

    def test_044_adjacent_statuses_cross_passages_and_keep_the_right_occurrence(self) -> None:
        for question, pair, annotations in (
            (WALK, PAIR, ("- Status: cancelled", "  * **Status:** canceled!", "• Status: cancelled",
                          "(Cancelled.)", "  + Cancelled.", "1. Status: cancelled", "Canceled.")),
            (TR_WALK, TR_PAIR, ("- Durum: iptal", "   • **Durum:** iptal edildi!", "(İptal edildi.)")),
        ):
            for annotation in annotations:
                with self.subTest(annotation=annotation):
                    body = "\n".join(pair).ljust(PASSAGE_CHARS - 1) + "\n" + annotation
                    out = self.probe.ask({"log.txt": body}, question, fts=False)
                    self.assert_verified(out, "4 km", pair[:1], names=("log.txt",))
        self.assert_unresolved(self.probe.ask(TUESDAY + "\n- Status: cancelled", WALK), "route.md")

    def test_044_a_fragment_of_a_status_cannot_exclude_an_exact_record(self) -> None:
        fragment = "Status: cancelled".ljust(PASSAGE_CHARS + 1)
        body = "\n".join(PAIR) + "\n" + fragment + "or postponed? Check the diary."
        out = self.probe.ask(body, WALK)
        self.assert_unresolved(out, "route.md")

    def test_044_a_day_and_activity_can_correct_an_earlier_row_outside_the_excerpt(self) -> None:
        gap = "Background information.\n" * 90
        for question, pair, correction in (
            (WALK, PAIR, "Monday’s walk was canceled."),
            (WALK, PAIR, "Correction: Monday's walk was cancelled!"),
            (WALK, PAIR, "Monday's walk got cancelled due to rain."),
            (WALK, PAIR, "Monday's walk was cancelled because she was ill."),
            (TR_WALK, TR_PAIR, "Pazartesi yürüyüşü iptal edildi."),
            (TR_WALK, TR_PAIR, "Pazartesi yürüyüşümü iptal ettim."),
        ):
            with self.subTest(correction=correction):
                body = "\n".join(pair) + "\n" + gap + correction
                self.assert_verified(self.probe.ask(body, question), "10 km", pair[1:])
        swimming = "Tuesday swimming distance: 2 km"
        rows = (*PAIR, swimming, "Tuesday’s walk was canceled.")
        out = self.probe.ask("\n".join(rows), "In my notes, what is my total distance?")
        self.assert_verified(out, "6 km", (MONDAY, swimming))
        self.assert_verified(self.probe.ask("\n".join(rows), WALK), "4 km", PAIR[:1])
        body = "\n".join((*PAIR, swimming, "Tuesday was cancelled."))
        self.assert_unresolved(self.probe.ask(body, WALK), "route.md")

    def test_044_uncertain_annotations_and_ambiguous_targets_never_leave_a_subtotal(self) -> None:
        for question, pair, notes in (
            (WALK, PAIR, ("Not yet completed.", "Estimate only.", "(estimated)", "Cancelled?",
                          "  - **Status:** not yet completed", "Status: unclear", "Incomplete.",
                          "- [ ] Status: cancelled", "Not sure.", "I did not complete it.",
                          "Only a plan.", "The walk was cancelled.",
                          "Status: cancelled\nStatus: completed")),
            (TR_WALK, TR_PAIR, ("Henüz tamamlanmadı.", "Sadece tahmin.", "[tahmini]",
                               "- Durum: belirsiz", "Sadece plan.", "Yürüyüş iptal edildi.")),
        ):
            for note in notes:
                with self.subTest(note=note):
                    out = self.probe.ask("\n".join((*pair, note)), question)
                    self.assert_unresolved(out, "route.md")
        same_day = ("Monday morning walk: 6 km", "Monday evening walk: 7 km")
        out = self.probe.ask("\n".join((*same_day, "Monday's walk was cancelled.")), WALK)
        self.assert_unresolved(out, "route.md")
        for missing in ("Tuesday walking distance: estimated", "Tuesday walking distance: completed",
                        "Tuesday's walk was unfinished."):
            with self.subTest(missing=missing):
                out = self.probe.ask(MONDAY + "\n" + missing, WALK)
                self.assert_unresolved(out, "route.md")

    def test_044_unrelated_activities_prose_and_files_cannot_retract_a_walk(self) -> None:
        for note in ("Wednesday swim: cancelled", "Tuesday's meeting was cancelled.",
                     "The bus was cancelled.", "Tuesday swimming distance: 3 km\n- Status: cancelled",
                     "Status: completed", "Tuesday running duration: 2 h\n(estimated)"):
            with self.subTest(note=note):
                out = self.probe.ask("\n".join((*PAIR, note)), WALK)
                self.assert_verified(out, "14 km", PAIR)
        docs = {"a.md": "\n".join(PAIR), "b.md": "- Status: cancelled\nWednesday swim: cancelled"}
        self.assert_verified(self.probe.ask(docs, WALK), "14 km", PAIR, names=("a.md",))

    def test_044_turkish_verb_person_survives_reversal_names_and_separate_files(self) -> None:
        for verb, first, third in (
            ("yürüdüğüm", "yürüdüm", "yürüdü"), ("koştuğum", "koştum", "koştu"),
            ("yüzdüğüm", "yüzdüm", "yüzdü"), ("sürdüğüm", "sürdüm", "sürdü"),
        ):
            question = f"Notlarımda {verb} toplam mesafe nedir?"
            mine = f"Pazartesi 7 km {first}."
            second = f"SALI 13 KM {first.upper()}."
            other = f"Salı 13 km {third}."
            named = f"SALI DENİZ 13 KM {third.upper()}."
            with self.subTest(verb=verb):
                self.assert_verified(self.probe.ask(second + "\n" + mine, question),
                                     "20 km", (second, mine))
                self.assert_verified(self.probe.ask(named + "\n" + mine, question),
                                     "7 km", (mine,))
                self.assert_unresolved(self.probe.ask(other, question, fts=False), "route.md")
                out = self.probe.ask({"a.txt": other, "b.md": mine}, question, fts=False)
                self.assert_verified(out, "7 km", (mine,), names=("a.txt", "b.md"))
        ascii_rows = ("Pazartesi 7 km yurudum.", "Sali 13 km yurudu.")
        self.assert_verified(self.probe.ask("\n".join(ascii_rows), TR_WALK), "7 km", ascii_rows[:1])

    def test_044_source_ownership_personal_group_and_everyone_are_distinct(self) -> None:
        rows = ("On Monday I walked 4 km.", "On Tuesday she walked 10 km.")
        body = "\n".join(rows)
        self.assert_verified(self.probe.ask(body, WALK), "4 km", rows[:1])
        personal = "In my notes, can you calculate my total walking distance?"
        self.assert_verified(self.probe.ask(body, personal), "4 km", rows[:1])
        for question in ("In my notes, what is the total walking distance for everyone?",
                         "In my notes, what is the total walking distance?"):
            self.assert_verified(self.probe.ask(body, question), "14 km", rows)
        together = "On Tuesday we walked 10 km."
        self.assert_unresolved(self.probe.ask(MONDAY + "\n" + together, WALK), "route.md")
        self.assert_verified(self.probe.ask(together, "In my notes, how far did we walk in total?"),
                             "10 km", (together,))
        mixed = ("Pazartesi 4 km yürüdüm.", "Salı 10 km yürüdü.")
        out = self.probe.ask("\n".join(mixed), "Notlarımda herkesin yürüdüğü toplam mesafe nedir?")
        self.assert_verified(out, "14 km", mixed)
        self.assert_verified(self.probe.ask(mixed[0] + "\n" + TR_PAIR[1], TR_WALK),
                             "14 km", (mixed[0], TR_PAIR[1]))
        self.assert_unresolved(self.probe.ask("Salı ben 10 km yürüdü.", TR_WALK), "route.md")

    def test_044_the_actor_of_a_correction_can_disambiguate_two_walks_on_the_same_day(self) -> None:
        mine = "On Tuesday I walked 6 km."
        other = "On Tuesday she walked 2 km."
        for order in ((mine, other), (other, mine)):
            with self.subTest(order=order):
                body = "\n".join((MONDAY, *order)) + "\n"
                self.assert_unresolved(self.probe.ask(body + "Tuesday's walk was cancelled.", WALK),
                                       "route.md")
                self.assert_verified(self.probe.ask(body + "My Tuesday walk was cancelled.", WALK),
                                     "4 km", (MONDAY,))
                self.assert_verified(self.probe.ask(body + "Her Tuesday walk was cancelled.", WALK),
                                     "10 km", (MONDAY, mine))
        for qualifier in ("# Our walks", "Actor: Deniz", "Kişi: başka biri", "Author: Alex\n# Completed"):
            with self.subTest(qualifier=qualifier):
                self.assert_unresolved(self.probe.ask(qualifier + "\n" + TUESDAY, WALK), "route.md")

    def test_044_bounds_apply_to_field_names_and_both_sides_of_time_and_mass_values(self) -> None:
        for field, unit in (("duration", "hours"), ("time", "h"), ("weight", "kg"), ("mass", "kg")):
            first = f"Monday {field}: 2 {unit}"
            question = f"In my notes, what is the total {field}?"
            for tail in (f"maximum {field}: 3 {unit}", f"minimum {field}: 3 {unit}",
                         f"{field} limit: 3 {unit}", f"{field} cap: 3 {unit}",
                         f"{field} threshold: 3 {unit}", f"upper bound on {field}: 3 {unit}",
                         f"{field}: at most 3 {unit}", f"{field}: 3 {unit} or less"):
                with self.subTest(tail=tail):
                    self.assert_unresolved(self.probe.ask(first + "\nTuesday " + tail, question),
                                           "route.md")
        for field, unit, label in (
            ("süre", "saat", "süre sınırı"), ("süre", "saat", "azami süre"),
            ("ağırlık", "kg", "asgari ağırlık"), ("ağırlık", "kg", "ağırlık üst sınırı"),
            ("kütle", "kg", "kütle eşiği"), ("zaman", "saat", "zaman limiti"),
        ):
            with self.subTest(label=label):
                body = f"Pazartesi {field}: 2 {unit}\nSalı {label}: 3 {unit}"
                self.assert_unresolved(self.probe.ask(body, f"Notlarımda toplam {field} nedir?"),
                                       "route.md")
        for annotation in ("Upper bound only.", "Maximum.", "Estimated value.", "(Üst sınır.)"):
            with self.subTest(annotation=annotation):
                body = f"Monday weight: 2 kg\nTuesday weight: 3 kg\n{annotation}"
                self.assert_unresolved(self.probe.ask(body, WEIGHT), "route.md")
        self.assert_unresolved(self.probe.ask("Monday duration: 2 h\nTuesday duration limit", DURATION),
                               "route.md")

    def test_044_exact_units_custom_labels_products_and_dimensions_still_verify(self) -> None:
        for question, rows, result, operation in (
            (DURATION, ("Monday duration: 2 min", "Tuesday duration: 3 min"), "5 min", "sum"),
            ("Notlarımda toplam süre nedir?", ("Pazartesi süre: 2 saat", "Salı süre: 3 saat"), "5 h", "sum"),
            ("Notlarımda toplam ağırlık nedir?", ("Pazartesi ağırlık: 2 kg", "Salı ağırlık: 3 kg"), "5 kg", "sum"),
            ("Find total harvest in my notes.", ("North harvest: 8 kg", "South harvest: 7 kg"), "15 kg", "sum"),
            ("In my notes, calculate the area of Panel D in mm².",
             ("Panel D: width 3 cm, height 7 cm.",), "2100 mm²", "area"),
            ("Find the boxes and screws per box in my notes. Calculate total screws.",
             ("Workshop requires 6 boxes.", "Each box holds 9 screws."), "54", "product"),
        ):
            with self.subTest(question=question):
                out = self.probe.ask("\n".join(rows), question, fts=False)
                self.assert_verified(out, result, rows, (operation,))

    def test_044_mixed_subheadings_preserve_parents_until_a_sibling_or_end(self) -> None:
        gap = "Background information.\n" * 51
        for heading in ("# To do\nMorning:", "To do:\nNotes:", "# Rough estimates\nNotes:",
                        "# To do\n## Trips\n  - Morning:", "# Yapılacaklar\nSabah:",
                        "# Tahminler\n- Notlar:", "Yapılacaklar:\n## Morning\nNotes:",
                        "# To do\n## Morning\nEnd of section", "To do:\n# Morning", "# To do\n- # Morning",
                        "# Rough estimates\nEnd of plans"):
            with self.subTest(heading=heading):
                out = self.probe.ask(MONDAY + "\n" + heading + "\n" + gap + TUESDAY, WALK)
                self.assert_unresolved(out, "route.md", "route.md")
        for end in ("# Completed", "End of plans"):
            with self.subTest(end=end):
                body = f"{MONDAY}\n# To do\nNotes:\n{end}\n{TUESDAY}"
                self.assert_verified(self.probe.ask(body, WALK), "14 km", PAIR,
                                     names=("route.md", "route.md"))
        files = {"a.md": "# To do\nMorning:\nCheck the forecast.", "b.md": TUESDAY}
        self.assert_verified(self.probe.ask(files, WALK), "10 km", (TUESDAY,), names=("b.md",))
        prefix = TR_PAIR[0] + "\n# Yapılacaklar\nSabah:\n- Notlar:\n"
        self.assert_unresolved(self.probe.ask(prefix + TR_PAIR[1], TR_WALK), "route.md", "route.md")
        actual = self.probe.ask(prefix + "# Tamamlananlar\n" + TR_PAIR[1], TR_WALK)
        self.assert_verified(actual, "14 km", TR_PAIR, names=("route.md", "route.md"))

    def test_044_route_length_needs_completion_and_must_belong_to_the_activity(self) -> None:
        for source in (ROUTE, MONDAY + "\n" + ROUTE, {"a.md": MONDAY, "b.md": ROUTE},
                       MONDAY + "\nTuesday walking trail length: 10 km"):
            with self.subTest(source=source):
                self.assert_unresolved(self.probe.ask(source, WALK))
        turkish = TR_PAIR[0] + "\nSalı yürüyüş rotası uzunluğu: 10 km"
        self.assert_unresolved(self.probe.ask(turkish, TR_WALK), "route.md")
        for unrelated in ("Tuesday driving route length: 10 km", "Tuesday shelf length: 10 cm",
                          "Tuesday walking duration: about 2 hours"):
            with self.subTest(unrelated=unrelated):
                self.assert_verified(self.probe.ask(MONDAY + "\n" + unrelated, WALK),
                                     "4 km", (MONDAY,))
        walked = "Tuesday: I walked the entire 10 km route."
        self.assert_verified(self.probe.ask(MONDAY + "\n" + walked, WALK), "14 km", (MONDAY, walked))
        turkish_walk = "Salı 10 km’lik rotayı yürüdüm."
        self.assert_verified(self.probe.ask(TR_PAIR[0] + "\n" + turkish_walk, TR_WALK),
                             "14 km", (TR_PAIR[0], turkish_walk))
        length = "In my notes, what is the total walking route length?"
        self.assert_verified(self.probe.ask(ROUTE, length), "10 km", (ROUTE,))

    def test_044_inventory_vetoes_a_selector_that_claims_all_numbers_are_measurements(self) -> None:
        def faulty(
            records: Iterable[SourceRecord], scope: RecordScope | None,
            matches: Callable[[SourceRecord], bool], classify: Callable[[str], RowRole],
        ) -> Iterator[tuple[SourceRecord, RowRole]]:
            return ((item, classify(item.text)) for item in records
                    if matches(item) and any(c.isdigit() for c in item.text))

        for question, rows, suspect in (
            (WALK, (*PAIR, "Tuesday’s walk was cancelled."), TUESDAY),
            (TR_WALK, (TR_PAIR[0], "Salı 10 km yürüdü."), "Salı 10 km yürüdü."),
            (DURATION, ("Monday duration: 2 hours", "Tuesday duration cap: 3 hours"),
             "Tuesday duration cap: 3 hours"),
            (WALK, (MONDAY, "# To do", "Notes:", TUESDAY), TUESDAY),
            (WALK, (MONDAY, ROUTE), ROUTE),
        ):
            with (self.subTest(rows=rows),
                  patch("lynx_core.evidence.contextual_records", side_effect=faulty),
                  patch("lynx_core.evidence.row_role", return_value=RowRole.MEASUREMENT),
                  patch("lynx_core.tool_execution.row_role", wraps=row_role) as audit,
                  patch("lynx_core.tool_execution.calculate", side_effect=AssertionError) as calculator):
                out = self.probe.ask("\n".join(rows), question)
                audit.assert_any_call(suspect)
                calculator.assert_not_called()
                self.assert_unresolved(out)

    def test_044_unranked_scan_finds_a_route_omitted_entirely_by_the_selector(self) -> None:
        original = RecordScope.matches
        for fts in (True, False):
            with (self.subTest(fts=fts),
                  patch.object(RecordScope, "matches", lambda scope, row: row != ROUTE and original(scope, row)),
                  patch("lynx_core.tool_execution.row_role", wraps=row_role) as audit,
                  patch("lynx_core.tool_execution.calculate", side_effect=AssertionError) as calculator):
                out = self.probe.ask({"left.md": MONDAY, "right.md": ROUTE}, WALK, fts=fts)
                audit.assert_any_call(ROUTE)
                calculator.assert_not_called()
                self.assert_unresolved(out, "left.md")

    def test_044_the_right_unit_cannot_certify_a_different_field(self) -> None:
        for question, rows in (
            (DURATION, ("Monday duration: 2 hours", "Tuesday allocation: 3 hours")),
            (WEIGHT, ("Monday weight: 2 kg", "Tuesday allowance: 3 kg")),
        ):
            with (self.subTest(question=question),
                  patch.object(RecordScope, "matches", return_value=True),
                  patch("lynx_core.evidence.row_role", return_value=RowRole.MEASUREMENT),
                  patch("lynx_core.tool_execution.row_role", wraps=row_role) as audit,
                  patch("lynx_core.tool_execution.calculate", side_effect=AssertionError) as calculator):
                out = self.probe.ask("\n".join(rows), question)
                audit.assert_any_call(rows[1])
                calculator.assert_not_called()
                self.assert_unresolved(out, "route.md")

    def test_044_corrections_precede_daily_grouping_and_follow_up_and_preserve_revocation(self) -> None:
        question = "In my notes, what is my average distance per day in meters, then add 2 m."
        drive, last = "Monday driving distance: 6 km", "Wednesday walking distance: 12 km"
        body = "\n".join((MONDAY, drive, TUESDAY, last, "Tuesday's walk was cancelled."))
        out = self.probe.ask(body, question)
        self.assert_verified(out, "11002 m", (MONDAY, drive, last),
                             ("sum by day", "mean", "convert km → m", "add 2 m"))
        self.assertIn("Monday 10 km", out.answer)
        self.assertNotIn("Tuesday", out.answer)
        with self.assertRaises(TurnFailure) as changed:
            self.probe.ask(body, question, change="route.md")
        self.assertEqual(changed.exception.kind, FailureKind.STALE)
        report = self.probe.turn.report()
        self.assertFalse(report.citations or report.successful_tools)
        self.assertNotEqual(report.answer_verification, Verification.VERIFIED)
        self.assertFalse(any(step.inputs or step.operations or "=" in step.detail for step in report.results))
