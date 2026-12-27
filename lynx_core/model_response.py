"""Parse and stream local llama.cpp chat responses."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

import requests

from lynx_core.model_http import CHAT_ROUTE, ModelError, request_json
from lynx_core.model_server import get_chat_url
from lynx_core.settings import LynxSettings
from lynx_core.text_normalization import normalize_display_text

THINK_START = "<think>"
THINK_END = "</think>"


@dataclass(frozen=True)
class ModelResponse:
    reasoning: str
    content: str


def split_think_tags(text: str, *, partial: bool = False) -> ModelResponse:
    """Separate actual think-tag content from final response text."""

    remaining = str(text or "")
    reasoning_parts: list[str] = []
    content_parts: list[str] = []

    while remaining:
        start = remaining.find(THINK_START)
        if start < 0:
            if partial:
                held = _partial_tag_suffix_length(remaining, THINK_START)
                if held:
                    content_parts.append(remaining[:-held])
                    break
            content_parts.append(remaining)
            break

        content_parts.append(remaining[:start])
        reasoning_start = start + len(THINK_START)
        end = remaining.find(THINK_END, reasoning_start)
        if end < 0:
            reasoning = remaining[reasoning_start:]
            if partial:
                held = _partial_tag_suffix_length(reasoning, THINK_END)
                if held:
                    reasoning = reasoning[:-held]
            reasoning_parts.append(reasoning)
            break
        reasoning_parts.append(remaining[reasoning_start:end])
        remaining = remaining[end + len(THINK_END) :]

    return ModelResponse(
        reasoning="".join(reasoning_parts),
        content="".join(content_parts),
    )


def parse_completed_message(message: dict) -> ModelResponse:
    """Parse dedicated reasoning fields and think-tag fallback responses."""

    dedicated_reasoning = str(message.get("reasoning_content") or "")
    tagged = split_think_tags(str(message.get("content") or ""))
    reasoning = dedicated_reasoning
    if tagged.reasoning:
        reasoning = reasoning + ("\n" if reasoning else "") + tagged.reasoning
    return ModelResponse(
        reasoning=reasoning,
        content=normalize_display_text(tagged.content),
    )


def complete_chat(
    settings: LynxSettings,
    payload: dict,
    *,
    timeout: float | None = None,
    request_post: Callable | None = None,
) -> str:
    """Validate helper replies and keep reasoning out of all persistent storage."""
    if request_post:
        response = request_post(
            get_chat_url(settings), json=payload, timeout=timeout or settings.request_timeout
        )
        response.raise_for_status()
        data = response.json()
    else:
        data = request_json(settings, CHAT_ROUTE, payload, timeout=timeout)
    try:
        message = data["choices"][0]["message"]
        if not isinstance(message["content"], str):
            raise ModelError("Missing model text")
    except (TypeError, KeyError, IndexError) as error:
        raise ModelError("Invalid chat response") from error
    return parse_completed_message(message).content.strip()


class StreamingResponseParser:
    """Accumulate streamed dedicated fields or split incremental think tags."""

    def __init__(self):
        self._dedicated_reasoning = ""
        self._raw_content = ""
        self._emitted_reasoning_length = 0
        self._emitted_content_length = 0

    def feed(self, delta: dict) -> ModelResponse:
        dedicated_delta = str(delta.get("reasoning_content") or "")
        content_delta = str(delta.get("content") or "")
        self._dedicated_reasoning += dedicated_delta
        self._raw_content += content_delta

        tagged = split_think_tags(self._raw_content, partial=True)
        reasoning = self._dedicated_reasoning
        if tagged.reasoning:
            reasoning = reasoning + ("\n" if reasoning else "") + tagged.reasoning

        new_reasoning = reasoning[self._emitted_reasoning_length :]
        new_content = tagged.content[self._emitted_content_length :]
        self._emitted_reasoning_length = len(reasoning)
        self._emitted_content_length = len(tagged.content)
        return ModelResponse(reasoning=new_reasoning, content=new_content)

    def result(self) -> ModelResponse:
        tagged = split_think_tags(self._raw_content)
        reasoning = self._dedicated_reasoning
        if tagged.reasoning:
            reasoning = reasoning + ("\n" if reasoning else "") + tagged.reasoning
        return ModelResponse(
            reasoning=reasoning,
            content=normalize_display_text(tagged.content),
        )


def stream_chat_completion(
    messages: list[dict[str, str]],
    settings: LynxSettings,
    *,
    on_reasoning_delta: Callable[[str], None] | None = None,
    on_content_delta: Callable[[str], None] | None = None,
    request_post: Callable | None = None,
) -> ModelResponse:
    """Stream one local llama.cpp response and route its actual output fields."""

    payload = {
        "model": settings.model_name,
        "messages": messages,
        "temperature": settings.temperature,
        "stream": True,
    }
    if settings.max_response_tokens > 0:
        payload["max_tokens"] = settings.max_response_tokens

    post = request_post or requests.post
    parser = StreamingResponseParser()
    with post(
        get_chat_url(settings),
        json=payload,
        stream=True,
        timeout=None,
    ) as response:
        response.raise_for_status()
        for raw_line in response.iter_lines():
            if isinstance(raw_line, bytes):
                line = raw_line.decode("utf-8", errors="replace")
            else:
                line = str(raw_line)
            if not line or not line.startswith("data: "):
                continue
            body = line[6:]
            if body == "[DONE]":
                break
            event = json.loads(body)
            choices = event.get("choices") or []
            if not choices:
                continue
            parsed_delta = parser.feed(choices[0].get("delta") or {})
            if parsed_delta.reasoning and on_reasoning_delta is not None:
                on_reasoning_delta(parsed_delta.reasoning)
            if parsed_delta.content and on_content_delta is not None:
                on_content_delta(parsed_delta.content)
    return parser.result()


def _partial_tag_suffix_length(text: str, tag: str) -> int:
    maximum = min(len(text), len(tag) - 1)
    for length in range(maximum, 0, -1):
        if text.endswith(tag[:length]):
            return length
    return 0
