"""Word forms in English and Turkish diary annotations.

These are lexical categories only. Neither the scope of a clause nor the
record it describes can be inferred from a word's presence. In particular,
do not add negative verbs to the search aliases for completed activities.
"""

from __future__ import annotations

import re

from lynx_core.document_search import record_word


# Keep agreement on the original word, even when it also names an activity.
# Passive/impersonal forms (yapılmadı, gerçekleşmedi) have no personal ending.
NEGATIVE_PAST = re.compile(
    r"\b(yuru|kos|yuz|sur|yap|git|gid|cik|katil|gerceklestir|tamamla|bitir|et|ed|bin|gel)"
    r"(?:y?[ae])?m[ae](?:di|mis)(m|n|k|niz|ler|lar|im|iz|tim|tik|sin|siniz)?\b"
)
_VERBS = {"yuru": "walking", "kos": "running", "yuz": "swimming", "sur": "driving"}
# Preserve contrasts hidden by the broader Actor.OTHER category.
PERSONAL_FORMS = {
    "he": "he", "his": "he", "she": "she", "her": "she", "they": "they", "their": "they",
    "you": "you", "your": "you",
}
_NOUNS = {
    word: activity
    for activity, forms in (
        ("walking", "yuruyuse yuruyusune yuruyusume yuruyusunun yuruyusleri yuruyuslerini yurumeyi yurumeye"),
        ("running", "kosuyu kosuya kosusuna kosuma kosusunun"),
        ("swimming", "yuzmeyi yuzmeye yuzmesini yuzmesine yuzmemi yuzmemize yuzus yuzusu yuzusunu"),
        ("driving", "suruse surusune surusume surusunun"),
        ("cycling", "bisikleti bisiklete"),
        ("skating", "skate"),
        ("sailing", "sail"),
    )
    for word in forms.split()
}


def change_word(word: str) -> str:
    """Canonical label for a single folded word, without losing source offsets."""
    if negative := NEGATIVE_PAST.fullmatch(word):
        return _VERBS.get(negative[1], word)
    return _NOUNS.get(word, record_word(word))


EVENT_NOUN = re.compile(
    r"\b(?:meetings?|appointments?|bus(?:es)?|trains?|flights?|classes|class|concerts?|"
    r"lessons?|calls?|reservations?|conferences?|interviews?|tickets?|bookings?|"
    r"trams?|ferr(?:y|ies)|dinners?|parties|homework|laundry|shopping|equipment|"
    r"toplanti\w*|randevu\w*|otobus\w*|tren(?:i|im(?:iz)?i?|in|ini|ler\w*)?|ders\w*|konser\w*|"
    r"rezervasyon\w*|bilet\w*|gorusme\w*|odev\w*|alisveris\w*)\b"
)
# Activity names can be attributive in an equipment noun, including
# after an otherwise relevant verb ("didn't take my walking shoes").
EQUIPMENT = re.compile(
    r"\b(?:(?:walking|running|hiking|cycling|swimming|swim) (?:shoes|boots|goggles|kit|gear)|"
    r"(?:yuruyus|kosu|yuzme|bisiklet) (?:ayakkabi\w*|gozlug\w*|ekipman\w*))\b"
)
ENTRY_NOUN = re.compile(
    r"\b(?:entr(?:y|ies)|records?|rows?|readings?|measurements?|values?|logs?|"
    r"kay(?:it|d)\w*|satir\w*|olcum\w*|deger\w*|giris\w*)\b"
)
# Remove a denied omission before interpreting its embedded verb. The
# rest of the line can still contain a separate objection or a correction.
RETAIN_ENTRY = re.compile(
    r"\b(?:(?:do not|don't|never) (?:ignore|omit|exclude|leave out|disregard)|"
    r"(?:is|was|has|were)(?:n't| not) (?:been )?(?:excluded|omitted|ignored)|"
    r"(?:not|isn't|wasn't) the same (?=walk|run|measurement|reading|entry|record|weighing))\b"
)
# Equal measured values on two different days remain independent.
# These forms instead question the identity of the recorded event.
REPEATED_ENTRY = re.compile(
    r"\b(?:same (?:walk|run|ride|swim|trip|workout|entry|record|measurement|reading|weighing|weight)"
    r"(?: (?:as|again|twice)|(?=[.!?;]?$))|(?:repeat of|repeats) (?:[a-z']+ ){0,3}"
    r"(?:walk|run|ride|swim|trip|entry|measurement|record|reading|weighing)|"
    r"ayni (?:kay(?:it|d)\w*|olcum\w*|yuruyus\w*|kosu\w*|tartim\w*|agirlig\w*) "
    r"(?:(?:bir|ikinci) (?:kez|kere|defa)(?: daha)?|tekrar|yeniden)|"
    r"ile ayni (?:yuruyus|kosu|olcum|kayit|tartim)|(?:kayit|olcum|tartim) (?:\w+ ){0,4}ile ayni)\b"
)
ORDINAL = re.compile(r"\b(?:first|second|third|earlier|previous|ilk|ikinci|ucuncu|onceki|\d+(?:st|nd|rd|th))\b")
DEFECT = re.compile(
    r"\b(?:duplicat(?:e[ds]?|ion)|invalid(?:ated)?|incorrect(?:ly)?|wrong(?:ly)?|erroneous(?:ly)?|"
    r"(?:not|isn't|wasn't|no longer) (?:valid|correct)|double[- ]entry|"
    r"mistake(?:n(?:ly)?)?|repeated|twice|(?:in )?error|by accident|unintentional|accidental|"
    r"mukerrer\w*|hata(?:li\w*|si)?|yanlis\w*|gecersiz\w*|yinelen\w*|tekrarla\w*|"
    r"kopya(?:landi)?|iki (?:kez|defa|kere)|sehven|(?:gecerli|dogru) degil)\b"
)
NEGATED_DUPLICATE = re.compile(
    r"\b(?:(?:not|isn't|wasn't|weren't) (?:a )?duplicate[d]?|no duplicates?|mukerrer degil)\b"
)

# A result conjunction introduces the consequence. In "X, so I cancelled"
# a noun in X cannot supply the object of "cancelled".
CONSEQUENCE = re.compile(r"\b(?:so|therefore|hence|which meant|bu nedenle|bu yuzden|dolayisiyla)\b")
# Clause markers may occur on either side of a predicate. Turkish
# postpositions typically close a subordinate clause instead of opening it.
CONNECTIVE = re.compile(
    r"\b(?:after|before|when|while|once|because|since|as soon as|due to|owing to|"
    r"on account of|following|as a result of|"
    r"to catch|in order to|as (?=(?:i|we|he|she|they|the|my|our) )|"
    rf"cunku|zira)\b|{CONSEQUENCE.pattern}"
)
POSTPOSITION = re.compile(
    r"\b(?:icin|nedeniyle|sebebiyle|yuzunden|dolayi|sonra|ardindan|[a-z]{2,}(?:inca|ince))\b"
)
CONDITION = re.compile(
    r"\b(?:(?:yogun|kotu|siddetli) )?(?:yagmur|kar|sis|dolu|hava(?: sartlari| kosullari)?|"
    r"hastalik|firtina|trafik|rahatsizlik)(?:dan|den|tan|ten)?\b"
)
INCIDENT = re.compile(
    r"\b(?:miss(?:ed|ing)|late|delay(?:ed)?|overran|overrun|ran (?:long|over)|"
    r"kacir\w*|gecik\w*|gec kal\w*|uzadi\w*|sark\w*|rotar\w*)\b"
)
