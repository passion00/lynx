"""
model_server.py

Start/stop control for Lynx's local llama.cpp server.

This version reads persistent settings from lynx_core/settings.py so the GUI can
change model name, context size, GPU layers, host, and port.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import time
from typing import TextIO

import requests

from lynx_core.settings import LynxSettings, load_settings


LLAMA_CPP_DIR = Path.home() / "lynx" / "llama.cpp"
LLAMA_SERVER_BIN = LLAMA_CPP_DIR / "build" / "bin" / "llama-server"
LOG_PATH = Path.home() / "lynx" / "llama_server.log"

# Legacy constants for old modules. New code should prefer get_chat_url() and
# get_model_name() because these reflect current settings dynamically.
_initial_settings = load_settings()
HOST = _initial_settings.host
PORT = _initial_settings.port
SERVER_URL = f"http://{HOST}:{PORT}"
CHAT_URL = f"{SERVER_URL}/v1/chat/completions"
MODEL_NAME = _initial_settings.model_name

server_process: subprocess.Popen | None = None
server_log_file: TextIO | None = None


def get_server_url(settings: LynxSettings | None = None) -> str:
    current = settings or load_settings()
    return f"http://{current.host}:{current.port}"


def get_chat_url(settings: LynxSettings | None = None) -> str:
    return f"{get_server_url(settings)}/v1/chat/completions"


def get_model_name(settings: LynxSettings | None = None) -> str:
    current = settings or load_settings()
    return current.model_name


def build_server_command(settings: LynxSettings | None = None) -> list[str]:
    current = settings or load_settings()

    return [
        str(LLAMA_SERVER_BIN),
        "-hf",
        current.model_name,
        "--host",
        current.host,
        "--port",
        str(current.port),
        "-c",
        str(current.context_size),
        "-ngl",
        str(current.gpu_layers),
    ]


def is_server_running(settings: LynxSettings | None = None) -> bool:
    try:
        response = requests.get(f"{get_server_url(settings)}/health", timeout=2)
        return response.status_code < 500
    except requests.RequestException:
        return False


def start_llama_server() -> None:
    """
    Start llama-server if it is not already responding.

    This waits until /health is reachable. If the process exits during startup,
    it raises an error and points the user to ~/lynx/llama_server.log.
    """

    global server_process, server_log_file

    settings = load_settings()

    if is_server_running(settings):
        return

    if not LLAMA_SERVER_BIN.exists():
        raise FileNotFoundError(f"llama-server binary not found: {LLAMA_SERVER_BIN}")

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    server_log_file = LOG_PATH.open("a", encoding="utf-8")
    server_log_file.write("\n\n=== Starting Lynx llama-server ===\n")
    server_log_file.write("Command: " + " ".join(build_server_command(settings)) + "\n")
    server_log_file.flush()

    server_process = subprocess.Popen(
        build_server_command(settings),
        cwd=str(LLAMA_CPP_DIR),
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )

    last_notice = 0.0

    while True:
        if is_server_running(settings):
            return

        if server_process.poll() is not None:
            raise RuntimeError(
                "llama-server exited before becoming ready. "
                f"Check the log: {LOG_PATH}"
            )

        now = time.monotonic()
        if now - last_notice > 30:
            print("Waiting for llama-server to become ready...")
            last_notice = now

        time.sleep(1)


def stop_llama_server() -> None:
    """Stop llama-server if this Python process started it."""

    global server_process, server_log_file

    if server_process is not None and server_process.poll() is None:
        server_process.terminate()
        try:
            server_process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server_process.kill()
            server_process.wait(timeout=10)

    server_process = None

    if server_log_file is not None:
        try:
            server_log_file.write("\n=== Lynx llama-server stopped ===\n")
            server_log_file.flush()
            server_log_file.close()
        except Exception:
            pass
        server_log_file = None
