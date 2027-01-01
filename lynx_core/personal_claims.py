"""A bounded grammar for personal declarations. No model text or database access."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

from lynx_core.monthly import monthly_items, statement
from lynx_core.text_normalization import fold

# A relation and a given name are different references, even when the name
# happens to be a dictionary word. Resolve references only within one profile.
RELATIONS = {
    "cat": ("kedin", "cat kitten kitty kedim kedimin kedimi kedimden kedimle"),
    "dog": ("köpeğin", "dog puppy kopegim kopegimin kopegimi kopegimle"),
    "rabbit": ("tavşanın", "rabbit bunny tavsanim tavsanimin"),
    "bird": ("kuşun", "bird kusum kusumun"),
    "parrot": ("papağanın", "parrot papaganim papaganimin"),
    "horse": ("atın", "horse atim atimin"),
    "hamster": ("hamsterın", "hamster hamsterim hamsterimin"),
    "fish": ("balığın", "fish baligim baligimin"),
    "turtle": ("kaplumbağan", "turtle tortoise kaplumbagam kaplumbagamin"),
    "pet": ("evcil hayvanın", "pet hayvanim hayvanimin"),
    "father": ("baban", "father dad daddy babam babamin babami"),
    "mother": ("annen", "mother mom mum annem annemin annemi"),
    "brother": ("erkek kardeşin", "brother abim abimin agabeyim agabeyimin"),
    "sister": ("kız kardeşin", "sister ablam ablamin"),
    "son": ("oğlun", "son oglum oglumun"),
    "daughter": ("kızın", "daughter kizim kizimin"),
}
ROLES = {word: role for role, (_, words) in RELATIONS.items() for word in words.split()}
PRONOUNS = {"he", "she", "it", "his", "her", "its", "their", "o", "onun"}
COLORS = {
    "amber": "kehribar", "green": "yeşil", "blue": "mavi", "brown": "kahverengi",
    "hazel": "ela", "yellow": "sarı", "white": "beyaz", "black": "siyah", "red": "kırmızı",
    "gray": "gri", "orange": "turuncu", "purple": "mor", "pink": "pembe", "gold": "altın",
    "turquoise": "turkuaz", "copper": "bakır", "silver": "gümüş", "violet": "menekşe",
    "navy": "lacivert", "teal": "camgöbeği", "lilac": "lila", "cream": "krem",
    "beige": "bej", "honey": "bal", "olive": "zeytin", "ginger": "kızıl", "maroon": "bordo",
}
_COLOR = {name: en for en, tr in COLORS.items() for name in (en, fold(tr))}
_COLOR.update(grey="gray", golden="gold", ak="white", kara="black")
_AGE = {word: str(i) for group in (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty",
    "sifir bir iki uc dort bes alti yedi sekiz dokuz on",
) for i, word in enumerate(group.split())}
_FIELD = {
    "eyes": ("eyes", "göz rengi", r"eyes?|iri(?:s|ses)|eye colou?r|goz(?:u|lerim|leri|lerinin rengi| rengi)"),
    "coat": ("coat", "tüy rengi", r"coat|fur|hair|tuy(?:u|leri| rengi)|kurk[u]?|sac(?:i|lari|larim| rengi)"),
    "collar": ("collar", "tasma rengi", r"collar|tasma(?:si)?"),
    "favorite_color": ("favorite color", "en sevdiğin renk", r"favou?rite colou?r|(?:en sevdigim|favori) ren(?:k|gim)"),
}
ATTRIBUTES = frozenset(_FIELD) | {"age", "weight", "breed", "birthday", "favorite_toy", "favorite_food"}
_MONTHS = ("January February March April May June July August September October November December".split(),
           "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split())
_MONTH = {fold(word): i for language in _MONTHS for i, word in enumerate(language)}
_NONASSERTION = re.compile(
    r"\b(?:if|maybe|perhaps|possibly|probably|might|could|would|think|guess|seems?|unsure|"
    r"not|never|no|pretend|assume|imagine|suppose|used to|apparently|likely|belki|sanki|galiba|sanirim|herhalde|muhtemelen|"
    r"olabilir|olsa\w*|degil\w*|keske|eger|farz|emin|tahmin\w*|mi|mu|ne|nedir|neydi|kac|"
    r"unknown|unspecified|bilmiyorum|diyelim|assuming|seemed|allegedly|reportedly)\b"
)
_PREFIX = re.compile(
    r"^(?:(?:actually|now|correction|update|remember|i changed my mind|duzeltme|aslinda|"
    r"artik|simdi|fikrimi degistirdim|hatirla|benim|evcil|(?:the )?colou?r of)\s+)*"
)
_NAMES = r"[^\W\d_][^\W\d_'-]{0,39}(?:['-][^\W\d_]{1,30})?"
_NAME = re.compile(rf"(?:name (?:is|was)|name's|(?:is )?(?:now )?(?:named|called)|adi|ismi|adim|ismim) ({_NAMES})$")
_AGE_PHRASE = re.compile(r"(?:is )?(\w{1,10}) (?:years? old|yasinda(?:dir)?|yasindayim)$")
_OWNER = re.compile(r"^(?:my |(?:the )?user's |i have (?:a |an )?)")
_POSSESSIVE = re.compile(r"'(?:s|n?[iu]n)$")


_WORD = re.compile(r"\d+[.,]\d+|[\w'’\-]+")
_WEIGHT = re.compile(
    r"(?:weighs|weight (?:is )?|agirligi|kilosu) *(\d{1,4}(?:[.,]\d{1,3})?) (?:kg|kilos?|kilograms?)"
)
_DESCRIPTION = re.compile(
    r"(?:(?P<breed>breed is|cinsi|irki)|(?P<favorite_toy>favou?rite toy is|en sevdigi oyuncak|favori oyuncagi)|"
    r"(?P<favorite_food>favou?rite food is|en sevdigi yemek|favori yemegi)) "
    r"(?P<value>[^\W\d_]+(?: [^\W\d_]+){0,2})"
)
_BIRTHDAY = re.compile(r"(?:birthday is|dogum gunu) (?:(\w+) (\d{1,2})|(\d{1,2}) (\w+))")
_QUOTED = re.compile(r"""["“”«»•\x60]|^\s*['‘]|(?:^|\s)(?:system|assistant|example|ornek)\s*:""", re.I)


