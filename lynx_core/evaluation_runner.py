"""Isolate each synthetic scenario. Scoring inputs never reach a foreground turn."""

from __future__ import annotations

import http.client
import os
import resource
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from lynx_core.database import LynxDatabase
from lynx_core.diagnostics import Diagnostics
from lynx_core.document_store import DocumentStore
from lynx_core.evaluation import Case, Scenario, Status, fixture_name, score_case
from lynx_core.fact_extractor import extract_and_store_facts
from lynx_core.inference import InferenceScheduler
from lynx_core.model_http import Cancellation, Cancelled, ModelError
from lynx_core.permission_manager import PermissionManager
from lynx_core.settings import LynxSettings, save_settings
from lynx_core.turn import ForegroundTurn, TurnHooks, TurnServices
from lynx_core.turn_types import FailureKind, Tool, TurnFailure, TurnRequest
from lynx_core.wikipedia_tool import extract_wikipedia_query


@dataclass(frozen=True)
class Observation:
    answer: str = field(repr=False)
    successful: frozenset[Tool]
    measurements: dict
    failure: FailureKind | None = None


@contextmanager
def isolated_profile(home: Path) -> Iterator[Path]:
    """The sequential CLI also isolates any children it starts."""
    profile = home / "profile"
    env = {"HOME": str(home), "LYNX_DATA_DIR": str(profile)}
    for key in ("CONFIG_HOME", "DATA_HOME", "CACHE_HOME", "STATE_HOME", "RUNTIME_DIR"):
        env[f"XDG_{key}"] = str(home / key)
    previous = {key: os.environ.get(key) for key in env}
    try:
        os.environ.update(env)
        yield profile
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _prepare_documents(
    scenario: Scenario, home: Path, store: Callable[..., DocumentStore], cancel: Cancellation,
) -> str | None:
    if not scenario.documents:
        return None
    folder = home / "selected"
    folder.mkdir(mode=0o700)
    for name, body in scenario.documents:
        path = folder / fixture_name(name)
        with path.open("x", encoding="utf-8") as output:
            output.write(body)
    with closing(store()) as documents:
        collection = documents.add("Synthetic project", folder)
        report = documents.refresh(collection, cancel)
        if report.indexed != len(scenario.documents):
            raise TurnFailure(FailureKind.INVALID, "A synthetic document could not be indexed.")
        return collection


def _prohibit_external(*args, **kwargs):
    raise TurnFailure(FailureKind.DENIED, "Only the selected synthetic project is available.")


def observe(
    scenario: Scenario, settings: LynxSettings, *, deadline: float = 300,
    services: TurnServices | None = None,
) -> Observation:
    """Replay history through the production extractor, then run one fresh foreground chat."""
    metrics = Diagnostics()
    cancel = Cancellation(metrics.foreground_request)
    setup_calls = 0

    def history_call() -> None:
        nonlocal setup_calls
        setup_calls += 1

    def visible(delta: str) -> None:
        if delta.strip():
            metrics.visible()

    started = monotonic()
    answer = ""
    failure = None
    turn = None
    with TemporaryDirectory() as folder, isolated_profile(Path(folder)) as profile:
        home = Path(folder)
        settings = replace(settings, semantic_enabled=False, tts_enabled=False)
        save_settings(settings, profile / "settings.json")
        manager = PermissionManager(home_dir=home, audit_path=profile / "audit.jsonl")

        def store(**kwargs) -> DocumentStore:
            return DocumentStore(profile / "index.sqlite3", manager=manager, **kwargs)

        local = replace(services or TurnServices(), store=store, wiki_lookup=_prohibit_external,
                        file_router=_prohibit_external)
        with closing(LynxDatabase(profile / "lynx.db")) as db:
            scheduler = InferenceScheduler(db.db_path)
            try:
                prompt = scenario.prompt
                if extract_wikipedia_query(prompt) or prompt.strip().lower().startswith((
                    "read file:", "inspect file:", "list directory:", "ls:", "search files:",
                    "search text:", "write playground:",
                )):
                    _prohibit_external()
                with cancel.deadline(deadline):
                    collection = _prepare_documents(scenario, home, store, cancel)
                    if scenario.history:
                        earlier = db.start_conversation("Synthetic history")
                        cancel.on_request = history_call
                        with scheduler.foreground(cancel):
                            for statement in scenario.history:
                                cancel.check()
                                source = db.save_message(earlier, "user", statement)
                                extract_and_store_facts(db, statement, earlier, source,
                                                        settings=settings, strict=True)
                        db.end_conversation(earlier)
                        cancel.on_request = metrics.foreground_request
                    chat = db.start_conversation("Synthetic question")
                    metrics.begin()
                    message = db.save_message(chat, "user", prompt)
                    request = TurnRequest(prompt, settings, chat, message, cancel, collection_id=collection)
                    with scheduler.foreground(cancel):
                        turn = ForegroundTurn(db, request, hooks=TurnHooks(content=visible),
                                              diagnostics=metrics, services=local)
                        output = turn.run()
                    metrics.visible()
                    db.save_message(chat, "assistant", output.answer, reply_to=message,
                                    recall=not output.report.citations)
                    answer = output.answer
            except TurnFailure as error:
                failure = error.kind
            except TimeoutError:
                failure = FailureKind.TIMEOUT
            except Cancelled:
                failure = FailureKind.CANCELLED
            except (ModelError, http.client.HTTPException, ValueError, OSError, sqlite3.Error):
                failure = FailureKind.WORKER
            finally:
                metrics.finish(interrupted=failure is not None)
                scheduler.shutdown()
    stats = metrics.snapshot()
    report = turn.report() if turn else None
    successful = report.successful_tools if report else frozenset()
    return Observation(answer if not failure else "", successful, {
        "mode": settings.reasoning_mode,
        "effective_mode": report.decision.effective.value if report else None,
        "first_visible_s": stats.first_visible_s, "elapsed_s": stats.total_s,
        "including_setup_s": monotonic() - started, "calls": stats.foreground_requests,
        "history_calls": setup_calls, "tokens_per_second": stats.tokens_per_second,
        "prompt_tokens": stats.prompt_tokens, "estimated": stats.estimated,
        "completion_tokens": stats.completion_tokens,
        "runner_peak_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "tools": sorted(tool.value for tool in successful),
    }, failure)


def record(case: Case, observation: Observation | None, trial: int = 1) -> dict:
    if observation is None:
        status = Status.SKIPPED
    elif observation.failure:
        status = Status.TIMEOUT if observation.failure == FailureKind.TIMEOUT else Status.FAILED
    else:
        status = score_case(case, observation.answer, observation.successful)
    return {
        "case": case.id, "category": case.category, "lang": case.lang, "check": case.check,
        "trial": trial, "status": status.value,
        "failure": observation.failure.value if observation and observation.failure else None,
        "missing_tools": sorted(
            tool.value for tool in case.requires - observation.successful
        ) if observation else [],
        **(observation.measurements if observation else {}),
    }
