"""Value objects shared by foreground inference, the desktop and the evaluator."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from uuid import uuid4

from lynx_core.model_http import Cancellation
from lynx_core.settings import LynxSettings


def identifier() -> str:
    return uuid4().hex


class Mode(StrEnum):
    INSTANT = "instant"
    AUTO = "auto"
    DEEP = "deep"


class Verification(StrEnum):
    UNCHECKED = "unchecked"
    VERIFIED = "verified"
    CONTRADICTED = "contradicted"
    INCONCLUSIVE = "inconclusive"


class FailureKind(StrEnum):
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    WORKER = "worker"
    LIMIT = "limit"
    INVALID = "invalid"
    DOMAIN = "domain"
    UNSUPPORTED = "unsupported"
    AMBIGUOUS = "ambiguous"
    MISSING = "missing"
    DENIED = "denied"
    STALE = "stale"
    PLAN = "plan"
    CONTEXT = "context"
    MODEL = "model"


class TurnFailure(Exception):
    """Safe to show to a user. Never include raw exceptions, private text or paths."""

    def __init__(self, kind: FailureKind, message: str):
        super().__init__(message)
        self.kind = kind


class Tool(StrEnum):
    SEARCH = "search"
    READ = "read"
    CALCULATOR = "calculator"
    SYMBOLIC = "symbolic"
    VERIFY = "verify"
    FILE = "file"
    WIKIPEDIA = "wikipedia"


@dataclass(frozen=True)
class ExerciseChoice:
    """One follow-up can select a returned basename, never a path or saved passage."""
    collection_id: str
    number: str
    filenames: tuple[str, ...] = field(repr=False)
    question: str = field(repr=False)


@dataclass(frozen=True)
class TurnRequest:
    prompt: str = field(repr=False)
    settings: LynxSettings = field(repr=False)
    conversation_id: int
    message_id: int | None
    cancel: Cancellation = field(default_factory=Cancellation, repr=False)
    attachments: tuple[str, ...] = field(default=(), repr=False)
    collection_id: str | None = None
    search_attachments: bool = False
    turn_id: str = field(default_factory=identifier)
    choice: ExerciseChoice | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        snapshot = replace(self.settings)
        snapshot.normalize()
        object.__setattr__(self, "settings", snapshot)
        object.__setattr__(self, "attachments", tuple(self.attachments))
        if self.choice and (
            self.attachments or self.collection_id != self.choice.collection_id
            or self.prompt.strip() not in self.choice.filenames
        ):
            object.__setattr__(self, "choice", None)

    @property
    def question(self) -> str:
        return self.choice.question if self.choice else self.prompt


@dataclass(frozen=True)
class ModeDecision:
    selected: Mode
    effective: Mode
    explanation: str
    thinking_allowance: int = 0


@dataclass(frozen=True)
class Operation:
    tool: Tool
    argument: str = field(default="", repr=False)
    source_id: str | None = None
    result_id: str = field(default_factory=identifier)


@dataclass(frozen=True)
class TemporarySource:
    """Reopen one explicitly attached document in this session only."""

    path: str = field(repr=False)
    stamp: str
    digest: str
    position: int


@dataclass(frozen=True)
class Citation:
    """A reference to one indexed revision. The cache alone knows the path."""

    turn_id: str
    collection_id: str
    revision: str
    passage_id: int
    label: str = field(repr=False)
    handle: str = field(default_factory=identifier)
    attachment: TemporarySource | None = field(default=None, repr=False)
    filename: str = field(default="", repr=False)
    authority: object | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ToolResult:
    turn_id: str
    result_id: str
    tool: Tool
    detail: str = field(repr=False)
    verification: Verification = Verification.UNCHECKED
    failure: FailureKind | None = None
    citations: tuple[Citation, ...] = ()
    inputs: tuple[str, ...] = field(default=(), repr=False)
    operations: tuple[str, ...] = field(default=(), repr=False)
    covers_question: bool = True

    @property
    def success(self) -> bool:
        return self.failure is None


@dataclass(frozen=True)
class TurnReport:
    turn_id: str
    decision: ModeDecision
    results: tuple[ToolResult, ...] = ()
    template_status: str = ""
    clarification: bool = False
    choice: ExerciseChoice | None = field(default=None, repr=False)
    evidence_verification: Verification = Verification.UNCHECKED
    arithmetic_verification: Verification = Verification.UNCHECKED
    indexed_records: bool = False
    personal: bool = False

    @property
    def answer_verification(self) -> Verification:
        """Current sources alone never certify an answer or a clarification."""
        if self.clarification or not self.results:
            return Verification.UNCHECKED
        last = self.results[-1]
        if (last.turn_id != self.turn_id or not last.success
                or last.tool not in (Tool.VERIFY, Tool.SYMBOLIC, Tool.CALCULATOR)):
            return Verification.UNCHECKED
        if not last.covers_question:
            return Verification.INCONCLUSIVE
        if self.indexed_records:
            if (tuple(step.tool for step in self.results) != (Tool.SEARCH, Tool.READ, Tool.CALCULATOR, Tool.VERIFY)
                    or any(step.turn_id != self.turn_id or not step.success for step in self.results)):
                return Verification.UNCHECKED
            _, read, calculation, _ = self.results
            if (read.verification != Verification.VERIFIED or not read.citations
                    or any(citation.turn_id != self.turn_id for citation in read.citations)
                    or not calculation.inputs or not calculation.operations):
                return Verification.UNCHECKED
            for check in (self.evidence_verification, self.arithmetic_verification):
                if check != Verification.VERIFIED:
                    return check
        return last.verification

    @property
    def citations(self) -> tuple[Citation, ...]:
        return tuple(
            citation
            for result in self.results
            if result.turn_id == self.turn_id and result.success
            for citation in result.citations
            if citation.turn_id == self.turn_id
        )

    @property
    def successful_tools(self) -> frozenset[Tool]:
        return frozenset(
            r.tool for r in self.results if r.turn_id == self.turn_id and r.success
        )

    def lookup(self, handle: str) -> Citation | None:
        return next((c for c in self.citations if c.handle == handle), None)


@dataclass(frozen=True)
class TurnOutput:
    answer: str = field(repr=False)
    report: TurnReport
