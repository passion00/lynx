"""Independent veto for an indexed calculation, before and after arithmetic.

The ranked selector proposes a journal. This module checks *raw* inventory
against affirmative forms for the requested facts. It builds an address book
of possible referents, including out-of-scope competitors, before challenging
the proposed operands. No selection predicate or row classifier is consulted.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from itertools import groupby, zip_longest
from typing import TYPE_CHECKING

from lynx_core.document_search import ACTIVITIES, WEEKDAYS, record_keywords, record_word, terms
from lynx_core.memory_text import fold
from lynx_core.model_http import check_cancelled
from lynx_core.operand_audit import check_operands
from lynx_core.record_evidence import (
    MAX_CHANGES, MAX_CHARACTERS, MAX_LABELS, MAX_LINES, MAX_QUANTITIES, MAX_REFERENTS, MAX_SECTIONS,
    Change, Completion, Correction, Disposition, Evidence, Exactness, Observation, Occurrence,
    Quantity, RecordQuestion, RowRole, SourceRecord, quantities, too_much_evidence, without_metadata,
)
from lynx_core.record_forms import Actor, DIMENSIONS
from lynx_core.turn_types import FailureKind, TurnFailure, Verification
from lynx_core.units import UNITS, fold_units

if TYPE_CHECKING:
    from lynx_core.evidence import EvidenceCalculation


def _veto() -> TurnFailure:
    return TurnFailure(FailureKind.AMBIGUOUS, "Which labeled measurements are exact and completed?")


def _vocabulary(text: str) -> frozenset[str]:
    return frozenset(record_word(w) for w in re.findall(r"[a-z]+", text))


# These are words allowed in a proof of a simple measurement. A novel
# qualifier cannot be made exact merely by omitting it from a negative list.
_PARTS = _vocabulary("morning evening afternoon night sabah sabahi aksam aksami gece gecesi")
_PLACES = _vocabulary("""
    north south east west northern southern eastern western kuzey guney dogu bati spur
    first second third last ilk ikinci ucuncu son midday noon uphill downhill outbound inbound return
    ogle yokus gidis donus road leg trip segment journey lap stage tur etap gezi yol
""")
_PATH = _vocabulary("""
    route trail path course track circuit rota rotasi rotayi rotasini parkur parkuru parkurunu
    guzergah guzergahi guzergahini
""")
_DIARY = _vocabulary("""
    a an the on for in of entire full whole was is have had has i my our we he she they ben biz benim
    gunu gunki actual actually recorded confirmed completed finished measured logged done exact exactly
    precisely covered travelled traveled gercek gerceklesen gerceklesti tamamlandi tamamladim
    tamamladigim tamamlanan yaptim yaptik kaydedildi kaydedilen kaydedilmis kayitli olculdu olculen
    dogrulandi tam olarak kesin
""") | WEEKDAYS | ACTIVITIES | DIMENSIONS.keys() | _PARTS | _PLACES | _PATH
_ITEMS = _vocabulary("""
    parcel package box case bag container crate pallet load cargo
    timer clock stopwatch
""")
_COUNTS = _vocabulary("""
    reserved available received delivered sold shipped stored collected units unit birim
""")
_PERIOD = re.compile(
    r"\b(?:in|through) (?:january|february|march|april|may|june|july|august|september|october|"
    r"november|december)\s*[:|=]"
)
_HEADINGS = _vocabulary("""
    log logs diary journal note notes history records record entries measurements observations values data
    activities activity trips routes workouts exercise distances walks runs rides results fitness travel
    workout training day week month year number actuals shift dimensions panel frame kayit kayitlar
    kayitlari kayitlarim notlar notlarim olcum olcumler veriler etkinlikler aktiviteler geziler
    yuruyusler mesafeler tamamlananlar gerceklesenler boyutlar gunlugu hafta
""") | _DIARY
_OTHER_SUBJECTS = re.compile(
    r"\b(?:meeting[s]?|bus|train|flight|lesson|class|call|appointment|conference|reservation|concert|"
    r"toplanti\w*|otobus\w*|tren\w*|ders\w*|randevu\w*|konser\w*)\b"
)
_OTHER_SIZE = _vocabulary("""
    depth elevation altitude gap diameter radius speed pace area derinlik rakim irtifa hiz cap alan
    building spacing thickness
