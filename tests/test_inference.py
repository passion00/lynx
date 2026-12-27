from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lynx_core.database import LynxDatabase
from lynx_core.file_tool_router import likely_file_request, run_autonomous_file_tool
from lynx_core.inference import InferenceScheduler, may_contain_facts, trivial_message
from lynx_core.model_http import Cancellation, Cancelled, check_cancelled
from lynx_core.permission_manager import PermissionManager


def wait_until(condition, timeout=3):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if condition():
            return
        sleep(0.005)
    raise AssertionError("Timed out waiting for scheduler")


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = LynxDatabase(Path(self.temp.name) / "jobs.db")
        self.addCleanup(self.db.close)

    def scheduler(self, **kwargs):
        worker = InferenceScheduler(self.db.db_path, **kwargs)
        self.addCleanup(worker.shutdown)
        return worker

    def turn(self, text, *, title=False):
        chat = self.db.start_conversation()
        user = self.db.save_message(chat, "user", text)
        self.db.save_message(
            chat, "assistant", "reply", reply_to=user, extract=True, title=title
        )
        return chat, user

    def test_atomic_reply_and_correct_chat_under_load(self):
        jobs = [self.turn(f"test number {i}", title=True) for i in range(10)]
        worker = self.scheduler(
            batch_size=2,
            extract=lambda db, text, chat, user: db.save_fact(text, "general", chat, user),
            title=lambda messages: SimpleNamespace(title=messages[0]["content"]),
        )
        self.db.update_conversation_title(jobs[2][0], "Chosen", title_source="manual")
        worker.wake()
        wait_until(lambda: worker.idle)
        self.assertEqual(len(self.db.list_active_facts()), len(jobs))
        for i, (chat, user) in enumerate(jobs):
            row = self.db.list_facts(f"test number {i}")[0]
            self.assertEqual(
                (row["source_conversation_id"], row["source_message_id"]), (chat, user)
            )
            self.assertEqual(
                self.db.get_conversation(chat)["title"],
                "Chosen" if i == 2 else f"test number {i}",
            )
        with self.assertRaises(ValueError):
            self.db.save_message(jobs[0][0], "assistant", "wrong", reply_to=jobs[1][1])
        self.assertEqual(len(self.db.get_conversation_messages(jobs[0][0])), 2)

    def test_preempt_running_task_and_resume_without_overlap(self):
        self.turn("my cat is Luna")
        started = threading.Event()
        events = []

        def interruptible(*args):
            if not started.is_set():
                events.append("background")
                started.set()
                try:
                    while True:
                        check_cancelled()
                        sleep(0.002)
                finally:
                    events.append("interrupted")
            else:
                events.append("resumed")

        worker = self.scheduler(extract=interruptible)
        worker.wake()
        self.assertTrue(started.wait(1))
        with worker.foreground(Cancellation()):
            events.append("foreground")
            self.assertFalse(worker.idle)
            self.assertEqual(events, ["background", "interrupted", "foreground"])
        wait_until(lambda: worker.idle)
        self.assertEqual(events[-1], "resumed")

    def test_shutdown_preserves_unfinished_job_for_next_launch(self):
        self.turn("I enjoy drawing")
        called = Mock()
        worker = self.scheduler(extract=called)
        with worker.foreground(Cancellation()):
            worker.wake()
            worker.shutdown()
        called.assert_not_called()
        with self.assertRaises(Cancelled), worker.foreground(Cancellation()):
            pass
        replacement = self.scheduler(extract=called)
        replacement.wake()
        wait_until(lambda: replacement.idle)
        called.assert_called_once()

    def test_forget_and_manual_rename_while_model_is_running(self):
        chat, _ = self.turn("My cat's name is Luna.", title=True)
        fact_id = self.db.save_fact("The user's cat is named Luna.")
        started = threading.Event()
        release = threading.Event()

        def blocked(db, text, conversation, source):
            started.set()
            release.wait(2)
            db.save_fact(text, "family", conversation, source)

        worker = self.scheduler(
            extract=blocked, title=Mock(return_value=SimpleNamespace(title="Stale"))
        )
        worker.wake()
        self.assertTrue(started.wait(1))
        self.db.forget_fact(fact_id)
        self.db.update_conversation_title(chat, "Manual", title_source="manual")
        release.set()
        wait_until(lambda: worker.idle)
        self.assertEqual(self.db.list_active_facts(), [])
        self.assertEqual(self.db.get_conversation(chat)["title"], "Manual")

    def test_failed_batch_can_be_retried(self):
        self.turn("I am a gardener.")
        callback = Mock(side_effect=[RuntimeError("private"), []])
        worker = self.scheduler(extract=callback)
        with self.assertLogs("lynx_core.inference", "WARNING") as logs:
            worker.wake()
            wait_until(lambda: worker.idle)
        self.assertNotIn("private", str(logs.output))
        worker.wake()
        wait_until(lambda: worker.idle)
        self.assertEqual(callback.call_count, 2)


