"""Transactional fact lifecycle and a compact inverted index for local recall."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from lynx_core.personal_claims import ATTRIBUTES, COLORS, declarations
from lynx_core.personal_memory import related_keys, source_claims
from lynx_core.memory_text import (
    MIN_CONFIDENCE,
    claim_cues,
    fact_key,
    fold,
    index_terms,
    same_claim,
    tokenize,
)


def _now() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _clean(text: str) -> str:
    return " ".join(text.split())


class MemoryStore:
    connection: sqlite3.Connection

    def _migrate_memory(self) -> None:
        """Backfill once, including older databases with a minimal facts table."""
        columns = {r["name"] for r in self.connection.execute("PRAGMA table_info(facts)")}
        for name, definition in {
            "category": "TEXT",
            "source_conversation_id": "INTEGER REFERENCES conversations(id) ON DELETE SET NULL",
            "source_message_id": "INTEGER REFERENCES messages(id) ON DELETE SET NULL",
            "created_at": "TEXT",
            "updated_at": "TEXT",
            "confidence": "REAL DEFAULT 1.0",
            "is_active": "INTEGER DEFAULT 1",
            "memory_key": "TEXT",
            "superseded_by": "INTEGER REFERENCES facts(id) ON DELETE SET NULL",
        }.items():
            if name not in columns:
                self.connection.execute(f"ALTER TABLE facts ADD COLUMN {name} {definition}")
        for table in ("messages", "conversation_summaries"):
            if "recall_allowed" not in {
                row["name"] for row in self.connection.execute(f"PRAGMA table_info({table})")
            }:
                self.connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN recall_allowed INTEGER NOT NULL DEFAULT 1"
                )
        self.connection.execute("""
            CREATE TABLE IF NOT EXISTS fact_terms (
                term TEXT NOT NULL,
                fact_id INTEGER NOT NULL REFERENCES facts(id) ON DELETE CASCADE,
                PRIMARY KEY(term, fact_id)
            ) WITHOUT ROWID
        """)
        self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_terms_fact ON fact_terms(fact_id)"
        )
        self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_fact_key ON facts(memory_key)"
        )
        self.connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_fact_text ON facts(fact COLLATE NOCASE)
        """)
        # Run once per schema upgrade so additions to the bilingual vocabulary
        # also work on existing databases. No original fact fields are rewritten.
        for row in self.connection.execute("SELECT id, fact, category FROM facts"):
            self._index_fact(row["id"], row["fact"], row["category"])

    def _index_fact(self, fact_id: int, text: str, category: str | None) -> None:
        self.connection.execute("DELETE FROM fact_terms WHERE fact_id=?", (fact_id,))
        self.connection.executemany(
            "INSERT INTO fact_terms(term, fact_id) VALUES (?, ?)",
            ((term, fact_id) for term in index_terms(text, category)),
        )
        self.connection.execute(
            "UPDATE facts SET memory_key=? WHERE id=?", (fact_key(text), fact_id)
        )

    def _exclude_old_claim(
        self, row: sqlite3.Row, *, before_message: int | None = None
    ) -> None:
        """Keep stale claims out of history and summaries without editing transcripts."""
        source = row["source_message_id"]
        terms = set(tokenize(row["fact"]))
        key = row["memory_key"]
        # A short reply may contain only the old name or value.
        values = (
            terms - set(key.split(".")) - {"name", "favorite", "color", "live"}
            if key
            else set()
        )
        cues = claim_cues(key, values) if key else set()
        keys = related_keys(self, key)

        typed = key and (key.startswith("budget.") or key.rpartition(".")[2] in ATTRIBUTES)
        previous = set()
        if typed:
            for item in declarations(row["fact"]):
                previous.update((fold(item.value), fold(COLORS.get(item.value, ""))))
            previous.discard("")

        def matches(item: sqlite3.Row) -> bool:
            text = item["text"]
            if typed:
                if item["generated"]:
                    return bool(previous.intersection(tokenize(text)))
                # Resolve an elided subject just as extraction does. Otherwise
                # a delayed "His eyes are ..." can resurrect a disabled value.
                possible = declarations(text, prior="pronoun")
                if any(c.subject == "pronoun" for c in possible):
                    possible = source_claims(self, text, item["conversation_id"], item["id"])
                return any(c.key in keys for c in possible)
            if cues:
                normalized = fold(text)
                if not any(cue in normalized for cue in cues):
                    return False
            words = set(tokenize(text))
            if (terms and terms <= words) or values & words:
                return True
            return bool(key and fact_key(text, words=words) == key)

        for table, column in (("messages", "content"), ("conversation_summaries", "summary")):
            stale = []
            generated = "role='assistant'" if table == "messages" else "1"
            for item in self.connection.execute(
                f"SELECT id, conversation_id, {column} AS text, {generated} AS generated "
                f"FROM {table} WHERE recall_allowed"
            ):
                if table == "messages" and before_message and item["id"] >= before_message:
                    continue
                is_source = (
                    item["id"] == source
                    if table == "messages"
                    else item["conversation_id"] == row["source_conversation_id"]
                )
                if is_source or matches(item):
                    stale.append((item["id"],))
            self.connection.executemany(
                f"UPDATE {table} SET recall_allowed=0 WHERE id=?", stale
            )

    def _select_winner(self, fact_id: int, *, new: bool = False) -> None:
        """One active value per recognized slot. Keep competing rows for review."""
        row = self.connection.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()
        if not row["memory_key"]:
            return
        keys = related_keys(self, row["memory_key"])
        others = self.connection.execute(
            f"SELECT * FROM facts WHERE memory_key IN ({','.join('?' for _ in keys)}) AND id!=? AND is_active=1",
            (*keys, fact_id),
        ).fetchall()
        for older in others:
            self._exclude_old_claim(
                older, before_message=row["source_message_id"] if new else None
            )
            self.connection.execute(
                "UPDATE facts SET is_active=0, superseded_by=?, updated_at=? WHERE id=?",
                (fact_id, _now(), older["id"]),
            )

    def save_fact(
        self,
        fact: str,
        category: str | None = None,
        source_conversation_id: int | None = None,
        source_message_id: int | None = None,
        confidence: float = 1.0,
    ) -> int | None:
        text = _clean(fact)
        if not text:
            return None
        confidence = min(1.0, max(0.0, float(confidence)))
        active = confidence >= MIN_CONFIDENCE
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            if source_message_id is not None:
                source = self.connection.execute(
                    """SELECT conversation_id, recall_allowed, created_at FROM messages
                       WHERE id=? AND role='user'""",
                    (source_message_id,),
                ).fetchone()
                if not source or not source["recall_allowed"]:
                    return None
                if source_conversation_id not in (None, source["conversation_id"]):
                    raise ValueError("Mismatched fact provenance")
                source_conversation_id = source["conversation_id"]
                keys = related_keys(self, fact_key(text))
                if self.connection.execute(
                    f"""SELECT 1 FROM facts WHERE is_active AND memory_key IN ({','.join('?' for _ in keys)}) AND (
                        source_message_id>? OR ((source_message_id IS NULL OR updated_at!=created_at) AND updated_at>?)
                    )""",
                    (*keys, source_message_id, source["created_at"]),
                ).fetchone():
                    return None
            if self.connection.execute(
                "SELECT 1 FROM facts WHERE is_active=1 AND fact=? COLLATE NOCASE", (text,)
            ).fetchone():
                return None
            stamp = _now()
            cursor = self.connection.execute(
                """INSERT INTO facts(category, fact, source_conversation_id,
                       source_message_id, created_at, updated_at, confidence, is_active)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    category,
                    text,
                    source_conversation_id,
                    source_message_id,
                    stamp,
                    stamp,
                    confidence,
                    int(active),
                ),
            )
            fact_id = int(cursor.lastrowid)
            self._index_fact(fact_id, text, category)
            if active:
                self._select_winner(fact_id, new=True)
            elif source_message_id is not None:
                # A source awaiting review must not skip that review by
                # returning through raw history or a queued extraction.
                self.connection.execute(
                    "UPDATE messages SET recall_allowed=0, needs_facts=0, needs_title=0 WHERE id=?",
                    (source_message_id,),
                )
            return fact_id

    def edit_fact(self, fact_id: int, fact: str, category: str | None = None) -> bool:
        text = _clean(fact)
        if not text:
            raise ValueError("Memory text cannot be empty")
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            row = self.connection.execute(
                "SELECT * FROM facts WHERE id=?", (fact_id,)
            ).fetchone()
            if row is None:
                return False
            if row["fact"] != text:
                self._exclude_old_claim(row)
            category = row["category"] if category is None else category
            self.connection.execute(
                "UPDATE facts SET fact=?, category=?, updated_at=?, superseded_by=NULL WHERE id=?",
                (text, category, _now(), fact_id),
            )
            self._index_fact(fact_id, text, category)
            if row["is_active"]:
                self._select_winner(fact_id)
            return True

    def set_fact_active(self, fact_id: int, active: bool) -> bool:
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            row = self.connection.execute(
                "SELECT * FROM facts WHERE id=?", (fact_id,)
            ).fetchone()
            if row is None:
                return False
            if not active:
                self._exclude_old_claim(row)
            self.connection.execute(
                """UPDATE facts SET is_active=?, updated_at=?, superseded_by=NULL,
                       confidence=CASE WHEN ? AND coalesce(confidence,0)<? THEN 1.0
                       ELSE confidence END WHERE id=?""",
                (int(active), _now(), int(active), MIN_CONFIDENCE, fact_id),
            )
            if active:
                self._select_winner(fact_id)
            return True

    def forget_fact(self, fact_id: int) -> bool:
        """Delete the fact and prevent paraphrases in any past chat from resurfacing."""
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            row = self.connection.execute(
                "SELECT fact FROM facts WHERE id=?", (fact_id,)
            ).fetchone()
            if not row:
                return False
            self.connection.execute("DELETE FROM facts WHERE id=?", (fact_id,))
            # Legacy databases or edits can contain duplicates. Keep those rows
            # available for review, but remove them from automatic retrieval.
            text = row["fact"]
            for candidate in self.fact_candidates(set(tokenize(text)[:64])):
                if same_claim(text, candidate["fact"]):
                    self.connection.execute(
                        "UPDATE facts SET is_active=0, updated_at=? WHERE id=?",
                        (_now(), candidate["id"]),
                    )
            # No retained copy, fingerprint or list of forgotten private terms.
            # New messages and summaries remain eligible. Chat/search are unaffected.
            self.connection.execute(
                "UPDATE messages SET recall_allowed=0, needs_facts=0, needs_title=0 WHERE recall_allowed"
            )
            self.connection.execute(
                "UPDATE conversation_summaries SET recall_allowed=0 WHERE recall_allowed"
            )
            return True

    def list_facts(
        self,
        query: str = "",
        category: str = "",
        *,
        conflicts_only: bool = False,
    ) -> list[dict]:
        rows = self.connection.execute(
            """
            SELECT f.*, c.title AS source_title,
                   f.memory_key IS NOT NULL AND EXISTS (
                       SELECT 1 FROM facts g WHERE g.memory_key=f.memory_key AND g.id!=f.id
                   ) AS conflict
            FROM facts f LEFT JOIN conversations c ON c.id=f.source_conversation_id
            WHERE (?='' OR f.category=?)
            ORDER BY f.updated_at DESC, f.id DESC
        """,
            (category, category),
        )
        needle = fold(query.strip())
        return [
            dict(row)
            for row in rows
            if (not conflicts_only or row["conflict"])
            and (not needle or needle in fold(row["fact"]))
        ]

    def list_active_facts(self, limit: int = 200) -> list[dict]:
        rows = self.connection.execute(
            "SELECT * FROM facts WHERE is_active=1 ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [dict(row) for row in rows]

    def fact_candidates(self, terms: set[str]) -> list[dict]:
        if not terms:
            return []
        marks = ",".join("?" for _ in terms)
        return [
            dict(row)
            for row in self.connection.execute(
                f"""SELECT * FROM facts WHERE is_active=1 AND id IN (
                    SELECT fact_id FROM fact_terms WHERE term IN ({marks})
                )""",
                tuple(terms),
            )
        ]
