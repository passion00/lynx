"""The verified expression must represent the user's whole question."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from lynx_core.calculation import MathKind, calculate, parse_calculation
from lynx_core.context_budget import TokenCounter
from lynx_core.database import LynxDatabase
from lynx_core.model_response import ModelResponse
from lynx_core.reasoning import TemplateOptions
from lynx_core.settings import LynxSettings
from lynx_core.tool_execution import Actions
from lynx_core.tool_plan import validate_plan
from lynx_core.turn import ForegroundTurn, TurnServices
from lynx_core.turn_types import (
    FailureKind, Mode, Operation, Tool, TurnFailure, TurnOutput, TurnRequest, Verification,
)


class CalculationIntentTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(LynxDatabase(root / "chat.db")))
        self.generate = Mock(return_value=ModelResponse("", "Full question received"))
        self.services = TurnServices(
            generate=self.generate, counter=lambda *_: TokenCounter(),
            template=lambda *_: TemplateOptions(),
            planner=Mock(side_effect=AssertionError("Unexpected planner")),
            file_router=Mock(side_effect=AssertionError("Unexpected file request")),
            wiki_lookup=Mock(side_effect=AssertionError("Unexpected lookup")),
        )

    def ask(self, prompt: str, mode: str = "auto") -> TurnOutput:
        chat = self.db.start_conversation()
        message = self.db.save_message(chat, "user", prompt)
        request = TurnRequest(prompt, LynxSettings(reasoning_mode=mode), chat, message)
        return ForegroundTurn(self.db, request, services=self.services).run()

    def test_numeric_follow_up_keeps_both_operations_and_operands(self) -> None:
        for prompt, value in (
            ("What is 20% of 70? Give me that result plus 2", 16),
            ("Calculate 8 + 5. Return the result times 3.", 39),
            ("What is 20 minus 8? Reply with that value divided by 4.", 3),
            ("6 * 7. Give me the answer - 50.", -8),
            ("80 sayısının yüzde 25'ini bul. Sonuca 7 ekle.", 27),
            ("Hesapla 17 + 5. Sonuçtan 30 çıkar.", -8),
            ("3 artı 4 kaçtır? Sonucu 5 ile çarp.", 35),
        ):
            with self.subTest(prompt=prompt):
                initial = parse_calculation(prompt)
                self.assertEqual(initial.kind, MathKind.NUMERIC)
                self.assertEqual(initial, parse_calculation(prompt, explicit=True))
                output = self.ask(prompt)
                self.assertIn(f"{initial.expression} = {value}\n", output.answer)
                self.assertIn(Tool.CALCULATOR, output.report.successful_tools)
                self.assertEqual(output.report.results[-1].verification, Verification.VERIFIED)
        self.generate.assert_not_called()

    def test_only_complete_format_suffixes_are_consumed(self) -> None:
        for prompt, value in (
            ("What is 25% of 44? Return the number only.", "11"),
            ("What is 3 plus 8? Reply only with the number.", "11"),
            ("Calculate 2 + 3. Give me the result times 4. Number only.", "20"),
            ("Hesapla 6 * 4. Yalnızca sayıyı yaz.", "24"),
            ("Hesapla 3 / 5. Sadece sonucu ver.", "0.6"),
            ("Calculate 1/7. Reply with the exact fraction only.", "1/7"),
        ):
            with self.subTest(prompt=prompt):
                answer = self.ask(prompt, mode="instant")
                self.assertEqual(answer.answer, value)
                self.assertEqual(answer.report.results[-1].verification, Verification.VERIFIED)
        self.generate.assert_not_called()

    def test_unsupported_extra_constraints_and_explanations_reach_generation_intact(self) -> None:
        for prompt in (
            "What is 20% of 70? Return that result only if it is odd.",
            "Calculate 9/4. Give the result rounded to one decimal place.",
            "Calculate 2+4. Explain why the sum is even.",
            "3+4. Return the number only. Now divide it by 2.",
            "Calculate 4+2. Reply with that result plus 3 and double it.",
            "3 artı 4 kaçtır? Yalnızca sonuç çiftse yaz.",
            "Hesapla 18/4. Sadece tam kısmını yaz.",
            "Hesapla 7+5. Sonucu açıkla.",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(parse_calculation(prompt))
                with self.assertRaises(TurnFailure) as failure:
                    parse_calculation(prompt, explicit=True)
                self.assertEqual(failure.exception.kind, FailureKind.AMBIGUOUS)
                result = self.ask(prompt)
                self.assertFalse(result.report.results)
                self.assertEqual(result.answer, "Full question received")
                self.assertIn(prompt, self.generate.call_args.args[0][-1]["content"])

    def test_planner_and_executor_reject_partial_or_reordered_arithmetic(self) -> None:
        prompt = "Calculate 11 - 3. Give me the result times 5."

        def plan(expression: str) -> str:
            return json.dumps({"steps": [{"tool": "calculator", "expression": expression}]})

        request = TurnRequest(prompt, LynxSettings(), 1, 1)
        for bad in ("11 - 3", "11 - 3 + 5", "(3 - 11)*5", "11 - 3*5"):
            with self.subTest(expression=bad):
                with self.assertRaises(TurnFailure) as failure:
                    validate_plan(plan(bad), prompt, documents=False, math=True)
                self.assertEqual(failure.exception.kind, FailureKind.PLAN)
                actions = Actions(request, lambda _: None, None)
                with self.assertRaises(TurnFailure):
                    actions.execute((Operation(Tool.CALCULATOR, bad),))
                self.assertFalse(any(step.success for step in actions.results))
        steps = validate_plan(plan("(11-3)*5"), prompt, documents=False, math=True)
        self.assertIn("= 40", Actions(request, lambda _: None, None).execute(steps))
        with self.assertRaises(TurnFailure):
            validate_plan(plan("11-3"), "Calculate 11-3. Explain it.", documents=False, math=True)

    def test_planned_spoken_operators_preserve_scope_and_formatting(self) -> None:
        for prompt, correct, wrong in (
            ("Calculate twice the sum of 4 and 5. Return the number only.", "2*(4+5)", "2*4+5"),
            ("Calculate half the difference between 9 and 5", "(9-5)/2", "(5-9)/2"),
            ("Hesapla 4 ile 5 toplamının iki katını. Yalnızca sayıyı yaz.", "2*(4+5)", "(4+5)/2"),
        ):
            with self.subTest(prompt=prompt):
                for expression in (correct, wrong):
                    raw = json.dumps({"steps": [{"tool": "calculator", "expression": expression}]})
                    if expression == wrong:
                        with self.assertRaises(TurnFailure):
                            validate_plan(raw, prompt, documents=False, math=True)
                    else:
                        steps = validate_plan(raw, prompt, documents=False, math=True)
                        self.services.planner = Mock(return_value=steps)
                        answer = self.ask(prompt)
                        self.services.planner.assert_called_once()
                        if expression == "2*(4+5)":
                            self.assertEqual(answer.answer, "18")
                        else:
                            self.assertIn("= 2", answer.answer)

    def test_iso_dates_use_conversation_while_explicit_subtraction_works(self) -> None:
        for prompt in ("What is 2026-12-29?", "2000-02-29", "2024-04-03 nedir?",
                       "2024-04-03 sonucu nedir?",
                       "2025-12-31 hangi güne denk gelir?", "What date is 2000-07-06?",
                       "2025-11-30 hangi gün?", "What day is 2027-01-01?"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(parse_calculation(prompt))
                result = self.ask(prompt)
                self.assertEqual(result.answer, "Full question received")
                self.assertEqual(result.report.results, ())
                self.assertEqual(result.report.decision.effective, Mode.INSTANT)
                self.assertEqual(self.generate.call_args.args[0][-1]["content"], prompt)
        with self.assertRaisesRegex(TurnFailure, "date"):
            calculate("2026-12-29")
        for prompt, answer in (
            ("calculate 2026 - 12 - 29", 1985), ("Calculate 2026-12-29", 1985),
            ("2024-05-01 hesapla", 2018), ("What is 23-12-29?", -18),
            ("-22 - 1 - 7", -30), ("What is 2000 - 10 - 12?", 1978),
            ("-2024-01-09", -2034), ("2 * 2026-12-29", 4011),
            ("What is 2026−12−29?", 1985),
        ):
            with self.subTest(prompt=prompt):
                result = self.ask(prompt)
                self.assertIn(f"= {answer}\n", result.answer)
                self.assertIn(Tool.CALCULATOR, result.report.successful_tools)
                self.assertEqual(result.report.results[-1].verification, Verification.VERIFIED)

    def test_si_case_is_preserved_on_both_sides_of_direct_conversions(self) -> None:
        for prompt, expected in (
            ("1 Mm to m", "1 Mm = 1000000 m"), ("1 Mg to kg", "1 Mg = 1000 kg"),
            ("1 Ms to s", "1 Ms = 1000000 s"), ("3 mm to m", "3 mm = 3/1000 m"),
            ("5 mg to kg", "5 mg = 1/200000 kg"), ("8 ms to s", "8 ms = 1/125 s"),
            ("1500 kg to Mg", "1500 kg = 3/2 Mg"), ("1 s to Ms", "1 s = 1/1000000 Ms"),
            ("CONVERT 2 MEGAMETRES TO mm", "2 Mm = 2000000000 mm"),
            ("2,5Mm'yi metreye çevir.", "2,5 Mm = 2500000 m"),
            ("1 kilogram kaç Mg'dir?", "1 kg = 1/1000 Mg"),
            ("32 °F in °C", "32 °F = 0 °C"),
            ("1 Mm² to square meters", "1 Mm² = 1000000000000 m²"),
            ("9 m^2 to Mm²", "9 m² = 9/1000000000000 Mm²"),
            ("4 mm² kaç m²?", "4 mm² = 1/250000 m²"),
        ):
            with self.subTest(prompt=prompt):
                output = self.ask(prompt)
                self.assertIn(expected, output.answer)
                self.assertEqual(output.report.results[-1].verification, Verification.VERIFIED)
        for prompt, kind in (("1 MS to s", FailureKind.UNSUPPORTED),
                             ("2 Mg² to m²", FailureKind.UNSUPPORTED), ("5 Mm to m²", FailureKind.DOMAIN),
                             ("1 m to MM", FailureKind.UNSUPPORTED), ("1 Mg to s", FailureKind.DOMAIN)):
            with self.subTest(prompt=prompt), self.assertRaises(TurnFailure) as caught:
                calculate(prompt)
            self.assertEqual(caught.exception.kind, kind)
        self.generate.assert_not_called()

    def test_number_only_equation_answers_keep_the_requested_variable(self) -> None:
        for prompt, label, expected in (
            ("Solve 8t − 2 = 14. Return only the value of t.", "t", "2"),
            ("Use symbolic math to solve 3y + 12 = 0. Give the value of y only.", "y", "-4"),
            ("Sembolik matematik aracını kullanarak 2z + 17 = 5 denklemini çöz. "
             "Yalnızca z değerini yaz.", "z", "-6"),
            ("Hesapla 3x + 2 = 5. Sadece x değerini ver.", "x", "1"),
        ):
            with self.subTest(prompt=prompt):
                parsed = parse_calculation(prompt)
                self.assertIsNotNone(parsed)
                self.assertEqual(parsed.variable, label)
                self.assertEqual(parsed, parse_calculation(prompt, explicit=True))
                outcome = self.ask(prompt)
                self.assertEqual(outcome.answer, expected)
                self.assertEqual(outcome.report.answer_verification, Verification.VERIFIED)
                self.assertIn(Tool.SYMBOLIC, outcome.report.successful_tools)
        for prompt in (
            "Solve 5z = 10. Return only the value of x.",
            "Solve 5t = 15 for t. Return only the value of y.",
            "4x + 1 = 13 denklemini çöz. Yalnızca z değerini yaz.",
        ):
            with self.subTest(prompt=prompt):
                outcome = self.ask(prompt)
                self.assertTrue(outcome.report.clarification)
                self.assertFalse(outcome.report.successful_tools)
                self.assertNotEqual(outcome.report.answer_verification, Verification.VERIFIED)
        for other in ("Calculate 7+3. Return only the value of y.",
                      "Solve 3x = 6. Return only the value of x if it is odd."):
            self.assertIsNone(parse_calculation(other))
        self.generate.assert_not_called()

    def test_equation_and_derivative_bind_the_requested_variable(self) -> None:
        for prompt in ("solve y^2 = 1 for x", "d/dx: y^2"):
            with self.subTest(prompt=prompt):
                parsed = parse_calculation(prompt)
                self.assertEqual(parsed.variable, "x")
                self.assertEqual(parse_calculation(prompt, explicit=True), parsed)
                output = self.ask(prompt)
                self.assertTrue(output.report.clarification)
                self.assertIn("variable", output.answer)
                self.assertNotIn("y = -1", output.answer)
                self.assertNotIn(Tool.SYMBOLIC, output.report.successful_tools)
                self.assertEqual(output.report.results[-1].failure, FailureKind.AMBIGUOUS)
        for prompt in (
            "d/dx x^2 at t=3", "d/dy: 7 at x=2", "Check y^2=1, y=1 for x",
            "solve y^2 = 1 for x for y", "integrate 3 dy from y=0 to z=2", "d/dq: 7",
        ):
            with self.subTest(prompt=prompt):
                output = self.ask(prompt)
                self.assertTrue(output.report.clarification)
                self.assertIn("variable", output.answer)
                self.assertFalse(output.report.successful_tools)
        for prompt, expected in (
            ("solve y^2 = 1 for y", "y = -1, 1"),
            ("solve for z: z^2 = 9", "z = -3, 3"),
            ("solve 5 = 5 for t", "solving for t) holds for all real numbers"),
            ("d/dy: y^2 at y=-3", "the value is -6"),
            ("d/dy: 17", "d/dy (17) = 0"),
            ("Differentiate 9 with respect to t at t=3", "At t = 3, the value is 0"),
            ("integrate 3 dy", "3*y + C"),
        ):
            with self.subTest(prompt=prompt):
                output = self.ask(prompt)
                self.assertIn(expected, output.answer)
                self.assertIn(Tool.SYMBOLIC, output.report.successful_tools)
                self.assertEqual(output.report.results[-1].verification, Verification.VERIFIED)
        self.generate.assert_not_called()

    def test_a_constant_equality_and_a_constant_equation_ask_different_questions(self) -> None:
        check = calculate("Verify 5 = 6")
        self.assertEqual(check.verification, Verification.CONTRADICTED)
        solutions = calculate("Solve 5 = 6 for y")
        self.assertEqual(solutions.verification, Verification.UNCHECKED)
        self.assertIn("solving for y", solutions.detail)
        self.assertEqual(solutions.value, "no solution")

    def test_two_sided_derivative_requires_an_original_domain_neighborhood(self) -> None:
        for formula, point, kind in (
            ("sqrt(x)^2", 0, FailureKind.DOMAIN),
            ("sqrt(2-x)^2", 2, FailureKind.DOMAIN),
            ("(x-4)^(1/2)*sqrt(x-4)", 4, FailureKind.DOMAIN),
            ("sqrt(-x^2)^2", 0, FailureKind.DOMAIN),
            ("(x^2-1)/(x-1)", 1, FailureKind.DOMAIN),
            ("abs(x)", 0, FailureKind.DOMAIN),
            ("sqrt(sin(x rad))^2", 0, FailureKind.UNSUPPORTED),
        ):
            with self.subTest(formula=formula):
                with self.assertRaises(TurnFailure) as failed:
                    self.ask(f"differentiate {formula} at x={point}")
                self.assertEqual(failed.exception.kind, kind)
                self.assertNotIn("limits agree", str(failed.exception))
        for formula, point, value in (
            ("sqrt(x)^2", 3, "1"), ("sqrt(x^2+2*x+1)^2", -1, "0"),
            ("(x^2-1)/(x-1)", 2, "1"), ("4*x^3", -2, "48"),
        ):
            with self.subTest(formula=formula):
                result = calculate(f"differentiate {formula} at x={point}")
                self.assertEqual(result.value, value)
                self.assertEqual(result.verification, Verification.VERIFIED)
                self.assertIn("limits agree", result.check)
        formula = calculate("differentiate sqrt(x)^2")
        self.assertEqual(formula.verification, Verification.UNCHECKED)
        self.assertIn("interior", formula.check)
        self.generate.assert_not_called()
