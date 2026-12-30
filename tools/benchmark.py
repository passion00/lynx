"""Run synthetic offscreen desktop turns on an existing local GGUF, including v0.1."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

import requests

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {
    "greeting": "Hello!",
    "ordinary": "In one short sentence, what is a rainbow?",
    "fact": "My cat is named Luna. Reply with the name only.",
}


def run_turn(gui, app, db_path: Path, prompt: str) -> dict:
    """Observe the actual document. The old desktop renders only the final reply."""
    database = gui.LynxDatabase
    view = getattr(gui, "SessionView", gui.LynxMainWindow)
    counts = [0, 0]
    first = complete = None
    original_send = requests.Session.send

    def observe_request(session, request, **options):
        if request.url.endswith("/chat/completions"):
            counts[int(complete is not None)] += 1
        return original_send(session, request, **options)

    direct = http.client.HTTPConnection.request

    def observe_direct(client, method, url, *args, **kwargs):
        if type(client) is http.client.HTTPConnection and url.endswith("/chat/completions"):
            counts[int(threading.current_thread().name == "lynx-background")] += 1
        return direct(client, method, url, *args, **kwargs)

    with (
        patch.object(http.client.HTTPConnection, "request", observe_direct),
        patch.object(gui, "LynxDatabase", lambda *a, **kw: database(db_path)),
        patch.object(view, "start_server_in_background"),
        patch.object(requests.Session, "send", observe_request),
    ):
        window = view()
        window.on_server_ready()
        window.show()
        if hasattr(window, "show_chat"):
            window.show_chat()
        app.processEvents()

        def observe_screen():
            nonlocal first
            text = window.chat_screen.toPlainText()
            speaker = "LYNX\n" if hasattr(window, "show_chat") else "Lynx:"
            if first is None and text.partition(speaker)[2].strip():
                first = monotonic()

        window.chat_screen.textChanged.connect(observe_screen)
        window.input_box.setText(prompt)
        start = monotonic()
        window.send_message()
        while monotonic() - start < 240:
            app.processEvents()
            if window.send_button.isEnabled():
                if complete is None:
                    complete = monotonic()
                scheduler = getattr(window, "scheduler", None)
                if scheduler is None or (scheduler.idle and not window._threads):
                    break
            sleep(0.002)
        else:
            raise TimeoutError("Turn exceeded 240 seconds")
        if (
            first is None
            or window.db.get_conversation_messages(window.active_conversation_id)[-1]["role"]
            != "assistant"
        ):
            raise RuntimeError("No completed answer in test database")
        elapsed = monotonic() - start
        measurements = {}
        if hasattr(window, "scheduler"):
            window.scheduler.shutdown()
            stats = window.diagnostics.snapshot()
            if counts != [stats.foreground_requests, stats.background_requests]:
                raise AssertionError("Request counter mismatch")
            measurements = {
                "memory_ms": round(stats.memory_ms, 3),
                "prompt_tokens": stats.prompt_tokens,
                "estimated": stats.estimated,
                "server_tps": stats.tokens_per_second,
                "generation_s": round(stats.generation_s, 3),
            }
        window.tts_service.shutdown()
        window.db.close()
        window.hide()
        window.deleteLater()
        app.processEvents()
        return {
            "first_visible_s": round(first - start, 3),
            "answer_s": round(complete - start, 3),
            "idle_s": round(elapsed, 3),
            "foreground": counts[0],
            "background": counts[1],
            **measurements,
        }


def managed_smoke(directory: Path, port: int, model: Path | None = None) -> None:
    """Exercise the actual managed server and desktop using only synthetic state."""
    data = directory / "synthetic"
    os.environ.update(LYNX_DATA_DIR=str(data), QT_QPA_PLATFORM="offscreen")
    sys.path.insert(0, str(ROOT))
    from PySide6.QtWidgets import QApplication

    from lynx_core import model_server
    from lynx_core.profiles import ProfileStore
    from lynx_core.settings import LynxSettings, save_settings
    from lynx_gui import LynxMainWindow

    store = ProfileStore(data)
    profile = store.create("Benchmark")
    with closing(store.unlock(profile.identifier)) as session, session.bound():
        selected = LynxSettings(port=port)
        if model:
            selected.model_name = str(model.resolve(strict=True))
        save_settings(selected)
    app = QApplication.instance() or QApplication([])
    shell = LynxMainWindow(store)

    def wait(predicate, limit=180):
        deadline = monotonic() + limit
        while monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            sleep(0.008)
        raise TimeoutError("Timed out during managed smoke test")

    def send(text):
        window.input_box.setText(text)
        window.send_message()
        wait(
            lambda: (
                window.send_button.isEnabled()
                and window.scheduler.idle
                and not window._threads
            )
        )
        message = window.db.get_conversation_messages(window.active_conversation_id)[-1]
        if message["role"] != "assistant":
            raise RuntimeError("No completed reply")
        measurements = window.diagnostics.snapshot()
        if measurements.foreground_requests != 1 or measurements.first_visible_s is None:
            raise RuntimeError("Unexpected generation count or missing visible text")
        return message["content"]

    try:
        shell.show()
        shell.picker.select(shell.picker.names.item(0))
        wait(lambda: not shell.busy)
        window = shell.view
        if window is None:
            raise RuntimeError("Cannot open synthetic profile")
        window.show_chat()
        wait(lambda: window.send_button.isEnabled() and not window._threads)
        if not model_server.is_server_running():
            raise RuntimeError(
                "Managed server unavailable. Check offline cache or local model path."
            )
        if window.db.db_path.parent != store.directory / profile.identifier:
            raise RuntimeError("Expected isolated storage")
        print("Managed offline startup passed", flush=True)
        send(SCENARIOS["fact"])
        facts = window.db.list_facts("Luna")
        if not facts or not facts[0]["source_message_id"]:
            raise RuntimeError("Expected an extracted fact with provenance")
        print("Background extraction passed", flush=True)
        title = window.db.get_conversation(window.active_conversation_id)["title"]
        if title == "New Conversation":
            raise RuntimeError("Expected an automatic title")
        print(
            "Automatic title",
            "fallback" if title == SCENARIOS["fact"] else "generated",
            flush=True,
        )
        window.db.save_fact("The user's father is named Alex.", "family")
        for language, question in (
            ("English", "What is my cat's name?"),
            ("Turkish", "Kedimin adı ne?"),
        ):
            window.load_conversation(window.db.start_conversation(f"Synthetic {language}"))
            answer = send(question)
            if "luna" not in answer.casefold() or "alex" in answer.casefold():
                raise RuntimeError(f"Incorrect {language} cross-conversation recall")
            print(f"Ranked {language} chat recall passed", flush=True)
        interrupted = window.db.start_conversation("Synthetic cancellation")
        window.load_conversation(interrupted)
        window.input_box.setText("Count from 1 to 100, one number per line.")
        window.send_message()
        wait(lambda: window.diagnostics.snapshot().first_visible_s is not None)
        window.stop_generation_button.click()
        wait(lambda: window.send_button.isEnabled() and not window._threads)
        if (
            not window.diagnostics.snapshot().interrupted
            or len(window.db.get_conversation_messages(interrupted)) != 1
        ):
            raise RuntimeError("Partial reply saved or interrupt missed")
        print("Live stream cancellation passed", flush=True)
        model_server.stop_llama_server()
        window.load_conversation(window.db.start_conversation("Synthetic attachment"))
        note = directory / "demo.txt"
        note.write_text("The sample flower is a tulip.", encoding="utf-8")
        window.selected_file_paths = [str(note)]
        answer = send("What flower is named in the attached file? Reply with its name only.")
        if "tulip" not in answer.casefold() or window.selected_file_paths:
            raise RuntimeError("Attachment validation failed")
        if not model_server.is_server_running():
            raise RuntimeError("Server did not recover")
        print("Server recovery and temporary attachment passed", flush=True)
    finally:
        shell.request_exit()
        wait(lambda: not shell.isVisible())
        if shell._failed or shell.session or model_server.server_process is not None:
            raise RuntimeError("Managed server was not reaped")
        print("Managed shutdown passed", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--managed-smoke", action="store_true")
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    if not args.managed_smoke and not args.gguf:
        parser.error("Specify --managed-smoke or --gguf")
    source = args.source.resolve()
    server = ROOT / "llama.cpp/build/bin/llama-server"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with tempfile.TemporaryDirectory() as temporary:
        if args.managed_smoke:
            managed_smoke(Path(temporary), port, args.gguf)
            return
        model = args.gguf.resolve(strict=True)
        home = Path(temporary)
        data = home / "lynx/data"
        data.mkdir(parents=True)
        settings = dict(
            model_name="local-benchmark",
            host="127.0.0.1",
            port=port,
            temperature=0.4,
            context_size=8192,
            gpu_layers=0,
            max_response_tokens=0,
            fact_extractor_max_tokens=160,
            tts_enabled=False,
        )
        (data / "settings.json").write_text(json.dumps(settings))
        os.environ.update(
            HOME=temporary,
            LYNX_DATA_DIR=str(data),
            QT_QPA_PLATFORM="offscreen",
            NO_PROXY="127.0.0.1",
        )
        sys.path.insert(0, str(source))
        from PySide6.QtWidgets import QApplication

        import lynx_gui as gui

        if hasattr(gui, "SessionView"):
            # The comparative harness uses explicit, isolated, non-profile
            # databases and a benchmark-owned server on every revision.
            from lynx_core import settings as preferences

            preferences.SETTINGS_PATH = data / "settings.json"
        app = QApplication.instance() or QApplication([])
        command = [
            str(server),
            "-m",
            str(model),
            "--offline",
            "--alias",
            settings["model_name"],
            "--host",
            settings["host"],
            "--port",
            str(port),
            "-c",
            "8192",
            "-ngl",
            "0",
            "-np",
            "1",
            "-s",
            "17",
            "--no-cache-prompt",
        ]
        process = subprocess.Popen(
            command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            deadline = monotonic() + 120
            while monotonic() < deadline and process.poll() is None:
                try:
                    if requests.get(f"http://127.0.0.1:{port}/health", timeout=1).ok:
                        break
                except requests.RequestException:
                    pass
                sleep(0.2)
            else:
                raise RuntimeError("Benchmark server unavailable")
            for index in range(args.repeat):
                for name, prompt in SCENARIOS.items():
                    stats = run_turn(gui, app, data / f"{index}-{name}.db", prompt)
                    print(json.dumps(dict(trial=index + 1, case=name, **stats)), flush=True)
        finally:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
