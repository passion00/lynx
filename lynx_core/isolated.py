"""Run a fixed local parser with bounded pipes. No shell, filenames or pickle."""

from __future__ import annotations

import json
import os
import selectors
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from time import monotonic

from lynx_core.model_http import Cancellation
from lynx_core.turn_types import FailureKind, TurnFailure

MAX_BYTES = 10 * 1024 * 1024
MAX_MATH_BYTES = 16_384
DOCUMENT_TYPES = frozenset({"txt", "md", "pdf", "docx"})
_ENTRY = Path(__file__).with_name("_worker.py")
_WORKER_ENV = (
    "HOME", "LYNX_DATA_DIR", "LANG", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
    "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "XDG_DATA_HOME",
)


def _exchange(
    child: subprocess.Popen,
    data: bytes,
    bound: int,
    check: Callable[[], None],
) -> bytearray:
    """Keep Stop responsive during both a large input write and a partial result."""
    output = bytearray()
    pending = memoryview(data)
    with selectors.DefaultSelector() as ready:
        ready.register(child.stdout, selectors.EVENT_READ)
        if pending:
            ready.register(child.stdin, selectors.EVENT_WRITE)
        else:
            child.stdin.close()
        while ready.get_map():
            check()
            for key, event in ready.select(0.05):
                if event == selectors.EVENT_WRITE:
                    try:
                        written = os.write(key.fd, pending[:4096])
                        pending = pending[written:]
                    except BrokenPipeError:
                        pending = pending[:0]
                    if not pending:
                        ready.unregister(key.fd)
                        child.stdin.close()
                else:
                    block = os.read(key.fd, 65536)
                    if not block:
                        ready.unregister(key.fd)
                    output.extend(block)
                    if len(output) > bound:
                        raise TurnFailure(FailureKind.LIMIT, "Worker output limit reached.")
    while child.poll() is None:
        check()
        try:
            child.wait(timeout=0.05)
        except subprocess.TimeoutExpired:
            pass
    return output


def run_isolated(
    task: str,
    data: bytes,
    cancel: Cancellation,
    *,
    timeout: float = 10.0,
    still_current: Callable[[], None] | None = None,
) -> dict:
    if task not in DOCUMENT_TYPES and task != "math":
        raise TurnFailure(FailureKind.UNSUPPORTED, "Unsupported operation.")
    if len(data) > (MAX_MATH_BYTES if task == "math" else MAX_BYTES):
        raise TurnFailure(FailureKind.LIMIT, "Input exceeds the worker limit.")
    deadline = monotonic() + timeout

    def check() -> None:
        cancel.check()
        if monotonic() >= deadline:
            raise TurnFailure(FailureKind.TIMEOUT, "Local operation timed out. Try a smaller input.")
        if still_current:
            still_current()

    check()
    try:
        with subprocess.Popen(
            [sys.executable, "-I", "-B", str(_ENTRY), task],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**{key: os.environ[key] for key in _WORKER_ENV if key in os.environ},
                 "ORT_DISABLE_TELEMETRY": "1"},
        ) as child:
            try:
                raw = _exchange(child, data, MAX_MATH_BYTES if task == "math" else MAX_BYTES, check)
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
            check()
            if child.returncode in (-signal.SIGXCPU, -signal.SIGKILL):
                raise TurnFailure(FailureKind.LIMIT, "Worker resource limit reached.")
            if child.returncode:
                raise TurnFailure(FailureKind.WORKER, "Local worker exited without a result.")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError
        if "failure" in result:
            raise TurnFailure(FailureKind(result["failure"]), result["message"])
        return result
    except TimeoutError:
        raise
    except (OSError, ValueError, KeyError, RecursionError, TypeError) as error:
        raise TurnFailure(FailureKind.WORKER, "Could not run the local worker.") from error
