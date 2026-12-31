"""Positive forms for labeled quantities. Search tokens lose too much context here."""

from __future__ import annotations

import re
from enum import StrEnum

from lynx_core.document_search import ACTIVITIES, WEEKDAYS, record_word
from lynx_core.memory_text import fold
from lynx_core.units import UNITS

NUMBER = r"[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)(?:e[+-]?[0-9]+)?"
OPERAND = re.compile(r"(?<![\w.,])" + NUMBER, re.I)
UNIT = re.compile(r"\s*°?\s*([a-zA-Z]+)\b")
IDENTIFIER = re.compile(r"^[^\W\d_]+\s+(?:[a-z]\d*|\d+)\s*[:|=]\s*")

DIMENSIONS = {
    "distance": "length", "length": "length", "width": "length", "height": "length",
    "duration": "time", "time": "time", "mass": "mass", "weight": "mass",
    "temperature": "temperature",
}
OTHER_LENGTH = frozenset({
    "width", "height", "length", "depth", "elevation", "altitude", "gap", "diameter",
    "radius", "speed", "pace", "area", "derinlik", "rakim", "irtifa", "hiz", "cap", "alan",
    "ceiling", "building", "spacing", "thickness",
})
CONFIRMED = (
    r"actual(?:ly)?|recorded|completed|confirmed|measured|logged|finished|done|"
    r"gercek|gerceklesen|gerceklesti|tamamlandi|tamamladim|tamamladigim|tamamlanan|"
    r"kaydedildi|kaydedilen|kaydedilmis|kayitli|olculdu|olculen|dogrulandi|yaptim|yaptik"
)
_VERB = r"(?:yurudu|kostu|yuzdu|surdu)"
PAST_ACTION = (
    r"walked|drove|driven|swam|swum|ran|cycled|hiked|jogged|biked|rode|ridden|skied|"
    r"rowed|kayaked|skated|sailed|flew|flown|climbed|commuted|travelled|traveled|covered|"
    rf"{_VERB}(?:m|k|ler|lar|gu|gum|gumuz)?"
)
EXACT = r"exact(?:ly)?|precisely|tam(?: olarak)?|kesin(?: olarak)?"
ROUTES = frozenset("""
route trail path course track circuit rota rotasi rotayi rotasini parkur parkuru parkurunu
guzergah guzergahi guzergahini
""".split())
_DETAILS = frozenset("""
morning afternoon evening night midday noon uphill downhill outbound inbound return
sabah sabahi ogle aksam aksami gece gecesi yokus gidis donus gunu
first second third last ilk ikinci ucuncu son
north south east west northern southern eastern western kuzey guney dogu bati
road spur leg trip segment hike journey lap stage tur etap gezi yol
""".split()) | ROUTES
_LOG = frozenset("""
log logs diary journal note notes history records record entries measurements observations values data
activities activity trips routes workouts exercise distances walks runs rides results
fitness travel workout training day week month year number
actuals completed confirmed shift dimensions panel frame
kayit kayitlar kayitlari kayitlarim notlar notlarim olcum olcumler veriler etkinlikler
aktiviteler geziler yuruyusler mesafeler tamamlananlar gerceklesenler boyutlar gunlugu hafta
""".split())
_BARE_VERB = re.compile(rf"\b(?:walk|drive|swim|run|cycle|hike|jog|ride|ski|climb)(?:\s+(?:{EXACT}))?\s*$")
_PAST = re.compile(rf"\b(?:{PAST_ACTION}|{CONFIRMED})\b")
_SIDE = r"(?:width|height|genislik|yukseklik)\s*[:=]?\s*" + NUMBER + r"\s*[a-zA-Z]+"
_RECTANGLE = re.compile(rf"(?:(?:panel|frame|pano|cerceve)\s*:\s*)?{_SIDE}\s*(?:[,;|]|and|ve)?\s*{_SIDE}")
_NAMED_FIELD = re.compile(r"[a-z]+(?:\s+[a-z]+)*\s*[:|=]\s*")
# Check modifiers in the label as well as the value. In particular, "min"
# is a unit in "3 min" but a lower bound in "min duration: 3 hours".
LIMIT = re.compile(
    r"\b(?:min(?:imums?|ima)?|max(?:imums?|ima)?|limit\w*|capped|caps?|thresholds?|"
    r"bounds?|bounded|upper|lower|ceiling|floor|cutoff|quotas?|allowance|allowed|allowable|"
    r"permitted|permissible|capacity|tolerance|range|below|above|within|exceed\w*|"
    r"recommended|required|mandatory|restricted|budget|cut[ -]off|nominal|"
    r"azami|asgari|maks(?:imum)?|sinir\w*|kisit\w*|esik\w*|esig\w*|tavan\w*|taban\w*|"
    r"alt|ust|kota\w*|en (?:dusuk|yuksek)|kadar|asmas\w*|izin verilen|onerilen|izinli)\b"
)
_COUNT_PREFIX = re.compile(
    r"(?:[a-z]+\s+)+(?:requires?|needs?|holds?|contains?|icin)|(?:bir|her) [a-z]+(?:da|de|ta|te)"
)


def label_words(text: str) -> set[str]:
    # Deliberately retain even short words such as "to", "if" and "en".
    return {record_word(word) for word in re.findall(r"[a-z]+", text)}


class Actor(StrEnum):
    NEUTRAL = "neutral"
    SELF = "self"
    GROUP = "group"
    OTHER = "other"
    UNCLEAR = "unclear"


