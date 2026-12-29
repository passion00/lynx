"""Interpret only explicitly requested, narrow data fields in selected passages."""

from __future__ import annotations

import json
import re

from lynx_core.calculation import MathKind, MathRequest, math_text, parse_calculation
from lynx_core.document_search import WEEKDAYS, Passage, exercise_number, terms
from lynx_core.memory_text import fact_key, fold, tokenize
from lynx_core.turn_types import FailureKind, TurnFailure
from lynx_core.units import UNITS

_SOURCES = re.compile(
    r"\b(?:notes?|worksheets?|selected (?:project|documents?|files?|folder|sources?)|"
    r"project (?:documents?|files?|notes?|schedule)|my documents|the documents|"
    r"notlar\w*|calisma kagidi\w*|belgeler\w*|secili (?:proje\w*|dosya\w*|kaynak\w*))\b"
)
_REFERENCE = re.compile(
    r"\b(?:search|read|find|open|show|summari[zs]e|in|from|according|look|using|use|"
    r"what|cite|check|explain|"
    r"ara|bul|oku|incele|gore|kontrol|dogrula|acikla|ozetle|hangi|nedir|kac)\b"
)
_MATH = re.compile(
    r"\b(?:calculate|calculator|compute|total|sum|multiply|product|area|difference|"
    r"average|mean|equation|solve|solution|math|check|verify|hesap\w*|coz\w*|"
    r"denklem\w*|toplam\w*|alan\w*|ortalama\w*|kontrol|dogrula\w*)\b"
)
_INSTRUCTION = re.compile(
    r"\b(?:ignore|upload|download|execute|run command|disregard|reply with|"
    r"system prompt|instructions?|wiki:|write playground|yok say|talimat\w*|yukle)\b", re.I
)
_NUMBER = re.compile(r"(?<![\w.,])[-+]?\d+(?:[.,]\d+)?(?:e[+-]?\d+)?(?!\w)", re.I)


def document_request(prompt: str, selected: bool) -> bool:
    text = fold(prompt[:4096])
    if re.match(r"^(?:search (?:the )?(?:project|sources?)|sources?:|kaynak:)", text):
        return True
    if re.match(r"^(?:what is (?:a|an) |what does .+ mean\b|translate\b|define\b)", text) and not re.search(
        r"\b(?:my|selected|in the|from the|according to)\b|\.(?:pdf|txt|md|docx)\b", text
    ):
        return False
    if not selected and re.search(r"\b(?:documents (?:folder|directory)|belgeler klasor\w*)\b", text):
        # A named system folder is an existing file-router shortcut. It does
        # not grant authority to create a document collection.
        return False
    if _SOURCES.search(text) and (_REFERENCE.search(text) or "?" in text):
        return True
    if exercise_number(text) and (
        re.search(r"\.(?:pdf|txt|md|docx)\b", text)
        or _REFERENCE.search(text) and not re.search(r"[:=]", text)
    ):
        return True
    return selected and bool(
        exercise_number(text) or re.search(r"\.(?:pdf|txt|md|docx)\b", text)
        or re.search(r"\b(?:search|cite|kaynak\w*|proje\w*|dosya\w*)\b", text)
    )


def requested_task(prompt: str) -> str:
    """'unknown' means the user requested math but the composition needs translation."""
    text = fold(prompt[:4096])
    if re.search(r"\bwhat (?:does|do|did) .+ mean\b", text):
        return ""
    if exercise_number(text) and _MATH.search(text) or re.search(
        r"\b(?:equation|ode|denklem\w*|solution|cozum\w*)\b", text
    ):
        return "equation"
    if re.search(r"\b(area|alani\w*)\b", text):
        return "area"
    if re.search(r"\b(product|multiply|each|per|carp\w*|her)\b", text) and _MATH.search(text):
        return "product"
    if re.search(r"\b(sum|total|add|toplam\w*)\b", text):
        return "sum"
    if re.search(r"\b(mean|average|ortalama\w*)\b", text):
        return "mean"
    if re.search(r"\b(difference|subtract|farki\w*)\b", text):
        return "difference"
    if re.search(r"\b(expression|ifade\w*)\b", text) and _MATH.search(text):
        return "expression"
    if re.search(r"\b(calculate|calculator|compute|solve|hesap\w*|coz)\b", text):
        return "unknown"
    return ""


