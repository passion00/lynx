"""Bilingual lexical retrieval shared by FTS5 and the deterministic scan fallback."""

from __future__ import annotations

import heapq
import re
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import chain

from lynx_core.profile_storage import OPERATIONAL_ERRORS
from lynx_core.memory_text import fold, tokenize
from lynx_core.model_http import Cancellation, Cancelled
from lynx_core.turn_types import Citation

MAX_HITS = 3
MAX_CANDIDATES = 120
MAX_QUERY = 2048
MAX_KEYWORDS = 40
WEEKDAYS = frozenset("monday tuesday wednesday thursday friday saturday sunday".split())

_IGNORED = frozenset("""
search selected select project notes note document documents files file read
reply answer return only number value text find give calculate calculator use using with cited
cite according find check explain result please total add compute search source sources look
show solution solve sum write ara bul oku yaz secili belge belgelerde belgelerinde
belgeler dosya dosyada dosyalarda notlar notlarim notlarimda proje kaynak kaynaklarda
hesap hesapla makinesiyle makinesini kullanarak yalnizca sadece toplam sayi sayiyi sayisini
cevap sonuc kontrol et acikla cozumumu coz icin yapilacak kullan
txt md pdf docx
""".split())
_ACTIVITY_ALIASES = {
    "walking": ("yuruyus yuruyusu yuruyusum yuruyusumu yuruyusunu yuruyusumuz yurume yuruyerek "
                "yaya yurunen walked walk walks"),
    "driving": "surus surusu surusum surusumu surusunu surusumuz araba arabayla aracla drove driven drive drives",
    "running": "kosu kosusu kosum kosumu kosusunu kosumuz kosarak ran run runs",
    "cycling": "bisiklet bisikletle cycled cycle biking biked bike",
    "swimming": "yuzme yuzmesi yuzmem yuzmemiz yuzerek swim swam swum swims",
    "hiking": "trekking hike hiked",
    "skiing": "kayak ski skied",
    "rowing": "kurek rowed",
    "kayaking": "kano kanoyla kayaked",
    "jogging": "jog jogged",
    "skating": "paten skated",
    "riding": "rode ride ridden binicilik",
    "sailing": "yelken sailed",
    "flying": "ucus uctum flew flown",
    "climbing": "tirmanis tirmanma climbed climb",
    "commuting": "commute commuted",
}
ACTIVITIES = frozenset(_ACTIVITY_ALIASES)
_ALIASES = {
    **_ACTIVITY_ALIASES,
    "distance": ("mesafe mesafesi mesafesini mesafeyi mesafeleri mesafelerini mesafenin mesafesinin "
                 "mesafem mesafemi mesafemin mesafelerim mesafelerimi mesafemiz mesafemizi distances"),
    "duration": "sure suresi suresini sureyi durations",
    "time": "zaman zamani",
    "mass": "kutle kutlesi kutlesini",
    "weight": "agirlik agirligi agirligini",
    "temperature": "sicaklik sicakligi sicakligini",
    "length": "uzunluk uzunlugu uzunlugunu",
    "exercise": "exercises problem problems question questions soru soruyu sorusu alistirma alistirmayi",
    "equation": "denklem denklemi denklemini",
    "example": "ornek ornegi",
    "width": "genislik genisligi",
    "height": "yukseklik yuksekligi",
    "solution": "cozum cozumu",
    "delivery": "delivered deliveries teslimat",
    "unit": "units birim",
    "current": "guncel simdiki",
    "monday": "pazartesi",
    "tuesday": "sali",
    "wednesday": "carsamba",
    "thursday": "persembe",
    "friday": "cuma",
    "saturday": "cumartesi",
    "sunday": "pazar",
}
_VOCABULARY = {item: key for key, values in _ALIASES.items() for item in values.split()}
# Person is deliberately immaterial for retrieval. The calculation reads
# the original inflection before deciding whose measurement this is.
_VOCABULARY.update({
    stem + suffix: activity
    for stem, activity in (("yurudu", "walking"), ("kostu", "running"),
                           ("yuzdu", "swimming"), ("surdu", "driving"))
    for suffix in ("", "m", "n", "k", "nuz", "ler", "lar", "gu", "gum", "gun", "gumuz", "gunuz")
})
# Turkish weekdays may carry the ablative or accusative without an apostrophe.
_VOCABULARY.update({
    _ALIASES[day] + ending: day
    for day in WEEKDAYS
    for ending in ("dan", "den", "tan", "ten", "ndan", "nden", "i", "yi", "ni")
})
_EXERCISE = re.compile(r"\b(?:exercise|problem|question|soru|alistirma)\s*(?:no\.?|#|:)?\s*(\d+)\b"
                       r"|\b(\d+)\.?\s*(?:soru\w*|alistirma\w*)\b")