class RoutingTests(unittest.TestCase):
    def test_greetings_and_short_questions_skip_extraction(self):
        for text in ("Hello!", "Hey Lynx", "Merhaba", "Thanks", "Teşekkürler!", "😊"):
            self.assertTrue(trivial_message(text), text)
            self.assertFalse(may_contain_facts(text), text)
        self.assertFalse(may_contain_facts("What is my cat's name?"))
        for text in ("My cat is Luna.", "Kedimin adı Luna.", "I like skiing. Do you?"):
            self.assertTrue(may_contain_facts(text), text)

    def test_ordinary_chat_never_routes(self):
        with patch("lynx_core.file_tool_router.decide_file_tool") as route:
            for prompt in (
                "Hi",
                "I'm writing a story.",
                "How can I open a file in Python?",
                "What is a filesystem?",
                "What is my cat called?",
                "Tell me about your daily routine.",
                "Can you explain rainbows?",
                "Can you explain 3.14?",
                "How do I read data.txt in Python?",
            ):
                self.assertIsNone(run_autonomous_file_tool(prompt), prompt)
        route.assert_not_called()

    def test_natural_language_and_explicit_tools(self):
        for text in (
            "Look at my Documents folder",
            "Read ~/notes.txt",
            "Open my bashrc.",
            "Find files named lynx",
            "What's in my Downloads?",
            "What’s on my desktop?",
            "Search my Lynx project for Qwen",
            "Masaüstündeki dosyaları listele",
            "Save a short note into playground",
            "Explain script.py",
        ):
            self.assertTrue(likely_file_request(text), text)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manager = PermissionManager(home_dir=root)
            note = root / "note.txt"
            note.write_text("contents")
            with patch("lynx_core.file_tool_router.decide_file_tool") as route:
                result = run_autonomous_file_tool(
                    "read file: ~/note.txt", permission_manager=manager
                )
                self.assertIn("contents", result.content)
                route.assert_not_called()
                route.return_value = {
                    "use_tool": True,
                    "action": "read_file",
                    "path": "~/note.txt",
                }
                self.assertIn(
                    "contents",
                    run_autonomous_file_tool(
                        "Read my note.txt", permission_manager=manager
                    ).content,
                )
                route.return_value = {
                    "use_tool": True,
                    "action": "write_playground_file",
                    "relative_path": "made.txt",
                    "content": "bad",
                }
                self.assertIsNone(
                    run_autonomous_file_tool("Read note.txt", permission_manager=manager)
                )
                self.assertFalse((manager.playground_dir / "made.txt").exists())

    def test_attached_file_needs_no_router_and_does_not_hide_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manager = PermissionManager(home_dir=root)
            (root / "attached.txt").write_text("local content")
            with patch("lynx_core.file_tool_router.decide_file_tool") as route:
                for text in ("Read the attached file", "Ekteki dosyayı oku"):
                    self.assertIsNone(run_autonomous_file_tool(text, has_attachments=True))
                result = run_autonomous_file_tool(
                    "read file: ~/attached.txt", has_attachments=True, permission_manager=manager
                )
                self.assertIn("local content", result.content)
                route.assert_not_called()
