"""Explicit recurring amounts, normalized to integer kuruş for storage and arithmetic."""

from __future__ import annotations

import re

from lynx_core.text_normalization import fold

# In a TL amount, a group of three is thousands, a group of one or two
# decimal digits is kuruş. Never apply this convention to general math.
AMOUNT = r"(?:[0-9]{1,3}(?:,[0-9]{3}){1,3}|[0-9]{1,3}(?:\.[0-9]{3}){1,3}|[0-9]{1,12})(?:[.,][0-9]{1,2})?(?!\d|[.,]\d)"
CURRENCY = r"(?:tl\b|try\b|lira\w*|₺)"


def kurus(number: str) -> int:
    fractional = re.search(r"[.,]([0-9]{1,2})$", number)
    whole = number[:fractional.start()] if fractional else number
    return 100 * int(whole.replace(",", "").replace(".", "")) + (
        int(fractional[1].ljust(2, "0")) if fractional else 0
    )


def money(value: int, tr: bool, *, precision: bool = False) -> str:
    whole, decimal = divmod(abs(value), 100)
    part = ("," if tr else ".") + f"{decimal:02}" if decimal or precision else ""
    return f"{'-' if value < 0 else ''}{whole}{part} TL"


# Keep a missing amount distinct from an explicit zero.
CHARGES = {
    "income": ("income", "gelir", r"allowance|income|salary|stipend|scholarship|harclik\w*|harclig\w*|burs(?:um)?|maasim|gelirim"),
    "housing": ("housing fee", "kira veya yurt ücreti", r"rent|dorm(?:itory)?|housing|yurt\w*|yurd\w*|kira\w*"),
    "internet": ("internet bill", "internet faturası", r"internet|broadband|wi-fi|wifi"),
    "phone": ("phone bill", "telefon faturası", r"phone|mobile|cellphone|telefon\w*"),
    "electricity": ("electricity bill", "elektrik faturası", r"electricity|elektrik"),
    "water": ("water bill", "su faturası", r"water|su"),
    "transport": ("transport fee", "ulaşım", r"transport(?:ation)?|ulasim"),
    "membership": ("membership fee", "üyelik ücreti", r"membership|uyeli[kg]\w*|abonelik\w*"),
    "gas": ("gas bill", "doğalgaz faturası", r"gas|dogalgaz"),
}
_LABEL = re.compile(r"\b(?:" + "|".join(f"(?P<{k}>{v[2]})" for k, v in CHARGES.items()) + r")\b")
CHARGES["extra"] = ("additional bill", "diğer gider", "")
_PERSONAL = re.compile(
    r"\b(?:my|i (?:also )?(?:get|receive|earn|pay|have)|aylik|ayda|her ay|harcligim|bursum|maasim|gelirim|"
    r"kiram|ucretim|faturam|giderim|oduyorum)\b"
)
_RECURRING = re.compile(
    r"\b(?:monthly|per month|each month|a month|bill|rent|fee|aylik|ayda|her ay|"
    r"faturam|kir[a-z]*|ucretim|maasim|bursum|gelirim|harcligim|oduyorum)\b"
)
_UNCERTAIN = re.compile(
    r"\b(?:not|about|roughly|approximately|maybe|might|varies|degis\w*|yaklasik|belki|"
    r"tahmin\w*|degil\w*|haftalik|daily|weekly|per (?:week|day)|annual\w*|yearly|yillik)\b"
)
_FOREIGN = re.compile(
    r"\b(?:\w+['’]s|his|her(?! ay\b)|their|he|she|they|someone|onun|annemin|babamin|arkadasimin|"
    r"kardesimin|esimin|baskasinin|komsumun|birinin)\b"
)
_UNSPECIFIED = re.compile(r"\b(?:fees?|bills?|expenses?|costs?|giderim|masrafim|faturam)\b")
TL = re.compile(rf"(?<![\d.,+-])({AMOUNT})\s*{CURRENCY}")


def monthly_items(text: str) -> dict[str, str]:
    """Only the amount in the same clause can fill the corresponding slot."""
    text = fold(text)
    if len(text) > 8192 or not _RECURRING.search(text) or not _PERSONAL.search(text):
        return {}
    items: dict[str, str] = {}
    for sentence in re.split(r"\.(?!\d)|[;!\n]", text):
        if re.search(r'["?]|(?:\b(?:if|would|suppose|example|eger|olsaydi|what|ne kadar|ornek)\b)', sentence):
            continue
        personal = recurring = False
        for clause in re.split(r",(?=\s)|\b(?:and|ve)\b", sentence):
            if _FOREIGN.search(clause):
                personal = recurring = False
                continue
            personal |= bool(_PERSONAL.search(clause))
            recurring |= bool(_RECURRING.search(clause))
            shared = "income" in items and (recurring or "," in sentence)
            if not (personal and recurring or shared):
                continue
            labels = [m.lastgroup for m in _LABEL.finditer(clause)]
            amounts = TL.findall(clause)
            if not labels and _UNSPECIFIED.search(clause):
                # An unclassified bill must not silently disappear from a total.
                items["extra"] = ""
            certain = (len(labels) == len(amounts) == 1 and not _UNCERTAIN.search(clause)
                       and not re.search(r"[+−-]\s*\d", clause))
            for key in labels:
                value = str(kurus(amounts[0])) if certain else ""
                items[key] = value if items.get(key, value) == value else ""
    return items


def missing_amount(key: str, turkish: bool) -> str:
    label = CHARGES[key][int(turkish)]
    if turkish:
        return f"Aylık {label} tutarı nedir?"
    return f"How much is your monthly {label}?"


def acknowledge_amounts(text: str) -> tuple[str, bool] | None:
    """Do not volunteer an unrequested budget, especially with an incomplete bill."""
    if "?" in text:
        return None
    items = monthly_items(text)
    if not items or len(items) == 1 and not TL.search(fold(text)):
        return None
    turkish = bool(re.search(r"\b(?:aylik|ayda|her ay|gelirim|oduyorum|faturam|kiram|ucretim|harcligim|bursum)\b", fold(text)))
    for key, amount in items.items():
        if not amount:
            return missing_amount(key, turkish), True
    return ("Bu aylık tutarları bütçe hesabında kullanabilirim." if turkish else
            "I can use these monthly amounts when you ask about your budget."), False


def statement(key: str, value: str) -> str:
    amount = money(int(value), False) if value else "unspecified"
    return f"My monthly {CHARGES[key][0]} is {amount}."
