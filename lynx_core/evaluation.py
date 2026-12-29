"""Offline bilingual exam contracts. No model, benchmark prompts or answer table here."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from fractions import Fraction
from pathlib import Path

from lynx_core.turn_types import Tool

CATEGORIES = {
    "logic": 20, "math": 20, "programming": 15, "memory": 15,
    "tools": 15, "turkish": 10, "uncertainty": 5,
}
TOOLS = frozenset({Tool.CALCULATOR, Tool.SYMBOLIC, Tool.SEARCH})
_BASE = {"id", "category", "lang", "prompt", "expected", "check"}
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)(?:[eE][+-]?[0-9]{1,3})?")


@dataclass(frozen=True)
class Scenario:
    """Only this portion of a case is visible to the runner."""

    prompt: str = field(repr=False)
    history: tuple[str, ...] = field(default=(), repr=False)
    documents: tuple[tuple[str, str], ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    lang: str
    scenario: Scenario
    check: str
    expected: str | float | int = field(repr=False)
    tolerance: float = 0
    requires: frozenset[Tool] = frozenset()


class Status(StrEnum):
    CORRECT = "correct"
    INCORRECT = "incorrect"
    MISSING_TOOL = "missing_tool"
    MANUAL = "manual"
    FAILED = "failed"
    TIMEOUT = "timeout"
    SKIPPED = "skipped"


def _text(value: object, maximum: int = 4096) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= maximum and bool(value.strip())
            and "\x00" not in value and not re.search(r"[\ud800-\udfff]", value))


def _number(value: object) -> bool:
    return type(value) in (int, float) and len(str(value)) < 100 and math.isfinite(value)


def fixture_name(name: str) -> str:
    if (not _text(name, 120) or not re.fullmatch(r"[\w][\w .-]*\.(?:md|txt)", name, re.I)
            or ".." in name or Path(name).name != name):
        raise ValueError("Unsafe fixture basename")
    return name


def parse_case(raw: dict) -> Case:
    if (not isinstance(raw, dict) or not _BASE.issubset(raw)
            or set(raw) - _BASE - {"history", "documents", "requires", "tolerance"}):
        raise ValueError("Invalid case keys")
    category, lang, check = raw["category"], raw["lang"], raw["check"]
    if (not isinstance(category, str) or category not in CATEGORIES or lang not in ("en", "tr")
            or not _text(raw["id"], 48) or not re.fullmatch(rf"{category}-[0-9]{{2}}", raw["id"])
            or not 1 <= int(raw["id"][-2:]) <= CATEGORIES[category]
            or not _text(raw["prompt"]) or check not in ("number", "exact", "manual")):
        raise ValueError("Invalid case header")
    if (check == "manual") != (category == "uncertainty"):
        raise ValueError("Manual cases require an uncertainty rubric")
    if check == "number":
        if (not _number(raw["expected"]) or not _number(raw.get("tolerance"))
                or raw["tolerance"] < 0):
            raise ValueError("Expected finite number and nonnegative absolute tolerance")
    elif "tolerance" in raw or not _text(raw["expected"]):
        raise ValueError("Invalid exact answer or manual rubric")
    history = raw.get("history", [])
    if (not isinstance(history, list) or len(history) > 32
            or not all(_text(entry) for entry in history)
            or ("history" in raw) != (category == "memory") or (category == "memory" and not history)):
        raise ValueError("Invalid ordered memory history")
    requires = raw.get("requires", [])
    if (not isinstance(requires, list) or not all(isinstance(op, str) and op in TOOLS for op in requires)
            or len(set(requires)) != len(requires) or ("requires" in raw) != (category == "tools")
            or (category == "tools" and not requires) or len(requires) > 2):
        raise ValueError("Invalid required operations")
    documents = raw.get("documents", {})
    needs_docs = Tool.SEARCH in requires
    if (not isinstance(documents, dict) or len(documents) > 10
            or ("documents" in raw) != needs_docs or bool(documents) != needs_docs
            or not all(_text(content, 64_000) for content in documents.values())):
        raise ValueError("Invalid document fixtures")
    fixtures = tuple((fixture_name(name), content) for name, content in documents.items())
    if len({unicodedata.normalize("NFC", name).casefold() for name in documents}) != len(fixtures):
        raise ValueError("Duplicate fixture names")
    return Case(
        raw["id"], category, lang, Scenario(raw["prompt"], tuple(history), fixtures),
        check, raw["expected"], raw.get("tolerance", 0), frozenset(Tool(t) for t in requires),
    )


def validate_cases(data: list) -> list[Case]:
    if not isinstance(data, list) or len(data) != sum(CATEGORIES.values()):
        raise ValueError("Expected exactly 100 cases")
    cases = [parse_case(item) for item in data]
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Repeated case ID")
    if Counter(case.category for case in cases) != CATEGORIES:
        raise ValueError("Incorrect category counts")
    if Counter(case.check for case in cases) != {"number": 50, "exact": 45, "manual": 5}:
        raise ValueError("Incorrect scoring counts")
    if Counter(case.lang for case in cases) != {"en": 50, "tr": 50}:
        raise ValueError("Incorrect language counts")
    return cases


def load_cases(path: Path) -> list[Case]:
    def unique(pairs: list[tuple[str, object]]) -> dict:
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Repeated JSON field")
        return dict(pairs)

    with path.open("rb") as source:
        encoded = source.read(1_048_577)
    if len(encoded) > 1_048_576:
        raise ValueError("Exam too large")
    data = json.loads(encoded.decode("utf-8"), object_pairs_hook=unique)
    return validate_cases(data)


def score_case(case: Case, answer: str, successful: frozenset[Tool] = frozenset()) -> Status:
    if not isinstance(answer, str) or not answer.strip():
        return Status.FAILED
    if case.check == "manual":
        return Status.MANUAL
    if not case.requires.issubset(successful):
        return Status.MISSING_TOOL
    clean = unicodedata.normalize("NFC", answer.strip())
    if case.check == "exact":
        correct = clean == unicodedata.normalize("NFC", case.expected.strip())
    elif len(clean) <= 256 and _NUMBER.fullmatch(clean):
        try:
            number = Decimal(clean.replace(",", "."))
            correct = (number.is_finite()
                       and abs(Fraction(number) - Fraction(str(case.expected)))
                       <= Fraction(str(case.tolerance)))
        except (ValueError, InvalidOperation):
            correct = False
    else:
        correct = False
    return Status.CORRECT if correct else Status.INCORRECT


def counts(records: list[dict]) -> dict:
    totals = Counter(record["status"] for record in records)
    scored = sum(totals[state] for state in (Status.CORRECT, Status.INCORRECT, Status.MISSING_TOOL))
    automatic = sum(row["check"] != "manual" for row in records)
    return {
        "scheduled": len(records), "automatic_scheduled": automatic,
        "automatic_scored": scored, "automatic_unscored": automatic - scored,
        "accuracy": totals[Status.CORRECT] / scored if scored else None,
        **{state.value: totals[state] for state in Status},
    }


def summarize(records: list[dict]) -> dict:
    result = {"total": counts(records)}
    for key in ("lang", "category"):
        result[key] = {value: counts([record for record in records if record[key] == value])
                       for value in sorted({record[key] for record in records})}
    return result