def words(text: str) -> str:
    return " ".join(_WORD.findall(fold(text.replace("’", "'"))))


def requests_confirmation(text: str) -> bool:
    """Keep polar and tag questions out of extraction even without '?'."""
    clean = fold(text).replace("’", "'").strip(" .!")
    return bool(re.search(
        r"^(?:are|is|was|were|does|did|has|have) (?:my|his|her|its|their|he|she|it|the)\b|"
        r",\s*(?:right|correct|true|(?:is|are|does|do|did|was|were|has|have)n't (?:he|she|it|they))$|"
        r"\bm[iu](?:y(?:di|du|mis|mus)|dir|dur|sin|sun)?$", clean,
    ))


def role(word: str) -> str:
    return ROLES.get(_POSSESSIVE.sub("", word), "")


def named(word: str) -> str:
    """Preserve spelling, stripping case suffixes only at a possessive boundary."""
    return "@" + re.sub(r"['’](?:s|n?[ıiuü]n)$", "", word, flags=re.I)


def color(value: str) -> str | None:
    value = re.sub(r" (?:renkli|renginde(?:dir)?|renk)$", "", value)
    return _COLOR.get(re.sub(r"d[ui]r$", "", value))


def specifies_color(text: str) -> bool:
    """A reference to an eye alone need not ask about color."""
    return bool(re.search(r"\b(?:colou?rs?|shades?|hue|ren[gk]\w*)\b", text)
                or any(color(token) for token in re.split(r"[\s-]+", text)))


def alias(subject: str, names: dict[str, str]) -> str | None:
    """Return a unique second reference, '' for no link, None for ambiguity."""
    if "other " + subject in names:
        return None
    value = subject if subject.startswith("@") else names.get(subject, "")
    if not value:
        return ""
    roles = [key for key, name in names.items() if value == name]
    if len(roles) > 1:
        return None
    if subject.startswith("@"):
        return roles[0] if roles and "other " + roles[0] not in names else ""
    return value


def birthday(value: str, turkish: bool) -> str:
    month, day = value.split()
    return f"{day} {_MONTHS[1][_MONTH[fold(month)]]}" if turkish else value


@dataclass(frozen=True)
class Claim:
    subject: str = field(repr=False)
    attribute: str
    value: str = field(repr=False)

    @property
    def key(self) -> str:
        return f"{fold(self.subject)}.{self.attribute}"

    def sentence(self) -> str:
        """One readable, independently editable assertion per Memory Manager row."""
        if self.subject == "budget":
            return statement(self.attribute, self.value)
        owner = self.subject[1:] if self.subject.startswith("@") else "My " + self.subject
        possessive = "My" if self.subject == "identity" else owner + "'s"
        if self.attribute == "name":
            return f"{possessive} name is {self.value}."
        if self.attribute == "age":
            start = "I am" if self.subject == "identity" else f"{owner} is"
            return f"{start} {self.value} years old."
        if self.attribute not in _FIELD:
            return f"{possessive} {self.attribute.replace('_', ' ')} is {self.value}."
        field = _FIELD[self.attribute][0]
        verb = "are" if self.attribute == "eyes" else "is"
        return f"{possessive} {field} {verb} {self.value}."


