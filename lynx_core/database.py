"""
database.py

SQLite database layer for Lynx.

This module stores:
- raw conversations
- raw messages
- conversation summaries
- external web source summaries
- durable extracted facts
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from lynx_core.conversation_search import Match, ensure_search_index, search
from lynx_core.memory_store import MemoryStore
from lynx_core.paths import DATA_DIR
from lynx_core.profile_storage import ProfileError, active_session, in_profile_storage

SCHEMA_VERSION = 4


def history_schema_version(connection: sqlite3.Connection) -> int:
    """Check compatibility before migrations, search-index creation or activation."""
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= SCHEMA_VERSION:
        raise ProfileError("Unsupported database version. Open it with a compatible Lynx version.")
    return version


def current_timestamp() -> str:
    """Return current local timestamp as ISO-like text."""
    return datetime.now().isoformat(timespec="seconds")


def current_activity_timestamp() -> str:
    """Return a precise timestamp for deterministic conversation activity sorting."""

    return datetime.now().isoformat(timespec="microseconds")


def generate_conversation_title(user_message: str, max_length: int = 50) -> str:
    """Generate a short local title from a conversation's first user message."""

    normalized = " ".join((user_message or "").split()).strip()
    if not normalized:
        return "New Conversation"
    if len(normalized) <= max_length:
        return normalized
    return normalized[: max_length - 3].rstrip() + "..."


