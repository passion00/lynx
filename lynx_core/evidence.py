"""Interpret only explicitly requested, narrow data fields in selected passages."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from fractions import Fraction

from lynx_core.calculation import (
    MathKind, MathRequest, MathResult, equation_variable, math_text, numeric_detail, parse_calculation,
    stated_variable,
)
from lynx_core.document_search import (
    WEEKDAYS, Passage, exercise_number, named_files, record_keywords, record_query,
    record_terms, terms,
)
from lynx_core.math_parser import literal
from lynx_core.measurement_context import SourceRecord, contextual_records, inventory_records
from lynx_core.memory_text import fact_key, fold, tokenize
from lynx_core.record_evidence import (
    Evidence, Observation, Reason, RecordQuestion, quantities, without_metadata,
)
from lynx_core.record_forms import Actor
from lynx_core.record_selection import (
    DAILY, GROUPED_NUMBER, RecordLabel, RecordScope, RowRole, activities, expand_range,
    record_scope, row_role, separate_step,
)
from lynx_core.turn_types import FailureKind, TurnFailure
from lynx_core.units import AREA_UNITS, UNITS, Unit, fold_units

_SOURCES = re.compile(
    r"\b(?:notes?|worksheets?|selected (?:project|documents?|files?|folder|sources?)|"
    r"project (?:documents?|files?|notes?|schedule)|my documents|the documents|"
    r"notlar\w*|calisma kagidi\w*|belgeler\w*|secili (?:proje\w*|dosya\w*|kaynak\w*))\b"
)
_REFERENCE = re.compile(
    r"\b(?:search|read|find|open|show|summari[zs]e|in|from|according|look|using|use|"
    r"what|cite|review|check|explain|"
    r"ara|bul|oku|incele|gozden gecir|gore|kontrol|dogrula|acikla|ozetle|hangi|nedir|kac)\b"
)
_MATH = re.compile(
    r"\b(?:calculate|calculator|compute|convert|cevir|total|sum|multiply|product|area|difference|subtract|"
    r"average|mean|equation|solve|solution|math|check|verify|hesap\w*|coz\w*|"
    r"denklem\w*|toplam\w*|alan\w*|ortalama\w*|kontrol|dogrula\w*|cikar\w*|fark\w*|carp\w*)\b"
)
_INSTRUCTION = re.compile(
    r"\b(?:ignore|upload|download|execute|run command|disregard|reply with|"
    r"system prompt|instructions?|wiki:|write playground|yok say|talimat\w*|yukle)\b", re.I
)
_NUMBER = re.compile(r"(?<![\w.,])[-+]?(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:e[+-]?\d+)?", re.I)
_ROW_NUMBER = re.compile(r"^[^\W\d_]+\s+\d+\s*[:|]")
_NAMED_ROW = re.compile(r"^([^\W\d_]+)\s+([a-z]\d*|\d+)\s*[:|=]")
_PRODUCT = r"product|multiply|carp\w*"


def note_advice(prompt: str) -> bool:
    """Advice about taking or organizing notes doesn't require a private source."""
    text = fold(prompt[:4096]).strip()
    if not re.search(r"\b(?:notes?|notlar\w*|not tut\w*)\b", text):
        return False
    if exercise_number(text) or re.search(
        r"\.(?:pdf|txt|md|docx)\b|\b(?:worksheet\w*|selected|secili|notlar\w*(?:da|de|dan|den|daki|deki)|"
        r"(?:in|from|using|according to|based on) (?:my |the |our )?(?:\w+ )?notes?|"
        r"notes? (?:say|show|describe|mention|contain|recommend)\w*|"
        r"ara|bul|oku|incele|gozden gecir|ozetle|kontrol et)\b|"
        r"^(?:please |can you |could you )?(?:search|read|find|open|show(?! me how)|"
        r"summari[zs]e|cite|use|review)\b",
        text,
    ):
        return False
    return bool(re.search(
        r"\b(?:how (?:to|can i|do i|should i|could i|can we)|should i|tips?|advice|strategies|"
        r"techniques?|ways? (?:to|of)|best ways?|note[- ]taking|nasil|ipuc\w*|yardim et\w*|"
        r"yardim eder\w*|tavsiye\w*|oner\w*|yontem\w*)\b", text,
    ))


