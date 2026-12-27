from __future__ import annotations

import json
import stat
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lynx_core.file_tool_router import execute_file_tool_plan
from lynx_core.file_tools import (
    list_directory,
    read_text_file,
    run_file_tool_from_message,
    search_file_names,
    search_text_files,
    write_playground_file,
)
from lynx_core.permission_manager import PermissionKind, PermissionManager


class PermissionManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.home = self.root / "home"
        self.playground = self.home / "lynx" / "playground"
        self.audit_path = self.home / "lynx" / "data" / "permission_audit.jsonl"
        self.blocked = self.root / "blocked"
        self.home.mkdir(parents=True)
        self.blocked.mkdir()
        self.manager = PermissionManager(
            home_dir=self.home,
            playground_dir=self.playground,
            audit_path=self.audit_path,
            blocked_roots=(self.blocked,),
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def audit_records(self) -> list[dict]:
        return [
            json.loads(line)
            for line in self.audit_path.read_text(encoding="utf-8").splitlines()
        ]

    def test_ordinary_read_list_and_search_behavior_is_preserved(self) -> None:
        documents = self.home / "Documents"
        documents.mkdir()
        note = documents / "note.txt"
        note.write_text("local lynx content", encoding="utf-8")

        self.assertIn("local lynx content", read_text_file(str(note), permission_manager=self.manager))
        self.assertIn("note.txt", list_directory(str(documents), permission_manager=self.manager))
        self.assertIn("note.txt", search_file_names(str(self.home), "note", permission_manager=self.manager))
        self.assertIn("note.txt:1", search_text_files(str(self.home), "lynx", permission_manager=self.manager))

        decisions = [record for record in self.audit_records() if record["event"] == "decision"]
        self.assertEqual(
            [record["operation"] for record in decisions],
            ["read_file", "list_directory", "search_file_names", "search_text_files"],
        )
        self.assertTrue(all(record["permission"] == "read" for record in decisions))
        self.assertTrue(all(record["allowed"] for record in decisions))

    def test_blocked_and_sensitive_paths_are_denied(self) -> None:
        blocked_file = self.blocked / "status"
        blocked_file.write_text("blocked", encoding="utf-8")
        ssh_directory = self.home / ".ssh"
        ssh_directory.mkdir()
        private_key = ssh_directory / "id_test"
        private_key.write_text("private", encoding="utf-8")
        netrc = self.home / ".netrc"
        netrc.write_text("credential", encoding="utf-8")

        for path in (blocked_file, private_key, netrc):
            result = read_text_file(str(path), permission_manager=self.manager)
            self.assertTrue(result.startswith("Refused:"), result)

        result = list_directory(str(ssh_directory), permission_manager=self.manager)
        self.assertTrue(result.startswith("Refused:"), result)
        self.assertTrue(all(not record["allowed"] for record in self.audit_records()))

    def test_all_configured_sensitive_locations_are_denied(self) -> None:
        sensitive_targets = [
            self.home / ".ssh" / "id_test",
            self.home / ".gnupg" / "private-keys-v1.d" / "key",
            self.home / ".aws" / "credentials",
            self.home / ".config" / "gcloud" / "credentials.db",
            self.home / ".kube" / "config",
            self.home / ".netrc",
            self.home / ".pypirc",
        ]

        for target in sensitive_targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("credential", encoding="utf-8")
            result = read_text_file(str(target), permission_manager=self.manager)
            self.assertTrue(result.startswith("Refused:"), result)

    def test_recursive_search_prunes_sensitive_content_and_names(self) -> None:
        visible = self.home / "visible.txt"
        visible.write_text("needle", encoding="utf-8")
        ssh_directory = self.home / ".ssh"
        ssh_directory.mkdir()
        (ssh_directory / "needle-secret.txt").write_text("needle", encoding="utf-8")
        (self.home / ".netrc").write_text("needle", encoding="utf-8")

        name_result = search_file_names(str(self.home), "needle", permission_manager=self.manager)
        text_result = search_text_files(str(self.home), "needle", permission_manager=self.manager)

        self.assertIn("visible.txt", text_result)
        self.assertNotIn("needle-secret.txt", name_result)
        self.assertNotIn("needle-secret.txt", text_result)
        self.assertNotIn(".netrc", text_result)

    def test_playground_write_is_create_only_and_audited(self) -> None:
        first_result = write_playground_file(
            "notes/result.txt",
            "hello",
            permission_manager=self.manager,
        )
        second_result = write_playground_file(
            "notes/result.txt",
            "replacement",
            permission_manager=self.manager,
        )

        self.assertIn("Playground file created", first_result)
        self.assertIn("Refused to overwrite", second_result)
        self.assertEqual((self.playground / "notes/result.txt").read_text(), "hello")
        decisions = [record for record in self.audit_records() if record["event"] == "decision"]
        self.assertTrue(all(record["permission"] == "playground_write" for record in decisions))
        mode = stat.S_IMODE(self.audit_path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_playground_escape_absolute_path_and_symlink_are_rejected(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        self.playground.mkdir(parents=True)
        (self.playground / "escape").symlink_to(outside, target_is_directory=True)

        attempts = ("../outside.txt", str(outside / "absolute.txt"), "escape/symlink.txt")
        for target in attempts:
            result = write_playground_file(target, "no", permission_manager=self.manager)
            self.assertTrue(result.startswith("Refused:"), result)

        self.assertFalse((self.home / "lynx" / "outside.txt").exists())
        self.assertFalse((outside / "absolute.txt").exists())
        self.assertFalse((outside / "symlink.txt").exists())

    def test_arbitrary_filesystem_write_is_denied_and_audited(self) -> None:
        target = self.home / "arbitrary.txt"
        decision = self.manager.check(
            PermissionKind.FILESYSTEM_WRITE,
            target,
            "test_arbitrary_write",
        )

        self.assertFalse(decision.allowed)
        self.assertFalse(target.exists())
        record = self.audit_records()[0]
        self.assertEqual(record["permission"], "filesystem_write")
        self.assertFalse(record["allowed"])

    def test_explicit_and_autonomous_plans_use_injected_manager(self) -> None:
        note = self.home / "note.txt"
        note.write_text("safe", encoding="utf-8")

        explicit = run_file_tool_from_message(
            f"read file: {note}",
            permission_manager=self.manager,
        )
        autonomous = execute_file_tool_plan(
            {"use_tool": True, "action": "read_file", "path": str(note)},
            permission_manager=self.manager,
        )

        self.assertIsNotNone(explicit)
        self.assertIsNotNone(autonomous)
        self.assertIn("safe", explicit.content)
        self.assertIn("safe", autonomous.content)
        decisions = [record for record in self.audit_records() if record["event"] == "decision"]
        self.assertEqual(len(decisions), 2)

    def test_audit_records_exclude_file_content_and_search_query(self) -> None:
        secret_text = "content-that-must-not-be-audited"
        query = "query-that-must-not-be-audited"
        note = self.home / "note.txt"
        note.write_text(secret_text, encoding="utf-8")

        read_text_file(str(note), permission_manager=self.manager)
        search_text_files(str(self.home), query, permission_manager=self.manager)

        audit_text = self.audit_path.read_text(encoding="utf-8")
        self.assertNotIn(secret_text, audit_text)
        self.assertNotIn(query, audit_text)
        for line in audit_text.splitlines():
            json.loads(line)

    def test_audit_failure_allows_reads_but_denies_writes(self) -> None:
        note = self.home / "note.txt"
        note.write_text("readable", encoding="utf-8")

        with patch.object(self.manager, "_write_event", side_effect=OSError("audit unavailable")):
            with self.assertLogs("lynx_core.permission_manager", level="WARNING"):
                read_result = read_text_file(str(note), permission_manager=self.manager)
                write_result = write_playground_file(
                    "denied.txt",
                    "no",
                    permission_manager=self.manager,
                )

        self.assertIn("readable", read_result)
        self.assertIn("audit unavailable", write_result)
        self.assertFalse((self.playground / "denied.txt").exists())

    def test_playground_root_cannot_be_redirected_before_initialization(self) -> None:
        other = self.home / "other"
        other.mkdir()
        self.playground.parent.mkdir(parents=True, exist_ok=True)
        self.playground.symlink_to(other, target_is_directory=True)
        manager = PermissionManager(home_dir=self.home, playground_dir=self.playground)
        write_playground_file("test.txt", "hello", permission_manager=manager)
        self.assertFalse((other / "test.txt").exists())

    def test_write_refuses_replaced_directory_after_permission_decision(self) -> None:
        other = self.home / "other"
        other.mkdir()
        self.playground.mkdir(parents=True)
        original = self.manager.check

        def replace_after_check(*args):
            decision = original(*args)
            self.assertTrue(decision.allowed)
            (self.playground / "notes").symlink_to(other, target_is_directory=True)
            return decision

        with patch.object(self.manager, "check", side_effect=replace_after_check):
            write_playground_file("notes/new.txt", "hello", permission_manager=self.manager)
        self.assertFalse((other / "new.txt").exists())


if __name__ == "__main__":
    unittest.main()
