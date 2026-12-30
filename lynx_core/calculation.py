"""Translate narrow English/Turkish requests into operations on the local grammar."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum

from lynx_core.isolated import run_isolated
from lynx_core.math_parser import MAX_INPUT, MAX_TOKENS, normalize_math
from lynx_core.memory_text import fold
from lynx_core.model_http import Cancellation
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, Verification
from lynx_core.units import AREA_UNITS, UNITS, fold_units, turkish_unit


class MathKind(StrEnum):
    NUMERIC = "numeric"
    CONVERT = "convert"
    FACTOR = "factor"
    SIMPLIFY = "simplify"
    SOLVE = "solve"
    DERIVATIVE = "derivative"
    INTEGRAL = "integral"
    ODE = "ode"
    MATRIX = "matrix"


@dataclass(frozen=True)
class MathRequest:
    kind: MathKind
    expression: str
    at: str = ""
    lower: str = ""
    upper: str = ""
    candidate: str = ""
    initial_x: str = ""
    initial_y: str = ""
    positive: bool = False
    unit: str = ""
    variable: str = ""

    @property
    def tool(self) -> Tool:
        return Tool.CALCULATOR if self.kind in (MathKind.NUMERIC, MathKind.CONVERT) else Tool.SYMBOLIC


@dataclass(frozen=True)
class MathResult:
    value: str = field(repr=False)
    detail: str = field(repr=False)
    verification: Verification
    check: str = field(default="", repr=False)
    decimal: str = field(default="", repr=False)
    correction: str = field(default="", repr=False)
    correction_verified: bool = False
    inputs: tuple[str, ...] = field(default=(), repr=False)
    operations: tuple[str, ...] = field(default=(), repr=False)

    def answer(self, concise: bool = False, *, exact: bool = False) -> str:
        if concise and self.verification != Verification.CONTRADICTED:
            return self.value if exact else self.decimal or self.value
        return "\n".join(part for part in (self.detail, self.check, self.correction) if part)


def numeric_detail(expression: str, value: str, approximate: str, unit: str = "") -> str:
    suffix = f" {unit}" if unit else ""
    detail = f"{expression} = {value}{suffix}"
    if approximate and approximate != value:
        detail += f" (≈ {approximate}{suffix}, up to 12 significant digits)"
    return detail


_NUMBER = r"[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)(?:e[+-]?[0-9]+)?"
_UNIT = r"[a-zA-Z]+(?:\^2)?"
_PREFIX = re.compile(
    r"^(?:(?:please |can you |could you )?(?:use (?:the )?(?:calculator|symbolic math) to |"
    r"hesap makinesi(?:ni kullanarak|yle) |sembolik matematik araci(?:ni kullanarak|yla) |"
    r"(?:calculator|calc|calculate|compute|evaluate|hesapla|what is|what's|how much is|"
    r"convert|cevir|symbolic|math)(?:\s*:\s*|\s+)))+"
)
_EXPLICIT = re.compile(
    r"^(?:(?:please|can you|could you) )?(?:use (?:the )?(?:calculator|symbolic math)|"
    r"calculator|calc|calculate|compute|convert|hesapla|hesap makinesi\w*|"
    r"sembolik matematik|symbolic|math:|solve|differentiate|integrate|factor|simplify|"
    r"carpanlarina ayir|sadelestir|turev|coz)\b"
)
_STATS = {
    "mean": "mean", "average": "mean", "median": "median", "medyan": "median",
    "population variance": "variance", "sample variance": "samplevariance",
    "population standard deviation": "pstdev", "sample standard deviation": "stdev",
    "ortalama": "mean", "populasyon standart sapmasi": "pstdev",
    "orneklem standart sapmasi": "stdev",
}
_BINARY = {
    "plus": "+", "arti": "+", "minus": "-", "eksi": "-", "times": "*", "multiplied by": "*",
    "carpi": "*", "divided by": "/", "bolu": "/",
}
_FORMAT_ONLY = re.compile(
    r"(?:please )?(?:(?:return|(?:reply|answer|respond)(?: only)? with|give(?: me)?|write) )?"
    r"(?:only |just )?(?:(?:the|one|a) )?(?:final )?(?:exact |numeric |numerical )?"
    r"(?:number|value|answer|result|fraction)(?: only)?(?:,? (?:no|without) units)?|"
    r"(?:lutfen )?(?:yalnizca|sadece|tek) (?:bir )?(?:sayi(?:yi)?|sonuc(?:u)?|cevabi|cevap)"
    r"(?: yaz| ver| soyle)?"
)
_DATE = re.compile(r"(?<![\w.])\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?!\w|[.,]\d)")


def concise_requested(prompt: str) -> bool:
    # A filter such as "walking distance only" says nothing about whether
    # to display units or a calculation. Require an answer-format cue.
    return bool(re.search(
        r"\b(?:(?:only|just) (?:with )?(?:(?:one|a|the) )?(?:final )?(?:exact |numeric |numerical )?"
        r"(?:number|word|value|answer|result|fraction|integer)|"
        r"(?:number|word|value(?: of [xyzt])?|answer|result|fraction|integer) only|one (?:number|word)|"
        r"(?:yalnizca|sadece|tek) (?:bir )?(?:[xyzt] )?(?:sayi\w*|sonuc\w*|cevab\w*|cevap|"
        r"deger\w*|kelime\w*|kesir\w*))\b", fold(prompt)
    ))


def exact_requested(prompt: str) -> bool:
    return bool(re.search(r"\b(exact|fraction|kesir\w*|tam deger\w*)\b", fold(prompt)))


def math_text(text: str) -> str:
    """Normalize superscripts before Unicode folding flattens them into digits."""
    text = re.sub(r"°\s*([cCfFkK])\b", r"\1", text)
    return " ".join(fold_units(normalize_math(text)).split())


def date_question(text: str) -> bool:
    """Recognize calendar notation before removing the user's calculation cues."""
    text = re.split(r"[.?]\s+", text.strip(), maxsplit=1)[0]
    if not _DATE.search(text) or _EXPLICIT.match(text):
        return False
    # In a date question the hyphens belong to the date. Keep explicit
    # calculations and larger arithmetic expressions in the math grammar.
    return not re.search(
        r"[-+*/×÷%−^=!]|\b(?:calculate|compute|evaluate|subtract|minus|plus|hesapla|isleminin|eksi|arti)\b",
        _DATE.sub(" ", text),
    )