""")
_PAST = re.compile(
    r"\b(?:walked|drove|driven|ran|swam|swum|cycled|hiked|jogged|biked|rode|ridden|skied|rowed|"
    r"kayaked|skated|sailed|flew|flown|climbed|commuted|travelled|traveled|covered|"
    r"(?:yurudu|kostu|yuzdu|surdu)(?:[mkn]|ler|lar|gu|gum|gumuz|nuz)?)\b"
)
_FINISHED = _vocabulary("""
    actual actually recorded confirmed completed finished done measured logged complete achieved reached met
    gercek gerceklesti tamamlandi tamamladim tamamlanan yaptim yaptik kaydedildi kayitli olculdu
    dogrulandi bitti yapildi tamam
""")
_FUTURE = re.compile(
    r"\b(?:goals?|targets?|aims?|objectives?|plans?|planned|planning|intends?|intended|intention[s]?|"
    r"forecast\w*|schedule[d]?|predicted|expected|projected|proposed|desired|to[ -]?do|tasks?|"
    r"tomorrow|upcoming|future|next|will|going to|to (?:walk|swim|ride|cycle|run|drive|hike)|"
    r"hedef\w*|plan\w*|yapilacak\w*|amac\w*|ongor\w*|beklen\w*|yarin|gelecek|"
    r"(?:yuruy|kos|sur|yuz)(?:ecek|ecegim|acak|acagim))\b"
)
_AVERAGES = re.compile(r"\b(?:mean|averages?|avg|ortalama\w*)\b")
_UNCERTAIN = re.compile(
    r"[?~<>≤≥±≈☑✓✔☐]|\b(?:if|or|but|except|not|never|maybe|possibly|perhaps|unlikely|probably|"
    r"unconfirmed|estimated?|provisional|tentative|reported|pending|approx\w*|rough\w*|"
    r"unfinished|postponed|deferred|delayed|aborted|abandoned|skipped|unsure|uncertain|incomplete|"
    r"reschedul\w*|reinstat\w*|revers\w*|mistake|invalid|missing|unavailable|unknown|incorrect|"
    r"went anyway|after all|unrecorded|unmeasured|unlogged|didn't|wasn't|weren't|hasn't|won't|"
    r"limit\w*|minimum|maximum|bound\w*|threshold|only a plan|planned only|just a plan|on hold|give or take|"
    r"degil\w*|edilme\w*|edilmi[y]\w*|veya|ama|belki|belirsiz\w*|tahmin\w*|eksik\w*|"
    r"tamamlanma\w*|ertelen\w*|bitmedi|sadece plan|planlandi|olabilir|emin degilim|yarida)\b"
)
_MISSING = re.compile(
    r"\b(?:unknown|missing|pending|unavailable|unrecorded|unmeasured|unlogged|not (?:measured|recorded)|"
    r"no (?:value|data|measurement|record|distance|amount)|tbd|n/a|eksik\w*|yok|kaydedilme\w*|"
    r"olculme\w*|bilinmiyor|at least|at most|en az|en fazla)\b"
)
_RETRACTION = re.compile(
    r"\b(?:cancel(?:l?ed|lation)|called off|withdrawn|voided|retracted|"
    r"did(?:n't| not) (?:happen|take place)|iptal|gerceklesmedi)\b"
)
_AMENDMENT = re.compile(
    r"\b(?:status|correction|update|amendment|retract\w*|cancel\w*|disregard|ignore|"
    r"withdraw\w*|void|scrapped|delet\w*|wrong|doubt\w*|unverified|unreliable|inaccurate|tbc|tbd|"
    r"scratch(?:ed)?|crossed out|strike\w*|struck out|exclude\w*|did not go|no longer|revised|"
    r"superseded|obsolete|outdated|replaced|provisional|in dispute|unfulfilled|under review|"
    r"not sure|in progress|roughly|awaiting|unconfirmed|estimated?|ballpark|unclear|"
    r"durumu?|duzelt\w*|guncelle\w*|iptal\w*|gecersiz\w*|kismi|sayma\w*|vazgec\w*)\b"
)
_IDENTIFIER = re.compile(r"^([a-z]+\s+(?:\d+|[a-z]\d*))\s*[:|=]")
_DISPUTED = re.compile(
    r"\b(?:unless|might|may|could|should|would|depends?|depending|subject to|whether|"
    r"apparently|seems?|possible|likely|doubt\w*|rumou?r\w*|alleged\w*|disputed|undecided|"
    r"resumed|restored|actually went|went ahead|by mistake|"
    r"galiba|sanirim|muhtemel\w*|olasi\w*|kesinlesme\w*|suphe\w*|yine de|vazgecilmedi)\b"
)
# An aside can qualify the previous measurement without naming an activity,
# using a known status word, or supplying a second quantity. List markers
# and emphasis before the opening bracket do not change that relationship.
_ASIDE = re.compile(r"^(?:[-+*•‣▪–—]\s+)*[*_]{0,3}\s*[(\[]")
_WORDS = re.compile(r"[a-z]+")
_FIELDS = frozenset(DIMENSIONS)
_LENGTH_UNITS = frozenset(name.lower() for name, unit in UNITS.items()
                          if unit.dimension == "length" and name != "in")
_CAVEATS = _vocabulary("""
    guess guessed guesswork approximation approximate approximately about almost nearly roughly
    around hypothetical supposedly allegedly provisional indicative possible likely
    planned goal target forecast projection proposed intention limit cap minimum maximum ceiling
    floor bound threshold allowance best most least review confirmation verification reference
    kabaca yaklasik tahminen tahmin varsayim muhtemelen olasi hedef amac plan planlanan sinir
    esik azami asgari fazla cok az onay ornek taslak kontrol
