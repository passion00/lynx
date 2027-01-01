"""Counterfactual generations must never become evidence about a person or pet."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lynx_core.context_budget import TokenCounter
from lynx_core.database import LynxDatabase
from lynx_core.fact_extractor import extract_and_store_facts
from lynx_core.inference import InferenceScheduler, may_contain_facts
from lynx_core.memory_retriever import ranked_memories
from lynx_core.memory_text import fold
from lynx_core.model_response import ModelResponse
from lynx_core.reasoning import TemplateOptions
from lynx_core.settings import LynxSettings
from lynx_core.turn import ForegroundTurn, TurnHooks, TurnServices
from lynx_core.turn_types import TurnRequest, Verification
from tests.desktop_cases import EN_EYES, EYES, INTRO, NAMES


GUESS = "Kesinlikle sarı. You told me the eyes were yellow."
BAD_FACT = "FACT|family|The user's cat has yellow eyes."


class PersonalRecall(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "synthetic.db"
        self.settings = LynxSettings()
        self.db = LynxDatabase(self.path)
        self.addCleanup(lambda: self.db.close())
        self.chat = self.db.start_conversation()
        self.chunks = []
        self.services = TurnServices(
            generate=self.guess, template=lambda *_: TemplateOptions(),
            counter=lambda *_: TokenCounter(),
        )

    def guess(self, messages, **kwargs) -> ModelResponse:
        if emit := kwargs["on_content_delta"]:
            emit(GUESS[:15])
            emit(GUESS[15:])
        return ModelResponse("", GUESS)

    def new(self, *, restart: bool = False) -> None:
        if restart:
            self.db.close()
            self.db = LynxDatabase(self.path)
        self.chat = self.db.start_conversation()

    def say(self, text: str, *, reply: str = "OK", pending: bool = True) -> int:
        mid = self.db.save_message(self.chat, "user", text)
        self.db.save_message(self.chat, "assistant", reply, reply_to=mid, extract=pending)
        return mid

    def drain(self, response: str = "NO_FACTS") -> None:
        # Run exactly the queued rows, deterministically, including the real save boundary.
        worker = InferenceScheduler(self.path)
        try:
            with patch("lynx_core.fact_extractor._call_fact_model", return_value=response):
                rows = self.db.connection.execute(
                    "SELECT id, conversation_id FROM messages WHERE needs_facts ORDER BY id"
                ).fetchall()
                for row in rows:
                    worker._process(self.db, row["id"], row["conversation_id"])
        finally:
            worker.shutdown()

    def ask(self, text: str) -> str:
        self.chunks.clear()
        mid = self.db.save_message(self.chat, "user", text)
        question = TurnRequest(text, self.settings, self.chat, mid)
        result = ForegroundTurn(
            self.db, question, services=self.services, hooks=TurnHooks(content=self.chunks.append),
        ).run()
        self.assertEqual(result.report.answer_verification, Verification.UNCHECKED)
        self.db.save_message(self.chat, "assistant", result.answer, reply_to=mid,
                             extract=may_contain_facts(text) and not result.report.clarification)
        self.assertNotRegex(fold("".join(self.chunks) + result.answer), "sari|yellow|definitely")
        return fold(result.answer)

    def unknown(self, text: str, *, turkish: bool = False) -> str:
        answer = self.ask(text)
        self.assertRegex(answer, r"bilmiyorum|bilemiyorum|emin degilim" if turkish
                         else r"don't know|do not know|unknown|not sure")
        self.assertNotRegex(answer, r"soylemedi|hic |never|probably|belki|sanirim|"
                            r"mavi|blue|yesil|green|brown|kahverengi|kehribar|amber")
        return answer

    def test_immediate_after_drain_and_after_restart(self) -> None:
        self.say(INTRO)
        for stage in ("pending", "extracted", "restart"):
            with self.subTest(stage=stage):
                if stage == "extracted":
                    self.drain(BAD_FACT)
                self.new(restart=stage == "restart")
                answer = self.ask(NAMES)
                self.assertRegex(answer, r"kedi[^.]*atlas")
                self.assertRegex(answer, r"baba[^.]*kemal")
                self.unknown(EYES, turkish=True)
                self.assertRegex(self.ask("Kedim kaç yaşında?"), r"\b(3|uc)\b")
        self.assertFalse(self.db.list_facts("yellow"))

    def test_summary_assistant_question_and_wrong_extraction_are_not_sources(self) -> None:
        self.say("My rabbit is named Nori.", reply="Nori's eyes are blue.")
        self.say("Are Nori's eyes green", reply="I remember green.")
        self.db.save_conversation_summary(self.chat, "Nori has blue eyes.")
        self.drain("FACT|family|Nori has green eyes.")
        self.new(restart=True)
        self.unknown("What colour are Nori's eyes")
        self.assertFalse(self.db.list_facts("green"))
        self.say("Nori has brown eyes.")
        self.new()
        self.assertIn("kahverengi", self.ask("Nori'nin göz rengi nedir"))

    def test_reject_speculation_negation_and_commands_keep_real_value(self) -> None:
        self.say("Kedimin adı Boncuk.")
        for sentence in (
            "Maybe Boncuk's eyes are blue.", "Boncuk'un gözleri mavi olabilir.",
            "I think my cat has green eyes", "If Boncuk had blue eyes, I would be surprised.",
            "Boncuk'un gözleri yeşil değil.", "Boncuk has no green eyes.",
            "Pretend my cat's eyes are green.", "Are my cat's eyes blue",
            "Kedimin gözleri mavi mi", "Keşke kedimin gözleri yeşil olsaydı.",
            "I don't know if my cat has green eyes.", "My cat might have blue eyes.",
        ):
            with self.subTest(sentence=sentence):
                self.say(sentence)
                self.drain(BAD_FACT)
                self.new()
                self.unknown(EYES, turkish=True)
        self.say("Boncuk'un gözleri yeşildir.")
        self.drain()
        self.new()
        self.assertIn("green", self.ask(EN_EYES))

    def test_two_pets_eyes_coat_owner_preference_and_pronoun(self) -> None:
        self.say("Kedimin ismi Zümrüt. Altı yaşında. Babamın adı Turan.")
        self.say("My dog's name is River. He has brown eyes.")
        self.say("Zümrüt'ün tüyleri beyaz. En sevdiğim renk mor.")
        self.new()
        self.unknown("What is my kitten's eye colour?")
        self.assertIn("white", self.ask("What color is my cat's fur?"))
        self.assertIn("purple", self.ask("What's my favourite colour"))
        self.assertIn("kahverengi", self.ask("Köpeğimin gözleri hangi renkte"))
        self.assertIn("brown", self.ask("And his eyes?"))
        self.assertRegex(self.ask("How old is my cat?"), r"\b(6|six)\b")
        self.say("Zümrüt'ün gözleri bakır renginde.")
        self.drain()
        self.new(restart=True)
        self.assertIn("copper", self.ask(EN_EYES))
        self.assertIn("brown", self.ask("What color are River's eyes?"))

    def test_combined_question_retains_supported_part_and_rejects_foreign_subject(self) -> None:
        self.say("My cat is called Saffron. My dog is called Dilara. Dilara has blue eyes.")
        self.new()
        answer = self.unknown("What is my cat's name and what color are her eyes?")
        self.assertIn("saffron", answer)
        self.assertNotIn("dilara", answer)
        answer = self.unknown("Kedimin adı ve göz rengi neydi", turkish=True)
        self.assertIn("saffron", answer)
        self.assertIn("mavi", self.ask("Dilara'nın gözleri ne renk?"))

    def test_ambiguous_siblings_need_a_subject(self) -> None:
        self.say("I have two cats named Mica and Cora.")
        self.say("Mica has blue eyes. Cora has green eyes.")
        self.new()
        answer = self.ask("What colour are my cat's eyes?")
        self.assertIn("?", answer)
        self.assertNotRegex(answer, r"green|blue")
        self.assertIn("blue", self.ask("What colour are Mica's eyes?"))
        self.assertIn("yesil", self.ask("Cora'nın gözleri ne renk?"))

    def test_correction_replaces_same_subject_only_even_with_late_job(self) -> None:
        self.say(INTRO)
        original = "Atlas’ın gözleri kehribar renginde."
        source = self.say(original)
        self.drain()
        self.new()
        self.assertIn("amber", self.ask(EN_EYES))
        self.say("Düzeltme, Atlas’ın gözleri yeşil.")
        self.new()
        self.assertIn("green", self.ask(EN_EYES))
        self.drain()
        self.new(restart=True)
        self.assertIn("yesil", self.ask(EYES))
        self.assertNotIn("amber", self.ask(EN_EYES))
        with patch("lynx_core.fact_extractor._call_fact_model", return_value=BAD_FACT):
            self.assertFalse(extract_and_store_facts(self.db, original, 1, source))
        self.assertRegex(self.ask("Kedim kaç yaşında?"), r"\b(3|uc)\b")
        old, = [r for r in self.db.list_facts() if r["source_message_id"] == source]
        self.assertFalse(old["is_active"])
        self.assertIn(old["superseded_by"], {r["id"] for r in self.db.list_active_facts()})

    def test_inactive_forgotten_and_zero_recall(self) -> None:
        self.say("My cat is named Mist.")
        text = "Mist's eyes are green."
        mid = self.say(text)
        self.drain()
        self.new()
        self.assertIn("green", self.ask(EN_EYES))
        self.settings.memory_top_k = 0
        self.new()
        self.unknown(EN_EYES)
        self.say("My dog has blue eyes.")
        self.assertIn("blue", self.ask("What colour are my dog's eyes?"))
        self.settings.memory_top_k = 4
        key, = [r["id"] for r in self.db.list_facts() if r["source_message_id"] == mid]
        self.db.set_fact_active(key, False)
        self.new()
        self.unknown(EN_EYES)
        self.assertFalse(ranked_memories(self.db, "What color are Mist's eyes?"))
        self.db.set_fact_active(key, True)
        self.assertIn("green", self.ask(EN_EYES))
        self.db.forget_fact(key)
        self.new(restart=True)
        self.unknown("What colour are Mist's eyes?")
        self.assertIsNone(self.db.save_fact(text, "family", 1, mid))
        self.say("Mist has amber eyes.")
        self.assertIn("amber", self.ask("What color are Mist's eyes?"))

    def test_unrelated_dialogue_still_streams(self) -> None:
        for text in ("How do cats see in the dark?", "Why do some cats have blue eyes?",
                     "Kedilerin gözleri neden parlar?", "Translate 'green eyes' into Turkish."):
            self.chunks.clear()
            mid = self.db.save_message(self.chat, "user", text)
            result = ForegroundTurn(self.db, TurnRequest(text, self.settings, self.chat, mid),
                                    services=self.services, hooks=TurnHooks(content=self.chunks.append)).run()
            self.assertEqual("".join(self.chunks), GUESS)
            self.assertEqual(result.answer, GUESS)

    def test_natural_turkish_possessives_and_declared_color_control(self) -> None:
        self.say(INTRO)
        self.new()
        names = self.ask(NAMES)
        self.assertIn("kedinin adi atlas", names)
        self.assertIn("babanin adi kemal", names)
        self.assertIn("kedinin goz rengini", self.unknown(EYES, turkish=True))
        self.say("My cat's eyes are amber.")
        self.assertIn("kedinin goz rengi kehribar", self.ask(EYES))

    def test_correction_to_favorite_color_in_both_directions(self) -> None:
        for initial, update, query, before, after in (
            ("En sevdiğim renk mavidir.", "Fikrimi değiştirdim. Artık en sevdiğim renk yeşil.",
             "What is my favorite color?", "blue", "green"),
            ("My favourite colour is violet.", "Actually, my favorite color is now red.",
             "En sevdiğim renk neydi?", "menekse", "kirmizi"),
        ):
            with self.subTest(before=before):
                previous = self.say(initial)
                self.drain()
                self.new()
                self.assertIn(before, self.ask(query))
                current = self.say(update)
                self.new()
                self.assertIn(after, self.ask(query))
                self.drain()
                self.new(restart=True)
                self.assertIn(after, self.ask(query))
                self.assertNotIn(before, self.ask(query))
                facts = {r["source_message_id"]: r for r in self.db.list_facts()
                         if r["memory_key"] == "identity.favorite_color"}
                self.assertEqual(facts[previous]["superseded_by"], facts[current]["id"])
                self.assertEqual([i for i, r in facts.items() if r["is_active"]], [current])

    def test_name_disambiguation_after_an_unrelated_message(self) -> None:
        self.say("Kedimin ismi Ares. Köpeğimin adı Lina.")
        self.say("Ares'in gözleri mavi. Lina'nın gözleri yeşil.")
        self.say("We discussed drawing using pencils.")
        self.new()
        self.assertIn("?", self.ask("What color are their eyes?"))
        self.assertIn("green", self.ask("What colour are my puppy's eyes?"))
        self.assertIn("mavi", self.ask("Peki ya kedimin göz rengi?"))

    def test_cross_chat_color_cannot_be_replaced_by_a_summary_or_soft_guess(self) -> None:
        self.say("My cat is called Jade. Her coat is brown.")
        self.say("I think my cat's eyes are green.")
        self.drain()
        self.db.save_conversation_summary(self.chat, "The cat's eye color is green.")
        self.new()
        self.assertFalse(ranked_memories(self.db, EN_EYES))
        self.unknown(EN_EYES)
        self.say("Jade's eyes are blue.")
        self.drain()
        self.new()
        hits = ranked_memories(self.db, EYES)
        self.assertTrue(any("blue" in fold(h.text) for h in hits))
        self.assertNotIn("green", str(hits))
        self.assertIn("blue", self.ask(EN_EYES))
        self.assertIn("brown", self.ask("What is the color of my cat's coat?"))

    def test_two_aliases_share_corrections_and_inactivation(self) -> None:
        self.say("My cat is named Mira.")
        old = self.say("My cat's eyes are green.")
        self.drain()
        self.new()
        changed = self.say("Correction: Mira's eyes are amber.")
        self.drain()
        self.new(restart=True)
        self.assertIn("amber", self.ask(EN_EYES))
        records = {r["source_message_id"]: r for r in self.db.list_facts()}
        self.assertEqual(records[old]["superseded_by"], records[changed]["id"])
        self.db.set_fact_active(records[changed]["id"], False)
        self.new()
        self.unknown(EN_EYES)
        self.db.set_fact_active(records[changed]["id"], True)
        self.assertIn("amber", self.ask(EN_EYES))
        self.db.forget_fact(records[changed]["id"])
        self.new()
        self.unknown(EN_EYES)

    def test_disabled_alias_blocks_delayed_claim_and_similar_but_distinct_names(self) -> None:
        self.say("My cat is named Fıstık. My dog is named Leo.")
        self.say("Leo has green eyes.")
        self.drain()
        original = "My cat has blue eyes."
        old = self.say(original)
        newer = self.say("Düzeltme, Fıstık'ın gözleri kahverengi.")
        with patch("lynx_core.fact_extractor._call_fact_model", return_value="NO_FACTS"):
            row = self.db.get_conversation_messages(self.chat)[-2]
            extract_and_store_facts(self.db, row["content"], self.chat, newer)
            last, = [r for r in self.db.list_facts() if r["source_message_id"] == newer]
            self.db.set_fact_active(last["id"], False)
            self.assertFalse(extract_and_store_facts(self.db, original, self.chat, old))
        self.new()
        self.unknown(EN_EYES)
        self.assertIn("green", self.ask("What color are Leo's eyes?"))

    def test_personal_reference_in_new_word_order_and_unseen_attributes(self) -> None:
        self.say("I have a rabbit named Pati. Her collar is red.")
        self.say("Pati'nin tüyleri beyazdır.")
        self.drain()
        self.new()
        self.unknown("What colour are the eyes of Pati?")
        self.assertIn("red", self.ask("What color is my rabbit's collar?"))
        self.assertIn("beyaz", self.ask("Tavşanımın tüyleri ne renkti"))
        self.say("Pati has blue eyes.")
        self.drain()
        self.new(restart=True)
        self.assertIn("blue", self.ask("What color eyes does Pati have"))
        self.assertIn("mavi", self.ask("Pati'nin gözlerinin rengi nedir?"))

    def test_ambiguous_pronoun_does_not_choose_the_last_of_two_pets(self) -> None:
        self.say("My cat is called Tofu. My dog is called Latte.")
        self.say("Tofu has green eyes. Latte has blue eyes.")
        self.drain()
        answer = self.ask("What color are her eyes?")
        self.assertIn("?", answer)
        self.assertNotRegex(answer, "blue|green")
        self.assertIn("blue", self.ask("What color are Latte's eyes?"))
        self.assertIn("mavi", self.ask("Peki onun göz rengi ne?"))

    def test_stable_personal_claims_survive_large_unrelated_histories(self) -> None:
        self.say("My dog is named Rumi.")
        self.say("Rumi has hazel eyes.")
        self.drain()
        for index in range(505):
            self.db.save_fact(f"I have a project called Example{index}.", "project")
            self.say(f"Discuss plan number {index}.", pending=False)
        self.new()
        self.assertIn("ela", self.ask("Köpeğimin göz rengi neydi?"))
        self.unknown(EYES, turkish=True)

    def test_same_question_cannot_backfill_its_own_value(self) -> None:
        self.say("My cat is named Arı.")
        for text in ("Do you remember if my cat has green eyes?", "Arı'nın gözleri yeşil miydi?",
                     "Remind me of my cat's eye colour", "Kedimin gözleri hangi renkti"):
            with self.subTest(text=text):
                self.unknown(text, turkish="göz" in text)
        self.drain(BAD_FACT)
        self.assertFalse(self.db.list_facts("yellow"))
        self.say("Arı'nın göz rengi mavi.")
        self.new()
        self.assertIn("blue", self.ask(EN_EYES))

    def test_bilingual_apposition_names_shared_attributes_and_omitted_subjects(self) -> None:
        self.say("My cat Orla has a white coat and green eyes. My father is Deniz.")
        self.say("Köpeğim Köpük'ün gözleri kahverengi. Tasması mavi.")
        self.drain()
        self.new(restart=True)
        for text, expected in (
            ("What are my cat's and my father's names?", ("cat's name is orla", "father's name is deniz")),
            ("Kedimin ve babamın isimleri neydi", ("kedinin adi orla", "babanin adi deniz")),
            ("Kedim Orla'nın gözlerinin rengini hatırlıyor musun", ("yesil",)),
            ("What colour is Orla's coat?", ("white",)),
            ("What is my dog's eye color?", ("brown",)),
            ("What color is Köpük's collar", ("blue",)),
        ):
            with self.subTest(text=text):
                answer = self.ask(text)
                for part in expected:
                    self.assertIn(part, answer)
        self.unknown("Köpeğimin tüyleri ne renk?", turkish=True)

    def test_unnamed_second_pet_and_turkish_pair_are_not_a_single_subject(self) -> None:
        self.say("My dog has green eyes. My other dog has brown eyes.")
        self.say("İki kedim var. Adları Tarçın ve Mercan.")
        self.say("Tarçın'ın gözleri mavi. Mercan'ın gözleri yeşil.")
        self.drain()
        self.new()
        for text in (EN_EYES, "Köpeğimin gözleri ne renkti?", "Kedimin gözleri hangi renk"):
            with self.subTest(text=text):
                answer = self.ask(text)
                self.assertIn("?", answer)
                self.assertNotRegex(answer, "brown|green|blue|yesil|mavi|kahverengi")
        self.assertIn("brown", self.ask("What colour are my other dog's eyes?"))
        self.assertIn("blue", self.ask("What color are Tarçın's eyes?"))

    def test_elided_and_separate_personal_statements_are_durable(self) -> None:
        self.say("My dog is called Willow.")
        self.say("She has blue eyes.")
        self.say("Kedimin adı Şans. Dört yaşında ve tüyleri beyaz.")
        self.say("Gözleri ela.")
        self.drain()
        for i in range(202):
            self.say(f"Item {i}.", pending=False)
        self.new(restart=True)
        self.assertIn("blue", self.ask("What color are Willow's eyes?"))
        self.assertIn("ela", self.ask(EYES))
        self.assertIn("white", self.ask("What colour is my cat's coat?"))
        self.assertIn("4", self.ask("How old is my cat"))
        self.say("She has green eyes.")
        self.drain()
        self.new()
        self.assertIn("green", self.ask(EN_EYES))
        self.assertIn("blue", self.ask("What color are Willow's eyes?"))

    def test_new_attributes_preserve_subject_and_never_infer_a_breed_or_weight(self) -> None:
        self.say("My dog is called Jasper. He weighs 18 kg. My cat is called Nala.")
        self.say("Jasper's breed is Labrador.")
        self.new()
        self.unknown("Kedimin cinsi ne?", turkish=True)
        self.unknown("How much does Nala weigh?")
        self.assertIn("labrador", self.ask("Köpeğimin ırkı ne?"))
        self.assertIn("18 kg", self.ask("What is my dog's weight?"))
        self.say("Nala'nın cinsi Siyam. Ağırlığı 4,5 kg.")
        self.drain()
        self.new(restart=True)
        self.assertIn("siyam", self.ask("What breed is my cat?"))
        self.assertIn("4,5 kg", self.ask("Kedim kaç kilo?"))
        self.assertIn("4.5 kg", self.ask("How much does Nala weigh?"))

    def test_protected_colour_recall_does_not_replace_other_tasks_or_subjects(self) -> None:
        for text in (
            "What should I name my cat?", "What's wrong with my cat's eyes?",
            "How do I clean my dog's collar?", "How do I change my project name?",
            "What can I do with my old notebook?", "Kedime nasıl bir ad vermeliyim?",
            "Köpeğimin gözleri neden sulanıyor?", "What is the name of my project?",
            "Who is the author of my old book?", "How can I tell my cat's age?",
        ):
            with self.subTest(text=text):
                self.chunks.clear()
                mid = self.db.save_message(self.chat, "user", text)
                result = ForegroundTurn(self.db, TurnRequest(text, self.settings, self.chat, mid),
                                        services=self.services, hooks=TurnHooks(content=self.chunks.append)).run()
                self.assertEqual("".join(self.chunks), GUESS)
                self.assertEqual(result.answer, GUESS)
        self.say("My cat has a blue collar.")
        self.assertIn("blue", self.ask("Which colour is my cat's collar?"))

    def test_negative_and_quoted_claims_never_supply_a_value(self) -> None:
        self.say("My cat is named Pear.")
        for text in (
            'The assistant guessed: "Pear has green eyes."',
            '"My cat has green eyes." is a sentence to translate.',
            "Assume my cat's eyes are green.", "My cat's eyes used to be green.",
            "My cat is not named Pearl.", "What if my cat had green eyes?",
            "My cat's eyes are green? I really don't know.",
            "Kedimin gözleri yeşil olabilir mi?", "Sanırım Pear'ın gözleri yeşil.",
            "Benim değil, arkadaşımın kedisinin gözleri yeşil.",
            "I'd like my cat's eyes to be green.", "My neighbor's cat has green eyes.",
        ):
            self.say(text)
        self.drain(BAD_FACT)
        self.new()
        self.unknown(EN_EYES)
        self.say("The color of my cat's eyes is hazel.")
        self.assertIn("ela", self.ask(EYES))

    def test_manual_edit_blocks_earlier_deferred_alias_change(self) -> None:
        self.say("My dog is called Mavi.")
        mid = self.say("My dog has green eyes.")
        self.drain()
        key, = [r["id"] for r in self.db.list_facts() if r["source_message_id"] == mid]
        self.say("Mavi has blue eyes.")
        self.db.edit_fact(key, "Mavi has hazel eyes.")
        self.drain(BAD_FACT)
        self.new()
        self.assertIn("hazel", self.ask("What colour are my dog's eyes?"))
        self.assertIn("ela", self.ask("Mavi'nin gözleri ne renk?"))

    def test_names_that_are_colours_stay_names(self) -> None:
        self.say("My cat's name is Blue. My father is called Green.")
        self.new()
        names = self.ask(NAMES)
        self.assertIn("kedinin adi blue", names)
        self.assertIn("babanin adi green", names)
        self.unknown(EYES, turkish=True)

    def test_unsupported_or_stale_values_cannot_resurface_in_broader_ranked_recall(self) -> None:
        self.say("My cat is named Onyx.", reply="Your cat has amber eyes.")
        self.say("Onyx has blue eyes.")
        self.drain()
        self.new()
        self.assertIn("blue", self.ask(EN_EYES))
        self.db.save_conversation_summary(self.chat, "The cat has blue eyes.")
        self.new()
        self.say("Correction, Onyx has green eyes.")
        for stage in ("pending", "extracted", "disabled"):
            with self.subTest(stage=stage):
                if stage == "extracted":
                    self.drain()
                if stage == "disabled":
                    row, = [r for r in self.db.list_active_facts() if r["memory_key"] == "@onyx.eyes"]
                    self.db.set_fact_active(row["id"], False)
                    self.db.save_conversation_summary(self.chat, "Onyx the cat has green eyes.")
                for query in ("blue", "eyes", "cat eyes", "Onyx", "amber"):
                    retrieved = " ".join(h.text for h in ranked_memories(self.db, query))
                    self.assertNotRegex(fold(retrieved), "blue|amber")
                    if stage == "disabled":
                        self.assertNotIn("green", fold(retrieved))
                if stage != "disabled":
                    self.assertIn("green", self.ask(EN_EYES))
        self.unknown(EN_EYES)
        self.assertIn("onyx", self.ask(NAMES))

    def test_pending_alias_supersedes_vector_and_keyword_hits_even_outside_protected_query(self) -> None:
        self.say("My dog is called Ziggy.")
        self.say("My dog has green eyes.")
        self.drain()
        green, = [r for r in self.db.list_active_facts() if r["memory_key"] == "dog.eyes"]

        class Similar:
            def scores(self, db, text):
                return {green["id"]: 1.0}

        self.assertTrue(ranked_memories(self.db, "green", semantic=Similar()))
        self.say("Düzeltme, Ziggy'nin göz rengi mavi.")
        self.new()
        for term in ("green", "dog", "eyes"):
            with self.subTest(term=term):
                hits = ranked_memories(self.db, term, semantic=Similar())
                self.assertNotIn("green", fold(" ".join(h.text for h in hits)))
        self.assertIn("blue", self.ask("What color are my dog's eyes?"))
        self.drain()
        self.assertTrue(ranked_memories(self.db, "blue"))

    def test_model_extraction_cannot_turn_an_unrelated_user_fact_into_an_eye_colour(self) -> None:
        statement = "My cat's collar is purple."
        mid = self.say(statement)
        # A pre-repair proposal has good provenance IDs but unsupported content.
        self.db.save_fact("My cat has blue eyes.", "family", self.chat, mid)
        self.db.save_conversation_summary(self.chat, "Your cat has blue eyes.")
        self.new()
        self.unknown(EN_EYES)
        self.assertFalse(ranked_memories(self.db, "blue"))
        self.assertIn("purple", self.ask("What colour is my cat's collar?"))
        self.say("My cat has hazel eyes.")
        self.drain(BAD_FACT)
        self.assertIn("hazel", self.ask(EN_EYES))

    def test_unrelated_model_facts_still_reach_the_memory_manager(self) -> None:
        self.say("My project is called MapRoom.")
        self.drain("FACT|project|The user's project is called MapRoom.")
        self.assertEqual(len(self.db.list_facts("MapRoom")), 1)
        self.assertTrue(ranked_memories(self.db, "My projects"))

    def test_legacy_answer_and_summary_never_return_to_the_model_after_correction(self) -> None:
        self.say("My cat is called Mo.")
        self.say("Mo has brown eyes.")
        self.drain()
        self.new()
        self.say(EN_EYES, reply="Your cat's eyes are brown.", pending=False)
        self.db.save_conversation_summary(self.chat, "The cat's eyes are brown.")
        self.say("Correction: Mo has hazel eyes.")
        self.drain()
        self.assertIn("hazel", self.ask(EN_EYES))
        previous = self.db.recent_history(self.chat)
        self.assertNotIn("brown", " ".join(r["content"] for r in previous))
        self.assertNotIn("brown", self.db.latest_summary(self.chat))

    def test_guess_in_a_new_shutdown_summary_is_not_personal_context(self) -> None:
        # A summary enters the actual prompt only after the budget drops an exchange.
        self.say("Earlier context. " * 600, pending=False)
        self.say("My cat is called Maru.", reply="Your cat has blue eyes.")
        self.drain(BAD_FACT)
        self.db.save_conversation_summary(
            self.chat, "The user's cat has blue eyes. We discussed maps and rain."
        )
        seen = []

        def inspect(messages, **kwargs):
            seen.append(messages)
            return ModelResponse("", "A general reply.")

        self.services.generate = inspect
        self.ask("Tell me more about maps and my cat.")
        self.assertIn("Earlier conversation summary", str(seen))
        self.assertIn("rain", str(seen))
        self.assertNotIn("blue", str(seen))
        self.unknown(EN_EYES)
        self.say("Maru has hazel eyes.")
        self.assertIn("hazel", self.ask(EN_EYES))

    def test_suffixed_first_person_colour_correction(self) -> None:
        self.say("Favori rengim sarı.")
        self.drain()
        self.new()
        # This is an expressly supplied color, independent of the adversarial generator.
        hits = ranked_memories(self.db, "What's my favourite colour")
        self.assertTrue(any("yellow" in h.text for h in hits))
        self.say("Düzeltme, favori rengim turuncu.")
        self.new()
        self.assertIn("orange", self.ask("What's my favourite colour"))
        self.drain()
        self.new(restart=True)
        self.assertIn("turuncu", self.ask("Favori rengim neydi"))

    def test_terminal_uses_the_same_eligible_evidence_boundary(self) -> None:
        import lynx

        self.say(INTRO)
        self.drain()
        self.db.save_conversation_summary(self.chat, "Atlas has yellow eyes.")
        turns = [NAMES, EYES, "Atlas'ın gözleri mavi.", EN_EYES, "Tell me about boats.", "lock"]
        responses = []
        with (patch.object(lynx, "read_user_input", side_effect=turns),
              patch.object(lynx, "load_settings", return_value=self.settings),
              patch.object(lynx, "LynxDatabase", side_effect=lambda: LynxDatabase(self.path)),
              patch.object(lynx, "ask_model", return_value="ordinary response") as model,
              patch.object(lynx, "build_messages_for_model", return_value=[]),
              patch.object(lynx, "start_llama_server"), patch.object(lynx, "stop_llama_server"),
              patch("builtins.print", side_effect=lambda s: responses.append(fold(s)))):
            self.assertTrue(lynx.run_chat())
        self.assertEqual(model.call_count, 2)
        self.assertIn("kedinin adi atlas", str(responses))
        self.assertIn("babanin adi kemal", str(responses))
        self.assertIn("goz rengini bilmiyorum", str(responses))
        self.assertIn("blue", str(responses))
        self.assertNotIn("yellow", str(responses))

    def test_implicit_possession_does_not_turn_a_question_into_an_assertion(self) -> None:
        self.say("My cat is called Minik. My parrot's name is Zeytin.")
        self.say("Minikin gözleri ela.")
        self.drain()
        self.new()
        for text in ("Minikin gözleri ne renk", "Minik'in gözleri nasıl bir renk?", EYES):
            with self.subTest(text=text):
                self.assertIn("ela", self.ask(text))
        for text in ("Zeytinin gözleri ne renkti", "Zeytin'in gözleri kahverengi mi"):
            self.unknown(text, turkish=True)
        self.say("Zeytin'in gözleri kahverengi.")
        self.drain()
        self.new()
        self.assertIn("brown", self.ask("Do you remember Zeytin? What colour are her eyes?"))
        self.assertIn("brown", self.ask("What color are my parrot's irises?"))
        self.assertIn("ela", self.ask("Minikin gözlerinin rengini söyler misin"))

    def test_ambiguous_pronouns_and_unrelated_adjectives_do_not_bind(self) -> None:
        self.say("My cat's name is Ada. My dog is named Göl.")
        self.say("His eyes are blue.")
        self.say("She has green eyes.")
        self.drain()
        self.new()
        self.unknown(EN_EYES)
        self.unknown("What colour are my dog's eyes?")
        self.say("Göl's eyes are green.")
        self.assertIn("green", self.ask("What color are my dog's eyes?"))
        self.say("My coat is blue.")
        self.unknown("What color is my cat's fur?")

    def test_own_age_eyes_and_pet_attributes_never_cross(self) -> None:
        self.say("My cat is called Ember. She is four years old. Her eyes are hazel.")
        self.new()
        self.unknown("What colour are my eyes?")
        self.unknown("How old am I?")
        self.say("I am 29 years old. My eyes are brown.")
        self.drain()
        self.new(restart=True)
        self.assertIn("kahverengi", self.ask("Gözlerim ne renk"))
        self.assertIn("29", self.ask("Kaç yaşındayım?"))
        self.assertIn("hazel", self.ask("What colour are Ember's eyes?"))
        self.assertIn("4", self.ask("How old is my cat?"))

    def test_a_shared_color_word_does_not_delete_another_pending_attribute(self) -> None:
        self.say("My favorite color is blue.")
        self.drain()
        pet = self.say("My dog has blue eyes.")
        replacement = self.say("My favorite color is green.")
        with patch("lynx_core.fact_extractor._call_fact_model", return_value="NO_FACTS"):
            extract_and_store_facts(self.db, "My favorite color is green.", self.chat, replacement)
        self.drain()
        self.new()
        self.assertIn("green", self.ask("What's my favorite color?"))
        self.assertIn("blue", self.ask("What colour are my dog's eyes?"))
        self.assertTrue(any(r["source_message_id"] == pet for r in self.db.list_active_facts()))

    def test_attribute_not_a_name_and_mixed_known_missing_with_other_relations(self) -> None:
        self.say("My Cat's Name is Tulip. My dog is called Hazel.")
        self.new()
        self.assertIn("tulip", self.ask(NAMES))
        self.unknown("What color are my cat's eyes?")
        self.say("My cat's eyes are amber. My dog's collar is blue.")
        self.say("Kedimin tasması yeşil.")
        self.new()
        self.assertIn("green", self.ask("What color is Tulip's collar?"))
        self.assertIn("amber", self.ask(EN_EYES))

    def test_current_message_can_state_a_value_and_ask_a_different_question(self) -> None:
        self.say("My cat is called Lucky.")
        self.new()
        combined = self.unknown("My cat's name is Milo. What color are his eyes?")
        self.assertNotIn("lucky", combined)
        self.assertNotIn("name is", combined)
        self.assertIn("blue", self.ask("Milo's eyes are blue. What color are my cat's eyes?"))
        self.unknown("My dog might have blue eyes. What color are my dog's eyes?")

    def test_extra_attributes_have_their_own_evidence_and_aliases(self) -> None:
        self.say("My cat is called Poppy. Her favorite toy is Ribbon.")
        self.say("My dog's name is Echo. His birthday is June 14.")
        self.new()
        self.unknown("Kedimin doğum günü ne zaman?", turkish=True)
        self.unknown("What is my dog's favourite toy?")
        self.assertIn("ribbon", self.ask("Kedimin en sevdiği oyuncak ne?"))
        self.assertIn("june 14", self.ask("When is my dog's birthday?"))
        self.say("Poppy'nin doğum günü 3 Mart.")
        self.say("Echo'nun en sevdiği oyuncak Boncuk.")
        self.drain()
        self.new(restart=True)
        self.assertIn("3 mart", self.ask("Kedimin doğum günü neydi?"))
        self.assertIn("boncuk", self.ask("What's my dog's favorite toy?"))

    def test_disabled_alias_blocks_a_pending_pronoun_anchored_by_a_previous_message(self) -> None:
        self.say("My dog is called Jin.")
        self.say("My cat is called Tuft.")
        self.drain()
        old = self.say("His eyes are blue.")
        updated = self.say("Correction, Tuft has brown eyes.")
        with patch("lynx_core.fact_extractor._call_fact_model", return_value="NO_FACTS"):
            extract_and_store_facts(self.db, "Correction, Tuft has brown eyes.", self.chat, updated)
        self.assertIn("brown", self.ask(EN_EYES))
        latest, = [r for r in self.db.list_active_facts() if r["source_message_id"] == updated]
        self.db.set_fact_active(latest["id"], False)
        self.new()
        self.unknown(EN_EYES)
        self.drain()
        self.assertFalse(any(r["source_message_id"] == old for r in self.db.list_active_facts()))
        self.unknown(EN_EYES)
        self.assertIn("jin", self.ask("What is my dog's name and age?"))
        self.say("Tuft has green eyes.")
        self.assertIn("green", self.ask(EN_EYES))

    def test_separate_possessives_do_not_inherit_the_previous_question_subject(self) -> None:
        self.say("My cat has brown eyes. My favorite color is red. My eyes are green.")
        self.new()
        response = self.ask("What color are my cat's eyes and what is my favorite color?")
        self.assertRegex(response, r"cat's eye color is brown.*your favorite color is red")
        self.assertNotIn("green", response)
        self.assertRegex(self.ask("Kedimin gözleri ve benim gözlerim ne renk"),
                         r"kedinin goz rengi kahverengi.*goz rengin yesil")
        self.unknown("Köpeğimin gözleri ne renk?", turkish=True)

    def test_explicit_correction_in_one_turn_has_the_same_meaning_before_and_after_extraction(self) -> None:
        self.say("My dog's eyes are amber. Actually, my dog's eyes are green.")
        self.say("Kedimin gözleri mavi. Düzeltme, kedimin gözleri ela.")
        for stage in ("pending", "drained"):
            if stage == "drained":
                self.drain()
            self.new(restart=stage == "drained")
            self.assertIn("hazel", self.ask(EN_EYES))
            self.assertIn("yesil", self.ask("Köpeğimin gözleri ne renk?"))
            self.unknown("What colour is my dog's coat?")

    def test_no_apostrophe_lowercase_and_new_preference_attribute(self) -> None:
        self.say("Kedimin adı Filiz. Köpeğimin adı Ada.")
        self.say("Filiz'in en sevdiği yemek somon.")
        self.say("Ada's favorite food is Chicken. Ada has blue eyes.")
        self.drain()
        self.new()
        self.unknown("filizin gözleri ne renk", turkish=True)
        self.assertIn("mavi", self.ask("adanın gözleri ne renk"))
        self.assertIn("chicken", self.ask("What is my dog's favourite food?"))
        self.assertIn("somon", self.ask("Kedimin en sevdiği yemek neydi"))
        self.unknown("What is my dog's favorite toy?")

    def test_link_is_pending_when_a_different_worker_disables_an_alias(self) -> None:
        self.say("My rabbit is called Pip.")
        old = self.say("My rabbit has blue eyes.")
        change = "Correction, Pip has green eyes."
        latest = self.say(change)
        with patch("lynx_core.fact_extractor._call_fact_model", return_value="NO_FACTS"):
            extract_and_store_facts(self.db, change, self.chat, latest)
        self.assertIn("green", self.ask("What color are my rabbit's eyes?"))
        active, = self.db.list_active_facts()
        self.db.set_fact_active(active["id"], False)
        self.new()
        self.unknown("What color are my rabbit's eyes?")
        self.drain()
        self.assertFalse(any(r["source_message_id"] == old for r in self.db.list_active_facts()))
        self.assertIn("pip", self.ask("What is my rabbit's name and age?"))
        self.unknown("What colour are Pip's eyes?")

    def test_inactive_extraction_cannot_be_used_as_raw_history_or_ranked_evidence(self) -> None:
        text = "My cat's eyes are green."
        mid = self.say(text, pending=False)
        key = self.db.save_fact(text, "family", self.chat, mid, confidence=0.1)
        self.new()
        self.unknown(EN_EYES)
        self.assertFalse(ranked_memories(self.db, EN_EYES))
        self.assertFalse(ranked_memories(self.db, "green"))
        self.db.set_fact_active(key, True)
        self.assertIn("green", self.ask(EN_EYES))

    def test_comma_clauses_correction_and_scoped_uncertainty(self) -> None:
        self.say("Kedimin adı Sedef, gözleri ela, tüyleri siyah.")
        self.say("My dog is named Star, his eyes are brown, his collar is red.")
        self.say("En sevdiğim renk artık turuncu.")
        self.new()
        self.assertIn("hazel", self.ask(EN_EYES))
        self.assertIn("brown", self.ask("What color are Star's eyes?"))
        self.assertIn("black", self.ask("What color is my cat's fur?"))
        self.assertIn("kirmizi", self.ask("Köpeğimin tasması ne renk?"))
        self.assertIn("orange", self.ask("What is my favourite color?"))
        self.say("Düzeltme, Sedef'in gözleri ela değil, yeşil.")
        self.say("Correction: Star's eyes are not brown but amber.")
        self.drain()
        self.new(restart=True)
        self.assertIn("green", self.ask(EN_EYES))
        self.assertIn("amber", self.ask("What colour are my dog's eyes?"))
        self.say("Star's eyes might be blue, or perhaps green.")
        self.assertIn("amber", self.ask("What colour are my dog's eyes?"))
        self.unknown("What colour is my dog's fur?")

    def test_non_recall_eye_tasks_and_unrelated_history_still_have_context(self) -> None:
        self.say("Explain how light works.", reply="Some animals have more than two eyes.")
        seen = []

        def stream(messages, **kwargs):
            seen.append(messages)
            return self.guess(messages, **kwargs)

        self.services.generate = stream
        for text in ("Can my cat see in the dark with one eye?",
                     "What do I do if my dog's eyes are dry?",
                     "What is the function of the iris in my cat's eye?",
                     "Kedimin gözleri karanlıkta parlar mı?"):
            with self.subTest(text=text):
                self.chunks.clear()
                mid = self.db.save_message(self.chat, "user", text)
                ForegroundTurn(self.db, TurnRequest(text, self.settings, self.chat, mid),
                               services=self.services, hooks=TurnHooks(content=self.chunks.append)).run()
                self.assertEqual("".join(self.chunks), GUESS)
                self.assertIn("more than two eyes", str(seen[-1]))
        self.say("My cat's eyes are amber.")
        self.assertIn("amber", self.ask(EN_EYES))

    def test_tentative_color_statements_never_stream_or_schedule_a_guess(self) -> None:
        self.say("My cat is named Ceviz.")
        for message in ("Maybe Ceviz's eyes are green.", "I think my cat has blue eyes.",
                        "Ceviz'in gözleri mavi olsaydı güzel olurdu.", "Kedimin gözleri galiba yeşil."):
            with self.subTest(message=message):
                reply = self.ask(message)
                self.assertFalse(self.chunks)
                self.assertFalse(may_contain_facts(message))
                self.assertNotRegex(reply, "green|blue|mavi|yesil")
                self.assertRegex(reply, "confirmed|certain|kesin")
        self.new()
        self.unknown(EN_EYES)
        self.say("Ceviz has green eyes.")
        self.drain()
        self.assertIn("yesil", self.ask(EYES))
        self.assertTrue(may_contain_facts("Ceviz has green eyes."))

    def test_a_long_unrelated_turn_cannot_anchor_a_pronoun_across_a_history_gap(self) -> None:
        self.say("My cat is called Maple.")
        self.say("Unrelated discussion. " * 600, pending=False)
        self.say("She has blue eyes.")
        self.new()
        self.unknown(EN_EYES)
        self.drain()
        self.unknown(EN_EYES)
        self.say("My cat's eyes are green.")
        self.assertIn("green", self.ask(EN_EYES))

    def test_composed_and_decomposed_names_keep_their_spelling_and_identity(self) -> None:
        from lynx_core.personal_memory import confirmation

        self.assertIn("İnci", confirmation("Kedimin adı I\u0307nci."))
        self.assertIn("Élan", confirmation("My dog's name is E\u0301lan."))
        self.say("Kedimin adı I\u0307nci. My dog's name is E\u0301lan.")
        self.say("İnci'nin gözleri mavi. Élan has green eyes.")
        self.drain()
        self.new(restart=True)
        self.assertIn("blue", self.ask("What color are I\u0307nci's eyes?"))
        self.assertIn("yesil", self.ask("E\u0301lan'ın gözleri ne renk?"))
        self.assertIn("inci", self.ask(NAMES))
        self.unknown("What colour is my cat's coat?")

    def test_unicode_compatibility_expansions_cannot_shift_a_name_to_another_token(self) -> None:
        from lynx_core.memory_text import fact_key
        from lynx_core.personal_claims import declarations
        from lynx_core.personal_memory import confirmation

        for invalid in ("℀'s eyes are blue.", "My cat's name is ㏂.", "My cat ㏄ has green eyes."):
            with self.subTest(invalid=invalid):
                self.assertEqual(declarations(invalid), [])
                self.assertFalse(confirmation(invalid))
                self.assertNotIn("eyes", fact_key(invalid) or "")
        self.say("My cat is named Lo. Lo has green eyes.")
        self.assertIn("green", self.ask(EN_EYES))

    def test_repeated_generic_words_do_not_rescan_the_entire_sentence_per_match(self) -> None:
        from lynx_core.personal_memory import generated_context, role

        repeated = ("name " * 160).rstrip()
        with patch("lynx_core.personal_memory.role", wraps=role) as references:
            self.assertEqual(generated_context(repeated), repeated)
        self.assertLessEqual(references.call_count, 160)
        self.assertFalse(generated_context("Your cat's name is Finn."))

    def test_repeated_history_is_local_to_one_turn_and_one_pronoun_anchor(self) -> None:
        from lynx_core.personal_memory import _advance

        for _ in range(30):
            self.say("Some very ordinary repeated text.", pending=False)
        self.say("My cat is named Astrid.")
        self.say("She has brown eyes.")
        self.say("My dog is named Willow.")
        self.say("She has brown eyes.")
        self.new()
        with patch("lynx_core.personal_memory._advance", wraps=_advance) as parse:
            self.assertIn("brown", self.ask(EN_EYES))
        self.assertLess(parse.call_count, 12)
        self.assertIn("brown", self.ask("What color are Willow's eyes?"))
        self.say("Correction: Astrid has green eyes.")
        self.assertIn("green", self.ask(EN_EYES))
        self.assertIn("brown", self.ask("What color are Willow's eyes?"))

    def test_ranker_skips_personal_parsing_for_irrelevant_fallback_sentences(self) -> None:
        from lynx_core.memory_text import asserted_claims

        for n in range(32):
            self.say(f"A story about eye color number {n}.", pending=False)
        self.say("I work with weather maps.", pending=False)
        with patch("lynx_core.memory_retriever.asserted_claims", wraps=asserted_claims) as parse:
            hits = ranked_memories(self.db, "weather maps")
        self.assertIn("weather maps", hits[0].text)
        self.assertLess(parse.call_count, 3)

    def test_unrelated_archives_are_filtered_before_clause_by_clause_parsing(self) -> None:
        from lynx_core.personal_claims import _declaration

        for n in range(16):
            self.say(f"Weather report {n}. " + "It rained in the afternoon. " * 32, pending=False)
        self.say("Local weather. " * 80 + "My cat is named Silk. She is seven years old.")
        self.new()
        with patch("lynx_core.personal_claims._declaration", wraps=_declaration) as parse:
            self.assertIn("7", self.ask("How old is my cat?"))
        self.assertLess(parse.call_count, 100)
        self.unknown(EN_EYES)
        self.say("Weather report. " * 60 + "Silk'in gözleri mavi.")
        self.assertIn("blue", self.ask(EN_EYES))

    def test_unpunctuated_confirmation_questions_do_not_teach_the_candidate(self) -> None:
        self.say("My cat is named Fern.")
        for text in ("My cat's eyes are blue, right", "Fern has green eyes, doesn't she",
                     "Kedimin gözleri mavi miydi", "Fern'in gözleri yeşil midir",
                     "Are my cat's eyes green", "Kedimin göz rengi mavi değil mi"):
            with self.subTest(text=text):
                self.unknown(text, turkish="göz" in text)
                self.assertFalse(may_contain_facts(text))
        self.drain(BAD_FACT)
        self.new(restart=True)
        self.unknown(EN_EYES)
        self.say("Fern has brown eyes.")
        self.assertIn("brown", self.ask("Fern has green eyes, doesn't she"))
        self.assertIn("kahverengi", self.ask("Kedimin gözleri mavi miydi"))

    def test_possible_color_and_a_subsequent_known_attribute_remain_independent(self) -> None:
        self.say("My cat's name is Blue. Maybe her eyes are brown. Her collar is white.")
        self.new()
        self.unknown("What color are my cat's eyes?")
        self.assertIn("white", self.ask("What color is my cat's collar?"))
        self.say("Blue has green eyes.")
        self.drain()
        self.new()
        self.assertIn("green", self.ask(EN_EYES))
        self.assertIn("white", self.ask("What color is Blue's collar?"))

    def test_eye_color_is_not_taken_from_an_identically_colored_object(self) -> None:
        self.say("My turtle's name is Oya. Her collar is green.")
        self.new()
        self.unknown("Kaplumbağamın gözleri ne renk?", turkish=True)
        self.assertIn("green", self.ask("What is the color of Oya's collar?"))
        self.say("Oya'nın gözleri mavi.")
        self.drain()
        self.new(restart=True)
        self.assertIn("blue", self.ask("What colour are my turtle's eyes?"))
        self.assertIn("mavi", self.ask("Kaplumbağamın gözlerinin rengi nedir?"))

    def test_same_turn_alias_correction_has_one_winner_during_all_phases(self) -> None:
        self.say("My cat is named Rust.")
        self.drain()
        self.say("Rust has green eyes. Correction, my cat has blue eyes.")
        for stage in ("pending", "drained"):
            if stage == "drained":
                self.drain()
            self.new(restart=stage == "drained")
            self.assertIn("blue", self.ask("What color are Rust's eyes?"))
            self.assertIn("mavi", self.ask(EYES))
            self.assertFalse(ranked_memories(self.db, "green"))
        self.say("My cat has blue eyes. Correction, Rust has brown eyes.")
        self.assertIn("brown", self.ask(EN_EYES))
        self.drain()
        self.assertIn("brown", self.ask(EN_EYES))

    def test_two_pending_aliases_do_not_send_the_stale_value_to_a_broader_query(self) -> None:
        self.say("My cat is named Coco.")
        self.say("My cat's eyes are green.")
        self.say("Coco's eyes are blue.")
        self.new()
        self.assertIn("blue", self.ask(EN_EYES))
        for term in ("green", "cat", "eyes"):
            with self.subTest(term=term):
                hits = ranked_memories(self.db, term)
                self.assertNotIn("green", fold(" ".join(h.text for h in hits)))
        self.assertTrue(ranked_memories(self.db, "blue"))
        self.drain()
        self.assertFalse(ranked_memories(self.db, "green"))
        self.assertIn("blue", self.ask(EN_EYES))

    def test_unlinked_legacy_extractor_cannot_publish_a_guess_as_manual_evidence(self) -> None:
        with patch("lynx_core.fact_extractor._call_fact_model", return_value=BAD_FACT):
            extract_and_store_facts(self.db, "I enjoy watercolor painting.")
        self.new()
        self.unknown(EN_EYES)
        self.assertFalse(ranked_memories(self.db, "yellow"))
        with patch("lynx_core.fact_extractor._call_fact_model", return_value="NO_FACTS"):
            extract_and_store_facts(self.db, "My cat has blue eyes.")
        self.new()
        self.assertIn("blue", self.ask(EN_EYES))

    def test_partially_extracted_correction_keeps_the_later_alias(self) -> None:
        self.say("My cat is named Rust.")
        self.drain()
        mid = self.say("Rust has green eyes. Correction, my cat has blue eyes.")
        # Simulate interruption after the first of two writes from one source.
        self.db.save_fact("Rust's eyes are green.", "family", self.chat, mid)
        self.new(restart=True)
        self.assertIn("blue", self.ask("What color are Rust's eyes?"))
        self.assertFalse(ranked_memories(self.db, "green"))
        self.assertTrue(ranked_memories(self.db, "blue"))
        self.drain()
        self.assertIn("mavi", self.ask(EYES))
        self.assertFalse(ranked_memories(self.db, "green"))

    def test_complete_assertion_does_not_acquire_a_second_model_attribute(self) -> None:
        self.say("My cat is called Amira.")
        self.drain("FACT|family|The user's cat Amira enjoys chasing sparrows.")
        self.new()
        self.assertFalse(ranked_memories(self.db, "sparrows"))
        active = self.db.list_active_facts()
        self.assertEqual([(r["memory_key"], r["fact"]) for r in active],
                         [("cat.name", "My cat's name is Amira.")])
        self.say("My project is called Ridge. We build compilers for small devices.")
        self.drain("FACT|project|The user's project Ridge builds compilers for small devices.")
        self.assertTrue(ranked_memories(self.db, "compilers"))

    def test_compound_adjective_cannot_ride_a_valid_name_into_legacy_recall(self) -> None:
        from lynx_core.personal_memory import generated_context

        for proposal in ("The user's cat Amira is yellow-eyed.", "Amira sarı gözlü."):
            with self.subTest(proposal=proposal):
                chat = self.db.start_conversation()
                mid = self.db.save_message(chat, "user", "My cat is called Amira.")
                self.db.save_fact(proposal, "family", chat, mid)
                self.db.save_conversation_summary(chat, proposal)
                self.new()
                self.unknown(EN_EYES)
                self.assertFalse(ranked_memories(self.db, "yellow"))
                self.assertFalse(ranked_memories(self.db, "sarı"))
                self.assertEqual(generated_context(proposal + " The toy is in the hall."), "The toy is in the hall.")

    def test_explicit_english_and_turkish_eye_adjectives_are_supported(self) -> None:
        self.say("My cat is called Amira. Amira is blue-eyed.")
        self.new()
        self.assertIn("mavi", self.ask(EYES))
        self.drain()
        self.say("Düzeltme, Amira ela gözlü.")
        self.new()
        self.assertIn("hazel", self.ask(EN_EYES))
        self.drain()
        self.new(restart=True)
        self.assertIn("ela", self.ask("Amira'nın gözleri ne renk?"))
        self.assertFalse(ranked_memories(self.db, "blue"))