def document_request(prompt: str, selected: bool) -> bool:
    text = fold(prompt[:4096])
    if re.match(r"^(?:search (?:the )?(?:project|sources?)|sources?:|kaynak:)", text):
        return True
    if note_advice(prompt):
        return False
    if re.match(r"^(?:what is (?:a|an) |what does .+ mean\b|translate\b|define\b)", text) and not re.search(
        r"\b(?:my|selected|in the|from the|according to)\b|\.(?:pdf|txt|md|docx)\b", text
    ):
        return False
    if not selected and re.search(r"\b(?:documents (?:folder|directory)|belgeler klasor\w*)\b", text):
        # A named system folder is an existing file-router shortcut. It does
        # not grant authority to create a document collection.
        return False
    if _SOURCES.search(text) and (_REFERENCE.search(text) or _MATH.search(text) or "?" in text):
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
    text = record_query(prompt[:4096])
    if re.search(r"\bwhat (?:does|do|did) .+ mean\b", text):
        return ""
    if exercise_number(text) and _MATH.search(text) or re.search(
        r"\b(?:equation|ode|denklem\w*|solution|cozum\w*)\b", text
    ):
        # A worksheet equation is one bounded solve or substitution. It
        # cannot supply a verified intermediate answer for further arithmetic.
        if re.search(
            r"\b(?:then|after that|sonra|ardindan)\b(?!\s+(?:check|verify|explain|kontrol|acikla)\b)|"
            r"(?:\b(?:and|ve)\b|[,.?;])\s*(?:add|subtract|multiply|divide|double|halve|round|"
            r"square|convert|sonuc\w*|ekle|cikar|carp|bol|yuvarla|cevir)\b|"
            r"\b(?:result|answer|value|solution)\s*(?:plus|minus|times|divided|[+*/-])", text,
        ):
            raise _question("Which single equation or substitution should I check before further operations?")
        return "equation"
    follow = None
    if _MATH.search(text) or re.search(r"\b(?:minus|add|eksi)\b", text):
        text, follow = separate_step(text)
    if re.search(
        r"\b(?:result|answer|value) (?:plus|minus|times|divided|multiplied|[+*/-])|"
        r"\bsonuc(?:a|tan|u)\s+[-+]?\d",
        text,
    ):
        raise _question("Which single calculation should I apply to the records before any further steps?")
    operations = {
        name for name, pattern in (
            ("area", r"area|alani\w*"),
            ("mean", r"mean|average|ortalama\w*"),
            ("difference", r"difference|subtract|minus|eksi|fark(?:i\w*)?|cikar\w*"),
            ("product", _PRODUCT),
            ("sum", r"sum|total|add|toplam\w*"),
        ) if re.search(rf"\b(?:{pattern})\b", text)
    }
    if follow and not operations.intersection({"sum", "mean", "difference"}):
        raise _question("Which total, mean or difference should the final operation follow?")
    if operations == {"sum", "mean"} and DAILY.search(text) and re.search(
        r"\b(?:daily total|(?:mean|average) (?:of (?:the )?)?total|"
        r"ortalama (?:gunluk )?toplam\w*|gunluk toplam\w* ortalama\w*)\b", text
    ):
        return "mean"
    if len(operations) > 1:
        raise _question("Which single operation should I apply to the records?")
    # A rate can imply a product in a count question. It never changes
    # an explicit operation such as an average per day into multiplication.
    if not follow and operations <= {"sum"} and re.search(r"\b(each|per|her)\b", text) and _MATH.search(text):
        return "product"
    if operations:
        return operations.pop()
    if re.search(r"\b(convert|cevir)\b", text):
        return "convert"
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
    variable = equation_variable(record_query(math_text(prompt)).rstrip(" ?."))
    if request.kind == MathKind.ODE:
        stated_variable(variable, "y")
        return request
    return replace(request, variable=stated_variable(request.variable, variable))


