"""End-to-end indexed turns, with faults at the boundaries between checks."""

from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from lynx_core import evidence, evidence_audit, tool_execution
from lynx_core.calculation import MathResult, calculate
from lynx_core.database import LynxDatabase
from lynx_core.document_parser import PASSAGE_CHARS
from lynx_core.document_store import DocumentStore
from lynx_core.model_http import Cancelled
from lynx_core.permission_manager import PermissionManager
from lynx_core.profiles import ProfileStore
from lynx_core.record_forms import Actor
from lynx_core.record_selection import RecordScope, RecordSections, RowRole
from lynx_core.settings import LynxSettings
from lynx_core.turn import ForegroundTurn, TurnServices
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, TurnOutput, TurnRequest, Verification
from tests import test_measurement_context as diary
from tests import test_record_calculations as indexed
from tests import test_verified_records as verified

TR_PERSONAL = ("Pazartesi 4 km yürüdüm.", "Salı 10 km yürüdüm.")


class IndexedEvidenceTests(unittest.TestCase):
    assert_verified = verified.VerifiedRecords.assert_verified
    assert_unresolved = verified.VerifiedRecords.assert_unresolved

    def setUp(self) -> None:
        self.probe = indexed.RecordCalculations()
        self.connect = self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network")))
        self.addCleanup(self.connect.assert_not_called)

    def checked(self, out: TurnOutput, value: str, inputs: tuple[str, ...],
                steps: tuple[str, ...] = ("sum",), names: tuple[str, ...] = ("route.md",)) -> None:
        self.assert_verified(out, value, inputs, steps, names)
        self.assertTrue(out.report.indexed_records)
        self.assertEqual(out.report.evidence_verification, Verification.VERIFIED)
        self.assertEqual(out.report.arithmetic_verification, Verification.VERIFIED)
        self.assertEqual(replace(out.report, evidence_verification=Verification.INCONCLUSIVE).answer_verification,
                         Verification.INCONCLUSIVE)
        self.assertEqual(replace(out.report, arithmetic_verification=Verification.UNCHECKED).answer_verification,
                         Verification.UNCHECKED)

    def unresolved(self, out: TurnOutput, *names: str) -> None:
        self.assert_unresolved(out, *names)
        self.assertEqual(out.report.answer_verification, Verification.UNCHECKED)
        self.assertNotEqual(out.report.evidence_verification, Verification.VERIFIED)
        self.assertEqual(out.report.arithmetic_verification, Verification.UNCHECKED)

    def test_050_timed_and_explained_corrections_on_both_backends_and_profile_types(self) -> None:
        combinations = set()
        for fts, session in self.probe.storage_modes():
            combinations.add((fts, session is not None))
            for question, rows, status in (
                (diary.WALK, diary.PAIR, "- Cancelled at 8:00."),
                (diary.WALK, diary.PAIR, "• Cancelled (road closed)."),
                (diary.TR_WALK, TR_PERSONAL, "- Saat 8'de iptal edildi."),
                (diary.TR_WALK, TR_PERSONAL, "**Durum:** iptal edildi (yağmur)."),
            ):
                with self.subTest(fts=fts, protected=bool(session), status=status):
                    body = "\n".join(rows).ljust(PASSAGE_CHARS - 1) + "\n" + status
                    out = self.probe.ask({"diary.txt": body}, question, fts=fts, session=session)
                    self.checked(out, "4 km", rows[:1], names=("diary.txt",))
                    self.assertNotIn(status, repr(out))
        self.assertEqual(combinations, {(False, False), (False, True), (True, False), (True, True)})

    def test_050_unrelated_subjects_and_file_boundaries_do_not_move_an_annotation(self) -> None:
        for question, rows, extra in (
            (diary.WALK, diary.PAIR, "- Tuesday’s meeting was cancelled at 8:00."),
            (diary.WALK, diary.PAIR, "- Cancelled swim (rain)."),
            (diary.WALK, diary.PAIR, "Tuesday swim: 3 km\n- Cancelled at 08:00."),
            (diary.TR_WALK, TR_PERSONAL, "Salı toplantısı saat 8'de iptal edildi."),
            (diary.TR_WALK, TR_PERSONAL, "Salı yüzmesi iptal edildi (hava)."),
        ):
            with self.subTest(extra=extra):
                files = {"a.txt": "\n".join((*rows, extra)), "b.txt": "- Cancelled at 09:00."}
                self.checked(self.probe.ask(files, question, fts=False), "14 km", rows, names=("a.txt",))

    def test_050_named_change_beyond_the_excerpt_resolves_before_daily_conversion(self) -> None:
        extra = "Monday driving distance: 6 km"
        final = "Wednesday walking distance: 12 km"
        records = (diary.TUESDAY, diary.MONDAY, extra, final)
        text = "\n".join(records) + "\n" + "Background information.\n" * 88
        text += "Tuesday's walk was cancelled at 8:00 (heavy snow)."
        question = "In my notes, what is my average distance per day in meters, then add 2 m."
        for fts in (False, True):
            result = self.probe.ask(text, question, fts=fts)
            self.checked(result, "11002 m", records[1:], ("sum by day", "mean", "convert km → m", "add 2 m"))
            self.assertIn("Monday 10 km", result.answer)
            self.assertNotIn("Tuesday", result.answer)

    def test_050_uncertain_corrections_and_missing_amounts_never_allow_a_subtotal(self) -> None:
        for question, rows in (
            (diary.WALK, (diary.TUESDAY, "- Cancelled (illness).")),
            (diary.WALK, (*diary.PAIR, "- Cancelled at 8:00?")),
            (diary.WALK, (*diary.PAIR, "- Cancelled (or postponed?)")),
            (diary.WALK, (*diary.PAIR, "- Cancelled (rain).", "Status: completed")),
            (diary.WALK, (*diary.PAIR, "Tuesday swim: 2 km", "Tuesday was cancelled at 8:00.")),
            (diary.WALK, (*diary.PAIR, "Status: awaiting sign-off")),
            (diary.WALK, (diary.MONDAY, "Tuesday walking distance:")),
            (diary.WALK, (diary.MONDAY, "# Estimates", "### Morning", diary.TUESDAY)),
            (diary.TR_WALK, (*TR_PERSONAL, "Saat 8'de iptal edilmedi.")),
            (diary.TR_WALK, (TR_PERSONAL[0], "Salı yürüyüş rotası uzunluğu: 10 km")),
        ):
            with self.subTest(rows=rows), patch.object(tool_execution, "calculate", side_effect=AssertionError):
                self.unresolved(self.probe.ask("\n".join(rows), question))

    def test_050_audits_surround_the_real_calculator_and_use_fresh_streams(self) -> None:
        sequence = []
        streams = []
        audit = evidence_audit.audit_records

        def review(question, raw, proposal, **kwargs):
            sequence.append("audit")
            streams.append(raw)
            return audit(question, raw, proposal, **kwargs)

        def compute(request, *args, **kwargs):
            sequence.append("calculate")
            self.assertEqual((request.expression, request.unit), ("4", "km"))
            return calculate(request, *args, **kwargs)

        with (patch.object(evidence_audit, "audit_records", side_effect=review),
              patch.object(tool_execution, "calculate", side_effect=compute)):
            out = self.probe.ask("\n".join((*diary.PAIR, "- Cancelled (rain).")), diary.WALK)
        self.checked(out, "4 km", diary.PAIR[:1])
        self.assertEqual(sequence, ["audit", "calculate", "audit"])
        self.assertIsNot(streams[0], streams[1])

    def test_050_injected_auditor_veto_stops_initial_and_final_publication(self) -> None:
        audit = evidence_audit.audit_records
        for end in (1, 2):
            calls = 0

            def veto(*args, **kwargs):
                nonlocal calls
                calls += 1
                if calls == end:
                    raise TurnFailure(FailureKind.AMBIGUOUS, "Which entries are confirmed?")
                return audit(*args, **kwargs)

            with (self.subTest(end=end), patch.object(evidence_audit, "audit_records", side_effect=veto),
                  patch.object(tool_execution, "calculate", wraps=calculate) as worker):
                out = self.probe.ask("\n".join(diary.PAIR), diary.WALK)
                self.assertEqual(calls, end)
                self.assertEqual(worker.call_count, end - 1)
                self.unresolved(out, "route.md")
                self.assertEqual(out.answer, "Which entries are confirmed?")
                self.assertEqual(out.report.evidence_verification, Verification.INCONCLUSIVE)
                self.assertNotIn("14", str([step.detail for step in out.report.results]))

    def test_050_cancel_after_either_audit_revokes_pending_results(self) -> None:
        audit = evidence_audit.audit_records
        for end in (1, 2):
            calls = 0

            def interrupt(*args, **kwargs):
                nonlocal calls
                calls += 1
                verdict = audit(*args, **kwargs)
                if calls == end:
                    self.probe.turn.request.cancel.cancel()
                return verdict

            with (self.subTest(end=end), patch.object(evidence_audit, "audit_records", side_effect=interrupt),
                  patch.object(tool_execution, "calculate", wraps=calculate) as worker):
                with self.assertRaises(Cancelled):
                    self.probe.ask("\n".join(diary.PAIR), diary.WALK)
                self.assertEqual(calls, end)
                self.assertEqual(worker.call_count, end - 1)
                report = self.probe.turn.report()
                self.assertFalse(report.citations or report.successful_tools)
                self.assertEqual(report.answer_verification, Verification.UNCHECKED)
                self.assertEqual(report.evidence_verification, Verification.UNCHECKED)
                self.assertEqual(report.arithmetic_verification, Verification.UNCHECKED)
                for step in report.results:
                    self.assertEqual(step.failure, FailureKind.CANCELLED)
                    self.assertFalse(step.inputs or step.operations or "=" in step.detail)

    def test_050_common_classification_fault_cannot_authorize_a_plausible_wrong_total(self) -> None:
        # Markdown headings start new passages. The two measurements remain
        # separately citable, while the heading-only passage is unranked.
        for bad, locations in (
            ("Tuesday walking distance: around 10 km", ("lines 1–2",)),
            ("Tuesday walking distance goal: 10 km", ("lines 1–2",)),
            ("Tuesday overall walking distance: 10 km", ("lines 1–2",)),
            ("On Tuesday she walked 10 km.", ("lines 1–2",)),
            ("# Estimates\n## Morning\n" + diary.TUESDAY, ("line 1", "lines 3–4")),
            (diary.TUESDAY + "\n- Cancelled at 8:00.", ("lines 1–3",)),
        ):
            with (self.subTest(bad=bad),
                  patch("lynx_core.measurement_context._annotation", return_value=None),
                  patch("lynx_core.measurement_context.record_actor", return_value=Actor.NEUTRAL),
                  patch.object(RecordSections, "ambiguous", return_value=False),
                  patch("lynx_core.record_selection.row_role", return_value=RowRole.MEASUREMENT),
                  patch.object(evidence, "row_role", return_value=RowRole.MEASUREMENT),
                  patch.object(tool_execution, "row_role", return_value=RowRole.MEASUREMENT),
                  patch.object(evidence_audit, "audit_records", wraps=evidence_audit.audit_records) as review,
                  patch.object(tool_execution, "calculate", side_effect=AssertionError) as worker):
                out = self.probe.ask(diary.MONDAY + "\n" + bad, diary.WALK)
                review.assert_called_once()
                self.assertEqual(review.call_args.args[2].expected, 14)
                worker.assert_not_called()
                names = ("route.md",) * len(locations)
                self.unresolved(out, *names)
                citations = out.report.citations
                self.assertCountEqual([c.label for c in citations], [f"route.md · {loc}" for loc in locations])
                self.assertEqual(len({c.passage_id for c in citations}), len(locations))
                self.assertEqual(len({c.revision for c in citations}), 1)

    def test_050_filtered_inventory_cannot_drop_the_last_change_on_either_pass(self) -> None:
        original = DocumentStore.record_inventory
        correction = "- Cancelled (rain)."
        text = "\n".join(diary.PAIR) + "\n" + correction
        for late in (False, True):
            discard = not late

            def filtered(store, *args, **kwargs):
                for row in original(store, *args, **kwargs):
                    if not (discard and row[-1] == correction):
                        yield row

            def compute(*args, **kwargs):
                nonlocal discard
                discard = True
                return calculate(*args, **kwargs)

            with (self.subTest(late=late), patch.object(DocumentStore, "record_inventory", filtered),
                  patch.object(tool_execution, "calculate", side_effect=compute) as worker):
                result = self.probe.ask(text, diary.WALK)
                self.unresolved(result, "route.md")
                self.assertEqual(worker.call_count, int(late))

    def test_050_omitted_unranked_file_still_participates_in_independent_review(self) -> None:
        original = RecordScope.matches

        def omit(scope, row):
            return row != diary.TUESDAY and original(scope, row)

        for fts in (False, True):
            with (self.subTest(fts=fts), patch.object(RecordScope, "matches", omit),
                  patch.object(tool_execution, "possible_operand", side_effect=omit),
                  patch.object(tool_execution, "calculate", side_effect=AssertionError),
                  patch.object(evidence_audit, "audit_records", wraps=evidence_audit.audit_records) as review):
                files = {"a.txt": diary.MONDAY, "z.txt": diary.TUESDAY}
                result = self.probe.ask(files, diary.WALK, fts=fts)
                self.unresolved(result, "a.txt")
                review.assert_called_once()

    def test_050_spurious_operand_and_forged_expression_never_reach_calculation(self) -> None:
        original = evidence.passage_calculation
        for fault in ("repeat", "scale", "group"):
            def bad_selection(*args, **kwargs):
                proposed = original(*args, **kwargs)
                one = proposed.records[0]
                if fault == "repeat":
                    return replace(proposed, records=(one, one), inputs=(one.text, one.text))
                if fault == "scale":
                    return replace(proposed, request=replace(proposed.request, unit="m"))
                return replace(proposed, day_keys=("monday", "monday"))

            with (self.subTest(fault=fault), patch.object(tool_execution, "passage_calculation", bad_selection),
                  patch.object(tool_execution, "calculate", side_effect=AssertionError)):
                self.unresolved(self.probe.ask("\n".join(diary.PAIR), diary.WALK), "route.md")

    def test_050_checked_evidence_and_bad_worker_result_have_different_states(self) -> None:
        forged = MathResult("14", "4 + 10 = 14 km", Verification.VERIFIED, "Agrees.", "14")
        with patch.object(tool_execution, "calculate", return_value=forged):
            result = self.probe.ask("\n".join((*diary.PAIR, "- Cancelled at 8:00.")), diary.WALK)
        self.assert_unresolved(result, "route.md")
        self.assertEqual(result.report.evidence_verification, Verification.VERIFIED)
        self.assertEqual(result.report.arithmetic_verification, Verification.CONTRADICTED)
        self.assertNotIn("14", result.answer)

    def test_050_stale_evidence_revokes_all_statuses_and_handles(self) -> None:
        text = "\n".join((*diary.PAIR, "- Cancelled at 8:00."))
        with self.assertRaises(TurnFailure) as caught:
            self.probe.ask(text, diary.WALK, change="route.md")
        self.assertEqual(caught.exception.kind, FailureKind.STALE)
        report = self.probe.turn.report()
        self.assertFalse(report.citations or report.successful_tools)
        self.assertEqual(report.answer_verification, Verification.UNCHECKED)
        self.assertNotEqual(report.evidence_verification, Verification.VERIFIED)
        self.assertNotEqual(report.arithmetic_verification, Verification.VERIFIED)
        self.assertFalse(any(step.inputs or step.operations or "=" in step.detail for step in report.results))

    def test_050_observation_average_and_direct_arithmetic_keep_their_own_scope(self) -> None:
        rows = ("Average distance: 6 km", "Average distance: 10 km")
        partial = self.probe.ask("\n".join(rows), "In my notes, find average distance per day.")
        self.assertIn("= 8 km", partial.answer)
        self.assertIn("per observation", partial.answer)
        self.assertFalse(partial.report.results[-1].covers_question)
        self.assertEqual(partial.report.answer_verification, Verification.INCONCLUSIVE)
        self.assertEqual(partial.report.evidence_verification, Verification.INCONCLUSIVE)
        self.assertEqual(partial.report.arithmetic_verification, Verification.VERIFIED)
        with patch.object(evidence_audit, "audit_records", side_effect=AssertionError):
            direct = self.probe.ask(None, "Calculate (12-4)/2.")
            self.assertFalse(direct.report.indexed_records)
            self.assertEqual(direct.report.arithmetic_verification, Verification.VERIFIED)
            self.assertEqual(direct.report.evidence_verification, Verification.UNCHECKED)
            self.assertEqual(direct.report.answer_verification, Verification.VERIFIED)

    def test_050_reopened_protected_index_uses_original_text_without_reindex(self) -> None:
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        catalog = ProfileStore(home / "profile-catalog")
        profile = catalog.create("Notebook", "synthetic")
        source = home / "diary.txt"
        source.write_text("\n".join((*TR_PERSONAL, "- Saat 8'de iptal edildi.")), encoding="utf-8")

        def open_store(**kwargs) -> DocumentStore:
            manager = PermissionManager(home_dir=home, audit_path=home / "audit.jsonl")
            return DocumentStore(manager=manager, **kwargs)

        with (closing(catalog.unlock(profile.identifier, "synthetic")) as session, session.bound(),
              closing(open_store()) as initial,
              patch("lynx_core.document_store.index_text", return_value="earlier vocabulary")):
            key = initial.add("Diary", source)
            self.assertEqual(initial.refresh(key).indexed, 1)
            revision, = initial.connection.execute(
                "SELECT revision FROM documents WHERE collection_id=?", (key,),
            ).fetchone()
        with (closing(catalog.unlock(profile.identifier, "synthetic")) as session, session.bound(),
              closing(LynxDatabase()) as db,
              patch.object(DocumentStore, "refresh", side_effect=AssertionError("Unexpected refresh"))):
            reject = Mock(side_effect=AssertionError("Unexpected generation or lookup"))
            for fts in (True, False):
                services = TurnServices(
                    store=lambda **kw: open_store(use_fts=fts, **kw),
                    planner=reject, generate=reject, template=reject, file_router=reject, wiki_lookup=reject,
                )
                chat = db.start_conversation()
                message = db.save_message(chat, "user", diary.TR_WALK)
                request = TurnRequest(diary.TR_WALK, LynxSettings(), chat, message, collection_id=key)
                result = ForegroundTurn(db, request, services=services).run()
                self.checked(result, "4 km", TR_PERSONAL[:1], names=("diary.txt",))
                self.assertEqual(result.report.citations[0].revision, revision)
            reject.assert_not_called()
