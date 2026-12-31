"""Capture the real single-window desktop with synthetic inputs and offline transports."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def capture(folder: Path, width: int, height: int, *, reasoning: bool = False,
            fullscreen: bool = False, inventory: bool = False) -> None:
    # Set the profile before Qt or any Lynx module is imported.
    sys.path.insert(0, str(ROOT))
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from lynx_core.appearance import BUNDLED
    from lynx_core.database import LynxDatabase
    from lynx_core.model_http import ModelError
    from lynx_core.profiles import ProfileStore
    from lynx_core.settings import LynxSettings, save_settings
    from lynx_core.source_dialog import SourceAction, SourceJob
    from lynx_gui import LynxMainWindow

    app = QApplication([])
    app.setCursorFlashTime(0)
    store = ProfileStore()
    profile = store.create("Ada")
    store.create("İpek", uuid4().hex)
    store.create("Testing", testing=True)
    with (
        closing(store.unlock(profile.identifier)) as session,
        session.bound(),
        closing(LynxDatabase()) as db,
        patch("lynx_core.memory_store._now", return_value="2026-12-28T10:30:00.000000"),
    ):
        save_settings(LynxSettings(user_name="Ada", context_size=8192, tts_enabled=True))
        for title, category, text in (
            ("Balcony garden", "project", "I grow mint and basil on the balcony."),
            ("Books", "preference", "I like reading science fiction."),
            ("Our new cat", "family", "My cat is named Milo."),
            ("A small correction", "family", "My cat is named Miso."),
            ("A sunny spot", "family", "Miso naps on the windowsill in the afternoon."),
        ):
            chat = db.start_conversation(title)
            message = db.save_message(chat, "user", text)
            db.save_fact(text, category, chat, message)
        chat = db.start_conversation("Miso’s favorite spot")
        for role, text in (
            ("user", "Where does Miso like to sleep?"),
            ("assistant", "Miso likes to nap on the windowsill in the afternoon sun."),
            ("user", "Could you say that in Turkish?"),
            ("assistant", "Miso öğleden sonra güneşli pencere kenarında uyumayı seviyor."),
        ):
            db.save_message(chat, role, text)

    def wait(predicate) -> None:
        deadline = monotonic() + 20
        while monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            sleep(0.005)
        raise TimeoutError("Synthetic UI operation did not finish")

    def shot(name: str) -> None:
        QTest.qWait(75)
        if [widget for widget in app.topLevelWidgets() if widget.isVisible()] != [shell]:
            raise RuntimeError("Expected exactly one visible window")
        frame = shell.grab()
        if fullscreen:
            if not shell.isFullScreen() or shell.size() != app.primaryScreen().size():
                raise RuntimeError("Window does not fill the synthetic display")
            # Qt rounds logical dimensions up for some fractional scale factors.
            frame = frame.copy(0, 0, width, height)
        if not frame.save(str(folder / f"{name}.png")):
            raise RuntimeError(f"Could not capture {name}")

    def capture_tools() -> None:
        notes = Path.home() / "Worksheets"
        notes.mkdir()
        document = notes / "Walking log.md"
        document.write_text("Monday distance: 12 km\nTuesday distance: 4 km\n", encoding="utf-8")
        window.start_new_conversation()
        window.open_sources()
        dialog = window.sources_dialog
        wait(lambda: not dialog.busy)
        dialog.submit(SourceJob(SourceAction.ADD, name="Walking log", path=notes))
        wait(lambda: not dialog.busy)
        shot("sources")
        dialog.use.click()
        window.input_box.setText("In my notes, find the total distance in meters, then add 2 m.")
        window.send_message()
        wait(lambda: not window._turn and not window._threads)
        report = next(iter(window._reports.values()))
        if not report.citations or report.answer_verification != "verified":
            raise RuntimeError("Expected a verified answer with a source")
        shot("reasoning")
        window.show_actions()
        shot("actions")
        window.pages.back()
        window.open_citation(report.citations[0].handle)
        wait(lambda: not window._threads)
        shot("excerpt")
        window.pages.back()
        window.selected_file_paths = [str(document)]
        window.refresh_attachment_list()
        window.chat.search_attachments.setChecked(True)
        window.input_box.setText("Toplam mesafeyi kilometre olarak göster.")
        shot("attachments")

    def capture_inventory() -> None:
        # Work in a different temporary catalog. Never preview a checkout's
        # real playground or point an importer at the synthetic chat profiles.
        nonlocal shell
        with tempfile.TemporaryDirectory() as demo:
            project = Path(demo) / "Old Lynx"
            legacy = ProfileStore(Path(demo) / "Chat data")
            for root, value in ((project, "Yürüyüş · Walking"), (legacy.root, "Separate note")):
                notes = root / "playground"
                notes.mkdir(parents=True)
                (notes / "İzmir.txt").write_text(value, encoding="utf-8")
            with closing(LynxDatabase(legacy.root / "lynx.db")) as history:
                history.start_conversation("Synthetic history")
            with patch("lynx_core.legacy_profile.PROJECT_ROOT", project):
                shell = LynxMainWindow(legacy)
                show()
                try:
                    shell.picker.adopt.click()
                    form = shell.pages.current
                    if form.inventory_items.count() != 3 or form.playground.count() != 3:
                        raise RuntimeError("Expected two separate synthetic playgrounds")
                    shot("adoption")
                    form.playground.showPopup()
                    shot("playgrounds")
                    shell.pages.back()
                    form.omit.click()
                    form.name.setText("Ada")
                    form.new.setText(uuid4().hex)
                    form.apply.click()  # Missing confirmation. No adoption should start.
                    if (shell.busy or not form.omit.isChecked() or not form.unprotected.isVisible()
                            or form.unprotected.isChecked() or form.new.text() or form.confirm.text()):
                        raise RuntimeError("Expected an empty password retry with a separate choice")
                    shot("protection-retry")
                    form.cancel.click()
                    if legacy.list_profiles() or (legacy.root / "backups").exists():
                        raise RuntimeError("Inventory preview changed the catalog")
                finally:
                    shell.request_exit()
                    wait(lambda: not shell.isVisible())
                    shell.deleteLater()

    def show() -> None:
        if fullscreen:
            shell.showFullScreen()
        else:
            shell.showNormal()
            shell.resize(width, height)

    with (
        patch("lynx_gui.start_llama_server"),
        patch("lynx_gui.TextToSpeechService") as piper,
        patch("lynx_gui.summarize_and_store_current_conversation"),
        patch("lynx_gui.ask_model", side_effect=AssertionError("Unexpected model call")),
        patch("lynx_core.context_budget.request_json", side_effect=ModelError()),
        patch("lynx_core.reasoning.request_json", side_effect=ModelError()),
    ):
        piper.return_value.availability_error.return_value = None
        if inventory:
            capture_inventory()
        shell = LynxMainWindow(store)
        show()
        try:
            shot("profiles")
            shell.picker.create.click()
            shot("create")
            shell.pages.back()
            locked = next(shell.picker.names.item(i) for i in range(shell.picker.names.count())
                          if shell.picker.names.item(i).text() == "İpek")
            shell.picker.select(locked)
            shot("unlock")
            shell.pages.back()
            shell.picker.select(shell.picker.names.item(0))
            wait(lambda: shell.view and not shell.view._threads and shell.view.scheduler.idle)
            window = shell.view
            if window.desktop.art.path != BUNDLED or window.desktop.art.image.isNull():
                raise RuntimeError("Expected the bundled desktop image")
            shot("home")
            window.home.resume.click()
            shot("chat")
            window.appearance_action.trigger()
            shot("appearance")
            window.pages.back()
            window.chat.menu.click()
            window.conversation_search.setText("Miso")
            QTest.qWait(250)
            shot("search")
            window.memory_button.click()
            shot("memory")
            window.pages.back()
            window.chat.menu.setChecked(False)
            window.show_settings()
            page = window.pages.current
            for category, filename in (("Model & reasoning", "model"), ("Voice", "voice"),
                                       ("Privacy & security", "security")):
                page.list.setCurrentRow(page.categories.index(category))
                shot(filename)
            window.pages.back()
            if reasoning:
                capture_tools()
        finally:
            shell.request_exit()
            wait(lambda: not shell.isVisible())
            if shell.session or shell.view or shell._failed:
                raise RuntimeError("Desktop did not shut down cleanly")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New folder for synthetic PNGs")
    parser.add_argument("--reasoning", action="store_true", help="Also capture an indexed calculation")
    parser.add_argument("--inventory", action="store_true", help="Preview two synthetic legacy playgrounds")
    parser.add_argument("--fullscreen", action="store_true",
                        help="Use a full display in physical pixels instead of a logical window size")
    parser.add_argument("--width", type=int, default=1366)
    parser.add_argument("--height", type=int, default=768)
    options = parser.parse_args()
    options.output.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(
            HOME=home, TMPDIR=home, XDG_RUNTIME_DIR=home,
            XDG_CONFIG_HOME=str(Path(home) / "config"),
            XDG_CACHE_HOME=str(Path(home) / "cache"),
            XDG_DATA_HOME=str(Path(home) / "data-home"),
            XDG_STATE_HOME=str(Path(home) / "state"),
            LYNX_DATA_DIR=str(Path(home) / "data"),
            QT_QPA_PLATFORM="offscreen",
        )
        if options.fullscreen:
            configuration = Path(home) / "screen.json"
            configuration.write_text(json.dumps({"screens": [
                {"name": "Synthetic", "x": 0, "y": 0, "width": options.width,
                 "height": options.height, "logicalDpi": 96, "logicalBaseDpi": 96,
                 "devicePixelRatio": 1.0},
            ]}))
            os.environ["QT_QPA_PLATFORM"] = f"offscreen:configfile={configuration}"
        capture(options.output, options.width, options.height, reasoning=options.reasoning,
                fullscreen=options.fullscreen, inventory=options.inventory)


if __name__ == "__main__":
    main()