def record_targets(query: str, task: str) -> frozenset[str]:
    """Only explicit record selections can narrow an otherwise complete search."""
    if task not in {"sum", "mean", "difference", "area", "convert"} or terms(query) & WEEKDAYS:
        return frozenset()
    text = fold(query)
    # A rectangle has a single subject. It may be named with the dimensions
    # long before the request for its area. Bind the identifier from the
    # question for ranking, row selection and the independent inventory scan.
    marked: dict[str, set[str]] = {}
    for noun, key in re.findall(r"\b([^\W\d_]+)\s+([a-z]\d*|\d+)\b(?!\.\w+)", text):
        if terms(noun):
            marked.setdefault(noun, set()).add(key)
    labels = {f"{noun} {key}" for noun, keys in marked.items()
              if task == "area" or len(keys) > 1 for key in keys}
    if task == "area":
        # Keep explicit area subjects even with a stop word as the noun
        # or a Turkish possessive suffix attached to the identifier.
        heading = r"([^\W\d_]+\s+(?:[a-z]\d*|\d+))"
        panel = (re.search(r"\b(?:area of (?:the )?|alan[i]? )" + heading + r"\b", text)
                 or re.search(r"\b" + heading + r"(?:['’]?n?in)?\s+alani\w*\b", text))
        if panel:
            labels.add(" ".join(panel[1].split()))
        if len(labels) > 1:
            raise _question("Which single record supplies both the width and height?")
    if labels:
        return frozenset(labels)
    if task not in {"sum", "mean", "difference"}:
        return frozenset()
    series = re.search(r"\b(?:for|of) ((?:\w+,\s*)+\w+,? and \w+)\b(?!\.\w+)", text)
    if series:
        return frozenset(terms(series[1]))
    pair = re.search(r"\bsubtract (.+?) from (.+)", text)
    if not pair:
        pair = re.search(r"\b(?:between|of) ([^,;.]+?) and ([^,;.]+)", text)
    if not pair:
        pair = re.search(r"\bfor ([^,;.]+?) and ([^,;.]+)", text)
    if not pair:
        return frozenset()
    left, right = terms(pair[1]), terms(pair[2])
    if len(left - right) == len(right - left) == 1 and all(word.isalpha() for word in left ^ right):
        return frozenset(left ^ right)
    return frozenset()


def selection(query: str, task: str) -> RecordScope | None:
    if task not in {"sum", "mean", "difference", "convert"}:
        return None
    if task == "difference" and re.search(r"\bsubtract\b", query) and not re.search(r"\bfrom\b", query):
        raise _question("Which value should I subtract from which other value?")
    scope = record_scope(query, record_targets(query, task))
    if scope.group_by and task != "mean":
        raise _question("Should I calculate one total or the average of the daily totals?")
    return scope


