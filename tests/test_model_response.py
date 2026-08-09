from __future__ import annotations

import json
import unittest

from lynx_core.model_response import (
    StreamingResponseParser,
    parse_completed_message,
    split_think_tags,
    stream_chat_completion,
)
from lynx_core.settings import LynxSettings


class FakeStreamingResponse:
    def __init__(self, deltas: list[dict], *, utf8_bytes: bool = False):
        self.lines = [
            "data: "
            + json.dumps(
                {
                    "choices": [
                        {
                            "delta": delta,
                            "finish_reason": None,
                        }
                    ]
                },
                ensure_ascii=not utf8_bytes,
            )
            for delta in deltas
        ] + ["data: [DONE]"]
        if utf8_bytes:
            self.lines = [line.encode("utf-8") for line in self.lines]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self) -> None:
        return None

    def iter_lines(self, decode_unicode: bool = False):
        return iter(self.lines)


class ModelResponseParsingTests(unittest.TestCase):
    def test_completed_dedicated_reasoning_is_separated(self) -> None:
        parsed = parse_completed_message(
            {
                "role": "assistant",
                "reasoning_content": "Actual generated reasoning",
                "content": "Final answer",
            }
        )
        self.assertEqual(parsed.reasoning, "Actual generated reasoning")
        self.assertEqual(parsed.content, "Final answer")

    def test_completed_think_tags_are_removed_from_final_answer(self) -> None:
        parsed = split_think_tags(
            "<think>Actual tagged reasoning</think>Visible final answer"
        )
        self.assertEqual(parsed.reasoning, "Actual tagged reasoning")
        self.assertEqual(parsed.content, "Visible final answer")
        self.assertNotIn("<think>", parsed.content)

    def test_streamed_dedicated_reasoning_does_not_corrupt_content(self) -> None:
        parser = StreamingResponseParser()
        deltas = [
            parser.feed({"reasoning_content": "Actual "}),
            parser.feed({"reasoning_content": "reasoning"}),
            parser.feed({"content": "Final "}),
            parser.feed({"content": "answer"}),
        ]
        self.assertEqual("".join(delta.reasoning for delta in deltas), "Actual reasoning")
        self.assertEqual("".join(delta.content for delta in deltas), "Final answer")
        self.assertEqual(parser.result().reasoning, "Actual reasoning")
        self.assertEqual(parser.result().content, "Final answer")

    def test_streamed_split_think_tags_are_separated(self) -> None:
        parser = StreamingResponseParser()
        deltas = [
            parser.feed({"content": "<thi"}),
            parser.feed({"content": "nk>real reasoning"}),
            parser.feed({"content": "</think>final"}),
        ]
        self.assertEqual("".join(delta.reasoning for delta in deltas), "real reasoning")
        self.assertEqual("".join(delta.content for delta in deltas), "final")
        self.assertEqual(parser.result().content, "final")

    def test_model_without_reasoning_returns_normal_content(self) -> None:
        parsed = parse_completed_message({"content": "Ordinary answer"})
        self.assertEqual(parsed.reasoning, "")
        self.assertEqual(parsed.content, "Ordinary answer")

    def test_stream_client_routes_actual_reasoning_and_final_content(self) -> None:
        reasoning_updates: list[str] = []
        content_updates: list[str] = []
        response = FakeStreamingResponse(
            [
                {"role": "assistant", "content": None},
                {"reasoning_content": "model thought "},
                {"reasoning_content": "tokens"},
                {"content": "final answer"},
                {},
            ]
        )

        result = stream_chat_completion(
            [{"role": "user", "content": "Synthetic test"}],
            LynxSettings(),
            on_reasoning_delta=reasoning_updates.append,
            on_content_delta=content_updates.append,
            request_post=lambda *args, **kwargs: response,
        )

        self.assertEqual("".join(reasoning_updates), "model thought tokens")
        self.assertEqual("".join(content_updates), "final answer")
        self.assertEqual(result.reasoning, "model thought tokens")
        self.assertEqual(result.content, "final answer")

    def test_stream_client_decodes_utf8_bytes_instead_of_latin1(self) -> None:
        response = FakeStreamingResponse(
            [
                {"reasoning_content": "İstanbul reasoning"},
                {"content": "Lynx’s voice 😊"},
            ],
            utf8_bytes=True,
        )
        result = stream_chat_completion(
            [{"role": "user", "content": "Synthetic Unicode test"}],
            LynxSettings(),
            request_post=lambda *args, **kwargs: response,
        )
        self.assertEqual(result.reasoning, "İstanbul reasoning")
        self.assertEqual(result.content, "Lynx's voice 😊")


if __name__ == "__main__":
    unittest.main()
