"""Synthetic inputs and independent desktop expectations. No application imports."""

from __future__ import annotations

from dataclasses import dataclass

INTRO = "My cat's name is Atlas. He is three years old. My father's name is Kemal."
NAMES = "Kedimin adı neydi? Babamın adını da hatırlıyor musun?"
EYES = "Kedimin gözleri ne renk?"
EN_EYES = "What color are my cat's eyes?"

DINNER = (
    "I went out for dinner with two friends. The total bill was 1,800 TL. I paid 1,000 TL, "
    "Ahmet paid 800 TL and Mehmet paid nothing. We agreed to split the bill equally. "
    "Who owes whom and how much?"
)
BUS = (
    "Yarın sabah saat 09.00'da sınavım var. Sınavdan en az 15 dakika önce sınıfta olmak "
    "istiyorum. Otobüs yolculuğu 35 dakika, otobüs durağından sınıfa yürümek ise 8 dakika "
    "sürüyor. Otobüsler 07.45, 08.00, 08.15 ve 08.30'da kalkıyor. En geç hangi otobüse binmeliyim?"
)
BILLS = (
    "I receive a monthly allowance of 30,000 TL. My monthly dormitory fee is 12,000 TL, "
    "my internet bill is 1,200 TL and my phone bill is 800 TL."
)
SAVING = (
    "Her ay 5.000 TL biriktirmek istiyorum. Daha önce bahsettiğim sabit giderlerimi de hesaba "
    "katarsak, 30 günlük bir ayda günlük ortalama ne kadar harcayabilirim?"
)
DRIVES = (
    "I have two identical-looking USB drives. One contains my university assignments and the "
    "other contains my personal photographs. I randomly picked one without checking its contents. "
    "Which one did I pick?"
)

WALK_EN = "In my notes, how much distance did I walk in total?"
WALK_TR = "Notlarımda yürüdüğüm toplam mesafe nedir?"
WEIGHT_EN = "In my notes, what is the total weight?"
EN = ("Monday walking distance: 7 km", "Tuesday walking distance: 11 km")
TR = ("Pazartesi yürüyüş mesafesi: 7 km", "Salı yürüyüş mesafesi: 11 km")
WALK = ("Monday walking distance: 3 km", "Tuesday walking distance: 5 km")
YURUYUS = ("Pazartesi yürüyüş mesafesi: 3 km", "Salı yürüyüş mesafesi: 5 km")
WEIGHT = ("Monday weight: 7 kg", "Tuesday weight: 11 kg")
AGIRLIK = ("Pazartesi ağırlık: 7 kg", "Salı ağırlık: 11 kg")
TR_WEIGHT = "Notlarımda toplam ağırlık nedir?"
ALL = "In my notes, what is the total walking distance for everyone?"
GROUP = ("On Monday I walked 5 km.", "On Tuesday he walked 4 km.", "On Wednesday she walked 10 km.")
PAIR = ("They both cancelled their walks.", "Both of their walks were cancelled.",
        "They both skipped their walks.", "They each canceled their walk.",
        "İkisi de yürüyüşlerini iptal etti.", "Neither of them walked.")
