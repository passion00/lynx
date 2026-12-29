"""Bounded text extraction inside the disposable document worker."""

from __future__ import annotations

import re
import stat
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from lynx_core.turn_types import FailureKind, TurnFailure

MAX_PAGES = 250
MAX_ENTRIES = 512
MAX_EXPANDED = 32 * 1024 * 1024
MAX_XML = 8 * 1024 * 1024
MAX_TEXT = 2_000_000
MAX_PASSAGES = 4000
PASSAGE_CHARS = 960
_HEADING = re.compile(
    r"^(?:#{1,6}\s+|(?:exercise|question|problem|soru|alıştırma|alistirma)\s*#?\d"
    r"|\d+\.?\s+(?:soru|alıştırma|alistirma)\b)", re.I,
)


def _fail(message: str, kind: FailureKind = FailureKind.LIMIT) -> TurnFailure:
    return TurnFailure(kind, message)


class Passages:
    def __init__(self) -> None:
        self.size = 0
        self.items: list[dict] = []
        self.warnings: list[str] = []

    def add(self, location: str, text: str) -> None:
        if not text.strip():
            return
        self.size += len(text)
        if self.size > MAX_TEXT:
            raise _fail("Document exceeds two million extracted characters.")
        start = 0
        while start < len(text):
            end = start + PASSAGE_CHARS
            if len(text) > end:
                middle = start + PASSAGE_CHARS // 2
                split = max(text.rfind("\n", middle, end), text.rfind(" ", middle, end))
                if split >= middle:
                    end = split + 1
            chunk = text[start:end]
            start = end
            if chunk.strip():
                if len(self.items) >= MAX_PASSAGES:
                    raise _fail("Document exceeds 4,000 passages.")
                self.items.append({"location": location, "text": chunk})

    def lines(self, lines: list[str], noun: str) -> None:
        start = 1
        size = 0
        for index, line in enumerate(lines, 1):
            if size and (size + len(line) > PASSAGE_CHARS or _HEADING.match(line.lstrip())):
                self._span(noun, lines, start, index - 1)
                start, size = index, 0
            size += len(line) + 1
        self._span(noun, lines, start, len(lines))

    def _span(self, noun: str, lines: list[str], start: int, end: int) -> None:
        while start <= end and not lines[start - 1].strip():
            start += 1
        while end >= start and not lines[end - 1].strip():
            end -= 1
        if start <= end:
            label = f"{noun} {start}" if start == end else f"{noun}s {start}–{end}"
            self.add(label, "\n".join(lines[start - 1:end]))


def _pdf(raw: bytes, result: Passages) -> None:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not raw.startswith(b"%PDF-"):
        raise _fail("Malformed PDF.", FailureKind.INVALID)
    try:
        reader = PdfReader(BytesIO(raw), strict=True)
        if reader.is_encrypted:
            raise _fail("Encrypted PDF. Provide a readable copy.", FailureKind.UNSUPPORTED)
        if len(reader.pages) > MAX_PAGES:
            raise _fail("PDF exceeds 250 pages.")
        for page, source in enumerate(reader.pages, 1):
            text = source.extract_text() or ""
            if text.strip():
                # Several exercises can share a page. Keep their page number
                # while giving each independently searchable passage a position.
                start = 0
                for line in re.finditer(r"[^\n]+", text):
                    if _HEADING.match(line[0].lstrip()):
                        result.add(f"p. {page}", text[start:line.start()])
                        start = line.start()
                result.add(f"p. {page}", text[start:])
            else:
                result.warnings.append(f"Page {page} has no extractable text. OCR is unavailable.")
    except PdfReadError as error:
        raise _fail("Malformed PDF.", FailureKind.INVALID) from error
    if not result.items:
        raise _fail("PDF has no extractable text. Scans require OCR.", FailureKind.UNSUPPORTED)