@dataclass(frozen=True)
class Passage:
    citation: Citation
    text: str = field(repr=False)
    score: float = 0.0
    # A calculation depends on the set of matches, even when a particular
    # citation survives a refresh unchanged.
    epoch: int | None = None


def exercise_number(text: str) -> str:
    found = _EXERCISE.search(fold(text))
    return (found[1] or found[2]) if found else ""


def record_word(word: str) -> str:
    """Canonicalize one folded word without discarding any grammatical words."""
    return _VOCABULARY.get(word, word)


def primary_terms(text: str) -> set[str]:
    return {record_word(word) for word in tokenize(text) if word not in _IGNORED}


def terms(text: str) -> set[str]:
    words = set()
    for token in tokenize(text):
        if token in _IGNORED or len(token) > 64:
            continue
        words.add(record_word(token))
        # Retain the original term alongside a conservative common suffix stem.
        if len(token) >= 6:
            stem = re.sub(r"(?:lari|leri|nin|nun|nda|nde|daki|deki|ini|unu|si|yi|ni|nu)$", "", token)
            if len(stem) >= 4:
                words.add(stem)
    return words


def index_text(name: str, text: str) -> str:
    return " ".join(sorted(terms(name) | terms(text)))


def record_keywords(text: str) -> set[str]:
    """Operation and rate words are not evidence for the requested quantity."""
    return terms(re.sub(
        r"\b(?:(?:per|each) (?:day|week|month)|average|mean|subtract|difference|minus|"
        r"product|multiply|convert|per|each|between|ortalama\w*|her|farki\w*|cikar\w*|cevir)\b",
        " ", fold(text),
    ))


def record_terms(line: str) -> set[str]:
    """Keep identifiers such as 'Order 3' distinct from a measurement of 3."""
    prefix = re.split(r"[:|=]", fold(line), maxsplit=1)[0].strip()
    words = terms(prefix)
    if re.fullmatch(r"[^\W\d_]+\s+(?:[a-z]\d*|\d+)", prefix):
        words.add(" ".join(prefix.split()))
    return words


def _basename(name: str) -> str:
    return r"(?<![\w.-])" + re.escape(fold(name)) + r"(?![\w-])"


def record_query(query: str, names: set[str] | None = None) -> str:
    """A filename selects evidence. Its words don't select fields or operations."""
    text = fold(query)
    # Once the filenames are known, remove complete multiword names too.
    for name in sorted(names or (), key=len, reverse=True):
        text = re.sub(_basename(name), " ", text)
    return re.sub(r"(?<![\w.-])[\w.-]+\.(?:txt|md|docx|pdf)\b", " ", text)


def named_files(query: str, names: set[str]) -> tuple[set[str], bool]:
    """Match whole basenames and report whether every file reference was covered."""
    question = fold(query)
    # "Winter Lab.md" alone must not also return passages from "Lab.md".
    matches = [
        (match.start(), match.end(), name)
        for name in names
        for match in re.finditer(_basename(name), question)
    ]
    starts: dict[int, int] = {}
    for start, end, _ in matches:
        starts[end] = min(start, starts.get(end, start))
    selected = {name for start, end, name in matches if start == starts[end]}
    complete = all(match.end() in starts for match in re.finditer(r"\.(?:txt|md|docx|pdf)\b", question))
    return selected, complete