""")
_MODIFIERS = _vocabulary("""
    the a an is was it this that my only just probably very at upper lower value figure entry
    number reading measurement needs awaiting subject to for still under pending
    bu bir tek sadece yalnizca cok en alt ust deger kayit olcum icin bekliyor gerekli
""")


def _participant(text: str) -> Actor:
    """Require agreement between subject tokens and Turkish verb endings."""
    owners: set[Actor] = set()
    for word in _WORDS.findall(text):
        if word in {"my", "i", "mine", "ben", "benim", "yaptim", "tamamladim", "yuruyusum",
                    "yuruyusumu", "kosum", "kosumu", "surusum", "surusumu", "yuzmem",
                    "mesafem", "mesafemi", "mesafemin", "mesafelerim", "mesafelerimi"}:
            owners.add(Actor.SELF)
        if word in {"we", "ours", "our", "biz", "bizim", "yaptik", "tamamladik", "yuruyusumuz",
                    "kosumuz", "surusumuz", "yuzmemiz", "mesafemiz", "mesafemizi"}:
            owners.add(Actor.GROUP)
        if word in {"he", "his", "she", "her", "they", "their", "you", "your", "o", "onun",
                    "onlar", "onlarin", "sen", "senin", "siz", "sizin", "yapti", "tamamladi"}:
            owners.add(Actor.OTHER)
        if verb := re.fullmatch(r"(?:yurudu|kostu|yuzdu|surdu)(m|gum|k|gumuz|n|nuz|ler|lar|gu|gun|gunuz)?", word):
            ending = verb[1]
            owners.add(Actor.SELF if ending in ("m", "gum") else
                       Actor.GROUP if ending in ("k", "gumuz") else Actor.OTHER)
    if len(owners) > 1:
        return Actor.UNCLEAR
    return next(iter(owners), Actor.NEUTRAL)


@dataclass(frozen=True, slots=True, repr=False)
class _Line:
    record: SourceRecord
    text: str
    words: frozenset[str]
    amounts: tuple[Quantity, ...]
    owner: Actor
    name: str

    @classmethod
    def read(cls, record: SourceRecord) -> _Line:
        text = fold(without_metadata(record.text)).replace("’", "'").replace("‘", "'")
        text = " ".join(text.split())
        text = re.sub(r"(?<=\w)'s\b", "", text)
        name = _IDENTIFIER.match(text)
        return cls(record, text, _vocabulary(text), quantities(record), _participant(text),
                   " ".join(name[1].split()) if name else "")

    @property
    def days(self) -> frozenset[str]:
        return self.words & WEEKDAYS

    @property
    def activities(self) -> frozenset[str]:
        return self.words & ACTIVITIES

    @property
    def fields(self) -> frozenset[str]:
        return self.words & _FIELDS

    @property
    def address(self) -> frozenset[str]:
        result = self.words & (WEEKDAYS | ACTIVITIES | _FIELDS | _PARTS)
        if self.activities and not self.fields and any(
            amount.unit and amount.unit.dimension == "length" for amount in self.amounts
        ):
            result |= {"distance"}
        return result


def _relevant(q: RecordQuestion, line: _Line) -> bool:
    """Could this line supply, qualify or compete with a requested value?"""
    words, text = line.words, line.text
    if q.task == "area":
        if q.labels:
            title = re.split(r"[:|=]", text, maxsplit=1)[0]
            return any(re.search(r"\b" + re.escape(name) + r"\b", title) for name in q.labels)
        return bool(words & {"width", "height"})
    if q.task == "product":
        return bool(record_keywords(q.query) & terms(text) and (line.amounts or _MISSING.search(text)))
    if q.days and line.days.isdisjoint(q.days) and (line.days or not q.daily):
        return False
    terms_here = words | terms(text) | {line.name}
    if q.labels and q.labels.isdisjoint(terms_here):
        if q.quantity != "distance" or not q.labels <= ACTIVITIES or line.activities:
            return False
    missing = q.qualifiers - terms_here
    if q.quantity != "distance":
        if missing:
            return False
        if not q.quantity:
            return bool(q.days or q.labels or q.qualifiers)
        if line.fields:
            return q.quantity in line.fields
        return bool((line.days or q.labels or q.qualifiers) and
                    (line.amounts or _MISSING.search(text) or text.endswith(":")))

    if missing and (missing - ACTIVITIES or line.activities):
        return False
    if "distance" in words:
        return True
    if line.fields:
        return bool(line.fields == {"length"} and words & _PATH)
    if not line.activities and words & _OTHER_SIZE:
        return False
    if (any(amount.unit and amount.unit.dimension == "length" for amount in line.amounts)
            or words & _LENGTH_UNITS or _PAST.search(text)):
        return True
    if line.activities:
        if line.amounts or _MISSING.search(text) or _UNCERTAIN.search(text):
            return True
        # A missing activity log is relevant. A passing mention in a diary
        # sentence, e.g. a purchase of walking shoes, isn't a measurement.
        if not words - _DIARY:
            return True
        separator = re.search(r"[:|=]", text)
        return bool(separator and _vocabulary(text[:separator.start()]) & ACTIVITIES)
    if line.days:
        return bool(_MISSING.search(text) or not words - WEEKDAYS
                    or line.amounts and (_UNCERTAIN.search(text) or len(words - line.days) <= 1))
    return False


def _measurement_words(line: _Line) -> frozenset[str]:
    # Inspect the residue on *both* sides. Every quantity must have come
    # from its claimed source span. Units and named IDs have separate roles.
    text = without_metadata(line.record.text)
    limit = len(text)
    for amount in reversed(line.amounts):
        span = amount.span
        if (amount.value is None or span.occurrence != line.record.key
                or not 0 <= span.start < span.end <= limit):
            raise _veto()
        token = line.record.text[span.start:span.end].replace("−", "-")
        if not token.startswith(amount.number):
            raise _veto()
        symbol = fold_units("".join(token[len(amount.number):].split()))
        if (symbol and symbol not in UNITS) or UNITS.get(symbol) != amount.unit:
            raise _veto()
        limit = span.start
        text = text[:span.start] + " " + text[span.end:]
    text = fold(text).replace("’", "'")
    text = re.sub(r"^\s*(?:[-+*•‣▪–—]\s+)+", "", text)
    text = _IDENTIFIER.sub(" ", text)
    text = re.sub(r"(?<=\w)'s\b", "", text)
    text = re.sub(r"\s+[-–—]\s+", " ", text)
    text = re.sub(r"\bto-do\b", "to do", text)
    if _PAST.search(line.text) and line.words & _PATH:
        text = re.sub(r"(?<!\w)'lik\b", "", text)
    text = text.strip().removesuffix(".").strip()
    if not re.fullmatch(r"[a-z\s,:|=()\[\]_*;]*", text) or re.search(r"\[[ x]?\]", text):
        raise _veto()
    return _vocabulary(text)


def _support(q: RecordQuestion, line: _Line) -> RowRole:
    """Demand an affirmative basis for inclusion, or for leaving out an intention."""
    if not line.amounts or len(line.days) > 1 or len(line.activities) > 1:
        raise _veto()
    if q.task != "area" and len(line.amounts) != 1:
        raise _veto()
    if re.search(r"(?<![\d.,])[1-9]\d{0,2},\d{3}(?![\d.,])", line.text):
        raise _veto()
    residue = _measurement_words(line)
    if q.task == "area":
        if (not residue & {"width", "height"}
                or residue - {"width", "height", "panel", "frame", "pano", "cerceve", "and", "ve"}):
            raise _veto()
        return RowRole.MEASUREMENT
    if q.task == "product":
        if (_UNCERTAIN.search(line.text) or _FUTURE.search(line.text)
                or not re.fullmatch(r"[a-z0-9\s.:|=,]+", line.text)
                or not (":" in line.text or re.search(
                    r"\b(?:requires?|needs?|holds?|contains?|icin|bir|her|each|per)\b", line.text,
                ))):
            raise _veto()
        return RowRole.MEASUREMENT

    amount = line.amounts[0]
    dimension = DIMENSIONS.get(q.quantity)
    if dimension and (not amount.unit or amount.unit.dimension != dimension):
        raise _veto()
    future = _FUTURE.search(line.text)
    if (not future and not q.qualifiers <= line.words | terms(line.text)
            or q.days and line.days.isdisjoint(q.days)
            or q.labels and q.labels.isdisjoint(line.words | {line.name})):
        raise _veto()
    if q.quantity:
        if line.fields and q.quantity not in line.fields:
            raise _veto()
        if not (q.quantity in line.fields or line.days or line.name or q.qualifiers or q.labels
                or q.quantity == "distance" and line.activities):
            raise _veto()
    if q.quantity == "distance" and line.fields - {"distance"}:
        raise _veto()
    average = _AVERAGES.search(line.text)
    allowed = _DIARY
    if q.quantity != "distance" and not line.activities:
        allowed = allowed | _ITEMS | q.qualifiers | q.labels
        if q.quantity == "temperature":
            allowed = allowed | {"low", "high"}
        if not q.quantity:
            allowed = allowed | _COUNTS
            if period := _PERIOD.search(line.text):
                allowed = allowed | _vocabulary(period[0])
    if future:
        if (not q.actual_only or _PAST.search(line.text) or line.words & _FINISHED
                or average or _UNCERTAIN.search(line.text)):
            raise _veto()
        intent = _vocabulary(" ".join(_FUTURE.findall(line.text))) | {"to", "do", "list"}
        if residue - allowed - intent:
            raise _veto()
        return RowRole.INTENTION
    if average:
        if q.task != "mean" or line.days or line.activities:
            raise _veto()
        allowed = allowed | _vocabulary(average[0])
    if residue - allowed:
        raise _veto()
    if q.quantity == "distance":
        if (line.words & _PATH and line.activities and not (_PAST.search(line.text)
                or line.words & {"completed", "finished", "tamamladim", "tamamladik", "tamamlandi"})):
            raise _veto()
        if not _PAST.search(line.text) and re.search(
            r"\b(?:walk|drive|run|swim|hike|cycle|ride|jog)\s+(?:exactly\s+)?\d", line.text,
        ):
            raise _veto()
    return RowRole.AVERAGE if average else RowRole.MEASUREMENT


@dataclass(frozen=True, slots=True)
class _Boundary:
    depth: int
    kind: str
    record: SourceRecord


def _title(line: _Line) -> str:
    return line.text.strip("#*_: -•+()[]")


def _boundary(q: RecordQuestion, line: _Line, opened: list[_Boundary]) -> bool:
    """Track the intervals in which a short label cannot stand on its own."""
    text = _title(line)
    if re.fullmatch(r"end (?:of )?(?:section|goals?|plans?|estimates?|to[ -]do)|"
                    r"(?:bolum|plan\w*|hedefler|yapilacaklar|tahminler) (?:sonu|bitti)", text):
        kind = ("any" if text.endswith("section") or text.startswith("bolum") else
                "estimate" if re.search("estimat|tahmin", text) else "plan")
        for index in range(len(opened) - 1, -1, -1):
            if kind in {"any", opened[index].kind}:
                del opened[index:]
                break
        return True
    if q.actor != Actor.NEUTRAL and re.match(
        r"(?:author|owner|person|walker|actor|kisi|sahibi|yazar|yuruyen)\s*[:=]", line.text,
    ):
        if len(opened) >= MAX_SECTIONS:
            raise too_much_evidence()
        opened.append(_Boundary(-1, "author", line.record))
        return True
    hashes = re.match(r"#+", line.text)
    if line.amounts and (not hashes or any(a.unit for a in line.amounts) or ":" in line.text):
        return False
    if not hashes:
        if line.text.endswith(":") and not (line.activities or line.days or line.fields
                                            or line.words & (q.qualifiers | q.labels)):
            pass
        elif not re.fullmatch(
            r"(?:rough |future |weekly |my )?(?:plans?|planned|goals?|to[ -]?do(?: list)?|targets?|"
            r"estimates?|forecasts?|hedefler\w*|planlar\w*|yapilacaklar|tahminler)", text,
        ):
            return False
    kind = "neutral"
    if _FUTURE.search(text):
        kind = "plan"
    elif re.search(r"\b(?:estimat|tahmin)\w*", text):
        kind = "estimate"
    elif (line.words - _HEADINGS or q.actor != Actor.NEUTRAL and line.owner not in (Actor.NEUTRAL, q.actor)):
        kind = "unknown"
    elif line.words & (_FINISHED | {"actuals", "tamamlananlar", "gerceklesenler"}):
        kind = "completed"
    depth = hashes.end() if hashes else 0
    if depth:
        # A sibling closes the subtree at its depth. An unlabeled indent
        # has no authority to end a Markdown heading.
        start = next((i for i, entry in enumerate(opened) if entry.depth >= depth
                      or depth == 1 and kind == "completed" and entry.depth == 0), len(opened))
        opened[start:] = [entry for entry in opened[start:] if entry.kind == "author"]
    if len(opened) >= MAX_SECTIONS:
        raise too_much_evidence()
    opened.append(_Boundary(depth, kind, line.record))
    return True


@dataclass(frozen=True, slots=True, repr=False)
class _Notice:
    action: Change
    labels: frozenset[str]
    owner: Actor


def _notice(line: _Line) -> _Notice | None:
    """Challenge a change even if its line supplied no search term or quantity."""
    text = line.text
    retract = _RETRACTION.search(text)
    amendment = _AMENDMENT.search(text) or _UNCERTAIN.search(text)
    if not line.amounts:
        # A detached qualification such as "Only a guess." may have no
        # status tag. Require the entire fragment to describe a qualifier
        # so that e.g. "I almost forgot my walking shoes" stays unrelated.
        fragment = line.words - line.address
        if fragment & _CAVEATS and not fragment - _CAVEATS - _MODIFIERS:
            return _Notice(Change.QUESTION, line.address, line.owner)
    if line.amounts and not retract:
        # An ordinary quantified statement gets a full measurement check.
        # A status with an incidental number can still challenge another row.
        if not amendment:
            return None
        if (line.fields or line.activities) and not re.search(
            r"\b(?:status|durumu?|update|correction|duzeltme)\s*[:=]", text,
        ):
            return None
    positive = bool(line.words & (_FINISHED | {"verified", "exact", "kesin"}))
    if not (retract or positive or amendment or _MISSING.search(text) or _ASIDE.match(text)):
        return None
    topic = text
    unclear_subject = False
    if retract:
        # A reason does not supply a day, a subject or a participant. Inspect
        # the full line for a conflicting status before accepting the change.
        cutoff = re.search(r"\b(?:because|due to|owing to|on account of)\b", text)
        if cutoff:
            topic = text[:cutoff.start()]
        # Only a reason can be disregarded. A parenthesis containing a
        # recognizable subject is another possible address for this change.
        for group in re.findall(r"[\[(][^()\[\]]*[\])]", topic):
            if _RETRACTION.search(group):
                continue
            subjects = ACTIVITIES | WEEKDAYS | _FIELDS | _PARTS
            if _OTHER_SUBJECTS.search(group) or _vocabulary(group) & subjects:
                # A short subject in parentheses can identify a different
                # event. Incidental words in a longer explanation cannot
                # safely establish that this change belongs to someone else.
                rest = _vocabulary(_OTHER_SUBJECTS.sub(" ", group)) - subjects
                if rest <= {"a", "the", "my", "our", "his", "her", "their", "on", "gunu"}:
                    continue
                unclear_subject = True
            topic = topic.replace(group, " ")
    words = _vocabulary(topic)
    target = words & (WEEKDAYS | ACTIVITIES | _FIELDS | _PARTS)
    if _OTHER_SUBJECTS.search(topic) and not words & ACTIVITIES:
        return None
    action = Change.QUESTION
    residue = _RETRACTION.sub(" ", text)
    if not (unclear_subject or _UNCERTAIN.search(residue) or _DISPUTED.search(residue)
            or re.search(r"\[[ x]?\]|\d", residue)):
        if retract and not positive:
            action = Change.RETRACT
        elif positive and not retract:
            action = Change.CONFIRM
    return _Notice(action, target, _participant(topic))


class _References:
    """Inverted index of raw addresses, built without the selector's links."""

    def __init__(self, addresses: dict[int, _Line]) -> None:
        self.all = set(addresses)
        self.owners = {owner: set() for owner in Actor}
        self.by_word: dict[str, set[int]] = {}
        self.unknown = {dimension: set() for dimension in (WEEKDAYS, ACTIVITIES, _FIELDS, _PARTS)}
        for key, entry in addresses.items():
            self.owners[entry.owner].add(key)
            address = entry.address
            for word in address:
                self.by_word.setdefault(word, set()).add(key)
            for dimension, unknown in self.unknown.items():
                if dimension.isdisjoint(address):
                    unknown.add(key)

    def candidates(self, note: _Notice) -> set[int]:
        # Missing information creates a possible collision. Only a clear
        # mismatch can eliminate a reading from consideration.
        options = self.all.copy()
        if note.owner == Actor.OTHER:
            options.intersection_update(self.owners[Actor.OTHER])
        elif note.owner == Actor.SELF:
            options.intersection_update(self.owners[Actor.SELF] | self.owners[Actor.NEUTRAL])
        for word in note.labels:
            dimension = next(group for group in self.unknown if word in group)
            options.intersection_update(self.unknown[dimension] | self.by_word.get(word, set()))
        return options