def planner_expression(text: str) -> str:
    """Make the scope of a spoken operator explicit for comparison with a plan."""
    pair = re.fullmatch(
        rf"(twice|half)(?: of)? (?:the )?(sum|product|difference) (?:of|between) "
        rf"({_NUMBER}) and ({_NUMBER})", text,
    )
    if pair:
        scale, operation, left, right = pair.groups()
        symbol = {"sum": "+", "product": "*", "difference": "-"}[operation]
        inner = f"({left} {symbol} {right})"
        return f"2 * {inner}" if scale == "twice" else f"{inner} / 2"
    pair = re.fullmatch(
        rf"({_NUMBER}) (?:ile|ve) ({_NUMBER})(?: sayilarinin)? "
        r"(toplaminin|carpiminin|farkinin) (iki kati\w*|yarisi\w*)", text,
    )
    if pair:
        left, right, operation, scale = pair.groups()
        symbol = {"toplaminin": "+", "carpiminin": "*", "farkinin": "-"}[operation]
        inner = f"({left} {symbol} {right})"
        return f"2 * {inner}" if scale.startswith("iki") else f"{inner} / 2"
    text = re.sub(rf"\b({'|'.join(_BINARY)})\b", lambda match: _BINARY[match[1]], text)
    text = re.sub(rf"\btwice ({_NUMBER})", r"(2 * \1)", text)
    return re.sub(rf"\bhalf (?:of )?({_NUMBER})", r"(\1 / 2)", text)


def _follow_up(first: MathRequest, clause: str) -> MathRequest | None:
    """Compose one complete instruction referring to the preceding numeric result."""
    if first.kind != MathKind.NUMERIC:
        return None
    reference = r"(?:(?:then |now )?(?:give(?: me)?|return|reply with|answer with) )?"
    reference += r"(?:(?:that|the|this|your) )?(?:result|answer|value)"
    match = re.fullmatch(
        rf"{reference}\s*([+*/-]|{'|'.join(_BINARY)})\s*({_NUMBER})", clause,
    )
    if match:
        operator, number = _BINARY.get(match[1], match[1]), match[2]
    elif match := re.fullmatch(
        rf"(?:sonra )?(?:bu )?(sonuca|sonuctan|sonucu) ({_NUMBER})(?:'[a-z]+| ile)? "
        r"(ekle|cikar|carp|bol)", clause,
    ):
        operator = {("sonuca", "ekle"): "+", ("sonuctan", "cikar"): "-",
                    ("sonucu", "carp"): "*", ("sonucu", "bol"): "/"}.get((match[1], match[3]))
        if not operator:
            return None
        number = match[2]
    else:
        return None
    return MathRequest(MathKind.NUMERIC, f"({first.expression}) {operator} ({number})")


