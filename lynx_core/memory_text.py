"""Small, language-independent index with English and Turkish recall vocabulary."""

from __future__ import annotations

import re
import unicodedata


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


_GROUPS = {
    "name": "named names called isim ismi ismin ismini ismim ismiydi ad adi adin adini adim adiydi",
    "father": "dad daddy father fathers baba babam babamin babami babama babasi babasinin",
    "mother": "mom mum mothers anne annem annemin annemi anneme annesi annesinin",
    "cat": "cats kitty kitten kedi kedim kedimi kedime kedimin kedisi kedisinin kediler kedilerim",
    "dog": "dogs puppy kopek kopegim kopegimin kopegi kopeginin kopegimi",
    "pet": "pets hayvan hayvanim hayvanimin hayvanlarim",
    "brother": "brothers abi abim abimin agabeyim",
    "sister": "sisters abla ablam ablamin",
    "family": "aile ailem ailemi ailemin",
    "project": "projects proje projem projemi projemin projelerim",
    "preference": "preferences tercihlerim tercihim tercih",
    "favorite": "favourite favorites favourites favori favorim",
    "like": "likes love loves prefer prefers liked seviyorum severim sevdigim sevdigi",
    "color": "colour colors colours renk rengi rengim",
    "live": "lives location yasiyorum yasiyor yasadigim oturuyorum",
    "city": "sehir sehirde sehrim",
    "work": "works job meslek meslegim isimdir calisiyorum",
    "parent": "parents ebeveyn ebeveynlerim",
    "food": "foods yemek yemegi yemekler",
    "coffee": "kahve kahveyi",
    "tea": "cay cayi",
    "music": "muzik muzigi",
    "book": "books kitap kitabi",
    "birthday": "dogumgunu birthdays",
    "age": "old yas yasi yasim yasinda yasindayim",
}
_ALIASES = {word: key for key, words in _GROUPS.items() for word in words.split()}
_STOP = set(
    """
a am an and are as at be been but by can could did do does for from had has have he
her his how i if in is it just me my of on or our she so that the their there they this to
was we what when where which who why will with you your user users s m ve re would
about again any tell know remember remind please actually now information something
anything more give said say
ben benim bana beni biz bizim sen senin kullanici kullanicinin mi mu ne nedir neydi
kim kimdir kimdi hangi nerede nasil kac var bir ve ile soyler misin musun
hatirla hatirliyor lutfen hakkinda evcil en
""".split()
)
RELATIVES = {"mother", "father", "sister", "brother"}
PETS = {"cat", "dog"}
ENTITIES = RELATIVES | PETS | {"pet", "parent"}
SUBJECTS = {"pet": PETS, "parent": {"mother", "father"}, "family": RELATIVES | PETS}
CATEGORIES = {
    "family": "family",
    "project": "project",
    "preference": "preference",
    "technical": "technical_context",
    "identity": "identity",
}


def tokenize(text: str) -> list[str]:
    normalized = fold(text)
    words = re.findall(r"[^\W_]+", normalized)
    terms = [_ALIASES.get(word, word) for word in words if word not in _STOP]
    if "name" in terms and not (set(terms) & ENTITIES):
        if re.search(r"\b(my name|user['’]?s name|adim|ismim)\b", normalized):
            terms.append("identity")
    if re.search(r"\b(who am i|ben kimim)\b", normalized):
        terms.append("identity")
    return terms


def fact_key(text: str) -> str | None:
    """Group only likely single-valued claims, leaving general preferences plural."""
    words = set(tokenize(text))
    entities = words & ENTITIES
    if "name" in words:
        if len(entities) == 1:
            entity = next(iter(entities))
            # Two pets or a relative's pet are not a single identity.
            if not re.search(r"\b(cats|dogs|other|second|another|ikinci|diger)\b", fold(text)):
                return entity + ".name"
        elif "identity" in words and not entities:
            return "identity.name"
    if not entities:
        if {"favorite", "color"} <= words:
            return "identity.favorite_color"
        if "live" in words and re.search(r"\b(lives? in|yasiyorum|yasiyor)\b", fold(text)):
            return "identity.residence"
    return None


def index_terms(text: str, category: str | None) -> set[str]:
    terms = set(tokenize(text))
    if category:
        terms.add("category:" + fold(category))
    return terms


def lookup_terms(words: set[str]) -> set[str]:
    terms = words.copy()
    for term in words:
        terms.update(SUBJECTS.get(term, ()))
        if term in CATEGORIES:
            terms.add("category:" + CATEGORIES[term])
    return terms
