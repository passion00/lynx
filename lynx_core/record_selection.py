"""The ranked selector's grammar for labeled rows and the original inventory guard."""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from lynx_core.document_search import ACTIVITIES, WEEKDAYS, primary_terms, record_terms, terms
from lynx_core.math_parser import literal
from lynx_core.memory_text import fold
from lynx_core.record_evidence import (
    MAX_SECTIONS, RowRole, Section, SourceRecord, labels, too_much_evidence, without_metadata,
)
from lynx_core.record_forms import (
    CONFIRMED, DIMENSIONS, EXACT, LIMIT, NUMBER, OPERAND, OTHER_LENGTH, PAST_ACTION, ROUTES, UNIT,
    Actor, log_heading, plain_label, record_actor, supported_measurement,
)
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
DAILY = re.compile(
    r"\b(?:per[ -](?:(?:calendar|recorded) )?day|each (?:recorded )?day|a day|daily|by day|day by day|"
    r"her gun(?:un)?|gunluk|gunde|gun basina|gunlere gore)\b"
)
UNCERTAIN = re.compile(
    r"\b(?:about|approximately|approx|roughly|around|nearly|almost|yaklasik|neredeyse|at least|at most|"
    r"under|over|up to|no more than|no less than|asagi yukari|en cok|"
    r"more than|less than|en az|en fazla|pending|missing|unavailable|not recorded|eksik|yok|n/a|"
    r"obsolete|superseded|cancelled|canceled|outdated|retracted|stale|"
    r"invalid|non|not|old|previous|replaced|corrected|correction|iptal|gecersiz|"
    r"revised|revision|estimates?|estimated|estimating|tentative|uncertain|unclear|unconfirmed|"
    r"unverified|unknown|unsure|possible|possibly|maybe|probably|apparently|might|could|"
    r"provisional|disputed|incomplete|unrecorded|skipped|never|unmet|unfinished|"
    r"rough|approximate|ballpark|guessed|guess|partially|partial|"
    r"hemen hemen|takriben|civar\w*|tahmini|sanirim|galiba|kabaca|kismen|yarim kal\w*|"
    r"(?:did|is|are|was|were|has|have|had|ca|wo|could|would|should)n['’]?t|cannot|"
    r"eski|onceki|duzelt\w*|degil\w*|tahmin\w*|belki|olasi\w*|muhtemel\w*|"
    r"belirsiz\w*|kesinlesme\w*|supheli\w*|eksik\w*|kaydedilme\w*|iptal\w*|"
    r"\w*abilir(?:im|iz|sin|siniz|ler)?|\w*ebilir(?:im|iz|sin|siniz|ler)?|"
    r"(?:yuru|kos|sur|yuz|yapil|tamamlan|gercekles)m[ae](?:di|mis)\w*)\b|"
    r"[?≈~±<>≤≥]|\[[ xX]?\]|[✓✔☑☐]"
)
_SUMMARY = re.compile(
    r"\b(?:(?:sub[ -]?)?total(?:s|l?ed|l?ing)?|sum(?:s|med)?|summar(?:y|ies|ized|ised)|"
    r"combined|overall|aggregate[ds]?|cumulative|altogether|together|to date|so far|all told|"
    r"all (?:activities|trips|days)|daily|weekly|monthly|yearly|per (?:day|week|month|year)|"
    r"toplam\w*|ara[ -]?toplam\w*|genel\w*|birlesik\w*|birlestiril\w*|toplu\w*|"
    r"birlikte|hepsi\w*|tum\w* aktiviteler\w*|kumulatif\w*|ozet\w*|yekun\w*|"
    r"gunluk|haftalik|aylik|yillik|gun basina)\b"
)
_AVERAGE = re.compile(r"\b(?:averages?|mean|avg|ortalama\w*)\b")
_INTENTION = re.compile(
    r"\b(?:to[ -]?do(?: list)?|tasks?|goals?|targets?|target(?:ed|ing)|objectives?|"
    r"aim(?:s|ed|ing)?|plans?|plann(?:ed|ing)|"
    r"intend(?:s|ed|ing)?|intent(?:ion)?s?|forecasts?|forecasted|predicted|project(?:ed|ions?)|"
    r"expect(?:s|ed|ing|ations?)?|schedul(?:e|ed|ing)|proposed|desired|aspiration\w*|"
    rf"tomorrow|future|upcoming|next (?:week|month|year|{_WEEKDAY})|will|going to|"
    r"(?:i|we|he|she|they)['’]ll|hopes?|wishes?|ambition\w*|aspir(?:e|ing)|"
    r"want(?:s|ed)? to|hop(?:e|es|ed|ing) to|to be (?:done|completed|walked)|"
    r"to (?:walk|drive|swim|run|cycle|hike|travel)|"
    r"hedef(?:ler)?(?:i|im|imiz|lenen)?|amac\w*|plan(?:la|li|i|da)\w*|yapilacak(?:lar)?|"
    r"ongor\w*|beklen\w*|bekliyor\w*|niyet\w*|"
    r"tasarla\w*|dusunuyor\w*|istiyor\w*|istedi\w*|yarin\w*|gelecek\w*|"
    r"(?:yuruy|yurun|kos|kosul|sur|yuz|yap|gid|bin)"
    r"(?:(?:acak|ecek)(?:sin|siniz|lar|ler)?|(?:acag|eceg)i(?:m|z)))\b"
)
_ACTUAL = re.compile(
    rf"\b(?:{CONFIRMED}|{PAST_ACTION}|did (?:i|we)|met|reached|achieved|ulasti\w*|ulasildi)\b"
)


