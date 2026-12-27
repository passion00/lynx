from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from lynx_core.conversation_search import find_span
from lynx_core.database import LynxDatabase


class ConversationSearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def open(self, **options):
        db = LynxDatabase(self.root / "search.db", **options)
        self.addCleanup(db.close)
        return db

    def test_same_literal_search_with_and_without_fts(self):
        db = self.open()
        first = db.start_conversation("İstanbul evenings")
        user = db.save_message(first, "user", '☀️ I like "sun" and ışık')
        assistant = db.save_message(first, "assistant", "Morning SUN forecast")
        db.save_message(first, "system", "Sun private")
        second = db.start_conversation("Second")
        another = db.save_message(second, "user", "morning sunlight 100%_literal")
        fallback = self.open(use_fts=False)
        self.assertFalse(fallback.fts_enabled)
        for query, expected in (
            ("sun", [another, user, assistant]),
            ("sunli", [another]),
            ("ISTANBUL", [None]),
            ("isik", [user]),
            ('"sun"', [user]),
            ("Morning", [another, assistant]),
            ("%_", [another]),
            ("100%_", [another]),
            ("su", [another, user, assistant]),
            ('" OR *', []),
            ("", []),
        ):
            with self.subTest(query=query):
                matches = db.search_conversations(query)
                self.assertEqual([m.message_id for m in matches], expected)
                self.assertEqual(matches, fallback.search_conversations(query))
        self.assertEqual(len(db.search_conversations("sun", limit=1)), 1)

    def test_index_build_on_legacy_content_and_sync_after_changes(self):
        unindexed = self.open(use_fts=False)
        chat = unindexed.start_conversation("Before")
        message_id = unindexed.save_message(chat, "user", "needle")
        db = self.open()
        supports_fts = db.connection.execute(
            "SELECT sqlite_compileoption_used('ENABLE_FTS5')"
        ).fetchone()[0]
        if supports_fts and sqlite3.sqlite_version_info >= (3, 45):
            self.assertTrue(db.fts_enabled)
        self.assertEqual(db.search_conversations("needle")[0].message_id, message_id)
        db.update_conversation_title(chat, "After", title_source="manual")
        self.assertFalse(db.search_conversations("Before"))
        self.assertEqual(db.search_conversations("after")[0].conversation_id, chat)
        self.assertFalse(db.update_conversation_title(chat, "Generated"))
        with db.connection:
            db.connection.execute(
                "UPDATE messages SET content='different' WHERE id=?", (message_id,)
            )
        self.assertFalse(db.search_conversations("needle"))
        self.assertTrue(self.open().search_conversations("different"))

    def test_delete_clears_index_keeps_facts_and_other_chats(self):
        db = self.open()
        chat = db.start_conversation("Delete this")
        user = db.save_message(chat, "user", "Remember the garden")
        db.save_conversation_summary(chat, "Summary")
        db.save_fact("I have a garden.", "general", chat, user)
        other = db.start_conversation("Retain")
        db.save_message(other, "user", "unrelated")
        self.assertTrue(db.delete_conversation(chat))
        self.assertFalse(db.search_conversations("Delete"))
        self.assertFalse(db.search_conversations("garden"))
        self.assertTrue(db.search_conversations("unrelated"))
        self.assertEqual(db.list_recent_summaries(), [])
        fact = db.list_active_facts()[0]
        self.assertIsNone(fact["source_message_id"])
        self.assertIsNone(fact["source_conversation_id"])
        self.assertEqual(db.connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_span_handles_folded_unicode_and_expansion(self):
        for text, needle, match in (
            ("☀️ İstanbul", "istanbul", "İstanbul"),
            ("before şeker", "seker", "şeker"),
            ("abßcd", "ss", "ß"),
        ):
            start, end = find_span(text, needle)
            self.assertEqual(text[start:end], match)
