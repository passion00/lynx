"""Translate narrow English/Turkish requests into operations on the local grammar."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum

from lynx_core.isolated import run_isolated
from lynx_core.math_parser import MAX_INPUT, normalize_math
from lynx_core.memory_text import fold
from lynx_core.model_http import Cancellation
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, Verification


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

    def answer(self, concise: bool = False, *, exact: bool = False) -> str:
        if concise and self.verification != Verification.CONTRADICTED:
            return self.value if exact else self.decimal or self.value
        return "\n".join(part for part in (self.detail, self.check, self.correction) if part)


_NUMBER = r"[+-]?(?:[0-9]+(?:[.,][0-9]+)?|[.,][0-9]+)(?:e[+-]?[0-9]+)?"
_UNIT = r"[a-z]+"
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


def concise_requested(prompt: str) -> bool:
    return bool(re.search(
        r"\b(only|just the|one (?:number|word)|yalnizca|sadece|tek kelime\w*)\b", fold(prompt)
    ))


def exact_requested(prompt: str) -> bool:
    return bool(re.search(r"\b(exact|fraction|kesir\w*|tam deger\w*)\b", fold(prompt)))


def math_text(text: str) -> str:
    """Normalize superscripts before Unicode folding flattens them into digits."""
    text = re.sub(r"°\s*([cCfFkK])\b", r"\1", text)
    return " ".join(fold(normalize_math(text)).split())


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


def parse_calculation(prompt: str, *, explicit: bool = False) -> MathRequest | None:
    """Return None for ordinary conversation. Never scan a program for instructions."""
    if len(prompt) > 2048:
        if explicit or _EXPLICIT.match(fold(prompt[:60])):
            raise TurnFailure(FailureKind.LIMIT, "Shorten the calculation to 512 characters.")
        return None
    text = math_text(prompt).rstrip(" ?.")
    if not explicit and re.search(
        r"^(?:please |can you |could you )?(?:simplify|factor|solve|differentiate|integrate|convert|"
        r"sadelestir|coz|turev) | (?:sadelestir|carpanlarina ayir|turevini al)$", text,
    ) and not re.search(r"[\d=^()]|\b[xyzt]\b", text):
        # "Simplify this sentence" and "solve a riddle" are ordinary chat.
        return None
    explicit = explicit or bool(_EXPLICIT.match(text))
    conversion = bool(re.search(r"\b(?:convert|cevir)\b", text))
    text = re.split(
        r"[.?]\s+(?:return|reply|answer|give|number|only|sadece|yalnizca|tek |explain)\b",
        text, maxsplit=1,
    )[0]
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
    unit = re.fullmatch(
        rf"({_NUMBER})\s*({_UNIT})\s+(?:(?:in|to|into|as)\s+|->\s*)({_UNIT})", quantity
    )
    if unit:
        return MathRequest(MathKind.CONVERT, " ".join(unit.groups()))
    unit = re.fullmatch(
        rf"({_NUMBER})\s*({_UNIT})\s+kac\s+({_UNIT})(?:'(?:dir|dur|tir|tur))?(?: yapar| eder)?", text
    )
    if unit:
        return MathRequest(MathKind.CONVERT, " ".join(unit.groups()))
    unit = re.fullmatch(
        rf"({_NUMBER})\s*({_UNIT})(?:'y?[iu])?\s+({_UNIT})(?:'y?[ae])?\s+cevir", text
    )
    if unit:
        from lynx_core.units import turkish_unit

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
        r"(?:for )?f\(x\)\s*=\s*(.+?),\s*(?:find|evaluate) f'\((.+)\)", text
    )
    if not derivative:
        derivative = re.fullmatch(
            r"(?:(?:find )?(?:the )?derivative of|differentiate|d/dx|turev)[: ]+(.+?)"
            r"(?: (?:at|for) (?:[xyzt]\s*=\s*)?(.+))?", text
        )
    if not derivative:
        derivative = re.fullmatch(
            r"(.+?)(?: fonksiyonunun)? turevi(?:ni)?(?: al| alip x\s*=\s*(.+?) noktasindaki degerini)?",
            text,
        )
    if derivative:
        stated = re.search(r"(?:\b(?:at|for|alip) |d/d|f\()([xyzt])(?:\s*=|\)| )", text)
        return MathRequest(MathKind.DERIVATIVE, derivative[1], at=derivative[2] or "",
                           variable=stated[1] if stated else "")
    integral = re.fullmatch(
        r"(?:(?:find )?(?:the )?(?:definite )?integral(?: of)?|integrate|integrali)[: ]+"
        r"(.+?)(?:\s*dx)?(?: from (?:x\s*=\s*)?(.+?) to (?:x\s*=\s*)?(.+))?", text
    )
    if integral:
        if " from " in integral[1]:
            raise TurnFailure(FailureKind.MISSING, "What are the two integration bounds?")
        stated = re.search(r"dx(?: from |$)| from x\s*=", text)
        return MathRequest(MathKind.INTEGRAL, integral[1], variable="x" if stated else "",
                           lower=integral[2] or "", upper=integral[3] or "")
    if "=" in text:
        positive = bool(re.search(r"\bpositive roots?\b", text))
        text = re.sub(r"^(?:(?:find )?(?:the )?(?:positive )?roots? of |solve[: ]+|coz[: ]+)", "", text)
        text = re.sub(r"(?: for x| denklemini coz| denkleminin kokleri| ise x)$", "", text)
        if candidate := _candidate(text):
            return candidate
        if explicit or re.fullmatch(r"[\dxytzpi ()+*/^=.,%-]+", text):
            if text.startswith("=") or text.endswith("="):
                raise TurnFailure(FailureKind.MISSING, "What are the two sides of the equation?")
            return MathRequest(MathKind.SOLVE, text, positive=positive)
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
    values = asdict(request)
    if sum(len(v) for v in values.values() if isinstance(v, str)) > MAX_INPUT + 16:
        raise TurnFailure(FailureKind.LIMIT, "Shorten the calculation to 512 characters.")
    payload = json.dumps(dict(values, allow_correction=allow_correction)).encode()
    response = run_isolated("math", payload, cancel or Cancellation(), timeout=timeout)
    try:
        response["verification"] = Verification(response["verification"])
        result = MathResult(**response)
        if (not all(isinstance(item, str) for item in (
                result.value, result.detail, result.check, result.decimal, result.correction,
        )) or not result.value or not result.detail or type(result.correction_verified) is not bool
                or result.correction_verified and not result.correction):
            raise ValueError
    except (TypeError, ValueError, KeyError) as error:
        raise TurnFailure(FailureKind.WORKER, "Invalid calculation result.") from error
    if request.unit:
        from lynx_core.units import UNITS

        if request.unit not in {v.symbol for v in UNITS.values()} | {"m²", "mm²", "cm²"}:
            raise TurnFailure(FailureKind.UNSUPPORTED, "Unsupported result unit.")
        result = replace(result, detail=f"{result.detail} {request.unit}")
    return result