def _challenges(
    q: RecordQuestion, lines: list[_Line], proposed: list[Evidence], notices: dict[int, _Notice],
    addresses: dict[int, _Line], needed: dict[int, RowRole], validate: Callable[[SourceRecord], None],
) -> dict[int, list[Correction]]:
    """Prove each association against all possible targets, including competing people."""
    changes: dict[int, list[Correction]] = {}
    targets = _References(addresses)
    adjacent: dict[int, int] = {index: index for index in addresses}
    for index, note in notices.items():
        check_cancelled()
        options = targets.candidates(note)
        if note.labels:
            if any(len(group & note.labels) > 1 for group in targets.unknown):
                raise _veto()
            before = {key for key in options if key < index}
            if not before and options & needed.keys():
                # An explicit change predating the only possible reading
                # cannot justify treating that later reading as current.
                raise _veto()
            if not before and note.action != Change.RETRACT and _relevant(q, lines[index]):
                raise _veto()
        elif (prior := adjacent.get(index - 1)) is not None:
            before = {prior} & options
        else:
            if (any(key < index for key in needed) and note.action != Change.CONFIRM
                    and not _OTHER_SUBJECTS.search(lines[index - 1].text)
                    and not lines[index - 1].activities):
                raise _veto()
            before = set()
        if len(before) == 1:
            adjacent[index] = next(iter(before))
        if not before.intersection(needed):
            continue
        validate(lines[index].record)
        if len(before) != 1 or note.action == Change.QUESTION:
            raise _veto()
        target = next(iter(before))
        entry = addresses[target]
        if (not note.labels <= entry.address or note.owner == Actor.UNCLEAR
                or note.owner == Actor.GROUP and entry.owner != Actor.GROUP
                or note.action == Change.CONFIRM and needed[target] != RowRole.MEASUREMENT):
            raise _veto()
        event = proposed[index]
        disposition = Disposition.EXCLUDE if note.action == Change.RETRACT else Disposition.CONTEXT
        if (not isinstance(event, Correction) or event.change != note.action
                or event.targets != (entry.record.key,) or event.actor != note.owner
                or event.subject != note.labels or event.quantities or event.disposition != disposition):
            raise _veto()
        earlier = changes.setdefault(target, [])
        if any(old.change != note.action for old in earlier):
            raise _veto()
        earlier.append(event)
    return changes


