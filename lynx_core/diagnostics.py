"""In-memory numeric measurements only. Never retain prompts or model content."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, replace


@dataclass
class Measurements:
    first_visible_s: float | None = None
    total_s: float | None = None
    generation_s: float | None = None
    tokens_per_second: float | None = None
    foreground_requests: int = 0
    background_requests: int = 0
    memory_ms: float | None = None
    prompt_tokens: int | None = None
    window: int | None = None
    estimated: bool = False
    interrupted: bool = False

    def display(self) -> str:
        def number(value: float | None, unit: str) -> str:
            return "—" if value is None else f"{value:.3f} {unit}"

        context = "—"
        if self.window and self.prompt_tokens is not None:
            context = (
                f"{'≈' if self.estimated else ''}{self.prompt_tokens:,} / {self.window:,}"
                f" ({100 * self.prompt_tokens / self.window:.1f}%)"
            )
        return "\n".join(
            (
                "Latest turn" + (" (interrupted)" if self.interrupted else ""),
                f"First visible text     {number(self.first_visible_s, 's')}",
                f"Total response time     {number(self.total_s, 's')}",
                f"Answer generation     {number(self.generation_s, 's')}",
                f"Server speed     {number(self.tokens_per_second, 'tokens/s')}",
                f"Memory retrieval     {number(self.memory_ms, 'ms')}",
                f"Prompt context     {context}",
                f"Foreground generations     {self.foreground_requests}",
                f"Background generations this session     {self.background_requests}",
            )
        )


class Diagnostics:
    def __init__(self):
        self._lock = threading.Lock()
        self._values = Measurements()
        self._start: float | None = None

    def begin(self) -> None:
        with self._lock:
            self._start = time.monotonic()
            self._values = Measurements(background_requests=self._values.background_requests)

    def visible(self) -> None:
        with self._lock:
            if self._start is not None and self._values.first_visible_s is None:
                self._values.first_visible_s = time.monotonic() - self._start

    def finish(self, *, interrupted: bool = False) -> None:
        with self._lock:
            if self._start is not None:
                self._values.total_s = time.monotonic() - self._start
                self._values.interrupted = interrupted
                self._start = None

    def foreground_request(self) -> None:
        with self._lock:
            self._values.foreground_requests += 1

    def background_request(self) -> None:
        with self._lock:
            self._values.background_requests += 1

    def memory(self, elapsed_s: float) -> None:
        with self._lock:
            self._values.memory_ms = elapsed_s * 1000

    def context(self, used: int, window: int, estimated: bool) -> None:
        with self._lock:
            self._values.prompt_tokens = used
            self._values.window = window
            self._values.estimated = estimated

    def generated(self, elapsed_s: float, speed: float | None) -> None:
        with self._lock:
            self._values.generation_s = elapsed_s
            self._values.tokens_per_second = speed

    def snapshot(self) -> Measurements:
        with self._lock:
            return replace(self._values)
