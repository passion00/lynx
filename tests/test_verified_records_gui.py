"""Check the protected desktop's actual saved reply and Actions panel."""

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from tests import test_profile_gui as desktop
from lynx_core.source_dialog import DetailsDialog, SourceAction, SourceJob
from lynx_core.turn import TurnServices
from lynx_core.turn_types import Tool, Verification


class VerifiedRecordActions(unittest.TestCase):
    # Borrow only the fixture. Keep its Qt cleanup and callback assertions on
    # the running case without inheriting its entire suite.
    setUp = desktop.ProfileDesktop.setUp
    release = desktop.ProfileDesktop.release
    wait = desktop.ProfileDesktop.wait
    settled = desktop.ProfileDesktop.settled
    one_window = desktop.ProfileDesktop.one_window
    create = desktop.ProfileDesktop.create
    enter = desktop.ProfileDesktop.enter
    lock = desktop.ProfileDesktop.lock

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = desktop.QApplication.instance() or desktop.QApplication([])

    def open_shell(self) -> None:
        # The application is shared across GUI suites. Finish pending
        # deleteLater() calls before processEvents() can dispatch a queued
        # refresh to an old view whose test database has already closed.
        # The fixture's callback error guard is active during both steps.
        desktop.QCoreApplication.sendPostedEvents(None, desktop.QEvent.Type.DeferredDelete)
        desktop.ProfileDesktop.open_shell(self)

    def check_walk(self, tuesday: str, *, exact: bool) -> None:
        self.create(password=self.password)
        view = self.enter(password=self.password)
        view.show_chat()
        note = self.home / "route.md"
        rows = ("Monday walking distance: 4 km", "Tuesday walking distance: " + tuesday)
        note.write_text("\n".join(rows), encoding="utf-8")
        view.sources_dialog.submit(SourceJob(SourceAction.ADD, name="Walks", path=note))
        self.wait(lambda: not view._threads, timeout=20)
        self.assertTrue(view.collection_id)
        question = "In my notes, how much distance did I walk in total?"
        view.input_box.setText(question)
        reject = Mock(side_effect=AssertionError("Unexpected inference or lookup"))
        with patch("lynx_gui.TurnServices", side_effect=lambda **kw: TurnServices(
            planner=reject, wiki_lookup=reject, template=reject, **kw,
        )):
            view.send_message()
            self.wait(lambda: not view._threads, timeout=20)
        reject.assert_not_called()
        self.ask.assert_not_called()
        prompt, reply = view.db.get_conversation_messages(view.active_conversation_id)
        self.assertEqual((prompt["role"], prompt["content"]), ("user", question))
        self.assertEqual(reply["role"], "assistant")
        self.assertFalse(reply["recall_allowed"])
        report = view._reports[reply["id"]]
        citation, = report.citations
        self.assertEqual((citation.filename, citation.turn_id), ("route.md", report.turn_id))
        view.chat.actions.click()
        dialog = view.pages.current
        self.assertIsInstance(dialog, DetailsDialog)
        text = dialog.findChild(desktop.QPlainTextEdit).toPlainText()
        self.assertIn("Read · Source revision  ·  Verified", text)
        if exact:
            self.assertFalse(report.clarification)
            self.assertEqual(report.answer_verification, Verification.VERIFIED)
            self.assertEqual(report.results[2].inputs, rows)
            self.assertIn("4 + 10 = 14 km", reply["content"])
            self.assertIn("Answer  ·  Verified", text)
            self.assertIn("Selected records\n" + "\n".join(rows), text)
            self.assertIn("4 + 10 = 14 km", text)
            self.assertIn("Verify  ·  Verified", text)
        else:
            self.assertTrue(report.clarification)
            self.assertEqual(report.answer_verification, Verification.UNCHECKED)
            self.assertEqual(report.successful_tools, {Tool.SEARCH, Tool.READ})
            self.assertIn("?", reply["content"])
            self.assertNotRegex(reply["content"], r"\d|=")
            self.assertIn("Answer  ·  Unchecked", text)
            self.assertNotIn("Answer  ·  Verified", text)
            self.assertNotIn("Selected records", text)
            self.assertNotIn("Calculator  ·  Evaluated", text)
            self.assertNotIn("Verify  ·  Verified", text)
            self.assertNotIn("=", text)
        self.one_window()
        self.lock()

    def test_043_actions_and_history_show_the_confirmed_walk_total(self) -> None:
        self.check_walk("10 km", exact=True)

    def test_043_actions_and_history_keep_an_upper_bound_out_of_the_total(self) -> None:
        self.check_walk("under 10 km", exact=False)
