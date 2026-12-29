"""Construct bounded real expressions from grammar nodes in the disposable worker."""

from __future__ import annotations

import math
import statistics
from fractions import Fraction

import sympy as sp

from lynx_core.math_parser import (
    MAX_EXPONENT,
    MAX_FACTORIAL,
    MAX_OUTPUT,
    STATISTICS,
    Node,
    Parser,
    invalid,
    limit,
)
from lynx_core.turn_types import FailureKind, TurnFailure

SYMBOLS = {letter: sp.Symbol(letter, real=True) for letter in "xyzt"}
SYMBOLS["c"] = sp.Symbol("C", real=True)
X, C = SYMBOLS["x"], SYMBOLS["c"]


def domain(message: str) -> TurnFailure:
    return TurnFailure(FailureKind.DOMAIN, message)


def unsupported(message: str) -> TurnFailure:
    return TurnFailure(FailureKind.UNSUPPORTED, message)


def finite(value: sp.Expr) -> sp.Expr:
    if value.has(sp.nan, sp.zoo, sp.oo, -sp.oo) or value.is_finite is False:
        raise domain("Undefined or non-finite result.")
    if value.is_real is False:
        raise domain("This operation is outside the real domain.")
    if value.count_ops() > 250:
        raise limit("Result is too complex.")
    for n in value.atoms(sp.Rational):
        if max(int(n.p).bit_length(), int(n.q).bit_length()) > 4096:
            raise limit("Result exceeds the number size limit.")
    return value


def show(value: sp.Expr) -> str:
    finite(value)
    text = str(value).replace("**", "^")
    if len(text) > MAX_OUTPUT:
        raise limit("Result exceeds the display limit.")
    return text


