"""Build the selector's occurrence journal before choosing any operands."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import groupby

from lynx_core.change_words import (
    CONDITION, CONNECTIVE, CONSEQUENCE, DEFECT, ENTRY_NOUN, EQUIPMENT, INCIDENT, NEGATIVE_PAST,
    NEGATED_DUPLICATE, ORDINAL, PERSONAL_FORMS, POSTPOSITION, REPEATED_ENTRY, RETAIN_ENTRY, change_word,
)
from lynx_core.change_words import EVENT_NOUN as _UNRELATED
from lynx_core.document_search import ACTIVITIES, WEEKDAYS
from lynx_core.memory_text import fold
from lynx_core.model_http import check_cancelled
from lynx_core.record_evidence import (
    MAX_CHANGES, MAX_CHARACTERS, MAX_LABELS, MAX_LINES, MAX_QUANTITIES, MAX_REFERENTS, Change,
    Completion, Correction, Disposition, Exactness, Label, Observation, Reason, RowRole, SourceRecord,
    identifier, labels, quantities, too_much_evidence, without_metadata,
)
from lynx_core.record_forms import (
    CONFIRMED, DIMENSIONS, EXACT, LIMIT, PAST_ACTION, Actor, label_words, plain_label, record_actor,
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
    r"\b(?:cancell?ed|had to cancel|ended up cancell?ing|called (?:it )?off|"
    r"called(?=(?: [a-z']+){1,5} off\b)|retracted|withdrawn|voided|"
    r"iptal(?: (?:edildi|edilmis|edilmisti|etti[mkn]?|ettiler|oldu))?)\b"
)
# The governed verb distinguishes absence from a potentially partial
# effort and from a denial of the cancellation itself.
_NEGATIVE_AUX = (
    r"(?:(?:did|could)(?: not|n't|nt)(?: (?:get|manage) to)?|never(?: managed to)?|"
    r"(?:was|were)(?: unable| not able|n't able) to|failed to)"
)
_OMISSION = re.compile(
    r"\b(?:(?:does|do|did|should|must)(?:n't| not) (?:count|include|be counted|be included)|"
    r"leave out|exclude|ignore|omit|disregard|(?:hesaba katma|sayma)(?:yin)?|dahil etme(?:yin)?|"
    r"haric(?: tut(?:un)?)?|toplamdan cikar(?:in)?|yok say(?:in)?)\b"
)
_COLLECTIVE = re.compile(
    r"\b(?:they (?:both|each|all)|(?:both|all) (?:of )?(?:them|their)|both .{0,40} their|ikisi de|ikisi birden|her ikisi)\b"
)
_DENIED = re.compile(
    rf"\b(?:{_NEGATIVE_AUX} (?:actually )?"
    r"(?:walk|run|swim|drive|cycle|ride|hike|jog|ski|row|climb|skate|sail|bike|"
    r"go(?: ahead)?|do|take|happen|occur|attend|join|participate|make|perform|start|begin)|"
    r"(?:never|(?:have|has|had)(?: not|n't)) (?:actually )?"
    r"(?:happened|occurred|took|taken|went|gone|did|done|walked|swam|swum|ran|run|"
    r"drove|driven|cycled|ridden|hiked|jogged|joined|attended|participated)|"
    r"(?:was|were)(?:n't| not) (?:done|held|performed)|skipped|"
    r"no (?=walk(?:ing)?\b|run(?:ning)?\b|swim(?:ming)?\b|driv(?:e|ing)\b|rid(?:e|ing)\b|"
    r"hik(?:e|ing)\b|activity\b)|"
    r"(?:gercekles|gerceklestiril|yapil|ol|duzenlen|yurun)[ae]?m[ae](?:di|mis)(?:r|tir|ti)?)\b"
)
_PARTIAL = re.compile(
    rf"\b(?:(?:{_NEGATIVE_AUX}|not|haven't|hasn't) (?:finish(?:ed)?|completed?)|"
    r"(?:tamamlan?|bitir)(?:y?[ae])?m[ae]\w*|bitmedi)\b"
)
_CONFIRM = re.compile(
    rf"\b(?:{CONFIRMED}|{EXACT}|complete|verified|(?:goal|target) (?:met|reached|achieved)|"
    r"tamam|bitti|yapildi|gerceklestirdim|katildim|hedef\w* (?:gerceklesti|ulasildi|ulastim)|"
    r"did go (?:on|for)|(?:did|took)(?= (?:it|this|that|the|my|walk|run|swim|drive|cycle|"
    r"walking|running|swimming)\b)|went (?:on|for)|took place|happened)\b"
)
_AFFIRMATIVE = re.compile(rf"\b(?:{PAST_ACTION})\b")
_QUALIFIER = re.compile(
    r"\b(?:give or take|or so|more or less|at (?:most|least)|kadar|awaiting confirmation|"
    r"to be confirmed|in progress|inaccurate|unfulfilled|unconfirmed|abandoned|not final|"
    r"(?:not|isn't|wasn't|aren't|weren't) (?:(?:quite|so|too|really|entirely|completely|at all) )?sure|"
    r"did(?: not|n't) (?:finish|go|complete)|was(?: not|n't) completed|never happened|"
    r"planned only|only (?:planned|a plan)|unreliable|aborted|postponed|deferred|"
    r"rescheduled|reinstated|reversed|mistake|void|in doubt|on hold|went (?:anyway|after all)|"
    r"tamamlanmadi|bitmedi|devam ediyor|ertelendi|yarida kaldi|emin degilim|sadece plan)\b"
)
_GLUE = re.compile(
    r"\b(?:the|a|an|was|were|has|had|been|is|got|on|for|of|it|this|that|only|yet|just|"
    r"entry|record|value|measurement|activity|trip|goal|task|target|status|note|correction|"
    r"i|my|our|his|her|their|he|she|they|we|you|your|to|place|part|in|actually|one|off|"
    r"bu|bunu|su|sunu|o|onu|bir|de|da|aslinda|hic|"
    r"gun|gunu|gunku|kayit|etkinlik|hedef\w*|durumu?|notu?|duzeltme|henuz|sadece|yalnizca|"
    r"ben|benim|biz|bizim|onun|etkinlig\w*|aktivite\w*|gezi\w*)\b"
)
_PARTS = frozenset("morning evening afternoon night sabah sabahi aksam aksami gece gecesi".split())
_TARGETS = (WEEKDAYS, ACTIVITIES, frozenset(DIMENSIONS), _PARTS)
_TARGET_WORDS = frozenset().union(*_TARGETS)
_NOT_CANCELLED = re.compile(
    rf"\b(?:{_NEGATIVE_AUX} (?:cancel|call off)|(?:not|never|(?:was|were|is|has|had)n't)"
    r"(?: been)? (?:cancell?ed|called off)|"
    r"iptal (?:degil\w*|(?:edil|et|ed|ol)[ae]?m[ae]\w*))\b"
)
_OWNER = re.compile(
    r"\b(?:my|our|his|her|their|your|benim|bizim|onun|yuruyusumu?|kosumu?|surusumu?|yuzmemi?)\b"
)


@dataclass(frozen=True, slots=True, repr=False)
class _Annotation:
    change: Change
    target: frozenset[str]
    actor: Actor
    unrelated: bool = False
    nearby: bool = False
    # An explicit challenge still matters if it precedes the first reading
    # or is separated from a possible target by prose.
    challenge: bool = False
    pronouns: frozenset[str] = frozenset()
    ordinal: bool = False
    multiple: bool = False

    def could_describe(self, actor: Actor) -> bool:
        if self.actor == Actor.OTHER:
            return actor == Actor.OTHER
        if self.actor == Actor.SELF:
            return actor in (Actor.NEUTRAL, Actor.SELF)
        return True

    def matches(self, item: Observation) -> bool:
        if not self.could_describe(item.actor):
            return False
        if self.target & ACTIVITIES and not item.activities and item.fields & {
            "mass", "weight", "temperature", "width", "height",
        }:
            return False
        if self.actor == Actor.OTHER:
            explicit = {PERSONAL_FORMS[word.canonical] for word in item.labels
                        if word.canonical in PERSONAL_FORMS}
            return not (explicit and self.pronouns and self.pronouns.isdisjoint(explicit))
        return True


def _words(text: str) -> frozenset[str]:
    return frozenset(change_word(word) for word in re.findall(r"[a-z]+", text))


_BREAK = re.compile(r"[.,;:!–—]|\s+-\s+")


def _clause(text: str, predicate: re.Match[str]) -> str:
    """Reduce reason and time clauses around the change, retaining its arguments."""
    before, after = text[:predicate.start()], text[predicate.end():]

    def aside(match: re.Match[str]) -> str:
        phrase = match[0]
        if INCIDENT.search(phrase) or CONNECTIVE.search(phrase):
            return " "
        if _UNRELATED.search(phrase) or _words(phrase) & _TARGET_WORDS:
            return phrase
        return " "

    before = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", aside, before)
    after = re.sub(r"\([^()]*\)|\[[^\[\]]*\]", aside, after)
    # In "cancelled the meeting after ..." the object precedes the
    # connective. In "cancelled after ..." the change has no such object.
    after = CONNECTIVE.split(after, maxsplit=1)[0]
    parts = _BREAK.split(after, maxsplit=1)
    if len(parts) == 2 and (INCIDENT.search(parts[1]) or POSTPOSITION.search(parts[1])):
        after = parts[0]

    # A leading subordinate clause can close with a comma, a conjunction
    # or a Turkish postposition. Keep an activity named *before* an inset
    # reason, e.g. "Salı yürüyüşümü otobüsü kaçırdığım için iptal ettim".
    if closing := POSTPOSITION.search(before):
        prefix = before[:closing.start()]
        front = ""
        if cause := CONDITION.search(prefix):
            front = prefix[:cause.start()]
        elif event := _UNRELATED.search(prefix):
            if _words(prefix[:event.start()]) & ACTIVITIES:
                front = prefix[:event.start()]
        elif _words(prefix) & ACTIVITIES:
            # Preserve a leading object even with an unfamiliar reason.
            # A lone activity immediately before "nedeniyle" is itself a cause.
            for word in re.finditer(r"[a-z]+", prefix):
                if change_word(word[0]) in ACTIVITIES and prefix[word.end():].strip():
                    front = prefix[:word.end()]
                    break
        before = front + " " + before[closing.end():]
    # A result clause begins a new assertion. An inset reason can
    # leave the day or activity of the main clause to its left.
    before = CONSEQUENCE.split(before)[-1]
    opening = CONNECTIVE.search(before)
    if opening or INCIDENT.search(before):
        leading = before[:opening.start()] if opening else ""
        if INCIDENT.search(leading) or not (_words(leading) & _TARGET_WORDS or _UNRELATED.search(leading)):
            leading = ""
        split = _BREAK.finditer(before, opening.end() if opening else 0)
        cut = max((m.end() for m in split), default=0)
        if cut:
            before = leading + " " + re.sub(r"^\s*(?:and|ve)\s+", "", before[cut:])
        elif leading:
            before = leading
        else:
            # Without punctuation keep a trailing finite subject or agent.
            agent = re.search(r"\b(i|she|he|we|they|it|ben|biz)(?:\s+(?:was|had|got))?\s*$", before)
            if agent:
                before = agent[0]
    return " ".join((before + " " + predicate[0] + " " + after).split())


def _change_actor(clause: str, cancelled: bool) -> Actor:
    # An explicit possessor belongs to the activity even if someone else
    # cancelled it. The agent alone cannot override that owner.
    if cancelled and (owned := _OWNER.findall(clause)):
        return record_actor(" ".join(owned).replace("yuzmemi", "yuzmem"))
    person = record_actor(clause)
    agreement = None
    if verb := NEGATIVE_PAST.search(clause):
        agreement = verb[2] or ""
    elif agent := re.search(r"\biptal etti(m|n|k|ler)?\b", clause):
        agreement = agent[1] or ""
    if agreement is not None:
        speaker = (Actor.SELF if agreement in ("m", "im", "tim") else
                   Actor.GROUP if agreement in ("k", "iz", "tik") else Actor.OTHER)
        return speaker if person in (Actor.NEUTRAL, speaker) else Actor.UNCLEAR
    return person


def _entry_issue(text: str) -> bool:
    """A fault can be asserted of an entry, or stand alone as its status."""
    if not DEFECT.search(text):
        return False
    if ENTRY_NOUN.search(text) or re.search(
        r"\b(?:entered|recorded|logged|copied|kaydedil\w*|girildi|yazildi)\b", text,
    ):
        return True
    residue = re.sub(r"\b(?:first|second|last|ilk|ikinci|son|one|has|been|a|bir)\b", " ", text)
    return not _words(_GLUE.sub(" ", DEFECT.sub(" ", residue))) - _TARGET_WORDS


def _possessor(match: re.Match[str]) -> str:
    word = match[1]
    if (change_word(word) in _TARGET_WORDS or _UNRELATED.fullmatch(word)
            or word in {"it", "that", "this", "yesterday", "today"}):
        return word
    return "their"


def _annotation(row: str, adjacent: bool) -> _Annotation | None:
    """Identify a possible change before treating digits as measured quantities."""
    text = plain_label(fold(without_metadata(row))).replace("’", "'").replace("‘", "'")
    text = " ".join(text.strip(" .!;,…*_").split())
    if not text:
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
    text = RETAIN_ENTRY.sub(" ", text)
    if REPEATED_ENTRY.search(text) or re.search(r"\bneither (?:of )?them\b", text) and _words(text) & ACTIVITIES:
        # A reference to the original is not a date for the later
        # occurrence. Neither measurement can be assumed correct.
        return _Annotation(Change.QUESTION, _words(text) & ACTIVITIES, Actor.NEUTRAL,
                           challenge=True, multiple=True)
    issue = _entry_issue(text)
    negated = _NOT_CANCELLED.search(text)
    omitted = _OMISSION.search(text)
    if omitted and not (tag or ENTRY_NOUN.search(text) or _words(text) & _TARGET_WORDS
                        or re.search(r"\b(?:this|it|that|bu|bunu|onu)\b", text)):
        # A general statement about counting has no object in the log.
        omitted = None
    cancelled = _CANCELLED.search(text) or omitted
    denied = _DENIED.search(text) or NEGATIVE_PAST.search(text)
    partial = _PARTIAL.search(text)
    predicate = negated or cancelled or denied or partial
    if not (issue or predicate or tag) and (
        text.startswith("#") or text.endswith(":") or re.search(r"\d", text)
    ):
        return None
    if cancelled and not negated and (denied or partial or issue or _CANCELLED.search(text, cancelled.end())):
        # Two events in a single line need separate labels and statuses.
        return _Annotation(Change.QUESTION, frozenset(), Actor.NEUTRAL, challenge=True, multiple=True)
    anchor = predicate or (DEFECT.search(text) if issue else None)
    subject = _clause(text, anchor) if anchor else text
    subject = EQUIPMENT.sub("equipment", subject)
    if predicate and _COLLECTIVE.search(subject) and not _UNRELATED.search(subject):
        # "They both" can refer back to separate he/she observations.
        # It cannot inherit a single adjacent subject.
        return _Annotation(Change.QUESTION, _words(subject) & ACTIVITIES, Actor.OTHER,
                           challenge=True, multiple=True)
    # Check the whole note for a conflicting change or new quantity, but
    # don't turn "the meeting ran late" into a completed run.
    residue = text if not predicate else text[:predicate.start()] + " " + text[predicate.end():]
    residue = re.sub(r"\b(?:after|before|due to|because of) missing\b|\bso (?:i|we|he|she|they) could\b|"
                     r"\bran over\b", " ", residue)
    confirmed = _CONFIRM.search(residue) or _AFFIRMATIVE.search(_DENIED.sub(" ", subject))
    uncertain = (issue or negated or checkbox or partial or _QUALIFIER.search(residue)
                 or LIMIT.search(residue) or UNCERTAIN.search(residue)
                 or re.search(r"[\d?]|\b(?:but|unless|if|or|ama|veya)\b", text))
    if not (tag or wrapped or predicate or confirmed or uncertain):
        return None

    # An apostrophe on a weekday marks the date. A person's possessive
    # supplies an owner. Turkish "o yürüyüşü" uses a determiner, not "he".
    subject = re.sub(r"\b([a-z]+)'(?:s|n?in|n?un)\b", _possessor, subject)
    subject = re.sub(r"\bo (?=yuruyus|kosu|yuzme|surus|etkinlig|aktivite|gun(?:ku|u)?\b)", "su ", subject)
    cancellation = bool(cancelled or negated)
    actor = _change_actor(subject, cancellation)
    # Resolve whole qualifiers before looking up bilingual field names.
    # In "not sure" the adjective folds to the same token as Turkish süre.
    subject = _QUALIFIER.sub(" ", subject)
    target = _words(subject) & _TARGET_WORDS
    if not predicate and not issue and _UNRELATED.search(subject) and INCIDENT.search(subject):
        return _Annotation(Change.QUESTION, frozenset(), actor, unrelated=True)
    if not predicate and not re.search(r"[\d?]", text) and DEFECT.search(text):
        if not DEFECT.search(NEGATED_DUPLICATE.sub(" ", text)):
            return None
        if not (issue or tag or target or wrapped):
            return None

    if not adjacent and not target and not (tag or predicate or issue):
        return None
    if cancelled and (marker := _CANCELLED.search(subject)):
        tail = subject[marker.end():]
        if _UNRELATED.search(tail) and re.match(r"\s*(?:[(\[,;–—-]|(?:to|for)\b)", tail):
            return _Annotation(Change.QUESTION, frozenset(), Actor.NEUTRAL, challenge=True)
    if omitted:
        subject = ENTRY_NOUN.sub(" ", _OMISSION.sub(" ", subject))
        subject = re.sub(r"\b(?:please|lutfen)\b", " ", subject)
    subject = _PARTIAL.sub(" ", _NOT_CANCELLED.sub(" ", subject))
    subject = NEGATIVE_PAST.sub(" ", _DENIED.sub(" ", _CANCELLED.sub(" ", subject)))
    if _UNRELATED.search(subject) and not target & (ACTIVITIES | DIMENSIONS.keys()):
        # Require a simple noun phrase. "Bus" in an unparsed explanation
        # cannot, on its own, establish an unrelated cancellation.
        phrase = _UNRELATED.sub(" ", DEFECT.sub(" ", ENTRY_NOUN.sub(" ", subject)))
        modifiers = {"work", "business", "school", "last", "next", "service", "seferi", "family", "team",
                     "both", "each", "ikisi"}
        if not label_words(_GLUE.sub(" ", phrase)) - target - modifiers:
            return _Annotation(Change.RETRACT, frozenset(), actor, unrelated=True)
    subject = _AFFIRMATIVE.sub(" ", _CONFIRM.sub(" ", subject))
    words = _words(_GLUE.sub(" ", UNCERTAIN.sub(" ", LIMIT.sub(" ", subject))))
    if words - target and not (tag or wrapped or predicate or issue or _QUALIFIER.search(text)):
        return None
    if target and not (predicate or issue or tag or wrapped) and re.search(
        r"\b(?:missing|pending|unavailable|unrecorded|not recorded|eksik|yok)\b", text,
    ):
        return None
    change = Change.QUESTION
    if not (uncertain or words - target):
        if predicate and not confirmed:
            change = Change.RETRACT
        elif confirmed and not predicate:
            change = Change.CONFIRM
    nearby = bool(re.search(r"\b(?:this|that|bu|su|bunu|sunu)\b", subject)
                  or actor != Actor.NEUTRAL and (denied or change == Change.CONFIRM))
    # Preserve the same ownership decision within Actor.OTHER, where
    # "he cancelled her walk" must not match a walk by the agent.
    owners = _OWNER.findall(subject) if cancellation else []
    persons = owners or _words(subject)
    pronouns = frozenset(PERSONAL_FORMS[w] for w in persons if w in PERSONAL_FORMS)
    return _Annotation(change, target, actor, nearby=nearby, challenge=bool(predicate or issue),
                       pronouns=pronouns, ordinal=bool(issue and ORDINAL.search(subject)))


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
    tokens: tuple[Label, ...], sections: RecordSections, *, unbound: bool = False,
) -> tuple[Correction, list[int]]:
    if note.unrelated:
        targets = []
    elif (not unbound and previous is not None and note.nearby
          and not note.target & (WEEKDAYS | _PARTS) and note.target <= entries[previous].subject):
        # "I didn't do this walk" beside somebody else's walk must not
        # jump back to an earlier walk by the speaker.
        targets = [previous] if note.matches(entries[previous]) else []
    elif note.target or unbound:
        targets = [
            index for index, item in entries.items()
            if note.matches(item) and not any(
                note.target & group and item.subject & group and not note.target & item.subject & group
                for group in _TARGETS
            )
        ]
    else:
        targets = [previous] if previous is not None and note.matches(entries[previous]) else []
    disposition, reason = Disposition.CONTEXT, Reason.OUTSIDE
    if targets:
        item = entries[targets[0]]
        if (unbound or len(targets) != 1 or not note.target <= item.subject or note.actor == Actor.UNCLEAR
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
        pending: list[tuple[int, _Annotation, Correction]] = []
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
                if note.ordinal or note.multiple:
                    # The second entry need not be the adjacent one, and
                    # several changes cannot inherit one adjacent subject.
                    previous = None
                event, targets = _correction(record, note, entries, previous, tokens, sections)
                if note.challenge and event.quantities and matches(record):
                    # A status sharing a line with a possible value cannot
                    # silently remove that value or an earlier observation.
                    raise TurnFailure(FailureKind.AMBIGUOUS, "Which entries are valid measurements?")
                if note.challenge and not targets and (
                    previous is None or note.target and (not note.nearby or note.target & (WEEKDAYS | _PARTS))
                ):
                    pending.append((len(journal), note, event))
                if targets or not note.target or note.challenge:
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
        # A warning can come first. Challenge possible readings in this
        # document without treating a later observation as a retraction.
        for index, note, original in pending:
            check_cancelled()
            row = journal[index]
            possible = entries
            if not note.target and not note.multiple and original.sections:
                # A heading can limit a detached warning only if it names
                # one subject and the section actually records that subject.
                heading = original.sections[-1]
                topic = {label.canonical for label in heading.labels} & (ACTIVITIES | DIMENSIONS.keys())
                if len(topic) == 1 and heading.role != RowRole.UNCERTAIN:
                    local = {i: item for i, item in entries.items() if heading in item.sections}
                    if any(item.quantities and topic <= item.subject for item in local.values()):
                        possible = local
            event, targets = _correction(row, note, possible, None, original.labels, sections, unbound=True)
            if targets and validate:
                validate(row)
            event = replace(event, sections=original.sections)
            journal[index] = replace(row, evidence=event)
            for target in targets:
                entries[target] = _with_change(entries[target], event)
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
