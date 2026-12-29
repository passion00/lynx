"""Small matrix operations on expressions from the closed numeric grammar."""

from __future__ import annotations

import itertools
import re

import sympy as sp

from lynx_core.calculation import MathResult
from lynx_core.math_parser import MAX_MATRIX, MAX_TOKENS, Parser, invalid, limit
from lynx_core.math_values import Expression, decimal, domain, show, unsupported
from lynx_core.turn_types import Verification

_ARRAY = re.compile(r"\[\s*\[[^][]+\](?:\s*,\s*\[[^][]+\])*\s*\]")


def _operation(text: str, groups: list[re.Match]) -> str:
    if not 1 <= len(groups) <= 2:
        raise invalid("Use a matrix such as [[1,2],[3,4]].")
    prefix = text[:groups[0].start()].strip()
    suffix = text[groups[-1].end():].strip()
    if len(groups) == 1:
        if prefix.endswith("(") and suffix == ")":
            prefix = prefix[:-1].strip()
            suffix = ""
        if not prefix and suffix in {"determinanti", "matrisinin determinanti"}:
            return "det"
        operation = re.fullmatch(
            r"(?:(?:find|get) )?(?:the )?(det|determinant|determinanti|inverse|transpose|trace)"
            r"(?: of)?(?: (?:the )?matrix)?", prefix,
        )
        if suffix or not operation:
            raise unsupported("Choose determinant, trace, inverse or transpose.")
        return "det" if operation[1].startswith("det") else operation[1]
    middle = text[groups[0].end():groups[1].start()].strip()
    if not suffix:
        if (prefix, middle) in {("", "+"), ("add", "and"), ("add", "to")}:
            return "add"
        if (prefix, middle) in {("", "*"), ("multiply", "and"), ("multiply", "by")}:
            return "multiply"
    raise unsupported("Use matrix addition or multiplication.")


def _arrays(groups: list[re.Match]) -> list[sp.Matrix]:
    total = 0
    arrays = []
    for group in groups:
        rows = re.split(r"\]\s*,\s*\[", group[0][1:-1].strip()[1:-1])
        entries = [row.split(",") for row in rows]
        if len(entries) > MAX_MATRIX or max(map(len, entries)) > MAX_MATRIX:
            raise limit("Matrices are limited to 4 rows and 4 columns.")
        if len(set(map(len, entries))) != 1:
            raise invalid("Rows must have equal length.")
        parsers = [[Parser(item.strip()) for item in row] for row in entries]
        total += sum(len(parser.items) for row in parsers for parser in row)
        if total > MAX_TOKENS:
            raise limit("Matrix entries exceed 160 tokens.")
        arrays.append([[parser.parse() for parser in row] for row in parsers])
    return [sp.Matrix([[Expression().build(item) for item in row] for row in rows])
            for rows in arrays]


def _determinant(matrix: sp.Matrix) -> sp.Expr:
    """Independent signed expansion, at most 4! terms."""
    n = matrix.rows
    value = sp.Integer(0)
    for order in itertools.permutations(range(n)):
        inversions = sum(x > y for i, x in enumerate(order) for y in order[i + 1:])
        value += (-1) ** inversions * sp.prod(matrix[i, j] for i, j in enumerate(order))
    return value


def matrix_result(text: str) -> MathResult:
    groups = list(_ARRAY.finditer(text))
    op = _operation(text, groups)
    first, *rest = _arrays(groups)
    if first.rows != first.cols and op in {"det", "trace", "inverse"}:
        raise domain("This operation needs a square matrix.")
    if op == "multiply":
        second = rest[0]
        if first.cols != second.rows:
            raise domain("Matrix dimensions do not match for multiplication.")
        result = first * second
        matches = all(
            sp.simplify(result[i, j] - sum(first[i, k] * second[k, j]
                                           for k in range(first.cols))) == 0
            for i in range(result.rows) for j in range(result.cols)
        )
        check = "Checked row and column products."
    elif op == "add":
        second = rest[0]
        if first.shape != second.shape:
            raise domain("Matrix dimensions must match for addition.")
        result = first + second
        matches = result - second == first
        check = "Subtracting the second matrix recovers the first."
    elif op == "det":
        result = first.det()
        matches = sp.simplify(result - _determinant(first)) == 0
        check = "Checked with ad − bc." if first.rows == 2 else "Checked by signed expansion."
    elif op == "inverse":
        if first.det() == 0:
            raise domain("A singular matrix has no inverse.")
        result = first.inv()
        matches = first * result == sp.eye(first.rows)
        check = "Product is the identity matrix."
    elif op == "transpose":
        result = first.T
        matches = result.T == first
        check = "Transposing twice recovers the input."
    else:
        result = first.trace()
        matches = result == sum(first[i, i] for i in range(first.rows))
        check = "Checked the diagonal sum."
    if not matches:
        raise unsupported("Could not confirm the matrix result.")
    if isinstance(result, sp.MatrixBase):
        value = "[" + ", ".join("[" + ", ".join(show(v) for v in row) + "]"
                                 for row in result.tolist()) + "]"
        approx = ""
    else:
        value, approx = show(result), decimal(result)
    return MathResult(value, f"{text} = {value}", Verification.VERIFIED, check, approx)
