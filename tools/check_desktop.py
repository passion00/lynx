"""Opt-in real Qwen desktop acceptance. All profiles, prompts and documents are synthetic."""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import traceback
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.desktop_cases import CASES, Turn


def require(ok: object, description: str) -> None:
    if not ok:
        raise AssertionError(description)


def record(**fields: object) -> None:
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def run_case(name: str, args: argparse.Namespace) -> None:
    """Restart Python between phases. Store no password on disk or command line."""
    with tempfile.TemporaryDirectory(prefix="lynx-desktop-") as temp:
        env = {
            "PATH": os.defpath, "LANG": "C.UTF-8", "QT_QPA_PLATFORM": "offscreen",
            "QT_SCALE_FACTOR": os.getenv("QT_SCALE_FACTOR", "1"),
            "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1",
            "LYNX_TEST_GGUF": str(args.gguf), "TMPDIR": temp, "PYTHONUNBUFFERED": "1",
        }
        for key in ("HOME", "LYNX_DATA_DIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME",
                    "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
            directory = Path(temp) / key
            directory.mkdir(mode=0o700)
            env[key] = str(directory)
        if args.screenshots:
            env["LYNX_TEST_SCREENSHOTS"] = str(args.screenshots)
        secret = secrets.token_hex(20)
        for index in range(len(CASES[name])):
            second = name == "cat" and index == 4
            payload = dict(case=name, phase=index, mode=args.mode, seed=args.seed,
                           review=args.review, second=second,
                           password=secrets.token_hex(20) if second else secret)
            result = subprocess.run(
                [sys.executable, "-m", "tools.check_desktop", "--child"],
                cwd=ROOT, input=json.dumps(payload), text=True, env=env, timeout=3600,
            )
            require(result.returncode == 0, f"{name} phase {index} failed")
        print(f"PASS desktop {name} {args.mode} seed {args.seed}", flush=True)


def check_response(step: Turn, answer: str, stream: str, report, panel: str, calls: int) -> None:
    from lynx_core.text_normalization import fold
    from lynx_core.turn_types import FailureKind, Tool, Verification

    require(answer.strip(), "missing answer")
    for expression in step.required:
        require(re.search(expression, fold(answer)), f"required response missing ({expression})")
    if step.reject:
        require(not re.search(step.reject, fold(answer + "\n" + stream)), "unsupported visible text")
    require(f"Answer  ·  {report.answer_verification.title()}" in panel, "wrong Actions status")
    if step.lines:
        require(len(report.citations) == 1, "wrong source count")
        if step.total is None or (step.pair and report.clarification):
            require(report.clarification and "?" in answer and not re.search(r"[\d=]", answer),
                    "disputed measurement received a total")
            require(report.evidence_verification == Verification.INCONCLUSIVE, "accepted disputed evidence")
            require(not any(r.inputs or r.operations for r in report.results), "computed disputed entries")
            require(calls == 0 and Tool.CALCULATOR not in report.successful_tools, "calculated disputed inputs")
            require(report.arithmetic_verification == Verification.UNCHECKED, "checked disputed arithmetic")
            require("Selected records" not in panel and "Calculator  ·  Evaluated" not in panel and "=" not in panel,
                    "disputed Actions inputs")
            failure = report.results[-1]
            require(failure.failure in {FailureKind.AMBIGUOUS, FailureKind.MISSING}
                    and failure.failure.title() in panel, "missing reason for abstention")
        else:
            require(calls == 1, "expected a single calculator call")
            unit = "kg" if "kg" in step.selected[0] else "km"
            require(f"= {step.total} {unit}\n" in answer, "incorrect total")
            require(report.answer_verification == Verification.VERIFIED, "source total was not verified")
            require(report.results[2].inputs == step.selected, "incorrect calculator operands")
            require("Selected records\n" + "\n".join(step.selected) in panel, "missing selected records")
            require(not any(line in panel for line in step.lines if line not in step.selected),
                    "excluded row appeared in Actions")
            return
    else:
        require(report.clarification == step.clarify, "unexpected clarification state")
        expected = {Tool.CALCULATOR} if step.calculate else set()
        require(report.successful_tools == expected, "wrong tools")
    require(report.answer_verification == Verification.UNCHECKED, "unearned verification")


def check_facts(case: str, phase: int, rows: list[dict]) -> None:
    """Check current and superseded values against the visible history."""
    if case == "cat" and phase == 4:
        require(not rows, "foreign facts")
    if case in {"cat", "main", "combined"} and phase == 0:
        for key, value in (("cat.name", "Atlas"), ("father.name", "Kemal"), ("cat.age", "3")):
            require(any(r["memory_key"] == key and r["is_active"] and value in r["fact"] for r in rows),
                    f"missing durable {key}")
        require(not any((r["memory_key"] or "").endswith(".eyes") for r in rows), "invented eye fact")
    if case == "cat" and phase in (1, 2, 3):
        eyes = [r for r in rows if r["memory_key"] == "@atlas.eyes"]
        current, = [r for r in eyes if r["is_active"]]
        require(("amber" if phase == 1 else "green") in current["fact"], "wrong current color")
        if phase > 1:
            previous, = [r for r in eyes if not r["is_active"]]
            require("amber" in previous["fact"] and previous["superseded_by"] == current["id"],
                    "old color not superseded")
    if case == "holdout":
        # All clauses of this fixture are exact personal declarations.
        expected = {"dog.name", "dog.age", "mother.name", "@ekin.coat",
                    "identity.favorite_color", "dog.collar", "@ekin.eyes"}
        active = [r["memory_key"] for r in rows if r["is_active"]]
        require(len(active) == len(expected) and set(active) == expected, "unexpected extracted claims")
    if case.startswith("favorite"):
        previous, current = {
            "favorite": ("blue", "green"), "favorite-en": ("violet", "red"),
            "favorite-tr": ("yellow", "orange"),
        }[case]
        values = [r for r in rows if r["memory_key"] == "identity.favorite_color"]
        new, = [r for r in values if r["is_active"]]
        old, = [r for r in values if not r["is_active"]]
        require(current in new["fact"] and previous in old["fact"] and old["superseded_by"] == new["id"],
                "preference conflict")


def desktop(case: str, phase: int, mode: str, seed: int, review: bool, second: bool, password: str) -> None:
    # Import Qt and Lynx only after setting up the disposable environment.
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPlainTextEdit

    import lynx_gui as gui
    from lynx_core import model_server as server
    from lynx_core import fact_extractor, source_dialog, tool_execution, turn
    from lynx_core.document_store import DocumentStore
    from lynx_core.profile_storage import active_session
    from lynx_core.settings import load_settings, save_settings
    from lynx_core.text_normalization import normalize_display_text
    from lynx_core.text_to_speech import TextToSpeechService

    gui.protect_process()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    errors = []
    sys.excepthook = lambda kind, value, tb: errors.append(kind.__name__)

    def wait(until, seconds: int = 480) -> None:
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            app.processEvents()
            require(not errors, "Qt callback failed")
            if until():
                return
            sleep(0.005)
        raise TimeoutError("desktop operation")

    def create_view(shell):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            settings = replace(load_settings(), model_name=os.environ["LYNX_TEST_GGUF"],
                               port=probe.getsockname()[1], tts_enabled=True)
            require((settings.context_size, settings.temperature, settings.gpu_layers,
                     settings.max_response_tokens, settings.semantic_enabled, settings.memory_top_k)
                    == (4096, 0.4, 0, 0, False, 4), "unexpected product defaults")
            save_settings(settings)
        return gui.SessionView(shell)

    window = gui.LynxMainWindow()
    window.factory = create_view
    window.showFullScreen()
    app.processEvents()
    chunks: list[str] = []
    speech: list[str] = []
    trace = {}
    engines = []
    ask, build, resolve, ledger = gui.ask_model, server.build_server_command, turn.answer_from_memory, turn.monthly_ledger

    extract = fact_extractor._call_fact_model
    extractions = 0

    def extract_live(*args, **kwargs):
        nonlocal extractions
        response = extract(*args, **kwargs)
        extractions += 1
        return response

    def generate(*args, **kwargs):
        response = ask(*args, **kwargs)
        trace["model_tokens"] = response.completion_tokens
        return response

    def locate(*args, **kwargs):
        answer = resolve(*args, **kwargs)
        trace["sources"] = [(s.claim.key, s.fact_id, s.conversation_id, s.message_id)
                            for s in answer.sources]
        return answer

    def amounts(*args, **kwargs):
        entries = ledger(*args, **kwargs)
        trace["amounts"] = sorted(entries)
        return entries

    def seeded(settings=None):
        command = build(settings)
        require("--offline" in command and "127.0.0.1" in command and "-m" in command,
                "expected a local offline server")
        return [*command, "-s", str(seed)]

    def store(**kwargs):
        actual = DocumentStore(use_fts=case == "notes", **kwargs)
        engines.append(actual.fts_enabled)
        return actual

    calculate = tool_execution.calculate

    def compute(*args, **kwargs):
        trace["calculations"] = trace.get("calculations", 0) + 1
        return calculate(*args, **kwargs)

    def close() -> None:
        if window.isVisible():
            window.request_exit()
            wait(lambda: not window.isVisible(), 90)
        require(server.server_process is None and active_session() is None, "incomplete shutdown")
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        record(closed=True, case=case, phase=phase)

    def state() -> dict:
        pending = list(view.db.connection.execute(
            "SELECT id, needs_facts, needs_title FROM messages WHERE needs_facts OR needs_title"
        ))
        return dict(extractions=extractions, pending=[tuple(row) for row in pending],
                    facts=[(r["id"], r["memory_key"], r["source_message_id"], r["is_active"], r["superseded_by"])
                           for r in view.db.list_facts()],
                    summaries=[r["conversation_id"] for r in view.db.list_recent_summaries(for_recall=True)])

    def capture(widget, label: str) -> None:
        output = os.getenv("LYNX_TEST_SCREENSHOTS")
        if output:
            # Only completed, synthetic chat and Actions widgets. Never
            # capture an unlock form, a model trace or a settings panel.
            target = Path(output) / f"{case}-{mode}-{label}.png"
            require(widget.grab().save(str(target)), "failed to capture a synthetic answer")

    def send(step: Turn, number: int) -> None:
        chunks.clear()
        speech.clear()
        trace.clear()
        engines.clear()
        if step.lines:
            note = Path.home() / f"diary-{number}.txt"
            note.write_text("\n".join(step.lines), encoding="utf-8")
            view.sources_dialog.submit(source_dialog.SourceJob(
                source_dialog.SourceAction.ADD, name=f"Diary {number}", path=note,
            ))
            wait(lambda: not view._threads and not view.sources_dialog.busy)
            selected = view.sources_dialog.active
            require(selected and selected.id == view.collection_id and selected.name == f"Diary {number}",
                    "wrong collection")
        require(view.send_button.isEnabled(), "disabled send button")
        cid = view.active_conversation_id
        before = state()["pending"]
        view.input_box.setText(step.text)
        view.send_button.click()
        require(view._turn, "turn did not start")
        wait(lambda: not view._turn)
        user, reply = view.db.get_conversation_messages(cid)[-2:]
        require(user["content"] == step.text and reply["role"] == "assistant", "turn not saved")
        report = view._reports[reply["id"]]
        cursor = QTextCursor(view.chat_screen.document())
        start, end = view.message_spans[reply["id"]]
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        rendered = cursor.selectedText().replace("\u2029", "\n")
        answer = reply["content"]
        require(rendered == answer.replace("\r\n", "\n"), "visible and saved answers differ")
        require(speech == [answer], "unexpected speech text")
        stream = "".join(chunks)
        if case in {"cat", "main"} and phase == 0 and number == 3:
            capture(view.chat_screen, "unknown")
        if case == "cat" and phase == 3 and number == 1:
            capture(view.chat_screen, "corrected")
        view.chat.actions.click()
        details = view.pages.current.findChild(QPlainTextEdit).toPlainText()
        if case == "notes" and number in (0, 8):
            capture(view.pages.current, "disputed" if report.clarification else "selected")
        view.pages.back()
        if review:
            record(case=case, phase=phase, chat=cid, user=user["id"], reply=reply["id"], question=step.text,
                   visible_saved_spoken=answer, deltas=len(chunks), pending_before=before,
                   selected=report.decision.selected, effective=report.decision.effective,
                   status=report.answer_verification, clarification=report.clarification,
                   evidence=report.evidence_verification, arithmetic=report.arithmetic_verification,
                   actions=[(s.tool, s.failure or s.verification, s.inputs) for s in report.results], **trace)
        require(report.decision.selected == mode, "wrong foreground mode")
        require(not stream or normalize_display_text(stream).strip() == answer.strip(), "discarded visible delta")
        if step.model:
            require(chunks and trace.get("model_tokens"), "expected streamed local generation")
        elif step.required or step.lines:
            require(not chunks, "protected answer streamed before checks")
        if step.lines:
            require(len(engines) >= 2 and all(enabled == (case == "notes") for enabled in engines),
                    "wrong indexing or search route")
            require(report.citations[0].filename == note.name, "wrong cited source")
        if case in {"cat", "main"} and phase == 0 and number == 2:
            require(any(facts for _, facts, _ in before), "first question missed pending extraction")
        check_response(step, answer, stream, report, details, trace.get("calculations", 0))

    with ExitStack() as stack:
        for obj, key, fn in (
            (server, "build_server_command", seeded), (gui, "ask_model", generate),
            (fact_extractor, "_call_fact_model", extract_live),
            (turn, "answer_from_memory", locate), (turn, "monthly_ledger", amounts),
            (TextToSpeechService, "availability_error", lambda self: None),
            (TextToSpeechService, "speak", lambda self, text: speech.append(text)),
        ):
            stack.enter_context(patch.object(obj, key, fn))
        if case in {"notes", "scan"}:
            stack.enter_context(patch.object(tool_execution, "calculate", compute))
            stack.enter_context(patch.object(source_dialog, "DocumentStore", store))
            stack.enter_context(patch.object(gui, "TurnServices", lambda **kw: turn.TurnServices(store=store, **kw)))
        stack.callback(close)
        name = "Second" if second else "Testing"
        if phase == 0 or second:
            require(window.picker.names.count() == int(second), "unexpected profiles in isolated home")
            window.picker.create.click()
            form = window.pages.current
            form.name.setText(name)
            form.testing.setChecked(True)
            form.new.setText(password)
            form.confirm.setText(password)
            form.apply.click()
            wait(lambda: not window.busy)
        item, = window.picker.names.findItems(name, Qt.MatchFlag.MatchExactly)
        window.picker.names.setCurrentItem(item)
        QTest.keyClick(window.picker.names, Qt.Key.Key_Return)
        unlock = window.pages.current.password
        unlock.setText(password)
        QTest.keyClick(unlock, Qt.Key.Key_Return)
        wait(lambda: not window.busy)
        view = window.view
        require(view and window.session.kind == "testing" and window.session.profile.protected, "unprotected profile")
        wait(lambda: not view._threads and view._cancel is None)
        require(server.server_process and server.is_server_running(view.settings), "no owned local server")
        require(not view.collection_id and not view.selected_file_paths and view.voice_enabled, "bad initial selection")
        require(view.mode_selector.currentData() == "auto", "unexpected default mode")
        view.mode_selector.select_mode(mode)
        update = view.on_content_update

        def observe(text: str) -> None:
            chunks.append(text)
            update(text)

        view.on_content_update = observe
        view.home.new.click()
        require(not view.db.get_conversation_messages(view.active_conversation_id), "expected new chat")
        record(opened=True, case=case, phase=phase, seed=seed, mode=mode, protected=True, **state())
        for number, step in enumerate(CASES[case][phase]):
            if step == "new":
                last = view.active_conversation_id
                view.new_chat_button.click()
                require(last != view.active_conversation_id and
                        not view.db.get_conversation_messages(view.active_conversation_id), "chat was reused")
            elif step == "drain":
                wait(lambda: view.scheduler.idle and not view._threads)
                snapshot = state()
                require(not snapshot["pending"], "deferred jobs remain")
                if review:
                    record(drained=True, **snapshot)
            elif step == "off":
                view._settings("Memory")
                editor = view.pages.current.content
                editor.memory_top_k_input.setValue(0)
                editor.accept()
                view.show_chat()
                require(view.settings.memory_top_k == load_settings().memory_top_k == 0, "memory still enabled")
            else:
                send(step, number)
        if phase == 0 and (case in {"cat", "combined", "main", "reverse", "mixed", "siblings"}
                           or case.startswith("favorite")):
            require(extractions, "no completed local fact extraction")
        check_facts(case, phase, view.db.list_facts())


def main() -> None:
    if sys.argv[1:] == ["--child"]:
        root = Path(os.environ["TMPDIR"])
        require(root.name.startswith("lynx-desktop-") and root.is_absolute()
                and all(Path(os.environ[key]) == root / key for key in ("HOME", "LYNX_DATA_DIR", "XDG_CONFIG_HOME")),
                "missing isolated desktop environment")
        desktop(**json.load(sys.stdin))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gguf", type=Path, default=os.getenv("LYNX_TEST_GGUF"),
                        help="explicit cached Qwen3 4B Q4_K_M .gguf (or LYNX_TEST_GGUF)")
    parser.add_argument("--case", choices=(*CASES, "all"), default="cat")
    parser.add_argument("--mode", choices=("auto", "instant", "deep"), default="auto")
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--review", action="store_true", help="show synthetic answers, IDs and tool checks")
    parser.add_argument("--screenshots", type=Path, metavar="NEW_DIRECTORY",
                        help="save selected synthetic widgets in a new private directory")
    args = parser.parse_args()
    if not args.gguf or args.gguf.suffix.lower() != ".gguf" or not args.gguf.is_file():
        parser.error("supply a readable local model with --gguf")
    args.gguf = args.gguf.absolute()
    if not 0 <= args.seed < 2**32 - 1:
        parser.error("seed is out of range")
    if args.screenshots:
        args.screenshots = args.screenshots.absolute()
        args.screenshots.mkdir(mode=0o700, exist_ok=False)
    cases = tuple(name for name in CASES if name != "main") if args.case == "all" else (args.case,)
    if args.case == "cat":
        cases = ("cat", "combined")
    for name in cases:
        run_case(name, args)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except Exception as error:
        # No paths, profile data, settings, trace locals or model diagnostics.
        frames = [(f.name, f.lineno) for f in traceback.extract_tb(error.__traceback__)]
        reason = str(error) if type(error) in (AssertionError, TimeoutError) else type(error).__name__
        record(failed=reason, frames=frames)
        sys.exit(1)