def row_role(row: str) -> RowRole:
    """Classify a whole indexed line. Only fully understood forms can supply values."""
    text = fold_units(without_metadata(row).strip()).replace("−", "-").replace("_", " ")
    if UNCERTAIN.search(text):
        return RowRole.UNCERTAIN
    if _INTENTION.search(text):
        # Exclusion also needs evidence. A fulfilled target does not say
        # what was actually measured, and an unknown status could change it.
        if not _ACTUAL.search(text) and supported_measurement(_INTENTION.sub(" ", text), intention=True):
            return RowRole.INTENTION
        return RowRole.UNCERTAIN
    if _SUMMARY.search(text):
        return RowRole.SUMMARY
    if _AVERAGE.search(text):
        return RowRole.AVERAGE if supported_measurement(_AVERAGE.sub(" ", text)) else RowRole.UNCERTAIN
    return RowRole.MEASUREMENT if supported_measurement(text) else RowRole.UNCERTAIN


def _heading(row: str) -> tuple[int, RowRole | None] | None:
    """Read explicit sections and short standalone status headings in source order."""
    line = plain_label(fold(row))
    level = len(line) - len(line.lstrip("#"))
    text = line.strip("#*_: -")
    if not text or not level and OPERAND.search(text):
        return None
    if not level:
        title = text.strip("[]() ")
        status = UNCERTAIN.fullmatch(text) or any(pattern.fullmatch(title) for pattern in (
            _SUMMARY, _INTENTION, _AVERAGE, UNCERTAIN, _ACTUAL,
        )) or re.fullmatch(
            r"(?:[a-z]+ ){1,4}(?:estimates?|goals?|targets?|plans?|to do|tahminler|hedefler)", title
        )
        if not status and not line.endswith(":"):
            return None
        # "Distance:" and "Tuesday:" can be missing values, not headings.
        if not status and terms(text) & (WEEKDAYS | ACTIVITIES | DIMENSIONS.keys()):
            return None
    elif not row.lstrip().startswith("#"):
        # A heading inside a list does not end its surrounding section.
        level = 0
    if not log_heading(text):
        return level, RowRole.UNCERTAIN
    completed = _ACTUAL.search(text) or re.search(r"\b(?:actuals|tamamlananlar|gerceklesenler)\b", text)
    return level, RowRole.MEASUREMENT if completed else None


def ambiguous_heading(row: str) -> bool:
    heading = _heading(row)
    return bool(heading and heading[1] == RowRole.UNCERTAIN)