def _matching_lines(
    query: str, task: str, passages: list[Passage], named: set[str],
    surroundings: Iterable[SourceRecord] | None,
) -> tuple[list[SourceRecord], tuple[Evidence, ...]]:
    scope = selection(query, task)
    keywords = record_keywords(query)
    labels = record_targets(query, task)
    days = set(scope.days) if scope else keywords & WEEKDAYS
    contributed = set()
    records = []
    requested: set[tuple[str, str]] = set()
    matched: list[tuple[str, str]] = []
    found_labels: list[str] = []
    dated: dict[str, list[set[str]]] = {}
    has_average = False
    sources = {(p.citation.collection_id, p.citation.revision, p.citation.passage_id): p
               for p in passages}
    ranked = list(inventory_records(
        (*source, row.strip()) for source, passage in sources.items()
        for row in passage.text.splitlines() if row.strip()
    ))
    occurrences = set(ranked)

    def matches(record: SourceRecord) -> bool:
        if record not in occurrences:
            return False
        if scope:
            return scope.matches(record.text)
        return bool(terms(record.text) & (days or keywords)
                    and (not labels or record_terms(record.text) & labels))

    # A status need not have ranked. Only original, cited occurrences can
    # supply values, and their arithmetic order is independent of the scan.
    ordered = ranked if surroundings is None else surroundings
    journal = []
    candidates = {}
    for record, role in contextual_records(ordered, scope, matches, row_role):
        if record.evidence is not None:
            journal.append(record.evidence)
        if role not in (RowRole.CONTEXT, RowRole.EXCLUDED):
            candidates[record] = record, role
    for hit in ranked:
        if hit not in candidates:
            continue
        record, role = candidates[hit]
        row = record.text
        line = fold_units(without_metadata(row)).replace("−", "-").strip()
        # A named row such as "Panel B" cannot answer a request for "Panel A".
        heading = _NAMED_ROW.match(line.strip())
        if heading:
            targets = re.findall(r"\b" + re.escape(heading[1]) + r"\s+([a-z]\d*|\d+)\b", query)
            if targets:
                requested.update((heading[1], value) for value in targets)
                if heading[2] not in targets:
                    continue
                matched.append((heading[1], heading[2]))
        if not _NUMBER.search(_ROW_NUMBER.sub("", line.strip())):
            raise _question("Which record supplies the missing measurement?")
        if _INSTRUCTION.search(line):
            raise _question("Which record gives the measurement separately from the instructions?")
        if role == RowRole.SUMMARY:
            raise _question("Which individual measurements should I use without counting a summary twice?")
        if role == RowRole.INTENTION:
            raise _question("Should I use only completed measurements and leave out plans and targets?")
        if role == RowRole.UNCERTAIN:
            if isinstance(item := record.evidence, Observation):
                if item.reason == Reason.AUTHOR:
                    raise _question("Whose measurements should I include in this calculation?")
                if item.reason == Reason.ROUTE:
                    raise _question("Which routes were completed, and what distance was covered?")
                turkish = re.search(r"\b(?:notlar\w*|toplam|agirlik|mesafe\w*|nedir|kac)\b", query)
                if item.reason == Reason.AMBIGUOUS_TARGET:
                    raise _question("Bu değişiklik hangi kaydı veya kayıtları etkiliyor?" if turkish else
                                    "Which labeled measurements does the change affect?")
                if item.reason == Reason.CONFLICT:
                    raise _question("Hangi kaydı ayrı ve geçerli bir ölçüm olarak kullanmalıyım?" if turkish else
                                    "Which labeled measurements are valid, distinct and complete?")
                if item.reason == Reason.SECTION:
                    raise _question("Which labeled measurements are exact and completed?")
            raise _question("What exact value was actually measured for each record?")
        if role == RowRole.AVERAGE:
            if task != "mean":
                raise _question("Which individual measurements should I use instead of averages?")
            has_average = True
        if GROUPED_NUMBER.search(line):
            raise _question("Is the comma a decimal point? Please use digits without grouping separators.")
        if scope and (len(_NUMBER.findall(_ROW_NUMBER.sub("", line.strip()))) != 1
                      or re.search(r"\b(?:pending|missing|unavailable|eksik|yok)\b", line)):
            raise _question("Which single measurement belongs to each record?")
        if scope:
            label = RecordLabel.parse(row)
            key = label.fields
            if (re.search(r"\b(?:and|or|ve|veya|ile)\b|[&+/]", label.text)
                    or len(activities(key)) > 1):
                raise _question("Which separate measurement belongs to each requested label?")
            if row_days := key & WEEKDAYS:
                # "Monday" and "Monday distance" can describe the very
                # same measurement. Walking and driving are distinct.
                fields = key - WEEKDAYS - {scope.quantity}
                other = dated.setdefault(next(iter(row_days)), [])
                if len(row_days) != 1 or any(fields <= old or old <= fields for old in other):
                    raise _question("Which single current measurement belongs to each day and field?")
                other.append(fields)
        if labels:
            # Use the same label grammar as retrieval. An area row has
            # two dimensions and only its heading identifies the record.
            words = label.words if scope else record_terms(line)
            found_labels.extend(words & labels)
        records.append(record)
        contributed.add(sources[record.source].citation.filename)
    lines = [record.text for record in records]
    if scope and scope.quantity == "distance" and task in ("sum", "mean"):
        fields = [RecordLabel.parse(row).fields for row in lines]
        if {"distance"} in fields and any(activities(key) or key & WEEKDAYS for key in fields):
            raise _question("Which activity or day does each distance belong to? Leave out any totals.")
    if has_average and any(terms(row) & WEEKDAYS or activities(terms(row)) for row in lines):
        raise _question("Which individual measurements should I average without mixing in summaries?")
    if named - contributed:
        raise _question("Which labeled value should I use from each named file?")
    if set(matched) != requested or len(matched) != len(requested):
        raise _question("Which passage gives one record for every requested label?")
    if labels:
        repeated = task in {"sum", "mean"} and labels <= activities(set(labels))
        if (set(found_labels) != labels or len(found_labels) != len(lines)
                or not repeated and len(lines) != len(labels)):
            raise _question("Which passage gives one record for every requested label?")
    if days:
        found = [day for row in lines for day in terms(row) & days]
        if (set(found) != days or len(found) != len(lines)
                or task != "sum" and not (scope and scope.group_by) and len(lines) != len(days)
                or any(len(_NUMBER.findall(_ROW_NUMBER.sub("", without_metadata(row).strip()))) != 1
                       for row in lines)):
            if scope and scope.quantity:
                raise scope.missing()
            raise _question("Which passage gives one value for each requested day?")
        if scope:
            records.sort(key=lambda item: next(i for i, day in enumerate(scope.days) if day in terms(item.text)))
    return records, tuple(journal)


