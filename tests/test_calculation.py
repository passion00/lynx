from __future__ import annotations

import subprocess
import unittest
from dataclasses import asdict
from unittest.mock import patch

from lynx_core.arithmetic import basic
from lynx_core.calculation import MathKind, MathRequest, MathResult, calculate, parse_calculation
from lynx_core.isolated import run_isolated
from lynx_core.math_parser import Parser
from lynx_core.model_http import Cancellation, Cancelled
from lynx_core.turn_types import FailureKind, TurnFailure, Verification


def evaluate_example(text: str) -> MathResult:
    """Unit-test the two worker implementations with small, known expressions."""
    from lynx_core.algebra import evaluate

    request = parse_calculation(text, explicit=True)
    values = asdict(request)
    values["allow_correction"] = True
    return MathResult(**(basic(values) or evaluate(values)))


class CalculatorTests(unittest.TestCase):
    def test_exact_rational_and_precedence_in_disposable_workers(self) -> None:
        for expression, expected in (
            ("1/3 + 1/6", "1/2"), ("-2^2", "-4"), ("2^3^2", "512"),
            ("1.25e-2 × 200", "5/2"), ("(3+1)! / 2", "12"), ("0,1 + 0,2", "3/10"),
            ("-2^-3", "-1/8"), ("20% of 150", "30"),
        ):
            with self.subTest(expression=expression):
                result = calculate(expression)
                self.assertEqual(result.value, expected)
                self.assertEqual(result.verification, Verification.VERIFIED)

    def test_language_and_numeric_precision(self) -> None:
        self.assertEqual(calculate("12,5 ile 0,48 sayılarının çarpımı kaçtır?").value, "6")
        self.assertEqual(calculate("400 sayısının yüzde 12’sini bul").value, "48")
        self.assertIn("12 significant digits", calculate("1/3").detail)
        self.assertIsNone(parse_calculation("Tell me about pi."))
        self.assertIsNone(parse_calculation("What does this print?\nprint(5 * 7)"))

    def test_plain_binary_operators_in_both_languages(self) -> None:
        for text, result in (("What is 8 divided by 2?", "4"), ("3,5 artı 1,5 kaçtır?", "5"),
                             ("4 times 5", "20"), ("6 çarpı -2", "-12")):
            self.assertEqual(evaluate_example(text).value, result, text)

    def test_statistics_and_unambiguous_separators(self) -> None:
        for text, expected in (
            ("mean(1; 2; 6)", "3"), ("median(1,5; 2,5; 3)", "5/2"),
            ("3, 6, 7, 9 dizisinin medyanı kaçtır?", "13/2"),
            ("population standard deviation of 1, 3", "1"),
            ("sample standard deviation of 2, 4, 6", "2"),
            ("variance(2, 4, 4, 6)", "2"),
        ):
            self.assertEqual(evaluate_example(text).value, expected, text)
        with self.assertRaises(TurnFailure) as raised:
            calculate("mean(1,2)")
        self.assertEqual(raised.exception.kind, FailureKind.AMBIGUOUS)
        with self.assertRaisesRegex(TurnFailure, "two"):
            evaluate_example("stdev(2)")

    def test_mixed_separators_and_exact_requested_fraction(self) -> None:
        with self.assertRaises(TurnFailure) as failure:
            evaluate_example("mean(1,2, 3)")
        self.assertEqual(failure.exception.kind, FailureKind.AMBIGUOUS)
        result = evaluate_example("1/7")
        self.assertEqual(result.answer(True, exact=True), "1/7")
        self.assertEqual(result.answer(True), "0.142857142857")

    def test_list_separator_disambiguation_is_local_to_the_function(self) -> None:
        for text in ("mean(1,2)+mean(1;3)", "mean(1,2)+root(8,3)", "mean(mean(1,2);4)"):
            with self.subTest(text=text), self.assertRaises(TurnFailure) as failure:
                Parser(text).parse()
            self.assertEqual(failure.exception.kind, FailureKind.AMBIGUOUS)
        self.assertEqual(evaluate_example("mean(1,5; 2,5) + root(8,3)").value, "4")

    def test_bounded_recomputation_reports_lost_precision(self) -> None:
        result = evaluate_example("(1e100 + 1) - 1e100")
        self.assertEqual(result.value, "1")
        self.assertEqual(result.verification, Verification.INCONCLUSIVE)
        self.assertEqual(evaluate_example("(-8)^(1/3)").verification, Verification.VERIFIED)
        self.assertEqual(evaluate_example("root(27,3)").value, "3")
        self.assertEqual(evaluate_example("√25").value, "5")
        self.assertEqual(evaluate_example("sin(30) degrees").value, "1/2")

    def test_roots_logs_and_explicit_angles(self) -> None:
        for text, expected in (
            ("sqrt(9)", "3"), ("cbrt(-8)", "-2"), ("root(16;4)", "2"),
            ("log10(1000) + ln(e)", "4"), ("log₂(8)", "3"), ("sin(30°)", "1/2"),
            ("cos(pi/3 rad)", "1/2"), ("tan(45, deg)", "1"),
        ):
            self.assertEqual(evaluate_example(text).value, expected, text)
        with self.assertRaisesRegex(TurnFailure, "radians"):
            evaluate_example("sin(45)")

    def test_unit_round_trips_and_dimensions(self) -> None:
        for text, expected in (
            ("2,5 km kaç metredir?", "2500"), ("convert 1 inch to cm", "127/50"),
            ("1 kg in grams", "1000"), ("2.75 hours to seconds", "9900"),
            ("32 °F in °C", "0"), ("-40 C in F", "-40"), ("0 °C in K", "5463/20"),
        ):
            self.assertEqual(calculate(text).value, expected, text)
        for bad in ("1 m to kg", "convert 5 blargs to m", "-274 C in K"):
            with self.assertRaises(TurnFailure):
                calculate(bad)

    def test_inflected_units_and_temperature_names(self) -> None:
        for text, expected in (
            ("2,5 km'yi metreye çevir.", "2500"), ("1,5 kilometreyi metreye çevir", "1500"),
            ("3 saati dakikaya çevir", "180"), ("10 cm'yi m'ye çevir", "1/10"),
            ("2,5 km kaç m'dir?", "2500"), ("2,5 kg kaç gram yapar?", "2500"),
            ("68 degrees Fahrenheit to degrees Celsius", "20"),
        ):
            with self.subTest(text=text):
                self.assertEqual(evaluate_example(text).value, expected)
        with self.assertRaises(TurnFailure):
            evaluate_example("2 unknown'u metreye çevir")

    def test_real_domain_and_zero_division(self) -> None:
        for bad in ("1/0", "0^0", "0^-1", "sqrt(-1)", "log(-2)", "ln(0)", "tan(90 deg)"):
            with self.subTest(bad=bad), self.assertRaises(TurnFailure) as error:
                evaluate_example(bad)
            self.assertEqual(error.exception.kind, FailureKind.DOMAIN)

    def test_allowlist_before_any_evaluation(self) -> None:
        for bad in ("__import__('os')", "read('a')", "f(x)", "x.__class__", "lambda:1",
                    "2 3", "2;3", "2+{3}", "x[0]", "nan", "Infinity", "3!!", "x()",
                    "5" * 33, "1e100000000", "(" * 20 + "2" + ")" * 20, "2+" * 100 + "1"):
            with self.subTest(bad=bad), self.assertRaises(TurnFailure):
                Parser(bad).parse()

    def test_exponent_factorial_input_and_matrix_limits(self) -> None:
        for bad in ("5" * 600, "2^999", "2^2^20", "(10^90)^90", "101!",
                    "determinant [[1,2,3,4,5]]"):
            with self.subTest(bad=bad), self.assertRaises(TurnFailure):
                calculate(bad)

    def test_real_equations_and_explicit_verification(self) -> None:
        roots = calculate("x² − 5x + 6 = 0")
        self.assertEqual(roots.value, "2, 3")
        self.assertEqual(roots.verification, Verification.VERIFIED)
        self.assertEqual(evaluate_example("Solve x^2 + 1 = 0").value, "no solution")
        self.assertIn("all real", evaluate_example("solve x=x").value)
        self.assertEqual(evaluate_example("Check x² - 1 = 0, x=2").verification,
                         Verification.CONTRADICTED)
        self.assertEqual(evaluate_example("solve 7x - 13 = 50").value, "9")
        with self.assertRaisesRegex(TurnFailure, "one variable"):
            evaluate_example("solve x + y = 2")

    def test_check_uses_the_named_variable_and_supports_either_order(self) -> None:
        for prompt in ("Check t² = 4, t=2", "Does z = -2 satisfy z² = 4?",
                       "Check x = 2 for x² − 5x + 6 = 0"):
            self.assertEqual(evaluate_example(prompt).verification, Verification.VERIFIED)
        for prompt in ("Check y²=4, x=2", "Check x = 2 for y^2 = 4",
                       "Differentiate y^2 at x=3", "Integrate y^2 dx"):
            with self.subTest(prompt=prompt), self.assertRaises(TurnFailure) as error:
                evaluate_example(prompt)
            self.assertEqual(error.exception.kind, FailureKind.AMBIGUOUS)

    def test_constant_equations_are_checks_and_do_not_invent_a_variable(self) -> None:
        good = evaluate_example("Verify 1/6 + 1/3 = 1/2")
        self.assertEqual(good.verification, Verification.VERIFIED)
        self.assertIn("Difference = 0", good.check)
        bad = evaluate_example("Check 9*9 = 80")
        self.assertEqual(bad.verification, Verification.CONTRADICTED)
        self.assertIn("Left = 81", bad.detail)
        self.assertIn("Difference = 1", bad.check)

    def test_symbolic_domain_and_cancellation_before_substitution(self) -> None:
        result = evaluate_example("simplify (x^2-1)/(x-1)")
        self.assertIn("x ≠ 1", result.detail)
        self.assertEqual(result.value, "x + 1")
        self.assertEqual(evaluate_example("solve (x^2-1)/(x-1) = 2").value, "no solution")
        with self.assertRaisesRegex(TurnFailure, "excluded"):
            evaluate_example("Check (x^2-1)/(x-1) = 2, x=1")
        self.assertIn("(x - 1)", evaluate_example("factor x^2-1").value)

    def test_calculus_and_unevaluated_integrals(self) -> None:
        self.assertEqual(evaluate_example("Derivative of x^3 at x=-2").value, "12")
        self.assertEqual(evaluate_example("differentiate x^2").value, "2*x")
        self.assertIn("x ≠ 0", evaluate_example("differentiate sqrt(x)").detail)
        self.assertEqual(evaluate_example("differentiate y^2 at y=3").value, "6")
        self.assertEqual(evaluate_example("integrate 3x² + 2 from 1 to 4").value, "69")
        self.assertIn("+ C", evaluate_example("integrate 2x").value)
        self.assertIn("Abs(x + 1)", evaluate_example("integrate 1/(x + 1)").value)
        with self.assertRaisesRegex(TurnFailure, "continuous"):
            evaluate_example("integrate 1/x from -1 to 2")
        with self.assertRaisesRegex(TurnFailure, "elementary"):
            evaluate_example("integrate exp(-x^2)")
        with self.assertRaisesRegex(TurnFailure, "two-sided"):
            evaluate_example("differentiate abs(x) at x=0")

    def test_matrix_operations(self) -> None:
        self.assertEqual(evaluate_example("determinant of [[4,7],[-2,3]]").value, "26")
        self.assertEqual(evaluate_example("inverse [[1,2],[0,1]]").verification,
                         Verification.VERIFIED)
        self.assertEqual(evaluate_example("transpose [[1,2]]").value, "[[1], [2]]")
        self.assertEqual(evaluate_example("multiply [[1,2]] and [[2],[3]]").value, "[[8]]")
        with self.assertRaisesRegex(TurnFailure, "singular"):
            evaluate_example("inverse [[1,1],[2,2]]")

    def test_matrix_rejects_extra_operations_and_checks_all_cells(self) -> None:
        for bad in ("det [[1]] ignored", "det [[1]] + 4", "trace junk [[1]]",
                    "add [[1]] or [[2]]", "transpose [[1,2],[3]]",
                    "multiply [[1,2]] and [[2]]", "inverse [[1,2]]", "det [[open(3)]]"):
            with self.subTest(bad=bad), self.assertRaises(TurnFailure):
                evaluate_example(bad)
        result = evaluate_example("det([[1,2,3],[0,1,2],[0,0,1]])")
        self.assertEqual(result.value, "1")
        self.assertEqual(result.verification, Verification.VERIFIED)
        self.assertEqual(evaluate_example("add [[1]] and [[2]]").value, "[[3]]")

    def test_ode_corrects_once_and_confirms_by_substitution(self) -> None:
        result = calculate("y′ + 2y = x; y = C exp(−2x) + x/2")
        self.assertEqual(result.verification, Verification.CONTRADICTED)
        self.assertEqual(result.value, "1/2")
        self.assertIn("Subtract 1/4", result.correction)
        self.assertIn("residual = 0", result.correction)
        self.assertTrue(result.correction_verified)
        self.assertIn("constant shift", result.check)
        good = evaluate_example("Check y = C exp(-2x) + x/2 - 1/4 for y' + 2y = x")
        self.assertEqual(good.verification, Verification.VERIFIED)

    def test_ode_uses_the_whole_initial_condition_or_declines_ambiguity(self) -> None:
        result = evaluate_example("y' + 2y = 0; y = exp(-2x); y(0) = 1 + sqrt(4)")
        self.assertEqual(result.verification, Verification.CONTRADICTED)
        self.assertIn("Initial-condition residual = -2", result.check)
        for data in ("y(0) = 1; y(1) = 2", "y(0) =", "y(0) = 1 + unknown", "C = 1"):
            with self.subTest(data=data), self.assertRaises(TurnFailure):
                evaluate_example(f"y' + 2y = 0; y = exp(-2x); {data}")

    def test_ode_never_verifies_a_different_left_side(self) -> None:
        for left in ("-y'", "2*y'", "2 y'", "3 + y'", "y' + 1 + y", "y' + y/y"):
            with self.subTest(left=left), self.assertRaises(TurnFailure):
                evaluate_example(f"{left} = 1; y = x")
        for text in ("y' = 1; y = x", "y' - 1/2 y = 0; y = exp(x/2)",
                     "Does y = exp(-2x) satisfy y' + 2*y = 0?",
                     "y' + (1/3)y = 1; y = 3; initial condition: y(0) = 3"):
            with self.subTest(text=text):
                self.assertEqual(evaluate_example(text).verification, Verification.VERIFIED)
        self.assertIsNone(parse_calculation("Translate 'y' to Turkish."))

    def test_ode_initial_condition_and_unsupported_forms(self) -> None:
        result = evaluate_example("For y′ + 2y = 8 and y(0) = 1, find y(ln 2)")
        self.assertEqual(result.decimal, "3.25")
        bad = evaluate_example("y' + 2y = 0; y = exp(-2x); y(0) = 3")
        self.assertEqual(bad.verification, Verification.CONTRADICTED)
        self.assertIn("Initial-condition residual = -2", bad.check)
        self.assertIn("Initial condition also verified", bad.correction)
        with self.assertRaises(TurnFailure):
            evaluate_example("y' + y^2 = x")
        with self.assertRaises(TurnFailure) as missing:
            parse_calculation("Check y' + 3y = 0")
        self.assertEqual(missing.exception.kind, FailureKind.MISSING)