class LynxDatabase(MemoryStore):
    def __init__(self, db_path: Path | None = None, *, use_fts: bool = True,
                 connection: sqlite3.Connection | None = None):
        session = active_session()
        if connection is not None:
            # A fresh encrypted migration destination, owned by the importer.
            self.db_path, self.connection = None, connection
        elif session is not None:
            if db_path is not None and db_path != session.path:
                raise ProfileError("Cannot open a second database in this profile.")
            self.db_path, self.connection = session.path, session.connect()
        else:
            # Explicit standalone paths serve the offline fixtures and benchmarks.
            if (db_path is None or db_path.resolve().is_relative_to(DATA_DIR / "profiles")
                    or in_profile_storage(db_path.resolve())):
                raise ProfileError("Unlock a profile before opening history.")
            self.db_path = db_path
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.connection = sqlite3.connect(self.db_path)
            self.connection.row_factory = sqlite3.Row

        try:
            self.connection.execute("PRAGMA temp_store=MEMORY")
            self._enable_foreign_keys()
            if history_schema_version(self.connection) < SCHEMA_VERSION:
                with self.connection:
                    self.connection.execute("BEGIN IMMEDIATE")
                    self._create_tables()
                    self.connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self.fts_enabled = ensure_search_index(self.connection, use_fts)
        except BaseException:
            # The importer owns its supplied destination. Release every handle
            # we acquired, including when initialization is interrupted.
            if connection is None:
                self.connection.close()
            raise

    def _enable_foreign_keys(self) -> None:
        self.connection.execute("PRAGMA foreign_keys = ON;")

    def _create_tables(self) -> None:
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                title_source TEXT NOT NULL DEFAULT 'automatic',
                started_at TEXT NOT NULL,
                updated_at TEXT,
                ended_at TEXT
            );
            """
        )

        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,

                FOREIGN KEY (conversation_id)
                    REFERENCES conversations (id)
                    ON DELETE CASCADE
            );
            """
        )

        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS conversation_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL,

                FOREIGN KEY (conversation_id)
                    REFERENCES conversations (id)
                    ON DELETE CASCADE
            );
            """
        )

        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS web_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER,
                source_type TEXT NOT NULL,
                title TEXT NOT NULL,
                url TEXT,
                query TEXT,
                summary TEXT NOT NULL,
                fetched_at TEXT NOT NULL,

                FOREIGN KEY (conversation_id)
                    REFERENCES conversations (id)
                    ON DELETE SET NULL
            );
            """
        )

        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT,
                fact TEXT NOT NULL,
                source_conversation_id INTEGER,
                source_message_id INTEGER,
                -- Earlier minimal facts upgraded to schema 4 can have no known date.
                -- save_fact still records both timestamps for all new facts.
                created_at TEXT,
                updated_at TEXT,
                confidence REAL DEFAULT 1.0,
                is_active INTEGER DEFAULT 1,

                FOREIGN KEY (source_conversation_id)
                    REFERENCES conversations (id)
                    ON DELETE SET NULL,

                FOREIGN KEY (source_message_id)
                    REFERENCES messages (id)
                    ON DELETE SET NULL
            );
            """
        )

        self._migrate_conversations_updated_at()
        self._migrate_conversations_title_source()
        self._migrate_memory()
        message_columns = {
            row["name"] for row in self.connection.execute("PRAGMA table_info(messages)")
        }
        for field in ("needs_facts", "needs_title"):
            if field not in message_columns:
                self.connection.execute(
                    f"ALTER TABLE messages ADD COLUMN {field} INTEGER NOT NULL DEFAULT 0"
                )
        self.connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_pending ON messages(id)
            WHERE needs_facts OR needs_title
        """)
        self.connection.execute("""
            CREATE TABLE IF NOT EXISTS fact_embeddings (
                fact_id INTEGER PRIMARY KEY REFERENCES facts(id) ON DELETE CASCADE,
                provider TEXT NOT NULL, vector BLOB NOT NULL
            )
        """)
        self.connection.execute("""
            CREATE TRIGGER IF NOT EXISTS invalidate_embedding
            AFTER UPDATE OF fact, category, is_active ON facts BEGIN
                DELETE FROM fact_embeddings WHERE fact_id=old.id;
            END
        """)

        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_messages_conversation_id
            ON messages (conversation_id);
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_messages_created_at
            ON messages (created_at);
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_conversation_summaries_conversation_id
            ON conversation_summaries (conversation_id);
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_conversations_updated_at
            ON conversations (updated_at);
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_web_sources_conversation_id
            ON web_sources (conversation_id);
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_web_sources_source_type
            ON web_sources (source_type);
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_facts_is_active
            ON facts (is_active);
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_facts_created_at
            ON facts (created_at);
            """
        )
        self.connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_facts_category
            ON facts (category);
            """
        )

    def _migrate_conversations_updated_at(self) -> None:
        """Add and backfill updated_at without replacing existing conversation data."""

        columns = {
            row["name"] for row in self.connection.execute("PRAGMA table_info(conversations);")
        }
        if "updated_at" not in columns:
            self.connection.execute("ALTER TABLE conversations ADD COLUMN updated_at TEXT;")

        self.connection.execute(
            """
            UPDATE conversations
            SET updated_at = COALESCE(
                (
                    SELECT MAX(messages.created_at)
                    FROM messages
                    WHERE messages.conversation_id = conversations.id
                ),
                ended_at,
                started_at
            )
            WHERE updated_at IS NULL OR updated_at = '';
            """
        )

    def _migrate_conversations_title_source(self) -> None:
        """Add title provenance without changing existing conversation titles."""

        columns = {
            row["name"] for row in self.connection.execute("PRAGMA table_info(conversations);")
        }
        if "title_source" not in columns:
            self.connection.execute(
                "ALTER TABLE conversations "
                "ADD COLUMN title_source TEXT NOT NULL DEFAULT 'automatic';"
            )

    def start_conversation(self, title: str | None = None) -> int:
        if title is None:
            title = "New Conversation"

        timestamp = current_activity_timestamp()

        cursor = self.connection.execute(
            """
            INSERT INTO conversations (title, started_at, updated_at)
            VALUES (?, ?, ?);
            """,
            (title, timestamp, timestamp),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def end_conversation(self, conversation_id: int) -> None:
        self.connection.execute(
            """
            UPDATE conversations
            SET ended_at = ?
            WHERE id = ?;
            """,
            (current_timestamp(), conversation_id),
        )
        self.connection.commit()

    def desktop_conversation(self, *, new: bool = False) -> tuple[int, bool]:
        """Resume the latest usable chat or reuse an untouched desktop placeholder."""
        empty = None
        rows = self.connection.execute(
            """SELECT id, title, title_source,
                      EXISTS(SELECT 1 FROM messages WHERE conversation_id=c.id) AS used
               FROM conversations c ORDER BY updated_at DESC, id DESC"""
        )
        for row in rows:
            if row["used"] or row["title"] != "New Conversation" or row["title_source"] == "manual":
                if not new:
                    return row["id"], True
            elif empty is None:
                empty = row["id"]
                if new:
                    break
        return empty or self.start_conversation(), False

    def save_message(
        self,
        conversation_id: int,
        role: str,
        content: str,
        *,
        reply_to: int | None = None,
        extract: bool = False,
        title: bool = False,
        recall: bool = True,
    ) -> int:
        """Store a reply and its deferred work flags in the same transaction."""
        if role not in {"user", "assistant", "system"}:
            raise ValueError("Invalid message role")
        with self.connection:
            cursor = self.connection.execute(
                """INSERT INTO messages (conversation_id, role, content, created_at, recall_allowed)
                   VALUES (?, ?, ?, ?, ?)""",
                (conversation_id, role, content, current_activity_timestamp(), int(recall)),
            )
            self.connection.execute(
                "UPDATE conversations SET updated_at=? WHERE id=?",
                (current_activity_timestamp(), conversation_id),
            )
            if reply_to is not None:
                marked = self.connection.execute(
                    """UPDATE messages SET needs_facts=?, needs_title=?
                       WHERE id=? AND conversation_id=? AND role='user' AND recall_allowed=1""",
                    (int(extract), int(title), reply_to, conversation_id),
                )
                if not marked.rowcount:
                    raise ValueError("Reply does not belong to this conversation")
            return int(cursor.lastrowid)

    def recent_history(
        self,
        conversation_id: int,
        limit: int = 30,
        *,
        byte_budget: int | None = None,
    ) -> list[dict]:
        """Read a bounded suffix without materializing a long transcript."""
        rows = self.connection.execute(
            """SELECT id, role, content FROM messages
               WHERE conversation_id=? AND recall_allowed=1 AND role IN ('user', 'assistant')
               ORDER BY id DESC LIMIT ?""",
            (conversation_id, limit),
        )
        result = []
        used = 0
        for row in rows:
            used += len(row["content"].encode("utf-8"))
            if result and byte_budget and used > byte_budget:
                break
            result.append(dict(row))
        return result[::-1]

    def latest_summary(self, conversation_id: int) -> str:
        row = self.connection.execute(
            """SELECT summary FROM conversation_summaries
               WHERE conversation_id=? AND recall_allowed=1 ORDER BY id DESC LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        return row["summary"] if row else ""

    def exclude_from_recall(self, message_id: int) -> None:
        with self.connection:
            self.connection.execute(
                "UPDATE messages SET recall_allowed=0 WHERE id=?", (message_id,)
            )

    def update_conversation_title(
        self,
        conversation_id: int,
        title: str,
        *,
        title_source: str = "automatic",
        preserve_manual: bool = True,
    ) -> bool:
        if title_source not in {"automatic", "manual"}:
            raise ValueError(f"Invalid title source: {title_source}")
        clean_title = " ".join((title or "").split()).strip() or "New Conversation"
        manual_guard = "AND title_source != 'manual'" if preserve_manual else ""
        cursor = self.connection.execute(
            f"""
            UPDATE conversations
            SET title = ?, title_source = ?
            WHERE id = ? {manual_guard};
            """,
            (clean_title, title_source, conversation_id),
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def delete_conversation(self, conversation_id: int) -> bool:
        """Remove the chat and summaries. Independent facts lose their source links."""
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            if not self.get_conversation(conversation_id):
                return False
            # Early schemas may have the source columns without ON DELETE
            # actions. Unlink them while the message IDs are still available.
            self.connection.execute(
                """UPDATE facts SET source_conversation_id=NULL, source_message_id=NULL
                   WHERE source_conversation_id=? OR source_message_id IN (
                       SELECT id FROM messages WHERE conversation_id=?
                   )""",
                (conversation_id, conversation_id),
            )
            self.connection.execute(
                "UPDATE web_sources SET conversation_id=NULL WHERE conversation_id=?",
                (conversation_id,),
            )
            for table in ("messages", "conversation_summaries"):
                self.connection.execute(
                    f"DELETE FROM {table} WHERE conversation_id=?", (conversation_id,)
                )
            return bool(
                self.connection.execute(
                    "DELETE FROM conversations WHERE id=?", (conversation_id,)
                ).rowcount
            )

    def search_conversations(self, query: str, limit: int = 100) -> list[Match]:
        return search(self.connection, query, self.fts_enabled, max(0, limit))

    def save_conversation_summary(self, conversation_id: int, summary: str) -> int:
        cursor = self.connection.execute(
            """
            INSERT INTO conversation_summaries
                (conversation_id, summary, created_at)
            VALUES (?, ?, ?);
            """,
            (conversation_id, summary, current_timestamp()),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def save_web_source(
        self,
        source_type: str,
        title: str,
        summary: str,
        url: str | None = None,
        query: str | None = None,
        conversation_id: int | None = None,
    ) -> int:
        """Save an external web source summary."""

        cursor = self.connection.execute(
            """
            INSERT INTO web_sources
                (conversation_id, source_type, title, url, query, summary, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                conversation_id,
                source_type,
                title,
                url,
                query,
                summary,
                current_timestamp(),
            ),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def list_recent_messages(self, limit: int = 500, *, for_recall: bool = False) -> list[dict]:
        """Return recent raw messages from newest to oldest."""

        cursor = self.connection.execute(
            """
            SELECT
                id AS message_id,
                conversation_id,
                role,
                content,
                created_at
            FROM messages
            WHERE (?=0 OR recall_allowed=1)
            ORDER BY id DESC
            LIMIT ?;
            """,
            (for_recall, limit),
        )
        return [dict(row) for row in cursor.fetchall()]

    def get_conversation_messages(
        self, conversation_id: int, *, for_recall: bool = False
    ) -> list[dict]:
        cursor = self.connection.execute(
            """
            SELECT id, role, content, created_at, recall_allowed
            FROM messages
            WHERE conversation_id = ? AND (?=0 OR recall_allowed=1)
            ORDER BY id ASC;
            """,
            (conversation_id, for_recall),
        )
        return [dict(row) for row in cursor.fetchall()]

    def get_conversation(self, conversation_id: int) -> dict | None:
        row = self.connection.execute(
            """
            SELECT id, title, title_source, started_at, updated_at, ended_at
            FROM conversations
            WHERE id = ?;
            """,
            (conversation_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def list_recent_conversations(self, limit: int | None = None) -> list[dict]:
        cursor = self.connection.execute(
            """
            SELECT id, title, title_source, started_at, updated_at, ended_at
            FROM conversations
            ORDER BY updated_at DESC, id DESC
            LIMIT ?;
            """,
            (-1 if limit is None else limit,),
        )
        return [dict(row) for row in cursor.fetchall()]

    def list_recent_summaries(self, limit: int = 30, *, for_recall: bool = False) -> list[dict]:
        cursor = self.connection.execute(
            """
            SELECT
                conversation_summaries.id AS summary_id,
                conversation_summaries.conversation_id AS conversation_id,
                conversation_summaries.summary AS summary,
                conversation_summaries.created_at AS created_at,
                conversations.title AS conversation_title,
                conversations.started_at AS conversation_started_at
            FROM conversation_summaries
            JOIN conversations
                ON conversations.id = conversation_summaries.conversation_id
            WHERE (?=0 OR conversation_summaries.recall_allowed=1)
            ORDER BY conversation_summaries.id DESC
            LIMIT ?;
            """,
            (for_recall, limit),
        )
        return [dict(row) for row in cursor.fetchall()]

    def list_recent_web_sources(self, limit: int = 20) -> list[dict]:
        cursor = self.connection.execute(
            """
            SELECT
                id,
                conversation_id,
                source_type,
                title,
                url,
                query,
                summary,
                fetched_at
            FROM web_sources
            ORDER BY id DESC
            LIMIT ?;
            """,
            (limit,),
        )
        return [dict(row) for row in cursor.fetchall()]

    def close(self) -> None:
        self.connection.close()