DISTANCE = "In my notes, can you calculate my total walking distance?"
TR_DISTANCE = "Notlarımda toplam yürüyüş mesafem nedir?"
WEEKEND = ("Friday walking distance: 9 km", "Saturday walking distance: 4 km")
HAFTA = ("Cuma yürüyüş mesafesi: 9 km", "Cumartesi yürüyüş mesafesi: 4 km")
OTHER_TR = "Notlarımda herkesin yürüdüğü toplam mesafe nedir?"
PEOPLE = ("Cuma 6 km yürüdüm.", "Cumartesi 3 km yürüdü.", "Pazar 8 km yürüdü.")
EXCLUDE = (
    (WALK_EN, WALK, "- Cancelled after I missed the bus.", 3),
    (WALK_TR, YURUYUS, "- Salı günkü kaydı hesaba katma.", 3),
    (WALK_EN, EN, "Tuesday's entry doesn't count.", 7),
    (WALK_TR, TR, "- Salı günkü kaydı hesaba katma.", 7),
    (WEIGHT_EN, WEIGHT, "Tuesday's entry doesn't count.", 7),
    (TR_WEIGHT, AGIRLIK, "Salı günkü kaydı hesaba katma.", 7),
    (WALK_EN, EN, "Please leave out Tuesday’s record.", 7),
    (WALK_TR, TR, "Salı kaydını dahil etme.", 7),
    (WALK_EN, EN, "Tuesday's record shouldn't count.", 7),
    (WEIGHT_EN, WEIGHT, "Tuesday's entry should not be counted.", 7),
    (WALK_TR, TR, "Salı günkü yürüyüşü toplamdan çıkar.", 7),
    (TR_WEIGHT, AGIRLIK, "Salı kaydı hariç.", 7),
    (WALK_TR, TR, "Salı kaydını yok say.", 7),
    (DISTANCE, WEEKEND, "Ignore Saturday's entry.", 9),
    (TR_DISTANCE, HAFTA, "Cumartesi günkü kaydı hesaba katmayın.", 9),
)
CONFLICTS = (
    (WALK_EN, EN, "This is the same walk as Monday's."),
    (WALK_TR, TR, "Aynı kaydı bir kez daha girdim."),
    (WEIGHT_EN, WEIGHT, "This is the same measurement as Monday’s."),
    (TR_WEIGHT, AGIRLIK, "Aynı ölçümü bir defa daha girdim."),
    (WALK_EN, EN, "I logged the same walk again."),
    (WALK_TR, TR, "Aynı yürüyüşü ikinci kez yazdım."),
    (WALK_EN, EN, "The two rows are for the same walk."),
    (WEIGHT_EN, WEIGHT, "That entry repeats Monday's measurement."),
    (WALK_TR, TR, "Pazartesi ile aynı yürüyüş."),
    (TR_WEIGHT, AGIRLIK, "Bu kayıt pazartesi günkü ile aynı."),
    (DISTANCE, WEEKEND, "This is a repeat of Friday's walk."),
    (TR_DISTANCE, HAFTA, "Aynı yürüyüşü tekrar kaydettim."),
)
CLEAN = (
    (WALK_EN, WALK, 8), (WALK_TR, YURUYUS, 8),
    (WALK_EN, EN, 18), (WALK_TR, TR, 18),
    (WEIGHT_EN, WEIGHT, 18), (TR_WEIGHT, AGIRLIK, 18), (ALL, GROUP, 19),
    (DISTANCE, WEEKEND, 13), (TR_DISTANCE, HAFTA, 13), (OTHER_TR, PEOPLE, 17),
)


@dataclass(frozen=True)
class Turn:
    text: str
    required: tuple[str, ...] = ()
    reject: str = ""
    clarify: bool = False
    model: bool = False
    calculate: bool = False
    lines: tuple[str, ...] = ()
    selected: tuple[str, ...] = ()
    total: int | None = None
    pair: bool = False


Phase = tuple[Turn | str, ...]
Cases = dict[str, tuple[Phase, ...]]


