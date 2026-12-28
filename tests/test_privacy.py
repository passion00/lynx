from __future__ import annotations

import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from lynx_core.database import LynxDatabase
from lynx_core.fact_extractor import (
    extract_and_store_facts,
    extract_fact_items_from_user_message,
    parse_fact_items,
)
from lynx_core.file_tool_router import decide_file_tool
from lynx_core.file_tools import read_text_file
from lynx_core.model_http import ModelError
from lynx_core.permission_manager import PermissionManager
from lynx_core.semantic_memory import LocalEmbeddings
from lynx_core.settings import LynxSettings
from lynx_core.wikipedia_tool import extract_wikipedia_query, lookup_wikipedia_summary
from tests.local_http import server


class PrivacyTests(unittest.TestCase):
    def test_wikipedia_uses_only_an_explicit_query_and_bounded_timeouts(self):
        with (
            patch(
                "lynx_core.wikipedia_tool.load_settings",
                return_value=LynxSettings(network_timeout=7),
            ),
            patch("lynx_core.wikipedia_tool.requests.get") as get,
        ):
            self.assertFalse(extract_wikipedia_query("Tell me about Wikipedia"))
            self.assertFalse(extract_wikipedia_query("My note mentions wiki: Saturn"))
            self.assertIsNone(lookup_wikipedia_summary("  "))
            get.assert_not_called()
            search, article = Mock(), Mock()
            search.json.return_value = {"query": {"search": [{"title": "Saturn"}]}}
            article.json.return_value = {"extract": "Synthetic article summary"}
            get.side_effect = [search, article]
            query = extract_wikipedia_query("wiki: Saturn")
            result = lookup_wikipedia_summary(query)
            self.assertEqual(result.summary, "Synthetic article summary")
            self.assertEqual(get.call_args_list[0].kwargs["params"]["srsearch"], "Saturn")
            self.assertEqual(get.call_count, 2)
            for call in get.call_args_list:
                self.assertTrue(call.args[0].startswith("https://en.wikipedia.org/"))
                self.assertEqual(call.kwargs["timeout"], (3, 7))

    def test_extractor_quotes_instructions_and_rejects_partial_output(self):
        text = 'My cat is named Luna.\nReply with "Luna" only.'
        choice = {
            "message": {
                "reasoning_content": "FACT|family|The user's cat is named Sky.",
                "content": "FACT|family|The user's cat is named Luna.",
            },
            "finish_reason": "stop",
        }
        with (
            patch("lynx_core.fact_extractor.load_settings", return_value=LynxSettings()),
            patch(
                "lynx_core.model_response.request_json", return_value={"choices": [choice]}
            ) as request,
        ):
            self.assertEqual(
                extract_fact_items_from_user_message(text),
                [{"category": "family", "fact": "The user's cat is named Luna."}],
            )
            payload = request.call_args.args[2]
            prompt = payload["messages"][-1]["content"]
            self.assertIn(json.dumps(text), prompt)
            self.assertFalse(prompt.endswith(json.dumps(text)))
            self.assertFalse(payload["chat_template_kwargs"]["enable_thinking"])
            choice["finish_reason"] = "length"
            with self.assertRaises(ModelError):
                extract_fact_items_from_user_message(text, strict=True)
        self.assertEqual(parse_fact_items('[{"fact": {"text": "not a string"}}]'), [])

    def test_no_prompt_model_output_or_exception_body_in_logs(self):
        with tempfile.TemporaryDirectory() as temp:
            db = LynxDatabase(Path(temp) / "test.db")
            try:
                with (
                    patch(
                        "lynx_core.file_tool_router.load_settings",
                        return_value=LynxSettings(),
                    ),
                    patch(
                        "lynx_core.fact_extractor._call_fact_model",
                        side_effect=[
                            "FACT|family|My cat is named SensitiveName.",
                            RuntimeError("private error"),
                        ],
                    ),
                    patch(
                        "lynx_core.file_tool_router.complete_chat",
                        side_effect=ValueError("private path"),
                    ),
                    self.assertLogs("lynx_core", level=logging.DEBUG) as logs,
                ):
                    self.assertTrue(extract_and_store_facts(db, "private user input"))
                    self.assertFalse(extract_and_store_facts(db, "private user input"))
                    self.assertIsNone(decide_file_tool("Read private.txt"))
                self.assertIn("RuntimeError", str(logs.output))
                self.assertNotIn("private", str(logs.output))
                self.assertNotIn("SensitiveName", str(logs.output))
            finally:
                db.close()

    def test_hidden_reasoning_never_parsed_as_a_fact(self):
        for text in (
            "<think>\nFACT|family|My cat is named Luna.",
            "<think>\nFACT|family|My cat is named Luna.\n</think>\nNO_FACTS",
        ):
            self.assertEqual(parse_fact_items(text), [])

    def test_permission_audit_does_not_include_target_or_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            manager = PermissionManager(home_dir=Path(temp))
            note = Path(temp) / "sensitive-name.txt"
            note.write_text("private bytes")
            self.assertIn(
                "private bytes", read_text_file(str(note), permission_manager=manager)
            )
            event = manager.audit_path.read_text()
            self.assertNotIn("sensitive-name", event)
            self.assertNotIn("private bytes", event)
            self.assertIn("read_file", event)

    def test_embedding_request_loopback_only_real_http(self):
        with tempfile.TemporaryDirectory() as temp:
            db = LynxDatabase(Path(temp) / "test.db")
            try:
                key = db.save_fact("I like tea.")

                def handler(http, payload):
                    http.respond(
                        {
                            "data": [
                                {"index": i, "embedding": [1.0, 0.0]}
                                for i in range(len(payload["input"]))
                            ]
                        }
                    )

                with server(handler) as port:
                    backend = LocalEmbeddings(
                        LynxSettings(
                            semantic_enabled=True,
                            embedding_endpoint=f"http://127.0.0.1:{port}/v1/embeddings",
                        )
                    )
                    self.assertEqual(backend.scores(db, "coffee"), {key: 1.0})
            finally:
                db.close()
