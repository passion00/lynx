"""Resolve personal questions from eligible assertions before any visible generation."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import cache
from typing import TYPE_CHECKING

from lynx_core.memory_text import MIN_CONFIDENCE
from lynx_core.model_http import check_cancelled
from lynx_core.monthly import CHARGES, TL
from lynx_core.personal_claims import (
    ATTRIBUTES, COLORS, PRONOUNS, RELATIONS, Claim, alias, birthday, declarations, named, role,
    requests_confirmation, specifies_color, words,
)
from lynx_core.text_normalization import fold

if TYPE_CHECKING:
    from lynx_core.database import LynxDatabase

_FIELDS = {
    "name": r"names?|called|named|ad(?:i|ini|iydi|idir|im|lari|larini)?|ism(?:i|ini|iydi|im)|isim(?:leri|lerini)?",
    "birthday": r"birthday|dogum gun\w*",
    "favorite_toy": r"favou?rite toy|en sevdigi oyuncak|favori oyuncagi",
    "favorite_food": r"favou?rite food|en sevdigi yemek|favori yemegi",
    "breed": r"breed|cins(?:i|ini|ten)?|irk(?:i|ini|tan)?",
    "weight": r"weigh(?:s|t)?|agirlig\w*|kilo\w*",
    "age": r"(?<=how )old|age|yas(?:i|inda|indaydi|ini|indadir|im|indayim)?",
    "eyes": r"eye[sd]?|iri(?:s|ses)|goz(?:u|ler\w*|un\w*|lu\w*)?",
    "coat": r"fur|coat|hair|tuy\w*|kurk\w*|sac(?:i|lari)",
    "collar": r"collar|tasma\w*",
    "favorite_color": r"favou?rite colou?r|(?:favori|en sevdigim) ren\w*",
}
_ATTRIBUTE = re.compile(r"\b(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _FIELDS.items()) + r")\b")
_ASK = re.compile(
    r"\b(?:what|which|when|how old|how much|remember|tell me|remind me|do you know|can you recall|"
    r"ne|nedir|neydi|hangi|kac|misin|musun|mi|mu|hatirliyor\w*|soyler|biliyor\w*)\b"
)
_TURKISH = re.compile(
    r"\b(?:ne|nedir|neydi|hangi|kac|mi|mu|ren[gk]\w*|goz\w*|hatirliyor\w*|yasinda\w*|"
    r"tuy\w*|sevdigim|sevdigi|dogum|oyuncak|soyler|adi\w*|ismi\w*|cinsi\w*|irki\w*|agirlig\w*|kilo\w*)\b"
)
_INDIRECT = re.compile(
    r"^if | \bif\b.*\bwould\b|\b(?:why|neden|translate|cevir\w*|explain|suppose|imagine|eger|olsa\w*|"
    r"what(?:'s| is) wrong|how (?:can|do|should|would) i|what (?:can|should|would) i|"
    r"nasil(?! (?:bir )?renk)|oner\w*|teach|suggest|describe how)\b"
)
_IDENTITY = re.compile(
    r"\b(?:my (?:own )?(?:name|age|eyes?|hair|weight|favou?rite colou?r)|how old am i|"
    r"how much do i weigh|adim|ismim|yasim|yasindayim|sevdigim|favori|gozlerim|saclarim)\b"
)
_POSSESSIVE = re.compile(r"['’](?:s|n?[ıiuü]n)$", re.I)


@dataclass(frozen=True)
class Question:
    fields: tuple[tuple[str, str], ...] = field(repr=False)
    turkish: bool
    supplied: tuple[Claim, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class Support:
    claim: Claim = field(repr=False)
    conversation_id: int | None
    message_id: int | None
    fact_id: int | None
    stamp: str = field(repr=False)
    position: int = 0

    @property
    def order(self) -> tuple[str, int, int, int]:
        return self.stamp or "", self.message_id or 0, self.position, self.fact_id or 0


@dataclass(frozen=True)
class Recall:
    answer: str = field(repr=False)
    sources: tuple[Support, ...] = ()
    clarification: bool = False


def mentions_personal_attribute(text: str) -> bool:
    clean = words(text)
    if re.search(r"\byears? old\b|(?:-eyed|\bgozlu\w*)\b", clean):
        return True
    fields = {match.lastgroup for match in _ATTRIBUTE.finditer(clean)}
    colors = {"eyes", "coat", "collar"}
    if fields - colors - {"name"} or (fields & colors and specifies_color(clean)):
        return True
    # Check the sentence once, even when the same attribute occurs often.
    if "name" not in fields:
        return False
    if _IDENTITY.search(clean):
        return True
    if re.search(r"\b(?:project|book|file|proje\w*|kitab\w*)\b", clean):
        return False
    return any(role(w) or w in {"user's", "adim", "ismim"} for w in clean.split())


def generated_context(text: str) -> str:
    """Keep useful prose but never recycle generated personal assertions as evidence."""
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return "\n".join(p for p in parts if not mentions_personal_attribute(p) and not TL.search(fold(p)))


def grounded_fact(db: LynxDatabase, row: dict) -> bool:
    """Revalidate a model-authored personal row, including pre-repair extractions."""
    mid = row["source_message_id"]
    if mid is None or row["created_at"] != row["updated_at"]:
        return True
    text = row["fact"]
    if not (row["memory_key"] in NAME_KEYS or mentions_personal_attribute(text) or TL.search(fold(text))):
        return True
    source = db.connection.execute(
        "SELECT substr(content,1,8193), conversation_id FROM messages WHERE id=? AND role='user'",
        (mid,),
    ).fetchone()
    if not source or source[1] != row["source_conversation_id"]:
        return False
    proposed = declarations(text, complete=True)
    return bool(proposed) and set(proposed).issubset(source_claims(db, source[0], source[1], mid))


def _subject(clause: str) -> str:
    tokens = re.findall(r"[\w'’-]+", clause)
    for index, token in enumerate(tokens):
        word = words(token)
        if relation := role(word):
            if word in RELATIONS or word.endswith("'s"):
                if not index or words(tokens[index-1]) not in {"my", "other", "second", "another"}:
                    continue
            if index and words(tokens[index-1]) in {"other", "second", "another", "diger", "ikinci"}:
                return "other " + relation
            if index + 1 < len(tokens) and _POSSESSIVE.search(tokens[index+1]):
                return named(tokens[index+1])
            return relation
    for index, token in enumerate(tokens):
        word = words(token)
        if _POSSESSIVE.search(token) and word not in {"what's", "who's", "how's", "it's"}:
            return named(token)
        if (index + 1 < len(tokens) and len(word) > 3 and word.endswith(("in", "un"))
                and word not in PRONOUNS
                and _ATTRIBUTE.match(words(tokens[index + 1]))):
            return named(token)
        if (index and words(tokens[index - 1]) in {"of", "does", "is", "has", "remember"}
                and token[0].isupper() and word not in PRONOUNS):
            return named(token)
        if word in PRONOUNS:
            return "pronoun"
        if (not index and len(tokens) > 1 and token[0].isupper()
                and words(tokens[1]) in {"has", "weighs"}):
            return named(token)
    return ""


def question(text: str) -> Question | None:
    if len(text) > 2048:
        return None
    text = unicodedata.normalize("NFC", text)
    normalized = words(text)
    if (not _ATTRIBUTE.search(normalized) or _INDIRECT.search(normalized)
            or ("?" not in text and not _ASK.search(normalized) and not requests_confirmation(text))):
        return None
    if (all(m.lastgroup in {"coat", "collar", "eyes"} for m in _ATTRIBUTE.finditer(normalized))
            and not specifies_color(normalized)
            and not (len(normalized.split()) <= 6 and
                     re.search(r"\b(?:eyes|gozleri|coat|fur|collar|tuyleri|tasmasi)$", normalized))):
        return None
    fields = []
    supplied = []
    pending = []
    previous = ""
    for sentence in re.split(r"(?<=[?.!;])\s+|\n+", text):
        if "?" not in sentence and not _ASK.search(words(sentence)) and not requests_confirmation(sentence):
            stated = declarations(sentence, previous)
            supplied.extend(stated)
            refs = {c.subject for c in stated if c.subject != "budget"}
            previous = next(iter(refs)) if len(refs) == 1 else ""
            continue
        pending.clear()
        for clause in re.split(r"\s+(?:and|ve|ile)\s+", sentence, flags=re.I):
            clean = words(clause)
            subject = _subject(clause)
            if not subject and _IDENTITY.search(clean):
                subject = "identity"
            if not subject or subject == "pronoun":
                subject = previous or subject
            if subject:
                previous = subject
                pending.append(subject)
                for match in _ATTRIBUTE.finditer(clean):
                    fields.extend((ref, match.lastgroup) for ref in pending or [subject])
                    pending.clear()
    if not fields:
        return None
    return Question(tuple(dict.fromkeys(fields)), bool(_TURKISH.search(normalized)), tuple(supplied))


def _advance(text: str, prior: str) -> tuple[list[Claim], str]:
    """Only a single, adjacent subject can anchor a follow-up pronoun."""
    claims = declarations(text, prior)
    if claims:
        names = {"@" + fold(c.value): c.subject for c in claims if c.attribute == "name"}
        refs = {names.get(fold(c.subject), c.subject) for c in claims if c.subject != "budget"}
    elif previous := question(text):
        refs = {prior if s == "pronoun" else s for s, _ in previous.fields}
    else:
        refs = set()
    return claims, next(iter(refs)) if len(refs) == 1 else ""


def source_claims(db: LynxDatabase, text: str, chat: int, before: int) -> list[Claim]:
    """Replay only this conversation, using user rows before the supplied ID."""
    earlier = db.connection.execute(
        """SELECT CASE WHEN recall_allowed AND length(content)<=8192 THEN content ELSE '' END
           FROM messages WHERE role='user' AND conversation_id=? AND id<? ORDER BY id DESC LIMIT 8""",
        (chat, before),
    ).fetchall()
    prior = ""
    for row in reversed(earlier):
        check_cancelled()
        _, prior = _advance(row[0], prior)
    return declarations(text, prior)


def _saved(db: LynxDatabase, keys: set[str], before: int | None) -> list[Support]:
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    facts = db.connection.execute(
        f"""SELECT f.id, f.fact, f.created_at, f.updated_at, f.source_message_id,
                      f.source_conversation_id, m.created_at AS stated, substr(m.content,1,8193) AS content
               FROM facts f LEFT JOIN messages m ON m.id=f.source_message_id AND m.role='user'
               WHERE f.is_active AND f.confidence>=? AND f.superseded_by IS NULL
                 AND (f.source_message_id IS NULL OR ? IS NULL OR f.source_message_id<?)
                 AND f.memory_key IN ({marks}) AND length(f.fact)<=600
               ORDER BY f.updated_at DESC, f.id DESC LIMIT 256""",
        (MIN_CONFIDENCE, before, before, *keys),
    )
    result = []
    for row in facts:
        check_cancelled()
        mid = row["source_message_id"]
        reviewed = mid is None or row["updated_at"] != row["created_at"]
        for claim in declarations(row["fact"]):
            # Existing model extractions are proposals, including rows from
            # older installations. Explicit edits are user evidence.
            position = 0
            if not reviewed:
                text = row["content"] or ""
                stated = declarations(text)
                if claim not in stated:
                    stated = source_claims(db, text, row["source_conversation_id"], mid)
                if claim not in stated:
                    continue
                position = stated.index(claim)
            result.append(Support(claim, row["source_conversation_id"], mid, row["id"],
                                  row["updated_at"] if reviewed else row["stated"], position))
    return result


def _support(
    db: LynxDatabase, asked: Question, conversation_id: int, before: int | None, cross_chat: bool,
) -> tuple[dict[str, Support], str]:
    """Overlay pending declarations in source order. Never use assistant text or summaries."""
    latest: dict[str, Support] = {}

    def add(item: Support) -> None:
        key = item.claim.key
        if key not in latest or latest[key].order < item.order:
            latest[key] = item

    history = db.connection.execute(
        """SELECT id, conversation_id,
                  CASE WHEN recall_allowed AND length(content)<=8192 THEN content ELSE '' END AS content,
                  created_at FROM messages
           WHERE role='user' AND (? OR conversation_id=?)
             AND (? IS NULL OR id<?)
           ORDER BY id DESC LIMIT 200""",
        (cross_chat, conversation_id, before, before),
    ).fetchall()
    # Scope reuse to this bounded result set. A pronoun is part of its
    # context, so its anchor belongs in the key alongside the user text.
    parse = cache(_advance)
    prior: dict[int, str] = {}
    for row in reversed(history):
        check_cancelled()
        cid = row["conversation_id"]
        claims, prior[cid] = parse(row["content"], prior.get(cid, ""))
        for position, claim in enumerate(claims):
            add(Support(claim, cid, row["id"], None, row["created_at"], position))
    focus = prior.get(conversation_id, "")
    if asked.supplied:
        # Only separate, positive clauses may contribute to the current
        # question. A candidate in the question itself is never evidence.
        row = db.connection.execute(
            "SELECT created_at FROM messages WHERE id=? AND conversation_id=? AND role='user' AND recall_allowed",
            (before, conversation_id),
        ).fetchone()
        if row:
            for position, claim in enumerate(asked.supplied):
                add(Support(claim, conversation_id, before, None, row[0], position))
    if cross_chat:
        if any(subject != "budget" for subject, _ in asked.fields):
            for item in _saved(db, NAME_KEYS, before):
                add(item)
        names = _names(latest)
        keys = set()
        for subject, attribute in asked.fields:
            subject = _known_name(fold(focus if subject == "pronoun" else subject), names)
            for ref in (subject, alias(subject, names)):
                if ref:
                    keys.add(f"{ref}.{attribute}")
                    if ref.startswith("@") and ref in names.values():
                        keys.add(f"{_genitive(ref, False)}.{attribute}")
            if subject in RELATIONS:
                keys.add(f"other {subject}.{attribute}")
        for item in _saved(db, keys - NAME_KEYS, before):
            add(item)
    names = _names(latest)
    for item in tuple(latest.values()):
        normal = _known_name(item.claim.subject, names)
        if normal != item.claim.subject:
            original = item.claim
            add(Support(Claim(normal, original.attribute, original.value), item.conversation_id,
                        item.message_id, item.fact_id, item.stamp, item.position))
    return latest, focus


def _known_name(subject: str, names: dict[str, str]) -> str:
    """Accept a missing apostrophe only for a known name and its own suffix."""
    if subject.startswith("@") and fold(subject) not in names.values():
        candidates = {name for name in names.values() if name and fold(subject) == fold(_genitive(name, False))}
        if len(candidates) == 1:
            return subject[:len(next(iter(candidates)))]
    return subject


def monthly_ledger(db: LynxDatabase, conversation_id: int, before: int, top_k: int) -> dict[str, str]:
    """Truncating a list of costs silently overstates the spending limit."""
    asked = Question(tuple(("budget", key) for key in CHARGES), False)
    claims, _ = _support(db, asked, conversation_id, before, top_k > 0)
    entries = [e for e in claims.values() if e.claim.subject == "budget"]
    sources = {(e.message_id, e.fact_id if not e.message_id else None)
               for e in entries if e.conversation_id != conversation_id}
    if len(sources) > top_k:
        return {}
    amounts = {e.claim.attribute: e.claim.value for e in entries}
    # Never inspect excluded text to recover a missing bill. An inactive
    # cost requires a replacement, including when it had its own message.
    if top_k and any(row[0] not in amounts for row in db.connection.execute(
        """SELECT DISTINCT substr(memory_key,8) FROM facts
           WHERE memory_key GLOB 'budget.*' AND NOT is_active"""
    )):
        return {}
    # A correction invalidates an entire message, while a forget excludes
    # all previous messages. Only accept a blocked source for an aggregate
    # if its changes can be accounted for by a replacement or explicit review.
    for mid in {e.message_id for e in entries if e.message_id}:
        if db.connection.execute(
            """SELECT 1 FROM messages m WHERE m.id=? AND NOT m.recall_allowed
               AND NOT EXISTS (
                   SELECT 1 FROM facts f WHERE f.source_message_id=m.id
                   AND f.memory_key GLOB 'budget.*'
                   AND (f.superseded_by IS NOT NULL OR (f.is_active AND f.updated_at!=f.created_at))
               )""", (mid,)
        ).fetchone():
            return {}
    return amounts


NAME_KEYS = {prefix + key + ".name" for prefix in ("", "other ") for key in RELATIONS} | {"identity.name"}


def _names(claims: dict[str, Support]) -> dict[str, str]:
    names = {item.claim.subject: "@" + fold(item.claim.value) for key, item in claims.items()
             if key in NAME_KEYS}
    for item in claims.values():
        if item.claim.subject.startswith("other "):
            names.setdefault(item.claim.subject, "")
    return names


def _linked_names(db: LynxDatabase) -> dict[str, str]:
    links: dict[str, Support] = {}
    for item in _saved(db, NAME_KEYS, None):
        links.setdefault(item.claim.key, item)
    # An extraction or a Memory Manager action may overtake the job
    # establishing the link. Use pending names in the same source order.
    for row in db.connection.execute(
        """SELECT id, conversation_id, created_at, content FROM messages
           WHERE (needs_facts OR needs_title) AND needs_facts AND recall_allowed
             AND role='user' AND length(content)<=8192 ORDER BY id DESC LIMIT 32"""
    ):
        for claim in declarations(row["content"]):
            if claim.key in NAME_KEYS:
                pending = Support(claim, row["conversation_id"], row["id"], None, row["created_at"])
                if claim.key not in links or pending.order > links[claim.key].order:
                    links[claim.key] = pending
    return _names(links)


def related_keys(db: LynxDatabase, key: str | None) -> tuple[str | None, ...]:
    if not key or key.rpartition(".")[2] not in ATTRIBUTES or key.startswith("identity."):
        return (key,)
    subject, _, attribute = key.rpartition(".")
    names = _linked_names(db)
    subject = _known_name(subject, names)
    other = alias(subject, names)
    keys = {key, f"{subject}.{attribute}"}
    if other:
        keys.add(f"{other}.{attribute}")
        proper = subject if subject.startswith("@") else other
        suffixed = fold(_genitive(proper, False))
        if suffixed not in names.values():
            keys.add(f"{suffixed}.{attribute}")
    return tuple(sorted(keys))


def _genitive(subject: str, proper: bool) -> str:
    vowels = "aıoueiöü"
    last = next((ch for ch in reversed(subject.lower()) if ch in vowels), "e")
    vowel = "ııuuiiüü"[vowels.index(last)]
    buffer = "n" if subject[-1].lower() in vowels else ""
    return subject + ("'" if proper else "") + buffer + vowel + "n"


def _sentence(subject: str, attribute: str, value: str, tr: bool) -> str:
    if tr:
        if subject == "identity":
            owner = ""
        elif subject.startswith("@"):
            owner = subject[1:]
        else:
            base = subject.removeprefix("other ")
            owner = ("diğer " if base != subject else "") + RELATIONS[base][0]
        if owner:
            if not value or attribute != "age":
                owner = _genitive(owner, subject.startswith("@"))
            owner += " "
        label = {
            "eyes": "göz rengin" if not owner else "göz rengi", "coat": "tüy rengi", "collar": "tasma rengi",
            "name": "adın" if not owner else "adı", "age": "yaşın" if not owner else "yaşı",
            "favorite_color": "en sevdiğin renk" if not owner else "en sevdiği renk",
            "weight": "ağırlığı", "breed": "cinsi", "birthday": "doğum günü",
            "favorite_toy": "en sevdiği oyuncak", "favorite_food": "en sevdiği yemek",
        }[attribute]
        if not value:
            obj = {"eyes": "göz rengini", "coat": "tüy rengini", "collar": "tasma rengini",
                   "name": "adını", "age": "yaşını", "favorite_color": "en sevdiğin rengi",
                   "weight": "ağırlığını", "breed": "cinsini", "birthday": "doğum gününü",
                   "favorite_toy": "en sevdiği oyuncağı", "favorite_food": "en sevdiği yemeği"}
            sentence = owner + obj[attribute] + " bilmiyorum."
        elif attribute == "age" and owner:
            sentence = f"{owner}{value} yaşında."
        else:
            if attribute == "weight":
                value = value.replace(".", ",")
            elif attribute == "birthday":
                value = birthday(value, tr)
            elif attribute in {"eyes", "coat", "collar", "favorite_color"}:
                value = COLORS[value]
            sentence = f"{owner}{label} {value}."
        return sentence[0].upper() + sentence[1:]
    owner = subject[1:] if subject.startswith("@") else "your " + subject
    possessive = "your" if subject == "identity" else owner + "'s"
    label = {"eyes": "eye color", "coat": "coat color", "collar": "collar color",
             "name": "name", "age": "age", "favorite_color": "favorite color",
             "breed": "breed", "weight": "weight", "birthday": "birthday", "favorite_toy": "favorite toy",
             "favorite_food": "favorite food"}[attribute]
    if not value:
        return f"I don't know {possessive} {label}."
    sentence = f"{possessive} {label} is {value}."
    return sentence[0].upper() + sentence[1:]


def tentative_statement(text: str) -> str:
    """A standalone speculation is neither a confirmed value nor a recall request."""
    if len(text) > 600 or re.search(r"[?;]|\n|[.!]\s+\S", text):
        return ""
    clean = words(text)
    if not re.search(
        r"\b(?:maybe|perhaps|possibly|probably|might|i think|i guess|if|belki|sanki|galiba|"
        r"sanirim|herhalde|muhtemelen|olabilir|olsa\w*|keske|eger)\b", clean,
    ):
        return ""
    if (_ASK.search(clean) or not _ATTRIBUTE.search(clean) or not specifies_color(clean)
            or not (_subject(text) or _IDENTITY.search(clean))
            or re.search(r"\b(?:write|tell|imagine|describe|would you|draw|yaz|anlat|ciz)\b", clean)):
        return ""
    return ("Bunu kesin bir bilgi olarak kabul etmeyeceğim." if _TURKISH.search(clean)
            else "I won't treat that as a confirmed fact.")


def current_declarations(claims: list[Claim], db: LynxDatabase | None) -> list[Claim]:
    """Collapse same-message corrections before displaying or saving the first assertion."""
    by_name = {c.attribute for c in claims if c.subject.startswith("@")}
    if not any(c.attribute in by_name and c.subject in RELATIONS for c in claims):
        return claims
    names = _linked_names(db) if db else {}
    names.update({c.subject: "@" + fold(c.value) for c in claims if c.key in NAME_KEYS})
    seen = set()
    current = []
    for claim in reversed(claims):
        subject = _known_name(fold(claim.subject), names)
        if (subject, claim.attribute) not in seen:
            current.append(claim)
            seen.add((subject, claim.attribute))
            if other := alias(subject, names):
                seen.add((other, claim.attribute))
    return current[::-1]


def confirmation(text: str, db: LynxDatabase | None = None) -> str:
    """Confirm only complete declarations. Leave mixed requests to the regular turn."""
    claims = declarations(text, complete=True)
    if not claims or any(c.subject == "budget" for c in claims):
        return ""
    turkish = bool(_TURKISH.search(words(text)))
    return " ".join(_sentence(c.subject, c.attribute, c.value, turkish)
                    for c in current_declarations(claims, db))


def answer_from_memory(db: LynxDatabase, asked: Question, conversation_id: int,
                       before: int | None, top_k: int) -> Recall:
    claims, focus = _support(db, asked, conversation_id, before, top_k > 0)
    names = _names(claims)
    sources: list[Support] = []
    sentences = []
    clarify = False
    for subject, attribute in asked.fields:
        if subject == "pronoun":
            subject = focus
        subject = _known_name(subject, names)
        other = alias(fold(subject), names)
        if not subject or other is None:
            clarify = True
            continue
        link = claims.get((other if subject.startswith("@") else subject) + ".name")
        choices = (claims.get(f"{ref}.{attribute}") for ref in (fold(subject), other) if ref)
        best = max((v for v in choices if v), key=lambda e: e.order, default=None)
        needed = []
        if best:
            if fold(best.claim.subject) != fold(subject) and link:
                needed.append(link)
            needed.append(best)
        combined = list(dict.fromkeys(sources + needed))
        if len([s for s in combined if s.conversation_id != conversation_id]) > top_k:
            best = None
        else:
            sources = combined
        sentences.append(_sentence(subject, attribute, best.claim.value if best else "", asked.turkish))
    if clarify:
        sentences.append("Hangisinden bahsediyorsun?" if asked.turkish else "Which one do you mean?")
    return Recall(" ".join(sentences), tuple(sources), clarify)