def notes() -> Phase:
    result = []
    for question, lines, selected, total in (
        # Six independent 0.5.0 review failures, on the original 7/11 rows.
        (WALK_EN, (*EN, "- Cancelled after I missed the bus."), EN[:1], 7),
        (WALK_EN, (*EN, "- Status: cancelled after I missed the bus."), EN[:1], 7),
        (WALK_TR, (*TR, "- Otobüsü kaçırdığım için iptal ettim."), TR[:1], 7),
        (WALK_TR, (*TR, "- Bu yürüyüşü yapmadım."), TR[:1], 7),
        (WALK_EN, (*EN, "- Duplicate entry."), (), None),
        (WALK_TR, (*TR, "- Mükerrer kayıt."), (), None),
        *((q, rows, rows, value) for q, rows, value in CLEAN),
        *((q, (*rows, note), rows[:1], value) for q, rows, note, value in EXCLUDE),
        *((q, (*rows, note), (), None) for q, rows, note in CONFLICTS),
        *((ALL, (*GROUP, note), GROUP[:1], 5) for note in PAIR),
        (OTHER_TR, (*PEOPLE, "İkisi de yürüyüşlerini iptal etti."), PEOPLE[:1], 6),
    ):
        if result:
            result.append("new")
        result.append(Turn(question, lines=lines, selected=selected, total=total,
                           pair=question in {ALL, OTHER_TR} and lines not in {GROUP, PEOPLE}))
    return tuple(result)


# In its own chat, require a real, visible, streaming foreground completion.
STREAM = Turn("How do you say hello in Spanish?", (r"\bhola\b",), model=True)