def _document(
    q: RecordQuestion, pairs: Iterable[tuple[_Line, Evidence]],
    validate: Callable[[SourceRecord], None],
) -> Iterator[tuple[_Line, Observation]]:
    # First find the *possible* operands and competing referents. Then use
    # the full address book to challenge them, never the proposed exclusions.
    lines: list[_Line] = []
    proposed: list[Evidence] = []
    boundaries: list[_Boundary] = []
    checked_titles: set[Occurrence] = set()
    addresses: dict[int, _Line] = {}
    notices: dict[int, _Notice] = {}
    needed: dict[int, RowRole] = {}
    for index, (line, evidence) in enumerate(pairs):
        lines.append(line)
        proposed.append(evidence)
        if not _RETRACTION.search(line.text) and _boundary(q, line, boundaries):
            continue
        if note := _notice(line):
            if len(notices) >= MAX_CHANGES:
                raise too_much_evidence()
            notices[index] = note
            continue
        candidate = _relevant(q, line)
        if candidate or line.amounts and line.address:
            if len(addresses) >= MAX_REFERENTS:
                raise too_much_evidence()
            addresses[index] = line
        if not candidate:
            continue
        validate(line.record)
        if (line.owner == Actor.UNCLEAR or q.actor == Actor.SELF and line.owner == Actor.GROUP
                or q.actor == Actor.GROUP and line.owner != Actor.GROUP):
            raise _veto()
        if q.actor == Actor.SELF and line.owner == Actor.OTHER:
            continue
        role = _support(q, line)
        if (not isinstance(evidence, Observation)
                or tuple((s.span, s.level) for s in evidence.sections)
                != tuple((b.record.span, b.depth) for b in boundaries)):
            raise _veto()
        for barrier in boundaries:
            if barrier.record.key not in checked_titles:
                validate(barrier.record)
                checked_titles.add(barrier.record.key)
            if barrier.kind not in ("neutral", "completed") or (
                barrier.kind == "completed" and role == RowRole.INTENTION
            ):
                raise _veto()
        needed[index] = role

    changes = _challenges(q, lines, proposed, notices, addresses, needed, validate)
    for index, role in needed.items():
        line, item = lines[index], proposed[index]
        events = tuple(changes.get(index, ()))
        if (not isinstance(item, Observation) or item.role != role
                or (item.identifier.canonical if item.identifier else "") != line.name
                or item.quantities != line.amounts or item.days != line.days
                or item.actor != line.owner or item.activities != line.activities
                or item.subject != line.address or item.fields != line.fields or item.annotations != events):
            raise _veto()
        if events and events[0].change == Change.RETRACT:
            if (item.disposition not in (Disposition.EXCLUDE, Disposition.CONTEXT)
                    or item.completion != Completion.RETRACTED):
                raise _veto()
            continue
        if role == RowRole.INTENTION:
            if item.completion != Completion.PROPOSED or item.disposition == Disposition.INCLUDE:
                raise _veto()
            continue
        if (item.disposition != Disposition.INCLUDE or item.exactness != Exactness.EXACT
                or role == RowRole.MEASUREMENT and item.completion != Completion.RECORDED):
            raise _veto()
        yield line, item


