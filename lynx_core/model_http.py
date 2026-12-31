"""Bounded, cancellable HTTP for the local llama.cpp server. No proxy or redirects."""

from __future__ import annotations

import http.client
import json
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from time import monotonic

from lynx_core.profile_storage import active_session
from lynx_core.settings import LynxSettings, model_address

CHAT_ROUTE = "/v1/chat/completions"


class Cancelled(Exception):
    """The user stopped the request or foreground work preempted it."""


class ModelError(Exception):
    """The server returned invalid or incomplete data."""


class DeadlineExceeded(TimeoutError):
    """Additional work exceeded a wall deadline, independently of inactivity."""


class Cancellation:
    """Interrupt even a blocked header read, without closing a file on the GUI thread."""

    def __init__(
        self,
        on_request: Callable[[], None] | None = None,
        *,
        recover: Callable[[], None] | None = None,
    ):
        self.event = threading.Event()
        self._lock = threading.Lock()
        self._socket: socket.socket | None = None
        self.on_request = on_request
        self.recover = recover
        self._deadline: float | None = None

    def cancel(self) -> None:
        self.event.set()
        self._interrupt()

    def _interrupt(self) -> None:
        with self._lock:
            if self._socket is not None:
                with suppress(OSError):
                    self._socket.shutdown(socket.SHUT_RDWR)

    def check(self) -> None:
        if self.event.is_set():
            raise Cancelled
        if self._deadline is not None and monotonic() >= self._deadline:
            raise DeadlineExceeded

    @contextmanager
    def deadline(self, seconds: float) -> Iterator[None]:
        """Nest within one inference owner. Wake blocked sockets even on trickle input."""
        previous = self._deadline
        end = monotonic() + seconds
        self._deadline = min(previous, end) if previous is not None else end
        timer = threading.Timer(max(0, self._deadline - monotonic()), self._interrupt)
        timer.daemon = True
        timer.start()
        try:
            self.check()
            yield
        finally:
            timer.cancel()
            timer.join()
            try:
                self.check()
            finally:
                self._deadline = previous

    def attach(self, sock: socket.socket | None) -> None:
        with self._lock:
            self._socket = sock
        self.check()


_current: ContextVar[Cancellation | None] = ContextVar("inference", default=None)


@contextmanager
def inference_scope(cancel: Cancellation) -> Iterator[None]:
    marker = _current.set(cancel)
    try:
        cancel.check()
        yield
    finally:
        _current.reset(marker)


def check_cancelled() -> None:
    cancel = _current.get()
    if cancel:
        cancel.check()


@contextmanager
def open_response(
    settings: LynxSettings,
    route: str,
    payload: dict | None = None,
    *,
    timeout: float | None = None,
) -> Iterator[http.client.HTTPResponse]:
    address = model_address(settings.host)
    cancel = _current.get() or Cancellation()
    cancel.check()
    timeout = timeout or settings.request_timeout
    connection = http.client.HTTPConnection(
        address, settings.port, timeout=min(3, timeout)
    )
    try:
        try:
            connection.connect()
        except ConnectionRefusedError:
            # Recover once, and only before sending a byte. Never replay a tool
            # action or an answer which may already have started streaming.
            if route == "/health" or cancel.recover is None:
                raise
            cancel.check()
            recover, cancel.recover = cancel.recover, None
            recover()
            cancel.check()
            connection.connect()
        # Recheck ownership after connecting (including crash recovery), before
        # sending any prompt, tokens or metadata to a potentially reused port.
        session = active_session()
        headers = {"Content-Type": "application/json", "Connection": "close"}
        if session and (route != "/health" or payload is not None):
            if (not session.model_alive or not session.model_token
                    or not session.model_alive(settings.host, settings.port)):
                raise ModelError("No active local model for this profile. Check the server and retry.")
            headers["Authorization"] = "Bearer " + session.model_token
        sock = connection.sock
        cancel.attach(sock)
        sock.settimeout(timeout)
        if route == CHAT_ROUTE and payload is not None:
            payload = {**payload, "cache_prompt": False}
        body = (
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None
            else None
        )
        if route == CHAT_ROUTE and cancel.on_request is not None:
            cancel.on_request()
        connection.request(
            "POST" if body is not None else "GET",
            route,
            body,
            headers,
        )
        with connection.getresponse() as response:
            if response.status != 200:
                raise ModelError(f"Local server returned HTTP {response.status}")
            yield response
    finally:
        connection.close()
        cancel.attach(None)


def request_json(
    settings: LynxSettings,
    route: str,
    payload: dict | None = None,
    *,
    timeout: float | None = None,
) -> dict:
    with open_response(settings, route, payload, timeout=timeout) as response:
        body = response.read(8_388_609)
    if len(body) > 8_388_608:
        raise ModelError("Local server response too large")
    value = json.loads(body)
    if not isinstance(value, dict):
        raise ModelError("Invalid server response")
    return value
