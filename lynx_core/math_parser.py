"""A small expression grammar. Its output contains only tokens and child nodes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from lynx_core.turn_types import FailureKind, TurnFailure

MAX_INPUT = 512
MAX_TOKENS = 160
MAX_DEPTH = 16
MAX_EXPONENT = 100
MAX_DIGITS = 32
MAX_MATRIX = 4
MAX_FACTORIAL = 100
MAX_OUTPUT = 2048

STATISTICS = frozenset({
    "mean", "median", "stdev", "pstdev", "variance", "samplevariance", "stddev",
    "population_stddev", "sample_stddev",
})
FUNCTIONS = STATISTICS | {
    "abs", "sqrt", "root", "cbrt", "exp", "ln", "log", "log10", "log2",
    "sin", "cos", "tan", "sind", "cosd", "tand", "sin_rad", "cos_rad", "tan_rad",
    "sin_deg", "cos_deg", "tan_deg",
}
_SUPERSCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_OPERATORS = str.maketrans({"−": "-", "–": "-", "×": "*", "·": "*", "÷": "/", "π": "pi",
                            "′": "'", "’": "'", "°": " deg "})
_NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_TOKEN = re.compile(rf"{_NUMBER}|[A-Za-z][A-Za-z_0-9]*|[-+*/^%!();,]")
_NAMES = FUNCTIONS | {"x", "y", "t", "z", "c", "pi", "e", "deg", "rad", "degrees", "radians"}
_LIST = re.compile(r"\b(?:" + "|".join(sorted(STATISTICS)) + r")\s*\(")


def normalize_math(text: str) -> str:
    text = text.translate(_OPERATORS).replace("**", "^")
    text = re.sub(r"√\s*(\d+(?:[.,]\d+)?)", r"sqrt(\1)", text).replace("√", "sqrt")
    text = re.sub(r"\b(sin|cos|tan)\s*\(([^()]+)\)\s*(deg(?:rees)?|rad(?:ians)?)\b",
                  r"\1(\2 \3)", text, flags=re.I)
    text = text.replace("log₁₀", "log10").replace("log₂", "log2")
    return re.sub(
        rf"⁻?[{_SUPERSCRIPTS}]+",
        lambda match: "^" + match[0].translate(str.maketrans("⁻" + _SUPERSCRIPTS, "-0123456789")),
        text,
    )


def invalid(message: str = "Invalid expression. Check the operators and parentheses.") -> TurnFailure:
    return TurnFailure(FailureKind.INVALID, message)


def limit(message: str) -> TurnFailure:
    return TurnFailure(FailureKind.LIMIT, message)


def literal(token: str) -> Fraction:
    if not re.fullmatch(rf"[+-]?{_NUMBER}", token):
        raise invalid("Use a finite decimal number.")
    mantissa, _, exponent = token.lower().partition("e")
    if len(mantissa.replace(".", "")) > MAX_DIGITS:
        raise limit("Use at most 32 digits in a number.")
    if exponent and (len(exponent) > 4 or abs(int(exponent)) > MAX_EXPONENT):
        raise limit("Scientific exponent exceeds 100.")
    return Fraction(Decimal(token))


def _check_lists(text: str) -> None:
    """A semicolon only disambiguates decimal commas in its own argument list."""
    for start in _LIST.finditer(text):
        depth = 0
        decimal_comma = separator = False
        for index in range(start.end(), len(text)):
            item = text[index]
            if item == "(":
                depth += 1
            elif item == ")":
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0:
                if item == ";":
                    separator = True
                elif (item == "," and text[index - 1].isdigit()
                      and text[index + 1:index + 2].isdigit()):
                    decimal_comma = True
        if decimal_comma and not separator:
            raise TurnFailure(FailureKind.AMBIGUOUS,
                              "Which numbers are in the list? Separate them with semicolons.")


def tokens(text: str) -> list[str]:
    if not 0 < len(text) <= MAX_INPUT:
        raise limit("Use an expression of 1 to 512 characters.")
    text = normalize_math(text).strip().lower()
    # Comma without following whitespace is a decimal separator. In a list
    # require an unambiguous separator before interpreting decimal commas.
    # A root always needs two arguments. A lone comma between integer arguments
    # is a separator here. For a decimal radicand use root(12,5; 3).
    text = re.sub(r"\broot\s*\(([+-]?\d+),(\d+)\)", r"root(\1;\2)", text)
    _check_lists(text)
    text = re.sub(r"(?<=[0-9]),(?=[0-9])", ".", text)
    result: list[str] = []
    offset = 0
    while offset < len(text):
        if text[offset].isspace():
            offset += 1
            continue
        match = _TOKEN.match(text, offset)
        if not match:
            raise invalid("Unsupported character in expression.")
        token = match[0]
        offset = match.end()
        if token[0].isalpha() and token not in _NAMES:
            raise invalid("Unsupported name or function.")
        if len(result) >= MAX_TOKENS:
            raise limit("Expression exceeds 160 tokens.")
        result.append(token)
    return result


@dataclass(frozen=True)
class Node:
    op: str
    args: tuple[Node, ...] = ()
    number: Fraction | None = None


class Parser:
    def __init__(self, text: str):
        self.items = tokens(text)
        self.index = 0

    def peek(self) -> str:
        return self.items[self.index] if self.index < len(self.items) else ""

    def take(self) -> str:
        value = self.peek()
        if not value:
            raise invalid()
        self.index += 1
        return value

    def parse(self) -> Node:
        tree = self._expression(0, 0)
        if self.peek():
            raise invalid()
        return tree

    def _expression(self, binding: int, depth: int) -> Node:
        if depth > MAX_DEPTH:
            raise limit("Expression nesting exceeds 16 levels.")
        token = self.take()
        if token in ("-", "+"):
            result = Node("neg" if token == "-" else "pos", (self._expression(25, depth + 1),))
        elif token == "(":
            result = self._expression(0, depth + 1)
            if self.take() != ")":
                raise invalid()
        elif token in FUNCTIONS:
            result = self._function(token, depth + 1)
        elif token in ("x", "y", "z", "t", "c", "pi", "e"):
            result = Node(token)
        elif token[0].isdigit() or token[0] == ".":
            result = Node("number", number=literal(token))
        else:
            raise invalid()

        while op := self.peek():
            if op in ("!", "%"):
                if 40 <= binding:
                    break
                self.take()
                if result.op in ("!", "%"):
                    raise invalid("Repeated postfix operators are unsupported.")
                result = Node(op, (result,))
                continue
            implicit = op in {"x", "y", "z", "t", "c", "pi", "e", "("} or op in FUNCTIONS
            if implicit:
                op = "*"
            precedence = {"+": 10, "-": 10, "*": 20, "/": 20, "^": 30}.get(op, 0)
            if precedence <= binding:
                break
            if not implicit:
                self.take()
            right = self._expression(precedence - int(op == "^"), depth + 1)
            result = Node(op, (result, right))
        return result

    def _function(self, name: str, depth: int) -> Node:
        if self.take() != "(":
            raise invalid("Use parentheses around the arguments.")
        args = [self._expression(0, depth)]
        if name in ("sin", "cos", "tan"):
            if self.peek() in (",", ";"):
                self.take()
            angle = self.take()
            if angle not in ("deg", "rad", "degrees", "radians"):
                raise TurnFailure(FailureKind.AMBIGUOUS,
                                  "Is the angle in degrees or radians? Use deg or rad.")
            name += "_" + angle[:3]
        else:
            while self.peek() in (",", ";"):
                if len(args) >= 48:
                    raise limit("Use at most 48 values.")
                self.take()
                args.append(self._expression(0, depth))
        if self.take() != ")":
            raise invalid()
        if name not in STATISTICS and len(args) != (2 if name == "root" else 1):
            raise invalid("Wrong number of function arguments.")
        return Node(name, tuple(args))
