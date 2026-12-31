"""Synthetic indexed-record turns. The shared fixture rejects all inference and lookups."""

from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import patch

from lynx_core import evidence
from lynx_core.document_parser import PASSAGE_CHARS
from lynx_core.record_selection import RecordScope, RowRole, row_role
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, TurnOutput, Verification
from tests import test_record_calculations as record_cases


WALK = "In my notes, how much distance did I walk in total?"
TR_WALK = "Notlarımda yürüdüğüm toplam mesafe nedir?"
TOTAL = "In my notes, what is the total distance?"
DAILY = "In my notes, what is my average distance per day?"
MONDAY = "Monday walking distance: 4 km"
TUESDAY = "Tuesday walking distance: "
TR_MONDAY = "Pazartesi yürüyüş mesafesi: 4 km"
TR_TUESDAY = "Salı yürüyüş mesafesi: "


class VerifiedRecords(unittest.TestCase):
    def setUp(self) -> None:
        self.probe = record_cases.RecordCalculations()

    def assert_unresolved(self, result: TurnOutput, *names: str) -> None:
        report = result.report
        self.assertTrue(report.clarification, result.answer)
        self.assertIn("?", result.answer)
        self.assertNotRegex(result.answer, r"\d|=")
        self.assertNotEqual(report.answer_verification, Verification.VERIFIED)
        self.assertFalse({Tool.CALCULATOR, Tool.VERIFY} & report.successful_tools)
        self.assertFalse(any(step.inputs or step.operations for step in report.results))
        for step in report.results:
            self.assertNotIn("=", step.detail)
            if step.tool != Tool.READ:
                self.assertNotEqual(step.verification, Verification.VERIFIED)
        self.assertEqual(bool(report.citations), Tool.READ in report.successful_tools)
        if names:
            self.assertEqual(report.successful_tools, {Tool.SEARCH, Tool.READ})
            self.assertEqual(report.results[1].verification, Verification.VERIFIED)
            self.assertCountEqual([c.filename for c in report.citations], names)
        for citation in report.citations:
            self.assertEqual(citation.turn_id, report.turn_id)
            self.assertIs(report.lookup(citation.handle), citation)

    def assert_verified(
        self, result: TurnOutput, value: str, rows: tuple[str, ...],
        operations: tuple[str, ...] = ("sum",), names: tuple[str, ...] = ("route.md",),
    ) -> None:
        report = result.report
        self.assertFalse(report.clarification, result.answer)
        self.assertEqual(report.answer_verification, Verification.VERIFIED)
        self.assertIn(f"= {value}\n", result.answer)
        tools = [Tool.SEARCH, Tool.READ, Tool.CALCULATOR, Tool.VERIFY]
        self.assertEqual([step.tool for step in report.results], tools)
        self.assertEqual(report.successful_tools, set(tools))
        _, read, calculation, check = report.results
        self.assertEqual(read.verification, Verification.VERIFIED)
        self.assertEqual(calculation.inputs, rows)
        self.assertEqual(calculation.operations, operations)
        self.assertEqual(check.verification, Verification.VERIFIED)
        self.assertTrue(check.covers_question)
        self.assertCountEqual([c.filename for c in report.citations], names)
        self.assertEqual(len({c.passage_id for c in report.citations}), len(names))
        for citation in report.citations:
            self.assertEqual(citation.turn_id, report.turn_id)
            self.assertIs(report.lookup(citation.handle), citation)

    def test_043_review_bounds_and_estimates_across_storage_modes(self) -> None:
        english = (
            "under", "over", "up to", "almost", "less than", "more than", "nearly",
            "just shy of", "a little over", "somewhere around",
        )
        pairs = [(WALK, MONDAY, TUESDAY + word + " 10 km") for word in english]
        pairs.extend((TR_WALK, TR_MONDAY, TR_TUESDAY + word + " 10 km")
                     for word in ("neredeyse", "yaklaşık", "aşağı yukarı"))
        pairs.extend([
            (TR_WALK, TR_MONDAY, TR_TUESDAY + "10 km'den az"),
            (TR_WALK, TR_MONDAY, TR_TUESDAY + "10 km'den fazla"),
            (WALK, MONDAY, TUESDAY + "10 km (give or take)"),
        ])
        for fts, session in self.probe.storage_modes():
            for question, actual, uncertain in pairs:
                with self.subTest(fts=fts, protected=bool(session), uncertain=uncertain):
                    out = self.probe.ask(actual + "\n" + uncertain, question, fts=fts, session=session)
                    self.assert_unresolved(out, "route.md")

    def test_043_completed_records_and_explicit_goals_select_only_actuals(self) -> None:
        seven = "Monday walking distance: 7 km"
        thirteen = TUESDAY + "13 km"
        plain = TUESDAY + "10 km"
        turkish = TR_TUESDAY + "10 km"
        for fts, session in self.probe.storage_modes():
            for question, rows, value, selected in (
                (WALK, (MONDAY, plain), "14 km", (MONDAY, plain)),
                (TR_WALK, (TR_MONDAY, turkish), "14 km", (TR_MONDAY, turkish)),
                (WALK, (thirteen, seven), "20 km", (thirteen, seven)),
                (WALK, (MONDAY, "Tuesday walking distance goal: 10 km"), "4 km", (MONDAY,)),
                (WALK, (MONDAY, "Tuesday walking distance target: 10 km"), "4 km", (MONDAY,)),
                (TR_WALK, (TR_MONDAY, "Salı yürüyüş mesafesi hedefi: 10 km"), "4 km", (TR_MONDAY,)),
                (WALK, ("Tuesday walking distance goal: 13 km", seven), "7 km", (seven,)),
                (WALK, (MONDAY, "Tuesday walking distance (to do): 10 km"), "4 km", (MONDAY,)),
                (WALK, ("Tuesday walking distance (to do): 13 km", seven), "7 km", (seven,)),
            ):
                with self.subTest(fts=fts, protected=bool(session), rows=rows):
                    out = self.probe.ask("\n".join(rows), question, fts=fts, session=session)
                    self.assert_verified(out, value, selected)

    def test_043_single_record_file_boundaries_order_and_changed_values(self) -> None:
        seven = "Monday walking distance: 7 km"
        for fts, session in self.probe.storage_modes():
            for question, body, names in (
                (WALK, TUESDAY + "under 10 km", ("route.md",)),
                (WALK, {"mon.md": MONDAY, "tue.md": TUESDAY + "under 10 km"}, ("mon.md", "tue.md")),
                (WALK, {"mon.md": MONDAY, "tue.md": TUESDAY + "almost 10 km"}, ("mon.md", "tue.md")),
                (WALK, TUESDAY + "under 13 km\n" + seven, ("route.md",)),
                (WALK, TUESDAY + "almost 13 km\n" + seven, ("route.md",)),
                (TR_WALK, TR_TUESDAY + "neredeyse 13 km\nPazartesi yürüyüş mesafesi: 7 km", ("route.md",)),
                (WALK, "Tuesday walking distance (to do): 10 km", ()),
                (WALK, MONDAY + "\nTuesday walking distance goal (done): 10 km", ("route.md",)),
                (TR_WALK, TR_MONDAY + "\nSalı yürüyüş mesafesi hedefim gerçekleşti: 10 km", ("route.md",)),
                (WALK, MONDAY + "\n# To do\n" + TUESDAY + "10 km", ("route.md", "route.md")),
                (WALK, MONDAY + "\n# Rough estimates\n" + TUESDAY + "10 km", ("route.md", "route.md")),
            ):
                with self.subTest(fts=fts, protected=bool(session), body=body):
                    out = self.probe.ask(body, question, fts=fts, session=session)
                    self.assert_unresolved(out, *names)

    def test_043_modifiers_must_be_understood_on_either_side_of_the_value(self) -> None:
        for value in (
            "at most 8 km", "at least 8 km", "no fewer than 8 km", "a shade below 8 km",
            "≤8 km", "≥ 8 km", ">8 km", "< 8 km", "8+ km", "8 km+", "8 km or so",
            "8 km at best", "8 km maximum", "8 km (ballpark)", "8 km-ish", "8 km, I think",
            "give or take 8 km", "8 km, give or take", "pushing 8 km", "a smidge past 8 km",
            "8 km (awaiting sign-off)", "in the vicinity of 8 km", "8 km on paper",
        ):
            with self.subTest(value=value):
                self.assert_unresolved(self.probe.ask(MONDAY + "\n" + TUESDAY + value, WALK), "route.md")
        for value in (
            "NEREDEYSE 8 km", "HEMEN HEMEN 8 km", "en az 8 km", "en çok 8 km",
            "aşağı yukarı 8 km", "8 km civarında", "8 km’ye yakın", "8 km’den fazla",
            "8 km'nin altında", "takriben 8 km", "8 km kadar", "8 km olabilir",
        ):
            with self.subTest(value=value):
                body = TR_MONDAY + "\n" + TR_TUESDAY + value
                self.assert_unresolved(self.probe.ask(body, TR_WALK, fts=False), "route.md")

    def test_043_intent_or_achieving_a_target_does_not_establish_the_distance(self) -> None:
        for row in (
            "Tuesday walking distance goal reached: 8 km",
            "Tuesday walking distance goal: 8 km (exceeded)",
            "Tuesday walking distance: 8 km goal ✓",
            "Tuesday walking distance: 8 km (task completed)",
            "Tuesday walking distance (to do?): 8 km",
            "Tuesday walking distance: 8 km (should have)",
            "Tuesday: I may have walked 8 km.",
            "Tuesday: I was supposed to walk 8 km.",
            "Tuesday: walk 8 km",
            "Tuesday: walk exactly 8 km",
            "I walked almost eight kilometers on Tuesday.",
            "- [x] Tuesday walking distance goal: 8 km",
            "Tuesday walking distance: 8 km (status pending)",
            "Tuesday walking distance (from memory): 8 km",
            "# Completed\nTuesday walking distance goal: 8 km",
        ):
            with self.subTest(row=row):
                self.assert_unresolved(self.probe.ask(MONDAY + "\n" + row, WALK))
        for row in (
            "Salı yürüyüş mesafesi hedefime ulaştım: 8 km",
            "Salı yürüyüş mesafesi: 8 km (hedef aşıldı)",
            "Salı yürüyüş mesafesi: 8 km (doğrulanacak)",
            "Salı 8 km yürüdüm sanırım",
        ):
            with self.subTest(row=row):
                self.assert_unresolved(self.probe.ask(TR_MONDAY + "\n" + row, TR_WALK))

    def test_043_qualifying_sections_survive_unranked_passages_and_end_at_siblings(self) -> None:
        background = "Background information.\n" * 50
        measured = TUESDAY + "10 km"
        for heading in ("(To do)", "[planned]", "(Estimates)", "Tahminler:"):
            with self.subTest(standalone=heading):
                self.assert_unresolved(self.probe.ask(heading + "\n" + measured, WALK), "route.md")
        for heading in ("# To do", "Rough estimates:", "# Ballpark figures", "# Week 2 estimates",
                        "# Yapılacaklar", "# Tahminler"):
            with self.subTest(heading=heading):
                prefix = MONDAY + "\n" + heading + "\n" + background
                out = self.probe.ask(prefix + "## Trips\n" + measured, WALK)
                self.assert_unresolved(out, "route.md", "route.md")
                actual = self.probe.ask(prefix + "# Completed\n" + measured, WALK, fts=False)
                self.assert_verified(actual, "14 km", (MONDAY, measured), names=("route.md", "route.md"))

    def test_043_passage_edges_cannot_turn_part_of_a_line_into_an_exact_measurement(self) -> None:
        for row in (TUESDAY + "10 km" + " " * PASSAGE_CHARS + "(give or take)",
                    "An estimate of " + " " * PASSAGE_CHARS + TUESDAY + "10 km"):
            with self.subTest(prefix=row[:32]):
                self.assert_unresolved(self.probe.ask(MONDAY + "\n" + row, WALK))

    def test_043_trailing_status_can_be_in_the_next_passage_but_not_another_file(self) -> None:
        row = (TUESDAY + "10 km").ljust(PASSAGE_CHARS - 1)
        for annotation in ("(give or take)", "(to be confirmed)", "[ballpark]", "Give or take.",
                           "Status: awaiting confirmation"):
            with self.subTest(annotation=annotation):
                self.assert_unresolved(self.probe.ask(row + "\n" + annotation, WALK), "route.md")
        goal = "Tuesday walking distance goal: 10 km\n(done)"
        self.assert_unresolved(self.probe.ask(MONDAY + "\n" + goal, WALK), "route.md")
        files = {"route.md": MONDAY, "weather.md": "(estimated)\nTemperature: 20 °C"}
        self.assert_verified(self.probe.ask(files, WALK), "4 km", (MONDAY,))

    def test_043_separate_status_can_invalidate_an_excluded_goal(self) -> None:
        # The goal and status are in an unranked file, in separate passages.
        # Only the independent inventory sees that the exclusion is unsafe.
        for question, actual, goal, statuses in (
            (WALK, MONDAY, "Tuesday walking distance goal: 10 km", ("Status: done", "Goal reached.")),
            (TR_WALK, TR_MONDAY, "Salı yürüyüş mesafesi hedefi: 10 km",
             ("Durum: tamamlandı", "Hedefim gerçekleşti.")),
        ):
            files = {"route.md": actual, "plans.md": goal}
            self.assert_verified(self.probe.ask(files, question), "4 km", (actual,))
            for status in statuses:
                with self.subTest(status=status):
                    files["plans.md"] = goal.ljust(PASSAGE_CHARS - 1) + "\n" + status
                    out = self.probe.ask(files, question, fts=False)
                    self.assert_unresolved(out, "route.md")

    def test_043_scope_filters_precede_uncertainty_and_do_not_hide_a_plausible_operand(self) -> None:
        files = {
            "route.md": MONDAY + "\nReminder: buy milk.\n# To do\nCheck the weather.",
            "road.md": "# Rough estimates\nTuesday: under 10 km driving",
            "time.md": "Tuesday walking duration: about 2 hours",
            "swim.md": "Wednesday swimming distance: 12 km (give or take)",
        }
        self.assert_verified(self.probe.ask(files, WALK), "4 km", (MONDAY,))
        files["other.md"] = "Tuesday distance: approaching 10 km"
        self.assert_unresolved(self.probe.ask(files, WALK, fts=False))
        self.assert_verified(self.probe.ask(files, "In route.md, what is the total walking distance?"),
                             "4 km", (MONDAY,))

    def test_043_neutral_heading_and_unrelated_prose_do_not_supply_operands_or_citations(self) -> None:
        body = "# Walking log\nMonday: I almost forgot my walking shoes.\n" + "Background information.\n" * 50
        actual = "Tuesday: I walked a distance of 10 km."
        out = self.probe.ask(body + "## Completed\n" + actual, "In my notes, how far did I walk in total?")
        self.assert_verified(out, "10 km", (actual,))
        files = {"route.md": MONDAY, "diary.md": "Tuesday: under the weather.\nWednesday: almost missed the bus."}
        self.assert_verified(self.probe.ask(files, WALK), "4 km", (MONDAY,))
        for entry in ("Tuesday: under ten kilometres", "Tuesday: not recorded", "Tuesday: at least 5"):
            with self.subTest(entry=entry):
                files["diary.md"] = entry
                self.assert_unresolved(self.probe.ask(files, WALK), "route.md")
        self.assert_unresolved(self.probe.ask(MONDAY + "\nOn Tuesday I walked a little further.", WALK),
                               "route.md")

    def test_043_blank_value_and_unknown_participle_are_not_evidence_for_a_total(self) -> None:
        self.assert_unresolved(self.probe.ask("Harvest: 5 kg\nHarvest:", "Find total harvest in my notes."),
                               "route.md")
        self.assert_unresolved(self.probe.ask(MONDAY + "\nApproaching: 10 km", TOTAL), "route.md")
        self.assert_verified(self.probe.ask(MONDAY + "\nMeeting: 30 min", TOTAL), "4 km", (MONDAY,))

    def test_043_decimal_statements_and_suffixes_preserve_original_text(self) -> None:
        for question, first, second in (
            (WALK, "On Monday I walked exactly 4.5 km.", "Tuesday: 9.5 kilometers walking (recorded)."),
            (WALK, "Monday’s walking distance — 4 km", "Tuesday: I have walked 10 km."),
            (WALK, "I walked for 4 km on Monday.", "Tuesday morning: 10 km walked."),
            (TR_WALK, "PAZARTESİ günü tam 4,5 km yürüdüm.", "Salı: 9,5 kilometre yürüyüş"),
            (TR_WALK, "Pazartesi sabahı 4 km yürüyüş yaptım.", "Salı akşamı 10 km yürüdüm."),
            (TR_WALK, "Pazartesi yuruyus mesafesi: 4 km", "SALI YÜRÜYÜŞ MESAFESİ: 10 KM"),
        ):
            with self.subTest(first=first):
                out = self.probe.ask(first + "\n" + second, question)
                self.assert_verified(out, "14 km", (first, second))

    def test_043_day_range_and_follow_up_require_every_exact_operand(self) -> None:
        question = "In my notes, find total walking distance Monday through Wednesday in meters, then add 2 m."
        middle = TUESDAY + "10 km"
        last = "Wednesday: 2 km walking"
        rows = [last, MONDAY, "Thursday walking distance: under 9 km", "Tuesday: almost 3 km swimming"]
        self.assert_verified(self.probe.ask("\n".join([*rows, middle]), question),
                             "16002 m", (MONDAY, middle, last), ("sum", "convert km → m", "add 2 m"))
        for value in ("under 10 km", "10 km (minimum)", "roughly 10 km"):
            with self.subTest(value=value):
                out = self.probe.ask("\n".join([TUESDAY + value, *rows]), question, fts=False)
                self.assert_unresolved(out, "route.md")

    def test_043_earlier_controls_and_overlapping_summaries(self) -> None:
        pair = ("Walking distance: 4 km", "Swimming distance: 2 km")
        short = ("Walking: 4 km", "Swimming: 2 km")
        trips = ("Monday walking distance: 8 km", "Monday driving distance: 16 km", TUESDAY + "6 km")
        suffix = ("Monday: 12 km walking", "Tuesday: 3 km driving", "Wednesday walking distance: 4 km")
        turkish = (TR_MONDAY, "Salı: 7 km yürüyüş")
        for rows, question, value, selected, operations in (
            (pair, TOTAL, "6 km", pair, ("sum",)),
            (short, TOTAL, "6 km", short, ("sum",)),
            (trips, DAILY, "15 km", trips, ("sum by day", "mean")),
            (suffix, "In my notes, what is the total walking distance?", "16 km", suffix[::2], ("sum",)),
            (turkish, "Notlarımda toplam yürüyüş mesafesi nedir?", "11 km", turkish, ("sum",)),
            (("Salı yürüyüş mesafesi hedefi: 9 km", "Pazartesi yürüyüş mesafesi: 3 km"),
             TR_WALK, "3 km", ("Pazartesi yürüyüş mesafesi: 3 km",), ("sum",)),
        ):
            with self.subTest(rows=rows):
                out = self.probe.ask("\n".join(rows), question)
                self.assert_verified(out, value, selected, operations)
        for rows, question in (
            ((*pair, "Combined distance: 6 km"), TOTAL),
            ((*pair, "Overall distance: 6 km"), TOTAL),
            ((*pair, "Total distance: 6 km"), TOTAL),
            (("Combined distance: 14 km", "Swimming distance: 9 km", "Walking distance: 5 km"), TOTAL),
            ((*trips[:2], "Monday combined distance: 24 km", trips[2]), DAILY),
            ((TUESDAY + "7 km", "Monday combined distance: 15 km",
              "Monday walking distance: 5 km", "Monday driving distance: 10 km"), DAILY),
        ):
            with self.subTest(rows=rows):
                self.assert_unresolved(self.probe.ask("\n".join(rows), question, fts=False), "route.md")

    def test_043_named_dimensions_and_observation_arithmetic_retain_their_own_checks(self) -> None:
        question = "In my notes, calculate the area of Panel C in mm²."
        panel = "Panel C: width 25 cm, height 4 cm."
        other = "Panel B: width 32 cm, height 6 cm (estimate)"
        self.assert_verified(self.probe.ask(other + "\n" + panel, question),
                             "10000 mm²", (panel,), ("area",))
        self.assert_unresolved(self.probe.ask(panel + " Give or take.", question), "route.md")
        rows = ("Average distance: 5 km", "Trail distance: 7 km")
        out = self.probe.ask("\n".join(rows), "Find the average distance in my notes.")
        self.assertIn("= 6 km", out.answer)
        self.assertEqual(out.report.results[2].inputs, rows)
        self.assertEqual(out.report.results[-1].verification, Verification.VERIFIED)
        self.assertFalse(out.report.results[-1].covers_question)
        self.assertEqual(out.report.answer_verification, Verification.INCONCLUSIVE)

    def test_043_inventory_rejects_selector_omissions_and_false_positives(self) -> None:
        original = RecordScope.matches
        suspect = "Tuesday walking distance: a touch short of 10 km"
        files = {"left.md": MONDAY, "right.md": suspect}
        for fts in (True, False):
            for omit in (True, False):
                def faulty_match(scope: RecordScope, row: str) -> bool:
                    return not omit if row == suspect else original(scope, row)

                with (self.subTest(fts=fts, omit=omit),
                      patch.object(RecordScope, "matches", faulty_match),
                      patch("lynx_core.evidence.row_role", return_value=RowRole.MEASUREMENT),
                      patch("lynx_core.tool_execution.row_role", wraps=row_role) as audit,
                      patch("lynx_core.tool_execution.calculate", side_effect=AssertionError) as calculate):
                    out = self.probe.ask(files, WALK, fts=fts)
                    audit.assert_any_call(suspect)
                    calculate.assert_not_called()
                    names = ("left.md",) if omit else ("left.md", "right.md")
                    self.assert_unresolved(out, *names)

    def test_043_inventory_checks_positions_and_final_check_discards_inconsistent_bindings(self) -> None:
        original = evidence.passage_calculation
        for when in ("selection", "recheck"):
            calls = 0

            def inconsistent(*args, **kwargs):
                nonlocal calls
                calls += 1
                if when == "recheck" and calls == 2:
                    raise TurnFailure(FailureKind.AMBIGUOUS, "Which measurements should I use?")
                bound = original(*args, **kwargs)
                if when == "selection":
                    first, second = bound.records
                    # Preserve the expression, inputs, passage and multiplicity.
                    # Only the claimed positions of those readings are wrong.
                    return replace(bound, records=(replace(first, position=second.position),
                                                   replace(second, position=first.position)))
                return bound

            with (self.subTest(when=when),
                  patch("lynx_core.tool_execution.passage_calculation", inconsistent)):
                out = self.probe.ask(MONDAY + "\n\n" + TUESDAY + "10 km", WALK)
                self.assertEqual(calls, 1 if when == "selection" else 2)
                self.assert_unresolved(out, "route.md")

    def test_043_changed_source_invalidates_the_checked_read_and_all_operands(self) -> None:
        with self.assertRaises(TurnFailure) as failure:
            self.probe.ask(MONDAY + "\n" + TUESDAY + "10 km", WALK, change="route.md")
        self.assertEqual(failure.exception.kind, FailureKind.STALE)
        report = self.probe.turn.report()
        self.assertNotEqual(report.answer_verification, Verification.VERIFIED)
        self.assertFalse(report.successful_tools)
        self.assertFalse(report.citations)
        self.assertFalse(any(step.inputs or step.operations or "=" in step.detail for step in report.results))