def _parse_ode(text: str) -> MathRequest:
    """Require whole clauses. Never drop a sign, multiplier or term before y'."""
    clauses = re.split(
        r";|,\s*(?=[a-z])|"
        r"\s+(?:and|with|given|for|in|satisfy|satisfies|a solution (?:of|to))\s+|"
        r"\s+(?=(?:check|verify|find|evaluate|calculate|candidate|solution)[: ])",
        text,
    )
    equation = candidate = x0 = y0 = point = ""
    for clause in clauses:
        part = re.sub(
            r"^(?:for|solve|check|verify|ode|denklem|coz|does|is|given|"
            r"(?:my )?(?:candidate|solution)|initial condition)[: ]+", "", clause.strip(),
        )
        if not part:
            continue
        if part.startswith("y'") and not equation:
            if part.count("=") != 1 or part.endswith("="):
                raise TurnFailure(FailureKind.MISSING, "What are both sides of the equation?")
            equation = part
        elif (match := re.fullmatch(r"y\s*=\s*([^=]+)", part)) and not candidate:
            candidate = match[1].strip()
        elif (match := re.fullmatch(r"y\s*\(([^=]+)\)\s*=\s*([^=]+)", part)) and not x0:
            x0, y0 = match[1].strip(), match[2].strip()
            if not x0 or not y0:
                raise TurnFailure(FailureKind.MISSING, "Which initial value should I use?")
        elif (match := re.fullmatch(r"(?:find|evaluate|calculate) y\s*\(([^=]+)\)", part)) and not point:
            point = re.sub(r"ln\s+([0-9.]+)", r"ln(\1)", match[1])
        elif "y'" in part and not equation:
            raise TurnFailure(FailureKind.UNSUPPORTED, "Use y' + a y = p(x) with coefficient 1 on y'.")
        else:
            raise TurnFailure(FailureKind.AMBIGUOUS,
                              "Which one equation, candidate and initial condition should I use?")
    if not equation:
        raise TurnFailure(FailureKind.MISSING, "What is the equation in the form y' + a y = f(x)?")
    return MathRequest(MathKind.ODE, equation, at=point, candidate=candidate,
                       initial_x=x0, initial_y=y0)


def _candidate(text: str) -> MathRequest | None:
    if text.count("=") != 2:
        return None
    before = re.fullmatch(
        r"(?:does |is )?([xyzt])\s*=\s*([^=;]+?) (?:for|in|satisfy|solve|a solution (?:of|to)) (.+)",
        text,
    )
    if before:
        return MathRequest(MathKind.SOLVE, before[3], candidate=before[2], variable=before[1])
    after = re.fullmatch(
        r"(.+?)[,; ]+(?:(?:check|verify|for|with) )?([xyzt])\s*=\s*(.+)", text
    )
    if after and "=" in after[1]:
        return MathRequest(MathKind.SOLVE, after[1].rstrip(",;"),
                           candidate=after[3], variable=after[2])
    return None


def stated_variable(*labels: str | None) -> str:
    """Reconcile the operator, requested unknown, candidate and evaluation labels."""
    names = {name for name in labels if name}
    if len(names) > 1:
        raise TurnFailure(FailureKind.AMBIGUOUS, "Which single variable should I use for all steps?")
    if names - {"x", "y", "z", "t"}:
        raise TurnFailure(FailureKind.AMBIGUOUS, "Which supported variable should I use, x, y, z or t?")
    return next(iter(names), "")


_SOLVE_FOR = re.compile(r"\b(?:for|ise) ([a-z])\b(?=\s*(?:$|[.,;:?!]|for\b|in\b))")
_VARIABLE_ANSWER = re.compile(
    r"(?:please )?(?:(?:return|give(?: me)?|(?:reply|respond|answer) (?:only )?with|write) )?"
    r"(?:(?:only|just) )?(?:the )?(?:exact )?value of ([a-z])(?: only)?|"
    r"(?:lutfen )?(?:yalnizca|sadece) ([a-z]) degerini (?:yaz|ver|soyle)"
)


def _answer_variable(clause: str) -> str:
    match = _VARIABLE_ANSWER.fullmatch(clause)
    return (match[1] or match[2]) if match else ""


