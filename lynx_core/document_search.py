"""Bilingual lexical retrieval shared by FTS5 and the deterministic scan fallback."""

from __future__ import annotations

import heapq
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field

from lynx_core.memory_text import fold, tokenize
from lynx_core.model_http import Cancellation, Cancelled
from lynx_core.turn_types import Citation

MAX_HITS = 3
MAX_CANDIDATES = 120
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
_ALIASES = {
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
_EXERCISE = re.compile(r"\b(?:exercise|problem|question|soru|alistirma)\s*(?:no\.?|#|:)?\s*(\d+)\b"
                       r"|\b(\d+)\.?\s*(?:soru\w*|alistirma\w*)\b")


@dataclass(frozen=True)
class Passage:
    citation: Citation
    text: str = field(repr=False)
    score: float = 0.0


def exercise_number(text: str) -> str:
    found = _EXERCISE.search(fold(text))
    return (found[1] or found[2]) if found else ""


def terms(text: str) -> set[str]:
    words = set()
    for token in tokenize(text):
        if token in _IGNORED or len(token) > 64:
            continue
        words.add(_VOCABULARY.get(token, token))
        # Retain the original term alongside a conservative common suffix stem.
        if len(token) >= 6:
            stem = re.sub(r"(?:lari|leri|nin|nun|nda|nde|daki|deki|ini|unu|si|yi|ni|nu)$", "", token)
            if len(stem) >= 4:
                words.add(stem)
    return words


def index_text(name: str, text: str) -> str:
    return " ".join(sorted(terms(name) | terms(text)))


def named_files(query: str, names: set[str]) -> tuple[set[str], bool]:
    """Match whole basenames and report whether every file reference was covered."""
    question = fold(query)
    # "Winter Lab.md" alone must not also return passages from "Lab.md".
    matches = [
        (match.start(), match.end(), name)
        for name in names
        for match in re.finditer(r"(?<![\w.-])" + re.escape(fold(name)) + r"(?![\w-])", question)
    ]
    starts: dict[int, int] = {}
    for start, end, _ in matches:
        starts[end] = min(start, starts.get(end, start))
    selected = {name for start, end, name in matches if start == starts[end]}
    complete = all(match.end() in starts for match in re.finditer(r"\.(?:txt|md|docx|pdf)\b", question))
    return selected, complete


def ranked_rows(
    connection: sqlite3.Connection,
    collection: str,
    query: str,
    fts: bool,
    cancel: Cancellation,
    limit: int = MAX_CANDIDATES,
    *,
    require_days: frozenset[str] = frozenset(),
) -> list[tuple[float, sqlite3.Row]]:
    question = fold(query[:2048])
    number = exercise_number(question)
    keywords = sorted(terms(question))[:40]
    names = {
        row[0].rsplit("/", 1)[-1]
        for row in connection.execute("SELECT relative FROM documents WHERE collection_id=?",
                                      (collection,))
    }
    selected, complete = named_files(question, names)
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
    params: list[str] = [collection]
    if fts and not selected:
        data += " AND p.id IN (SELECT rowid FROM source_fts WHERE source_fts MATCH ?)"
        params.append(" OR ".join('"' + word + '"' for word in keywords))
    name_terms = {name: terms(name) for name in names}
    wanted = set(keywords)

    def candidates() -> Iterator[tuple[float, sqlite3.Row]]:
        for row in connection.execute(data, params):
            cancel.check()
            name = row["relative"].rsplit("/", 1)[-1]
            if selected and name not in selected:
                continue
            if number and exercise_number(row["text"]) != number:
                continue
            indexed = row["terms"].split()
            if require_days and require_days.isdisjoint(indexed):
                continue
            overlap = wanted.intersection(indexed)
            if not overlap and not (selected or number):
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
    except sqlite3.OperationalError:
        cancel.check()
        raise
    finally:
        connection.set_progress_handler(None, 0)
