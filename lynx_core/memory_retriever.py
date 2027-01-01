"""Ranked, provenance-preserving recall. All returned text is untrusted data."""

from __future__ import annotations

import itertools
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache, lru_cache
from typing import Protocol

from lynx_core.database import LynxDatabase
from lynx_core.memory_text import (
    CATEGORIES,
    ENTITIES,
    MIN_CONFIDENCE,
    asserted_claims,
    fact_key,
    fold,
    lookup_terms,
    tokenize,
)
from lynx_core.personal_memory import (
    answer_from_memory, generated_context, grounded_fact, mentions_personal_attribute, question, related_keys,
)


@dataclass(frozen=True)
class MemoryHit:
    kind: str
    id: int
    text: str
    score: float
    conversation_id: int | None
    message_id: int | None
    category: str | None = None

    def format(self) -> str:
        source = [f"{self.kind} {self.id}"]
        if self.conversation_id is not None:
            source.append(f"chat {self.conversation_id}")
        if self.message_id is not None and self.kind != "message":
            source.append(f"message {self.message_id}")
        return f"[{', '.join(source)}] {self.text}"


class SemanticBackend(Protocol):
    def scores(self, db: LynxDatabase, query: str) -> dict[int, float]:
        """Return positive, high-confidence similarities by active fact ID."""
        ...


class LexicalBackend:
    def __init__(self, query: str):
        self.tokens = tokenize(query)[:64]
        self.words = set(self.tokens)
        self.terms = lookup_terms(self.words)
        self.entities = self.terms & ENTITIES
        self.attributes = self.words & {"name", "age", "birthday", "color", "live"}
        self.categories = {CATEGORIES[t] for t in self.words if t in CATEGORIES}
        self.personal_attribute = bool(
            self.attributes
            and not self.entities
            and re.search(r"\b(my|i|benim|adim|ismim|yasim|rengim)\b", fold(query))
        )
        if self.words == {"name"} and re.search(
            r"\b(your name|senin|adin|ismin)\b", fold(query)
        ):
            self.words.clear()

    def compatible(self, words: set[str], category: str | None = None) -> bool:
        # A match on "name" alone must never bridge unrelated people or pets.
        if (
            self.entities
            and not (self.entities & words)
            and not (self.words == {"family"} and category == "family")
        ):
            return False
        if self.personal_attribute and words & ENTITIES:
            return False
        if "identity" in self.words and "identity" not in words and words & ENTITIES:
            return False
        return not self.attributes or bool(self.attributes & words)

    def score(self, text: str, category: str | None = None) -> float:
        tokens = tokenize(text)
        words = set(tokens)
        if not self.words or not self.compatible(words, category):
            return 0
        common = words & self.terms
        category_match = category in self.categories
        anchors = self.words - self.attributes - {"favorite", "like", "preference"}
        if anchors and not (
            (common - self.attributes - {"like", "favorite"}) or category_match
        ):
            return 0
        if not common and not category_match:
            return 0
        if not anchors and "name" in common and "identity" not in words:
            return 0
        if self.entities and not self.attributes:
            # "cat food" should not pull in a fact about a cat's name alone.
            other = self.words - ENTITIES - {"family", "like", "favorite"}
            if other and not (other & words):
                return 0
        bigrams = set(itertools.pairwise(tokens))
        phrase = sum(pair in bigrams for pair in itertools.pairwise(self.tokens))
        return (
            2 * len(common)
            + 3 * len(common & self.entities)
            + 1.5 * phrase
            + 2 * category_match
            + len(common) / len(self.words)
        )


def relevance_score(query: str, text: str) -> float:
    return LexicalBackend(query).score(text)


def _unique(ranked: list[tuple[MemoryHit, str | None, str]], k: int) -> list[MemoryHit]:
    result: list[MemoryHit] = []
    keys: set[str] = set()
    seen: list[set[str]] = []
    for hit, key, _stamp in sorted(
        ranked, key=lambda item: (item[0].score, item[2], item[0].id), reverse=True
    ):
        if key and key in keys:
            continue
        words = set(tokenize(hit.text))
        if any(
            words == previous or len(words & previous) >= 0.85 * len(words | previous)
            for previous in seen
        ):
            continue
        result.append(hit)
        if key:
            keys.add(key)
        seen.append(words)
        if len(result) >= k:
            break
    return result