def _document_xml(raw: bytes) -> bytes:
    with ZipFile(BytesIO(raw)) as package:
        entries = package.infolist()
        if len(entries) > MAX_ENTRIES:
            raise _fail("DOCX exceeds 512 archive entries.")
        names: set[str] = set()
        expanded = 0
        for entry in entries:
            name = entry.filename
            parts = PurePosixPath(name)
            if (name != entry.orig_filename or name in names or ".." in parts.parts
                    or parts.is_absolute() or "\\" in name or stat.S_ISLNK(entry.external_attr >> 16)
                    or entry.compress_size > len(raw)
                    or entry.flag_bits & 1 or entry.compress_type not in (ZIP_DEFLATED, ZIP_STORED)):
                raise _fail("Invalid or encrypted DOCX entry.", FailureKind.INVALID)
            names.add(name)
            if name.casefold().endswith("vbaproject.bin"):
                raise _fail("Macro-enabled documents are unsupported.", FailureKind.UNSUPPORTED)
            expanded += entry.file_size
            if expanded > MAX_EXPANDED or entry.file_size > 200 * max(1, entry.compress_size):
                raise _fail("DOCX expansion limit exceeded.")
        if "word/document.xml" not in names:
            raise _fail("Missing DOCX document body.", FailureKind.INVALID)
        # Read just the main text part. Never follow relationships or unpack to disk.
        with package.open("word/document.xml") as part:
            data = part.read(MAX_XML + 1)
            if len(data) > MAX_XML:
                raise _fail("DOCX XML exceeds 8 MiB.")
            return data


def _docx(raw: bytes, result: Passages) -> None:
    from defusedxml.ElementTree import iterparse
    from defusedxml.common import DefusedXmlException

    data = _document_xml(raw)
    namespaces = ("http://schemas.openxmlformats.org/wordprocessingml/2006/main",
                  "http://purl.oclc.org/ooxml/wordprocessingml/main")
    prefix = ""
    depth = nodes = 0
    paragraphs: list[str] = []
    try:
        for event, element in iterparse(
            BytesIO(data), events=("start", "end"), forbid_dtd=True,
            forbid_entities=True, forbid_external=True,
        ):
            if event == "start":
                depth += 1
                nodes += 1
                if depth > 64 or nodes > 100_000 or len(element.attrib) > 128:
                    raise _fail("DOCX XML complexity limit exceeded.")
                if depth == 1:
                    if element.tag not in {f"{{{ns}}}document" for ns in namespaces}:
                        raise _fail("Invalid DOCX structure.", FailureKind.INVALID)
                    prefix = element.tag.removesuffix("document")
                continue
            if element.tag == prefix + "p":
                parts = []
                for item in element.iter():
                    if item.tag == prefix + "t":
                        parts.append(item.text or "")
                    elif item.tag in (prefix + "tab", prefix + "br", prefix + "cr"):
                        parts.append("\t" if item.tag.endswith("tab") else "\n")
                # Paragraph order includes table cells and empty paragraphs.
                paragraphs.append("".join(parts))
                element.clear()
            depth -= 1
    except DefusedXmlException as error:
        raise _fail("Unsafe XML in DOCX.", FailureKind.INVALID) from error
    result.lines(paragraphs, "paragraph")


def extract(task: str, raw: bytes) -> dict:
    result = Passages()
    if task == "pdf":
        _pdf(raw, result)
    elif task == "docx":
        _docx(raw, result)
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise _fail("Text must be UTF-8.", FailureKind.INVALID) from error
        if "\x00" in text:
            raise _fail("Binary file detected.", FailureKind.INVALID)
        if len(text) > MAX_TEXT or text.count("\n") > 200_000:
            raise _fail("Text exceeds two million characters or 200,000 line breaks.")
        result.lines(text.splitlines(), "line")
    if not result.items:
        raise _fail("No searchable text found.", FailureKind.MISSING)
    return {"passages": result.items, "warnings": result.warnings}