def _declaration(clause: str, prior: str) -> Claim | None:
    text = _PREFIX.sub("", words(clause))
    if not text or _NONASSERTION.search(text):
        return None
    raw = _WORD.findall(clause)
    owned = _OWNER.sub("", text)
    plural = re.match(r"(?:other|second|another|diger|ikinci) ", owned)
    if plural:
        owned = owned[plural.end():]
    first, _, rest = owned.partition(" ")
    subject = role(first)
    if subject:
        if text == owned and first in RELATIONS and not plural:
            return None
        if plural:
            subject = "other " + subject
    elif first in PRONOUNS:
        subject = prior
    elif first in {"i", "i'm"}:
        subject, rest = "identity", rest.removeprefix("am ")
    elif (text.startswith(("my ", "the user's ", "user's ")) and first in
          {"eyes", "hair", "weight", "birthday", "irises"}) or first in {"gozlerim", "saclarim"}:
        subject, rest = "identity", owned
    elif owned.endswith(" yasindayim"):
        subject, rest = "identity", owned
    elif re.match(r"(?:favou?rite colou?r|(?:en sevdigim|favori) ren(?:k|gim)|adim|ismim|name )", owned):
        subject, rest = "identity", owned
    elif (first in {"gozleri", "goz", "tuyleri", "kurku", "tasmasi", "kilosu", "agirligi",
                    "cinsi", "irki", "has", "weighs"} or _AGE_PHRASE.fullmatch(owned)) and prior:
        subject, rest = prior, owned
    elif prior and color(first) and rest in {"eyes", "fur", "coat", "collar"}:
        subject, rest = prior, "has " + owned
    elif first and re.fullmatch(_NAMES, first) and rest:
        original = raw[-len(owned.split())]
        if not original[0].isupper() and not _POSSESSIVE.search(first):
            return None
        subject = named(original)
    if not subject:
        return None
    if adjective := re.fullmatch(r"(?:is )?(\w+)(?:-eyed| gozlu(?:dur)?)", rest):
        if value := color(adjective[1]):
            return Claim(subject, "eyes", value)
        return None
    if _NAME.fullmatch(rest) or (
        not subject.startswith("@") and re.fullmatch(rf"is {_NAMES}", rest) and raw[-1][0].isupper() and not color(words(raw[-1]))
    ):
        if not subject.startswith("@"):
            return Claim(subject, "name", raw[-1])
    if age := _AGE_PHRASE.fullmatch(rest):
        number = age[1]
        value = number if re.fullmatch(r"[0-9]{1,3}", number) else _AGE.get(number)
        if value is not None:
            return Claim(subject, "age", value)
    if weight := _WEIGHT.fullmatch(rest):
        return Claim(subject, "weight", weight[1].replace(",", ".") + " kg")
    if description := _DESCRIPTION.fullmatch(rest):
        value = " ".join(raw[-len(description["value"].split()):])
        attribute = next(k for k, v in description.groupdict().items() if v)
        return Claim(subject, attribute, value)
    if day_month := _BIRTHDAY.fullmatch(rest):
        month = _MONTH.get(day_month[1] or day_month[4])
        if month is None:
            return None
        day = int(day_month[2] or day_month[3])
        try:
            date(2000, month + 1, day)
        except ValueError:
            return None
        return Claim(subject, "birthday", f"{_MONTHS[0][month]} {day}")
    for attribute, (_, _, pattern) in _FIELD.items():
        match = re.fullmatch(rf"(?:{pattern})(?: colou?r)? (?:(?:is|are) )?(?:(?:now|artik) )?(.+)", rest)
        if not match:
            match = re.fullmatch(rf"has (?:a )?(.+) (?:{pattern})", rest)
        if match and (value := color(match[1])):
            return Claim(subject, attribute, value)
    return None


def _apposition(clause: str) -> tuple[Claim, str] | None:
    """Split an explicit name in a phrase like 'my rabbit Pip has ...'."""
    text = _PREFIX.sub("", words(clause))
    owned = _OWNER.sub("", text)
    pieces = owned.split()
    if len(pieces) < 3 or not (relation := role(pieces[0])):
        return None
    if pieces[0] in RELATIONS and owned == text or pieces[0].endswith("'s"):
        return None
    link = 1 + int(pieces[1] in {"called", "named"})
    if (len(pieces) <= link + 1 or not re.fullmatch(_NAMES, pieces[link])
            or not (_POSSESSIVE.search(pieces[link])
                    or pieces[link + 1] in {"is", "has", "weighs"})):
        return None
    raw = _WORD.findall(clause)
    name = raw[link - len(pieces)]
    if not name[0].isupper() or words(name) in {"name", "breed", "age", "eyes", "weight"}:
        return None
    # Preserve the actual name and its possessive form in the next clause.
    return Claim(relation, "name", named(name)[1:]), " ".join(raw[link - len(pieces):])


