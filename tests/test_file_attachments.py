from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from lynx_core.file_tools import (
    MAX_ATTACHMENT_CHARS_PER_FILE,
    MAX_ATTACHMENT_CHARS_TOTAL,
    load_attachment_context,
)
from lynx_core.permission_manager import PermissionManager
from lynx_gui import build_messages_for_model


class FileAttachmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.audit_path = self.root / "permission_audit.jsonl"
        self.manager = PermissionManager(
            home_dir=self.home,
            playground_dir=self.root / "playground",
            audit_path=self.audit_path,
            blocked_roots=(self.root / "blocked",),
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def load(self, paths: list[str], **overrides):
        return load_attachment_context(
            paths,
            permission_manager=self.manager,
            **overrides,
        )

    def test_text_files_are_delimited_and_audited(self) -> None:
        first = self.home / "first.py"
        second = self.home / "second.txt"
        first.write_text("print('first')", encoding="utf-8")
        second.write_text("second", encoding="utf-8")

        result = self.load([str(first), str(second)])

        self.assertEqual(result.attached_count, 2)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.context.count("--- BEGIN ATTACHED FILE ---"), 2)
        self.assertIn(f"Path: {first.resolve()}", result.context)
        self.assertIn("print('first')", result.context)

        records = [
            json.loads(line)
            for line in self.audit_path.read_text(encoding="utf-8").splitlines()
        ]
        decisions = [record for record in records if record["event"] == "decision"]
        self.assertEqual(len(decisions), 2)
        self.assertTrue(
            all(record["operation"] == "read_attachment" for record in decisions)
        )

    def test_binary_and_unreadable_files_are_skipped_while_text_continues(self) -> None:
        binary = self.home / "image.bin"
        missing = self.home / "missing.txt"
        text = self.home / "usable.txt"
        binary.write_bytes(b"\x00\x01binary")
        text.write_text("usable", encoding="utf-8")

        result = self.load([str(binary), str(missing), str(text)])

        self.assertEqual(result.attached_count, 1)
        self.assertEqual(len(result.errors), 2)
        self.assertIn("likely-binary", result.errors[0])
        self.assertIn("does not exist", result.errors[1])
        self.assertIn("usable", result.context)

    def test_byte_limit_rejects_without_truncating(self) -> None:
        byte_heavy = self.home / "bytes.txt"
        byte_heavy.write_text("x" * 20, encoding="utf-8")

        byte_result = self.load([str(byte_heavy)], max_file_bytes=10)

        self.assertEqual(byte_result.context, "")
        self.assertIn("larger than", byte_result.errors[0])

    def test_12001_character_file_is_accepted(self) -> None:
        attachment = self.home / "12001.txt"
        content = "a" * 12_001
        attachment.write_text(content, encoding="utf-8")

        result = self.load([str(attachment)])

        self.assertEqual(result.attached_count, 1)
        self.assertEqual(result.errors, [])
        self.assertIn(content, result.context)

    def test_20820_character_file_is_accepted(self) -> None:
        attachment = self.home / "profile.txt"
        content = "p" * 20_820
        attachment.write_text(content, encoding="utf-8")

        result = self.load([str(attachment)])

        self.assertEqual(result.attached_count, 1)
        self.assertEqual(result.errors, [])
        self.assertIn(content, result.context)

    def test_22000_character_file_is_accepted(self) -> None:
        attachment = self.home / "maximum.txt"
        content = "m" * MAX_ATTACHMENT_CHARS_PER_FILE
        attachment.write_text(content, encoding="utf-8")

        result = self.load([str(attachment)])

        self.assertEqual(result.attached_count, 1)
        self.assertEqual(result.errors, [])
        self.assertIn(content, result.context)

    def test_22001_character_file_is_rejected_without_truncation(self) -> None:
        attachment = self.home / "too-large.txt"
        content = "x" * (MAX_ATTACHMENT_CHARS_PER_FILE + 1)
        attachment.write_text(content, encoding="utf-8")

        result = self.load([str(attachment)])

        self.assertEqual(result.attached_count, 0)
        self.assertEqual(result.context, "")
        self.assertEqual(len(result.errors), 1)
        self.assertIn("too-large.txt", result.errors[0])
        self.assertIn("22,001", result.errors[0])
        self.assertIn("22,000", result.errors[0])
        self.assertNotIn(content[:MAX_ATTACHMENT_CHARS_PER_FILE], result.context)

    def test_multiple_files_under_total_limit_are_accepted(self) -> None:
        first = self.home / "first.txt"
        second = self.home / "second.txt"
        first_content = "a" * 8_000
        second_content = "b" * 9_000
        first.write_text(first_content, encoding="utf-8")
        second.write_text(second_content, encoding="utf-8")

        result = self.load([str(first), str(second)])

        self.assertEqual(result.attached_count, 2)
        self.assertEqual(result.errors, [])
        self.assertIn(first_content, result.context)
        self.assertIn(second_content, result.context)

    def test_multiple_files_over_total_limit_reject_the_set(self) -> None:
        first = self.home / "first.txt"
        second = self.home / "second.txt"
        first.write_text("a" * 14_000, encoding="utf-8")
        second.write_text("b" * 10_000, encoding="utf-8")

        result = self.load([str(first), str(second)])

        self.assertEqual(result.attached_count, 0)
        self.assertEqual(result.context, "")
        self.assertEqual(len(result.errors), 1)
        self.assertIn("24,000", result.errors[0])
        self.assertIn(f"{MAX_ATTACHMENT_CHARS_TOTAL:,}", result.errors[0])

    def test_invalid_utf8_is_replaced_with_a_warning(self) -> None:
        invalid = self.home / "invalid.txt"
        invalid.write_bytes(b"valid\xfftext")

        result = self.load([str(invalid)])

        self.assertEqual(result.attached_count, 1)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("valid�text", result.context)

    def test_attachment_context_is_temporary_system_context(self) -> None:
        active_messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "Explain this file"},
        ]
        attachment_context = (
            "--- BEGIN ATTACHED FILE ---\nPath: /tmp/example.py\n\npass\n"
            "--- END ATTACHED FILE ---"
        )

        messages = build_messages_for_model(
            active_messages,
            recalled_context="",
            attachment_context=attachment_context,
        )

        self.assertEqual(active_messages[-1]["content"], "Explain this file")
        self.assertEqual(messages[-1], active_messages[-1])
        self.assertEqual(messages[1]["role"], "system")
        self.assertIn(attachment_context, messages[1]["content"])


if __name__ == "__main__":
    unittest.main()