def equation_variable(text: str) -> str:
    """A candidate such as 'for y=2' is handled separately by _candidate."""
    last = re.split(r"[.?]\s+", text)[-1]
    references = re.findall(r"\b(?:value of|solve for|find(?= [xyzt]\b)) ([a-z])\b(?!\s*=)", text)
    references.extend(re.findall(r"\b([a-z])(?:'?(?:nin|in|nun|un))? degeri\w*\b", text))
    return stated_variable(*_SOLVE_FOR.findall(text), *references, _answer_variable(last))


def parse_calculation(prompt: str, *, explicit: bool = False) -> MathRequest | None:
    """Return None for ordinary conversation. Never scan a program for instructions."""
    if len(prompt) > 2048:
        if explicit or _EXPLICIT.match(fold(prompt[:60])):
            raise TurnFailure(FailureKind.LIMIT, "Shorten the calculation to 512 characters.")
        return None
    if date_question(fold(prompt)):
        if explicit:
            raise TurnFailure(FailureKind.AMBIGUOUS, "Is this a date or a subtraction?")
        return None
    text = math_text(prompt).rstrip(" ?.")
    clauses = re.split(r"[.?]\s+", text)
    if len(clauses) > 1 and _FORMAT_ONLY.fullmatch(clauses[-1]):
        clauses.pop()
    first = _parse_single(clauses[0], explicit)
    if len(clauses) == 1 or not first:
        return first
    if len(clauses) == 2 and first.kind == MathKind.SOLVE and (name := _answer_variable(clauses[1])):
        # A request for the value of an unknown is also a constraint on
        # the solve step. Never strip a mismatched variable as formatting.
        return replace(first, variable=stated_variable(first.variable, name))
    if len(clauses) == 2 and (combined := _follow_up(first, clauses[1])):
        return combined
    # Keep explanations, constraints and unsupported compositions intact for
    # ordinary generation. An explicit tool call cannot answer just a prefix.
    if explicit:
        raise TurnFailure(FailureKind.AMBIGUOUS,
                          "What single expression includes all the requested steps?")
    return None