def _overlap(left: _Line, right: _Line) -> bool:
    """Two dated measurements need a positive distinction beyond their amounts."""
    if left.days.isdisjoint(right.days):
        return False
    if left.name and right.name and left.name != right.name:
        return False
    if Actor.NEUTRAL not in (left.owner, right.owner) and left.owner != right.owner:
        return False
    for category in (ACTIVITIES, _PARTS, _PLACES, _ITEMS):
        a, b = left.words & category, right.words & category
        if a and b and a.isdisjoint(b):
            return False
    return True


def _paired(rows: Iterable[SourceRecord], journal: tuple[Evidence, ...]) -> Iterator[tuple[_Line, Evidence]]:
    size = word_count = amount_count = 0
    for index, (record, proposal) in enumerate(zip_longest(rows, journal), 1):
        check_cancelled()
        if record is None or proposal is None:
            raise _veto()
        size += len(record.text)
        if index > MAX_LINES or size > MAX_CHARACTERS:
            raise too_much_evidence()
        if proposal.span != record.span or proposal.fingerprint != record.fingerprint:
            raise _veto()
        line = _Line.read(record)
        word_count += len(_WORDS.findall(line.text))
        amount_count += len(line.amounts)
        if word_count > MAX_LABELS or amount_count > MAX_QUANTITIES:
            raise too_much_evidence()
        yield line, proposal


