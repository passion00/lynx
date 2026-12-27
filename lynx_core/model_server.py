"""Manage only the local llama.cpp process started by this application."""

from __future__ import annotations

import http.client
import logging
import subprocess
import threading
import time
from pathlib import Path

from lynx_core.model_http import CHAT_ROUTE, ModelError, check_cancelled, request_json
from lynx_core.paths import PROJECT_ROOT
from lynx_core.settings import LynxSettings, load_settings, validate_host

LOGGER = logging.getLogger(__name__)
LLAMA_CPP_DIR = PROJECT_ROOT / "llama.cpp"
LLAMA_SERVER_BIN = LLAMA_CPP_DIR / "build" / "bin" / "llama-server"
server_process: subprocess.Popen | None = None
_lifecycle = threading.RLock()


def get_server_url(settings: LynxSettings | None = None) -> str:
    current = settings or load_settings()
    validate_host(current.host)
    host = f"[{current.host}]" if ":" in current.host else current.host
    return f"http://{host}:{current.port}"


def get_chat_url(settings: LynxSettings | None = None) -> str:
    return f"{get_server_url(settings)}{CHAT_ROUTE}"


def get_model_name(settings: LynxSettings | None = None) -> str:
    return (settings or load_settings()).model_name


def build_server_command(settings: LynxSettings | None = None) -> list[str]:
    current = settings or load_settings()
    validate_host(current.host)
    model = current.model_name
    local = model.lower().endswith(".gguf")
    if local:
        path = Path(model).expanduser()
        model = str(path if path.is_absolute() else PROJECT_ROOT / path)
    return [
        str(LLAMA_SERVER_BIN),
        "-m" if local else "-hf",
        model,
        "--offline",
        "--host",
        current.host,
        "--port",
        str(current.port),
        "-c",
        str(current.context_size),
        "-ngl",
        str(current.gpu_layers),
        "-np",
        "1",
        "--cache-ram",
        "128",
    ]


def is_server_running(settings: LynxSettings | None = None, *, timeout: float = 1) -> bool:
    try:
        result = request_json(settings or load_settings(), "/health", timeout=timeout)
        return result.get("status") == "ok"
    except (OSError, http.client.HTTPException, ModelError, ValueError):
        return False


def start_llama_server(settings: LynxSettings | None = None) -> None:
    """Reuse a healthy loopback server. Clean up on early exit, cancellation or timeout."""
    global server_process
    current = settings or load_settings()
    validate_host(current.host)
    with _lifecycle:
        check_cancelled()
        if is_server_running(current):
            return
        if server_process is not None:
            stop_llama_server()
        if not LLAMA_SERVER_BIN.is_file():
            raise FileNotFoundError("Build the local llama-server binary first")
        # Server stderr can contain raw prompts and model paths. Keep only
        # Lynx's own metadata-only lifecycle events.
        server_process = subprocess.Popen(
            build_server_command(current),
            cwd=LLAMA_CPP_DIR,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        started = time.monotonic()
        deadline = started + current.startup_timeout
        try:
            while True:
                check_cancelled()
                code = server_process.poll()
                if code is not None:
                    raise ModelError(f"llama-server exited during startup ({code})")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Local model startup timed out")
                if is_server_running(current, timeout=min(1, remaining)):
                    LOGGER.info("Local model ready in %.2f s", time.monotonic() - started)
                    return
                time.sleep(min(0.2, remaining))
        except BaseException:
            stop_llama_server()
            raise


def stop_llama_server() -> None:
    """Leave independently started servers alone. Reap the managed child."""
    global server_process
    with _lifecycle:
        process = server_process
        if process is None:
            return
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            except ProcessLookupError:
                process.wait(timeout=5)
        server_process = None
        LOGGER.info("Managed local model stopped")