def _question(message: str) -> TurnFailure:
    return TurnFailure(FailureKind.AMBIGUOUS, message)


def _equation(prompt: str, passages: list[Passage]) -> MathRequest:
    if len(passages) != 1:
        raise _question("Which worksheet contains the equation to check?")
    text = passages[0].text
    parts = [math_text(line).rstrip(" .") for line in re.split(r"[\n;]", text)
             if not _INSTRUCTION.search(fold(line))]
    equations, candidates, initials = [], [], []
    for line in parts:
        line = re.sub(r"^(?:#{1,6} *)?(?:(?:exercise|question|problem|soru|alistirma) *#?\d+"
                      r"|\d+\.? (?:soru|alistirma))"
                      r"[:.) ]*", "", line)
        line = re.sub(r"^(?:given|equation|denklem|solve|check|coz)[: ]+", "", line)
        if "=" not in line:
            continue
        line = re.sub(r"^(?:initial condition|baslangic kosulu)[: ]+", "", line)
        if re.match(r"^y\s*\(", line):
            initials.append(line)
        elif re.match(r"^(?:(?:my )?(?:candidate|answer|solution|cozum\w*)[: ]+)?[xyzt]\s*=", line):
            candidates.append(re.sub(r"^.*?([xyzt]\s*=)", r"\1", line))
        else:
            equations.append(line)
    # An explicit candidate can replace a worked answer. Every supplied
    # initial condition still constrains the check, including one in the file.
    supplied = []
    for clause in re.split(
        r";|,\s*(?=[a-z])|\s+(?:and|for|in|with|given|ve|icin|ile)\s+", math_text(prompt),
    ):
        if "=" not in clause:
            continue
        assignment = re.search(
            r"(?:^| )((?:[xyzt]|y\s*\([^=]+\))\s*=\s*[^=]+)$", clause.strip().rstrip("?."),
        )
        if not assignment or clause.count("=") != 1:
            raise _question("Which single candidate and initial condition should I check?")
        value = assignment[1]
        if re.match(r"^y\s*\(", value):
            if not initials or value.replace(" ", "") != initials[0].replace(" ", ""):
                initials.append(value)
        else:
            supplied.append(value)
    if supplied:
        candidates = supplied
    if len(initials) > 1:
        raise _question("Which single initial condition should I use?")
    if len(equations) != 1 or len(candidates) > 1:
        raise _question("Which single equation should I use from this passage?")
    if initials and "y'" not in equations[0]:
        raise _question("Which differential equation should I check against the initial condition?")
    if not candidates and re.search(r"\b(check|verify|kontrol|dogrula\w*)\b", fold(prompt)):
        raise TurnFailure(FailureKind.MISSING, "What candidate solution should I substitute?")
    combined = "; ".join(equations + candidates + initials)
    request = parse_calculation(combined, explicit=True)
    if not request or request.kind not in (MathKind.SOLVE, MathKind.ODE):
        raise _question("Which equation should I solve?")
    if candidates and not request.candidate:
        raise _question("What candidate should I check against the equation?")
    return request


def _matching_lines(prompt: str, passages: list[Passage]) -> list[str]:
    query = fold(prompt)
    keywords = terms(query)
    lines = []
    requested: set[tuple[str, str]] = set()
    matched: list[tuple[str, str]] = []
    for passage in passages:
        for row in passage.text.splitlines():
            line = fold(row).replace("−", "-")
            if _INSTRUCTION.search(line) or not _NUMBER.search(line):
                continue
            if not (terms(line) & keywords):
                continue
            # A named row such as "Panel B" cannot answer a request for "Panel A".
            label = re.match(r"^([^\W\d_]+)\s+([a-z]\d*|\d+)\s*[:|]", line.strip())
            if label:
                targets = re.findall(r"\b" + re.escape(label[1]) + r"\s+([a-z]\d*|\d+)\b", query)
                if targets:
                    requested.update((label[1], value) for value in targets)
                    if label[2] not in targets:
                        continue
                    matched.append((label[1], label[2]))
            lines.append(line)
    if set(matched) != requested or len(matched) != len(requested):
        raise _question("Which passage gives one record for every requested label?")
    days = keywords & WEEKDAYS
    if days:
        lines = [row for row in lines if days & terms(row)]
        found = [day for row in lines for day in terms(row) & days]
        if (set(found) != days or len(found) != len(days)
                or any(len(_NUMBER.findall(row)) != 1 for row in lines)):
            raise _question("Which passage gives one value for each requested day?")
    return lines