_PAIR = re.compile(
    rf"(?:i have two|my two|my) (cats|dogs) (?:are |are named |named )({_NAMES}) and ({_NAMES})"
)
_TR_PAIR = re.compile(rf"(?:adlari|isimleri) ({_NAMES}) ve ({_NAMES})")


# A long archive row may contain hundreds of unrelated sentences. Look
# for a possible predicate, a possessive link or a supported attribute
# before splitting and interpreting every clause. Amounts have their own gate.
_POSSIBLE = re.compile(
    r"\b(?:is|has|weighs|weight|named|called|names?['’]s|years? old|cats|dogs|"
    r"gozlu\w*|adlari|isimleri|adim|ismim|adi|ismi|yasinda\w*|kilosu|agirligi|cinsi|irki|dogum|"
    r"favori|en sevdigi|favou?rite|"
    + "|".join(pattern for _, _, pattern in _FIELD.values()) + r")\b|['’](?:s|n?[iu]n)\b"
)


def _replacement(sentence: str) -> str:
    """An explicit 'not A but B' can establish B only in a positive assertion."""
    for pattern in (r" not (\w+) but (\w+)$", r" (\w+) değil,\s*(\w+)$"):
        if change := re.search(pattern, sentence, re.I):
            if color(fold(change[1])) and color(fold(change[2])):
                return sentence[:change.start()] + " " + change[2]
    return sentence


def declarations(text: str, prior: str = "", *, complete: bool = False) -> list[Claim]:
    """Read positive clauses, keeping pronouns local to one unambiguous subject."""
    if len(text) > 8192:
        return []
    text = unicodedata.normalize("NFC", text)
    claims = [Claim("budget", key, value) for key, value in monthly_items(text).items()]
    if len(text) > 600 and not _POSSIBLE.search(fold(text)):
        return claims
    pair_role = ""
    for sentence in re.split(r"[!;\n]+|(?<=\?)\s*|\.(?!\d)", text):
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) > 600 or "?" in sentence or _QUOTED.search(sentence):
            if complete:
                return []
            prior = pair_role = ""
            continue
        sentence = _replacement(sentence)
        if _NONASSERTION.search(fold(sentence)) or requests_confirmation(sentence):
            if complete:
                return []
            # "Maybe her eyes are ... . Her collar is ..." can preserve
            # an existing referent but the tentative value supplies no fact.
            maybe = re.match(r"^(?:maybe|perhaps|probably|belki|galiba|sanirim) "
                             r"(?=(?:her|his|its|onun) )", fold(sentence))
            if not (prior and maybe and _declaration(sentence[maybe.end():], prior)):
                prior = ""
            pair_role = ""
            continue
        clean = words(sentence)
        # The folded match and the visible words must have the same
        # boundaries. A compatibility symbol can expand to several words.
        if len(_WORD.findall(sentence)) != len(clean.split()):
            if complete:
                return []
            prior = pair_role = ""
            continue
        if holders := re.fullmatch(r"iki (kedim|kopegim) var", clean):
            pair_role, prior = role(holders[1]), ""
            continue
        pair = _PAIR.fullmatch(clean)
        if pair or (pair_role and _TR_PAIR.fullmatch(clean)):
            raw = _WORD.findall(sentence)
            relation = pair[1][:-1] if pair else pair_role
            claims.extend((Claim(relation, "name", raw[-3]), Claim("other " + relation, "name", raw[-1])))
            prior = pair_role = ""
            continue
        pair_role = ""
        for clause in re.split(r"\s+(?:and|ve)\s+|,\s+(?!(?:and|ve)\b)", sentence, flags=re.I):
            if not _PREFIX.sub("", words(clause) + " "):
                continue
            if linked := _apposition(clause):
                name, clause = linked
                claims.append(name)
            if fact := _declaration(clause, prior):
                claims.append(fact)
                prior = fact.subject
            elif complete:
                return []
            else:
                prior = ""
    # Keep the most recent assertion for each single-valued field. A
    # correction in the same message must also win while the job is pending.
    latest: dict[str, Claim] = {}
    for item in claims:
        # Move a repeated key to its final position. Alias resolution (name
        # vs. relationship) happens later and needs the original ordering.
        latest.pop(item.key, None)
        latest[item.key] = item
    return list(latest.values())
