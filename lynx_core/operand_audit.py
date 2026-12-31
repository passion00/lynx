"""Bind independently supported occurrences to a complete calculator request."""

from __future__ import annotations

import re
from fractions import Fraction
from typing import TYPE_CHECKING

from lynx_core.calculation import MathKind, MathRequest
from lynx_core.document_search import ACTIVITIES, record_terms, terms
from lynx_core.math_parser import literal
from lynx_core.record_evidence import Observation, RecordQuestion, RowRole
from lynx_core.turn_types import FailureKind, TurnFailure

if TYPE_CHECKING:
    from lynx_core.evidence import EvidenceCalculation


def _invalid() -> TurnFailure:
    return TurnFailure(FailureKind.AMBIGUOUS, "Which labeled measurements, units and steps should I use?")


def _check_order(q: RecordQuestion, items: tuple[Observation, ...], bound: EvidenceCalculation) -> None:
    if q.days:
        dates = [next(iter(item.days), "") for item in items]
        if set(dates) != set(q.days):
            raise _invalid()
        if q.task != "difference" and dates != sorted(dates, key=q.days.index):
            raise _invalid()
    if q.labels:
        matches = [(terms(row.text) | record_terms(row.text)) & q.labels for row in bound.records]
        if (any(len(names) != 1 for names in matches) or set.union(*matches) != q.labels
                or not q.labels <= ACTIVITIES and len(items) != len(q.labels)):
            raise _invalid()
    if q.task != "difference":
        return
    if len(items) != 2:
        raise _invalid()
    # Verify the signed roles independently of ranking or expression order.
    keys = [terms(row.text) | record_terms(row.text) for row in bound.records]
    first, second = keys[0] - keys[1], keys[1] - keys[0]
    start = re.search(r"\bsubtract\b.+?\bfrom\b(.+)", q.query)
    if not start:
        start = re.search(r"\bfrom\b(.+?)\bsubtract\b", q.query)
    if start:
        origin = terms(start[1])
    elif re.search(r"\bcikar\w*\b", q.query):
        origin = terms(" ".join(re.findall(r"\b(\w+?)'?n?(?:dan|den|tan|ten)\b", q.query)))
    else:
        origin = terms(re.split(r"\b(?:and|ve|ile|minus|eksi)\b", q.query, maxsplit=1)[0])
    if first.isdisjoint(origin) or not second.isdisjoint(origin):
        raise _invalid()


def check_operands(
    q: RecordQuestion, items: tuple[Observation, ...], bound: EvidenceCalculation,
) -> None:
    """Reconstruct the expected expression from supported amounts, never from worker output.

    Evaluate in *recorded* units and convert at the end. The main calculation
    independently works in standard units before applying the result scale.
    """
    _check_order(q, items, bound)
    amounts = [amount for item in items for amount in item.quantities]
    if (not 1 <= len(amounts) <= 16 or len({amount.unit for amount in amounts}) != 1
            or q.task in ("difference", "product", "area") and len(amounts) != 2):
        raise _invalid()
    unit = amounts[0].unit
    if q.source_unit and q.source_unit != unit:
        raise _invalid()
    target = q.target_unit or unit
    if target and (not unit or unit.dimension != target.dimension):
        raise _invalid()
    average = any(item.role == RowRole.AVERAGE for item in items)
    if average != bound.observation_mean or average and any(item.activities or item.days for item in items):
        raise _invalid()
    days = tuple(next(iter(item.days), "") for item in items) if q.daily and not average else ()
    if bound.day_keys != days or days and not all(days):
        raise _invalid()

    values = [literal(a.number.replace(",", ".")) for a in amounts]
    if any(number != amount.value for number, amount in zip(values, amounts, strict=True)):
        raise _invalid()
    numbers = [amount.number for amount in amounts]
    steps = [q.task]
    output = target.symbol if target else ""
    kind = MathKind.NUMERIC
    groups: dict[str, list[int]] = {}
    for index, day in enumerate(days):
        groups.setdefault(day, []).append(index)
    suffix = f" {unit.symbol}" if unit else ""
    totals = tuple(
        f"{day.title()} {sum(values[i] for i in indexes)}{suffix}"
        for day, indexes in groups.items()
    )
    if totals != bound.day_totals:
        raise _invalid()

    if q.task == "convert":
        if not unit or not q.target_unit or len(values) != 1:
            raise _invalid()
        kind = MathKind.CONVERT
        output = ""
        expression = f"{numbers[0]} {unit.symbol} {target.symbol}"
        expected = (values[0] * unit.factor + unit.offset - target.offset) / target.factor
        steps = [f"convert {unit.symbol} → {target.symbol}"]
    elif q.task in {"area", "product"}:
        expression = " * ".join(numbers)
        expected = values[0] * values[1]
        if q.task == "area":
            if (not unit or unit.dimension != "length"
                    or set().union(*(item.fields for item in items)) != {"width", "height"}):
                raise _invalid()
            scale = unit.factor / target.factor
            output += "²"
            if unit != target:
                expression += f" * ({scale})^2"
            expected *= scale ** 2
        elif unit:
            raise _invalid()
    else:
        if q.task == "mean":
            if groups:
                steps.insert(0, "sum by day")
                numbers = [" + ".join(numbers[i] for i in indexes) for indexes in groups.values()]
            expression = "mean(" + "; ".join(numbers) + ")"
            expected = sum(values, Fraction()) / len(numbers)
        elif q.task == "sum":
            expression = " + ".join(numbers)
            expected = sum(values, Fraction())
        elif q.task == "difference":
            expression = " - ".join(numbers)
            expected = values[0] - values[1]
        else:
            raise _invalid()
        if unit and target != unit:
            scale = unit.factor / target.factor
            expected *= scale
            expression = f"({expression}) * ({scale})"
            if q.task == "mean" and unit.offset != target.offset:
                delta = (unit.offset - target.offset) / target.factor
                expected += delta
                expression += f" + ({delta})"
            steps.append(f"convert {unit.symbol} → {target.symbol}")

    if q.follow:
        op, token, extra_unit = q.follow
        value = literal(token.replace(",", "."))
        if q.task not in {"mean", "sum", "difference"} or extra_unit != (target if op in "+-" else None):
            raise _invalid()
        if op == "+":
            expected += value
        elif op == "-":
            expected -= value
        elif op == "*":
            expected *= value
        elif op == "/" and value:
            expected /= value
        else:
            raise _invalid()
        operation = {"+": "add", "-": "subtract", "*": "multiply by", "/": "divide by"}[op]
        steps.append(f"{operation} {token}" + (f" {extra_unit.symbol}" if extra_unit else ""))
        expression = f"({expression}) {op} ({token})"
    if (expected != bound.expected or tuple(steps) != bound.operations
            or MathRequest(kind, expression, unit=output) != bound.request):
        raise _invalid()