def _subtraction(prompt: str, lines: list[SourceRecord]) -> list[SourceRecord]:
    """Bind the minuend and subtrahend to distinct row labels, never to rank."""
    unclear = _question("Which value should I subtract from which other value?")
    if len(lines) != 2:
        raise unclear

    def words(phrase: str) -> set[str]:
        # Search ignores short stop words such as the A in "Panel A".
        return terms(phrase) | set(re.findall(r"\b[a-z]\b", phrase))

    labels = []
    for record in lines:
        labels.append(words(RecordLabel.parse(record.text).text))
    unique = [labels[i] - labels[1 - i] for i in range(2)]

    def position(phrase: str) -> int:
        tokens = words(phrase)
        found = [i for i, label in enumerate(unique) if label & tokens]
        if len(found) != 1:
            raise unclear
        return found[0]

    text = fold(prompt).replace("’", "'")
    if match := re.search(r"\bsubtract (.+?) from (.+)", text):
        first, second = position(match[2]), position(match[1])
    elif match := re.search(r"\bfrom (.+?)\bsubtract (.+)", text):
        first, second = position(match[1]), position(match[2])
    elif re.search(r"\bcikar\w*\b", text):
        # Turkish marks the starting value with the ablative, in either order.
        bases = re.findall(r"\b(\w+?)'?n?(?:dan|den|tan|ten)\b", text)
        first = position(" ".join(bases))
        second = 1 - first
        if not unique[second] & words(text):
            raise unclear
    elif match := (
        re.fullmatch(r"(.+?) (?:minus|eksi) (.+)", text)
        or re.search(r"\bdifference (?:between|of) (.+?) and (.+)", text)
        or re.match(r"(.+?) (?:ile|ve) (.+?) (?:arasindaki )?fark\w*", text)
    ):
        first, second = position(match[1]), position(match[2])
    else:
        raise unclear
    if first == second:
        raise unclear
    return [lines[first], lines[second]]


def _unit(name: str) -> Unit | None:
    unit = UNITS.get(name)
    if unit is None and name.lower() in UNITS:
        raise _question("Which unit symbol should I use? Check the capitalization of the prefix.")
    return unit


def _measurements(
    records: list[SourceRecord], task: str, *, implicit_product: bool,
) -> tuple[list[str], Unit | None]:
    """Project the proposed quantities, preserving the literal spelling and unit."""
    values = []
    units = set()
    labels = set()
    for record in records:
        observation = record.evidence
        amounts = observation.quantities if isinstance(observation, Observation) else quantities(record)
        text = without_metadata(record.text)
        if task == "difference" and len(amounts) != 1:
            raise _question("Which two labeled values should I subtract?")
        for amount in amounts:
            if amount.value is None:
                raise _question("Which shorter exact measurement should I use?")
            values.append(amount.number)
            tail = fold_units(text[amount.span.start + len(amount.number):]).lstrip()
            suffix = re.match(r"(?:°\s*)?([a-zA-Z]+)", tail)
            unit = _unit(suffix[1]) if suffix else None
            if unit != amount.unit:
                raise _question("Which unit belongs to this measurement?")
            if unit and unit.dimension == "temperature":
                unit.to_standard(amount.value)
            if (tail.startswith(("/", "%", "⁄")) or unit and re.match(
                r"\s*(?:[0-9/^*·×⁄−]|per\b|squared\b|cubed\b)", tail[suffix.end():],
            )):
                raise _question("Which simple quantities should I use? Give one unit per value.")
            if suffix and not unit and suffix[1] not in {"and", "or", "ve", "ile", "plus", "arti"}:
                labels.add(suffix[1])
            units.add(unit)
    if len(units) > 1 or task != "product" and len(labels) > 1:
        raise _question("Which values should I use in the same unit?")
    if (implicit_product and len(labels) < 2
            and not any(re.search(r"\b(?:per|each|her)\b", record.text) for record in records)):
        raise _question("Which record gives the count and which gives the quantity per item?")
    return values, next(iter(units), None)


