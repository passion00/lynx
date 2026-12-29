"""Capture a synthetic desktop using the bundled wallpaper and no local services."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from time import monotonic
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def capture(folder: Path, width: int, height: int, *, reasoning: bool = False) -> None:
    # The caller sets the profile before Qt or any Lynx module is imported.
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget

    from lynx_core.appearance import BUNDLED
    from lynx_core.database import LynxDatabase
    from lynx_core.settings import LynxSettings, save_settings
    from lynx_core.source_dialog import DetailsDialog, ExcerptDialog, SourceAction, SourceJob
    from lynx_gui import LynxMainWindow

    app = QApplication([])
    app.setCursorFlashTime(0)
    save_settings(LynxSettings(user_name="Ada", context_size=8192, tts_enabled=True))
    # Use a fixed date for the fictional memories so captures are reproducible.
    with (
        closing(LynxDatabase()) as db,
        patch("lynx_core.memory_store._now", return_value="2026-12-28T10:30:00.000000"),
    ):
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

    errors: list[Exception] = []

    def shot(name: str, widget: QWidget) -> None:
        QTest.qWait(75)
        if not widget.isVisible() or not widget.grab().save(str(folder / f"{name}.png")):
            raise RuntimeError(f"Could not capture {name}")

    def modal(name: str) -> None:
        dialog = app.activeModalWidget()
        try:
            shot(name, dialog)
        except Exception as error:
            errors.append(error)
        finally:
            if dialog:
                dialog.close()

    def capture_tools() -> None:
        def wait_for(predicate) -> None:
            deadline = monotonic() + 15
            while not predicate():
                if monotonic() >= deadline:
                    raise TimeoutError("Synthetic turn did not complete")
                QTest.qWait(10)

        notes = Path.home() / "Worksheets"
        notes.mkdir()
        document = notes / "Diferansiyel denklemler · İstanbul çalışma grubu · Örnek çalışma sayfası.md"
        document.write_text("Exercise 3: y′ + 2y = x\nÇözümüm: y = C exp(−2x) + x/2", encoding="utf-8")
        window.start_new_conversation()
        dialog = window.sources_dialog
        dialog.show()
        dialog.submit(SourceJob(SourceAction.ADD, name="MAT219 · Çalışma notları", path=notes))
        wait_for(lambda: not dialog.busy)
        shot("sources", dialog)
        dialog.use.click()
        window.activateWindow()
        window.input_box.setText("MAT219 notlarımda soru 3 için çözümümü kontrol et ve hatayı açıkla.")
        window.send_message()
        wait_for(lambda: not window._turn and not window._threads)
        report = next(iter(window._reports.values()))
        if not report.citations or len(report.results) != 4:
            raise RuntimeError("Expected four completed actions and a source")
        shot("reasoning", window)
        window.show_actions()
        details = window.findChild(DetailsDialog)
        shot("actions", details)
        details.close()
        window.open_citation(report.citations[0].handle)
        wait_for(lambda: not window._threads)
        excerpt = window.findChild(ExcerptDialog)
        shot("excerpt", excerpt)
        excerpt.close()
        window.selected_file_paths = [str(document)]
        window.refresh_attachment_list()
        window.chat.search_attachments.setChecked(True)
        window.input_box.setText("İkinci sorunun çözümünü de göster.")
        shot("attachments", window)

    def run() -> None:
        if window._threads or not window.scheduler.idle:
            QTimer.singleShot(25, run)
            return
        try:
            if window.desktop.art.path != BUNDLED or window.desktop.art.image.isNull():
                raise RuntimeError("Expected the bundled desktop image")
            shot("home", window)
            window.home.resume.click()
            shot("chat", window)
            QTimer.singleShot(50, lambda: modal("appearance"))
            window.appearance_action.trigger()
            window.activateWindow()
            window.chat.menu.click()
            window.conversation_search.setText("Miso")
            # Let the normal search debounce and Qt's clear-button fade finish.
            QTest.qWait(250)
            shot("search", window)
            QTimer.singleShot(50, lambda: modal("memory"))
            window.memory_button.click()
            if reasoning:
                capture_tools()
        except Exception as error:
            errors.append(error)
        finally:
            window.request_shutdown()

    with (patch("lynx_gui.start_llama_server"), patch("lynx_gui.TextToSpeechService") as piper,
          patch("lynx_gui.summarize_and_store_current_conversation")):
        piper.return_value.availability_error.return_value = None
        window = LynxMainWindow()
        window.resize(width, height)
        window.show()
        QTimer.singleShot(25, run)
        result = app.exec()
        if errors:
            raise errors[0]
        if result or not window._shutdown_complete:
            raise RuntimeError("Desktop did not shut down cleanly")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New folder for synthetic PNGs")
    parser.add_argument("--reasoning", action="store_true", help="Also capture a local worksheet check")
    parser.add_argument("--width", type=int, default=1366)
    parser.add_argument("--height", type=int, default=768)
    options = parser.parse_args()
    options.output.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(
            HOME=home,
            XDG_CONFIG_HOME=str(Path(home) / "config"),
            XDG_CACHE_HOME=str(Path(home) / "cache"),
            LYNX_DATA_DIR=str(Path(home) / "data"),
            QT_QPA_PLATFORM="offscreen",
        )
        capture(options.output, options.width, options.height, reasoning=options.reasoning)


if __name__ == "__main__":
    main()
