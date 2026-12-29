from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from lynx_core.appearance import Appearance
from lynx_core.context_budget import ContextOverflow, TokenCounter, plan_context
from lynx_core.model_http import Cancellation, Cancelled, DeadlineExceeded, ModelError
from lynx_core.model_response import stream_chat_completion
from lynx_core.reasoning import TemplateOptions, decide_mode, template_options
from lynx_core.settings import (
    LynxSettings,
    load_settings,
    save_appearance,
    save_settings,
    server_restart_required,
)
from lynx_core.turn_types import Mode, TurnRequest
from tests.test_model_response import FakeStreamingResponse


class ReasoningTests(unittest.TestCase):
    def test_older_profiles_and_both_atomic_saves(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text('{"appearance":{"unknown":1},"private":42,"display_name":"Adi"}')
            old = load_settings(path)
            self.assertEqual(old.reasoning_mode, "auto")
            new = replace(old, reasoning_mode=" DEEP ")
            save_settings(new, path)
            self.assertFalse(server_restart_required(old, new))
            save_appearance(Appearance(reduced_motion=True), path)
            self.assertEqual(load_settings(path).reasoning_mode, "deep")
            self.assertEqual(load_settings(path).user_name, "Adi")
            self.assertEqual(json.loads(path.read_text())["appearance"]["unknown"], 1)
            self.assertEqual(json.loads(path.read_text())["private"], 42)
            for bad in (None, "plan", [], True):
                self.assertEqual(LynxSettings.from_dict({"reasoning_mode": bad}).reasoning_mode,
                                 "auto")

    def test_send_owns_a_snapshot_and_a_token(self) -> None:
        settings = LynxSettings(reasoning_mode="instant")
        first = TurnRequest("Hi", settings, 1, 2)
        settings.reasoning_mode = "deep"
        second = TurnRequest("Hi", settings, 1, 3)
        self.assertEqual(first.settings.reasoning_mode, "instant")
        self.assertNotEqual(first.turn_id, second.turn_id)
        first.cancel.cancel()
        second.cancel.check()

    def test_direct_and_bilingual_modes(self) -> None:
        for simple in ("Hello!", "Merhaba!", "Translate cat.", "Kedimin adı ne?"):
            self.assertEqual(decide_mode(simple, "auto").effective, Mode.INSTANT)
        self.assertEqual(decide_mode("2,5 km kaç metredir?", "auto").effective, Mode.AUTO)
        self.assertEqual(decide_mode("2,5 km'yi metreye çevir", "auto").effective, Mode.AUTO)
        self.assertEqual(decide_mode("y′ + 2y = 0", "auto").effective, Mode.DEEP)
        for complex_task in ("Check the solution.", "Prove it.", "Karşılaştır ve kontrol et."):
            self.assertEqual(decide_mode(complex_task, "auto").thinking_allowance, 256)
            self.assertEqual(decide_mode(complex_task, "instant").thinking_allowance, 0)
        self.assertEqual(decide_mode("Hi", "deep").thinking_allowance, 512)

    def test_rejected_ignored_or_malformed_template(self) -> None:
        for response in (ModelError("HTTP 400"), OSError(), {"prompt": "same"}, {}, {"prompt": 1}):
            with patch("lynx_core.reasoning.request_json") as call:
                if isinstance(response, Exception):
                    call.side_effect = response
                else:
                    call.return_value = response
                options = template_options(LynxSettings(), decide_mode("Hello", "instant"))
                self.assertEqual(options.parameters(), {})
                self.assertIn("unconfirmed", options.description)

    def test_stream_and_tokenizer_share_template_and_preserve_limit(self) -> None:
        def server(settings, route, payload=None, **kwargs):
            if route == "/apply-template":
                return {"prompt": "<think>" if payload["chat_template_kwargs"]["enable_thinking"]
                        else "<think></think>"}
            self.assertEqual(route, "/props")
            return {"default_generation_settings": {"params": {"reasoning_budget": -1}}}

        settings = LynxSettings(max_response_tokens=900)
        for mode, budget in (("instant", 0), ("auto", 256), ("deep", 512)):
            with patch("lynx_core.reasoning.request_json", side_effect=server):
                options = template_options(settings, decide_mode("Compare these", mode))
            self.assertEqual(options.allowance, budget)
            body = [{"role": "user", "content": "Hi"}]
            post = Mock(return_value=FakeStreamingResponse([{"content": "Done"}]))
            stream_chat_completion(body, settings, request_post=post, template=options)
            request = post.call_args.kwargs["json"]
            self.assertEqual(request["max_tokens"], 900)
            self.assertIs(request["chat_template_kwargs"]["enable_thinking"], bool(budget))
            self.assertEqual(request.get("reasoning_budget", 0), budget)
            with patch("lynx_core.context_budget.request_json",
                       side_effect=[{"prompt": "test"}, {"tokens": [1]}]) as count:
                self.assertEqual(TokenCounter(settings, options).count(body), 1)
                self.assertEqual(count.call_args_list[0].args[2]["chat_template_kwargs"],
                                 request["chat_template_kwargs"])

    def test_no_separate_budget_without_advertisement(self) -> None:
        with patch("lynx_core.reasoning.request_json", side_effect=[
            {"prompt": "<think></think>"}, {"prompt": "<think>"}, ModelError()
        ]):
            self.assertEqual(template_options(LynxSettings(), decide_mode("", "deep")),
                             TemplateOptions(True))

    def test_incidental_prompt_difference_does_not_prove_template_control(self) -> None:
        with patch("lynx_core.reasoning.request_json", side_effect=[
            {"prompt": "one <think>"}, {"prompt": "two <think>"},
        ]):
            self.assertIsNone(template_options(LynxSettings(), decide_mode("Hi", "auto")).enabled)

    def test_budget_includes_passages_and_thinking(self) -> None:
        messages = [{"role": "system", "content": "System"}, {"role": "user", "content": "Hi"}]
        for size in (4096, 8192):
            settings = LynxSettings(context_size=size)
            plan = plan_context(messages, settings, thinking_reserve=512, passage_context="doc")
            self.assertEqual(plan.reserved_tokens, 512 + size // 4)
            self.assertIn("doc", plan.messages[1]["content"])
            with self.assertRaises(ContextOverflow):
                plan_context(messages, settings, thinking_reserve=512, passage_context="x" * size)

    def test_extra_deadline_expires_without_cancelling_future_work(self) -> None:
        token = Cancellation()
        sock = Mock()
        token.attach(sock)
        with self.assertRaises(DeadlineExceeded), token.deadline(0.02):
            token.event.wait(0.06)
        sock.shutdown.assert_called_once()
        token.check()
        with self.assertRaises(Cancelled), token.deadline(4):
            token.cancel()
