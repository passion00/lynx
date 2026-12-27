from __future__ import annotations

import unittest
from unittest.mock import patch

from lynx_core.context_budget import (
    ContextOverflow,
    TokenCounter,
    conservative_tokens,
    plan_context,
    response_reserve,
)
from lynx_core.settings import LynxSettings
from tests.local_http import server


def msg(role, content):
    return {"role": role, "content": content}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.settings = LynxSettings(context_size=1024, max_response_tokens=256)
        self.active = [msg("system", "Instructions"), msg("user", "Kedimin adı ne?")]

    def test_required_context_and_reservation(self):
        current = list(self.active)
        plan = plan_context(
            self.active,
            self.settings,
            attachment_context="全文",
            file_context="output",
            wikipedia_context="Article",
            recalled_context="Luna",
        )
        rendered = " ".join(m["content"] for m in plan.messages)
        for part in ("Instructions", "Kedimin adı ne?", "Luna", "全文", "output", "Article"):
            self.assertIn(part, rendered)
        self.assertEqual(plan.messages[-1], self.active[-1])
        self.assertEqual(self.active, current)
        self.assertEqual(plan.reserved_tokens, 256)
        self.assertLessEqual(plan.prompt_tokens + plan.reserved_tokens, plan.window)
        self.assertTrue(plan.estimated)
        self.assertAlmostEqual(plan.utilization, 100 * plan.prompt_tokens / 1024)

    def test_trims_complete_old_turns_before_latest_and_top_memory(self):
        active = [
            self.active[0],
            msg("user", "old " * 300),
            msg("assistant", "stale"),
            msg("user", "recent"),
            msg("assistant", "helpful"),
            self.active[1],
        ]
        plan = plan_context(
            active,
            self.settings,
            recalled_context="Luna",
            summary="old topics",
        )
        contents = [m["content"] for m in plan.messages]
        self.assertIn("Luna", " ".join(contents))
        self.assertIn("old topics", " ".join(contents))
        self.assertNotIn("stale", contents)
        self.assertEqual(contents[-3:], ["recent", "helpful", "Kedimin adı ne?"])
        self.assertEqual(plan.omitted, 2)

    def test_large_windows_hold_more_without_a_thirty_message_ceiling(self):
        messages = (
            [self.active[0]]
            + [msg("user" if i % 2 == 0 else "assistant", str(i) * 20) for i in range(80)]
            + [self.active[1]]
        )
        small = plan_context(messages, self.settings)
        big = plan_context(messages, LynxSettings(context_size=8192))
        self.assertEqual(big.messages, messages)
        self.assertGreater(small.omitted, 0)
        self.assertEqual(response_reserve(LynxSettings(context_size=512)), 128)

    def test_oversized_memory_does_not_block_recent_turn_or_smaller_evidence(self):
        active = [
            self.active[0],
            msg("user", "Recent question"),
            msg("assistant", "Recent answer"),
            self.active[1],
        ]
        plan = plan_context(
            active,
            self.settings,
            recalled_context=("long" * 300) + "\nLuna",
            summary="Unnecessary summary",
        )
        contents = " ".join(m["content"] for m in plan.messages)
        for text in ("Luna", "Recent question", "Recent answer"):
            self.assertIn(text, contents)
        self.assertNotIn("long", contents)
        self.assertNotIn("Unnecessary", contents)
        self.assertEqual(plan.omitted, 1)

    def test_oversized_last_exchange_allows_more_evidence_and_summary(self):
        active = [
            self.active[0],
            msg("user", "Previous question"),
            msg("assistant", "long" * 300),
            self.active[1],
        ]
        plan = plan_context(
            active, self.settings, recalled_context="Luna\nKitten", summary="Earlier context"
        )
        contents = " ".join(m["content"] for m in plan.messages)
        self.assertNotIn("Previous question", contents)
        self.assertIn("Luna\nKitten", contents)
        self.assertIn("Earlier context", contents)
        self.assertEqual(plan.omitted, 2)

    def test_explicit_failure_for_user_attachments_and_excessive_reserve(self):
        with self.assertRaisesRegex(ContextOverflow, "message"):
            plan_context([self.active[0], msg("user", "ü" * 1000)], self.settings)
        with self.assertRaisesRegex(ContextOverflow, "attachments"):
            plan_context(self.active, self.settings, attachment_context="Important" * 500)
        with self.assertRaisesRegex(ContextOverflow, "tool result"):
            plan_context(self.active, self.settings, file_context="abc" * 500)
        self.settings.max_response_tokens = 2000
        with self.assertRaisesRegex(ContextOverflow, "response limit"):
            plan_context(self.active, self.settings)

    def test_local_template_count_can_fit_multibyte_attachments(self):
        calls = []

        def handle(handler, body):
            calls.append(handler.path)
            if handler.path == "/apply-template":
                handler.respond({"prompt": "prefix" + str(body["messages"])})
            elif handler.path == "/tokenize":
                handler.respond({"tokens": list(range(123))})
            else:
                handler.respond({}, 404)

        with server(handle) as port:
            self.settings.port = port
            plan = plan_context(
                self.active,
                self.settings,
                attachment_context="🦁" * 400,
                counter=TokenCounter(self.settings),
            )
        self.assertEqual(plan.prompt_tokens, 123)
        self.assertFalse(plan.estimated)
        self.assertEqual(calls, ["/apply-template", "/tokenize"])

    def test_bad_tokenizer_falls_back_once_per_turn(self):
        counter = TokenCounter(self.settings)
        with patch(
            "lynx_core.context_budget.request_json",
            side_effect=[
                {"prompt": "x"},
                {"tokens": "incorrect"},
            ],
        ) as request:
            for _ in range(3):
                self.assertEqual(counter.count(self.active), conservative_tokens(self.active))
            self.assertEqual(request.call_count, 2)
        self.assertTrue(counter.estimated)

    def test_counter_failure_during_pruning_never_overruns_window(self):
        active = [
            self.active[0],
            msg("user", "y" * 2000),
            msg("assistant", "answer"),
            self.active[1],
        ]
        with patch(
            "lynx_core.context_budget.request_json",
            side_effect=[
                {"prompt": "all"},
                {"tokens": [1] * 2000},
                {"prompt": "minimal"},
                {"tokens": [1] * 10},
                TimeoutError(),
            ],
        ):
            plan = plan_context(
                active, self.settings, summary="summary", counter=TokenCounter(self.settings)
            )
        self.assertTrue(plan.estimated)
        self.assertEqual(plan.prompt_tokens, conservative_tokens(plan.messages))
        self.assertLessEqual(plan.prompt_tokens + plan.reserved_tokens, plan.window)
