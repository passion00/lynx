from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from lynx_core.database import LynxDatabase
from lynx_core.memory_retriever import ranked_memories, retrieve_relevant_context


class RankedMemoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.db"
        self.db = LynxDatabase(self.path)
        self.addCleanup(self.db.close)
        self.chat = self.db.start_conversation("Animal care")

    def recall(self, query, **kwargs):
        return retrieve_relevant_context(self.db, query, **kwargs)

    def test_relevance_beats_recency_and_preserves_provenance(self):
        source = self.db.save_message(self.chat, "user", "My cat is named Luna.")
        cat = self.db.save_fact("The user's cat is named Luna.", "family", self.chat, source)
        self.db.save_fact("The user's father is named Alex.", "family")
        hits = ranked_memories(self.db, "What is my cat's name?")
        self.assertEqual(len(hits), 1)
        self.assertIn("Luna", hits[0].text)
        self.assertEqual(
            (hits[0].id, hits[0].conversation_id, hits[0].message_id),
            (cat, self.chat, source),
        )
        self.assertIn("Alex", self.recall("What's my dad called?"))
        self.assertNotIn("Alex", self.recall("What is my cat’s name?"))
        self.assertEqual(self.recall("What is my name?"), "")

    def test_older_facts_outside_a_recent_window_are_indexed(self):
        self.db.save_fact("My cat is called Luna.")
        for number in range(210):
            self.db.save_fact(f"I enjoy activity {number}")
        self.assertIn("Luna", self.recall("What is my cat called?", fact_limit=1))

    def test_turkish_question_inflections_and_equivalent_english(self):
        self.db.save_fact("Kedimin adı Şirin.", "family")
        self.db.save_fact("My father's name is Alex.", "family")
        for query in ("KEDİMİN İSMİ NEYDİ?", "Kedimin adı ne?", "What is my cat called?"):
            self.assertIn("Şirin", self.recall(query))
            self.assertNotIn("Alex", self.recall(query))
        self.assertIn("Alex", self.recall("Babamın adını hatırlıyor musun?"))

    def test_no_shared_attribute_leak_or_unrelated_material(self):
        self.db.save_fact("My cat's name is Luna.")
        self.db.save_fact("I prefer green tea.")
        self.db.save_fact("My name is Taylor.")
        self.db.save_fact("My father lives in Paris.")
        self.db.save_fact("I have two children.", "family")
        self.assertIn("children", self.recall("Tell me about my family"))
        for query in (
            "What is your name?",
            "Senin adın ne?",
            "Where do I live?",
            "Who is my mother?",
            "Tell me about comets",
            "What is the name of the planet?",
            "How old is my cat?",
            "What is my favorite book?",
            "hello",
            "?",
            "What is my dog's name?",
        ):
            self.assertEqual(self.recall(query), "", query)

    def test_top_k_phrase_confidence_and_category(self):
        self.db.save_fact("My cat eats sardines.", "family")
        self.db.save_fact("My cat plays with string.", "family", confidence=0.6)
        self.db.save_fact("My cat likes cheese.", "family", confidence=0.1)
        self.db.save_fact("I build radios.", "project")
        self.assertEqual(len(ranked_memories(self.db, "Tell me about my cat.")), 2)
        self.assertIn("sardines", self.recall("cat", top_k=1))
        self.assertEqual(self.recall("cat", top_k=0), "")
        self.assertIn("radios", self.recall("My projects"))
        self.db.save_fact("I collect blue stones.")
        self.db.save_fact("I collect stones and blue glass.")
        self.assertIn("blue stones", self.recall("blue stones", top_k=1))

    def test_duplicate_paraphrases_and_recency_tie(self):
        self.db.save_fact("The user prefers coffee.")
        self.db.save_fact("I like coffee!")
        self.assertEqual(len(ranked_memories(self.db, "coffee")), 1)
        self.db.save_fact("I drink coffee.")
        self.assertIn("drink", self.recall("coffee", top_k=1))

    def test_current_message_and_its_derived_fact_are_excluded(self):
        current = self.db.save_message(self.chat, "user", "My cat's name is Luna")
        self.db.save_fact("The cat is named Luna.", "family", self.chat, current)
        self.assertEqual(self.recall("cat name", current_message_id=current), "")
        with self.assertRaises(ValueError):
            self.db.save_fact("A detail", "general", self.chat + 1, current)

    def test_corrections_and_late_extractions_do_not_restore_stale_claims(self):
        early = self.db.save_message(self.chat, "user", "My cat is named Sunset.")
        first = self.db.save_fact("My cat is named Sunset.", "family", self.chat, early)
        later = self.db.save_message(self.chat, "user", "Actually my cat's name is Luna.")
        second = self.db.save_fact(
            "The user's cat is called Luna.", "family", self.chat, later
        )
        self.assertIsNone(
            self.db.save_fact("My cat is named Sunset.", "family", self.chat, early)
        )
        self.assertIn("Luna", self.recall("Kedimin adı ne?"))
        self.assertNotIn("Sunset", self.recall("What is my cat called?"))
        self.assertEqual(len(self.db.list_facts(conflicts_only=True)), 2)
        self.assertEqual(self.db.list_active_facts()[0]["id"], second)
        self.db.set_fact_active(first, True)
        self.assertIn("Sunset", self.recall("My cat's name?"))
        self.assertNotIn("Luna", self.recall("My cat's name?"))

    def test_edit_disable_and_reactivate_hold_across_history_and_summary(self):
        text = "My cat is named Luna."
        source = self.db.save_message(self.chat, "user", text)
        self.db.save_conversation_summary(self.chat, text)
        key = self.db.save_fact(text, "family", self.chat, source)
        self.db.edit_fact(key, "My cat is named Comet.", "pets")
        self.assertEqual(self.db.list_facts("comet", "pets")[0]["source_message_id"], source)
        self.assertEqual(self.recall("Luna"), "")
        self.assertIn("Comet", self.recall("cat name"))
        self.db.set_fact_active(key, False)
        self.assertEqual(self.recall("cat name"), "")
        self.db.set_fact_active(key, True)
        self.assertIn("Comet", self.recall("cat name"))

    def test_recent_correction_wins_before_background_extraction(self):
        self.db.save_fact("My cat is named Sky.", "family")
        earlier = self.db.save_message(self.chat, "user", "Correction: my cat is named Nova.")
        self.db.save_message(self.chat, "assistant", "OK", reply_to=earlier, extract=True)
        latest = self.db.save_message(self.chat, "user", "Kedimin adı Luna. Teşekkürler.")
        self.db.save_message(self.chat, "assistant", "OK", reply_to=latest, extract=True)
        other = self.db.start_conversation()
        query = "What is my cat's name?"
        current = self.db.save_message(other, "user", query)
        hits = ranked_memories(self.db, query, current_message_id=current)
        self.assertEqual(
            [(hit.message_id, hit.conversation_id, hit.text) for hit in hits],
            [(latest, self.chat, "Kedimin adı Luna.")],
        )
        self.assertFalse(self.recall(query, exclude_message_ids={latest}))
        self.assertFalse(self.recall("Sky"))
        self.assertFalse(self.recall("My cat is now named Mica."))
        self.assertFalse(self.recall("Who is my father?"))
        self.assertEqual(len(self.db.list_active_facts()), 1)
        self.db.save_fact("My cat is Luna.", "family", self.chat, latest)
        hit = ranked_memories(self.db, "Kedimin ismi ne?")[0]
        self.assertEqual((hit.kind, hit.message_id), ("fact", latest))

    def test_active_question_does_not_override_fact_or_recall_itself(self):
        self.db.save_fact("My father is Alex.")
        prompt = "What is my father's name?"
        message_id = self.db.save_message(self.chat, "user", prompt)
        self.db.save_message(
            self.chat, "assistant", "Alex", reply_to=message_id, extract=True
        )
        self.assertIn("Alex", self.recall(prompt))
        self.assertFalse(
            self.recall("My father's name is Robin.", current_message_id=message_id)
        )

    def test_low_confidence_does_not_displace_supported_memory(self):
        self.db.save_fact("My cat is named Luna.")
        maybe = self.db.save_fact("My cat is named Alex.", confidence=0.1)
        self.assertIn("Luna", self.recall("cat name"))
        self.assertFalse(self.db.list_facts("Alex")[0]["is_active"])
        self.db.set_fact_active(maybe, True)
        self.assertIn("Alex", self.recall("cat name"))
        self.assertNotIn("Luna", self.recall("cat name"))

    def test_pending_extraction_cannot_replace_a_newer_manual_correction(self):
        text = "My cat is named Sky."
        user = self.db.save_message(self.chat, "user", text)
        self.db.save_message(self.chat, "assistant", "OK", reply_to=user, extract=True)
        self.db.save_fact("The user's cat is called Luna.")
        self.assertIn("Luna", self.recall("cat name"))
        self.assertIsNone(self.db.save_fact(text, "family", self.chat, user))

    def test_forget_disables_duplicate_facts_but_preserves_unrelated_facts(self):
        fact = self.db.save_fact("The user prefers coffee.")
        self.db.save_fact("I like coffee!")
        self.db.save_fact("I like tea.")
        self.db.forget_fact(fact)
        self.assertFalse(self.recall("coffee"))
        self.assertIn("tea", self.recall("tea"))
        self.assertFalse(self.db.list_facts("coffee")[0]["is_active"])

    def test_correction_filters_bilingual_history_and_bare_values(self):
        unrelated = self.db.save_message(self.chat, "user", "Let's read a book this weekend.")
        for original, alias, value, correction in (
            ("My cat is named Şirin.", "Kedimin ismi ne?", "SIRIN", "My cat is called Luna."),
            ("My father's name is Alex.", "Babamın adı ne?", "Alex", "My dad is called Dan."),
            ("My name is Mila.", "Adım ne?", "Mila", "My name is Ada."),
            (
                "My favorite color is blue.",
                "En sevdiğim renk yeşil.",
                "Blue",
                "My favorite color is red.",
            ),
            ("I live in İzmir.", "Nerede yaşıyorum?", "IZMIR", "I live in Ankara."),
        ):
            with self.subTest(original=original):
                question = self.db.save_message(self.chat, "user", alias)
                answer = self.db.save_message(self.chat, "assistant", value)
                self.db.save_fact(original)
                self.db.save_fact(correction)
                eligible = {
                    row["id"]
                    for row in self.db.get_conversation_messages(self.chat, for_recall=True)
                }
                self.assertNotIn(question, eligible)
                self.assertNotIn(answer, eligible)
                self.assertIn(unrelated, eligible)
        self.assertEqual(len(self.db.get_conversation_messages(self.chat)), 11)

    def test_forget_blocks_cross_chat_paraphrases_and_keeps_transcripts(self):
        other = self.db.start_conversation("Unrelated")
        source = self.db.save_message(self.chat, "user", "I call my cat Luna.")
        self.db.save_message(other, "assistant", "The kitten goes by Luna.")
        self.db.save_conversation_summary(other, "Luna is the name of the pet cat.")
        key = self.db.save_fact("My cat is named Luna.", "family", self.chat, source)
        self.db.save_fact("My dad's name is Alex.", "family")
        self.assertTrue(self.db.forget_fact(key))
        self.assertEqual(self.recall("cat name"), "")
        self.assertIn("Alex", self.recall("dad's name"))
        self.assertEqual(self.db.get_conversation_messages(other, for_recall=True), [])
        self.assertIn("Luna", self.db.get_conversation_messages(other)[0]["content"])
        self.assertFalse(
            self.db.save_fact("The cat is named Luna.", "family", self.chat, source)
        )
        self.db.save_message(self.chat, "user", "I have a dog named Pixel.")
        self.assertIn("Pixel", self.recall("What is my dog called?"))

    def test_history_only_returns_relevant_sentences(self):
        self.db.save_conversation_summary(self.chat, "My cat is called Luna. I like apples.")
        self.db.save_message(self.chat, "user", "What is my cat's name?")
        result = self.recall("What is my cat's name?")
        self.assertIn("Luna", result)
        self.assertNotIn("apples", result)
        self.assertNotIn("What", result)

    def test_minimal_legacy_schema_is_backfilled_once(self):
        old = self.path.with_name("legacy.db")
        raw = sqlite3.connect(old)
        raw.executescript("""
            CREATE TABLE facts(id INTEGER PRIMARY KEY, fact TEXT NOT NULL);
            INSERT INTO facts VALUES (7, 'My cat is named Luna.');
        """)
        raw.close()
        for _ in range(2):
            db = LynxDatabase(old)
            try:
                self.assertEqual(ranked_memories(db, "cat")[0].id, 7)
                self.assertEqual(len(db.list_facts()), 1)
                self.assertEqual(
                    db.connection.execute("PRAGMA foreign_key_check").fetchall(), []
                )
                self.assertEqual(
                    db.connection.execute("PRAGMA integrity_check").fetchone()[0], "ok"
                )
            finally:
                db.close()

    def test_upgrade_preserves_competing_active_rows_but_recalls_latest_value(self):
        old = self.path.with_name("competing.db")
        records = [
            (11, "My cat is named Sky.", "2025-01-01", 1),
            (14, "Kedimin adı Luna.", "2026-01-01", 1),
            (17, "My cat is called Pixel.", "2024-01-01", 1),
        ]
        raw = sqlite3.connect(old)
        with raw:
            raw.execute(
                "CREATE TABLE facts(id INTEGER PRIMARY KEY, fact TEXT, created_at TEXT, is_active INTEGER)"
            )
            raw.executemany("INSERT INTO facts VALUES (?, ?, ?, ?)", records)
        raw.close()
        db = LynxDatabase(old)
        self.addCleanup(db.close)
        self.assertEqual([h.id for h in ranked_memories(db, "cat name")], [14])
        self.assertFalse(ranked_memories(db, "Sky"))
        self.assertEqual(len(db.list_facts(conflicts_only=True)), 3)
        self.assertEqual(
            [
                tuple(r)
                for r in db.connection.execute(
                    "SELECT id, fact, created_at, is_active FROM facts ORDER BY id"
                )
            ],
            records,
        )