def _pending_claims(
    db: LynxDatabase, current_message_id: int | None,
    equivalents: Callable[[str], tuple[str | None, ...]],
) -> dict[str, tuple[int, int, str, str]]:
    """Surface clear corrections during preemption without persisting guesses."""
    pending = {}
    handled = set()
    rows = db.connection.execute(
        """SELECT id, conversation_id, created_at, content FROM messages
           WHERE (needs_facts OR needs_title) AND needs_facts AND recall_allowed
           AND role='user' AND (? IS NULL OR id<?) ORDER BY id DESC LIMIT 32""",
        (current_message_id, current_message_id),
    )
    for row in rows:
        for key, value in reversed(asserted_claims(row["content"]).items()):
            if key in handled:
                continue
            keys = equivalents(key)
            handled.update(keys)
            if db.connection.execute(
                f"""SELECT 1 FROM facts WHERE memory_key IN ({','.join('?' for _ in keys)}) AND is_active AND (
                       source_message_id>? OR (source_message_id=? AND memory_key=?) OR
                       ((source_message_id IS NULL OR updated_at!=created_at) AND updated_at>?)
                   )""",
                (*keys, row["id"], row["id"], key, row["created_at"]),
            ).fetchone():
                continue
            pending[key] = (row["id"], row["conversation_id"], row["created_at"], value)
    return pending


