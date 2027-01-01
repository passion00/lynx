"""Turn-local evidence values and lexical primitives. No selection or relevance rules."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from hashlib import sha256

from lynx_core.document_search import record_word
from lynx_core.math_parser import literal
from lynx_core.memory_text import fold
from lynx_core.record_forms import Actor, OPERAND
from lynx_core.turn_types import FailureKind, TurnFailure
from lynx_core.units import UNITS, Unit, fold_units

# Bound the whole calculation, including unranked material. A prefix can never
# establish that all measurements (and later changes) have been seen.
MAX_LINES = 16_384
MAX_CHARACTERS = 2_000_000
MAX_LABELS = 65_536
MAX_QUANTITIES = 8_192
MAX_PER_LINE = 64
MAX_REFERENTS = 512
MAX_CHANGES = 256
MAX_SECTIONS = 64


def too_much_evidence() -> TurnFailure:
    return TurnFailure(FailureKind.AMBIGUOUS, "Which smaller set of files contains the measurements?")


class RowRole(StrEnum):
    MEASUREMENT = "measurement"
    SUMMARY = "summary"
    AVERAGE = "average"
    INTENTION = "intention"
    UNCERTAIN = "uncertain"
    EXCLUDED = "excluded"
    CONTEXT = "context"


class Completion(StrEnum):
    RECORDED = "recorded"
    PROPOSED = "proposed"
    RETRACTED = "retracted"
    UNKNOWN = "unknown"


class Exactness(StrEnum):
    EXACT = "exact"
    QUALIFIED = "qualified"
    MISSING = "missing"


class Disposition(StrEnum):
    INCLUDE = "include"
    EXCLUDE = "exclude"
    UNRESOLVED = "unresolved"
    CONTEXT = "context"


class Reason(StrEnum):
    SUPPORTED = "supported"
    OBSERVATION = "observation"
    OTHER_PARTICIPANT = "other participant"
    OUTSIDE = "outside requested records"
    HEADING = "section heading"
    INTENTION = "planned only"
    RETRACTION = "retracted"
    ANNOTATION = "annotation"
    AMBIGUOUS_TARGET = "ambiguous target"
    CONFLICT = "conflicting evidence"
    QUALIFIED = "qualified measurement"
    INCOMPLETE = "missing measurement"
    ROUTE = "completion unknown"
    SECTION = "uncertain section"
    SUMMARY = "possible overlap"
    AUTHOR = "uncertain participant"


class Change(StrEnum):
    RETRACT = "retract"
    CONFIRM = "confirm"
    QUESTION = "question"


@dataclass(frozen=True, slots=True, repr=False)
class RecordQuestion:
    """The constraints stated by the user, without any passage-derived decisions."""

    task: str
    query: str
    days: tuple[str, ...]
    labels: frozenset[str]
    qualifiers: frozenset[str]
    quantity: str
    actor: Actor
    actual_only: bool
    daily: bool
    source_unit: Unit | None
    target_unit: Unit | None
    follow: tuple[str, str, Unit | None] | None


@dataclass(frozen=True, slots=True)
class Occurrence:
    collection: str
    revision: str
    passage: int
    position: int


@dataclass(frozen=True, slots=True)
class Span:
    """Half-open character offsets in the original nonempty, trimmed indexed line."""

    occurrence: Occurrence
    start: int
    end: int


@dataclass(frozen=True, slots=True, repr=False)
class Label:
    span: Span
    canonical: str


@dataclass(frozen=True, slots=True, repr=False)
class Quantity:
    span: Span
    number: str
    value: Fraction | None
    unit: Unit | None


@dataclass(frozen=True, slots=True, repr=False)
class Section:
    span: Span
    level: int
    role: RowRole | None
    owner: Actor
    labels: tuple[Label, ...]


@dataclass(frozen=True, slots=True, repr=False)
class Correction:
    span: Span
    fingerprint: bytes
    change: Change
    actor: Actor
    labels: tuple[Label, ...]
    subject: frozenset[str]
    quantities: tuple[Quantity, ...]
    sections: tuple[Section, ...]
    targets: tuple[Occurrence, ...]
    disposition: Disposition
    reason: Reason


@dataclass(frozen=True, slots=True, repr=False)
class Observation:
    span: Span
    fingerprint: bytes
    quantities: tuple[Quantity, ...]
    labels: tuple[Label, ...]
    fields: frozenset[str]
    activities: frozenset[str]
    subject: frozenset[str]
    identifier: Label | None
    actor: Actor
    days: frozenset[str]
    sections: tuple[Section, ...]
    completion: Completion
    exactness: Exactness
    role: RowRole
    annotations: tuple[Correction, ...]
    disposition: Disposition
    reason: Reason


Evidence = Observation | Correction


@dataclass(frozen=True, slots=True)
class SourceRecord:
    source: tuple[str, str, int]
    position: int
    text: str = field(repr=False)
    # Occurrence and original text still define equality with the ranked row.
    evidence: Evidence | None = field(default=None, compare=False, repr=False)

    @property
    def key(self) -> Occurrence:
        return Occurrence(*self.source, self.position)

    @property
    def span(self) -> Span:
        return Span(self.key, 0, len(self.text))

    @property
    def fingerprint(self) -> bytes:
        return sha256(self.text.encode("utf-8")).digest()


# Recognize explicit clock notation, never a bare digit or a measured amount.
# Masking preserves source offsets and avoids converting an hour into a trip.
_HOUR = r"(?:[01]?\d|2[0-3])"
_MINUTE = r"(?:[:.][0-5]\d(?:[:.][0-5]\d)?)"
_MERIDIEM = r"[ap]\.?\s*m\.?"
_LOCATIVE = r"['’‘]?(?:da|de|ta|te)"
_CLOCK = re.compile(
    rf"(?<!\w)(?:(?:at\s+|saat\s+)?{_HOUR}:[0-5]\d(?::[0-5]\d)?(?:\s*{_MERIDIEM}|{_LOCATIVE})?|"
    rf"(?:saat\s+{_HOUR}{_MINUTE}?\s*|{_HOUR}{_MINUTE}?){_LOCATIVE}|"
    rf"(?:at\s+)?{_HOUR}{_MINUTE}?\s*{_MERIDIEM}|"
    rf"(?:at\s+)?{_HOUR}\s+o['’‘]clock|"
    rf"(?:at|saat)\s+{_HOUR}{_MINUTE}?(?=\s*[,;.!]*(?:\s*$|\s*[(\[]|"
    r"\s+(?:iptal|(?:i )?cancell?ed|due|because|after|before|when|so)\b)))"
    r"(?!\w)", re.I,
)
_NUMBERED = re.compile(r"^\s*\d{1,3}[.)]\s+(?=[^\d\s])")
_IDENTIFIER = re.compile(r"^\s*[^\W\d_]+\s+\d+\s*[:|=]")
_NAME = re.compile(r"^\s*([^\W\d_]+\s+(?:[a-zA-Z]\d*|\d+))\s*[:|=]")
_SYMBOL = re.compile(r"\s*(?:°\s*)?([^\W\d_]+)\b")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def without_metadata(text: str) -> str:
    """Mask list numbering and unambiguous times while retaining original offsets."""
    if not any(c.isdigit() for c in text):
        return text
    text = _NUMBERED.sub(lambda m: " " * len(m[0]), text)
    return _CLOCK.sub(lambda m: " " * len(m[0]), text)


def labels(record: SourceRecord) -> tuple[Label, ...]:
    key = record.key
    return tuple(Label(Span(key, *match.span()), record_word(fold(match[0])))
                 for match in _WORD.finditer(record.text))


def identifier(record: SourceRecord) -> Label | None:
    """Keep the original location of a field identifier such as 'Trip 2'."""
    name = _NAME.match(without_metadata(record.text))
    if not name:
        return None
    return Label(Span(record.key, *name.span(1)), " ".join(fold(name[1]).split()))


def quantities(record: SourceRecord) -> tuple[Quantity, ...]:
    """Locate literals without deciding whether the row supports a calculation."""
    text = without_metadata(record.text).replace("−", "-")
    name = _IDENTIFIER.match(text)
    key = record.key
    found = []
    for match in OPERAND.finditer(text, name.end() if name else 0):
        if len(found) >= MAX_PER_LINE:
            raise too_much_evidence()
        symbol = _SYMBOL.match(text, match.end())
        unit = UNITS.get(fold_units(symbol[1])) if symbol else None
        try:
            value = literal(match[0].replace(",", "."))
        except TurnFailure:
            # Preserve malformed or over-budget candidates for the decision.
            value = None
        span = Span(key, match.start(), symbol.end() if unit else match.end())
        found.append(Quantity(span, match[0], value, unit))
    return tuple(found)
