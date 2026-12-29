from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from lynx_core.document_store import DocumentStore
from lynx_core.isolated import MAX_BYTES, run_isolated
from lynx_core.model_http import Cancellation, Cancelled
from lynx_core.permission_manager import PermissionManager
from lynx_core.reasoning import decide_mode
from lynx_core.turn_types import FailureKind, Tool, ToolResult, TurnFailure, TurnReport


def pdf(*pages: str, encrypted: bool = False) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    for text in pages:
        page = writer.add_blank_page(width=300, height=200)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        if text:
            stream = DecodedStreamObject()
            lines = " 0 -16 Td ".join(f"({part}) Tj" for part in text.split("\n"))
            stream.set_data(f"BT /F1 12 Tf 10 80 Td {lines} ET".encode("ascii"))
            page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("synthetic")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def docx(text: str = "Giriş", cell: str = "Kedi", *, xml: str = "", extra=None) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as package:
        package.writestr(
            "word/document.xml", xml or (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f"<w:body><w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"
                "<w:tbl><w:tr><w:tc><w:p><w:r>"
                f"<w:t>{escape(cell)}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
                "</w:body></w:document>"
            )
        )
        for name, data in (extra or {}).items():
            package.writestr(name, data)
    return buffer.getvalue()


class ExtractionTests(unittest.TestCase):
    def test_utf8_and_markdown_line_spans(self) -> None:
        for kind in ("txt", "md"):
            data = "\ufeffHeader\n\nExercise 3\nİstanbul\n\nExercise 4\nBursa".encode()
            passages = run_isolated(kind, data, Cancellation())["passages"]
            self.assertEqual(passages[1], {"text": "Exercise 3\nİstanbul", "location": "lines 3–4"})
            self.assertEqual(passages[2]["location"], "lines 6–7")

    def test_pdf_real_page_number_and_empty_page_warning(self) -> None:
        parsed = run_isolated("pdf", pdf("", "Bright lens"), Cancellation())
        self.assertEqual(parsed["passages"][0]["location"], "p. 2")
        self.assertIn("Bright lens", parsed["passages"][0]["text"])
        self.assertIn("Page 1", parsed["warnings"][0])

    def test_pdf_scanned_encrypted_and_page_limit(self) -> None:
        for data, reason in (
            (pdf(""), "OCR"), (pdf("Synthetic", encrypted=True), "Encrypted"),
            (pdf(*([""] * 251)), "250 pages"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(TurnFailure, reason):
                run_isolated("pdf", data, Cancellation())

    def test_pdf_exercises_share_page_without_sharing_an_equation(self) -> None:
        data = pdf("", "Exercise 2: x = 2\nExercise 3: x = 3")
        result = run_isolated("pdf", data, Cancellation())
        self.assertEqual([r["location"] for r in result["passages"]], ["p. 2", "p. 2"])
        self.assertEqual(result["passages"][1]["text"].strip(), "Exercise 3: x = 3")

    def test_docx_includes_table_paragraphs_and_ignores_relationships(self) -> None:
        payload = docx(extra={"word/_rels/document.xml.rels": "External synthetic reference"})
        passage = run_isolated("docx", payload, Cancellation())["passages"][0]
        self.assertEqual(passage["location"], "paragraphs 1–2")
        self.assertEqual(passage["text"], "Giriş\nKedi")

    def test_docx_rejects_dtd_macros_traversal_compression_and_excess_entries(self) -> None:
        for data in (
            docx(xml='<!DOCTYPE t [<!ENTITY e "abc">]><t>&e;</t>'),
            docx(extra={"word/vbaProject.bin": "macro"}),
            docx(extra={"../outside": "no"}),
            docx(extra={"unused": "x" * 500_000}),
            docx(extra={str(n): "" for n in range(513)}),
            docx(xml='<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                 + "<t>" * 70 + "</t>" * 70 + "</w:document>"),
        ):
            with self.assertRaises(TurnFailure):
                run_isolated("docx", data, Cancellation())

    def test_malformed_and_oversized_files(self) -> None:
        for kind, data in (("pdf", b"oops"), ("docx", b"abc"), ("txt", b"a\x00b"),
                           ("md", b"\xff"), ("txt", b" "), ("txt", b"x" * (MAX_BYTES + 1))):
            with self.assertRaises(TurnFailure):
                run_isolated(kind, data, Cancellation())


class CollectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.home / "profile"
        self.root = self.home / "notes"
        self.root.mkdir()
        self.path = self.profile / "index.sqlite3"
        self.manager = PermissionManager(home_dir=self.home, audit_path=self.profile / "audit.jsonl")
        self.cancel = Cancellation()
        self.store = self.enterContext(closing(self.open()))
        self.collection = self.store.add("İş", self.root)
        self.file = self.root / "Lab.md"
        self.file.write_text("# Test\nExercise 3\nLine about Ankara", encoding="utf-8")

    def open(self, **kwargs) -> DocumentStore:
        return DocumentStore(self.path, manager=self.manager, **kwargs)

    def hits(self, query="exercise 3", store=None):
        return (store or self.store).search(self.collection, query, "turn", self.cancel)

    def test_fts_and_fallback_use_bilingual_terms_and_original_text(self) -> None:
        self.file.write_text("Soru 3\nİstanbul ve İzmir", encoding="utf-8")
        self.store.refresh(self.collection)
        hits = self.hits()
        self.assertEqual(len(hits), 1)
        self.assertIn("İstanbul", hits[0].text)
        self.assertEqual(hits[0].citation.label, "Lab.md · lines 1–2")
        with closing(self.open(use_fts=False)) as store:
            self.assertFalse(store.fts_enabled)
            self.assertEqual(self.hits("istanbul", store)[0].text, hits[0].text)
            self.assertEqual(self.hits(store=store)[0].score, hits[0].score)

    def test_duplicate_blocks_share_one_slot_per_file_but_preserve_other_worksheets(self) -> None:
        self.file.write_text("Exercise 3\nSame question\n" * 4)
        (self.root / "Other.md").write_text("Exercise 3\nSame question\n")
        self.store.refresh(self.collection)
        for fts in (False, True):
            with closing(self.open(use_fts=fts)) as store:
                labels = [hit.citation.label for hit in self.hits(store=store)]
                self.assertEqual(labels, ["Lab.md · lines 1–2", "Other.md · lines 1–2"])

    def test_first_fts_build_includes_previously_scanned_rows(self) -> None:
        with closing(DocumentStore(self.profile / "fallback.db", manager=self.manager,
                                   use_fts=False)) as store:
            collection = store.add("Worksheet", self.file)
            store.refresh(collection)
            self.assertEqual(len(store.search(collection, "Ankara", "t", self.cancel)), 1)
        with closing(DocumentStore(self.profile / "fallback.db", manager=self.manager)) as store:
            self.assertEqual(len(store.search(collection, "Ankara", "t", self.cancel)), 1)

    def test_filename_scope_is_exact_in_fts_and_fallback(self) -> None:
        (self.root / "A.md").write_text("Exercise 3\nAnkara coast")
        (self.root / "Beta.md").write_text("Exercise 3\nAnkara capital")
        self.store.refresh(self.collection)
        for enabled in (False, True):
            with closing(self.open(use_fts=enabled)) as other:
                self.assertEqual(self.hits("Find Exercise 3 in missing.md", other), [])
                self.assertEqual(len(self.hits("Find Exercise 3 in Beta.md", other)), 1)
                self.assertEqual(self.hits("A.md", other)[0].text, "Exercise 3\nAnkara coast")

    def test_longer_selected_basename_does_not_match_its_suffix(self) -> None:
        (self.root / "Winter Lab.md").write_text("Exercise 3\nSeasonal question")
        self.store.refresh(self.collection)
        for fts in (False, True):
            with closing(self.open(use_fts=fts)) as store:
                matches = self.hits("Find exercise 3 in Winter Lab.md", store)
                self.assertEqual([hit.citation.filename for hit in matches], ["Winter Lab.md"])
                both = self.hits("Find exercise 3 in Winter Lab.md and Lab.md", store)
                self.assertEqual([hit.citation.filename for hit in both], ["Winter Lab.md", "Lab.md"])

    def test_cache_does_not_write_a_linked_database_or_a_pipe(self) -> None:
        path = self.profile / "alias.db"
        path.hardlink_to(self.file)
        with self.assertRaises(TurnFailure):
            DocumentStore(path, manager=self.manager)
        self.assertEqual(self.file.read_text(), "# Test\nExercise 3\nLine about Ankara")
        path = self.profile / "pipe.db"
        os.mkfifo(path)
        with self.assertRaises(TurnFailure):
            DocumentStore(path, manager=self.manager)
        path = self.profile / "linked"
        path.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(TurnFailure):
            DocumentStore(path / "cache", manager=self.manager)
        self.assertFalse((self.root / "cache").exists())

    def test_root_contains_no_entire_home_traversal_or_private_data(self) -> None:
        secret = self.profile / "example.md"
        secret.write_text("synthetic")
        for path in (self.home, self.home.parent, self.profile, secret, self.root / ".." / "file.txt",
                     Path("relative.txt"), Path("/")):
            with self.subTest(name=path.name), self.assertRaises(TurnFailure):
                self.store.add("Rejected", path)
        root = self.store.access.select(self.root)
        for path in ("../other", str(secret), "one/../../other"):
            with self.assertRaises(TurnFailure):
                self.store.access.read(root, path, self.cancel)
        single = self.store.access.select(self.file)
        with self.assertRaises(TurnFailure):
            self.store.access.read(single, "not-selected.txt", self.cancel)

    def test_home_below_hidden_parent_keeps_all_in_home_checks(self) -> None:
        home = self.home / ".local" / "state" / "home"
        notes = home / "Notes"
        notes.mkdir(parents=True)
        (notes / "Exercise.md").write_text("Exercise 3\nVolume")
        manager = PermissionManager(home_dir=home, audit_path=home / "profile" / "audit.jsonl")
        with closing(DocumentStore(home / "profile" / "index.db", manager=manager)) as store:
            collection = store.add("Notes", notes)
            self.assertEqual(store.refresh(collection).indexed, 1)
            hit, = store.search(collection, "Volume", "t", self.cancel)
            self.assertIn("Volume", store.read(hit.citation, "t", self.cancel))
            for directory in (home / ".hidden", home / ".git", home / "credentials",
                              home / "venv", home.parent / "outside"):
                directory.mkdir()
                file = directory / "Notes.txt"
                file.write_text("Unselected")
                with self.subTest(name=directory.name), self.assertRaises(TurnFailure):
                    store.add("Other", file)

    def test_symlinks_hardlinks_fifo_and_hidden_environments_are_pruned(self) -> None:
        other = self.home / "elsewhere"
        other.mkdir()
        away = other / "another.txt"
        away.write_text("Marker")
        (self.root / "link.txt").symlink_to(away)
        (self.root / "linked").symlink_to(other, target_is_directory=True)
        (self.root / "hard.txt").hardlink_to(away)
        os.mkfifo(self.root / "pipe.txt")
        for name in (".git", "venv", ".env", "python-environment"):
            directory = self.root / name
            directory.mkdir()
            (directory / "fake.md").write_text("Marker")
            if name == "python-environment":
                (directory / "pyvenv.cfg").write_text("synthetic")
        for file in ("passwords.txt", "access-token.md", ".hidden.txt", "data.csv", "id_rsa.txt"):
            (self.root / file).write_text("Marker")
        report = self.store.refresh(self.collection)
        self.assertEqual(report.indexed, 1)
        self.assertEqual(len(report.issues), 13)
        self.assertEqual(self.hits("Marker"), [])
        for path in (self.root / "linked", self.root / "linked" / away.name):
            with self.assertRaises(TurnFailure):
                self.store.add("link", path)

    def test_change_during_descriptor_open_is_rejected(self) -> None:
        root = self.store.access.select(self.root)
        original = os.open
        outside = self.home / "foreign.txt"
        outside.write_text("unexpected")

        def switch(path, *args, **kwargs):
            if path == self.file.name:
                self.file.unlink()
                self.file.symlink_to(outside)
            return original(path, *args, **kwargs)

        with patch("lynx_core.document_access.os.open", side_effect=switch):
            with self.assertRaises(TurnFailure):
                self.store.access.read(root, self.file.name, self.cancel)

    def test_permissions_are_rechecked_on_search_and_citation_open(self) -> None:
        self.store.refresh(self.collection)
        citation = self.hits()[0].citation
        self.manager.blocked_roots = (self.root,)
        self.assertEqual(self.hits(), [])
        with self.assertRaises(TurnFailure):
            self.store.read(citation, "turn", self.cancel)
        audit = self.manager.audit_path.read_text()
        self.assertNotIn(self.file.name, audit)
        self.assertNotIn("Ankara", audit)
        events = [json.loads(line) for line in audit.splitlines()]
        self.assertIn("document_open", {row["operation"] for row in events})
        self.assertEqual(len(events) % 2, 0)
        self.assertFalse(events[-1]["allowed"])

    def test_modified_deleted_and_replaced_root_immediately_ineligible(self) -> None:
        self.store.refresh(self.collection)
        old = self.hits()[0]
        self.file.write_text("Exercise 3\nUpdated")
        self.assertFalse(self.hits())
        with self.assertRaises(TurnFailure):
            self.store.read(old.citation, "turn", self.cancel)
        self.store.refresh(self.collection)
        self.assertIn("Updated", self.hits()[0].text)
        self.file.unlink()
        self.assertFalse(self.hits())
        self.store.refresh(self.collection)
        self.assertEqual(self.store.collections()[0].count, 0)
        self.root.rename(self.home / "moved")
        self.root.mkdir()
        self.file.write_text("Exercise 3\nUnexpected replacement")
        self.assertEqual(self.store.refresh(self.collection).indexed, 0)
        self.assertFalse(self.hits())

    def test_incremental_refresh_and_collection_separation_across_restart(self) -> None:
        other = self.home / "other.txt"
        other.write_text("Exercise 3\nOther answer")
        unique = self.store.add("Other", other)
        self.store.refresh(unique)
        self.store.refresh(self.collection)
        with patch("lynx_core.document_store.run_isolated") as parser:
            self.assertEqual(self.store.refresh(self.collection).unchanged, 1)
            parser.assert_not_called()
        self.store.rename(self.collection, "Matematik")
        with closing(self.open()) as store:
            self.assertEqual(store.collections()[0].name, "Matematik")
            self.assertIn("Ankara", self.hits(store=store)[0].text)
            self.assertIn("Other", store.search(unique, "Exercise 3", "turn", self.cancel)[0].text)
            store.enable(self.collection, False)
            with self.assertRaises(TurnFailure):
                self.hits()
            store.enable(self.collection, True)
            self.assertEqual(len(self.hits()), 1)
            store.clear(self.collection)
            self.assertFalse(self.hits())
            self.assertEqual(len(store.search(unique, "Exercise 3", "turn", self.cancel)), 1)
            store.remove(unique)
            self.assertEqual(store.connection.execute("SELECT count(*) FROM passages").fetchone()[0], 0)

    def test_citation_is_bound_to_a_result_and_turn(self) -> None:
        self.store.refresh(self.collection)
        hit = self.hits()[0]
        citation = hit.citation
        result = ToolResult("turn", "result", Tool.READ, "Read", citations=(citation,))
        report = TurnReport("turn", decide_mode("", "auto"), (result,))
        self.assertEqual(self.store.open_citation(report, citation.handle, self.cancel), hit.text)
        with self.assertRaises(TurnFailure):
            self.store.open_citation(report, "made-up", self.cancel)
        with self.assertRaises(TurnFailure):
            self.store.open_citation(replace(report, turn_id="new"), citation.handle, self.cancel)
        with self.assertRaises(TurnFailure):
            self.store.read(replace(citation, label="Lab.md · p. 91"), "turn", self.cancel)
        with self.assertRaises(TurnFailure):
            self.store.read(replace(citation, revision="fake"), "turn", self.cancel)

    def test_temporary_passage_search_has_no_disk_index(self) -> None:
        with closing(self.open(temporary=True)) as store:
            item = store.add("temporary", self.file)
            store.refresh(item)
            citation = store.search(item, "Ankara", "turn", self.cancel)[0].citation
        self.assertEqual(self.store.collections()[0].count, 0)
        result = ToolResult("turn", "result", Tool.READ, "read", citations=(citation,))
        report = TurnReport("turn", decide_mode("", "auto"), (result,))
        self.assertIn("Ankara", self.store.open_citation(report, citation.handle, self.cancel))
        self.file.write_text("Changed")
        with self.assertRaises(TurnFailure):
            self.store.open_citation(report, citation.handle, self.cancel)

    def test_remove_during_parse_prevents_late_repopulation(self) -> None:
        started = threading.Event()
        released = threading.Event()
        failures = []

        def wait(*args, **kwargs):
            started.set()
            released.wait(3)
            return {"passages": [{"text": "Late answer", "location": "line 1"}], "warnings": []}

        def refresh():
            with closing(self.open()) as store:
                try:
                    store.refresh(self.collection)
                except TurnFailure as error:
                    failures.append(error.kind)

        with patch("lynx_core.document_store.run_isolated", side_effect=wait):
            worker = threading.Thread(target=refresh)
            worker.start()
            try:
                self.assertTrue(started.wait(2))
                self.store.remove(self.collection)
            finally:
                released.set()
                worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [FailureKind.STALE])
        self.assertEqual(self.store.collections(), [])
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM passages").fetchone()[0], 0)

    def test_cancel_and_competing_refresh_guard_each_write(self) -> None:
        with closing(self.open()) as other:
            def invalidate(*args, **kwargs):
                other.clear(self.collection)
                return {"passages": [], "warnings": []}

            with patch("lynx_core.document_store.run_isolated", side_effect=invalidate):
                with self.assertRaises(TurnFailure):
                    self.store.refresh(self.collection)
        self.cancel.cancel()
        with self.assertRaises(Cancelled):
            self.store.refresh(self.collection, self.cancel)
        self.assertEqual(self.store.collections()[0].count, 0)

    def test_file_count_size_and_parse_skips_are_visible(self) -> None:
        (self.root / "Bad.pdf").write_bytes(b"bad")
        with (self.root / "Heavy.md").open("wb") as heavy:
            heavy.truncate(MAX_BYTES + 1)
        (self.root / "Unselected.txt").write_text("test")
        with patch("lynx_core.document_access.MAX_FILES", 2):
            report = self.store.refresh(self.collection)
        issues = " ".join(report.issues)
        self.assertIn("Malformed", issues)
        self.assertIn("10 MiB", issues)
        self.assertIn("limit of 2", issues)
        self.assertEqual(report.issues, self.store.collections()[0].issues)
