"""A bounded interpretation of labeled rows, shared by retrieval and verification."""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from lynx_core.document_search import WEEKDAYS, primary_terms, record_terms, terms
from lynx_core.math_parser import literal
from lynx_core.memory_text import fold
from lynx_core.turn_types import FailureKind, TurnFailure
from lynx_core.units import UNITS, Unit, fold_units

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_TURKISH = ("pazartesi", "sali", "carsamba", "persembe", "cuma", "cumartesi", "pazar")
_WEEKDAY = "|".join((*DAYS, *_TURKISH))
_DAY = re.compile(rf"\b({_WEEKDAY})(?:'?n?(?:dan|den|tan|ten)|'?[yn]?[iaeu])?\b")
_RANGE = re.compile(
    rf"\b({_WEEKDAY})(?:'?n?(?:dan|den|tan|ten)\s+|"
    rf"\s+(?:through|thru|to|until|up to and including)\s+|\s*[-–—]\s*)"
    rf"({_WEEKDAY})(?:'?[yn]?[ae])?(?:\s+(?:kadar|dahil|inclusive))?\b"
)
_DIMENSIONS = {
    "distance": "length", "length": "length", "width": "length", "height": "length",
    "duration": "time", "time": "time", "mass": "mass", "weight": "mass",
    "temperature": "temperature",
}
_ACTIVITIES = frozenset({"walking", "driving", "running", "cycling"})
UNCERTAIN = re.compile(
    r"\b(?:about|approximately|approx|roughly|around|nearly|yaklasik|at least|at most|"
    r"more than|less than|en az|en fazla|pending|missing|unavailable|not recorded|eksik|yok|n/a|"
    r"obsolete|superseded|cancelled|canceled|outdated|retracted|stale|"
    r"invalid|non|not|old|previous|replaced|corrected|correction|iptal|gecersiz|"
    r"revised|revision|estimated|estimate|planned|target|projected|"
    r"eski|onceki|duzeltilmis|duzeltme|degil|tahmini|planlanan|hedef)\b|[≈~±<>≤≥]"
)
GROUPED_NUMBER = re.compile(r"(?<![\d.,])[1-9]\d{0,2},\d{3}(?![\d.,])")
# Keep semantic qualifiers. Only remove command words and grammatical glue.
_GRAMMAR = re.compile(
    r"\b(?:each day|per day|her gun\w*|per week|per month|what's|all|entire|overall|"
    r"average|mean|subtract|difference|minus|convert|between|combined|them|get|"
    r"ortalama\w*|fark\w*|eksi|cikar\w*|cevir|arasindaki|kadar|dahil|toplam\w*|"
    r"notlar\w*|belgeler\w*|hesapla\w*|bulun|kactir|nedir|gunleri\w*|olan|"
    r"records?|entries|measurements? of|recorded|calculate|calculating|give me|how much|"
    r"return|numeric|final|only|just|exact|number|numbers|units?|degeri\w*)\b"
)
_NUMBER = r"[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)(?:e[+-]?[0-9]+)?"


def unclear(message: str) -> TurnFailure:
    return TurnFailure(FailureKind.AMBIGUOUS, message)


def _day(word: str) -> str:
    return DAYS[_TURKISH.index(word)] if word in _TURKISH else word


def expand_range(text: str, task: str) -> str:
    """Expand inclusive weekday bounds before target-unit parsing or ranking."""
    text = text.replace("’", "'")
    if task != "difference":
        text = re.sub(rf"\bbetween ({_WEEKDAY}) and ({_WEEKDAY}),? inclusive\b",
                      r"\1 through \2", text)
        text = re.sub(rf"\b({_WEEKDAY}) (?:ile|ve) ({_WEEKDAY}) arasi(?:nda|ndaki)?\b",
                      r"\1 through \2", text)
        if re.search(rf"\bbetween ({_WEEKDAY}) and ({_WEEKDAY})\b", text):
            raise unclear("Should I include both endpoints and all the days between them?")
    match = _RANGE.search(text)
    if not match or re.search(r"\bcikar\w*\b", text):
        return text
    if len(_DAY.findall(text)) != 2 or re.search(r"\b(?:except|excluding|haric)\b", text):
        raise unclear("Which exact list of days should I include?")
    start, end = (DAYS.index(_day(word)) for word in match.groups())
    if end < start:
        raise unclear("Which days should I include across the week boundary?")
    return text[:match.start()] + " and ".join(DAYS[start:end + 1]) + text[match.end():]


@dataclass(frozen=True)
class FollowUp:
    operator: str
    amount: str
    unit: Unit | None = None

    def bind(self, result_unit: Unit | None) -> tuple[str, Fraction, str]:
        if GROUPED_NUMBER.search(self.amount):
            raise unclear("Is the comma a decimal point? Please use digits without grouping separators.")
        amount = literal(self.amount.replace(",", "."))
        if self.operator in ("+", "-"):
            if self.unit != result_unit or result_unit and result_unit.dimension == "temperature":
                raise unclear("Which amount should I add or subtract in the result unit?")
        elif self.unit or self.operator == "/" and not amount:
            raise unclear("Which dimensionless, nonzero factor should I use?")
        label = {"+": "add", "-": "subtract", "/": "divide by", "*": "multiply by"}[self.operator]
        suffix = f" {self.unit.symbol}" if self.unit else ""
        return self.operator, amount, f"{label} {self.amount}{suffix}"