def complete_record_line(
    connection: sqlite3.Connection, revision: str, passage_id: int, line: int,
) -> bool:
    """A long line can be split inside its label or just after a quantity.

    Extraction keeps the same source location on the adjacent chunks. A
    newline at the join still separates complete records (e.g. on a PDF page).
    """
    parts = connection.execute(
        """SELECT a.text, p.text, b.text FROM passages p
           LEFT JOIN passages a ON a.revision=p.revision AND a.position=p.position-1
                                AND a.location=p.location
           LEFT JOIN passages b ON b.revision=p.revision AND b.position=p.position+1
                                AND b.location=p.location
           WHERE p.revision=? AND p.id=?""",
        (revision, passage_id),
    ).fetchone()
    if not parts:
        return False
    before, text, after = parts
    if line == 1 and before and not (before.endswith("\n") or text.startswith("\n")):
        return False
    if after and not (text.endswith("\n") or after.startswith("\n")):
        return line < sum(bool(row.strip()) for row in text.splitlines())
    return True


def ranked_rows(
    connection: sqlite3.Connection,
    collection: str,
    query: str,
    fts: bool,
    cancel: Cancellation,
    limit: int = MAX_CANDIDATES,
    *,
    require_complete: bool = False,
    require_days: frozenset[str] = frozenset(),
    require_labels: frozenset[str] = frozenset(),
    row_filter: Callable[[str], bool] | None = None,
    field_terms: frozenset[str] = frozenset(),
) -> list[tuple[float, sqlite3.Row]]:
    question = fold(query[:MAX_QUERY])
    number = exercise_number(question)
    keywords = sorted(field_terms or (record_keywords(question) if require_complete else terms(question)))[:MAX_KEYWORDS]
    names = {
        row[0].rsplit("/", 1)[-1]
        for row in connection.execute("SELECT relative FROM documents WHERE collection_id=?",
                                      (collection,))
    }
    selected, complete = named_files(question, names)
    if selected and require_days:
        # A weekday mentioned only in a selected filename isn't a row filter.
        require_days = require_days.difference(terms(question) - terms(record_query(question, selected)))
    if not selected and (not keywords and not number or not complete):
        return []
    if number:
        keywords = list(dict.fromkeys([number, "exercise", *keywords]))
    data = """
        SELECT p.id, p.position, p.location, p.text, p.terms, d.relative, d.stamp,
               d.digest, d.revision, c.id AS collection_id, c.root, c.directory, c.identity
          FROM passages p JOIN documents d ON p.revision=d.revision
          JOIN collections c ON d.collection_id=c.id
         WHERE c.id=? AND c.enabled=1
    """
    queries = [(data, [collection])]
    if fts and not selected:
        match = "(SELECT rowid FROM source_fts WHERE source_fts MATCH ?)"
        params = [collection, " OR ".join('"' + word + '"' for word in keywords)]
        queries = [(data + " AND p.id IN " + match, params)]
        if require_complete and row_filter:
            # The index may use an older vocabulary. Include lexical misses
            # before ranking and applying the calculation passage limit.
            queries.append((data + " AND p.id NOT IN " + match, params))
    name_terms = {name: terms(name) for name in names}
    wanted = set(keywords)

    def candidates() -> Iterator[tuple[float, sqlite3.Row]]:
        for row in chain.from_iterable(connection.execute(sql, args) for sql, args in queries):
            cancel.check()
            name = row["relative"].rsplit("/", 1)[-1]
            if selected and name not in selected:
                continue
            if number and exercise_number(row["text"]) != number:
                continue
            if row_filter and not any(row_filter(line) for line in row["text"].splitlines()):
                continue
            indexed = row["terms"].split()
            if not row_filter and require_days and require_days.isdisjoint(indexed):
                continue
            overlap = wanted.intersection(indexed)
            if not overlap and not (selected or number or row_filter):
                continue
            if not row_filter and require_labels and not any(
                require_labels & record_terms(line) for line in row["text"].splitlines()
            ):
                continue
            score = len(overlap) + 0.25 * len(overlap.intersection(name_terms[name]))
            if selected or number:
                score += 5
            score += sum(1 for term in overlap if any(ch.isdigit() for ch in term))
            yield score, row

    def interrupted() -> int:
        try:
            cancel.check()
        except (Cancelled, TimeoutError):
            return 1
        return 0

    # MATCH and joins may do substantial work before yielding the first row.
    connection.set_progress_handler(interrupted, 4096)
    try:
        return heapq.nsmallest(
            limit, candidates(),
            key=lambda hit: (-hit[0], hit[1]["relative"], hit[1]["position"]),
        )
    except OPERATIONAL_ERRORS:
        cancel.check()
        raise
    finally:
        connection.set_progress_handler(None, 0)