def measurement_query(prompt: str, task: str) -> tuple[str, Unit | None, Unit | None]:
    """Return the search text and any source and target unit constraints."""
    if task not in {"sum", "difference", "mean", "product", "convert", "area"}:
        return prompt, None, None
    base, _ = separate_step(prompt.replace("²", "^2"))
    text = expand_range(re.sub(r"\bin total\b", " ", base), task)
    source = None
    targets: set[Unit] = set()

    if specified := re.search(r"\bfrom (?:degrees? )?°?\s*([a-zA-Z]+) (?=to |into )", text):
        name = specified[1]
        if not _SOURCES.fullmatch(name):
            source = _unit(name)
            if not source:
                raise _question("Which supported source unit should I use?")
            text = text[:specified.start()] + text[specified.end():]

    def target(match: re.Match[str], *, square: bool = False) -> str:
        name = re.sub(r"(?:dir|dur|tir|tur)$", "", next(value for value in match.groups() if value))
        unit = _unit(name)
        tail = match.string[match.end():]
        if not unit:
            # Prepositions also introduce sources ("in my notes", "in A.md").
            # A bare trailing target or explicit square unit needs a known scale.
            if square or (tail.strip(" ,.?!") in {"", "please", "lutfen"} and not _SOURCES.fullmatch(name)
                          and name not in {"sources", "project"}):
                raise _question("Which supported target unit should I use?")
            return match[0]
        if re.match(r"\s*(?:[/^*·×⁄]|per\b|squared\b|cubed\b)", tail):
            raise _question("Which simple target unit should I use?")
        other = re.match(r"\s*(?:,|and\b|or\b|ve\b|veya\b)\s*(?!in )°?\s*([a-zA-Z]+)\b", tail)
        if other and _unit(other[1]) not in (None, unit):
            raise _question("Which single target unit should I use?")
        if square != (task == "area"):
            raise _question("Should I use a linear unit or a square unit for an area?")
        targets.add(unit)
        return " "

    text = re.sub(
        r"\b(?:(?:in|as|into|to) )?(?:(?:square |kare )([a-zA-Z]+)|"
        r"([a-zA-Z]+)(?:\^2|kare)|([a-zA-Z]*m)2)\b(?!\.(?:txt|md|pdf|docx)\b)",
        lambda match: target(match, square=True), text,
    )
    text = re.sub(
        r"\b(?:in|as|into|to|kac) (?:degrees? )?°?\s*([a-zA-Z]+)\b(?!\.(?:txt|md|pdf|docx)\b)|"
        r"\b([a-zA-Z]+) (?:cinsinden|olarak|biriminde)\b", target, text,
    )
    if len(targets) > 1:
        raise _question("Which single target unit should I use?")
    return text, source, next(iter(targets), None)


def record_question(prompt: str, task: str, named: set[str]) -> RecordQuestion:
    """Parse the original request separately from the proposed calculation."""
    query, source, target = measurement_query(prompt, task)
    fields = record_query(query, named)
    labels = record_targets(fields, task)
    scope = record_scope(fields, labels) if task in {"sum", "mean", "difference", "convert"} else None
    _, follow = separate_step(prompt)
    return RecordQuestion(
        task, fields, scope.days if scope else (), labels, scope.qualifiers if scope else frozenset(),
        scope.quantity if scope else "", scope.actor if scope else Actor.NEUTRAL,
        bool(scope and scope.actual_only), bool(scope and scope.group_by == "day"), source, target,
        (follow.operator, follow.amount, follow.unit) if follow else None,
    )


def _aggregate(task: str, expression: str, source: Unit | None, target: Unit | None) -> MathRequest:
    """Scale a labeled sum, mean or difference without dropping requested units."""
    target = target or source
    if target and not source:
        raise _question("Which source and target units should I use?")
    if source and target:
        if source.dimension != target.dimension:
            raise _question("Which target unit measures the same dimension as the values?")
        if task == "sum" and source.dimension == "temperature":
            raise _question("Should I use a temperature mean or a difference?")
        if target != source:
            expression = f"({expression}) * ({source.factor / target.factor})"
            if task == "mean" and source.offset != target.offset:
                expression += f" + ({(source.offset - target.offset) / target.factor})"
    return MathRequest(MathKind.NUMERIC, expression, unit=target.symbol if target else "")


