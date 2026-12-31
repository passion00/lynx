"""Build the selector's occurrence journal before choosing any operands."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import groupby

from lynx_core.document_search import ACTIVITIES, WEEKDAYS
from lynx_core.memory_text import fold
from lynx_core.model_http import check_cancelled
from lynx_core.record_evidence import (
    MAX_CHANGES, MAX_CHARACTERS, MAX_LABELS, MAX_LINES, MAX_QUANTITIES, MAX_REFERENTS, Change,
    Completion, Correction, Disposition, Exactness, Label, Observation, Reason, RowRole, SourceRecord,
    identifier, labels, quantities, too_much_evidence, without_metadata,
)
from lynx_core.record_forms import (
    CONFIRMED, DIMENSIONS, EXACT, LIMIT, Actor, label_words, plain_label, record_actor,
)
from lynx_core.record_selection import UNCERTAIN, RecordScope, RecordSections
from lynx_core.turn_types import FailureKind, TurnFailure


def inventory_records(rows: Iterable[tuple[str, str, int, str]]) -> Iterator[SourceRecord]:
    previous = None
    position = 0
    for collection, revision, passage_id, row in rows:
        source = (collection, revision, passage_id)
        position = position + 1 if source == previous else 1
        previous = source
        yield SourceRecord(source, position, row)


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
    r"rescheduled|reinstated|reversed|mistake|void|in doubt|on hold|went (?:anyway|after all)|"
    r"tamamlanmadi|bitmedi|devam ediyor|ertelendi|yarida kaldi|emin degilim|sadece plan)\b"
)
_GLUE = re.compile(
    r"\b(?:the|a|an|was|were|has|had|been|is|got|on|for|of|it|this|that|only|yet|just|"
    r"entry|record|value|measurement|activity|trip|goal|task|target|status|note|correction|"
    r"i|my|our|his|her|their|"
    r"gunu|gunku|kayit|etkinlik|hedef\w*|durumu?|notu?|duzeltme|henuz|sadece|yalnizca|"
    r"ben|benim|bizim|onun)\b"
)
_UNRELATED = re.compile(
    r"\b(?:meetings?|class|appointments?|bus|train|flight|concert|lesson|call|reservation|"
    r"toplanti\w*|randevu\w*|otobus\w*|tren\w*|ders\w*|konser\w*)\b"
)
_PARTS = frozenset("morning evening afternoon night sabah sabahi aksam aksami gece gecesi".split())
_TARGETS = (WEEKDAYS, ACTIVITIES, frozenset(DIMENSIONS), _PARTS)
_TARGET_WORDS = frozenset().union(*_TARGETS)


@dataclass(frozen=True, slots=True, repr=False)
class _Annotation:
    change: Change
    target: frozenset[str]
    actor: Actor
    unrelated: bool = False

    def could_describe(self, actor: Actor) -> bool:
        if self.actor == Actor.OTHER:
            return actor == Actor.OTHER
        if self.actor == Actor.SELF:
            return actor in (Actor.NEUTRAL, Actor.SELF)
        return True


def _annotation(row: str, adjacent: bool) -> _Annotation | None:
    """Identify a possible change before treating digits as measured quantities."""
    text = plain_label(fold(without_metadata(row))).replace("’", "'").replace("‘", "'")
    text = " ".join(text.strip(" .!;,…").split())
    if not text or text.startswith("#") or (
        text.endswith(":") and not (_TAG.match(text) or _CANCELLED.search(text))
    ):
        return None
    checkbox = re.match(r"^\[[ x]?\]\s*", text)
    if checkbox:
        text = text[checkbox.end():]
    wrapped = text.startswith(("(", "[")) and text.endswith((")", "]"))
    if wrapped:
        text = text[1:-1].strip(" .!;")
    text = re.sub(r"^(?:correction|update|duzeltme|guncelleme)\s*[:–—-]\s*", "", text)
    tag = _TAG.match(text)
    if tag:
        text = text[tag.end():].strip(" .!;")
    text = re.sub(r"(?<=\w)'s\b", "", text)
    cancelled = _CANCELLED.search(text)
    if not cancelled and not tag and re.search(r"\d", text):
        return None
    confirmed = _CONFIRM.search(text)
    uncertain = (_QUALIFIER.search(text) or LIMIT.search(text)
                 or UNCERTAIN.search(_CANCELLED.sub(" ", text)))
    if not (tag or wrapped or cancelled or confirmed or uncertain):
        return None
    subject = text
    if cancelled:
        # Comments after a retraction can explain it. Still inspect the full
        # change above for contradictions, uncertainty and new measurements.
        head, tail = text[:cancelled.end()], text[cancelled.end():]

        def retain_subject(match: re.Match[str]) -> str:
            phrase = match[0]
            if _UNRELATED.search(phrase) or label_words(phrase) & _TARGET_WORDS:
                return phrase
            return " "

        tail = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", retain_subject, tail)
        tail = re.split(r"\b(?:due to|because(?: of)?|owing to|on account of)\b", tail, maxsplit=1)[0]
        subject = re.sub(
            r"\b(?:(?:yogun|kotu|siddetli) )?(?:yagmur|kar|sis|dolu|hava(?: sartlari| kosullari)?|"
            r"hastalik|firtina) (?:nedeniyle|sebebiyle|yuzunden)\b", " ", head + tail,
        )
    actor = record_actor(subject)
    if _UNRELATED.search(subject) and not label_words(subject) & ACTIVITIES:
        if cancelled and not re.search(r"\d", subject):
            return _Annotation(Change.RETRACT, frozenset(), actor, unrelated=True)
        return None
    subject = _CANCELLED.sub(" ", _CONFIRM.sub(" ", _QUALIFIER.sub(" ", subject)))
    words = label_words(_GLUE.sub(" ", UNCERTAIN.sub(" ", LIMIT.sub(" ", subject))))
    target = _TARGET_WORDS & words
    if not adjacent and not target and not (tag or cancelled):
        return None
    if words - target and not (tag or wrapped or cancelled or _QUALIFIER.search(text)):
        return None
    if target and not (cancelled or tag or wrapped) and re.search(
        r"\b(?:missing|pending|unavailable|unrecorded|not recorded|eksik|yok)\b", text,
    ):
        return None
    change = Change.QUESTION
    if not (uncertain or checkbox or words - target or re.search(r"[\d?]", text)):
        if cancelled and not confirmed:
            change = Change.RETRACT
        elif confirmed and not cancelled:
            change = Change.CONFIRM
    return _Annotation(change, target, actor)


def _decision(
    record: SourceRecord, scope: RecordScope | None, role: RowRole, actor: Actor,
    sections: RecordSections, matched: bool, exactness: Exactness,
) -> tuple[Disposition, Reason]:
    if not matched:
        return Disposition.CONTEXT, Reason.OUTSIDE
    if scope:
        try:
            if not scope.accepts_actor(actor):
                return Disposition.EXCLUDE, Reason.OTHER_PARTICIPANT
        except TurnFailure as error:
            if error.kind != FailureKind.AMBIGUOUS:
                raise
            return Disposition.UNRESOLVED, Reason.AUTHOR
    if sections.ambiguous(role):
        return Disposition.UNRESOLVED, Reason.SECTION
    if role == RowRole.INTENTION:
        if scope and scope.actual_only:
            return Disposition.EXCLUDE, Reason.INTENTION
        return Disposition.UNRESOLVED, Reason.INTENTION
    if scope and scope.needs_completion(record.text):
        return Disposition.UNRESOLVED, Reason.ROUTE
    if role == RowRole.SUMMARY:
        return Disposition.UNRESOLVED, Reason.SUMMARY
    if exactness == Exactness.MISSING:
        return Disposition.UNRESOLVED, Reason.INCOMPLETE
    if exactness != Exactness.EXACT:
        return Disposition.UNRESOLVED, Reason.QUALIFIED
    if role == RowRole.AVERAGE:
        return Disposition.INCLUDE, Reason.OBSERVATION
    return Disposition.INCLUDE, Reason.SUPPORTED


def _observe(
    record: SourceRecord, scope: RecordScope | None, sections: RecordSections,
    matched: bool, classify: Callable[[str], RowRole], heading: bool, tokens: tuple[Label, ...],
) -> Observation:
    words = frozenset(label.canonical for label in tokens)
    # Keep clock words out of person detection. The "o" in "o'clock"
    # would otherwise look like a Turkish third-person pronoun.
    actor = record_actor(without_metadata(record.text))
    amounts = quantities(record)
    fields = words & DIMENSIONS.keys()
    actions = words & ACTIVITIES
    subject = words & _TARGET_WORDS
    if actions and not fields and any(q.unit and q.unit.dimension == "length" for q in amounts):
        subject = subject | {"distance"}
    role = RowRole.CONTEXT
    if not heading and (matched or amounts or subject):
        role = classify(record.text)
    exact = Exactness.MISSING if not amounts else Exactness.QUALIFIED
    if (amounts and all(q.value is not None for q in amounts)
            and role in (RowRole.MEASUREMENT, RowRole.AVERAGE)):
        exact = Exactness.EXACT
    disposition, reason = _decision(record, scope, role, actor, sections, matched, exact)
    if heading:
        reason = Reason.HEADING
    completion = Completion.UNKNOWN
    if role == RowRole.INTENTION:
        completion = Completion.PROPOSED
    elif role == RowRole.MEASUREMENT and reason not in (Reason.SECTION, Reason.ROUTE):
        completion = Completion.RECORDED
    return Observation(
        record.span, record.fingerprint, amounts, tokens, frozenset(fields), actions, subject, identifier(record),
        actor, words & WEEKDAYS, sections.sections, completion, exact, role, (), disposition, reason,
    )


def _correction(
    record: SourceRecord, note: _Annotation, entries: dict[int, Observation], previous: int | None,
    tokens: tuple[Label, ...], sections: RecordSections,
) -> tuple[Correction, list[int]]:
    if note.unrelated:
        targets = []
    elif note.target:
        targets = [
            index for index, item in entries.items()
            if note.could_describe(item.actor) and not any(
                note.target & group and item.subject & group and not note.target & item.subject & group
                for group in _TARGETS
            )
        ]
    else:
        targets = ([previous] if previous is not None and note.could_describe(entries[previous].actor)
                   else [])
    disposition, reason = Disposition.CONTEXT, Reason.OUTSIDE
    if targets:
        item = entries[targets[0]]
        if (len(targets) != 1 or not note.target <= item.subject or note.actor == Actor.UNCLEAR
                or note.actor == Actor.GROUP and item.actor != Actor.GROUP):
            disposition, reason = Disposition.UNRESOLVED, Reason.AMBIGUOUS_TARGET
        elif (note.change == Change.QUESTION
              or any(event.change != note.change for event in item.annotations)
              or note.change == Change.CONFIRM and item.role != RowRole.MEASUREMENT):
            disposition, reason = Disposition.UNRESOLVED, Reason.CONFLICT
        elif note.change == Change.RETRACT:
            disposition, reason = Disposition.EXCLUDE, Reason.RETRACTION
        else:
            reason = Reason.ANNOTATION
    event = Correction(
        record.span, record.fingerprint, note.change, note.actor, tokens, note.target,
        quantities(record), sections.sections, tuple(entries[i].span.occurrence for i in targets),
        disposition, reason,
    )
    return event, targets


def _with_change(item: Observation, event: Correction) -> Observation:
    updated = replace(item, annotations=(*item.annotations, event))
    if item.disposition == Disposition.UNRESOLVED:
        return updated
    if item.disposition == Disposition.CONTEXT or item.reason == Reason.OTHER_PARTICIPANT:
        if event.disposition == Disposition.EXCLUDE:
            return replace(updated, completion=Completion.RETRACTED)
        if event.disposition == Disposition.UNRESOLVED:
            return replace(updated, completion=Completion.UNKNOWN)
        return updated
    if event.disposition == Disposition.UNRESOLVED:
        return replace(updated, disposition=event.disposition, reason=event.reason,
                       completion=Completion.UNKNOWN)
    if event.disposition == Disposition.EXCLUDE:
        return replace(updated, disposition=event.disposition, reason=event.reason,
                       completion=Completion.RETRACTED)
    return updated


def contextual_records(
    records: Iterable[SourceRecord], scope: RecordScope | None,
    matches: Callable[[SourceRecord], bool], classify: Callable[[str], RowRole],
    *, validate: Callable[[SourceRecord], None] | None = None,
) -> Iterator[tuple[SourceRecord, RowRole]]:
    """Journal every occurrence, then project roles for the existing row consumers.

    The per-document buffers contain immutable values. A correction replaces
    the affected observation without overwriting its original role or amount.
    Even non-candidates remain addressable until the document ends.
    """
    count = size = token_count = amount_count = 0
    for _, document in groupby(records, key=lambda item: item.source[:2]):
        sections = RecordSections(scope.actor if scope else Actor.NEUTRAL)
        journal: list[SourceRecord] = []
        entries: dict[int, Observation] = {}
        previous: int | None = None
        changes = 0
        for record in document:
            check_cancelled()
            count += 1
            size += len(record.text)
            if count > MAX_LINES or size > MAX_CHARACTERS:
                raise too_much_evidence()
            tokens = labels(record)
            token_count += len(tokens)
            if token_count > MAX_LABELS:
                raise too_much_evidence()
            if note := _annotation(record.text, previous is not None):
                changes += 1
                if changes > MAX_CHANGES:
                    raise too_much_evidence()
                event, targets = _correction(record, note, entries, previous, tokens, sections)
                if targets or not note.target or note.change == Change.RETRACT:
                    amount_count += len(event.quantities)
                    if amount_count > MAX_QUANTITIES:
                        raise too_much_evidence()
                    if targets and validate:
                        validate(record)
                    for index in targets:
                        entries[index] = _with_change(entries[index], event)
                    journal.append(replace(record, evidence=event))
                    previous = targets[0] if len(targets) == 1 else None
                    continue
            heading = sections.heading(record.text, record)
            matched = not heading and matches(record)
            if matched and validate:
                validate(record)
            item = _observe(record, scope, sections, matched, classify, heading, tokens)
            amount_count += len(item.quantities)
            if amount_count > MAX_QUANTITIES:
                raise too_much_evidence()
            previous = None
            if not heading and (matched or item.quantities and (item.subject or item.fields)):
                if len(entries) >= MAX_REFERENTS:
                    raise too_much_evidence()
                previous = len(journal)
                entries[previous] = item
            journal.append(replace(record, evidence=item))
        for index, record in enumerate(journal):
            item = entries.get(index)
            if item is None:
                yield record, RowRole.CONTEXT
                continue
            role = item.role
            if item.disposition == Disposition.EXCLUDE:
                role = RowRole.EXCLUDED
            elif item.disposition == Disposition.CONTEXT:
                role = RowRole.CONTEXT
            elif item.disposition == Disposition.UNRESOLVED and role in (RowRole.MEASUREMENT, RowRole.AVERAGE):
                role = RowRole.UNCERTAIN
            yield replace(record, evidence=item), role