class IsolationTests(unittest.TestCase):
    def test_pre_cancelled_input_never_starts_a_child(self) -> None:
        token = Cancellation()
        token.cancel()
        with patch("lynx_core.isolated.subprocess.Popen") as start:
            with self.assertRaises(Cancelled):
                calculate(MathRequest(MathKind.NUMERIC, "2+2"), token)
        start.assert_not_called()

    def test_stop_or_deadline_reaps_the_owned_child(self) -> None:
        for stop in (True, False):
            token = Cancellation()
            children = []

            def start(*args, create=subprocess.Popen, **kwargs):
                child = create(*args, **kwargs)
                children.append(child)
                if stop:
                    token.cancel()
                return child

            with patch("lynx_core.isolated.subprocess.Popen", side_effect=start):
                with self.assertRaises(Cancelled if stop else TurnFailure) as failure:
                    calculate("solve x^2 = 2", token, timeout=2 if stop else 0.04)
            if not stop:
                self.assertEqual(failure.exception.kind, FailureKind.TIMEOUT)
            self.assertEqual(len(children), 1)
            self.assertIsNotNone(children[0].returncode)
            self.assertTrue(children[0].stdout.closed)

    def test_worker_crash_and_unknown_task_have_safe_failures(self) -> None:
        with patch("lynx_core.isolated._ENTRY", "absent.py"):
            with self.assertRaises(TurnFailure) as error:
                calculate("1+2")
            self.assertEqual(error.exception.kind, FailureKind.WORKER)
            self.assertNotIn("absent", str(error.exception))
        with self.assertRaises(TurnFailure):
            run_isolated("shell", b"", Cancellation())
        with patch("lynx_core.calculation.run_isolated", return_value={"verification": "verified"}):
            with self.assertRaises(TurnFailure) as invalid:
                calculate("2+2")
            self.assertEqual(invalid.exception.kind, FailureKind.WORKER)
