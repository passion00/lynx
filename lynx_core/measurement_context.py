"""Resolve sections and annotations on original occurrences in document order."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import groupby

from lynx_core.document_search import ACTIVITIES, WEEKDAYS
from lynx_core.memory_text import fold
from lynx_core.record_forms import (
    CONFIRMED, DIMENSIONS, EXACT, LIMIT, Actor, label_words, plain_label, record_actor,
)
from lynx_core.record_selection import UNCERTAIN, RecordScope, RecordSections, RowRole, unclear


@dataclass(frozen=True)
class SourceRecord:
    """One occurrence in an indexed passage, counting nonempty source lines."""

    source: tuple[str, str, int]
    position: int
    text: str = field(repr=False)


def inventory_records(rows: Iterable[tuple[str, str, int, str]]) -> Iterator[SourceRecord]:
    previous = None
    position = 0
    for collection, revision, passage_id, row in rows:
        source = (collection, revision, passage_id)
        position = position + 1 if source == previous else 1
        previous = source
        yield SourceRecord(source, position, row)


class _Status(StrEnum):
    CANCELLED = "cancelled"
    CONFIRMED = "confirmed"
    UNCLEAR = "unclear"


_TAG = re.compile(
    r"^(?:(?:goal |task |target |entry )?status|(?:hedef |gorev )?durumu?)\b\s*[:|=–—-]?\s*"
)
_CANCELLED = re.compile(
    r"\b(?:cancell?ed|called off|retracted|withdrawn|voided|did(?: not|n't) (?:happen|take place)|"
    r"iptal(?: (?:edildi|edilmis|edilmisti|ettim|ettik|oldu))?|gerceklesmedi)\b"
)
_CONFIRM = re.compile(
    rf"\b(?:{CONFIRMED}|{EXACT}|complete|verified|(?:goal|target) (?:met|reached|achieved)|"
    r"tamam|bitti|yapildi|hedef\w* (?:gerceklesti|ulasildi|ulastim))\b"
)
_QUALIFIER = re.compile(
    r"\b(?:give or take|or so|more or less|at (?:most|least)|kadar|awaiting confirmation|"
    r"to be confirmed|in progress|inaccurate|unfulfilled|unconfirmed|abandoned|not sure|not final|"
    r"did(?: not|n't) (?:finish|go|complete)|was(?: not|n't) completed|never happened|"
    r"planned only|only (?:planned|a plan)|unreliable|aborted|postponed|deferred|"
    r"tamamlanmadi|bitmedi|devam ediyor|ertelendi|yarida kaldi|emin degilim|sadece plan)\b"
)
_GLUE = re.compile(
    r"\b(?:the|a|an|was|were|has|had|been|is|got|on|for|of|it|this|that|only|yet|just|"
    r"entry|record|value|measurement|activity|trip|goal|task|target|status|note|correction|"
    r"i|my|our|his|her|their|"
    r"gunu|gunku|kayit|etkinlik|hedef\w*|durumu?|notu?|duzeltme|henuz|sadece|yalnizca|"
    r"ben|benim|bizim|onun)\b"
)
_PARTS = frozenset("morning evening afternoon night sabah sabahi aksam aksami gece gecesi".split())
_TARGETS = (WEEKDAYS, ACTIVITIES, frozenset(DIMENSIONS), _PARTS)
_TARGET_WORDS = frozenset().union(*_TARGETS)


@dataclass(frozen=True)
class _Annotation:
    status: _Status
    target: frozenset[str]
    actor: Actor

    def could_describe(self, actor: Actor) -> bool:
        if self.actor == Actor.OTHER:
            return actor == Actor.OTHER
        if self.actor == Actor.SELF:
            return actor in (Actor.NEUTRAL, Actor.SELF)
        return True


def _annotation(row: str, adjacent: bool) -> _Annotation | None:
    """Distinguish a status from a new value, a heading or incidental prose."""
    text = plain_label(fold(row)).replace("’", "'").replace("‘", "'")
    text = re.sub(r"^\d+[.)]\s+", "", text).strip(" .!;,…")
    if not text or text.startswith("#") or text.endswith(":") and not _TAG.match(text):
        return None
    checkbox = re.match(r"^\[[ x]?\]\s*", text)
    if checkbox:
        text = text[checkbox.end():]
    wrapped = text.startswith(("(", "[")) and text.endswith((")", "]"))
    text = text.strip("()[] .!;")
    text = re.sub(r"^(?:correction|update|duzeltme|guncelleme)\s*[:–—-]\s*", "", text)
    tag = _TAG.match(text)
    if tag:
        text = text[tag.end():].strip("()[] .!;")
    if re.search(r"\d", text):
        # An annotated amount is a candidate record in its own right.
        if tag and adjacent:
            return _Annotation(_Status.UNCLEAR, frozenset(), Actor.NEUTRAL)
        return None
    text = re.sub(r"(?<=\w)'s\b", "", text)
    cancelled = _CANCELLED.search(text)
    confirmed = _CONFIRM.search(text)
    uncertain = (_QUALIFIER.search(text) or LIMIT.search(text)
                 or UNCERTAIN.search(_CANCELLED.sub(" ", text)))
    if not (tag or wrapped or cancelled or confirmed or uncertain):
        return None
    subject = text
    if cancelled:
        subject = re.split(r"\b(?:due to|because of|because)\b", text, maxsplit=1)[0]
    # Pronouns in a reason do not identify the person whose trip changed.
    actor = record_actor(subject)
    subject = _CANCELLED.sub(" ", _CONFIRM.sub(" ", _QUALIFIER.sub(" ", subject)))
    words = label_words(_GLUE.sub(" ", UNCERTAIN.sub(" ", LIMIT.sub(" ", subject))))
    target = _TARGET_WORDS & words
    if not adjacent and not target:
        return None
    if words - target and not (tag or wrapped or cancelled and target & ACTIVITIES):
        # "Tuesday's meeting was cancelled" and "almost missed the bus"
        # don't describe the status of a trip.
        return None
    if target and not (cancelled or tag or wrapped):
        # A labeled missing value needs the ordinary missing-record check.
        if re.search(r"\b(?:missing|pending|unavailable|unrecorded|not recorded|eksik|yok)\b", text):
            return None
    status = _Status.UNCLEAR
    if not (uncertain or checkbox or words - target or "?" in text):
        if cancelled and not confirmed:
            status = _Status.CANCELLED
        elif confirmed and not cancelled:
            status = _Status.CONFIRMED
    return _Annotation(status, target, actor)


@dataclass
class _Entry:
    record: SourceRecord
    role: RowRole
    actor: Actor
    status: _Status | None = None


def _apply(
    note: _Annotation, entries: list[_Entry], previous: _Entry | None,
    outside: set[tuple[Actor, frozenset[str]]],
) -> _Entry | None:
    """An unlabelled status is local. A labelled one can reach an earlier entry."""
    if note.target:
        matches = []
        for entry in entries:
            if not note.could_describe(entry.actor):
                continue
            words = label_words(fold(entry.record.text))
            if any(note.target & group and words & group and not note.target & words & group
                   for group in _TARGETS):
                continue
            if not note.target <= words:
                raise unclear("Which measurement does the note refer to?")
            matches.append(entry)
        if not any(entry.role != RowRole.EXCLUDED for entry in matches):
            return None
        if len(matches) > 1 or any(
            note.target <= labels and note.could_describe(actor) for actor, labels in outside
        ):
            raise unclear("Which measurement does the note refer to?")
        previous = matches[0]
    if previous is None or previous.role == RowRole.EXCLUDED:
        return None
    if not note.could_describe(previous.actor):
        return None
    if (note.status == _Status.UNCLEAR or note.actor == Actor.UNCLEAR
            or note.actor == Actor.GROUP and previous.actor != Actor.GROUP
            or previous.status and previous.status != note.status
            or note.status == _Status.CONFIRMED and previous.role != RowRole.MEASUREMENT):
        raise unclear("Which labeled measurements are exact and completed?")
    previous.status = note.status
    return previous


def contextual_records(
    records: Iterable[SourceRecord], scope: RecordScope | None,
    matches: Callable[[SourceRecord], bool], classify: Callable[[str], RowRole],
    *, validate: Callable[[SourceRecord], None] | None = None,
) -> Iterator[tuple[SourceRecord, RowRole]]:
    """Interpret the original lines before yielding any operands from a document.

    The selector and inventory supply their own candidate predicates and role
    checks. Neither predicate gets to hide a heading or a later annotation.
    """
    for _, document in groupby(records, key=lambda item: item.source[:2]):
        sections = RecordSections(scope.actor if scope else Actor.NEUTRAL)
        entries: list[_Entry] = []
        outside: set[tuple[Actor, frozenset[str]]] = set()
        previous = None
        for record in document:
            row = record.text
            if note := _annotation(row, previous is not None):
                previous = _apply(note, entries, previous, outside)
                if previous and validate:
                    # A fragment may end after "cancelled" and omit
                    # a qualification in the next indexed chunk.
                    validate(record)
                if previous or not note.target or note.status == _Status.CANCELLED:
                    continue
                # An unmatched "Tuesday duration: estimated" can itself
                # describe a missing measurement. Give the normal scope
                # check a chance to identify it, even in an unranked file.
            previous = None
            if sections.heading(row):
                continue
            if not matches(record):
                # A swim cannot supply walking distance, but it can make
                # "Tuesday was cancelled" ambiguous. Keep just its labels.
                if scope and re.search(r"\d", row):
                    labels = _TARGET_WORDS & label_words(fold(row))
                    if labels & ACTIVITIES:
                        outside.add((record_actor(row), labels))
                continue
            if validate:
                validate(record)
            role = classify(row)
            actor = record_actor(row)
            if scope and not scope.accepts_actor(actor):
                # Retain the referent. A later "Tuesday's walk" could
                # otherwise be assigned to the wrong person.
                role = RowRole.EXCLUDED
            elif sections.ambiguous(role):
                raise unclear("Which labeled measurements are exact and completed?")
            previous = _Entry(record, role, actor)
            entries.append(previous)
        for entry in entries:
            if (entry.role == RowRole.EXCLUDED or entry.status == _Status.CANCELLED
                    or scope and scope.actual_only and entry.role == RowRole.INTENTION):
                yield entry.record, RowRole.EXCLUDED
                continue
            if scope and scope.needs_completion(entry.record.text):
                raise unclear("Which routes were actually completed, and what distance was covered?")
            yield entry.record, entry.role