def _title_only(row: str) -> bool:
    # A bare label ending with a colon may be a requested but missing
    # value. Keep it visible to both the selector and the inventory.
    if row.rstrip().endswith(":") and not row.lstrip().startswith("#"):
        return False
    # A number in a title can be a section identifier. A measurement
    # written as a heading must also be considered as a possible operand.
    text = fold_units(row)
    if re.search(r"[:|=].*\d", text):
        return False
    return not any((unit := UNIT.match(text, number.end())) and unit[1] in UNITS
                   for number in OPERAND.finditer(text))


class RecordSections:
    """Keep parent qualifiers across passages until a sibling or a new document."""

    def __init__(self, actor: Actor = Actor.NEUTRAL) -> None:
        self._actor = actor
        self._unknown_author = False
        self._levels: list[tuple[int, RowRole | None, str, Section | None]] = []

    @property
    def sections(self) -> tuple[Section, ...]:
        return tuple(section for _, _, _, section in self._levels if section)

    def heading(self, row: str, record: SourceRecord | None = None) -> bool:
        title = plain_label(fold(row)).strip("# :.-")
        if end := re.fullmatch(
            r"end(?: of)? (section|plans?|goals?|to[ -]do|estimates?)|"
            r"(bolum|plan(?:lar)?|hedefler|yapilacaklar|tahminler) (?:sonu|bitti)", title,
        ):
            label = end[1] or end[2]
            kind = "estimate" if label.startswith(("estimate", "tahmin")) else "plan"
            for index in reversed(range(len(self._levels))):
                if label in {"section", "bolum"} or self._levels[index][2] == kind:
                    del self._levels[index:]
                    break
            return True
        heading = _heading(row)
        if self._actor != Actor.NEUTRAL and re.match(
            r"^(?:person|actor|owner|author|walker|kisi|yazar|sahibi|yuruyen)\s*[:=]", title,
        ):
            # An explicit author declaration outlives section changes.
            self._unknown_author = True
            return _title_only(row)
        if not heading:
            return False
        level, role = heading
        if level:
            # Plain labels have no depth. They cannot close an ancestor.
            # An explicit top-level completion can end even a plain plan.
            if level == 1 and role == RowRole.MEASUREMENT:
                self._levels.clear()
            else:
                for index, (depth, _, _, _) in enumerate(self._levels):
                    if depth >= level:
                        del self._levels[index:]
                        break
        if self._actor != Actor.NEUTRAL and record_actor(title) not in (Actor.NEUTRAL, self._actor):
            role = RowRole.UNCERTAIN
        kind = ""
        if _INTENTION.search(title) or re.search(r"\b(?:planlar|hedefler)\w*\b", title):
            kind = "plan"
        elif re.search(r"\b(?:estimat|tahmin)\w*\b", title):
            kind = "estimate"
        if len(self._levels) >= MAX_SECTIONS:
            raise too_much_evidence()
        section = Section(record.span, level, role, record_actor(title), labels(record)) if record else None
        self._levels.append((level, role, kind, section))
        return _title_only(row)

    def ambiguous(self, role: RowRole) -> bool:
        # Even a plain goal is ambiguous when filed under completed trips.
        return self._unknown_author or any(
            parent == RowRole.UNCERTAIN or role == RowRole.INTENTION and parent == RowRole.MEASUREMENT
            for _, parent, _, _ in self._levels
        )