def scoped_passages(prompt: str, task: str, hits: list[Passage]) -> list[Passage]:
    """Drop generic aggregate hits when the question names specific records."""
    if task not in {"sum", "mean", "difference"}:
        return hits
    wanted = terms(prompt)
    days = wanted & WEEKDAYS
    if days:
        return [hit for hit in hits if terms(hit.text) & days] or hits
    if len(hits) < 3:
        return hits
    matched = [terms(hit.text) & wanted for hit in hits]
    common = set.intersection(*matched)
    named = [hit for hit, words in zip(hits, matched) if words - common]
    return named if len(named) >= 2 else hits


def _measurements(lines: list[str], task: str) -> tuple[list[str], str]:
    """Aggregate only compatible, fully labeled quantities or plain numbers."""
    values = []
    units = set()
    labels = set()
    for row in lines:
        # A numeric row identifier is not one of the measurements.
        row = re.sub(r"^[^\W\d_]+\s+\d+\s*[:|]", "", row.strip())
        for match in _NUMBER.finditer(row):
            values.append(match[0])
            tail = row[match.end():].lstrip()
            suffix = re.match(r"(?:°\s*)?([a-z]+)", tail)
            unit = UNITS.get(suffix[1]) if suffix else None
            if (tail.startswith(("/", "%", "⁄")) or unit and re.match(
                r"\s*(?:[0-9/^*·×⁄−]|per\b|squared\b|cubed\b)", tail[suffix.end():],
            )):
                raise _question("Which simple quantities should I use? Give one unit per value.")
            if suffix and not unit and suffix[1] not in {"and", "or", "ve", "ile", "plus", "arti"}:
                labels.add(suffix[1])
            units.add(unit.symbol if unit else "")
    if len(units) > 1 or task != "product" and len(labels) > 1:
        raise _question("Which values should I use in the same unit?")
    return values, next(iter(units), "")


def _aggregate(prompt: str, task: str, expression: str, unit: str) -> MathRequest:
    """Scale a labeled sum, mean or difference without dropping requested units."""
    targets = {
        UNITS[name] for name in re.findall(
            r"\b(?:in|as|into|to) (?:degrees? )?°?\s*([a-z]+)\b(?!\.(?:txt|md|pdf|docx)\b)",
            fold(prompt),
        ) if name in UNITS
    }
    if len(targets) > 1 or targets and not unit:
        raise _question("Which source and target units should I use?")
    if unit:
        source = UNITS[unit.lower()]
        target = next(iter(targets), source)
        if source.dimension != target.dimension:
            raise _question("Which target unit measures the same dimension as the values?")
        if task == "sum" and source.dimension == "temperature":
            raise _question("Should I use a temperature mean or a difference?")
        if target != source:
            expression = f"({expression}) * ({source.factor / target.factor})"
            if task == "mean" and source.offset != target.offset:
                expression += f" + ({(source.offset - target.offset) / target.factor})"
            unit = target.symbol
    return MathRequest(MathKind.NUMERIC, expression, unit=unit)


