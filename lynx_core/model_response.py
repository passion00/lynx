"""Validate and incrementally parse local llama.cpp chat completions."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from time import monotonic

from lynx_core.model_http import (
    CHAT_ROUTE,
    Cancellation,
    ModelError,
    check_cancelled,
    inference_scope,
    open_response,
    request_json,
)
from lynx_core.model_server import get_chat_url
from lynx_core.reasoning import TemplateOptions
from lynx_core.settings import LynxSettings
from lynx_core.text_normalization import normalize_display_text


@dataclass(frozen=True)
class ModelResponse:
    reasoning: str
    content: str
    tokens_per_second: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class DeltaBuffer:
    """Emit the first chunk immediately, coalesce bursts before sending Qt signals."""

    def __init__(self, emit: Callable[[str], None]):
        self.emit = emit
        self.parts: list[str] = []
        self.last: float | None = None

    def add(self, text: str) -> None:
        self.parts.append(text)
        if self.last is None or monotonic() - self.last >= 0.035:
            self.flush()

    def flush(self) -> None:
        if self.parts:
            self.emit("".join(self.parts))
            self.parts.clear()
            self.last = monotonic()


class StreamingResponseParser:
    """Scan only new text plus a possible partial delimiter, even on long streams."""

    def __init__(self):
        self._inside = False
        self._pending = ""
        self._reasoning: list[str] = []
        self._content: list[str] = []

    def feed(self, delta: dict) -> ModelResponse:
        dedicated = delta.get("reasoning_content") or ""
        content = delta.get("content") or ""
        if not isinstance(dedicated, str) or not isinstance(content, str):
            raise ModelError("Invalid content delta")
        reasoning = [dedicated] if dedicated else []
        visible = []
        text = self._pending + content
        self._pending = ""
        offset = 0
        while offset < len(text):
            delimiter = "</think>" if self._inside else "<think>"
            target = reasoning if self._inside else visible
            match = re.compile(delimiter, re.IGNORECASE).search(text, offset)
            if match:
                target.append(text[offset : match.start()])
                self._inside = not self._inside
                offset = match.end()
                continue
            remainder = text[offset:]
            # Hold back only suffixes which could become a think delimiter.
            start = remainder.rfind("<", max(0, len(remainder) - len(delimiter) + 1))
            if start >= 0 and delimiter.startswith(remainder[start:].lower()):
                self._pending = remainder[start:]
                remainder = remainder[:start]
            target.append(remainder)
            break
        self._reasoning.extend(reasoning)
        self._content.extend(visible)
        return ModelResponse("".join(reasoning), "".join(visible))

    def result(self, *, partial: bool = False) -> ModelResponse:
        tail = "" if partial else self._pending
        return ModelResponse(
            "".join(self._reasoning) + (tail if self._inside else ""),
            normalize_display_text("".join(self._content) + ("" if self._inside else tail)),
        )


def split_think_tags(text: str, *, partial: bool = False) -> ModelResponse:
    parser = StreamingResponseParser()
    parser.feed({"content": text})
    return parser.result(partial=partial)


def parse_completed_message(message: dict) -> ModelResponse:
    parser = StreamingResponseParser()
    parser.feed(message)
    return parser.result()


def complete_chat(
    settings: LynxSettings,
    payload: dict,
    *,
    timeout: float | None = None,
    request_post: Callable | None = None,
) -> str:
    """Use the small helper budgets for structured output, excluding reasoning."""
    payload = {"chat_template_kwargs": {"enable_thinking": False}, **payload}
    if request_post:
        response = request_post(
            get_chat_url(settings), json=payload, timeout=timeout or settings.request_timeout
        )
        response.raise_for_status()
        data = response.json()
    else:
        data = request_json(settings, CHAT_ROUTE, payload, timeout=timeout)
    try:
        choice = data["choices"][0]
        if not isinstance(choice, dict) or choice.get("finish_reason") not in (None, "stop"):
            raise ModelError("Incomplete helper response")
        message = choice["message"]
        if not isinstance(message["content"], str):
            raise ModelError("Missing model text")
    except (TypeError, KeyError, IndexError) as error:
        raise ModelError("Invalid chat response") from error
    return parse_completed_message(message).content.strip()


@contextmanager
def _stream_lines(settings: LynxSettings, payload: dict, post: Callable | None) -> Iterator:
    if post:
        with post(
            get_chat_url(settings), json=payload, stream=True, timeout=settings.request_timeout
        ) as response:
            response.raise_for_status()
            yield response.iter_lines()
    else:
        with open_response(settings, CHAT_ROUTE, payload) as response:
            # HTTPResponse.readline handles both chunked and unchunked SSE.
            yield iter(lambda: response.readline(1_048_577), b"")


def stream_chat_completion(
    messages: list[dict[str, str]],
    settings: LynxSettings,
    *,
    on_reasoning_delta: Callable[[str], None] | None = None,
    on_content_delta: Callable[[str], None] | None = None,
    request_post: Callable | None = None,
    cancel: Cancellation | None = None,
    template: TemplateOptions | None = None,
) -> ModelResponse:
    payload = {
        "model": settings.model_name,
        "messages": messages,
        "temperature": settings.temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if settings.max_response_tokens > 0:
        payload["max_tokens"] = settings.max_response_tokens
    if template is not None:
        payload.update(template.parameters())
    parser = StreamingResponseParser()
    done = False
    speed = prompt = completion = None
    total = 0
    scope = inference_scope(cancel) if cancel else nullcontext()
    with scope, _stream_lines(settings, payload, request_post) as lines:
        for raw_line in lines:
            check_cancelled()
            total += len(raw_line)
            if len(raw_line) > 1_048_576 or total > 64 * 1024 * 1024:
                raise ModelError("Excessive model output")
            line = raw_line.decode("utf-8") if isinstance(raw_line, bytes) else raw_line
            if not line.startswith("data:"):
                continue
            body = line[5:].strip()
            if body == "[DONE]":
                done = True
                break
            event = json.loads(body)
            if not isinstance(event, dict) or "error" in event:
                raise ModelError("Invalid model event")
            usage = event.get("usage") or {}
            timings = event.get("timings") or {}
            if isinstance(usage, dict):
                if type(usage.get("prompt_tokens")) is int:
                    prompt = usage["prompt_tokens"]
                if type(usage.get("completion_tokens")) is int:
                    completion = usage["completion_tokens"]
            if isinstance(timings, dict):
                value = timings.get("predicted_per_second")
                if type(value) in (int, float) and value > 0 and math.isfinite(value):
                    speed = float(value)
            choices = event.get("choices")
            if not choices and (usage or timings):
                continue
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise ModelError("Missing model choice")
            choice = choices[0]
            delta = choice.get("delta", {})
            if not isinstance(delta, dict):
                raise ModelError("Invalid model delta")
            parsed = parser.feed(delta)
            if parsed.reasoning and on_reasoning_delta:
                on_reasoning_delta(parsed.reasoning)
            if parsed.content and on_content_delta:
                on_content_delta(parsed.content)
            reason = choice.get("finish_reason")
            if reason and reason != "stop":
                raise ModelError("Generation was cut short")
            if reason == "stop":
                done = True
        check_cancelled()
    result = parser.result()
    if not done or not result.content.strip():
        raise ModelError("Incomplete response")
    return ModelResponse(result.reasoning, result.content, speed, prompt, completion)