def ranked_memories(
    db: LynxDatabase,
    user_message: str,
    *,
    top_k: int = 4,
    current_message_id: int | None = None,
    summary_limit: int = 30,
    message_limit: int = 200,
    fact_limit: int = 200,
    semantic: SemanticBackend | None = None,
    exclude_message_ids: set[int] | None = None,
) -> list[MemoryHit]:
    """Prefer durable evidence. Fall back only to relevant, recallable history."""
    if top_k <= 0:
        return []
    query = LexicalBackend(user_message)
    if not query.words:
        return []
    ranked: list[tuple[MemoryHit, str | None, str]] = []
    excluded = set(exclude_message_ids or ())
    if current_message_id is not None:
        excluded.add(current_message_id)
    # A lexical or vector match on "color" is not evidence for eye
    # color. Use the same source checks as the foreground answer.
    asked = question(user_message)
    if asked and any(attr != "name" for _, attr in asked.fields):
        current = db.connection.execute(
            "SELECT conversation_id FROM messages WHERE id=?", (current_message_id,)
        ).fetchone()
        result = answer_from_memory(
            db, asked, current[0] if current else -1, current_message_id, top_k
        )
        hits = []
        for source in result.sources:
            if source.message_id in excluded:
                continue
            if source.fact_id and fact_limit > 0:
                kind, key = "fact", source.fact_id
            elif source.message_id and message_limit > 0:
                kind, key = "message", source.message_id
            else:
                continue
            hits.append(MemoryHit(kind, key, source.claim.sentence(), 1.0, source.conversation_id,
                                  source.message_id))
        return hits[:top_k]

    @cache
    def equivalents(key: str) -> tuple[str | None, ...]:
        return related_keys(db, key)

    present = {alias for key in asserted_claims(user_message) for alias in equivalents(key)}
    pending = _pending_claims(db, current_message_id, equivalents) if message_limit > 0 else {}
    for key, (message_id, chat_id, stamp, text) in pending.items():
        if key in present or message_id in excluded:
            continue
        if score := query.score(text):
            hit = MemoryHit("message", message_id, text, score, chat_id, message_id)
            ranked.append((hit, key, stamp))
    overridden = present | {alias for key in pending for alias in equivalents(key)}

    @cache
    def latest_id(key: str) -> int | None:
        # Older releases could leave several active values. Prefer the latest
        # correction even when only a stale value contains the search phrase.
        row = db.connection.execute(
            """SELECT id FROM facts WHERE is_active=1 AND memory_key=? AND confidence>=?
               ORDER BY coalesce(updated_at, created_at, '') DESC, id DESC LIMIT 1""",
            (key, MIN_CONFIDENCE),
        ).fetchone()
        return row["id"] if row else None

    if fact_limit > 0:
        candidates = {row["id"]: row for row in db.fact_candidates(query.terms)}
        similarities = semantic.scores(db, user_message) if semantic else {}
        for fact_id in similarities.keys() - candidates.keys():
            row = db.connection.execute(
                "SELECT * FROM facts WHERE id=? AND is_active=1", (fact_id,)
            ).fetchone()
            if row:
                candidates[fact_id] = dict(row)
        for row in candidates.values():
            key = row["memory_key"]
            if key in overridden or (key and row["id"] != latest_id(key)):
                continue
            if (
                current_message_id is not None
                and row["source_message_id"] == current_message_id
            ):
                continue
            confidence = min(1.0, max(0.0, float(row["confidence"] or 0)))
            if confidence < MIN_CONFIDENCE:
                continue
            text = row["fact"]
            score = query.score(text, row["category"])
            similarity = similarities.get(row["id"], 0.0)
            if similarity and query.compatible(set(tokenize(text)), row["category"]):
                score += 4 * similarity
            if score <= 0 or not grounded_fact(db, row):
                continue
            hit = MemoryHit(
                "fact",
                row["id"],
                text,
                score * (0.5 + confidence / 2),
                row["source_conversation_id"],
                row["source_message_id"],
                row["category"],
            )
            ranked.append(
                (hit, row["memory_key"], row["updated_at"] or row["created_at"] or "")
            )
        if ranked:
            return _unique(ranked, min(top_k, fact_limit))

    # Only parse personal claims in sentences that could reach a prompt.
    score_part = lru_cache(maxsize=128)(query.score)
    for kind, rows in (
        ("summary", db.list_recent_summaries(limit=summary_limit, for_recall=True)),
        ("message", db.list_recent_messages(limit=message_limit, for_recall=True)),
    ):
        for row in rows:
            message_id = row.get("message_id")
            if message_id in excluded or row.get("role", "user") != "user":
                continue
            text = row.get("summary") or row.get("content") or ""
            if fold(text.strip()) == fold(user_message.strip()):
                continue
            # Retrieve a matching sentence, never an entire unrelated transcript.
            for part in re.split(r"(?<=[.!?])\s+|\n+", text):
                if not part.strip() or part.rstrip().endswith("?"):
                    continue
                if (score := score_part(part)) > 0:
                    if kind == "summary" and not asked and not generated_context(part):
                        continue
                    if kind == "message" and mentions_personal_attribute(part) and not asserted_claims(part):
                        continue
                    key = fact_key(part)
                    if key in overridden or (key and fact_limit > 0 and any(
                        latest_id(alias) for alias in equivalents(key) if alias
                    )):
                        continue
                    hit = MemoryHit(
                        kind,
                        row[kind + "_id"],
                        part.strip(),
                        score,
                        row["conversation_id"],
                        message_id,
                    )
                    ranked.append((hit, key, row["created_at"]))
    return _unique(ranked, top_k)


def retrieve_relevant_context(
    db: LynxDatabase,
    user_message: str,
    summary_limit: int = 50,
    fact_limit: int = 200,
    message_limit: int = 500,
    current_message_id: int | None = None,
    *,
    top_k: int = 4,
    semantic: SemanticBackend | None = None,
    exclude_message_ids: set[int] | None = None,
) -> str:
    hits = ranked_memories(
        db,
        user_message,
        top_k=top_k,
        current_message_id=current_message_id,
        summary_limit=summary_limit,
        fact_limit=fact_limit,
        message_limit=message_limit,
        semantic=semantic,
        exclude_message_ids=exclude_message_ids,
    )
    return "\n".join(hit.format() for hit in hits)