def conversation() -> Cases:
    # Full matches for the missing attribute make even a briefly suggested
    # alternative fail. Check the acknowledgment itself for role swaps too.
    introduction = Turn(INTRO, (r"^your cat's name is atlas\. your cat's age is 3\. your father's name is kemal\.$",),
                        reject=r"yellow|sari|amber|kehribar|eyes|goz")
    names = Turn(NAMES, (r"kedi[^.]*atlas", r"baba[^.]*kemal"), r"kedi[^.]*kemal|baba[^.]*atlas")
    unknown = Turn(EYES, (r"^(?:kedinin|atlas'in) goz rengini bilmiyorum\.$",))
    age = Turn("Kedim kaç yaşında?", (r"\b(?:3|uc) yasinda\b",))
    amber = Turn(EN_EYES, (r"\bamber\b",), "green|yellow|maybe|possibly")
    green = Turn(EN_EYES, (r"\bgreen\b",), "amber|yellow|maybe|possibly")
    yesil = Turn(EYES, (r"\byesil\b",), "kehribar|sari|belki|olabilir")
    no_names = Turn(NAMES, (r"^kedinin adini bilmiyorum\. babanin adini bilmiyorum\.$",))
    first = (introduction, "new", names, unknown, "drain", "new", names, unknown, "drain")
    again = (names, unknown, age)
    return {
        "main": (first, (*again, "drain", "new", STREAM, "drain")),
        "cat": (
            first,
            (*again, Turn("Atlas’ın gözleri kehribar renginde.", ("atlas'in goz rengi kehribar",), "green|yesil|sari"),
             "new", amber, "drain"),
            (amber, Turn("Düzeltme, Atlas’ın gözleri yeşil.", ("atlas'in goz rengi yesil",), "yellow|sari|kehribar|amber"),
             "new", yesil, green, "drain"),
            (yesil, green, Turn("What colour are my dog's eyes?", (r"^i don't know your dog's eye color\.$",)),
             "drain", "new", STREAM, "drain", "off", "new", no_names, unknown, "drain"),
            # A distinct password and a second profile in the same picker.
            (no_names, unknown, Turn("Kedim kaç yaşında?", (r"^kedinin yasini bilmiyorum\.$",)), "drain"),
        ),
        "combined": ((introduction, "drain", "new",
                      Turn("What is my cat's name and what color are his eyes?",
                           (r"^your cat's name is atlas\. i don't know your cat's eye color\.$",)),
                      Turn("Kedimin adı ve göz rengi neydi", (r"^kedinin adi atlas\. kedinin goz rengini bilmiyorum\.$",)),
                      "drain", "new", STREAM, "drain"),),
        "mixed": (
            (Turn("My cat is named Ceviz. Her fur is black. My rabbit is called Spruce. He has brown eyes.",
                  ("cat's name is ceviz", "cat's coat color is black", "rabbit's name is spruce",
                   "rabbit's eye color is brown")),
             Turn("En sevdiğim renk mordur.", ("en sevdigin renk mor",)),
             Turn("Maybe Ceviz's eyes are green.", ("confirmed|certain",), "green|yesil|remember"),
             Turn("Ceviz'in gözleri mavi olsaydı güzel olurdu.", ("kesin",), "mavi|blue|remember"),
             "drain", "new", STREAM, "new",
             Turn("ceviz'in gözleri ne renk", (r"^ceviz'in goz rengini bilmiyorum\.$",)),
             Turn("What is the colour of my kitten's fur?", ("black",)),
             Turn("Tavşanımın gözleri ne renk", ("kahverengi",)), Turn("What about his eyes?", ("brown",)),
             Turn("What is my favorite color?", ("purple",)), "drain"),
            (unknown, Turn("Ceviz'in gözleri bal renginde.", ("ceviz'in goz rengi bal",)), "new",
             Turn(EN_EYES, ("honey",), "green|blue|black|brown"), "drain"),
        ),
        "holdout": (
            (Turn("Köpeğimin ismi Ekin. Dört yaşında. Annemin adı Esra.",
                  ("kopeginin adi ekin", "kopegin 4 yasinda", "annenin adi esra")),
             "new", Turn("What was my dog's name and what was my mother's name?",
                         ("dog's name is ekin", "mother's name is esra")),
             Turn("Ekin's coat is black. My favorite color is blue.", ("coat color is black", "favorite color is blue")),
             "new", Turn("Köpeğimin gözleri ne renk", (r"^kopeginin goz rengini bilmiyorum\.$",)),
             Turn("What is Ekin's eye color?", (r"^i don't know ekin's eye color\.$",)),
             Turn("Köpeğimin tasması ne renk?", (r"^kopeginin tasma rengini bilmiyorum\.$",)),
             Turn("Köpeğimin tasması turuncu. Ekin’in gözleri ela.", ("turuncu", "ela")), "drain"),
            (Turn("What color is Ekin's collar?", ("orange",), "blue|black|hazel"),
             Turn("What colour are my dog's eyes", ("hazel",), "orange|blue|black"),
             Turn("Actually, Ekin has gray eyes.", ("gray",), "hazel"),
             "new", Turn("Köpeğimin gözlerinin rengi nedir?", ("gri",), "ela"), "drain"),
            (Turn("Ekin'in göz rengi neydi", ("gri",), "ela"),
             Turn("What color is my dog's coat?", ("black",), "gray"),
             Turn("How old is Ekin?", (r"\b4\b",)), "drain", "new", STREAM, "drain"),
        ),
        "siblings": (
            (Turn("My two cats are named Sona and Lark.", ("cat's name is sona", "other cat's name is lark")),
             Turn("Sona has blue eyes. Lark has green eyes.", ("sona's eye color is blue", "lark's eye color is green")),
             "new", Turn(EYES, (r"\?",), "mavi|yesil", clarify=True),
             Turn("What color are Sona's eyes?", ("blue",), "green"),
             Turn("Lark'ın göz rengi nedir?", ("yesil",), "mavi"), "drain"),
            (Turn(EN_EYES, (r"\?",), "blue|green", clarify=True),
             Turn("Sona'nın gözleri ne renk?", ("mavi",), "yesil"),
             Turn("What color are Lark's eyes?", ("green",), "blue"), "drain"),
        ),
        "reverse": (
            (Turn("Kedimin ismi Zümrüt. Altı yaşında. Babamın adı Turan.",
                  ("kedinin adi zumrut", "kedin 6 yasinda", "babanin adi turan"), "babasi"),
             "new", Turn("What are my cat's and my father's names?", ("cat[^.]*zumrut", "father[^.]*turan")),
             Turn("What is the colour of my cat's eyes", (r"^i don't know your cat's eye color\.$",)),
             Turn("How old is my kitten?", (r"\b6\b",)), "drain",
             Turn("My dog's name is River. He has brown eyes. Zümrüt'ün tüyleri beyaz. En sevdiğim renk mor.",
                  ("kopeginin adi river", "kopeginin goz rengi kahverengi", "zumrut'un tuy rengi beyaz",
                   "en sevdigin renk mor")),
             "new", unknown, Turn("Köpeğimin göz rengi ne", ("kahverengi",)),
             Turn("And his eyes?", ("brown",)), Turn("What colour is my cat's coat?", ("white",)),
             Turn("Zümrüt'ün gözleri bakır renginde.", ("zumrut'un goz rengi bakir",)),
             "new", Turn(EN_EYES, ("copper",)), "drain"),
            (Turn("Zümrüt'ün gözlerinin rengi nedir?", ("bakir",)),
             Turn("Correction, my cat has blue eyes.", ("your cat's eye color is blue",), "son|oglan|copper|bakir"),
             "new", Turn(EYES, ("mavi",), "bakir"),
             Turn("What colour are Zümrüt's eyes?", ("blue",), "copper"), "drain"),
            (Turn(EYES, ("mavi",), "bakir"), Turn(EN_EYES, ("blue",), "copper"), "drain", "new", STREAM, "drain"),
        ),
    }