def _area(lines: list[str], expected: Unit | None, target: Unit | None) -> tuple[MathRequest, Fraction]:
    # Even without a name in the question, never borrow one side from
    # another named record. Plain width and height fields may be separate.
    if len(lines) > 1 and any(_NAMED_ROW.match(line) for line in lines):
        raise _question("Which single record supplies both the width and height?")
    fields = []
    for line in lines:
        for name, value, symbol in re.findall(
            r"\b(width|height|genislik|yukseklik)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*"
            r"([a-zA-Z]+)\b(?!\s*[/^*·×⁄%])", line,
        ):
            fields.append((name, value, _unit(symbol)))
    if (len(fields) != 2 or fields[0][2] != fields[1][2]
            or sum(len(_NUMBER.findall(_ROW_NUMBER.sub("", line.strip()))) for line in lines) != 2
            or {item[0] for item in fields} not in ({"width", "height"}, {"genislik", "yukseklik"})):
        raise _question("Which width and height should I use, in the same unit?")
    source = fields[0][2]
    if not source or source.symbol not in AREA_UNITS:
        raise _question("Which metric unit measures the width and height?")
    if expected and expected != source:
        raise _question("Which source unit should I use? The recorded dimensions use another unit.")
    target = target or source
    if target.symbol not in AREA_UNITS:
        raise _question("Which square metric unit should I use for the area?")
    expression = f"{fields[0][1]} * {fields[1][1]}"
    if source != target:
        expression += f" * ({source.factor / target.factor})^2"
    width, height = (source.to_standard(literal(value.replace(",", "."))) for _, value, _ in fields)
    request = MathRequest(MathKind.NUMERIC, expression, unit=target.symbol + "²")
    return request, width * height / target.factor**2


@dataclass(frozen=True)
class EvidenceCalculation:
    request: MathRequest = field(repr=False)
    inputs: tuple[str, ...] = field(default=(), repr=False)
    operations: tuple[str, ...] = field(default=(), repr=False)
    expected: Fraction | None = field(default=None, repr=False)
    day_keys: tuple[str, ...] = field(default=(), repr=False)
    day_totals: tuple[str, ...] = field(default=(), repr=False)
    observation_mean: bool = False
    records: tuple[SourceRecord, ...] = field(default=(), repr=False)
    journal: tuple[Evidence, ...] = field(default=(), repr=False)

    def confirms(self, result: MathResult) -> bool:
        """Bind the text shown to the user to the checked value, expression and unit."""
        if self.expected is None:
            return True
        if result.correction or result.correction_verified:
            return False
        # Numeric-only replies can show just the approximation. Check that
        # representation too, with a bounded exponent and 12 significant digits.
        if result.decimal:
            if self.expected.denominator == 1:
                if result.decimal != str(self.expected):
                    return False
            elif (not re.fullmatch(r"-?\d{1,32}(?:\.\d{1,32})?(?:e[+-]?\d{1,3})?", result.decimal, re.I)
                  or abs(Fraction(result.decimal) - self.expected) > abs(self.expected) / 10**11):
                return False
        expression, unit = self.request.expression, self.request.unit
        if self.request.kind == MathKind.CONVERT:
            expression, unit = expression.rsplit(" ", 1)
        return (result.value == str(self.expected)
                and result.detail == numeric_detail(expression, result.value, result.decimal, unit))