GROUPED_NUMBER = re.compile(r"(?<![\d.,])[1-9]\d{0,2},\d{3}(?![\d.,])")
# Keep semantic qualifiers. Only remove command words and grammatical glue.
_GRAMMAR = re.compile(
    r"\b(?:what's|all|entire|overall|"
    r"average|mean|totals?|subtract|difference|minus|convert|between|combined|them|get|"
    r"ortalama\w*|fark\w*|eksi|cikar\w*|cevir|arasindaki|kadar|dahil|toplam\w*|"
    r"notlar\w*|belgeler\w*|hesapla\w*|bulun|kactir|nedir|gunleri\w*|olan|"
    rf"records?|entries|measurements? of|{CONFIRMED}|achieved|"
    r"calculate|calculating|give me|how much|"
    r"return|numeric|final|only|just|exact|number|numbers|units?|degeri\w*)\b"
)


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
        rf"({NUMBER})\s*([a-zA-Z]+)?(?: (to|from) (?:it|the result))?", tail,
    )
    turkish = re.fullmatch(
        rf"(?:(sonuca|sonuctan|sonucu) )?({NUMBER})(?:\s+([a-zA-Z]+)|'[a-z]+)? (ekle|cikar|bol|carp)", tail,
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


def measurement_fields(text: str) -> set[str]:
    """A status like 'recorded' cannot distinguish two otherwise identical trips."""
    return primary_terms(re.sub(rf"\b(?:{CONFIRMED}|{EXACT}|gunu)\b", " ", text))


def activities(words: set[str]) -> set[str]:
    """Allow abbreviated action labels beyond the bilingual aliases."""
    other = {"morning", "evening", "missing", "pending", "loading", "training", "something"}
    verbs = {word for word in words - other - OTHER_LENGTH if len(word) > 4 and word.endswith("ing")}
    return words & ACTIVITIES | verbs


_LENGTH_WORD = re.compile(
    r"\b(?:" + "|".join(re.escape(name) for name, unit in UNITS.items()
                         if unit.dimension == "length" and name != "in") + r")\b"
)
_PAST_ACTIVITY = re.compile(rf"\b(?:{PAST_ACTION})\b")
_TRAVERSED = re.compile(
    rf"\b(?:{PAST_ACTION}|completed|finished|tamamladim|tamamladik|tamamlandi)\b"
)


def route_length(words: set[str]) -> bool:
    """A route's size can be relevant without proving that anyone travelled it."""
    if words & (DIMENSIONS.keys() - {"distance", "length"}):
        return False
    return bool(words & ROUTES and ("length" in words or words & ACTIVITIES))


def _activity_record(text: str) -> bool:
    """Distinguish a possible trip from prose mentioning an activity, e.g. walking shoes."""
    if re.search(r"\d", text) or _LENGTH_WORD.search(text) or _PAST_ACTIVITY.search(text):
        return True
    if re.search(r"\b(?:missing|pending|unavailable|unrecorded|not recorded|incomplete|unfinished|"
                 r"estimated|estimates?|eksik|yok|tahmin\w*|tamamlanmadi)\b", text):
        return True
    if separator := re.search(r"[:|=]", text):
        label = record_terms(text)
        # A weekday can also introduce an ordinary diary entry. Keep an
        # explicit activity field or a bare activity with a missing amount.
        return bool(label & ACTIVITIES or label & WEEKDAYS and terms(text[separator.end():]) <= ACTIVITIES)
    return False


@dataclass(frozen=True)
class RecordLabel:
    prefix: str
    suffix: str
    unit: Unit | None

    @property
    def text(self) -> str:
        before = re.sub(r"[:|=]", " ", self.prefix).strip()
        return " ".join(filter(None, (before, self.suffix)))

    @property
    def words(self) -> set[str]:
        # A field or an activity can follow "Trip 2:". Keep the exact
        # identifier before the separator alongside the words on both sides.
        return record_terms(self.prefix) | terms(self.text)

    @property
    def fields(self) -> set[str]:
        return measurement_fields(self.text)

    @classmethod
    def parse(cls, row: str) -> RecordLabel:
        """Separate a row identifier, a measurement with unit and adjacent labels on either side."""
        text = fold_units(without_metadata(row).strip()).replace("−", "-")
        # Keep the number in a record identifier such as "Order 3: 7 kg".
        identifier = re.match(r"^[^\W\d_]+\s+\d+\s*[:|]", text)
        measured = OPERAND.search(text, identifier.end() if identifier else 0)
        if not measured:
            return cls(text, "", None)
        match = UNIT.match(text, measured.end())
        unit = UNITS.get(match[1]) if match else None
        suffix = text[match.end():].strip(" .,;:|()[]–—-") if unit else ""
        return cls(text[:measured.start()], suffix, unit)


@dataclass(frozen=True)
class RecordScope:
    days: tuple[str, ...]
    labels: frozenset[str]
    qualifiers: frozenset[str]
    quantity: str = ""
    group_by: str = ""
    actual_only: bool = False
    actor: Actor = Actor.NEUTRAL

    @property
    def dimension(self) -> str:
        return DIMENSIONS.get(self.quantity, "")

    @property
    def keywords(self) -> set[str]:
        if self.days:
            return set(self.days)
        if self.qualifiers:
            return set(self.qualifiers)
        if self.labels:
            return {word for label in self.labels for word in terms(label)}
        if self.quantity == "distance":
            return {self.quantity, *DAYS, *ACTIVITIES}
        return {self.quantity, *DAYS} if self.quantity else set()

    def missing(self) -> TurnFailure:
        if self.quantity:
            return unclear(f"Which records supply {self.quantity} data for every requested label?")
        return unclear("Which records supply the requested labeled values?")

    def accepts_actor(self, actor: Actor) -> bool:
        if actor == Actor.UNCLEAR or self.actor == Actor.GROUP and actor != Actor.GROUP:
            raise unclear("Whose measurements should I include in this calculation?")
        if self.actor == Actor.SELF:
            if actor == Actor.GROUP:
                raise unclear("Which measurements belong to you individually?")
            return actor != Actor.OTHER
        return True

    def needs_completion(self, row: str) -> bool:
        return (self.quantity == "distance" and route_length(terms(row))
                and not _TRAVERSED.search(fold(row)))

    def matches(self, row: str) -> bool:
        # A heading-only passage must not consume a hit or a citation.
        # The unranked inventory still sees its full section context.
        if row.lstrip().startswith("#") and _title_only(row):
            return False
        label = RecordLabel.parse(row)
        words = label.words
        if self.days and not words.intersection(self.days):
            return False
        if self.labels and not words.intersection(self.labels):
            return False
        if not self.qualifiers.issubset(words):
            return False
        # Only an explicit request for completed activity excludes a clear
        # intention. Retain ambiguous rows so selection can ask about them.
        if self.actual_only and row_role(row) == RowRole.INTENTION:
            return False
        if (not self.quantity or self.quantity in words
                or self.quantity == "distance" and route_length(words)):
            return True
        # A bare weekday (or activity for distance) may supply its unit in
        # the value. Preserve missing and incompatible values until the whole
        # selection can be checked. An explicit different field stays excluded.
        fields = measurement_fields(UNCERTAIN.sub(" ", fold(label.text))) - WEEKDAYS
        if fields.intersection(DIMENSIONS):
            return False
        if self.quantity == "distance":
            if fields & ACTIVITIES:
                return _activity_record(fold(without_metadata(row)))
            if fields & OTHER_LENGTH:
                return False
            if activities(fields) and label.unit and label.unit.dimension == "length":
                return True
        other = fields - self.qualifiers - self.labels
        return not other and bool(words & WEEKDAYS or self.labels or self.qualifiers)


_EVERYONE = re.compile(
    r"\b(?:(?:for|across|by) )?(?:everyone(?:'s)?|everybody(?:'s)?|all (?:people|participants|walkers)|"
    r"herkes(?:in| icin)?|tum katilimcilar(?:in)?)\b"
)


def record_scope(fields: str, labels: frozenset[str]) -> RecordScope:
    text = fold(fields).replace("’", "'")
    text = re.sub(r"\bhow far\b", "distance", text)
    group_by = "day" if DAILY.search(text) else ""
    if re.search(r"\b(?:(?:per|each) (?:week|month|year)|weekly|monthly|haftalik|aylik)\b", text):
        raise unclear("Which periods should I group the measurements by? I can group labeled days.")
    text = DAILY.sub(" ", text)
    # Addressing the assistant and possessing a source say nothing about
    # who performed the activity.
    text = re.sub(r"\b(?:can|could|would) you (?:please )?(?=find|calculate|give|sum|total)", " ", text)
    subject = re.sub(r"\b(?:my|our) (?:selected |project )?(?:notes?|documents?|files?|sources?)\b",
                     " ", text)
    actor = record_actor(subject)
    if _EVERYONE.search(text):
        if actor in (Actor.SELF, Actor.GROUP, Actor.UNCLEAR):
            raise unclear("Should I include everyone or only your measurements?")
        actor = Actor.NEUTRAL
        text = _EVERYONE.sub(" ", text)
    elif actor in (Actor.OTHER, Actor.UNCLEAR):
        raise unclear("Whose measurements should I include in this calculation?")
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
    qualifiers = _fields(remainder) - labels
    dimensions = qualifiers.intersection(DIMENSIONS)
    if len(dimensions) > 1:
        raise unclear("Which single quantity should I calculate?")
    quantity = next(iter(dimensions), "")
    qualifiers -= dimensions
    if not (qualifiers or quantity or labels or days):
        raise unclear("Which labeled quantity should I calculate?")
    return RecordScope(days, labels, frozenset(qualifiers), quantity, group_by,
                       bool(_ACTUAL.search(text)), actor)


def possible_operand(scope: RecordScope, row: str) -> bool:
    """Conservative audit of raw lines, independent of the label parser and ranked selector.

    An extra plausible value invalidates the calculation. In particular, neither an
    unknown length label nor the lack of an activity proves that a trip is out of scope.
    """
    text = fold_units(without_metadata(row))
    if not (re.search(r"[\d:|=]", text) or UNCERTAIN.search(text) or _LENGTH_WORD.search(text)
            or scope.dimension in {"mass", "time"} and LIMIT.search(text)
            or scope.quantity == "distance" and _PAST_ACTIVITY.search(text)):
        return False
    words = terms(text) | record_terms(text)
    days = words & WEEKDAYS
    if scope.days and not days.intersection(scope.days):
        if days or not scope.group_by:
            return False
    if scope.labels and words.isdisjoint(scope.labels):
        # An explicit list of activities excludes other labeled activities,
        # but an unlabeled trip could still belong to one of those requested.
        if (scope.quantity != "distance" or not scope.labels <= activities(set(scope.labels))
                or words & ACTIVITIES):
            return False
    missing = scope.qualifiers - words
    if scope.quantity != "distance":
        if missing or not scope.quantity:
            return not missing
        if words & DIMENSIONS.keys():
            return scope.quantity in words
        return bool(days or scope.labels or scope.qualifiers)

    # An arbitrary word ending in -ing might qualify the amount. Only an
    # identified different activity can exclude a plausible measured trip.
    actions = words & ACTIVITIES
    if ("distance" not in words and not route_length(words)
            and (words & DIMENSIONS.keys() or words & OTHER_LENGTH and not actions)):
        return False
    if missing:
        if missing - activities(set(scope.qualifiers)) or actions:
            return False
        # An unqualified distance alongside activity-specific rows could
        # belong to the requested activity. It needs a label before use.
    if "distance" in words:
        return True
    if actions:
        return _activity_record(text)
    for match in OPERAND.finditer(text):
        symbol = UNIT.match(text, match.end())
        if symbol and (unit := UNITS.get(symbol[1])) and unit.dimension == "length":
            return True
    if not days:
        return False
    # A weekday alone can label a missing or qualified quantity. With no
    # activity, distance or measured length, a modifier inside an unrelated
    # diary sentence is insufficient to infer a measurement.
    if _LENGTH_WORD.search(text) or (UNCERTAIN.search(text) and re.search(r"\d", text)):
        return True
    bare = UNCERTAIN.sub(" ", text)
    return bool(re.fullmatch(
        rf"\s*(?:{_WEEKDAY})\s*[:|=]?\s*(?:{NUMBER})?\s*\w*\.?\s*", bare
    ))


def supports_scope(scope: RecordScope, row: str) -> bool:
    """Check positive field evidence independently of the ranked row filter.

    A plausible record warrants inspection, but its units alone do not
    identify the requested field. Keep bare day and activity log forms.
    """
    words = terms(row) | record_terms(row)
    if (not scope.qualifiers <= words or scope.labels and scope.labels.isdisjoint(words)
            or scope.days and not words.intersection(scope.days)):
        return False
    if not scope.quantity or scope.quantity in words:
        return True
    if scope.quantity == "distance" and words & ACTIVITIES:
        return True
    text = fold_units(without_metadata(row))
    value = OPERAND.search(text)
    if not value:
        return False
    symbol = UNIT.match(text, value.end())
    if not symbol or not (unit := UNITS.get(symbol[1])) or unit.dimension != scope.dimension:
        return False
    fields = measurement_fields(text[:value.start()] + " " + text[symbol.end():])
    return bool(words & WEEKDAYS or scope.labels or scope.qualifiers) and not (
        fields - WEEKDAYS - scope.labels - scope.qualifiers
    )
