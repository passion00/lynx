"""Synthetic appearance, migration-free settings and actual Qt font rendering."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QTextLayout
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from lynx_core.appearance import ACCENT, BUNDLED, Appearance, readable_accent
from lynx_core.appearance_dialog import AppearanceDialog
from lynx_core.cold_signal import Artwork, font_families, load_artwork, typeface
from lynx_core.database import LynxDatabase
from lynx_core.permission_manager import PermissionManager
from lynx_core.settings import (
    LynxSettings,
    load_settings,
    save_appearance,
    save_settings,
    server_restart_required,
)
from lynx_gui import LynxMainWindow, ModelSettingsDialog


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "settings.json"

    def test_appearance_update_preserves_old_and_unknown_fields_in_both_directions(
        self,
    ) -> None:
        existing = {
            "model_name": "sample.gguf",
            "temperature": 0.5321,
            "tts_voice_model": "voice.onnx",
            "semantic_enabled": True,
            "display_name": "İpek",
            "appearance": {"future": [1, 2]},
            "extension": {"retained": True},
        }
        self.path.write_text(json.dumps(existing))
        before = load_settings(self.path)
        self.assertEqual(before.appearance, Appearance())
        self.assertEqual(before.user_name, "İpek")
        look = Appearance(
            chat_font="Custom",
            home_opacity=47,
            wallpaper="bundled",
            accent="#86FCED",
            reduced_motion=True,
        )
        save_appearance(look, self.path)
        raw = json.loads(self.path.read_text())
        self.assertEqual(raw.pop("appearance")["future"], [1, 2])
        existing.pop("appearance")
        self.assertEqual(raw, existing)
        after = load_settings(self.path)
        self.assertEqual(after.appearance, look)
        self.assertFalse(server_restart_required(before, after))
        after.tts_enabled = True
        save_settings(after, self.path)
        updated = load_settings(self.path)
        self.assertEqual(updated.appearance, look)
        self.assertTrue(updated.tts_enabled)
        raw = json.loads(self.path.read_text())
        self.assertEqual(raw["extension"], {"retained": True})
        self.assertEqual(raw["appearance"]["future"], [1, 2])

    def test_atomic_save_failure_and_invalid_input_preserve_original(self) -> None:
        self.path.write_text('{"model_name": "installed.gguf"}')
        previous = self.path.read_bytes()
        with (
            patch.object(Path, "replace", side_effect=PermissionError),
            self.assertRaises(OSError),
        ):
            save_appearance(Appearance(home_opacity=91), self.path)
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.path.write_text("{broken")
        self.assertEqual(load_settings(self.path), LynxSettings())
        with self.assertRaises(ValueError):
            save_appearance(Appearance(), self.path)
        self.assertEqual(self.path.read_text(), "{broken")

    def test_untrusted_appearance_and_color_validation(self) -> None:
        for value in ("#000000", "#061119", "red", "url(file)", None, True, {}, "#12345678"):
            self.assertFalse(readable_accent(value))
            self.assertEqual(Appearance.from_value({"accent": value}).accent, ACCENT)
        for value in (True, 10, "dark", None, []):
            self.assertEqual(Appearance.from_value(value), Appearance())
        settings = LynxSettings.from_dict(
            {
                "user_name": "Bad\nheading",
                "appearance": {
                    "accent": "#77eeaa",
                    "home_opacity": -42,
                    "chat_opacity": 400,
                    "font_scale": 100000,
                    "display_font": False,
                    "chat_font": 3,
                    "wallpaper": "https://example.invalid/image",
                    "reduced_motion": "true",
                },
            }
        )
        self.assertEqual(settings.user_name, "")
        self.assertEqual(
            settings.appearance,
            Appearance(
                accent="#77EEAA",
                home_opacity=0,
                chat_opacity=100,
                font_scale=140,
            ),
        )


class AppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "settings.json"
        self.enterContext(patch("lynx_core.settings.SETTINGS_PATH", self.path))
        self.enterContext(patch("lynx_core.appearance.DATA_DIR", self.root))
        self.policy = PermissionManager(
            home_dir=self.root, audit_path=self.root / "audit.jsonl"
        )
        self.enterContext(
            patch("lynx_core.cold_signal.get_permission_manager", return_value=self.policy)
        )
        self.local = self.root / "appearance" / "wallpaper.webp"
        self.local.parent.mkdir()

    def image(self, path: Path) -> None:
        image = QImage(320, 180, QImage.Format.Format_RGB32)
        image.fill(QColor("#4488EE"))
        self.assertTrue(image.save(str(path)))

    def window(self) -> LynxMainWindow:
        db = LynxDatabase(self.root / "test.db")
        self.addCleanup(db.close)
        chat = db.start_conversation("Sample")
        db.save_message(chat, "user", "A draft example 🐈")
        db.save_message(chat, "assistant", "İyi günler.")
        with (
            patch("lynx_gui.LynxDatabase", return_value=db),
            patch.object(LynxMainWindow, "start_server_in_background"),
        ):
            window = LynxMainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        self.addCleanup(window.scheduler.shutdown)
        self.addCleanup(window.tts_service.shutdown)
        self.addCleanup(window.context_timer.stop)
        window.show()
        window.show_chat()
        self.app.processEvents()
        return window

    def edit(self, window: LynxMainWindow, callback) -> None:
        errors = []

        def exercise() -> None:
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, AppearanceDialog)
                callback(dialog)
            except Exception as error:
                errors.append(error)
            finally:
                if dialog and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, exercise)
        window.appearance_action.trigger()
        if errors:
            raise errors[0]

    def test_profile_default_explicit_bundle_and_symlink_containment(self) -> None:
        self.assertEqual(Appearance().wallpaper_path(), BUNDLED)
        self.image(self.local)
        win = self.window()
        self.assertEqual(win.desktop.art.path, self.local)
        self.assertFalse(self.path.exists())
        self.assertEqual(win.desktop.art.image.size(), QSize(320, 180))

        def select(dialog):
            dialog.wallpaper.setCurrentIndex(dialog.wallpaper.findData("bundled"))
            dialog.apply.click()

        self.edit(win, select)
        self.assertEqual(win.desktop.art.path, BUNDLED)
        self.assertEqual(load_settings().appearance.wallpaper_path(), BUNDLED)
        self.assertEqual(set(json.loads(self.path.read_text())), {"appearance"})
        self.local.unlink()
        self.local.symlink_to(BUNDLED)
        self.assertEqual(Appearance().wallpaper_path(), BUNDLED)

    def test_model_dialog_preserves_appearance_and_speaker_name(self) -> None:
        look = Appearance(
            chat_opacity=44,
            font_scale=116,
            wallpaper="bundled",
            display_font="Orbitron",
            chat_font="Oxanium",
            reduced_motion=True,
        )
        original = LynxSettings(
            appearance=look,
            user_name="İpek",
            tts_enabled=True,
            temperature=0.5321,
            tts_volume=0.736,
            tts_length_scale=1.005,
            tts_voice_model="~/voices/" + "a" * 160 + ".onnx",
        )
        dialog = ModelSettingsDialog(original)
        self.addCleanup(dialog.deleteLater)
        self.assertLessEqual(dialog.minimumSizeHint().width(), 720)
        dialog.context_size_input.setValue(8192)
        updated = dialog.get_settings()
        self.assertEqual(updated, replace(original, context_size=8192))
        dialog.temperature_input.setValue(0.45)
        self.assertEqual(dialog.get_settings().temperature, 0.45)
        self.assertEqual(original.context_size, 4096)
        save_settings(updated)
        win = self.window()
        self.assertTrue(win.chat_screen.toPlainText().startswith("İPEK\n"))
        self.assertEqual(win.desktop.look, look)
        self.assertFalse(win.footer.bars.timer.isActive())

    def test_appearance_fits_small_window_and_escape_restores_settings(self) -> None:
        win = self.window()
        win.resize(720, 460)

        def escape(dialog):
            self.assertLessEqual(dialog.width(), win.width())
            self.assertLessEqual(dialog.height(), win.height())
            self.assertTrue(dialog.rect().contains(dialog.apply.geometry()))
            dialog.accent.setText("#000000")
            self.assertFalse(dialog.apply.isEnabled())
            dialog.accent.setText("#FFBFAA")
            self.assertTrue(dialog.apply.isEnabled())
            dialog.refresh_preview()
            self.assertEqual(win.desktop.look.accent, "#FFBFAA")
            QTest.keyClick(dialog, Qt.Key.Key_Escape)

        self.edit(win, escape)
        self.assertEqual(win.desktop.look, Appearance())
        self.assertFalse(self.path.exists())

    def test_live_preview_cancel_and_restore_defaults_without_service_restart(self) -> None:
        self.image(self.local)
        initial = Appearance(home_opacity=72, chat_opacity=27)
        save_settings(LynxSettings(appearance=initial))
        previous = self.path.read_bytes()
        win = self.window()
        win.input_box.setText("Hello 🐈")
        text = win.chat_screen.toPlainText()
        voice = win.tts_service
        scheduler = win.scheduler
        revision = win.chat_screen.document().revision()

        def change(dialog):
            dialog.home_opacity.setValue(30)
            dialog.chat_opacity.setValue(10)
            QTest.qWait(80)
            self.assertEqual(win.desktop.look.chat_opacity, 10)
            self.assertEqual(win.chat_screen.document().revision(), revision)
            dialog.size_slider.setValue(120)
            dialog.accent.setText("#88FF66")
            dialog.motion.click()
            dialog.display_font.setCurrentIndex(dialog.display_font.findData("Oxanium"))
            dialog.chat_font.setCurrentIndex(dialog.chat_font.findData("Orbitron"))
            QTest.qWait(80)
            self.assertEqual(win.desktop.look, dialog.value())
            self.assertEqual(win.desktop.look.display_font, "Oxanium")
            self.assertEqual(win.desktop.look.chat_font, "Orbitron")
            self.assertFalse(win.footer.bars.timer.isActive())
            self.assertEqual(self.path.read_bytes(), previous)
            dialog.cancel.click()

        def reset(dialog):
            dialog.defaults.click()
            self.assertEqual(win.desktop.look, Appearance())
            dialog.apply.click()

        with (
            patch("lynx_gui.start_llama_server") as start,
            patch("lynx_gui.stop_llama_server") as stop,
            patch.object(win, "configure_tts") as configure,
            patch("lynx_gui.ask_model") as ask,
        ):
            self.edit(win, change)
            self.assertEqual(self.path.read_bytes(), previous)
            self.assertEqual(win.desktop.look, initial)
            self.assertEqual(win.settings.appearance, initial)
            self.edit(win, reset)
            self.assertEqual(load_settings().appearance, Appearance())
            self.assertEqual(win.desktop.art.path, self.local)
            self.assertEqual(win.chat_screen.toPlainText(), text)
            self.assertEqual(win.input_box.text(), "Hello 🐈")
            self.assertIs(win.tts_service, voice)
            self.assertIs(win.scheduler, scheduler)
            for call in (start, stop, configure, ask):
                call.assert_not_called()

    def test_wallpaper_picker_accent_validation_and_save_error(self) -> None:
        win = self.window()
        image = self.root / "wall.png"
        self.image(image)
        bad = self.root / "bad.png"
        bad.write_bytes(b"invalid image")

        def change(dialog):
            for path in (bad, image):
                with patch(
                    "lynx_core.appearance_dialog.QFileDialog.getOpenFileName",
                    return_value=(str(path), ""),
                ):
                    dialog.browse.click()
                if path == bad:
                    self.assertIn("Cannot use", dialog.notice.text())
                    self.assertEqual(dialog.wallpaper.currentData(), "")
            self.assertEqual(win.desktop.art.path, image)
            self.assertEqual(
                dialog.preview.art.image.cacheKey(), win.desktop.art.image.cacheKey()
            )
            dialog.accent.setText("#000000")
            dialog.accept()
            self.assertFalse(dialog.apply.isEnabled())
            self.assertTrue(dialog.isVisible())
            with patch(
                "lynx_core.appearance_dialog.QColorDialog.getColor",
                return_value=QColor("#F7CC6D"),
            ):
                dialog.swatch.click()
            QTest.qWait(80)
            self.assertTrue(dialog.apply.isEnabled())
            self.assertEqual(win.desktop.look.accent, "#F7CC6D")
            with patch("lynx_core.appearance_dialog.save_appearance", side_effect=OSError):
                dialog.apply.click()
            self.assertTrue(dialog.isVisible())
            self.assertIn("Could not save", dialog.notice.text())
            dialog.size_slider.setValue(115)
            dialog.chat_opacity.setValue(32)
            dialog.apply.click()

        self.edit(win, change)
        saved = load_settings().appearance
        self.assertEqual(saved, win.desktop.look)
        self.assertEqual(saved.font_scale, 115)
        self.assertEqual(saved.chat_opacity, 32)
        self.assertEqual(saved.wallpaper, str(image))
        self.assertEqual(win.settings.appearance, saved)

    def test_missing_corrupt_blocked_and_unsupported_images_have_dark_fallback(self) -> None:
        corrupt = self.root / "not-a-picture.png"
        corrupt.write_bytes(b"invalid")
        blocked = self.root / ".ssh" / "image.png"
        blocked.parent.mkdir()
        self.image(blocked)
        svg = self.root / "test.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"/>')
        for path in (blocked, self.root / "missing.jpg", corrupt, svg, self.root):
            self.assertTrue(load_artwork(path).isNull())
            art = Artwork()
            art.select(path)
            frame = art.frame(QSize(480, 270), 1.5, Appearance(), True)
            self.assertEqual(frame.devicePixelRatio(), 1.5)
            self.assertLess(frame.toImage().pixelColor(300, 200).lightness(), 65)
        self.assertTrue(BUNDLED.is_file())
        self.assertFalse(load_artwork(BUNDLED).isNull())

    def test_turkish_glyphs_render_in_both_roles_and_fallback(self) -> None:
        sample = "İ ı Ğ ğ Ş ş Ç ç Ü ü Ö ö"
        self.assertTrue({"Orbitron", "Oxanium"}.issubset(font_families()))
        for display in (True, False):
            look = Appearance(display_font="Orbitron", chat_font="Oxanium")
            font = typeface(look, 28, display=display)
            self.assertEqual(font.variableAxisValue(QFont.Tag("wght")), 700 if display else 500)
            layout = QTextLayout(sample, font)
            layout.beginLayout()
            layout.createLine()
            layout.endLayout()
            runs = layout.glyphRuns()
            self.assertIn("Oxanium", [run.rawFont().familyName() for run in runs])
            for run in runs:
                self.assertNotIn(0, run.glyphIndexes())
            # Check each painted cell, not just metadata or codepoint coverage.
            for letter in sample.split():
                image = QImage(60, 60, QImage.Format.Format_ARGB32)
                image.fill(Qt.GlobalColor.transparent)
                blank = image.copy()
                with QPainter(image) as painter:
                    painter.setFont(font)
                    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, letter)
                self.assertNotEqual(image, blank)
        system = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family()
        with patch("lynx_core.cold_signal.font_families", return_value=(system,)):
            for display in (True, False):
                look = Appearance(display_font="Missing", chat_font="Missing")
                self.assertEqual(typeface(look, 18, display=display).family(), system)
