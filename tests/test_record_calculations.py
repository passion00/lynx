"""Full foreground turns over independently indexed synthetic English and Turkish records."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from lynx_core.calculation import calculate
from lynx_core.database import LynxDatabase
from lynx_core.document_store import DocumentStore
from lynx_core.permission_manager import PermissionManager
from lynx_core.settings import LynxSettings
from lynx_core.turn import ForegroundTurn, TurnHooks, TurnServices
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, TurnOutput, TurnRequest, Verification


class RecordCalculations(unittest.TestCase):
    def ask(self, records: str | dict[str, str] | None, prompt: str, *, fts: bool = True,
            change: str = "") -> TurnOutput:
        with ExitStack() as stack:
            home = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
            files = home / "trips"
            files.mkdir()
            private = home / "profile"
            db = stack.enter_context(closing(LynxDatabase(private / "lynx.db")))
            manager = PermissionManager(home_dir=home, audit_path=private / "audit.jsonl")

            def open_store(**kwargs):
                return DocumentStore(private / "index.db", manager=manager, use_fts=fts, **kwargs)

            collection = None
            if records:
                if isinstance(records, str):
                    records = {"route.md": records}
                for name, body in records.items():
                    (files / name).write_text(body, encoding="utf-8")
                store = stack.enter_context(closing(open_store()))
                self.assertEqual(store.fts_enabled, fts)
                collection = store.add("Trips", files)
                self.assertFalse(store.refresh(collection).issues)

            def phase(name: str) -> None:
                if name == "Checking result" and change:
                    (files / change).write_text("Tuesday: 30 km", encoding="utf-8")

            reject = Mock(side_effect=AssertionError("Unexpected model, planner or external tool"))
            services = TurnServices(store=open_store, generate=reject, planner=reject,
                                    template=reject, file_router=reject, wiki_lookup=reject)
            chat = db.start_conversation()
            message = db.save_message(chat, "user", prompt)
            request = TurnRequest(prompt, LynxSettings(), chat, message, collection_id=collection)
            self.turn = ForegroundTurn(db, request, services=services, hooks=TurnHooks(phase=phase))
            result = self.turn.run()
            reject.assert_not_called()
            return result

    def check(self, records, question, answer, inputs, operations, names=("route.md",)) -> None:
        for fts in (True, False):
            with self.subTest(prompt=question, fts=fts):
                output = self.ask(records, question, fts=fts)
                self.assertFalse(output.report.clarification, output.answer)
                self.assertIn("= " + answer + "\n", output.answer)
                results = output.report.results
                self.assertEqual([step.tool for step in results],
                                 [Tool.SEARCH, Tool.READ, Tool.CALCULATOR, Tool.VERIFY])
                self.assertCountEqual([c.filename for c in output.report.citations], names)
                self.assertTrue(all(c.turn_id == output.report.turn_id for c in output.report.citations))
                self.assertEqual(results[1].verification, Verification.VERIFIED)
                self.assertEqual(results[-1].verification, Verification.VERIFIED)
                self.assertEqual(results[2].inputs, inputs)
                self.assertEqual(results[2].operations, operations)
                self.assertEqual(output.report.answer_verification, Verification.VERIFIED)

    def test_activity_filters_and_unfiltered_distance(self) -> None:
        walking, driving = "Walking distance: 16 km", "Driving distance: 3 km"
        body = walking + "\n" + driving
        self.check(body, "In my notes, what is the total walking distance?", "16 km", (walking,), ("sum",))
        self.check(body, "In my notes, what is the total driving distance?", "3 km", (driving,), ("sum",))
        self.check(body, "In my notes, what is the total distance?", "19 km", (walking, driving), ("sum",))
        road, foot = "Sürüş mesafesi: 18 km", "Yürüyüş mesafesi: 7 km"
        body = road + "\n" + foot
        self.check(body, "Notlarımda toplam yürüyüş mesafesi nedir?", "7 km", (foot,), ("sum",))
        self.check(body, "Notlarımdaki toplam sürüş mesafesini hesapla.", "18 km", (road,), ("sum",))
        self.check(body, "Notlarımda toplam mesafe ne kadar?", "25 km", (road, foot), ("sum",))

    def test_all_requested_modifiers_apply_before_ranking_and_passage_limit(self) -> None:
        a, b = "Monday walking distance: 11 km", "Tuesday walking distance: 7 km"
        records = {"a.txt": a, "b.txt": b, "c.txt": "Walking duration: 3 hours",
                   "d.txt": "Driving distance: 5 km", "e.txt": "Cycling distance: 9 km"}
        self.check(records, "Find total walking distance in my notes.", "18 km", (a, b),
                   ("sum",), ("a.txt", "b.txt"))
        self.check(records, "Find total walking distance for Tuesday in my notes.", "7 km",
                   (b,), ("sum",), ("b.txt",))

    def test_inclusive_ranges_and_explicit_lists(self) -> None:
        a, b, c = "Monday: 12 km", "Tuesday: 4 km", "Wednesday: 9 km"
        self.check("\n".join([a, b, c]), "In my notes, calculate total distance Monday through Wednesday.",
                   "25 km", (a, b, c), ("sum",))
        files = {"a.txt": c, "b.txt": a, "c.txt": b, "d.txt": "Thursday: 33 km"}
        self.check(files, "In my notes, calculate total distance from Monday to Wednesday.",
                   "25 km", (a, b, c), ("sum",), ("b.txt", "c.txt", "a.txt"))
        self.check(files, "In my notes, calculate total distance for Monday and Wednesday.",
                   "21 km", (a, c), ("sum",), ("a.txt", "b.txt"))
        a, b, c = "Pazartesi: 8 km", "Salı: 6 km", "Çarşamba: 2 km"
        self.check("\n".join([c, a, b]), "Notlarımda Pazartesi’den Çarşamba’ya kadar toplam mesafeyi hesapla.",
                   "16 km", (a, b, c), ("sum",))
        self.check("\n".join([c, a, b]), "Notlarımda Pazartesi ve Çarşamba için toplam mesafe nedir?",
                   "10 km", (a, c), ("sum",))

    def test_abbreviated_activity_rows_and_verb_filters_across_files(self) -> None:
        walk, drive, another = "Walking: 5 km", "Driving: 2 km", "Monday walking distance: 4 km"
        files = {"a.md": walk, "b.md": drive, "c.md": another,
                 "d.md": "Running duration: 2 hours", "e.md": "Driving time: 1 hour"}
        self.check(files, "In my notes, find total distance.", "11 km",
                   (another, walk, drive), ("sum",), ("a.md", "b.md", "c.md"))
        self.check(files, "In my notes, how much distance did I walk in total?", "9 km",
                   (walk, another), ("sum",), ("a.md", "c.md"))
        self.check(files, "In my notes, what is the total distance driven?", "2 km",
                   (drive,), ("sum",), ("b.md",))
        self.check("Yürüyüş: 6 km\nSürüş: 3 km", "Notlarımda yürüdüğüm toplam mesafe nedir?",
                   "6 km", ("Yürüyüş: 6 km",), ("sum",))
        a, b, c = "Monday: 7 km", "Tuesday: 6 km", "Wednesday: 4 km"
        self.check("\n".join([a, b, c]),
                   "In my notes, find total distance from Monday up to and including Wednesday.",
                   "17 km", (a, b, c), ("sum",))
        self.check("\n".join([a, b, c]), "In my notes, find total distance over Monday and Wednesday.",
                   "11 km", (a, c), ("sum",))

    def test_bare_day_conflicts_and_uncertain_measurements_do_not_disappear(self) -> None:
        for second in ("Unavailable", "not recorded", "PENDING", "eksik", "2 g", "about 7 km",
                       "≈7 km", "~7 km", "roughly 7 km", "at least 4 km", "yaklaşık 4 km", "1,500 km"):
            with self.subTest(record=second):
                result = self.ask({"a.md": "Monday: 8 km", "b.md": f"Tuesday: {second}"},
                                  "In my notes, calculate total distance.")
                self.assertTrue(result.report.clarification, result.answer)
                self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)
                self.assertNotIn(Tool.CALCULATOR, result.report.successful_tools)
                self.assertNotIn("=", result.answer)

    def test_worksheet_cannot_verify_the_wrong_variable_or_a_prefix_of_a_request(self) -> None:
        for prompt in (
            "In my notes, solve the equation, then double the result.",
            "In my notes, solve the equation and halve the result.",
            "In my notes, solve the equation, then subtract 2.",
            "In my notes, find the value of y from the equation.",
            "In my notes, solve the equation. Return only the value of z.",
            "Notlarımdaki denklemi çöz, ardından sonucu ikiye böl.",
            "Notlarımdaki denklemde y değerini bul.",
        ):
            with self.subTest(prompt=prompt):
                result = self.ask("Equation: 5x + 1 = 16", prompt)
                self.assertTrue(result.report.clarification, result.answer)
                self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)
                self.assertNotIn(Tool.SYMBOLIC, result.report.successful_tools)
                self.assertNotIn("x = 3", result.answer)
        valid = self.ask("Equation: 5x + 1 = 16", "In my notes, find the value of x from the equation.")
        self.assertIn("x = 3", valid.answer)
        self.assertEqual(valid.report.answer_verification, Verification.VERIFIED)

    def test_conversion_precedes_addition(self) -> None:
        a, b = "Monday distance: 12 km", "Tuesday distance: 4 km"
        self.check(a + "\n" + b, "In my notes, find the total distance in meters, then add 2 m.",
                   "16002 m", (a, b), ("sum", "convert km → m", "add 2 m"))
        a, b = "Salı mesafesi: 2 km", "Pazartesi mesafesi: 7 km"
        self.check(a + "\n" + b, "Notlarımdaki toplam mesafeyi metre cinsinden bul, sonra 5 m ekle.",
                   "9005 m", (a, b), ("sum", "convert km → m", "add 5 m"))

    def test_signed_difference_precedes_halving(self) -> None:
        a, b = "Monday: 12 km", "Tuesday: 4 km"
        self.check(a + "\n" + b, "In my notes, subtract Tuesday from Monday, then halve the result.",
                   "4 km", (a, b), ("difference", "divide by 2"))
        self.check({"b.txt": b, "a.txt": a}, "In my notes, from Tuesday subtract Monday, then divide by 2.",
                   "-4 km", (b, a), ("difference", "divide by 2"), ("a.txt", "b.txt"))
        a, b = "Pazartesi: 10 km", "Salı: 6 km"
        self.check(b + "\n" + a, "Notlarımda Salı’yı Pazartesi’den çıkar, sonra sonucun yarısını al.",
                   "2 km", (a, b), ("difference", "divide by 2"))

    def test_ask_for_the_missing_dimension(self) -> None:
        for prompt, body in (
            ("In my notes, what is the average distance for Monday and Tuesday?",
             "Monday duration: 2 hours\nTuesday duration: 4 hours"),
            ("Notlarımda Pazartesi ve Salı için ortalama mesafe nedir?", "Salı: 3 saat\nPazartesi: 5 saat"),
        ):
            for fts in (True, False):
                with self.subTest(question=prompt, fts=fts):
                    result = self.ask(body, prompt, fts=fts)
                    self.assertRegex(result.answer.lower(), "distance|mesafe")
                    self.assertTrue(result.report.clarification)
                    self.assertNotIn("=", result.answer)
                    self.assertNotIn(Tool.CALCULATOR, result.report.successful_tools)
                    self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)

    def test_parenthesized_arithmetic_is_independently_checked(self) -> None:
        for prompt, expression, value, inputs in (
            ("Calculate (12-4)/2.", "(12-4)/2", "4", ("12", "4", "2")),
            ("(27-3)/6 işleminin sonucu nedir?", "(27-3)/6", "4", ("27", "3", "6")),
            ("Hesapla (3-21)/3.", "(3-21)/3", "-6", ("3", "21", "3")),
        ):
            with self.subTest(prompt=prompt):
                result = self.ask(None, prompt)
                self.assertEqual(result.answer.splitlines()[0], expression + " = " + value)
                self.assertEqual([s.tool for s in result.report.results], [Tool.CALCULATOR])
                self.assertEqual(result.report.results[0].inputs, inputs)
                self.assertEqual(result.report.results[0].operations, ("subtract", "divide"))
                self.assertFalse(result.report.citations)
                self.assertEqual(result.report.answer_verification, Verification.VERIFIED)

    def test_unresolved_records_or_steps_never_verify_a_prefix(self) -> None:
        base = "Monday: 9 km\nWednesday: 3 km"
        for body, request in (
            (base, "find total distance Monday through Wednesday"),
            (base + "\nTuesday: 2 km\nTuesday: 5 km", "find total distance Monday through Wednesday"),
            (base + "\nTuesday: 2 h", "find total distance Monday through Wednesday"),
            (base, "find total distance for Monday and Wednesday, then add it"),
            (base, "subtract Wednesday from Monday, then round the result"),
            (base, "subtract Wednesday from Monday, then halve it and add 5 km"),
            (base, "subtract Wednesday from Monday and double it"),
            (base, "find total distance Monday and Wednesday, then add 2 kg"),
            (base, "find total distance Monday and Wednesday, then add 1,000 km"),
            (base, "find total distance Monday and Wednesday plus 2"),
            ("Walking distance: 4 km\nDriving distance: 3 km", "find the total uphill walking distance"),
            ("Monday distance: 5 hours\nTuesday distance: 3 hours", "find total distance"),
        ):
            with self.subTest(request=request):
                result = self.ask(body, "In my notes, " + request + ".")
                self.assertTrue(result.report.clarification, result.answer)
                self.assertNotIn(Tool.CALCULATOR, result.report.successful_tools)
                self.assertNotIn("=", result.answer)
                self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)

    def test_added_unindexed_record_before_verification_revokes_answer(self) -> None:
        with self.assertRaises(TurnFailure) as error:
            self.ask("Walking distance: 3 km\nDriving distance: 2 km",
                     "In my notes, find total distance.", change="new.txt")
        self.assertEqual(error.exception.kind, FailureKind.STALE)
        self.assertFalse(self.turn.report().citations)

    def test_changed_middle_record_revokes_steps_and_citations(self) -> None:
        with self.assertRaises(TurnFailure) as error:
            self.ask({"one.md": "Monday: 8 km\nWednesday: 3 km", "two.md": "Tuesday: 7 km"},
                     "In my notes, calculate total distance Monday through Wednesday.", change="two.md")
        self.assertEqual(error.exception.kind, FailureKind.STALE)
        report = self.turn.report()
        self.assertFalse(report.citations)
        self.assertNotEqual(report.answer_verification, Verification.VERIFIED)
        self.assertFalse(any(s.inputs or s.operations or "=" in s.detail for s in report.results))

    def test_combined_labels_and_repeated_dates_do_not_establish_complete_records(self) -> None:
        for body, question in (
            ("Monday and Tuesday: 8 km", "average distance for Monday and Tuesday"),
            ("North and South harvest: 20 kg", "total harvest for North and South"),
            ("Monday distance: 8 km\nMonday distance: 5 km", "total distance"),
            ("Monday walking distance: 8 km\nMonday walking distance: 5 km", "total walking distance"),
            ("Monday walking distance: 8 km\nTuesday walking distance: pending", "total walking distance"),
            ("Walking distance: 8 km\nWalking distance: 3 km (obsolete)", "total walking distance"),
            ("Walking distance: 8 km\nCorrected walking distance: 3 km", "total walking distance"),
            ("Walking distance: 8 km\nRevised walking distance: 3 km", "total walking distance"),
            ("Walking distance: 8 km\nTotal walking distance: 8 km", "total walking distance"),
            ("Monday distance: 8 km\nMonday: 6 km", "total distance"),
            ("Pazartesi: 8 km\nPazartesi mesafesi: 6 km", "total distance"),
            ("Monday: 8 km\nMonday walking distance: 6 km", "total distance"),
            ("Walking distance: 8 km\nDriving distance: 6 km\nTotal distance: 14 km", "total distance"),
            ("Walking distance: 6 km\nWalking distance: 5 km (estimated)", "total walking distance"),
            ("Walking distance: 6 km\nPlanned walking distance: 5 km", "total walking distance"),
            ("Walking distance: 4 km\nWalking distance: 1,200.5 km", "total walking distance"),
            ("Walking and driving distance: 12 km", "total walking distance"),
            ("Monday distance: 8 km (old)\nTuesday distance: 9 km", "total distance"),
            ("Walking distance: 8 km\nNon-walking distance: 10 km", "total walking distance"),
            ("Monday height: 1 hour\nTuesday height: 2 hours", "average height for Monday and Tuesday"),
        ):
            with self.subTest(question=question, source=body):
                result = self.ask(body, "In my notes, find the " + question + ".")
                self.assertTrue(result.report.clarification, result.answer)
                self.assertNotIn(Tool.CALCULATOR, result.report.successful_tools)
                self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)
                self.assertNotIn("=", result.answer)

    def test_output_and_checked_value_must_match_the_entire_request(self) -> None:
        source = "Monday distance: 2 km\nTuesday distance: 5 km"
        request = "In my notes, find the total distance in meters, then add 3 m."
        for change in ({"value": "7000"}, {"detail": "2 + 5 = 7 km"}, {"detail": "7003 kg"},
                       {"decimal": "17", "detail": "((2 + 5) * (1000)) + (3) = 7003 m "
                                                   "(≈ 17 m, up to 12 significant digits)"},
                       {"correction": "Actually 2 kg", "correction_verified": True}):
            def inconsistent_worker(*args, **kwargs):
                return replace(calculate(*args, **kwargs), **change)

            with self.subTest(change=change), patch("lynx_core.tool_execution.calculate", inconsistent_worker):
                result = self.ask(source, request)
                self.assertTrue(result.report.clarification)
                self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)
                self.assertNotIn("=", result.answer)
                self.assertFalse(any(action.inputs or "=" in action.detail for action in result.report.results))

    def test_activity_scope_does_not_remove_units_or_label_a_mixed_day_as_duplicate(self) -> None:
        a, b = "Monday walking distance: 1.5 km", "Monday driving distance: 3 km"
        self.check(a + "\n" + b, "In my notes, what is the total walking distance only?",
                   "3/2 km (≈ 1.5 km, up to 12 significant digits)", (a,), ("sum",))
        self.check(a + "\n" + b, "In my notes, calculate the total distance.",
                   "9/2 km (≈ 4.5 km, up to 12 significant digits)", (a, b), ("sum",))
        self.check(a + "\n" + b, "In my notes, calculate the total distance for Monday.",
                   "9/2 km (≈ 4.5 km, up to 12 significant digits)", (a, b), ("sum",))

    def test_bilingual_variants_and_signed_fractional_steps(self) -> None:
        a, b = "Pazartesi yürüyüş mesafesi: 4,5 km", "Salı yürüyüş mesafesi: 2,5 km"
        self.check(b + "\n" + a, "Notlarımdaki toplam yürüyüş mesafem ne kadar?",
                   "7 km", (b, a), ("sum",))
        self.check(b + "\n" + a, "Notlarımda Pazartesi'den Salı'ya kadar olan toplam mesafeyi hesapla.",
                   "7 km", (a, b), ("sum",))
        self.check(b + "\n" + a,
                   "Notlarımda Pazartesi'den Salı'yı çıkar, ardından sonucu ikiye böl.",
                   "1 km", (a, b), ("difference", "divide by 2"))
        self.check(b + "\n" + a,
                   "In my notes, total the distance in metres, then subtract 2 m from the result.",
                   "6998 m", (b, a), ("sum", "convert km → m", "subtract 2 m"))

    def test_unambiguous_ranges_follow_up_grammar_and_repeated_activity_entries(self) -> None:
        a, b, c = "Monday: 6 km", "Tuesday: 9 km", "Wednesday: 3 km"
        self.check("\n".join([a, c, b]),
                   "In my notes, find total distance between Monday and Wednesday inclusive.",
                   "18 km", (a, b, c), ("sum",))
        a, b, c = "Salı: 4 km", "Çarşamba: 1 km", "Perşembe: 6 km"
        self.check("\n".join([b, a, c]),
                   "Notlarımda Salı ile Perşembe arasındaki toplam mesafeyi hesapla.",
                   "11 km", (a, b, c), ("sum",))
        self.check("\n".join([a, b]),
                   "Notlarımda toplam mesafeyi metre olarak hesapla, ardından sonuca 8 metre ekle.",
                   "5008 m", (a, b), ("sum", "convert km → m", "add 8 m"))
        a, b, c = "Walking distance: 4 km", "Walking distance: 3 km", "Walking distance: 6 km"
        self.check({"a.md": a + "\nDriving distance: 5 km\n" + b, "b.md": c},
                   "In my notes, what is the total walking distance?",
                   "13 km", (a, b, c), ("sum",), ("a.md", "b.md"))
        a, b = "Monday: walking distance 2 km", "Tuesday: walking distance 6 km"
        self.check(a + "\nWednesday: driving distance 1 km\n" + b,
                   "Find total walking distance in my notes.",
                   "8 km", (a, b), ("sum",))
