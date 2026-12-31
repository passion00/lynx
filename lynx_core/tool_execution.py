"""Bounded local action execution. No executable string or filesystem operations in plans."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

from lynx_core import evidence_audit
from lynx_core.calculation import (
    MathKind, MathRequest, MathResult, calculate, concise_requested, exact_requested, parse_calculation,
)
from lynx_core.document_access import unavailable
from lynx_core.document_search import (
    MAX_HITS, WEEKDAYS, Passage, complete_record_line, exercise_number, named_files, record_keywords,
    record_query, terms,
)
from lynx_core.document_store import DocumentStore
from lynx_core.evidence import (
    EvidenceCalculation, measurement_query, passage_calculation, record_question, record_targets,
    requested_task, selection,
)
from lynx_core.indexed_evidence import IndexedEvidence
from lynx_core.measurement_context import SourceRecord, contextual_records, inventory_records
from lynx_core.memory_text import fold
from lynx_core.record_evidence import Correction
from lynx_core.record_selection import DAILY, RowRole, activities, possible_operand, row_role, supports_scope
from lynx_core.tool_plan import ACTION_LIMIT, plan_tools, validate_expression
from lynx_core.turn_types import (
    ExerciseChoice, FailureKind, Mode, ModeDecision, Operation, Tool, ToolResult, TurnFailure,
    TurnRequest, Verification,
)

_RECORD_TASKS = frozenset({"sum", "mean", "difference", "convert", "area", "product"})


def _sequence(steps: list[tuple[Tool, str]]) -> tuple[Operation, ...]:
    operations = []
    for tool, argument in steps:
        source_id = operations[-1].result_id if operations else None
        operations.append(Operation(tool, argument, source_id))
    return tuple(operations)


def choose_actions(
    request: TurnRequest, decision: ModeDecision, documents: bool,
    planner: Callable = plan_tools,
) -> tuple[Operation, ...]:
    """Use deterministic sequences first. Only an unresolved composition can spend a plan."""
    prompt = request.question
    if documents:
        if not (request.collection_id or request.search_attachments and request.attachments):
            raise TurnFailure(FailureKind.MISSING, "Which local collection should I use? Choose Sources.")
        task = requested_task(prompt)
        if task == "unknown":
            if decision.selected == Mode.INSTANT:
                raise TurnFailure(FailureKind.MISSING, "Which calculation should I apply to the passages?")
            return planner(request, documents=True)
        query = f"Exercise {request.choice.number} in {request.prompt.strip()}" if request.choice else prompt
        steps = [(Tool.SEARCH, query), (Tool.READ, "")]
        if task:
            tool = Tool.SYMBOLIC if task == "equation" else Tool.CALCULATOR
            steps.extend(((tool, task), (Tool.VERIFY, "")))
        return _sequence(steps)

    calculation = parse_calculation(prompt)
    if not calculation:
        return ()
    if calculation.kind == MathKind.NUMERIC and re.search(
        r"\b(?:plus|minus|times|multiplied|divided|twice|half|arti|eksi|iki kati\w*|yarisi\w*|carpi|bolu)\b",
        calculation.expression,
    ):
        if decision.selected == Mode.INSTANT:
            raise TurnFailure(FailureKind.MISSING, "What expression should I use? Try digits and operators.")
        return planner(request, documents=False)
    steps = [(calculation.tool, prompt)]
    if decision.effective == Mode.DEEP or calculation.candidate:
        steps.append((Tool.VERIFY, ""))
    return _sequence(steps)


class Actions:
    """Exactly one turn owns this table and the temporary values it references."""

    def __init__(
        self, request: TurnRequest, phase: Callable[[str], None], store: DocumentStore | None,
    ):
        self.request = request
        self.phase = phase
        self.store = store
        self.results: list[ToolResult] = []
        self.passages: list[Passage] = []
        self.choice: ExerciseChoice | None = None
        self._collections: list[str] = []
        self._values: dict[str, list[Passage] | MathResult] = {}
        self.indexed_records = False
        self.evidence_verification = Verification.UNCHECKED
        self.arithmetic_verification = Verification.UNCHECKED

    def _search(self, query: str, task: str) -> list[Passage]:
        request, store = self.request, self.store
        if store is None:
            raise TurnFailure(FailureKind.MISSING, "Choose a collection in Sources.")
        complete = bool(task)
        query, _, _ = measurement_query(query, task)
        filenames = tuple(Path(path).name for path in request.attachments) if store.temporary else (
            store.filenames(request.collection_id) if complete and request.collection_id else ()
        )
        named, _ = named_files(query, set(filenames))
        if complete and named:
            matches_by_name = [fold(name) for name in filenames if name in named]
            if len(matches_by_name) != len(set(matches_by_name)):
                raise TurnFailure(FailureKind.AMBIGUOUS,
                                  "Several files match that filename. Choose a unique file or smaller collection.")
        fields = record_query(query, named) if complete else query
        scope = selection(fields, task)
        days = WEEKDAYS.intersection(terms(fields)) if task in {
            "sum", "mean", "difference", "product", "area", "convert",
        } else frozenset()
        labels = record_targets(fields, task)

        def matches(collection_id: str) -> list[Passage]:
            self._collections.append(collection_id)
            try:
                return store.search(collection_id, query, request.turn_id, request.cancel,
                                    require_complete=complete, require_days=days, require_labels=labels,
                                    row_filter=scope.matches if scope else None,
                                    field_terms=frozenset(scope.keywords) if scope else frozenset())
            except TurnFailure as error:
                if not complete or error.kind != FailureKind.STALE:
                    raise
                raise TurnFailure(FailureKind.MISSING,
                                  "I need all matching sources. Please Refresh Sources and retry.") from error

        if store.temporary:
            if not 1 <= len(request.attachments) <= 10:
                raise TurnFailure(FailureKind.LIMIT, "Select 1–10 documents for passage search.")
            hits = []
            for index, path in enumerate(request.attachments, 1):
                request.cancel.check()
                collection = store.add(f"Attachment {index}", Path(path))
                report = store.refresh(collection, request.cancel)
                if not report.indexed:
                    raise TurnFailure(FailureKind.INVALID, report.issues[0] if report.issues
                                      else "No extractable text in attachment.")
                hits.extend(matches(collection))
                if complete and len(hits) > MAX_HITS:
                    raise TurnFailure(FailureKind.AMBIGUOUS,
                                      "Which three or fewer matching passages should I calculate from?")
            hits = sorted(hits, key=lambda item: -item.score)[:MAX_HITS]
        elif request.collection_id:
            hits = matches(request.collection_id)
        else:
            raise TurnFailure(FailureKind.MISSING, "Which collection should I use?")
        if not hits and scope:
            raise scope.missing()
        if not hits:
            raise TurnFailure(FailureKind.MISSING,
                              "No current matching passage. Which file or search terms should I use?")
        # Check against the actual fresh results across collections. Each
        # temporary attachment has its own index and may cover only one name.
        question = query if request.choice else request.question
        _, covered = named_files(question, {item.citation.filename for item in hits})
        if not covered and scope and named:
            raise TurnFailure(FailureKind.MISSING, "Which labeled value should I use from each named file?")
        if not covered:
            raise TurnFailure(FailureKind.MISSING,
                              "Some named files have no current match. Which files should I use?")
        return hits

    def _named_scope(self, task: str) -> set[str]:
        query, _, _ = measurement_query(self.request.question, task)
        filenames = {name for key in self._collections for name in self.store.filenames(key)}
        named, covered = named_files(query, filenames)
        if not covered:
            raise TurnFailure(FailureKind.AMBIGUOUS, "Which files supply the requested measurements?")
        return named

    def _surroundings(self, task: str) -> Iterator[SourceRecord]:
        """Journal the complete requested scope. Only ranked occurrences can become operands."""
        if not self.store or task not in _RECORD_TASKS:
            return
        rows = self.store.record_inventory(self._collections, self._named_scope(task), self.request.cancel)
        yield from inventory_records(rows)

    def _complete(self, bound: EvidenceCalculation, task: str) -> bool:
        """Supplementary legacy guard for ranking, multiplicity, coverage and groups."""
        if task not in _RECORD_TASKS:
            return True
        if not self.store or not self._collections:
            return False
        query, _, _ = measurement_query(self.request.question, task)
        filenames = {name for key in self._collections for name in self.store.filenames(key)}
        named, covered = named_files(query, filenames)
        fields = record_query(query, named)
        scope = selection(fields, task)
        if not covered or not scope and task not in {"area", "product"}:
            return False
        rectangle = next(iter(record_targets(fields, task)), "") if task == "area" else ""
        subject = re.compile(r"\b" + re.escape(rectangle) + r"\b") if rectangle else None
        keywords = record_keywords(fields)
        remaining = set(bound.records)
        if (not remaining or len(remaining) != len(bound.inputs)
                or tuple(record.text for record in bound.records) != bound.inputs):
            return False
        citations = {(p.citation.collection_id, p.citation.revision, p.citation.passage_id)
                     for p in self.passages}
        used = set()
        daily = task == "mean" and bool(DAILY.search(fields))
        averages = False
        if (daily and not (bound.day_keys or bound.observation_mean)
                or not daily and bound.day_keys
                or bound.day_keys and len(bound.day_keys) != len(bound.inputs)
                or bound.day_keys and bound.observation_mean):
            return False
        groups = dict(zip(bound.records, bound.day_keys))

        def plausible(record: SourceRecord) -> bool:
            row = record.text
            if scope:
                if not possible_operand(scope, row):
                    return False
            elif subject:
                heading = " ".join(re.split(r"[:|=]", fold(row), maxsplit=1)[0].split())
                # A qualified heading (for example, a revision) may have
                # been filtered out by exact label matching. A competing
                # dimension for this same subject still needs accounting.
                if not subject.search(heading):
                    return False
                if heading != rectangle and {"width", "height"}.isdisjoint(terms(row)):
                    return False
            elif not re.search(r"\d", row) or keywords.isdisjoint(terms(row)):
                return False
            return True

        def check_line(record: SourceRecord) -> None:
            _, revision, passage_id = record.source
            if not complete_record_line(self.store.connection, revision, passage_id, record.position):
                raise TurnFailure(FailureKind.AMBIGUOUS, "Which complete lines contain the measurements?")

        # This broader predicate and separate role call catch retrieval
        # errors. They share the selector's grammar and cannot certify it.
        rows = self.store.record_inventory(self._collections, named, self.request.cancel)
        inventory = contextual_records(inventory_records(rows), scope, plausible, row_role, validate=check_line)
        for record, role in inventory:
            source, row = record.source, record.text
            if role == RowRole.CONTEXT:
                if (isinstance(record.evidence, Correction) and record.evidence.targets
                        and source in citations):
                    used.add(source)
                continue
            if role == RowRole.EXCLUDED:
                if source in citations:
                    used.add(source)
                continue
            if scope and not supports_scope(scope, row):
                return False
            if role == RowRole.AVERAGE:
                if task != "mean" or terms(row) & WEEKDAYS or activities(terms(row)):
                    return False
                averages = True
            elif role != RowRole.MEASUREMENT:
                return False
            if source not in citations or record not in remaining:
                return False
            remaining.remove(record)
            used.add(source)
            if daily:
                days = terms(row) & WEEKDAYS
                if days or bound.day_keys:
                    if len(days) != 1 or groups.pop(record, None) not in days:
                        return False
        return averages == bound.observation_mean and used == citations and not remaining and not groups

    def _audit(self, bound: EvidenceCalculation, task: str) -> Verification:
        """Never give the auditor a ranked or selector-filtered stream."""
        if not self.store or not self._complete(bound, task):
            raise TurnFailure(FailureKind.AMBIGUOUS, "Which labeled measurements are exact and completed?")
        named = self._named_scope(task)
        question = record_question(self.request.question, task, named)
        checked = {(p.citation.collection_id, p.citation.revision) for p in self.passages}
        raw = IndexedEvidence(self.store, self._collections, named, self.request.cancel, checked)
        verdict = evidence_audit.audit_records(question, raw, bound, validate=raw.validate)
        self.request.cancel.check()
        required = Verification.INCONCLUSIVE if bound.observation_mean else Verification.VERIFIED
        if verdict is not required:
            raise TurnFailure(FailureKind.AMBIGUOUS, "Which labeled measurements are exact and completed?")
        return verdict

    def discard(self, failure: TurnFailure) -> None:
        """Revoke all handles and operands if the source or turn lifetime ended."""
        self.results = [
            ToolResult(step.turn_id, step.result_id, step.tool, str(failure), failure=failure.kind)
            for step in self.results
        ]
        self._values.clear()
        self._collections.clear()
        self.passages = []
        self.choice = None
        self.evidence_verification = Verification.UNCHECKED
        self.arithmetic_verification = Verification.UNCHECKED

    def _discard_sources(self) -> TurnFailure:
        failure = unavailable()
        self.discard(failure)
        return failure

    def revalidate(self) -> None:
        if self.store and self.passages:
            try:
                self.store.revalidate(self.passages, self.request.turn_id, self.request.cancel)
            except TurnFailure as error:
                raise self._discard_sources() from error

    def execute(self, steps: tuple[Operation, ...]) -> str:
        """Resolve only completed local references and count checks inside the same limit."""
        if len(steps) > ACTION_LIMIT or len({step.result_id for step in steps}) != len(steps):
            raise TurnFailure(FailureKind.LIMIT, "Operation budget exceeded.")
        seen = set()
        answer = ""
        request = self.request
        bound: EvidenceCalculation | None = None
        task = ""
        for index, step in enumerate(steps):
            request.cancel.check()
            key = step.tool, " ".join(step.argument.split())
            if key in seen or (step.source_id and step.source_id not in self._values):
                raise TurnFailure(FailureKind.PLAN, "Repeated or unavailable input.")
            seen.add(key)
            prior = self._values.get(step.source_id)
            state = Verification.UNCHECKED
            covers_question = True
            citations = inputs = operations = ()
            try:
                if step.tool == Tool.SEARCH:
                    self.phase("Searching notes")
                    task = next((op.argument for op in steps if op.tool in (Tool.CALCULATOR, Tool.SYMBOLIC)), "")
                    self.indexed_records = task in _RECORD_TASKS
                    # A planner's abbreviated search words cannot narrow the
                    # operands or omit a file named in the original question.
                    query = request.question if task and not request.choice else step.argument
                    hits = self._search(query, task)
                    self._values[step.result_id] = hits
                    detail = ("Found one matching passage." if len(hits) == 1
                              else f"Found {len(hits)} matching passages.")
                elif step.tool == Tool.READ and isinstance(prior, list):
                    self.phase("Reading passages")
                    self.passages = prior
                    self.revalidate()
                    citations = tuple(item.citation for item in prior)
                    number = exercise_number(request.question)
                    if number and len(prior) > 1:
                        names = tuple(item.filename for item in citations)
                        if (request.collection_id and not request.attachments and all(names)
                                and len(set(names)) == len(names)):
                            self.choice = ExerciseChoice(
                                request.collection_id, number, names, request.question,
                            )
                        labels = " or ".join(item.label for item in citations)
                        self.results.append(ToolResult(request.turn_id, step.result_id, step.tool,
                                                       "Multiple matching exercises.",
                                                       Verification.VERIFIED, citations=citations))
                        raise TurnFailure(FailureKind.AMBIGUOUS, f"Which exercise do you mean, {labels}?")
                    detail = "Checked the source and revision of each passage."
                    self._values[step.result_id] = prior
                    state = Verification.VERIFIED
                elif step.tool in (Tool.CALCULATOR, Tool.SYMBOLIC):
                    self.phase("Checking equation" if step.tool == Tool.SYMBOLIC else "Calculating")
                    if isinstance(prior, list):
                        if self.indexed_records:
                            self.evidence_verification = Verification.INCONCLUSIVE
                        bound = passage_calculation(request.question, step.argument, prior,
                                                    surroundings=self._surroundings(task))
                        if self.indexed_records:
                            self.evidence_verification = self._audit(bound, task)
                        math = bound.request
                        inputs, operations = bound.inputs, bound.operations
                    elif not step.source_id and step.argument != request.question:
                        validate_expression(step.argument, request.question)
                        math = MathRequest(MathKind.NUMERIC, step.argument)
                    elif not step.source_id:
                        math = parse_calculation(step.argument, explicit=True)
                    else:
                        math = None
                    if not math or math.tool != step.tool:
                        raise TurnFailure(FailureKind.INVALID, "The requested calculation is unsupported.")
                    check_next = index + 1 < len(steps) and steps[index + 1].tool == Tool.VERIFY
                    if bound and not check_next:
                        raise TurnFailure(FailureKind.PLAN, "A document calculation needs a final check.")
                    # Computation and substitution share one child. The check slot
                    # can include a single correction, never a new planner or retry.
                    result = calculate(math, request.cancel, allow_correction=check_next)
                    if not bound:
                        inputs, operations = result.inputs, result.operations
                    self._values[step.result_id] = result
                    detail = result.detail
                    if self.indexed_records:
                        # Do not publish provisional numbers in a report, even
                        # if the turn is interrupted between the two checks.
                        detail = "Calculation awaiting verification."
                        inputs = operations = ()
                    elif not check_next:
                        detail = result.answer()
                        state = result.verification
                    elif result.verification == Verification.CONTRADICTED:
                        state = Verification.CONTRADICTED
                    if not self.indexed_records:
                        if step.tool == Tool.CALCULATOR:
                            self.arithmetic_verification = result.verification
                        answer = result.answer(concise_requested(request.question),
                                               exact=exact_requested(request.question))
                elif step.tool == Tool.VERIFY and isinstance(prior, MathResult):
                    self.phase("Checking result")
                    self.revalidate()
                    state = Verification.VERIFIED if prior.correction_verified else prior.verification
                    detail = "\n".join(filter(None, (prior.check, prior.correction)))
                    if bound:
                        if self.indexed_records:
                            self.evidence_verification = Verification.INCONCLUSIVE
                        current = passage_calculation(request.question, task, self.passages,
                                                      surroundings=self._surroundings(task))
                        verdict = self._audit(current, task) if self.indexed_records else Verification.UNCHECKED
                        if current != bound:
                            raise TurnFailure(
                                FailureKind.AMBIGUOUS, "Which current records should I use for these measurements?",
                            )
                        if self.indexed_records:
                            self.evidence_verification = verdict
                            self.arithmetic_verification = (
                                prior.verification if current.confirms(prior) else Verification.CONTRADICTED
                            )
                            if self.arithmetic_verification != Verification.VERIFIED:
                                raise TurnFailure(
                                    FailureKind.AMBIGUOUS,
                                    "I could not confirm all the records and requested steps. "
                                    "Which labeled measurements and units should I use?",
                                )
                            request.cancel.check()
                            # The check above binds the displayed equation and
                            # approximation. Describe that check locally so
                            # unchecked worker prose cannot append another result.
                            prior = replace(prior, check="Independent calculation agrees.")
                            detail = prior.check
                            self.results[-1] = replace(self.results[-1], detail=prior.detail,
                                                       inputs=bound.inputs, operations=bound.operations)
                            answer = prior.answer(concise_requested(request.question),
                                                  exact=exact_requested(request.question))
                        if bound.expected is not None:
                            detail += "\nRechecked the records, units and operations."
                        if bound.day_keys:
                            count = len(set(bound.day_keys))
                            label = "day" if count == 1 else "days"
                            unit = bound.request.unit
                            rate = f"{prior.value} {unit}/day" if unit else f"{prior.value} per day"
                            groups = " · ".join(bound.day_totals)
                            adjusted = any(op.startswith(("add ", "subtract ", "multiply ", "divide "))
                                           for op in bound.operations)
                            heading = "Adjusted daily average" if adjusted else "Daily average"
                            summary = f"{groups}\n{heading} over {count} {label} · {rate}"
                            detail += "\n" + summary
                            if not concise_requested(request.question):
                                answer += "\n" + summary
                        elif bound.observation_mean:
                            # The arithmetic is checkable. The underlying
                            # measurements and weights are unknown.
                            covers_question = False
                            summary = ("This is the mean per observation. The notes include averages. "
                                       "Which measurements should I count for each group?")
                            detail += "\n" + summary
                            answer = prior.answer() + "\n" + summary
                    if state == Verification.UNCHECKED:
                        state = Verification.INCONCLUSIVE
                        detail = "No independent check available for this operation."
                        answer = f"{answer}\n{detail}"
                else:
                    raise TurnFailure(FailureKind.PLAN, "Unsupported dependency in plan.")
            except TurnFailure as error:
                if step.tool == Tool.VERIFY and bound and self.results:
                    previous = self.results[-1]
                    self._values.pop(previous.result_id, None)
                    self.results[-1] = ToolResult(
                        request.turn_id, previous.result_id, previous.tool,
                        "Discarded an inconsistent calculation.", failure=error.kind,
                    )
                if not self.results or self.results[-1].result_id != step.result_id:
                    self.results.append(ToolResult(request.turn_id, step.result_id, step.tool,
                                                   str(error), failure=error.kind))
                # An epoch change can also be detected during the unranked
                # inventory, after revalidation and before publishing the check.
                if error.kind == FailureKind.STALE and self.passages:
                    raise self._discard_sources() from error
                raise
            self.results.append(ToolResult(request.turn_id, step.result_id, step.tool, detail,
                                           state, citations=citations, inputs=inputs, operations=operations,
                                           covers_question=covers_question))
        request.cancel.check()
        return answer