def separate_step(prompt: str) -> tuple[str, FollowUp | None]:
    """Consume the whole trailing instruction. Never calculate only its prefix."""
    text = fold_units(prompt).replace("’", "'").strip().rstrip("?. ")
    parts = re.split(r"\b(?:and then|then|after that|daha sonra|sonra|ardindan)\b", text)
    if len(parts) == 1:
        return text, None
    error = unclear("Which single final operation, amount and unit should I apply to the result?")
    if len(parts) != 2:
        raise error
    base, tail = parts[0].rstrip(" ,.;?"), parts[1].strip(" ,")
    if re.fullmatch(r"(?:halve (?:it|(?:the )?result)|take half (?:of )?(?:it|the result)|"
                    r"(?:sonucun |bunun )?yarisini (?:al|bul)|(?:sonucu )?ikiye bol)", tail):
        return base, FollowUp("/", "2")
    if re.fullmatch(r"(?:double (?:it|(?:the )?result)|(?:sonucun )?iki katini (?:al|bul))", tail):
        return base, FollowUp("*", "2")
    english = re.fullmatch(
        rf"(add|subtract|divide(?: (?:it|the result))? by|multiply(?: (?:it|the result))? by) "
        rf"({_NUMBER})\s*([a-zA-Z]+)?(?: (to|from) (?:it|the result))?", tail,
    )
    turkish = re.fullmatch(
        rf"(?:(sonuca|sonuctan|sonucu) )?({_NUMBER})(?:\s+([a-zA-Z]+)|'[a-z]+)? (ekle|cikar|bol|carp)", tail,
    )
    if english:
        action, number, symbol, relation = english.groups()
        op = {"add": "+", "subtract": "-", "divide": "/", "multiply": "*"}[action.split()[0]]
        if relation and relation != {"+": "to", "-": "from"}.get(op):
            raise error
    elif turkish:
        relation, number, symbol, action = turkish.groups()
        op = {"ekle": "+", "cikar": "-", "bol": "/", "carp": "*"}[action]
        if relation and relation != {"+": "sonuca", "-": "sonuctan"}.get(op, "sonucu"):
            raise error
    else:
        raise error
    if symbol and symbol not in UNITS:
        raise error
    return base, FollowUp(op, number, UNITS.get(symbol))


def _fields(text: str) -> set[str]:
    # Keep the original field instead of introducing alternate suffix stems as
    # extra constraints. Document indexing also stores the canonical aliases.
    return primary_terms(text) - WEEKDAYS


@dataclass(frozen=True)
class RecordScope:
    days: tuple[str, ...]
    labels: frozenset[str]
    qualifiers: frozenset[str]
    quantity: str = ""

    @property
    def dimension(self) -> str:
        return _DIMENSIONS.get(self.quantity, "")

    @property
    def keywords(self) -> set[str]:
        if self.days:
            return set(self.days)
        if self.qualifiers:
            return set(self.qualifiers)
        if self.labels:
            return {word for label in self.labels for word in terms(label)}
        if self.quantity == "distance":
            return {self.quantity, *DAYS, *_ACTIVITIES}
        return {self.quantity, *DAYS} if self.quantity else set()

    def missing(self) -> TurnFailure:
        if self.quantity:
            return unclear(f"Which records supply {self.quantity} data for every requested label?")
        return unclear("Which records supply the requested labeled values?")

    @staticmethod
    def prefix(row: str) -> str:
        # A day and a field can straddle the separator. Stop at the first
        # operand so a word in a comment cannot supply a missing qualifier.
        parts = re.split(r"[:|=]", row, maxsplit=1)
        lead = parts[0] + " " if len(parts) == 2 else ""
        return (lead + re.split(_NUMBER, parts[-1], maxsplit=1)[0]).strip()

    def matches(self, row: str) -> bool:
        prefix = self.prefix(row)
        words = record_terms(prefix)
        if self.days and not words.intersection(self.days):
            return False
        if self.labels and not words.intersection(self.labels):
            return False
        if not self.qualifiers.issubset(words):
            return False
        if not self.quantity or self.quantity in words:
            return True
        # A bare weekday (or activity for distance) may supply its unit in
        # the value. Preserve missing and incompatible values until the whole
        # selection can be checked. An explicit different field stays excluded.
        activities = _ACTIVITIES if self.quantity == "distance" else frozenset()
        other = _fields(UNCERTAIN.sub(" ", fold(prefix))) - self.qualifiers - self.labels - activities
        return not other and bool(words & (WEEKDAYS | activities) or self.labels or self.qualifiers)


def record_scope(fields: str, labels: frozenset[str]) -> RecordScope:
    text = fold(fields).replace("’", "'")
    days = tuple(_day(day) for day in _DAY.findall(text))
    if len(set(days)) != len(days) or re.search(
        r"\b(?:through|thru|until|except|excluding|before|after|or|veya|haric|double|halve|"
        r"plus|times|divided|rounded?|multiply|ekle|ikiye|yarisi\w*)\b|[+*/%]", text
    ):
        raise unclear("Which labels and single sequence of operations should I use?")
    remainder = _DAY.sub(" ", re.sub(rf"\bover (?=(?:{_WEEKDAY})\b)", "", text))
    for label in labels:
        remainder = re.sub(r"\b" + re.escape(label) + r"\b", " ", remainder)
    remainder = _GRAMMAR.sub(" ", remainder)
    # Unconsumed numbers may be operands or indices, never search noise.
    if re.search(r"\b\d+\b", remainder):
        raise unclear("Which labeled records and additional quantities should I use?")
    qualifiers = _fields(remainder)
    dimensions = qualifiers.intersection(_DIMENSIONS)
    if len(dimensions) > 1:
        raise unclear("Which single quantity should I calculate?")
    quantity = next(iter(dimensions), "")
    qualifiers -= dimensions
    if not (qualifiers or quantity or labels or days):
        raise unclear("Which labeled quantity should I calculate?")
    return RecordScope(days, labels, frozenset(qualifiers), quantity)
