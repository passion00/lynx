"""Fast path for exact rational arithmetic without importing the symbolic engine."""

from __future__ import annotations

import math
from dataclasses import asdict
from decimal import Decimal, localcontext
from fractions import Fraction

from lynx_core.calculation import MathKind, MathResult, numeric_detail
from lynx_core.math_parser import MAX_EXPONENT, MAX_FACTORIAL, MAX_OUTPUT, Node, Parser, limit
from lynx_core.turn_types import FailureKind, TurnFailure, Verification
from lynx_core.units import convert


def _exact(tree: Node) -> Fraction | None:
    op = tree.op
    if tree.number is not None:
        return tree.number
    if op not in ("pos", "neg", "!", "%", "+", "-", "*", "/", "^"):
        return None
    left = _exact(tree.args[0])
    if left is None:
        return None
    if op == "pos":
        return left
    if op == "neg":
        return -left
    if op == "%":
        return left / 100
    if op == "!":
        if left.denominator != 1 or not 0 <= left <= MAX_FACTORIAL:
            raise limit("Factorial requires a whole number from 0 to 100.")
        return Fraction(math.factorial(int(left)))
    right = _exact(tree.args[1])
    if right is None:
        return None
    if op == "^":
        if right.denominator != 1:
            return None
        if abs(right) > MAX_EXPONENT or max(
            left.numerator.bit_length(), left.denominator.bit_length()
        ) * abs(right) > 4096:
            raise limit("Power exceeds the exponent or number size limit.")
        if not left and right <= 0:
            raise TurnFailure(FailureKind.DOMAIN, "Zero cannot be raised to this power.")
        result = left ** int(right)
    elif op == "+":
        result = left + right
    elif op == "-":
        result = left - right
    elif op == "*":
        result = left * right
    else:
        if not right:
            raise TurnFailure(FailureKind.DOMAIN, "Division by zero.")
        result = left / right
    if max(result.numerator.bit_length(), result.denominator.bit_length()) > 4096:
        raise limit("Result exceeds the number size limit.")
    return result


def _decimal(tree: Node) -> Decimal:
    if tree.number is not None:
        return Decimal(tree.number.numerator) / Decimal(tree.number.denominator)
    values = [_decimal(node) for node in tree.args]
    a = values[0]
    if tree.op == "!":
        if not 0 <= a <= MAX_FACTORIAL or a != a.to_integral_value():
            raise ArithmeticError
        return Decimal(math.prod(range(1, int(a) + 1)))
    if tree.op == "%":
        return a * Decimal("0.01")
    if tree.op in ("pos", "neg"):
        return a if tree.op == "pos" else -a
    b = values[1]
    if tree.op == "^":
        if abs(b) > MAX_EXPONENT or b != b.to_integral_value():
            raise ArithmeticError
        return a ** b
    if tree.op == "+":
        return a + b
    if tree.op == "-":
        return a - b
    if tree.op == "*":
        return a * b
    return a / b


def _steps(tree: Node) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Collect operands and operations in evaluation order from the parsed expression."""
    names = {"+": "add", "-": "subtract", "*": "multiply", "/": "divide", "^": "power",
             "pos": "positive", "neg": "negate", "!": "factorial", "%": "percent"}
    inputs = []
    operations = []

    def visit(node: Node) -> None:
        if node.number is not None:
            inputs.append(str(node.number))
            return
        for child in node.args:
            visit(child)
        operations.append(names[node.op])

    visit(tree)
    return tuple(inputs), tuple(operations)


def basic(payload: dict) -> dict | None:
    text = payload["expression"]
    if payload["kind"] == MathKind.CONVERT:
        return asdict(convert(text))
    if payload["kind"] != MathKind.NUMERIC:
        return None
    tree = Parser(text).parse()
    value = _exact(tree)
    if value is None:
        return None
    with localcontext() as context:
        context.prec = 60
        numeric = Decimal(value.numerator) / Decimal(value.denominator)
        try:
            check = _decimal(tree)
            matched = abs(numeric - check) <= abs(numeric) * Decimal("1e-45")
        except ArithmeticError:
            matched = False
        number = str(value) if value.denominator == 1 else f"{numeric:.12g}"
    detail = numeric_detail(text, str(value), number, payload.get("unit", ""))
    if len(detail) > MAX_OUTPUT - 80:
        raise limit("Result exceeds the display limit.")
    inputs, operations = _steps(tree)
    result = MathResult(
        str(value), detail, Verification.VERIFIED if matched else Verification.INCONCLUSIVE,
        "Decimal recomputation agrees." if matched else "Decimal check lost precision.", number,
        inputs=inputs, operations=operations,
    )
    return asdict(result)
