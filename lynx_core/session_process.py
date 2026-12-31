"""Bind long-lived model and playback children to the lifetime of their Linux client."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from concurrent.futures import Future
from pathlib import Path


def start_child(command: list[str], *, pass_fds: tuple[int, ...], cwd: Path | None = None,
                env: dict[str, str] | None = None) -> subprocess.Popen:
    """Keep the launching thread alive even when the Qt startup worker finishes."""
    ready: Future[subprocess.Popen] = Future()

    def launch() -> None:
        # Linux sends the death signal when the creating *thread* exits. This
        # thread owns no session capability. The caller controls shutdown,
        # cancellation and reaping through the original Popen handle.
        try:
            process = subprocess.Popen(
                [sys.executable, "-I", "-S", "-B", __file__, str(os.getpid()), *command],
                pass_fds=pass_fds, cwd=cwd, stdin=subprocess.DEVNULL,
                env=dict(os.environ if env is None else env, ORT_DISABLE_TELEMETRY="1"),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except BaseException as error:
            ready.set_exception(error)
            return
        ready.set_result(process)
        try:
            os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)
        except ChildProcessError:
            pass  # The caller has already reaped this child.

    threading.Thread(target=launch, name="lynx-child", daemon=True).start()
    return ready.result()


if __name__ == "__main__":
    # Run in a fresh, isolated interpreter. preexec_fn is unsafe when the
    # desktop has other threads. exec keeps the PID, signal and approved FDs.
    import ctypes
    import signal

    parent = int(sys.argv[1])
    if (ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0)  # PR_SET_PDEATHSIG
            or os.getppid() != parent):
        # The client may have exited before we could install the signal.
        sys.exit(1)
    os.execv(sys.argv[2], sys.argv[2:])