_PERSON = {
    Actor.SELF: re.compile(
        rf"\b(?:i|my|mine|ben|benim|{_VERB}(?:m|gum)|yaptim|tamamladim|"
        r"yuruyusumu?|kosumu?|yuzmem|surusumu?|mesafe(?:m|lerim)(?:i|in)?)\b"
    ),
    Actor.GROUP: re.compile(
        rf"\b(?:we|our|ours|biz|bizim|{_VERB}(?:k|gumuz)|yaptik|tamamladik|"
        r"yuruyusumuz|kosumuz|yuzmemiz|surusumuz|mesafemiz(?:i|in)?)\b"
    ),
    Actor.OTHER: re.compile(
        rf"\b(?:he|she|his|her|they|their|you|your|o|onun|onlar(?:in)?|sen(?:in)?|siz(?:in)?|"
        rf"{_VERB}(?:n|nuz|ler|lar|gu|gun|gunuz)?|yapti|tamamladi)\b"
    ),
}


def record_actor(text: str) -> Actor:
    """Read pronouns and agreement before search drops them or merges verb forms."""
    text = fold(text)
    actors = {actor for actor, pattern in _PERSON.items() if pattern.search(text)}
    if len(actors) > 1:
        return Actor.UNCLEAR
    return next(iter(actors), Actor.NEUTRAL)


def plain_label(row: str) -> str:
    """Remove list decorations from labels, without editing the cited record."""
    text = re.sub(r"^(?:[-+*•‣▪–—]\s+)+", "", row.strip())
    return re.sub(r"[*_]{1,3}(?=[^\W\d_])|(?<=[a-zA-Z:])[*_]{1,3}", "", text).strip()


def log_heading(text: str) -> bool:
    """Recognize plain log titles and section labels without stripping modifiers."""
    if not re.fullmatch(r"[a-z0-9\s:()_-]+", text):
        return False
    words = label_words(re.sub(rf"\b(?:{CONFIRMED}|{EXACT}|my|our)\b", " ", text))
    return words <= WEEKDAYS | ACTIVITIES | DIMENSIONS.keys() | _DETAILS | _LOG


def supported_measurement(text: str, *, intention: bool = False) -> bool:
    """Consume the complete folded row, including the text *outside* the value.

    A weekday, field or activity label is a log entry. Free statements also
    support explicit past actions. A matching word somewhere in a sentence,
    an arbitrary participle or a unit by itself cannot certify a trip.
    """
    text = plain_label(text).removesuffix(".").rstrip()
    text = re.sub(r"(?<=[a-z)])\s+[-–—]\s+(?=\w)", " ", text)
    text = re.sub(r"\b([a-z]+)['’]s\b", r"\1", text)
    named = IDENTIFIER.match(text)
    if named:
        text = text[named.end():]
    if _RECTANGLE.fullmatch(text):
        return True
    number = OPERAND.search(text)
    if not number:
        return False
    before = text[:number.start()]
    symbol = UNIT.match(text, number.end())
    unit = UNITS.get(symbol[1]) if symbol else None
    after = text[symbol.end() if unit else number.end():]
    if OPERAND.search(after):
        return False
    if unit and unit.dimension == "length" and _PAST.search(after):
        # "10 km'lik rotayı yürüdüm" attributes the distance to a
        # completed action. Keep comparison suffixes such as "-den az".
        after = re.sub(r"^['’]lik\s+(?=rota|parkur|guzergah)", "", after)
    labels = before + " " + after
    words = label_words(labels)
    if not words.intersection(ACTIVITIES | {"distance"}) and not (unit and unit.dimension == "length"):
        if LIMIT.search(labels):
            return False
        # A custom subject can precede a quantity ("crate mass"). An
        # unknown modifier following the field is not part of that subject.
        if _NAMED_FIELD.fullmatch(before) and after.strip() in {"", "unit", "units", "birim"}:
            fields = words & DIMENSIONS.keys()
            if not fields or len(fields) == 1 and record_word(before.rstrip(" :|=").split()[-1]) in fields:
                return True
        # Count/rate products have a subject and verb (or Turkish locative)
        # followed by an item count. Keep their names out of the unit grammar.
        if (not unit and not words.intersection(DIMENSIONS) and _COUNT_PREFIX.fullmatch(before.strip())
                and re.fullmatch(r"[a-z]+(?:\s+[a-z]+){0,2}", after.strip())):
            return True
    if not re.fullmatch(r"[a-z\s:|=,()\[\]]*", labels):
        return False
    # Bare imperatives and habitual statements are not completed actions.
    if not intention and _BARE_VERB.search(before) and not _PAST.search(before):
        return False
    if intention or _PAST.search(labels):
        labels = re.sub(r"\b(?:i|we|he|she|they)(?: (?:have|has|had))?\b|"
                        r"\b(?:a|an|covered|travelled|traveled)\b", " ", labels)
        if re.search(rf"\b(?:{_VERB}(?:m|k)|yaptim|yaptik|tamamladim|tamamladik)\b", labels):
            labels = re.sub(r"\b(?:ben|biz)\b", " ", labels)
        labels = re.sub(rf"\b({PAST_ACTION}) for\b", r"\1", labels)
        labels = re.sub(r"\bthe (?:entire|full|whole)\b", " ", labels)
        labels = re.sub(r"\bdistance of\b", "distance", labels)
        labels = re.sub(r"\bin the (?=morning|afternoon|evening)\b", " ", labels)
    labels = re.sub(rf"\b(?:{CONFIRMED}|{EXACT}|my|our|the|was|on)\b", " ", labels)
    fields = label_words(labels)
    if fields - WEEKDAYS - ACTIVITIES - DIMENSIONS.keys() - _DETAILS:
        # Preserve single named length fields such as "gap" for conversion.
        return bool(fields <= OTHER_LENGTH and unit and not after.strip())
    return bool(named or intention or fields & (WEEKDAYS | ACTIVITIES | DIMENSIONS.keys()))
