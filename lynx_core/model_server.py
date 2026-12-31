"""Manage only the local llama.cpp process started by this application."""

from __future__ import annotations

import http.client
import logging
import os
import re
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path

from lynx_core.model_http import CHAT_ROUTE, ModelError, check_cancelled, request_json
from lynx_core.paths import PROJECT_ROOT
from lynx_core.permission_manager import get_permission_manager
from lynx_core.profile_storage import active_session
from lynx_core.session_process import start_child
from lynx_core.settings import LynxSettings, load_settings, model_address, validate_host

LOGGER = logging.getLogger(__name__)
LLAMA_CPP_DIR = PROJECT_ROOT / "llama.cpp"
LLAMA_SERVER_BIN = LLAMA_CPP_DIR / "build" / "bin" / "llama-server"
server_process: subprocess.Popen | None = None
_lifecycle = threading.RLock()


def get_server_url(settings: LynxSettings | None = None) -> str:
    current = settings or load_settings()
    address = model_address(current.host)
    host = f"[{address}]" if ":" in address else address
    return f"http://{host}:{current.port}"


def get_chat_url(settings: LynxSettings | None = None) -> str:
    return f"{get_server_url(settings)}{CHAT_ROUTE}"


def get_model_name(settings: LynxSettings | None = None) -> str:
    return (settings or load_settings()).model_name


def build_server_command(settings: LynxSettings | None = None) -> list[str]:
    current = settings or load_settings()
    address = model_address(current.host)
    model = current.model_name
    local = model.lower().endswith(".gguf")
    if local:
        path = Path(model).expanduser()
        path = path if path.is_absolute() else PROJECT_ROOT / path
        if active_session() and not get_permission_manager().permits_asset(path, "models"):
            raise ModelError("Choose a shared model outside private profile storage.")
        model = str(path)
    elif active_session() and (not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._-]*/[a-zA-Z0-9][a-zA-Z0-9._-]*(?::[a-zA-Z0-9_.-]+)?", model
    ) or ".." in model):
        raise ModelError("Choose a GGUF file or a local cached model identifier.")
    return [
        str(LLAMA_SERVER_BIN),
        "-m" if local else "-hf",
        model,
        "--offline",
        "--host",
        address,
        "--port",
        str(current.port),
        "-c",
        str(current.context_size),
        "-ngl",
        str(current.gpu_layers),
        "-np",
        "1",
        "--cache-ram",
        "0" if active_session() else "128",
    ]


def is_server_running(settings: LynxSettings | None = None, *, timeout: float = 1) -> bool:
    try:
        result = request_json(settings or load_settings(), "/health", timeout=timeout)
        return result.get("status") == "ok"
    except (OSError, http.client.HTTPException, ModelError, ValueError):
        return False


def _start_process(current: LynxSettings, token: str) -> subprocess.Popen:
    command = build_server_command(current)
    read_fd = None
    try:
        if token:
            # A busy server may not answer /health successfully. Check the bind
            # before launching another server or trusting a subsequent response.
            family = socket.AF_INET6 if ":" in current.host else socket.AF_INET
            with socket.socket(family) as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    probe.bind((model_address(current.host), current.port))
                except OSError:
                    raise ModelError("Choose an available loopback port for this profile.") from None
            # The child reads the fresh credential once. The path names a
            # pipe, so no secret lands on disk, in argv or in the environment.
            read_fd, writer = os.pipe()
            with os.fdopen(writer, "wb") as stream:
                stream.write(token.encode("ascii") + b"\n")
            command.extend(("--api-key-file", f"/proc/self/fd/{read_fd}"))
        # Disallow inherited server flags for logging, network tools, alternate
        # credentials or caches. Preserve locations of shared offline weights.
        excluded = {
            "LLAMA_API_KEY", "LLAMA_LOG_FILE", "HF_TOKEN", "HF_ENDPOINT",
            "HUGGING_FACE_HUB_TOKEN", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
        }
        environment = {
            key: value for key, value in os.environ.items()
            if not key.startswith("LLAMA_ARG_") and key.upper() not in excluded
        }
        environment.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                           DO_NOT_TRACK="1", ORT_DISABLE_TELEMETRY="1")
        if read_fd is not None:
            return start_child(command, cwd=LLAMA_CPP_DIR, pass_fds=(read_fd,), env=environment)
        return subprocess.Popen(
            command, cwd=LLAMA_CPP_DIR,
            env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    finally:
        if read_fd is not None:
            os.close(read_fd)


def start_llama_server(settings: LynxSettings | None = None) -> None:
    """Require ownership of a healthy loopback process for an unlocked profile."""
    global server_process
    current = settings or load_settings()
    validate_host(current.host)
    with _lifecycle:
        check_cancelled()
        session = active_session()
        if is_server_running(current):
            if session and not (session.model_alive and session.model_alive(current.host, current.port)):
                raise ModelError("A profile requires its own managed llama.cpp process. Choose a free port.")
            return
        if server_process is not None:
            stop_llama_server()
        if not LLAMA_SERVER_BIN.is_file():
            raise FileNotFoundError("Build the local llama-server binary first")
        # Server stderr can contain raw prompts and model paths. Keep only
        # Lynx's own metadata-only lifecycle events.
        token = secrets.token_hex(32) if session else ""
        server_process = _start_process(current, token)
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
                    if session:
                        process = server_process
                        endpoint = (current.host, current.port)

                        def owned(host: str, port: int) -> bool:
                            return (endpoint == (host, port) and server_process is process
                                    and process.poll() is None)

                        session.model_alive = owned
                        session.model_token = token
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
        if session := active_session():
            session.model_alive = None
            session.model_token = ""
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
