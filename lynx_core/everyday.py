"""Small, bounded word problems with explicit operands. No inferred payments or times."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from lynx_core.monthly import AMOUNT, CHARGES, CURRENCY, TL, kurus, missing_amount, money
from lynx_core.text_normalization import fold
from lynx_core.turn_types import FailureKind, TurnFailure


@dataclass(frozen=True)
class Calculation:
    answer: str = field(repr=False)
    inputs: tuple[str, ...] = field(repr=False)
    operations: tuple[str, ...]


_TOTAL = re.compile(
    rf"\b(?:bill|total|cost|hesap|tutar[i]?|toplam)\s*(?:came to|was|is|of|toplam|:)?\s*"
    rf"({AMOUNT})\s*{CURRENCY}"
)
_PAYMENT = re.compile(
    rf"\b(?P<who>[^\W\d_]+) (?:(?:paid|contributed|covered) (?P<amount>nothing|zero|{AMOUNT})"
    r"|(?:did not|didn't) pay(?: anything)?)\b"
)
_COUNTS = {word: n for line in ("one two three four five six seven eight nine ten eleven twelve",
                                "bir iki uc dort bes alti yedi sekiz dokuz on")
           for n, word in enumerate(line.split(), 1)}
_PARTICIPANTS = re.compile(
    r"\b(" + "|".join(_COUNTS) + r"|[0-9]{1,3}) (?:other )?"
    r"(friends?|people|persons?|diners?|of us|kisi\w*|arkadas\w*)\b"
)
_PAYMENT_TR = re.compile(
    rf"\b(?:(?P<who>[^\W\d_]+) )?(?P<amount>{AMOUNT})\s*(?:{CURRENCY})?\s*(?P<verb>odedi[m]?|verdi[m]?)\b"
    r"|\b(?P<none>[^\W\d_]+) (?:hic(?:bir sey|bir ucret| para)? )?(?:odemedi[m]?|vermedi[m]?)\b"
)


def _payee(name: str) -> str:
    if name == "you":
        return "sana"
    vowel = next((c for c in reversed(name.lower()) if c in "aeıioöuü"), "e")
    buffer = "y" if name[-1].lower() in "aeıioöuü" else ""
    return name + "'" + buffer + ("a" if vowel in "aıou" else "e")


def split_bill(prompt: str) -> Calculation | None:
    """Balance transfers in integer kuruş, then replay the proposed payments."""
    text = fold(prompt.replace("’", "'"))
    if not (re.search(r"\b(?:equally|evenly|equal shares|esit\w*)\b", text)
            and re.search(r"\b(?:owe\w*|who pays|kim kime|borc\w*|kim ne kadar)\b", text)
            and re.search(r"\b(?:bill|cost|hesap|toplam|tutar\w*)\b", text)):
        return None
    tr = bool(re.search(r"\b(?:kim|borc\w*)\b", text))
    missing = TurnFailure(FailureKind.MISSING,
                          "Toplam hesap ve herkesin tek tek ödediği tutarlar nedir?" if tr else
                          "What was the total bill and how much did each person pay?")
    totals = _TOTAL.findall(text)
    if len(totals) != 1 or len(text) != len(prompt) or re.search(r"[$€£]|\b(?:usd|eur|gbp)\b", text):
        raise missing
    total = kurus(totals[0])
    paid = {}
    for match in (_PAYMENT_TR if tr else _PAYMENT).finditer(text):
        amount = match["amount"]
        actor = "none" if tr and amount is None else "who"
        start, end = match.span(actor)
        name = prompt[start:end] if start >= 0 else ""
        if fold(name) == ("ben" if tr else "i") or (tr and match[0].endswith("m")):
            name = "you"
        if not name or fold(name) in {fold(key) for key in paid} or len(name) > 48:
            raise missing
        paid[name] = 0 if amount in (None, "nothing", "zero") else kurus(amount)

    count = len(paid)
    if not 2 <= count <= 12 or not total or sum(paid.values()) != total:
        raise missing
    for number, group in _PARTICIPANTS.findall(text):
        expected = int(number) if number.isdigit() else _COUNTS[number]
        if group.startswith(("friend", "arkadas")) and "you" in paid:
            expected += 1
        if expected != count:
            raise missing
    share, remainder = divmod(total, count)
    if remainder:
        raise TurnFailure(FailureKind.AMBIGUOUS, "Artan kuruşları kim ödesin?" if tr else
                          "Who should pay the remaining fraction of the split?")
    costs = paid.copy()
    instructions = []
    for debtor in paid:
        for creditor in paid:
            amount = min(share - costs[debtor], costs[creditor] - share)
            if amount <= 0:
                continue
            costs[debtor] += amount
            costs[creditor] -= amount
            value = money(amount, tr)
            if tr:
                who, verb = ("Sen", "ödemelisin") if debtor == "you" else (debtor, "ödemeli")
                instructions.append(f"{who} {_payee(creditor)} {value} {verb}.")
            else:
                who = "You pay" if debtor == "you" else f"{debtor} pays"
                instructions.append(f"{who} {creditor} {value}.")
    if set(costs.values()) != {share}:
        raise missing
    headline = ("Kişi başı " if tr else "Each person's share is ") + money(share, tr) + "."
    if not instructions:
        instructions.append("Kimsenin borcu yok." if tr else "Nobody owes anything.")
    return Calculation(" ".join([headline, *instructions]),
                       (money(total, tr), *(f"{k} {money(v, tr)}" for k, v in paid.items())),
                       (f"{money(total, tr)} ÷ {count}", "Balance payments"))


_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:.]([0-5]\d)(?!\d)")
_DURATION = re.compile(r"\b([0-9]{1,3})(?:\s*|-)(?:minutes?|mins?|dakika\w*|dk)\b")


def _clock(minutes: int) -> str:
    return "%02d:%02d" % divmod(minutes, 60)


def latest_bus(prompt: str) -> Calculation | None:
    text = fold(prompt)
    if not (re.search(r"\b(?:buses|bus|otobus\w*)\b", text)
            and re.search(r"\b(?:latest|last|en gec|son)\b", text) and _CLOCK.search(text)):
        return None
    tr = "otobus" in text
    missing = TurnFailure(FailureKind.MISSING,
                          "Başlangıç saati, erken varış süresi, yol ve yürüyüş süreleri ile sefer saatleri nedir?"
                          if tr else "What are the start time, early arrival margin, ride and walk times and departures?")
    events, departures = [], []
    for sentence in re.split(r"[?!;\n]|\.(?!\d)", text):
        times = [int(h) * 60 + int(m) for h, m in _CLOCK.findall(sentence)]
        if not times:
            continue
        if re.search(r"\b(?:exam|class|lesson|meeting|appointment|test|sinav\w*|ders\w*|toplanti\w*|randevu\w*)\b", sentence):
            events.extend(times)
        elif re.search(r"\b(?:buses|bus|departures?|otobus\w*|sefer\w*|kalkis\w*)\b", sentence):
            departures.extend(times)
        else:
            raise missing
    # Bind each duration to its own activity. A number elsewhere in the
    # story cannot stand in for an unspecified ride or walk.
    durations: dict[str, int] = {}
    for clause in re.split(r"[?!;\n]|[.,](?!\d)|\b(?:and|ve)\b", text):
        for match in _DURATION.finditer(clause):
            if re.match(r"\s+(?:before|early|ahead|once|erken)\b", clause[match.end():]):
                kind = "margin"
            elif re.search(r"\b(?:walk\w*|on foot|yuru\w*|yaya)\b", clause):
                kind = "walk"
            elif re.search(r"\b(?:bus|ride|trip|otobus\w*|yolculuk\w*|yolculug\w*)\b", clause):
                kind = "ride"
            else:
                raise missing
            if kind in durations:
                raise missing
            durations[kind] = int(match[1])
    if (len(events) != 1 or not departures or set(durations) != {"margin", "walk", "ride"}
            or len(re.findall(r"\b\d+[:.]\d+\b", text)) != len(events) + len(departures)
            or re.search(r"\b(?:am|pm|about|approximately|yaklasik)\b|[+-]\s*\d", text)
            or re.search(r"\d,\d+(?:\s*|-)(?:minutes?|mins?|dakika\w*|dk)\b", text)):
        raise missing
    advance = durations["margin"]
    deadline = events[0] - advance
    trip = durations["ride"] + durations["walk"]
    feasible = [d for d in departures if d + trip <= deadline]
    if not feasible:
        answer = ("Bu otobüslerin hiçbiri zamanında yetişmiyor." if tr
                  else "None of the listed buses arrives in time.")
    else:
        last = max(feasible)
        departure, arrival = _clock(last), _clock(last + trip)
        if tr:
            answer = (f"En geç {departure} otobüsüne binmelisin. {arrival} saatinde varırsın. "
                      f"En geç {_clock(deadline)} saatinde orada olmalısın.")
        else:
            answer = (f"Take the {departure} bus. You arrive at {arrival}, "
                      f"with a latest acceptable arrival of {_clock(deadline)}.")
    return Calculation(answer, (_clock(events[0]), *(_clock(t) for t in departures),
                                *(f"{v} min" for v in durations.values())),
                       (f"{_clock(events[0])} − {advance} min",
                        f"{durations['ride']} + {durations['walk']} min"))


def daily_budget(prompt: str, ledger: Callable[[], dict[str, str]]) -> Calculation | None:
    """Only do arithmetic when every mentioned bill has an eligible amount."""
    text = fold(prompt)
    if not (re.search(r"\b(?:daily|per day|each day|a day|gunluk|gunde)\b", text)
            and re.search(r"\b(?:sav(?:e|ing)\w*|set aside|biriktir\w*|tasarruf\w*)\b", text)
            and re.search(r"\b(?:budget|spend\w*|harca\w*|butce\w*)\b", text)):
        return None
    tr = bool(re.search(r"\b(?:gunluk|gunde)\b", text))
    days = re.findall(r"\b([0-9]{1,2})(?:-|\s+)(?:days?|gun(?:luk)?)\b", text)
    targets = TL.findall(text)
    if (len(targets) != 1 or len(days) != 1 or not 1 <= int(days[0]) <= 31
            or re.search(r"[+−-]\s*\d|\b(?:daily savings|weekly|annual|yearly|yillik|haftalik)\b", text)):
        raise TurnFailure(FailureKind.MISSING, "Kaç gün için ne kadar biriktirmek istiyorsun?" if tr
                          else "How many days and how much should I set aside for savings?")
    amounts = ledger()
    if not amounts.get("income") or len(amounts) < 2:
        raise TurnFailure(FailureKind.MISSING, "Aylık gelirin ve sabit giderlerinin tutarları nedir?" if tr
                          else "What are your monthly income and fixed expenses?")
    for key, value in amounts.items():
        if not value:
            raise TurnFailure(FailureKind.MISSING, missing_amount(key, tr))
    income = int(amounts["income"])
    expenses = sum(int(value) for key, value in amounts.items() if key != "income")
    savings, count = kurus(targets[0]), int(days[0])
    available = income - expenses - savings
    balance = f"{money(income, tr)} − {money(expenses, tr)} − {money(savings, tr)} = {money(available, tr)}"
    if available < 0:
        answer = ("Bu hedef için bütçen yetersiz. " if tr else "The savings target exceeds your budget. ") + balance
    else:
        cap, remainder = divmod(available, count)
        average = money(cap + int(2 * remainder >= count), tr)
        answer = (f"Giderler ve birikimden sonra kalan tutar {balance}. "
                  f"{count} gün için günlük ortalama {average}." if tr else
                  f"After fixed costs and savings, you have {balance}. "
                  f"The daily average over {count} days is {average}.")
        if remainder:
            limit = money(cap, tr, precision=True)
            answer += (f" Her gün aynı üst sınırı kullanırsan {limit} harcayabilirsin." if tr
                       else f" For a strict equal daily cap, use {limit}.")
    inputs = [f"{CHARGES[key][int(tr)]} {money(int(value), tr)}" for key, value in amounts.items()]
    inputs.extend((("Birikim " if tr else "Savings ") + money(savings, tr),
                   f"{count} gün" if tr else f"{count} days"))
    return Calculation(answer, tuple(inputs), (balance, f"÷ {count}") if available >= 0 else (balance,))


def identify_choice(prompt: str) -> str | None:
    """A random choice is knowable only if a distinguishing observation follows."""
    if len(prompt) > 2048:
        return None
    text = fold(prompt)
    if re.search(
        r"\b(?:according to|(?:in|from) (?:my|the) notes|selected (?:source\w*|document\w*|files?)|"
        r"notlarimda|belgelerimde|kaynak\w*|secili|search|sources?)\b", text,
    ):
        return None
    tr = bool(re.search(r"\b(?:hangi\w*|ne)\b.{0,60}\b(?:sectim|aldim|cektim)\b", text))
    if not tr and not re.search(
        r"\b(?:which|what)\b.{0,60}\b(?:did i (?:pick|take|choose|select|draw|grab)|have i (?:picked|chosen|taken))\b", text,
    ):
        return None
    if not re.search(
        r"\b(?:random\w*|at random|without (?:looking|checking|opening)|blindly|"
        r"label(?:led|ed)?|marked|rastgele|gelisiguzel|bakmadan|kontrol etmeden|etiketli)\b", text,
    ):
        return None

    possibilities: dict[str, set[str]] = {}
    observed: set[str] = set()
    for clause in re.split(r"[.!;\n]|(?<=\?)", prompt):
        clause = clause.strip()
        normalized = fold(clause)
        if (len(clause) != len(normalized) or "?" in clause or re.search(
            r"\b(?:maybe|perhaps|probably|if|assume|suppose|belki|galiba|sanirim|eger|mi|mu)\b", normalized,
        )):
            continue
        if tr:
            entry = re.fullmatch(r"(\w+) etiketli \w+ (.{1,80}) var", normalized)
            selected = (re.fullmatch(r"(\w+) etiketli \w+ (?:sectim|aldim|cektim)", normalized)
                        or re.fullmatch(r"(?:uzerinde|etiketinde) (\w+) yaziyor", normalized))
        else:
            entry = re.fullmatch(
                r"(?:the )?(?:\w+ ){1,3}(?:labelled|labeled|marked) (\w+) "
                r"((?:holds|contains|opens|has|stores) [\w' -]{1,80})", normalized,
            )
            selected = re.fullmatch(
                r"(?:i (?:picked|took|chose|selected|drew) (?:\w+ ){1,4}(?:labelled|labeled|marked|with (?:the )?label)|"
                r"(?:it|(?:the|its) label) (?:reads|says|is)) (\w+)", normalized,
            )
        if entry:
            possibilities.setdefault(entry[1], set()).add(clause[slice(*entry.span(2))])
        if selected:
            observed.add(selected[1])
    if len(observed) == 1:
        label = next(iter(observed))
        descriptions = possibilities.get(label, set())
        if len(descriptions) == 1:
            description = next(iter(descriptions))
            return f"Seçtiğin nesnede {description} var." if tr else f"The one you picked {description}."
    if tr:
        return "Bu bilgilerle hangisini seçtiğin belirlenemez. Ayırt edici bir işaret veya içeriği görmen gerekir."
    return "I can't determine which one you picked. You'd need to check its contents or a distinguishing mark."
