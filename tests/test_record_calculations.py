"""Full foreground turns over independently indexed synthetic English and Turkish records."""

from __future__ import annotations

import tempfile
import unittest
from collections.abc import Iterator
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from lynx_core.calculation import calculate
from lynx_core.database import LynxDatabase
from lynx_core.document_store import DocumentStore
from lynx_core.permission_manager import PermissionManager
from lynx_core.profile_storage import ProfileSession
from lynx_core.profiles import ProfileStore
from lynx_core.record_selection import RecordScope, RowRole
from lynx_core.settings import LynxSettings
from lynx_core.turn import ForegroundTurn, TurnHooks, TurnServices
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, TurnOutput, TurnRequest, Verification


class RecordCalculations(unittest.TestCase):
    def ask(self, records: str | dict[str, str] | None, prompt: str, *, fts: bool = True,
            change: str = "", session: ProfileSession | None = None) -> TurnOutput:
        with ExitStack() as stack:
            home = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
            files = home / "trips"
            files.mkdir()
            private = home / "profile"
            if session:
                stack.enter_context(session.bound())
            db = stack.enter_context(closing(LynxDatabase(None if session else private / "lynx.db")))
            manager = PermissionManager(home_dir=home, audit_path=private / "audit.jsonl")

            def open_store(**kwargs):
                return DocumentStore(None if session else private / "index.db",
                                     manager=manager, use_fts=fts, **kwargs)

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

    def storage_modes(self) -> Iterator[tuple[bool, ProfileSession | None]]:
        with tempfile.TemporaryDirectory() as folder:
            catalog = ProfileStore(Path(folder).resolve() / "catalog")
            profile = catalog.create("Routes", "synthetic")
            self.assertTrue(profile.protected)
            for fts in (True, False):
                yield fts, None
                with closing(catalog.unlock(profile.identifier, "synthetic")) as session:
                    yield fts, session

    def verified_records(self, output, value, inputs, steps) -> None:
        report = output.report
        self.assertFalse(report.clarification, output.answer)
        self.assertEqual(report.answer_verification, Verification.VERIFIED)
        self.assertIn("= " + value + "\n", output.answer)
        self.assertEqual([step.tool for step in report.results],
                         [Tool.SEARCH, Tool.READ, Tool.CALCULATOR, Tool.VERIFY])
        self.assertEqual(report.successful_tools, {Tool.SEARCH, Tool.READ, Tool.CALCULATOR, Tool.VERIFY})
        self.assertEqual(report.results[2].inputs, inputs)
        self.assertEqual(report.results[2].operations, steps)
        self.assertEqual(report.results[-1].verification, Verification.VERIFIED)
        citation, = report.citations
        self.assertEqual((citation.filename, citation.turn_id), ("route.md", report.turn_id))

    def test_042_measured_rows_and_named_areas_across_storage_modes(self) -> None:
        total = "In my notes, what is the total distance?"
        trips = ("Monday walking distance: 8 km", "Monday driving distance: 16 km",
                 "Tuesday walking distance: 6 km")
        suffix = ("Monday: 12 km walking", "Tuesday: 3 km driving", "Wednesday walking distance: 4 km")
        chosen = "Panel C: width 25 cm, height 4 cm."
        turkish = "Panel B: genişlik 4 cm, yükseklik 6 cm."
        for fts, session in self.storage_modes():
            for rows, prompt, value, selected, steps in (
                (("Walking distance: 4 km", "Swimming distance: 2 km"), total, "6 km", (0, 1), ("sum",)),
                (("Walking: 4 km", "Swimming: 2 km"), total, "6 km", (0, 1), ("sum",)),
                (("Swimming: 2 km", "Driving: 5 km", "Walking: 4 km"),
                 "In my notes, find total distance for walking and swimming.",
                 "6 km", (0, 2), ("sum",)),
                (trips, "In my notes, what is my average distance per day?", "15 km",
                 (0, 1, 2), ("sum by day", "mean")),
                (("Tuesday: 7 km walking", "Monday driving distance: 10 km", "Monday: 5 km walking"),
                 "In my notes, average distance per day in m, then add 4 m.", "11004 m",
                 (0, 1, 2), ("sum by day", "mean", "convert km → m", "add 4 m")),
                (suffix, "In my notes, what is the total walking distance?", "16 km", (0, 2), ("sum",)),
                (("Pazartesi yürüyüş mesafesi: 4 km", "Salı: 7 km yürüyüş"),
                 "Notlarımda toplam yürüyüş mesafesi nedir?", "11 km", (0, 1), ("sum",)),
                ((turkish, chosen), "In my notes, calculate the area of Panel C in mm².",
                 "10000 mm²", (1,), ("area",)),
                ((chosen, turkish), "Notlarımda Panel B'nin alanını hesapla.", "24 cm²", (1,), ("area",)),
            ):
                with self.subTest(prompt=prompt, fts=fts, protected=bool(session), rows=rows):
                    out = self.ask("\n".join(rows), prompt, fts=fts, session=session)
                    self.verified_records(out, value, tuple(rows[i] for i in selected), steps)
                    if rows == trips:
                        self.assertIn("15 km/day", out.answer)

    def test_042_area_binds_the_subject_of_the_dimensions_before_ranking_and_verification(self) -> None:
        chosen = "Frame A: height 9 cm, width 5 cm."
        prompt = ("Search the project for the height and width of frame A. "
                  "Find its area in square millimeters. Return only a number.")
        # Include a competing row in the selected passage and enough other
        # matching files to overflow the passage limit without the identifier.
        records = {f"other{i}.md": f"Frame B{i}: width 3 cm, height 8 cm." for i in range(4)}
        records["route.md"] = "# Frame dimensions\nFrame B: width 8 cm, height 6 cm.\n" + chosen
        turkish = "Pano 4: genişlik 7 cm, yükseklik 6 cm."
        for fts, session in self.storage_modes():
            with self.subTest(fts=fts, protected=bool(session)):
                out = self.ask(records, prompt, fts=fts, session=session)
                self.assertFalse(out.report.clarification, out.answer)
                self.assertEqual(out.answer, "4500")
                self.assertEqual(out.report.answer_verification, Verification.VERIFIED)
                self.assertEqual(out.report.successful_tools,
                                 {Tool.SEARCH, Tool.READ, Tool.CALCULATOR, Tool.VERIFY})
                self.assertEqual(out.report.results[2].inputs, (chosen,))
                self.assertEqual(out.report.results[2].operations, ("area",))
                self.assertIn("= 4500 mm²", out.report.results[2].detail)
                citation, = out.report.citations
                self.assertEqual((citation.filename, citation.turn_id), ("route.md", out.report.turn_id))
                out = self.ask(turkish + "\nPano 5: genişlik 3 cm, yükseklik 4 cm.",
                               "Notlarımda Pano 4’ün genişliğini ve yüksekliğini bul. Alanını hesapla.",
                               fts=fts, session=session)
                self.verified_records(out, "42 cm²", (turkish,), ("area",))

    def test_042_area_cannot_mix_rectangles_or_ignore_a_competing_dimension(self) -> None:
        prompt = "In my notes, find the dimensions of Frame K7. Calculate its area."
        measured = "Frame K7: width 8 cm, height 2 cm."
        generic = "In my notes, calculate the area from the width and height."
        for fts in (True, False):
            for question, rows in (
                (prompt, "Frame K8: width 9 cm, height 7 cm."),
                (prompt, measured + "\nFrame K7: width 3 cm, height 4 cm."),
                (prompt, {"route.md": measured, "update.md": "Frame K7 (corrected): width 6 cm."}),
                (prompt, "Frame K7: width 4 cm, height 9 cm (target)"),
                (prompt, "Frame K7: width 4 cm, height 9 mm."),
                (generic, "Frame K7: width 8 cm\nFrame K8: height 2 cm"),
                ("In my notes, find the width of Frame K7 and height of Frame K8. Calculate the area.",
                 "Frame K7: width 8 cm\nFrame K8: height 2 cm"),
            ):
                with self.subTest(fts=fts, question=question, rows=rows):
                    out = self.ask(rows, question, fts=fts)
                    self.assertTrue(out.report.clarification, out.answer)
                    self.assertNotIn("=", out.answer)
                    self.assertNotEqual(out.report.answer_verification, Verification.VERIFIED)
                    self.assertNotIn(Tool.CALCULATOR, out.report.successful_tools)
                    self.assertNotIn(Tool.VERIFY, out.report.successful_tools)
                    self.assertFalse(any(step.inputs or step.operations for step in out.report.results))
            with self.subTest(fts=fts, changed=True):
                with self.assertRaises(TurnFailure) as caught:
                    self.ask(measured, prompt, fts=fts, change="route.md")
                self.assertEqual(caught.exception.kind, FailureKind.STALE)
                self.assertFalse(self.turn.report().citations)
                self.assertFalse(self.turn.report().successful_tools)
            with self.subTest(fts=fts, named=False):
                rows = ("Width: 8 cm", "Height: 2 cm")
                out = self.ask("\n".join(rows), generic, fts=fts)
                self.verified_records(out, "16 cm²", rows, ("area",))

    def test_042_completed_activity_excludes_clear_intentions_on_either_side(self) -> None:
        walk = "In my notes, how much distance did I walk in total?"
        turkish = "Notlarımda yürüdüğüm toplam mesafe nedir?"
        for fts, session in self.storage_modes():
            for prompt, recorded, plan, first, value in (
                (walk, "Monday walking distance: 4 km", "Tuesday walking distance goal: 10 km", False, 4),
                (walk, "Monday walking distance: 4 km", "Tuesday walking distance target: 10 km", False, 4),
                (walk, "Monday walking distance: 7 km", "Tuesday walking distance goal: 13 km", True, 7),
                (walk, "Thursday: 5 km walking", "Forecast Friday walking distance: 11 km", True, 5),
                (walk, "Saturday: 3 km walking", "Next Sunday walking distance: 14 km", False, 3),
                (walk, "Wednesday: 9 km walking", "Thursday: 80 km walking (planned)", False, 9),
                (walk, "Thursday: 6 km walking (recorded)", "I intend to walk 10 km tomorrow", False, 6),
                (turkish, "Pazartesi yürüyüş mesafesi: 4 km", "Salı yürüyüş mesafesi hedefi: 10 km", False, 4),
                (turkish, "Pazartesi yürüyüş mesafesi: 3 km", "Salı yürüyüş mesafesi hedefi: 9 km", True, 3),
                (turkish, "Cuma: 8 km yürüyüş", "Cumartesi: 28 km yürüyüş hedefimiz", False, 8),
                (turkish, "Pazar: 5 km yürüyüş", "Planlanan Salı yürüyüş mesafesi: 21 km", True, 5),
                (turkish, "Cuma: 8 km yürüyüş", "Pazartesi 3 km yürüyeceğim", True, 8),
            ):
                with self.subTest(fts=fts, protected=bool(session), plan=plan, first=first):
                    rows = (plan, recorded) if first else (recorded, plan)
                    out = self.ask("\n".join(rows), prompt, fts=fts, session=session)
                    self.verified_records(out, f"{value} km", (recorded,), ("sum",))

    def test_042_summaries_conflicts_and_uncertain_roles_cannot_certify_a_total(self) -> None:
        total = "In my notes, what is the total distance?"
        daily = "In my notes, what is my average distance per day?"
        pair = "Walking distance: 4 km\nSwimming distance: 2 km"
        trips = "Monday walking distance: 8 km\nMonday driving distance: 16 km"
        cases = [
            (total, pair + f"\n{heading} distance: 6 km")
            for heading in ("Combined", "Overall", "Total", "Subtotal", "Cumulative")
        ] + [
            (total, "Combined distance: 14 km\nSwimming distance: 9 km\nWalking distance: 5 km"),
            (total, "Swimming: 8 km\nWalking: 6 km\nDistance: 11 km (overall)"),
            (daily, trips + "\nMonday combined distance: 24 km\nTuesday walking distance: 6 km"),
            (daily, "Tuesday walking distance: 7 km\nMonday combined distance: 15 km\n"
                    "Monday walking distance: 5 km\nMonday driving distance: 10 km"),
            ("Notlarımda toplam mesafe nedir?", "Yüzme: 8 km\nGenel toplam: 12 km\nYürüyüş: 4 km"),
            ("Notlarımda günlük ortalama mesafe nedir?",
             "Salı yürüyüş mesafesi: 6 km\nSalı birleşik mesafesi: 9 km\nSalı yüzme mesafesi: 3 km"),
            (total, "Walking: 5 km\nSwimming: 500 m"),
            (total, "Walking: 9 km\nWalking distance: 4 km (maybe)"),
            (total, "Tuesday walking distance: 3 km\nTuesday walking distance: 9 km"),
            (total, "Tuesday actual walking distance: 3 km\nTuesday recorded walking distance: 9 km"),
            (total, "Walking distance: 3 km\nDistance: 9 km\nSwimming: 6 km"),
            (total, "Walking: 3 km\nWalking distance: 11 km (goal achieved)"),
            (total, "Swimming: 4 km\nWalking distance forecast: 10 km"),
            (total, "Walking: 3 km\n# Future goals\nTuesday walking distance: 15 km"),
            (total, "Walking: 3 km\nTuesday walking distance: 10 km (didn't finish)"),
            ("Notlarımda yürüdüğüm toplam mesafe nedir?", "Hedeflerim:\nPazar: 12 km yürüyüş"),
            (total, "Pazartesi: 3 km yürüyüş\nYürüyüş mesafesi: 10 km olabilir"),
            (total, "Sürüş: 1 km\nSalı yürüyüş mesafesi: 8 km (tamamlanmadı)"),
            (total, "Pazar: 9 km yürüyüş\nPazartesi yürüyüş mesafesi tahmini: 8 km"),
            ("In my notes, find total distance in meters, then add 2 m.", pair + "\nCombined distance: 6 km"),
            ("In my notes, how much distance did I walk in total?",
             "Tuesday walking distance goal: 9 km"),
            ("In my notes, calculate the area of Panel C.", "Panel C: width 9 cm, height 6 cm (planned)"),
        ]
        for fts, session in self.storage_modes():
            for prompt, body in cases:
                with self.subTest(prompt=prompt, rows=body, fts=fts, protected=bool(session)):
                    out = self.ask(body, prompt, fts=fts, session=session)
                    report = out.report
                    self.assertTrue(report.clarification, out.answer)
                    self.assertTrue(out.answer.strip())
                    self.assertNotIn("=", out.answer)
                    self.assertNotIn(Tool.CALCULATOR, report.successful_tools)
                    self.assertNotIn(Tool.VERIFY, report.successful_tools)
                    self.assertNotEqual(report.answer_verification, Verification.VERIFIED)
                    self.assertFalse(any(step.inputs or step.operations for step in report.results))
                    self.assertIn(Tool.SEARCH, [step.tool for step in report.results])
                    self.assertEqual(bool(report.citations), Tool.READ in report.successful_tools)
                    for reference in report.citations:
                        self.assertEqual((reference.turn_id, reference.filename), (report.turn_id, "route.md"))

    def test_042_section_roles_survive_passage_boundaries(self) -> None:
        prompt = "In my notes, what is the total distance?"
        walk = "Monday walking distance: 8 km"
        for fts, session in self.storage_modes():
            for heading in ("Goals", "# Hedeflerim"):
                # The heading itself cannot match a distance search. The
                # record is in a later passage of the same source revision.
                prefix = heading + "\n" + "Background information.\n" * 50
                with self.subTest(fts=fts, protected=bool(session), heading=heading):
                    out = self.ask(prefix + "## Trips\n" + walk, prompt, fts=fts, session=session)
                    self.assertTrue(out.report.clarification)
                    self.assertIn("Which labeled measurements", out.answer)
                    self.assertNotEqual(out.report.answer_verification, Verification.VERIFIED)
                    self.assertFalse(any(s.inputs or s.operations for s in out.report.results))
                    self.assertNotIn("=", out.answer)
                    current = self.ask(prefix + "# Completed\n" + walk, prompt, fts=fts, session=session)
                    self.verified_records(current, "8 km", (walk,), ("sum",))

    def test_042_undated_averages_certify_only_observation_arithmetic(self) -> None:
        rows = ("Average distance: 5 km", "Trail distance: 7 km")
        for fts, session in self.storage_modes():
            out = self.ask("\n".join(rows), "Find the average distance in my notes.", fts=fts, session=session)
            self.assertIn("= 6 km", out.answer)
            self.assertIn("per observation", out.answer)
            self.assertIn("Which measurements", out.answer)
            self.assertEqual(out.report.results[2].inputs, rows)
            self.assertEqual(out.report.results[2].operations, ("mean",))
            self.assertEqual(out.report.results[-1].verification, Verification.VERIFIED)
            self.assertFalse(out.report.results[-1].covers_question)
            self.assertEqual(out.report.answer_verification, Verification.INCONCLUSIVE)
            self.assertEqual([c.filename for c in out.report.citations], ["route.md"])

    def test_042_unranked_role_check_rejects_a_misclassified_operand(self) -> None:
        for fts in (True, False):
            for row in ("Overall distance: 9 km", "Tuesday walking distance goal: 9 km",
                        "Salı yürüyüş mesafesi hedefi: 9 km"):
                with (self.subTest(row=row, fts=fts),
                      patch("lynx_core.evidence.row_role", return_value=RowRole.MEASUREMENT)):
                    out = self.ask("Walking distance: 4 km\n" + row,
                                   "In my notes, what is the total distance?", fts=fts)
                    self.assertTrue(out.report.clarification)
                    self.assertIn("Which labeled measurements", out.answer)
                    self.assertNotIn(Tool.CALCULATOR, out.report.successful_tools)
                    self.assertNotEqual(out.report.answer_verification, Verification.VERIFIED)
                    self.assertFalse(any(s.inputs or "=" in s.detail for s in out.report.results))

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

    def test_041_review_examples_foreground_fts_fallback_and_protected_profile(self) -> None:
        trips = ("Monday walking distance: 8 km", "Monday driving distance: 16 km",
                 "Tuesday walking distance: 6 km")
        walks = ("Pazartesi yürüyüş mesafesi: 4 km", "Salı: 7 km yürüyüş")
        suffix = ("Monday: 12 km walking", "Tuesday: 3 km driving", "Wednesday walking distance: 4 km")
        activity = ("Walking distance: 16 km", "Driving distance: 3 km")
        short = ("Walking: 4 km", "Swimming: 2 km")
        control = ("Walking distance: 4 km", "Swimming distance: 2 km")
        days = ("Monday: 12 km", "Tuesday: 4 km", "Wednesday: 9 km")
        route = ("Monday distance: 12 km", "Tuesday distance: 4 km")
        turkish = ("Pazartesi: 8 km", "Salı: 6 km", "Çarşamba: 2 km")
        travel = ("Sürüş mesafesi: 18 km", "Yürüyüş mesafesi: 7 km")
        duration = ("Monday duration: 2 hours", "Tuesday duration: 4 hours")
        all_distance = "In my notes, what is the total distance?"
        walking = "In my notes, what is the total walking distance?"
        cases = (
            (trips, "In my notes, what is my average distance per day?",
             "15 km", trips, ("sum by day", "mean")),
            (walks, "Notlarımda toplam yürüyüş mesafesi nedir?", "11 km", walks, ("sum",)),
            (short, all_distance, "6 km", short, ("sum",)),
            (control, all_distance, "6 km", control, ("sum",)),
            (suffix, walking, "16 km", (suffix[0], suffix[2]), ("sum",)),
            (activity, walking, "16 km", activity[:1], ("sum",)),
            (activity, "In my notes, what is the total driving distance?", "3 km", activity[1:], ("sum",)),
            (activity, all_distance, "19 km", activity, ("sum",)),
            (days, "In my notes, calculate total distance Monday through Wednesday.",
             "25 km", days, ("sum",)),
            (days, "In my notes, calculate total distance for Monday and Wednesday.",
             "21 km", days[::2], ("sum",)),
            (route, "In my notes, find the total distance in meters, then add 2 m.",
             "16002 m", route, ("sum", "convert km → m", "add 2 m")),
            (days[:2], "In my notes, subtract Tuesday from Monday, then halve the result.",
             "4 km", days[:2], ("difference", "divide by 2")),
            (turkish, "Notlarımda Pazartesi’den Çarşamba’ya kadar toplam mesafeyi hesapla.",
             "16 km", turkish, ("sum",)),
            (travel, "Notlarımda toplam yürüyüş mesafesi nedir?", "7 km", travel[1:], ("sum",)),
        )
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        catalog = ProfileStore(home / "profiles-home")
        profile = catalog.create("Bilingual", "synthetic")
        testing = catalog.create("Testing", testing=True)
        for fts in (True, False):
            with closing(catalog.unlock(profile.identifier, "synthetic")) as unlocked:
                for session in (None, unlocked):
                    for rows, prompt, expected, inputs, operations in cases:
                        with self.subTest(prompt=prompt, fts=fts, protected=bool(session), rows=rows):
                            output = self.ask("\n".join(rows), prompt, fts=fts, session=session)
                            report = output.report
                            self.assertFalse(report.clarification, output.answer)
                            self.assertIn("= " + expected + "\n", output.answer)
                            self.assertEqual(report.answer_verification, Verification.VERIFIED)
                            self.assertEqual([step.tool for step in report.results],
                                             [Tool.SEARCH, Tool.READ, Tool.CALCULATOR, Tool.VERIFY])
                            self.assertEqual(report.results[2].inputs, inputs)
                            self.assertEqual(report.results[2].operations, operations)
                            self.assertEqual([c.filename for c in report.citations], ["route.md"])
                            self.assertEqual(report.results[-1].verification, Verification.VERIFIED)
                            self.assertEqual(report.citations[0].turn_id, report.turn_id)
                            if rows == trips:
                                self.assertIn("mean(8 + 16; 6)", output.answer)
                                self.assertIn("Monday 24 km", output.answer)
                                self.assertIn("Tuesday 6 km", output.answer)
                                self.assertIn("15 km/day", output.answer)
                    missing = self.ask("\n".join(duration),
                                       "In my notes, what is the average distance for Monday and Tuesday?",
                                       fts=fts, session=session)
                    self.assertTrue(missing.report.clarification)
                    self.assertNotEqual(missing.report.answer_verification, Verification.VERIFIED)
                    self.assertNotIn(Tool.CALCULATOR, missing.report.successful_tools)
                    arithmetic = self.ask(None, "Calculate (12-4)/2.", fts=fts, session=session)
                    self.assertIn("= 4", arithmetic.answer)
                    self.assertEqual(arithmetic.report.answer_verification, Verification.VERIFIED)
        with closing(catalog.unlock(testing.identifier)) as session, session.bound(), closing(DocumentStore()) as store:
            self.assertFalse(store.collections())
            with closing(LynxDatabase()) as db:
                self.assertFalse(db.list_recent_messages())
        with (closing(catalog.unlock(profile.identifier, "synthetic")) as session, session.bound(),
              closing(DocumentStore()) as store, closing(LynxDatabase()) as db):
            self.assertEqual(len(store.collections()), 2 * (len(cases) + 1))
            count = db.connection.execute("SELECT count(*) FROM conversations").fetchone()[0]
            self.assertEqual(count, 2 * (len(cases) + 2))

    def test_041_grouped_rows_with_older_index_terms_and_changed_files(self) -> None:
        a, b, c = "Salı: 13 km yürüyerek", "Friday: 2 km kayaking", "Cuma: 9 km yüzerek"
        records = {"a.txt": a, "b.txt": b, "c.txt": c, "d.txt": "Cuma süre: 7 saat"}
        with patch("lynx_core.document_store.index_text", return_value="legacy vocabulary"):
            for question in (
                "In my notes, what is the average total distance per day?",
                "Notlarımdaki gün başına ortalama mesafe nedir?",
            ):
                self.check(records, question, "12 km", (a, b, c), ("sum by day", "mean"),
                           ("a.txt", "b.txt", "c.txt"))
        for fts in (True, False):
            with self.assertRaises(TurnFailure) as caught:
                self.ask(records, "In my notes, what is the daily average distance?", fts=fts, change="c.txt")
            self.assertEqual(caught.exception.kind, FailureKind.STALE)
            self.assertFalse(self.turn.report().citations)
            self.assertNotEqual(self.turn.report().answer_verification, Verification.VERIFIED)

    def test_041_distinct_trip_labels_and_explicit_activity_lists(self) -> None:
        a, b = "Salı: 3 km walking morning", "Tuesday: 6 km evening walk"
        c, d = "Sunday: 5 km swimming", "Saturday: 10 km skating"
        rows = "\n".join((d, a, c, b))
        self.check(rows, "In my notes, find the average walking distance per day.",
                   "9 km", (a, b), ("sum by day", "mean"))
        self.check(rows, "In my notes, find total distance for walking and swimming.",
                   "14 km", (a, c, b), ("sum",))
        self.check(rows, "Notlarımda toplam paten mesafesi nedir?", "10 km", (d,), ("sum",))

    def test_041_named_rows_keep_identifiers_separate_from_dimensions_and_activities(self) -> None:
        first = "Panel A: width 3 cm, height 6 cm."
        chosen = "Panel C: width 25 cm, height 4 cm."
        question = "In my notes, calculate the area of Panel C in mm²."
        self.check(first + "\n" + chosen, question, "10000 mm²", (chosen,), ("area",))
        self.check(chosen + "\n" + first, "Search the project for the area of Panel A.",
                   "18 cm²", (first,), ("area",))
        a, b = "Trip 2: 7 km walking", "Trip 3: swimming distance 2 km"
        self.check("\n".join((a, "Trip 4: 8 km running", b)),
                   "In my notes, find the total distance of Trip 2 and Trip 3.",
                   "9 km", (a, b), ("sum",))
        monday = ("Trip 9: Monday: 8 km walking", "Trip 2: Monday swimming distance: 6 km")
        tuesday = "Trip 3: Tuesday: 4 km swimming"
        self.check("\n".join((tuesday, *monday)),
                   "In my notes, find the average distance per day for Monday and Tuesday.",
                   "9 km", (*monday, tuesday), ("sum by day", "mean"))
        for fts in (True, False):
            for records in (first, chosen + "\nPanel C: width 7 cm, height 8 cm."):
                with self.subTest(fts=fts, records=records):
                    result = self.ask(records, question, fts=fts)
                    self.assertTrue(result.report.clarification)
                    self.assertNotIn(Tool.CALCULATOR, result.report.successful_tools)
                    self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)

    def test_041_undated_summaries_cannot_certify_a_daily_answer(self) -> None:
        for fts in (True, False):
            result = self.ask("Average distance: 6 km\nAverage distance: 10 km",
                              "In my notes, find average distance per day.", fts=fts)
            self.assertIn("= 8 km", result.answer)
            self.assertIn("per observation", result.answer)
            self.assertIn("Which measurements", result.answer)
            self.assertNotIn("km/day", result.answer)
            self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)

    def test_041_group_keys_activity_variants_and_ordered_conversions(self) -> None:
        a, b, c = "Friday: 6 km kayaking", "Saturday: 4 km swimming", "Friday: 8 km cycling"
        for prompt in ("Find the daily average distance in my notes.",
                       "In my notes, calculate the mean distance per day for Friday and Saturday."):
            self.check("\n".join((a, c, b)), prompt, "9 km", (a, c, b), ("sum by day", "mean"))
        self.check("\n".join((b, a, c)), "In my notes, average distance per day in m, then add 4 m.",
                   "9004 m", (b, a, c), ("sum by day", "mean", "convert km → m", "add 4 m"))
        a, b, c = "Cuma: 8 km yüzme", "Pazar: 3 km bisiklet", "Cuma koşu mesafesi: 5 km"
        self.check("\n".join((b, a, c)), "Notlarımda günlük ortalama mesafe nedir?",
                   "8 km", (b, a, c), ("sum by day", "mean"))
        self.check("\n".join((b, a, c)), "Notlarımda toplam yüzme mesafesi nedir?", "8 km", (a,), ("sum",))
        one, two = "Pazar: 1,5 km yürüyüş", "Monday: 2.5 km walked"
        self.check({"a.txt": one, "b.txt": two, "c.txt": "Salı: 5 km sürüş",
                    "d.txt": "Saturday walking duration: 4 h"},
                   "In my notes, what is the total walking distance?", "4 km", (one, two),
                   ("sum",), ("a.txt", "b.txt"))
        self.check({"a.md": "Kayaking: 3 km", "b.md": "Swimming: 8 km", "c.md": "Yürüyüş: 2 km"},
                   "In my notes, what is the total distance?", "13 km",
                   ("Kayaking: 3 km", "Swimming: 8 km", "Yürüyüş: 2 km"), ("sum",),
                   ("a.md", "b.md", "c.md"))

    def test_041_conflicting_suffix_mixed_units_and_incomplete_day_groups(self) -> None:
        for prompt, body in (
            ("average distance per day", "Monday: 8 km walking\nSwimming: 6 km"),
            ("daily average distance", "Walking: 4 km\nSwimming: 6 km"),
            ("daily average distance", "Friday: 8 km walking\nFriday walking distance: 7 km"),
            ("daily average distance", "Monday and Tuesday: 5 km walking\nFriday: 6 km"),
            ("total walking distance", "Monday: 8 km walking\nTuesday: 7 km walking and driving"),
            ("total walking distance", "Walking: 5 km\nTuesday driving distance: 2 km walking"),
            ("total walking distance", "Walking: 5 km\nTuesday: 2 km"),
            ("total distance for walking and swimming", "Walking: 5 km\nSwimming: 2 km\nTuesday: 3 km"),
            ("total walking distance", "Walking: 5 km\nTuesday: 2 km walking (estimated)"),
            ("total distance", "Walking: 5 km\nSwimming: 400 m"),
            ("total distance", "Walking: 5 km\nSwimming: unavailable"),
            ("total distance", "Walking: 5 km\nSwimming: 2 h"),
        ):
            for fts in (True, False):
                with self.subTest(prompt=prompt, body=body, fts=fts):
                    result = self.ask(body, f"In my notes, calculate the {prompt}.", fts=fts)
                    self.assertTrue(result.report.clarification, result.answer)
                    self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)
                    self.assertNotIn(Tool.CALCULATOR, result.report.successful_tools)
                    self.assertNotIn("=", result.answer)

    def test_041_revocation_during_unranked_scan_discards_operands_and_citations(self) -> None:
        original = DocumentStore.record_inventory

        def revoke(store, collections, filenames, cancel):
            records = original(store, collections, filenames, cancel)
            yield next(records)
            store.enable(collections[0], False)
            yield from records

        for fts in (True, False):
            with (self.subTest(fts=fts), patch.object(DocumentStore, "record_inventory", revoke),
                  self.assertRaises(TurnFailure) as caught):
                self.ask("Monday: 8 km walking\nTuesday: 3 km swimming",
                         "In my notes, find the average distance per day.", fts=fts)
            self.assertEqual(caught.exception.kind, FailureKind.STALE)
            report = self.turn.report()
            self.assertFalse(report.citations)
            self.assertFalse(report.successful_tools)
            self.assertFalse(any(step.inputs or step.operations or "=" in step.detail for step in report.results))
            self.assertNotEqual(report.answer_verification, Verification.VERIFIED)

    def test_041_independent_inventory_catches_selector_and_passage_omissions(self) -> None:
        original = RecordScope.matches
        prompt = "In my notes, what is the total walking distance?"
        first, second = "Walking: 4 km", "Monday: 9 km walking"
        for fts in (True, False):
            for body in (first + "\n" + second, {"left.md": first, "right.md": second}):
                with (self.subTest(fts=fts, body=body),
                      patch.object(RecordScope, "matches", lambda scope, row: row != second and original(scope, row))):
                    result = self.ask(body, prompt, fts=fts)
                    self.assertTrue(result.report.clarification, result.answer)
                    self.assertIn("Which labeled measurements", result.answer)
                    self.assertNotEqual(result.report.answer_verification, Verification.VERIFIED)
                    self.assertNotIn(Tool.CALCULATOR, result.report.successful_tools)
                    self.assertFalse(any(step.inputs or "=" in step.detail for step in result.report.results))