def audit_records(
    question: RecordQuestion, rows: Iterable[SourceRecord], proposal: EvidenceCalculation,
    *, validate: Callable[[SourceRecord], None] | None = None,
) -> Verification:
    """Return the scope justified by this fresh inventory or veto the whole calculation."""
    claims = {row.key: row for row in proposal.records}
    if (not claims or len(claims) != len(proposal.records) or len(claims) > 16
            or tuple(row.text for row in proposal.records) != proposal.inputs):
        raise _veto()
    verified: dict[Occurrence, Observation] = {}
    dated: list[_Line] = []
    paired = _paired(rows, proposal.journal)
    for _, document in groupby(paired, key=lambda pair: pair[0].record.source[:2]):
        for line, item in _document(question, document, validate or (lambda _: None)):
            raw = line.record
            claim = claims.get(raw.key)
            if claim != raw or claim.evidence != item or raw.key in verified:
                raise _veto()
            if line.days and question.quantity and question.task in ("sum", "mean", "difference"):
                if any(_overlap(line, other) for other in dated):
                    raise _veto()
                dated.append(line)
            verified[raw.key] = item
    if verified.keys() != claims.keys():
        raise _veto()
    selected = tuple(verified[row.key] for row in proposal.records)
    check_operands(question, selected, proposal)
    return Verification.INCONCLUSIVE if proposal.observation_mean else Verification.VERIFIED