def decimal(value: sp.Expr) -> str:
    if value.is_Integer:
        return show(value)
    if value.free_symbols:
        return ""
    approximate = value.evalf(12)
    if approximate.is_real is not True or approximate.is_finite is not True:
        raise domain("Cannot give a finite real approximation.")
    text = str(approximate)
    if "." in text and "e" not in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _statistic(name: str, values: list[sp.Expr]) -> sp.Expr:
    if any(not arg.is_number or arg.is_real is not True for arg in values):
        raise domain("Statistics require real numbers.")
    count = len(values)
    average = sum(values) / count
    if name == "mean":
        return average
    if name == "median":
        ordered = sorted(values)
        return (ordered[(count - 1) // 2] + ordered[count // 2]) / 2
    sample = name in ("samplevariance", "stdev", "sample_stddev")
    if sample and count < 2:
        raise domain("A sample needs at least two numbers.")
    variance = sum((x - average) ** 2 for x in values) / (count - int(sample))
    return variance if name.endswith("variance") else sp.sqrt(variance)


class Expression:
    """Keep original denominator and real-domain conditions even after cancellation."""

    def __init__(self, variables: str = ""):
        self.variables = variables
        self.conditions: list[sp.Basic] = []
        self.symbols: set[sp.Symbol] = set()

    def require(self, condition: sp.Basic, message: str) -> None:
        if condition == sp.false:
            raise domain(message)
        if condition != sp.true:
            self.conditions.append(condition)

    def permits(self, values: dict) -> bool:
        conditions = [test.subs(values) for test in self.conditions]
        if sp.false in conditions:
            return False
        if any(test != sp.true for test in conditions):
            raise unsupported("The original domain could not be confirmed for this value.")
        return True

    def require_interior(self, variable: sp.Symbol, point: sp.Expr) -> None:
        """Prove a two-sided real neighborhood using the original grammar conditions."""
        values = {variable: point}
        if not self.permits(values):
            raise domain("The point is outside the original domain.")
        uncertain = "Could not establish a two-sided neighborhood in the original domain."
        for test in self.conditions:
            # Grammar primitives are continuous wherever their own (also
            # recorded) conditions hold. Strict restrictions are open there.
            if isinstance(test, (sp.Unequality, sp.StrictGreaterThan)):
                continue
            if not isinstance(test, sp.GreaterThan):
                raise unsupported(uncertain)
            radicand = test.lhs - test.rhs
            value = radicand.subs(values)
            if value.is_positive:
                continue
            if not value.is_zero or not radicand.is_polynomial(variable):
                raise unsupported(uncertain)
            # At a polynomial zero, the first nonzero local term must have
            # even order and positive coefficient. Bound the extra work.
            term = radicand
            for order in range(1, 5):
                term = finite(sp.diff(term, variable))
                if term == 0:
                    break
                coefficient = term.subs(values)
                if coefficient.is_zero:
                    continue
                if order % 2 == 0 and coefficient.is_positive:
                    break
                if coefficient.is_zero is False and (order % 2 or coefficient.is_negative):
                    raise domain("The original domain has no two-sided neighborhood here.")
                raise unsupported(uncertain)
            else:
                raise unsupported(uncertain)

    def domain_note(self) -> str:
        if not self.conditions:
            return ""
        restrictions = []
        for condition in self.conditions:
            if isinstance(condition, sp.Unequality) and len(condition.free_symbols) == 1:
                variable = next(iter(condition.free_symbols))
                roots = sp.solveset(condition.lhs - condition.rhs, variable, sp.S.Reals)
                if isinstance(roots, sp.FiniteSet):
                    restrictions.extend(f"{variable} ≠ {show(root)}" for root in roots)
                    continue
            restrictions.append(str(condition).replace("**", "^"))
        return " Real domain requires " + ", ".join(dict.fromkeys(restrictions)) + "."

    def parse(self, text: str) -> sp.Expr:
        return self.build(Parser(text).parse())

    def build(self, tree: Node) -> sp.Expr:
        op = tree.op
        if tree.number is not None:
            return sp.Rational(tree.number.numerator, tree.number.denominator)
        if op in SYMBOLS:
            if op not in self.variables:
                raise unsupported("Unexpected variable. Supply a value or name one variable.")
            self.symbols.add(SYMBOLS[op])
            return SYMBOLS[op]
        if op in ("pi", "e"):
            return sp.pi if op == "pi" else sp.E
        args = [self.build(arg) for arg in tree.args]
        a = args[0]
        if op in STATISTICS:
            value = _statistic(op, args)
        elif op in ("pos", "neg"):
            value = a if op == "pos" else -a
        elif op == "%":
            value = a / 100
        elif op == "!":
            if not a.is_Integer or not 0 <= a <= MAX_FACTORIAL:
                raise limit("Factorial requires a whole number from 0 to 100.")
            value = sp.factorial(a)
        elif op == "+":
            value = a + args[1]
        elif op == "-":
            value = a - args[1]
        elif op == "*":
            value = a * args[1]
        elif op == "/":
            self.require(sp.Ne(args[1], 0), "Division by zero.")
            value = a / args[1]
        elif op == "^":
            exponent = args[1]
            if a == sp.E and exponent.free_symbols:
                value = self._exp(exponent)
            else:
                if (not exponent.is_Rational or abs(exponent.p) > MAX_EXPONENT
                        or exponent.q > 12):
                    raise limit("Use a rational power with numerator up to 100 and denominator up to 12.")
                if exponent <= 0:
                    self.require(sp.Ne(a, 0), "Zero cannot be raised to this power.")
                if exponent.q % 2 == 0:
                    self.require(sp.Ge(a, 0), "Even roots require a nonnegative value.")
                for number in a.atoms(sp.Rational):
                    bits = max(int(number.p).bit_length(), int(number.q).bit_length())
                    if bits * abs(exponent.p) > 4096:
                        raise limit("Power exceeds the number size limit.")
                for inner in a.atoms(sp.Pow):
                    if inner.exp.is_Rational and abs(inner.exp * exponent) > MAX_EXPONENT:
                        raise limit("Combined powers exceed 100.")
                if exponent.q > 1 and exponent.q % 2:
                    value = sp.real_root(a, exponent.q) ** exponent.p
                else:
                    value = a ** exponent
        elif op in ("sqrt", "root", "cbrt"):
            degree = args[1] if op == "root" else sp.Integer(2 if op == "sqrt" else 3)
            if not degree.is_Integer or not 2 <= degree <= 12:
                raise limit("Root degree must be a whole number from 2 to 12.")
            if degree % 2 == 0:
                self.require(sp.Ge(a, 0), "Even roots require a nonnegative value.")
            value = sp.real_root(a, degree)
        elif op == "abs":
            value = sp.Abs(a)
        elif op == "exp":
            value = self._exp(a)
        elif op in ("log", "ln", "log2", "log10"):
            self.require(sp.Gt(a, 0), "Logarithms require a positive value.")
            value = sp.log(a) if op == "ln" else sp.log(a, 2 if op == "log2" else 10)
        elif op[:3] in ("sin", "cos", "tan"):
            angle = a if op.endswith("_rad") else a * sp.pi / 180
            if op.startswith("tan"):
                self.require(sp.Ne(sp.cos(angle), 0), "Tangent is undefined at this angle.")
            value = {"sin": sp.sin, "cos": sp.cos, "tan": sp.tan}[op[:3]](angle)
        else:
            raise invalid()
        return finite(value)

    @staticmethod
    def _exp(arg: sp.Expr) -> sp.Expr:
        if arg.has(sp.exp) or (not arg.free_symbols and abs(arg) > 100):
            raise limit("Exponential growth exceeds the supported range.")
        return sp.exp(arg)


def recompute(tree: Node) -> Fraction | float:
    """Independent arithmetic using the standard library, after growth checks."""
    op = tree.op
    if tree.number is not None:
        return tree.number
    if op in ("pi", "e"):
        return math.pi if op == "pi" else math.e
    args = [recompute(child) for child in tree.args]
    a = args[0]
    if op in STATISTICS:
        return {
            "mean": statistics.mean, "median": statistics.median,
            "variance": statistics.pvariance, "samplevariance": statistics.variance,
            "pstdev": statistics.pstdev, "population_stddev": statistics.pstdev,
            "stddev": statistics.pstdev, "stdev": statistics.stdev,
            "sample_stddev": statistics.stdev,
        }[op](args)
    if op in ("pos", "neg"):
        return a if op == "pos" else -a
    if op == "!":
        if not 0 <= a <= MAX_FACTORIAL or a != int(a):
            raise ArithmeticError
        return Fraction(math.factorial(int(a)))
    if op == "%":
        return a / 100
    if op == "+":
        return a + args[1]
    if op == "-":
        return a - args[1]
    if op == "*":
        return a * args[1]
    if op == "/":
        return a / args[1]
    if op == "^":
        power = args[1]
        if abs(power) > MAX_EXPONENT:
            raise ArithmeticError
        if isinstance(a, Fraction) and isinstance(power, Fraction):
            if max(a.numerator.bit_length(), a.denominator.bit_length()) * abs(power) > 4096:
                raise ArithmeticError
        if a < 0 and isinstance(power, Fraction) and power.denominator % 2:
            return (-1 if power.numerator % 2 else 1) * ((-a) ** power)
        return a ** power
    if op == "root":
        return math.copysign(abs(float(a)) ** (1 / float(args[1])), a)
    if op in ("abs", "sqrt", "cbrt", "exp", "ln", "log", "log2", "log10"):
        return {"abs": abs, "sqrt": math.sqrt, "cbrt": math.cbrt, "exp": math.exp,
                "ln": math.log, "log": math.log10, "log2": math.log2, "log10": math.log10}[op](a)
    angle = float(a) if op.endswith("_rad") else math.radians(a)
    return {"sin": math.sin, "cos": math.cos, "tan": math.tan}[op[:3]](angle)