def passage_calculation(
    prompt: str, task: str, passages: list[Passage], *,
    surroundings: Iterable[SourceRecord] | None = None,
) -> EvidenceCalculation:
    if requested_task(prompt) not in ("", "unknown", task):
        raise _question("Which operation should I use? The proposed calculation differs from the request.")
    if task == "equation":
        return EvidenceCalculation(_equation(prompt, passages), operations=(task,))
    if task == "expression":
        expressions = [
            match[1] for passage in passages for line in passage.text.splitlines()
            if (match := re.fullmatch(r"(?:expression|ifade)\s*:\s*([^:]+)", math_text(line)))
        ]
        if len(expressions) != 1:
            raise _question("Which labeled expression should I calculate?")
        return EvidenceCalculation(MathRequest(MathKind.NUMERIC, expressions[0]),
                                   tuple(expressions), (task,))
    query, expected, target = measurement_query(prompt, task)
    named, _ = named_files(query, {p.citation.filename for p in passages if p.citation.filename})
    fields = record_query(query, named)
    records, journal = _matching_lines(fields, task, passages, named, surroundings)
    if task == "difference":
        records = _subtraction(fields, records)
    lines = [record.text for record in records]
    if task == "area":
        math, area = _area([fold_units(row) for row in lines], expected, target)
        return EvidenceCalculation(math, tuple(lines), (task,), area, records=tuple(records), journal=journal)
    implicit_product = task == "product" and not re.search(rf"\b(?:{_PRODUCT})\b", fields)
    values, unit = _measurements(records, task, implicit_product=implicit_product)
    if expected and unit != expected:
        raise _question("Which source unit should I use? The records and requested unit differ.")
    scope = selection(fields, task)
    if scope and scope.dimension and (not unit or unit.dimension != scope.dimension):
        raise scope.missing()
    if task == "convert":
        if len(values) != 1 or not unit or not target:
            raise _question("Which single labeled quantity and target unit should I use?")
        if unit.dimension != target.dimension:
            raise _question("Which target unit measures the same dimension as the values?")
        math = MathRequest(MathKind.CONVERT, f"{values[0]} {unit.symbol} {target.symbol}")
        standard = unit.to_standard(literal(values[0].replace(",", ".")))
        return EvidenceCalculation(math, tuple(lines), (f"convert {unit.symbol} → {target.symbol}",),
                                   (standard - target.offset) / target.factor, records=tuple(records),
                                   journal=journal)
    if not 1 <= len(values) <= 16 or task in ("difference", "product") and len(values) != 2:
        raise _question("Which values in the selected passages should I combine?")
    if task == "product" and unit:
        raise _question("Which two dimensions should I use to calculate an area?")
    day_keys = day_totals = ()
    # A mean of undated summary values may be shown as arithmetic on the
    # supplied observations. It cannot certify the underlying measurements.
    observation_mean = task == "mean" and any(
        isinstance(record.evidence, Observation) and record.evidence.role == RowRole.AVERAGE
        for record in records
    )
    if task == "mean" and scope and scope.group_by == "day":
        if len(lines) != len(values):
            raise _question("Which single measurement belongs to each day and activity?")
        labels = [RecordLabel.parse(row).fields for row in lines]
        day_keys = tuple(
            next(iter(record.evidence.days), "") if isinstance(record.evidence, Observation) else ""
            for record in records
        )
        if (observation_mean and not any(day_keys)
                and all(scope.quantity in fields and not activities(fields) for fields in labels)):
            day_keys = ()
        if day_keys and not all(day_keys):
            raise _question("Which day does each measurement belong to? Label every daily record.")
    if task == "mean":
        operands = values
        if day_keys:
            groups: dict[str, list[str]] = {}
            for key, amount in zip(day_keys, values, strict=True):
                groups.setdefault(key, []).append(amount)
            if unit and unit.dimension == "temperature" and len(groups) < len(values):
                raise _question("Which single temperature should I use for each day?")
            suffix = " " + unit.symbol if unit else ""
            day_totals = tuple(
                f"{key.title()} {sum(literal(v.replace(',', '.')) for v in group)}{suffix}"
                for key, group in groups.items()
            )
            operands = [" + ".join(group) for group in groups.values()]
        expression = "mean(" + "; ".join(operands) + ")"
    elif task in ("sum", "product", "difference"):
        expression = {"sum": " + ", "product": " * ", "difference": " - "}[task].join(values)
    else:
        raise _question("Which calculation should I apply to the passages?")
    math = _aggregate(task, expression, unit, target)
    operations = ["sum by day", task] if day_keys else [task]
    # Compute the expected value from the bound records in standard units,
    # independently of the expression dispatched to the arithmetic worker.
    numbers = [literal(value.replace(",", ".")) for value in values]
    if unit:
        numbers = [unit.to_standard(number) for number in numbers]
    if task == "difference":
        value = numbers[0] - numbers[1]
    elif task == "product":
        value = numbers[0] * numbers[1]
    else:
        value = sum(numbers, Fraction())
        if task == "mean":
            value /= len(set(day_keys)) if day_keys else len(numbers)
    result_unit = target or unit
    if unit and result_unit:
        if result_unit != unit:
            operations.append(f"convert {unit.symbol} → {result_unit.symbol}")
        if task != "difference":
            value -= result_unit.offset
        value /= result_unit.factor
    _, follow = separate_step(prompt)
    if follow:
        op, amount, label = follow.bind(result_unit)
        operations.append(label)
        math = replace(math, expression=f"({math.expression}) {op} ({follow.amount})")
        if op == "+":
            value += amount
        elif op == "-":
            value -= amount
        elif op == "*":
            value *= amount
        else:
            value /= amount
    return EvidenceCalculation(math, tuple(lines), tuple(operations), value, day_keys,
                               day_totals, observation_mean, tuple(records), journal)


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