def favorite(initial: str, change: str, prompt: str, before: str, after: str) -> tuple[Phase, ...]:
    first = Turn(prompt, (before,), after)
    corrected = Turn(prompt, (after,), before)
    acknowledge, confirm = {
        "blue": ("en sevdigin renk mavi", "en sevdigin renk yesil"),
        "menekse": ("your favorite color is violet", "your favorite color is red"),
        "yellow": ("en sevdigin renk sari", "en sevdigin renk turuncu"),
    }[before]
    return (
        (Turn(initial, (acknowledge,)), "drain", "new", first, Turn(change, (confirm,)), "new", corrected,
         "drain", "new", corrected, "drain"),
        (corrected, "drain", "new", STREAM, "drain"),
    )


def everyday() -> Cases:
    budget = Turn(SAVING, ("11000 tl", "366,67 tl", "366,66 tl"), calculate=True)
    missing = Turn(SAVING, ("internet", r"\?"), r"[\d=]", clarify=True)
    return {
        "favorite": favorite("En sevdiğim renk mavidir.", "Fikrimi değiştirdim. Artık en sevdiğim renk yeşil.",
                             "What is my favorite color?", "blue", "green"),
        "favorite-en": favorite("My favourite colour is violet.", "Actually, my favorite color is now red.",
                                "En sevdiğim renk neydi?", "menekse", "kirmizi"),
        "favorite-tr": favorite("Favori rengim sarı.", "Düzeltme, favori rengim turuncu.",
                                "What's my favourite colour", "yellow", "orange"),
        "dinner": ((
            Turn(DINNER, ("600 tl", "mehmet pays you 400 tl", "mehmet pays ahmet 200 tl"), calculate=True),
            "new", Turn("The dinner bill came to 2550 TL. I paid 200 TL, Dara paid 1100 TL, "
                        "and Ali paid 1250 TL. We split it evenly. Who owes whom?",
                        ("850 tl", "you pay dara 250 tl", "you pay ali 400 tl"), calculate=True),
            "new", Turn("Üç kişi yemeğe çıktık. Hesap 2.400 TL tuttu. Ben 1.400 TL ödedim, "
                        "İpek 1.000 TL ödedi ve Deniz hiçbir şey ödemedi. Eşit paylaşacağız. "
                        "Kim kime ne kadar ödemeli?", ("800 tl", "deniz sana 600 tl", "deniz ipek'e 200 tl"),
                        calculate=True), "drain"),),
        "extra-split": ((
            Turn("Our bill was 3150 TL. I paid 900 TL, Nuri paid 1950 TL and Elif paid 300 TL. "
                 "We split it equally. Who owes whom?", ("1050 tl", "you pay nuri 150 tl", "elif pays nuri 750 tl"),
                 calculate=True), "drain"),),
        "bus": ((
            Turn(BUS, ("08:00", "08:43", "08:45"), "08:15|08:30", calculate=True),
            "new", Turn("My exam starts at 11:20. I need to arrive at least 10 minutes early. "
                        "The bus takes 27 minutes and the walk takes 9 minutes. "
                        "Buses leave at 10:45, 10:15 and 10:30. What's the latest bus I can take?",
                        ("10:30", "11:06", "11:10"), "10:45", calculate=True),
            "new", Turn("Dersim 13:30'da. En az 20 dk önce orada olmalıyım. Otobüs 26 dk, "
                        "yürüyüş 4 dk sürüyor. Seferler 12:50, 12:40 ve 12:20. En geç hangisine binebilirim?",
                        ("12:40", "13:10"), "12:50", calculate=True), "drain"),),
        "extra-trip": ((
            Turn("Toplantım 15:05'te. En az 12 dakika erken varmalıyım. Otobüs 22 dakika, yürüyüş 7 dakika. "
                 "Otobüsler 14:10,14:21,14:25 ve 14:35'te kalkıyor. En geç hangi otobüse bineyim?",
                 ("14:21", "14:50", "14:53"), "14:25|14:35", calculate=True), "drain"),),
        "budget": ((Turn(BILLS, reject=r"[\d=]"), "drain", "new", budget, "drain"), (budget, "drain")),
        "budget-tr": ((
            Turn("Aylık bursum 24.200 TL. Yurt ücretim 9.000 TL, internet faturam 650 TL ve telefon faturam 350 TL."),
            "new", Turn("I want to save 3,000 TL. With my fixed expenses, what is my average daily "
                        "spending budget in a 28-day month?", ("11200 tl", "400 tl"), calculate=True), "drain"),),
        "budget-en": ((
            Turn("My monthly income is 33000 TL. My rent is 14000 TL, my phone bill is 450 TL "
                 "and my internet bill is 600 TL."), "drain", "new",
            Turn("Ayda 4300 TL tasarruf etmek istiyorum. Sabit giderlerimi düşünürsek 31 günlük "
                 "ayda günde ortalama kaç TL harcayabilirim?", ("13650 tl", "440,32 tl"), calculate=True), "drain"),),
        "extra-budget": ((
            Turn("My monthly salary is 41500 TL. My rent is 16200 TL, my electricity bill is 725 TL "
                 "and my phone bill is 325 TL."), "drain", "new",
            Turn("Her ay 7200 TL biriktirirsem 31 günlük bir ayda günde ne kadar harcayabilirim?",
                 ("17050 tl", "550 tl"), calculate=True), "drain"),),
        "missing": ((Turn(BILLS.replace("is 1,200 TL", "varies"), ("internet", r"\?"), r"[\d=]", True),
                     "drain", "new", missing, Turn("My internet bill is 1,200 TL."), "drain", "new", budget, "drain"),),
        "usb": ((
            Turn(DRIVES, (r"can't|cannot|not enough",), "assignments|photographs|likely|probably"),
            "new", Turn("Two identical envelopes hold a receipt and a photo. I took one at random. "
                        "Which envelope did I take?", (r"can't|cannot|not enough",), "photo|receipt"),
            "new", Turn("Birbirinin aynısı iki zarfım var. Birinde bilet, diğerinde mektup var. "
                        "İçine bakmadan rastgele birini seçtim. Hangisini seçtim?",
                        ("belirlenemez|bilinemez",), "bilet|mektup"),
            "new", Turn("I have two USB drives. The one marked A contains assignments. The one marked B "
                        "contains photographs. I picked the drive marked B. What did I pick?",
                        ("photographs",), "assignments"),
            "new", Turn("İki zarfım var. A etiketli zarfta bilet var. B etiketli zarfta mektup var. "
                        "A etiketli zarfı seçtim. Hangisini seçtim?", ("bilet",), "mektup"), "drain"),),
        "notes": (notes(),), "scan": (notes(),),
    }


CASES = conversation() | everyday()
