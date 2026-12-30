"""Literal title and transcript search with an optional contentless FTS5 index."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from lynx_core.profile_storage import OPERATIONAL_ERRORS
from lynx_core.memory_text import fold


@dataclass(frozen=True)
class Match:
    conversation_id: int
    title: str
    message_id: int | None
    content: str
    role: str


def find_span(text: str, query: str) -> tuple[int, int] | None:
    """Map a case/diacritic-insensitive hit back to original Python character indices."""
    needle = fold(query)
    start = fold(text).find(needle)
    if start < 0 or not needle:
        return None
    if text.isascii():
        return start, start + len(needle)
    offset = 0
    left = None
    for i, char in enumerate(text):
        offset += len(fold(char))
        if left is None and offset > start:
            left = i
        if offset >= start + len(needle):
            return left, i + 1
    return None


def _normalized(sql_column: str) -> str:
    # Use built-in functions only, so older clients can still write to the DB.
    return f"replace(replace({sql_column}, 'ı', 'i'), 'İ', 'i')"


def ensure_search_index(connection: sqlite3.Connection, enabled: bool = True) -> bool:
    connection.create_function("lynx_fold", 1, lambda s: fold(s or ""), deterministic=True)
    if not enabled:
        return False
    # Negative row IDs identify titles. Positive IDs identify messages. No extra
    # plaintext copy is stored in the search table.
    tables = (("conversations", "title", "-"), ("messages", "content", ""))
    triggers = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'lynx_search_*'"
    ).fetchall()
    try:
        if len(triggers) == 6:
            connection.execute("SELECT rowid FROM lynx_search LIMIT 0")
            return True
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS lynx_search USING fts5(
                    body, content='', tokenize='trigram remove_diacritics 1'
                )
            """)
            connection.execute("INSERT INTO lynx_search(lynx_search) VALUES('delete-all')")
            for table, field, sign in tables:
                connection.execute(
                    f"INSERT INTO lynx_search(rowid,body) SELECT {sign}id,{_normalized(field)} FROM {table}"
                )
                insert = f"""INSERT INTO lynx_search(rowid,body)
                          VALUES({sign}new.id,{_normalized("new." + field)});"""
                delete = f"""INSERT INTO lynx_search(lynx_search,rowid,body)
                          VALUES('delete',{sign}old.id,{_normalized("old." + field)});"""
                for kind, event, statements in (
                    ("add", "INSERT", insert),
                    ("remove", "DELETE", delete),
                    ("edit", f"UPDATE OF {field}", delete + insert),
                ):
                    connection.execute(f"""
                        CREATE TRIGGER IF NOT EXISTS lynx_search_{table}_{kind}
                        AFTER {event} ON {table} BEGIN {statements} END
                    """)
        return True
    except OPERATIONAL_ERRORS as error:
        if not any(word in str(error).lower() for word in ("fts5", "tokenizer", "trigram")):
            raise
        # A previously indexed database may be opened by a build without FTS.
        # Remove only our maintenance triggers, and rebuild when it returns.
        with connection:
            for table, _, _ in tables:
                for kind in ("add", "remove", "edit"):
                    connection.execute(f"DROP TRIGGER IF EXISTS lynx_search_{table}_{kind}")
        return False


def search(
    connection: sqlite3.Connection,
    query: str,
    use_fts: bool,
    limit: int,
) -> list[Match]:
    needle = fold(query.strip())
    if not needle:
        return []
    if use_fts and len(needle) >= 3 and "\x00" not in needle:
        match = '"' + needle.replace('"', '""') + '"'
        source = "WITH hits AS MATERIALIZED (SELECT rowid AS key FROM lynx_search WHERE lynx_search MATCH ?)"
        title_condition = "c.id IN (SELECT -key FROM hits WHERE key<0)"
        message_condition = "m.id IN (SELECT key FROM hits WHERE key>0)"
        args = (match, limit)
    else:
        source = ""
        title_condition = "instr(lynx_fold(c.title), ?)"
        message_condition = "instr(lynx_fold(m.content), ?)"
        args = (needle, needle, limit)
    rows = connection.execute(
        f"""
        {source}
        SELECT c.id, c.title, NULL AS message_id, c.title AS body, 'title' AS role, c.updated_at
        FROM conversations c WHERE {title_condition}
        UNION ALL
        SELECT c.id, c.title, m.id, m.content, m.role, c.updated_at
        FROM messages m JOIN conversations c ON m.conversation_id=c.id
        WHERE {message_condition} AND m.role IN ('user','assistant')
        ORDER BY 6 DESC, 1 DESC, 3 ASC LIMIT ?
    """,
        args,
    )
    return [Match(row[0], row[1] or "New Conversation", row[2], row[3], row[4]) for row in rows]
