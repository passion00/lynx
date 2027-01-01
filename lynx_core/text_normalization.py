"""Safe Unicode normalization for user-visible Lynx text."""

from __future__ import annotations

import unicodedata


TYPOGRAPHY_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",  # LEFT SINGLE QUOTATION MARK
        "\u2019": "'",  # RIGHT SINGLE QUOTATION MARK
        "\u02bc": "'",  # MODIFIER LETTER APOSTROPHE
        "\u201c": '"',  # LEFT DOUBLE QUOTATION MARK
        "\u201d": '"',  # RIGHT DOUBLE QUOTATION MARK
        "\u00a0": " ",  # NO-BREAK SPACE
        "\u2013": "-",  # EN DASH
        "\u2014": "-",  # EM DASH
        "\u200b": None,  # ZERO WIDTH SPACE
        "\u200c": None,  # ZERO WIDTH NON-JOINER
        "\u200d": None,  # ZERO WIDTH JOINER
        "\ufeff": None,  # ZERO WIDTH NO-BREAK SPACE / BOM
        "\ufffd": None,  # REPLACEMENT CHARACTER (original data is unrecoverable)
    }
)


def normalize_display_text(text: object) -> str:
    """Repair UTF-8 mojibake and normalize compatible punctuation without ASCII loss."""

    repaired = _repair_utf8_decoded_as_latin1(str(text or ""))
    normalized = unicodedata.normalize("NFC", repaired).translate(
        TYPOGRAPHY_TRANSLATION
    )
    return "".join(
        character
        for character in normalized
        if character in "\n\r\t" or unicodedata.category(character) != "Cc"
    )


def _repair_utf8_decoded_as_latin1(text: str) -> str:
    """Repair valid UTF-8 byte sequences represented as Latin-1 code points."""

    repaired: list[str] = []
    index = 0
    while index < len(text):
        first = ord(text[index])
        sequence_length = _utf8_sequence_length(first)
        if sequence_length and index + sequence_length <= len(text):
            code_points = [ord(character) for character in text[index:index + sequence_length]]
            if all(0x80 <= value <= 0xBF for value in code_points[1:]):
                try:
                    repaired.append(bytes(code_points).decode("utf-8"))
                    index += sequence_length
                    continue
                except UnicodeDecodeError:
                    pass
        repaired.append(text[index])
        index += 1
    return "".join(repaired)


def _utf8_sequence_length(first_byte: int) -> int:
    if 0xC2 <= first_byte <= 0xDF:
        return 2
    if 0xE0 <= first_byte <= 0xEF:
        return 3
    if 0xF0 <= first_byte <= 0xF4:
        return 4
    return 0


def fold(text: str) -> str:
    folded = text.casefold().replace("ı", "i")
    if folded.isascii():
        return folded
    decomposed = unicodedata.normalize("NFKD", folded)
    return "".join(c for c in decomposed if not unicodedata.combining(c))
