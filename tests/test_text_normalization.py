from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from lynx_core.database import LynxDatabase
from lynx_core.text_normalization import normalize_display_text


class DisplayTextNormalizationTests(unittest.TestCase):
    def test_ascii_and_contractions_are_unchanged(self) -> None:
        text = "don't, can't, and it's"
        self.assertEqual(normalize_display_text(text), text)

    def test_smart_apostrophes_and_quotes_become_compatible_ascii(self) -> None:
        self.assertEqual(normalize_display_text("Orion’s Lynx"), "Orion's Lynx")
        self.assertEqual(normalize_display_text("‘quoted text’"), "'quoted text'")
        self.assertEqual(normalize_display_text("“quoted text”"), '"quoted text"')
        self.assertEqual(normalize_display_text("Lynxʼs"), "Lynx's")

    def test_spaces_dashes_and_zero_width_formatting_are_normalized(self) -> None:
        self.assertEqual(normalize_display_text("long—dash"), "long-dash")
        self.assertEqual(normalize_display_text("no–break"), "no-break")
        self.assertEqual(normalize_display_text("no\u00a0break"), "no break")
        self.assertEqual(
            normalize_display_text("zero\u200b\u200c\u200d\ufeffwidth"),
            "zerowidth",
        )

    def test_turkish_characters_remain_unchanged(self) -> None:
        text = "Çağrı, şeker, öğüt, İstanbul'da yağmur yağıyor."
        self.assertEqual(normalize_display_text(text), text)

    def test_exact_mojibake_from_latest_assistant_message_is_repaired(self) -> None:
        malformed = "Lynxâ\x80\x99s response ð\x9f\x98\x8a"
        self.assertEqual(normalize_display_text(malformed), "Lynx's response 😊")

    def test_normalization_never_makes_ordinary_content_disappear(self) -> None:
        self.assertEqual(normalize_display_text("Ordinary assistant answer"), "Ordinary assistant answer")

    def test_utf8_survives_sqlite_round_trip(self) -> None:
        text = "Çağrı, şeker, öğüt, İstanbul"
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = LynxDatabase(Path(temporary_directory) / "unicode.db")
            try:
                conversation_id = database.start_conversation()
                database.save_message(conversation_id, "assistant", text)
                restored = database.get_conversation_messages(conversation_id)[0][
                    "content"
                ]
            finally:
                database.close()
        self.assertEqual(restored, text)


if __name__ == "__main__":
    unittest.main()