def _parse_single(text: str, explicit: bool) -> MathRequest | None:
    if not explicit and re.search(
        r"^(?:please |can you |could you )?(?:simplify|factor|solve|differentiate|integrate|convert|"
        r"sadelestir|coz|turev) | (?:sadelestir|carpanlarina ayir|turevini al)$", text,
    ) and not re.search(r"[\d=^()]|\b[xyzt]\b", text):
        # "Simplify this sentence" and "solve a riddle" are ordinary chat.
        return None
    explicit = explicit or bool(_EXPLICIT.match(text))
    conversion = bool(re.search(r"\b(?:convert|cevir)\b", text))
    text = _PREFIX.sub("", text).strip(" :?")
    quantity_question = re.fullmatch(rf"({_NUMBER})\s*({_UNIT})\s+kac(?:tir)?", text)
    text = re.sub(r"\s+(?:(?:isleminin )?sonucu nedir|kactir|kac|hesapla|nedir)$", "", text)
    if len(text) > MAX_INPUT:
        if explicit:
            raise TurnFailure(FailureKind.LIMIT, "Shorten the calculation to 512 characters.")
        return None
    if not text or _EXPLICIT.fullmatch(text):
        if explicit:
            raise TurnFailure(FailureKind.MISSING, "What expression should I calculate?")
        return None

    if (explicit or "=" in text) and "y'" in text:
        request = _parse_ode(text)
        if not request.candidate and re.search(r"\b(?:check|verify|kontrol|dogrula\w*)\b", text):
            raise TurnFailure(FailureKind.MISSING, "What candidate solution should I substitute?")
        return request
    text = re.sub(r"^(?:check|verify|kontrol et|dogrula)[: ]+(?:(?:the |my )?solution[: ]+)?", "", text)
    text = re.sub(r" (?:kontrol et|dogrula)$", "", text)
    if "[[" in text and (explicit or re.search(
        r"\b(matrix|matris|det|determinant|determinanti|inverse|transpose|trace|multiply|add)\b",
        text,
    )):
        return MathRequest(MathKind.MATRIX, text)

    quantity = re.sub(r"\bdegrees? (?=celsius\b|fahrenheit\b|[cf]\b)", "", text)
    quantity = re.sub(r"\b(?:square|kare) ([a-zA-Z]+)\b", r"\1^2", quantity)
    unit = re.fullmatch(
        rf"({_NUMBER})\s*({_UNIT})\s+(?:(?:in|to|into|as)\s+|->\s*)({_UNIT})", quantity
    )
    if unit:
        return MathRequest(MathKind.CONVERT, " ".join(unit.groups()))
    unit = re.fullmatch(
        rf"({_NUMBER})\s*({_UNIT})\s+kac\s+({_UNIT})(?:'(?:dir|dur|tir|tur))?(?: yapar| eder)?", quantity
    )
    if unit:
        return MathRequest(MathKind.CONVERT, " ".join(unit.groups()))
    unit = re.fullmatch(
        rf"({_NUMBER})\s*({_UNIT})(?:'y?[iu])?\s+({_UNIT})(?:'y?[ae])?\s+cevir", quantity
    )
    if unit:
        source = turkish_unit(unit[2], ("yi", "yu", "i", "u"))
        target = turkish_unit(unit[3], ("ye", "ya", "e", "a"))
        return MathRequest(MathKind.CONVERT, f"{unit[1]} {source} {target}")
    if conversion and re.fullmatch(_NUMBER, text):
        raise TurnFailure(FailureKind.MISSING, "Which units should I convert from and to?")
    if (conversion and re.fullmatch(rf"{_NUMBER}\s*{_UNIT}(?: (?:in|to|into|as|->))?", text)
            or quantity_question):
        raise TurnFailure(FailureKind.MISSING, "Which target unit should I use?")
    percent = re.fullmatch(rf"({_NUMBER})\s*%\s*(?:of|[*])\s*({_NUMBER})", text)
    if percent:
        return MathRequest(MathKind.NUMERIC, f"({percent[1]})% * ({percent[2]})")
    percent = re.fullmatch(
        rf"({_NUMBER})(?:'[a-z]+| sayisinin)? (?:yuzde |%)({_NUMBER})(?:'[a-z]+)?(?: bul)?", text
    )
    if percent:
        return MathRequest(MathKind.NUMERIC, f"({percent[1]}) * ({percent[2]})%")
    pair = re.fullmatch(
        rf"({_NUMBER}) (?:ile|ve) ({_NUMBER})(?: sayilarinin)? (carpimi|toplami|farki|bolumu)", text
    )
    if pair:
        op = {"carpimi": "*", "toplami": "+", "farki": "-", "bolumu": "/"}[pair[3]]
        return MathRequest(MathKind.NUMERIC, f"{pair[1]} {op} {pair[2]}")
    binary = re.fullmatch(rf"({_NUMBER}) ([a-z]+(?: by)?) ({_NUMBER})", text)
    if binary and binary[2] in _BINARY:
        return MathRequest(MathKind.NUMERIC, f"{binary[1]} {_BINARY[binary[2]]} {binary[3]}")

    for label, function in _STATS.items():
        match = re.fullmatch(rf"(?:the )?{label}(?: of|:)? (.+)", text)
        if not match:
            match = re.fullmatch(rf"(.+?)(?: dizisinin| sayilarinin)? {label}(?:i|ni|si)?", text)
        if match and re.search(r"\d", match[1]):
            return MathRequest(MathKind.NUMERIC, f"{function}({match[1].strip('[]')})")

    for prefix, suffix, kind in (
        ("factor|factorize|carpanlarina ayir", "carpanlarina ayir", MathKind.FACTOR),
        ("simplify|sadelestir", "sadelestir", MathKind.SIMPLIFY),
    ):
        match = re.fullmatch(rf"(?:{prefix})[: ]+(.+)|(.+?) (?:{suffix})", text)
        if match:
            return MathRequest(kind, match[1] or match[2])

    derivative = re.fullmatch(
        r"(?:for )?f\(([a-z])\)\s*=\s*(.+?),\s*(?:find|evaluate) f'\((.+)\)", text
    )
    if derivative:
        return MathRequest(MathKind.DERIVATIVE, derivative[2], at=derivative[3],
                           variable=stated_variable(derivative[1]))
    derivative = re.fullmatch(
        r"(?:(?:find )?(?:the )?derivative of|differentiate|d/d([a-z])|turev)[: ]+(.+?)"
        r"(?: with respect to ([a-z]))?(?: (?:at|for) (?:([a-z])\s*=\s*)?(.+))?", text,
    )
    if derivative:
        operator, expression, respect, label, point = derivative.groups()
        return MathRequest(MathKind.DERIVATIVE, expression, at=point or "",
                           variable=stated_variable(operator, respect, label))
    derivative = re.fullmatch(
        r"(.+?)(?: fonksiyonunun)? turevi(?:ni)?"
        r"(?: al| alip ([a-z])\s*=\s*(.+?) noktasindaki degerini)?", text,
    )
    if derivative:
        return MathRequest(MathKind.DERIVATIVE, derivative[1], at=derivative[3] or "",
                           variable=stated_variable(derivative[2]))
    integral = re.fullmatch(
        r"(?:(?:find )?(?:the )?(?:definite )?integral(?: of)?|integrate|integrali)[: ]+"
        r"(.+?)(?:\s*d([a-z]))?(?: from (?:([a-z])\s*=\s*)?(.+?) to (?:([a-z])\s*=\s*)?(.+))?", text
    )
    if integral:
        if " from " in integral[1]:
            raise TurnFailure(FailureKind.MISSING, "What are the two integration bounds?")
        expression, variable, start, lower, end, upper = integral.groups()
        return MathRequest(MathKind.INTEGRAL, expression, variable=stated_variable(variable, start, end),
                           lower=lower or "", upper=upper or "")
    if "=" in text:
        positive = bool(re.search(r"\bpositive roots?\b", text))
        text = re.sub(r"^(?:(?:find )?(?:the )?(?:positive )?roots? of |solve[: ]+|coz[: ]+)", "", text)
        variable = equation_variable(text)
        if variable:
            text = text.removeprefix(f"for {variable} in ")
        text = _SOLVE_FOR.sub("", text).strip(" :")
        text = re.sub(r"(?: denklemini coz| denkleminin kokleri)$", "", text)
        if candidate := _candidate(text):
            return replace(candidate, variable=stated_variable(candidate.variable, variable))
        if explicit or re.fullmatch(r"[\dxytzpi ()+*/^=.,%-]+", text):
            if text.startswith("=") or text.endswith("="):
                raise TurnFailure(FailureKind.MISSING, "What are the two sides of the equation?")
            return MathRequest(MathKind.SOLVE, text, positive=positive, variable=variable)
    if re.match(r"^(?:solve|coz) ", text) and re.search(r"(?<![a-z])[xyzt]\b", text):
        raise TurnFailure(FailureKind.MISSING, "What should the expression equal?")
    if explicit or (
        re.fullmatch(r"[\d.,e*pi ()^+/%!-]+", text)
        and re.search(r"\d", text) and re.search(r"[*/^+%!-]", text)
    ) or re.match(r"^(?:sqrt|cbrt|root|abs|log[0-9]*|exp|ln|sin\w*|cos\w*|tan\w*|mean|"
                  r"median|variance|samplevariance|p?std\w*|sample_stddev|population_stddev)\s*\(", text):
        return MathRequest(MathKind.NUMERIC, text)
    return None