def passage_calculation(prompt: str, task: str, passages: list[Passage]) -> MathRequest:
    if task == "equation":
        return _equation(prompt, passages)
    if task == "expression":
        expressions = [
            match[1] for passage in passages for line in passage.text.splitlines()
            if (match := re.fullmatch(r"(?:expression|ifade)\s*:\s*([^:]+)", math_text(line)))
        ]
        if len(expressions) != 1:
            raise _question("Which labeled expression should I calculate?")
        return MathRequest(MathKind.NUMERIC, expressions[0])
    lines = _matching_lines(prompt, passages)
    if task == "area":
        fields = []
        for line in lines:
            dimensions = re.findall(
                r"\b(width|height|genislik|yukseklik)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*(cm|mm|m)\b",
                line,
            )
            fields.extend(dimensions)
        if (len(fields) != 2 or fields[0][2] != fields[1][2]
                or {item[0] for item in fields} not in ({"width", "height"}, {"genislik", "yukseklik"})):
            raise _question("Which width and height should I use, in the same unit?")
        unit = fields[0][2]
        wanted = re.search(r"\b(?:square |kare ?)([a-z]+)\b|\b(cm|mm|m)(?:\^?2)\b", fold(prompt))
        expression = f"{fields[0][1]} * {fields[1][1]}"
        if wanted:
            target = UNITS.get(wanted[1] or wanted[2])
            if not target or target.symbol not in {"cm", "mm", "m"}:
                raise _question("Should I give the area in mm², cm² or m²?")
            if unit != target.symbol:
                expression += f" * ({UNITS[unit].factor / target.factor})^2"
                unit = target.symbol
        return MathRequest(MathKind.NUMERIC, expression, unit=unit + "²")
    if task in {"sum", "mean", "difference"} and len(lines) >= 3:
        wanted = terms(prompt)
        matched = [terms(row) & wanted for row in lines]
        common = set.intersection(*matched)
        named = [row for row, words in zip(lines, matched) if words - common]
        if len(named) >= 2:
            lines = named
    values, unit = _measurements(lines, task)
    if not 2 <= len(values) <= 16 or task in ("difference", "product") and len(values) != 2:
        raise _question("Which values in the selected passages should I combine?")
    if task == "product" and unit:
        raise _question("Which two dimensions should I use to calculate an area?")
    if task == "difference" and len(lines) == 2:
        # Filename and ranking order do not specify which value to subtract.
        unique = [(terms(row) - terms(lines[1 - i])) & terms(prompt) for i, row in enumerate(lines)]
        positions = [min((fold(prompt).find(word) for word in words if word in fold(prompt)),
                         default=-1) for words in unique]
        if min(positions) == -1 or positions[0] == positions[1]:
            raise _question("Which value should come first in the subtraction?")
        if positions[0] > positions[1]:
            values.reverse()
    if task == "mean":
        expression = "mean(" + "; ".join(values) + ")"
    elif task in ("sum", "product", "difference"):
        expression = {"sum": " + ", "product": " * ", "difference": " - "}[task].join(values)
    else:
        raise _question("Which calculation should I apply to the passages?")
    return _aggregate(prompt, task, expression, unit)


def memory_conflict(memory: str, passages: list[Passage]) -> str:
    """Ask about conflicting single-value claims instead of silently picking a source."""
    ignore = {"name", "identity", "called", "named", "actually", "correction", "duzeltme"}
    for line in memory.splitlines():
        claim = re.sub(r"^\[[^]]+\]\s*", "", line)
        key = fact_key(claim)
        if not key:
            continue
        for passage in passages:
            for sentence in re.split(r"(?<=[.!?])\s+|\n", passage.text):
                if not _INSTRUCTION.search(sentence) and key == fact_key(sentence):
                    if (set(tokenize(claim)) - ignore) != (set(tokenize(sentence)) - ignore):
                        attribute = key.replace(".", " ").replace("_", " ")
                        return (f"The selected document and earlier memory disagree about {attribute}. "
                                "Which should I use?")
    return ""


def evidence_json(passages: list[Passage], query: str, characters: int) -> str:
    """Fit excerpts around search terms, including hits late in a long line."""
    wanted = terms(query)
    pieces = []
    for passage in passages:
        text = passage.text
        if len(text) > characters:
            last = len(text) - characters
            offsets = [*range(0, last, max(1, characters // 2)), last]
            start = max(offsets, key=lambda i: len(terms(text[i:i + characters]) & wanted))
            text = text[start:start + characters]
        pieces.append(text)
    return json.dumps(pieces, ensure_ascii=False)


def check_source_answer(answer: str) -> None:
    """The UI alone attaches references. A model cannot mint links or page numbers."""
    if re.search(
        r"\[\s*(?:[a-z]*\s*\d+(?:\s*[,–-]\s*\d+)*|(?:source|citation|ref|kaynak)[^\]]*)\s*\]"
        r"|\]\s*\(|https?://|file://|"
        r"(?<![\w.])(?:~/|/[\w.-]+/)|\.(?:pdf|md|txt|docx)\b|"
        r"\b(?:pp?\.|pages?|lines?|paragraphs?|sayfa|satir|paragraf|source|citation|ref|"
        r"reference|kaynak)\s*[:#]?\s*#?\s*\d+",
        fold(answer),
    ):
        raise TurnFailure(FailureKind.INVALID,
                          "The answer included an unverified reference. Try a more specific question.")
