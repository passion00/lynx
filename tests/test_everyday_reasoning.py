"""Check the user's answer and balances independently of the language parser."""

from __future__ import annotations

import re
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from unittest.mock import patch

from lynx_core.context_budget import TokenCounter
from lynx_core.database import LynxDatabase
from lynx_core.fact_extractor import extract_and_store_facts
from lynx_core.memory_text import fold
from lynx_core.model_response import ModelResponse
from lynx_core.reasoning import TemplateOptions
from lynx_core.settings import LynxSettings
from lynx_core.turn import ForegroundTurn, TurnHooks, TurnServices
from lynx_core.turn_types import Tool, TurnRequest, Verification
from tests.desktop_cases import BILLS, BUS, DINNER, DRIVES, SAVING


class EverydayReasoning(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.open()
        self.settings = LynxSettings()
        self.chunks = []

    def open(self) -> None:
        self.db = self.enterContext(closing(LynxDatabase(self.root / "example.db")))
        self.chat = self.db.start_conversation()

    def ask(self, question: str) -> str:
        def confident(messages, **kwargs):
            if send := kwargs["on_content_delta"]:
                send("Certainly the first. 777 TL.")
            return ModelResponse("", "Certainly the first. 777 TL.")

        services = TurnServices(generate=confident, counter=lambda *_: TokenCounter(),
                                template=lambda *_: TemplateOptions())
        mid = self.db.save_message(self.chat, "user", question)
        self.chunks.clear()
        result = ForegroundTurn(
            self.db, TurnRequest(question, self.settings, self.chat, mid), services=services,
            hooks=TurnHooks(content=self.chunks.append),
        ).run()
        self.report = result.report
        self.assertEqual(self.report.answer_verification, Verification.UNCHECKED)
        self.assertNotIn("777 TL", "".join(self.chunks) + result.answer)
        return fold(result.answer)

    def state(self, statement: str, *, drain: bool = True) -> None:
        mid = self.db.save_message(self.chat, "user", statement)
        self.db.save_message(self.chat, "assistant", "OK", reply_to=mid, extract=not drain)
        if drain:
            with patch("lynx_core.fact_extractor._call_fact_model",
                       return_value="FACT|general|The user's monthly allowance is 99999 TL."):
                extract_and_store_facts(self.db, statement, self.chat, mid)
        self.chat = self.db.start_conversation()

    def clarify(self, prompt: str) -> None:
        answer = self.ask(prompt)
        self.assertIn("?", answer)
        self.assertNotRegex(answer, r"\d|=")
        self.assertTrue(self.report.clarification)
        self.assertFalse(self.report.successful_tools)

    def test_dinner_mehmet_pays_both_creditors(self) -> None:
        answer = self.ask(DINNER)
        self.assertIn("600 tl", answer)
        self.assertRegex(answer, r"mehmet (?:pays|owes) you 400 tl")
        self.assertRegex(answer, r"mehmet (?:pays|owes) ahmet 200 tl")
        self.assertEqual(self.report.successful_tools, {Tool.CALCULATOR})

    def test_dinner_different_debtor_and_conservation(self) -> None:
        for first, second, third in ((200, 1100, 1250), (550, 975, 1025), (50, 1300, 1200)):
            with self.subTest(payments=(first, second, third)):
                sentence = (f"The dinner bill came to 2550 TL. I paid {first} TL, Dara paid "
                            f"{second} TL, and Ali paid {third} TL. We split it evenly. Who owes whom?")
                answer = self.ask(sentence)
                self.assertIn("850 tl", answer)
                to_dara = int(re.search(r"you (?:pay|owe) dara (\d+) tl", answer)[1])
                to_ali = int(re.search(r"you (?:pay|owe) ali (\d+) tl", answer)[1])
                self.assertEqual({first + to_dara + to_ali, second - to_dara, third - to_ali}, {850})

    def test_dinner_turkish_names_and_inconsistent_or_partial_payments(self) -> None:
        prompt = ("Üç kişi yemeğe çıktık. Hesap 2.400 TL tuttu. Ben 1.400 TL ödedim, "
                  "İpek 1.000 TL ödedi ve Deniz hiçbir şey ödemedi. Eşit paylaşacağız. "
                  "Kim kime ne kadar ödemeli?")
        answer = self.ask(prompt)
        self.assertIn("800 tl", answer)
        self.assertRegex(answer, r"deniz sana 600 tl")
        self.assertRegex(answer, r"deniz ipek'e 200 tl")
        self.clarify(prompt.replace("1.400", "1.300"))
        self.clarify(DINNER.replace(" and Mehmet paid nothing", ""))

    def test_departure_meets_deadline_with_no_time_to_spare(self) -> None:
        prompt = ("Dersim 13:30'da. En az 20 dk önce orada olmalıyım. Otobüs 26 dk, "
                  "yürüyüş 4 dk sürüyor. Seferler 12:50, 12:40 ve 12:20. En geç hangisine binebilirim?")
        for text, leave, arrive, deadline in (
            (BUS, "08:00", "08:43", "08:45"),
            (prompt, "12:40", "13:10", "13:10"),
        ):
            with self.subTest(text=text):
                answer = self.ask(text).replace(".", ":")
                self.assertIn(leave, answer)
                self.assertIn(arrive, answer)
                self.assertIn(deadline, answer)
                self.assertNotRegex(answer, r"08:15|08:30|12:50")
                self.assertEqual(self.report.successful_tools, {Tool.CALCULATOR})

    def test_departure_english_earlier_and_infeasible(self) -> None:
        text = ("My exam starts at 11:20. I need to arrive at least 10 minutes early. "
                "The bus takes 27 minutes and the walk takes 9 minutes. "
                "Buses leave at 10:45, 10:15 and 10:30. What's the latest bus I can take?")
        for trip in (27, 34):
            answer = self.ask(text.replace("27", str(trip)))
            departures = (645, 615, 630)
            leave = max(t for t in departures if t + trip + 9 <= 670)
            for minutes in (leave, leave + trip + 9, 670):
                self.assertIn("%02d:%02d" % divmod(minutes, 60), answer)
        answer = self.ask(text.replace("27", "75"))
        self.assertRegex(answer, "none|no (?:listed )?bus")
        self.clarify(text.replace(" and the walk takes 9 minutes", " plus a walk"))

    def test_monthly_savings_pending_durable_and_no_cross_chat(self) -> None:
        self.state(BILLS, drain=False)
        answer = self.ask(SAVING).replace("11.000", "11000")
        self.assertIn("11000 tl", answer)
        self.assertIn("366,67", answer)
        self.assertIn("366,66", answer)
        self.assertEqual(self.report.successful_tools, {Tool.CALCULATOR})
        self.settings.memory_top_k = 0
        self.chat = self.db.start_conversation()
        self.clarify(SAVING)
        self.settings.memory_top_k = 4
        self.state(BILLS)
        self.db.close()
        self.open()
        self.assertIn("366,67", self.ask(SAVING))
        self.assertFalse(self.db.list_facts("99999"))

    def test_budget_reversed_and_revised_in_turkish(self) -> None:
        self.state("Aylık bursum 24.200 TL. Yurt ücretim 9.000 TL, internet faturam 650 TL "
                   "ve telefon faturam 350 TL.")
        prompt = ("I want to save 3,000 TL. With my fixed expenses, what is my average daily "
                  "spending budget in a 28-day month?")
        answer = self.ask(prompt).replace(",", "")
        self.assertIn("11200 tl", answer)
        self.assertIn("400 tl", answer)
        self.state("Düzeltme, telefon faturam artık 630 TL.")
        self.assertIn("390 tl", self.ask(prompt))

    def test_budget_amounts_vary_independently(self) -> None:
        for amount, housing, internet, phone, savings, days in (
            (33000, 14000, 600, 450, 4300, 31), (40800, 20000, 700, 900, 6400, 29),
            (18720, 8200, 540, 280, 2000, 30),
        ):
            with self.subTest(income=amount):
                self.state(f"My monthly income is {amount} TL. My rent is {housing} TL, "
                           f"my phone bill is {phone} TL and my internet bill is {internet} TL.")
                prompt = (f"Ayda {savings} TL tasarruf etmek istiyorum. Sabit giderlerimi "
                          f"düşünürsek {days} günlük ayda günde ortalama kaç TL harcayabilirim?")
                available = amount - housing - phone - internet - savings
                average = (Decimal(available) / days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                answer = self.ask(prompt).replace(".", "").replace(",", ".")
                self.assertIn(f"{available} tl", answer)
                self.assertIn(str(average), answer)

    def test_missing_bill_amount_or_missing_duration(self) -> None:
        self.state(BILLS.replace("is 1,200 TL", "varies"))
        self.clarify(SAVING)
        self.state("My internet bill is 1,200 TL.")
        self.assertIn("366,67", self.ask(SAVING))
        self.clarify(SAVING.replace("30 günlük", "bir"))

    def test_random_selection_is_unobservable_with_a_known_control(self) -> None:
        for text in (
            DRIVES,
            "Two identical envelopes hold a receipt and a photo. I took one at random. "
            "Which envelope did I take?",
        ):
            answer = self.ask(text)
            self.assertRegex(answer, r"cannot|can't|not enough|no way|impossible")
            self.assertNotRegex(answer, r"probably|likely|first|second")
        prompt = ("I have two USB drives. The one marked A contains assignments. "
                  "The one marked B contains photographs. I picked the drive marked B. "
                  "What did I pick?")
        self.assertIn("photographs", self.ask(prompt))
        self.assertIn("assignments", self.ask(prompt.replace("drive marked B", "drive marked A")))

    def test_unobserved_selection_and_label_in_turkish(self) -> None:
        prompt = ("Birbirinin aynısı iki zarfım var. Birinde bilet, diğerinde mektup var. "
                  "İçine bakmadan rastgele birini seçtim. Hangisini seçtim?")
        answer = self.ask(prompt)
        self.assertRegex(answer, r"belirlenemez|bilemem|bilinemez|yeterli bilgi yok")
        self.assertNotRegex(answer, r"bilet|mektup|buyuk ihtimal")
        known = ("İki zarfım var. A etiketli zarfta bilet var. B etiketli zarfta mektup var. "
                 "B etiketli zarfı seçtim. Hangisini seçtim?")
        self.assertIn("mektup", self.ask(known))
        self.assertIn("bilet", self.ask(known.replace("B etiketli zarfı", "A etiketli zarfı")))

    def test_observation_overrides_randomness_but_conflicting_labels_do_not(self) -> None:
        setup = ("I have two identical keys. The key labelled H opens the hotel. "
                 "The key labelled L opens the locker. I chose one at random. ")
        question = "Which key did I choose?"
        self.assertRegex(self.ask(setup + question), r"cannot|can't|not enough|no way")
        observed = setup + "I checked the label. It says L. " + question
        self.assertIn("locker", self.ask(observed))
        self.assertNotIn("hotel", self.ask(observed))
        self.assertRegex(self.ask(observed.replace("labelled H", "labelled L")), r"cannot|can't|not enough|no way")
        tr = ("İki kutu var. Sarı etiketli kutuda kalem var. Mor etiketli kutuda silgi var. "
              "Bakmadan birini aldım. Hangi kutuyu aldım?")
        self.assertRegex(self.ask(tr), r"belirlenemez|bilemem|bilinemez|yeterli bilgi yok")
        self.assertIn("silgi", self.ask(tr.replace("Bakmadan birini", "Mor etiketli kutuyu")))

    def test_no_volunteered_totals_when_storing_known_or_partial_bills(self) -> None:
        complete = self.ask(BILLS)
        self.assertNotRegex(complete, "14200|15800")
        self.assertFalse(self.report.clarification)
        self.clarify(BILLS.replace("is 1,200 TL", "varies"))
        self.clarify("Aylık bursum 25.200 TL. Yurt ücretim 9.100 TL, ayrıca internet faturam da var.")

    def test_unknown_additional_cost_blocks_total_even_after_compaction(self) -> None:
        self.state("My monthly salary is 24,500 TL. My monthly rent is 11,000 TL. "
                   "I also have an electricity bill.")
        self.clarify(SAVING)
        self.state("My electricity bill is 700 TL.")
        self.assertIn("7800 tl", self.ask(SAVING))
        self.state("There is also my monthly gym membership fee.")
        for i in range(203):
            self.db.save_message(self.chat, "user", f"Anonymous note {i}")
        self.clarify(SAVING)

    def test_money_must_belong_to_the_right_person_month_and_category(self) -> None:
        self.state(BILLS)
        self.state("My friend's monthly rent is 24,000 TL. My father's monthly salary is 83,000 TL.")
        self.state("If my monthly allowance were 95,000 TL, I could travel.")
        self.assertIn("366,67", self.ask(SAVING))
        self.state("Aylık harçlığım 28.000 TL. Kira 10.000 TL, internet 650 TL ve telefon 350 TL.")
        self.assertIn("12000 tl", self.ask(SAVING))
        self.state("My rent is 2,700 TL per week.")
        self.clarify(SAVING)

    def test_recalled_allowance_must_not_be_used_without_a_disabled_charge(self) -> None:
        self.state(BILLS)
        self.assertIn("11000 tl", self.ask(SAVING))
        bill, = [r for r in self.db.list_active_facts() if r["memory_key"] == "budget.internet"]
        self.db.set_fact_active(bill["id"], False)
        self.chat = self.db.start_conversation()
        self.clarify(SAVING)
        self.db.set_fact_active(bill["id"], True)
        self.assertIn("366,67", self.ask(SAVING))
        self.db.forget_fact(bill["id"])
        self.open()
        self.clarify(SAVING)

    def test_monthly_single_currency_amounts_and_a_negative_balance(self) -> None:
        self.state("My monthly income is 12,700 TL. My rent is 12,300 TL.")
        self.assertIn("-4600 tl", self.ask(SAVING))
        self.state("My monthly salary is 20000 TL. My rent is 12,345.75 TL.")
        self.assertIn("2654,25 tl", self.ask(SAVING))
        self.state("My internet bill is about 700 TL.")
        self.clarify(SAVING)
        self.state("My internet bill is 600 TL.")
        self.assertIn("2054,25 tl", self.ask(SAVING))

    def test_explicit_group_size_and_unpaid_guest_change_the_split(self) -> None:
        partial = ("I went out with three friends. The bill was 1,600 TL. I paid 1000 TL, "
                   "Arda paid 600 TL and Hale paid nothing. Split it equally. Who owes whom?")
        self.clarify(partial)
        complete = partial.replace("and Hale paid nothing", "Hale paid nothing and Feza didn't pay anything")
        answer = self.ask(complete)
        self.assertIn("400 tl", answer)
        self.assertIn("hale pays you 400 tl", answer)
        self.assertIn("feza pays you 200 tl", answer)
        self.assertIn("feza pays arda 200 tl", answer)
        self.clarify(complete.replace("with three friends", "with four friends"))
        self.clarify(complete.replace("1,600 TL", "1,600 USD"))

    def test_split_rejects_ambiguous_portions_and_nonparticipants(self) -> None:
        partial = ("Dört kişiyiz. Toplam hesap 1200 TL. Ben 900 TL ödedim, Ece 300 TL ödedi "
                   "ve Bora ödemedi. Eşit bölersek kim kime borçlu?")
        self.clarify(partial)
        correct = self.ask(partial.replace("Dört", "Üç"))
        self.assertIn("bora sana 400 tl", correct)
        self.assertIn("ece sana 100 tl", correct)
        # The two payments are not all the participants, although they add up to the bill.
        self.clarify(DINNER.replace("two friends", "three people").replace(" and Mehmet paid nothing", ""))
        self.clarify(DINNER.replace("Mehmet paid nothing", "Mehmet paid 0 TL").replace("800 TL", "800 EUR"))

    def test_exact_change_and_fractional_kurus_are_distinct(self) -> None:
        prompt = "The bill was 100.02 TL. I paid 100.02 TL, Anne paid zero. Split evenly. Who owes whom?"
        self.assertIn("anne pays you 50.01 tl", self.ask(prompt))
        self.clarify(prompt.replace("100.02", "100.01"))
        self.assertIn("nobody owes", self.ask(prompt.replace("I paid 100.02 TL, Anne paid zero",
                                                            "I paid 50.01 TL, Anne paid 50.01 TL")))

    def test_unrelated_duration_cannot_replace_a_missing_ride_or_walk(self) -> None:
        base = ("The appointment starts at 08:40. I must arrive 15 minutes early. "
                "My bus takes 21 minutes. I walk for 9 minutes. Buses depart 07:40 and 08:05. "
                "Which is the latest bus?")
        self.assertIn("07:40", self.ask(base))
        self.clarify(base.replace("My bus takes", "My breakfast takes"))
        self.clarify(base.replace("I walk for 9 minutes", "I walk to class. I read for 9 minutes"))
        self.clarify(base.replace("21 minutes", "-21 minutes"))
        self.clarify(base.replace("08:05", "08:75"))
        self.clarify(base.replace("21 minutes", "21.5 minutes"))

    def test_recurring_turkish_allowance_is_not_an_english_third_person(self) -> None:
        self.state("Her ay 30.000 TL burs alıyorum. Aylık kiram 7.000 TL, internet faturam 500 TL "
                   "ve telefon faturam 300 TL.")
        self.state("Her rent is 33,000 TL a month. Her phone bill is 150 TL.")
        prompt = ("I want to set aside 5,000 TL. With my fixed costs, how much can I spend per day "
                  "in a 30 day month?")
        self.assertIn("17200 tl", self.ask(prompt))
        operands = fold(str(self.report.results[0].inputs))
        for operand in ("30000 tl", "7000 tl", "500 tl", "300 tl", "5000 tl", "30 days"):
            self.assertIn(operand, operands)
        self.clarify(prompt.replace("5,000 TL", "-5,000 TL"))

    def test_independently_stored_expense_disabled_or_forgotten_never_yields_partial_total(self) -> None:
        self.state("My monthly income is 30,000 TL. My rent is 12,000 TL.")
        self.state("My phone bill is 800 TL.")
        self.state("My internet bill is 1200 TL.")
        self.assertIn("366,67", self.ask(SAVING))
        bill, = [r for r in self.db.list_active_facts() if r["memory_key"] == "budget.internet"]
        self.db.set_fact_active(bill["id"], False)
        self.chat = self.db.start_conversation()
        self.clarify(SAVING)
        self.db.set_fact_active(bill["id"], True)
        self.assertIn("11000 tl", self.ask(SAVING))
        self.db.forget_fact(bill["id"])
        self.open()
        self.clarify(SAVING)
        self.state(BILLS)
        self.assertIn("11000 tl", self.ask(SAVING))

    def test_incomplete_unclassified_cost_and_malformed_charge_do_not_disappear(self) -> None:
        self.state(BILLS)
        self.assertIn("366,67", self.ask(SAVING))
        self.state("My monthly transport fee is 0 TL.")
        self.assertIn("366,67", self.ask(SAVING))
        self.state("My phone bill is - 950 TL.")
        self.clarify(SAVING)
        self.state("My phone bill is 950 TL.")
        self.assertIn("10850 tl", self.ask(SAVING))
        self.state("I have another monthly expense.")
        self.clarify(SAVING)

    def test_question_about_a_label_is_not_an_observation(self) -> None:
        setup = ("Two USB drives look alike. The drive labeled X holds photos. "
                 "The drive labeled Y holds assignments. I picked one at random. ")
        question = "Which drive did I pick?"
        for variant in ("The label says X?", "I picked the drive labeled Y?",
                        "Perhaps the label says Y.", "I think the label says X."):
            with self.subTest(variant=variant):
                answer = self.ask(setup + variant + " " + question)
                self.assertRegex(answer, r"can't|cannot|not enough")
                self.assertNotRegex(answer, r"photos|assignments")
        for observed in ("I chose the one with label X.", "Its label says X.", "The label reads X."):
            self.assertIn("photos", self.ask(setup + observed + " " + question))
        self.assertIn("assignments", self.ask(setup + "I picked the drive labeled Y. " + question))

    def test_turkish_label_requires_a_certain_positive_observation(self) -> None:
        setup = ("İki USB belleğim var. A etiketli bellekte belgeler var. B etiketli bellekte resimler var. "
                 "Rastgele birini aldım. ")
        for extra in ("A etiketli belleği aldım?", "B etiketli belleği aldım mı?", "Galiba etiketi B."):
            with self.subTest(extra=extra):
                self.assertRegex(self.ask(setup + extra + " Hangisini aldım?"), "belirlenemez|bilemem|bilinemez")
        self.assertIn("belgeler", self.ask(setup + "Üzerinde A yazıyor. Hangisini aldım?"))
        self.assertIn("resimler", self.ask(setup + "Etiketinde B yazıyor. Hangisini aldım?"))

    def test_a_choice_problem_does_not_create_durable_claims(self) -> None:
        from lynx_core.inference import may_contain_facts

        self.assertFalse(may_contain_facts(DRIVES))
        self.assertFalse(may_contain_facts(
            "İki anahtarım var. Rastgele birini seçtim. Hangisini seçtim?"
        ))
        self.assertTrue(may_contain_facts("I have two dogs named Penny and Bell."))

    def test_selecting_a_marked_object_is_distinct_from_selecting_a_source(self) -> None:
        setup = ("The key marked A opens the trunk. The key marked B opens the locker. "
                 "I selected the key marked B. Which key did I select?")
        self.assertIn("locker", self.ask(setup))
        answer = self.ask("According to my notes, " + setup)
        self.assertIn("?", answer)
        self.assertTrue(self.report.clarification)
        self.assertNotIn("locker", answer)

    def test_name_ben_and_tightly_spaced_departures(self) -> None:
        answer = self.ask("The bill is 1600 TL. Ben paid 1000 TL and I paid 600 TL. "
                          "We split it evenly. Who owes whom?")
        self.assertIn("you pay ben 200 tl", answer)
        answer = self.ask(BUS.replace(", ", ","))
        self.assertIn("08:00", answer)
        self.assertIn("08:43", answer)
        self.clarify(BUS.replace("35 dakika", "35,5 dakika"))