def calculate(
    request: MathRequest | str,
    cancel: Cancellation | None = None,
    *,
    timeout: float = 10,
    allow_correction: bool = True,
) -> MathResult:
    """Public synchronous API for a foreground worker, never the Qt thread."""
    if isinstance(request, str):
        request = parse_calculation(request, explicit=True)
    if not request:
        raise TurnFailure(FailureKind.MISSING, "What should I calculate?")
    if request.unit and (
        request.kind != MathKind.NUMERIC
        or request.unit not in {v.symbol for v in UNITS.values()} | {s + "²" for s in AREA_UNITS}
    ):
        raise TurnFailure(FailureKind.UNSUPPORTED, "Unsupported result unit.")
    values = asdict(request)
    if sum(len(v) for v in values.values() if isinstance(v, str)) > MAX_INPUT + 16:
        raise TurnFailure(FailureKind.LIMIT, "Shorten the calculation to 512 characters.")
    payload = json.dumps(dict(values, allow_correction=allow_correction)).encode()
    response = run_isolated("math", payload, cancel or Cancellation(), timeout=timeout)
    try:
        response["verification"] = Verification(response["verification"])
        for key in ("inputs", "operations"):
            entries = response.get(key, [])
            if (not isinstance(entries, list) or len(entries) > MAX_TOKENS
                    or not all(isinstance(item, str) and 0 < len(item) <= MAX_INPUT for item in entries)):
                raise ValueError
            response[key] = tuple(entries)
        result = MathResult(**response)
        if (not all(isinstance(item, str) for item in (
                result.value, result.detail, result.check, result.decimal, result.correction,
        )) or not result.value or not result.detail or type(result.correction_verified) is not bool
                or result.correction_verified and not result.correction):
            raise ValueError
    except (TypeError, ValueError, KeyError) as error:
        raise TurnFailure(FailureKind.WORKER, "Invalid calculation result.") from error
    return result
