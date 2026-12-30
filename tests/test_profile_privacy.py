"""Inspect a complete desktop process, including temporary and XDG files, with synthetic secrets."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4


def _scan(home: Path, secrets: tuple[str, ...]) -> None:
    for path in home.rglob("*"):
        if any(text in path.name for text in secrets):
            raise AssertionError("Private data in a filename")
        if not path.is_file():
            continue
        body = path.read_bytes()
        if any(text.encode(encoding) in body for text in secrets
               for encoding in ("utf-8", "utf-16-le", "utf-16-be")):
            raise AssertionError("Private data in an application file")


def _hold_children() -> None:
    """Simulate a finished startup worker and active playback, with no model or sound device."""
    import secrets
    import socket
    import threading

    from lynx_core import model_server
    from lynx_core.profiles import ProfileStore
    from lynx_core.settings import LynxSettings
    from lynx_core.text_to_speech import SubprocessAudioPlayer

    home = Path.home()
    executable = home / "fixture"
    executable.write_text(f"#!{sys.executable}\n" + """
import signal, sys
from pathlib import Path
signal.alarm(5)
if "--api-key-file" in sys.argv:
    assert len(Path(sys.argv[-1]).read_bytes().strip()) == 64
    ready = "model"
else:
    assert Path(sys.argv[-1]).read_bytes() == b"audio"
    ready = "player"
(Path.home() / ready).touch()
signal.pause()
""")
    executable.chmod(0o700)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        settings = LynxSettings(port=probe.getsockname()[1])
    session = ProfileStore().guest()

    def start() -> None:
        with (session.bound(), patch.object(model_server, "LLAMA_SERVER_BIN", executable),
              patch.object(model_server, "LLAMA_CPP_DIR", home)):
            model_server.server_process = model_server._start_process(settings, secrets.token_hex(32))

    worker = threading.Thread(target=start)
    worker.start()
    worker.join()
    with session.bound():
        player = SubprocessAudioPlayer()
        player.player_path = str(executable)
        fd = os.memfd_create("fixture")
        os.write(fd, b"audio")
        player.play(Path("/proc/self/fd") / str(fd), lambda: False)


def _reap_children() -> None:
    """Keep test orphans confined to a dedicated Linux subreaper, including on failure."""
    import ctypes

    if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):  # PR_SET_CHILD_SUBREAPER
        raise AssertionError("Could not isolate the child process fixture")
    program = "from tests.test_profile_privacy import _hold_children; _hold_children()"
    with subprocess.Popen([sys.executable, "-B", "-c", program]) as owner:
        try:
            deadline = monotonic() + 4
            while not all((Path.home() / child).exists() for child in ("model", "player")):
                if owner.poll() is not None or monotonic() > deadline:
                    raise AssertionError("Synthetic children did not start")
                sleep(0.01)
        finally:
            owner.kill()
            owner.wait()
            results = []
            while True:
                try:
                    _, status = os.waitpid(-1, 0)
                    results.append(os.waitstatus_to_exitcode(status))
                except ChildProcessError:
                    break
    if results != [-signal.SIGKILL, -signal.SIGKILL]:
        raise AssertionError("A managed child outlived the interrupted client")


def _exercise(*, interrupt: bool = False) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    from lynx_core.document_store import DocumentStore
    from lynx_core.file_tools import load_attachment_context, write_playground_file
    from lynx_core.profile_storage import active_session, protect_process
    from lynx_core.settings import LynxSettings, save_settings
    from lynx_gui import LynxMainWindow

    protect_process()
    password, marker = sys.stdin.read().split()
    home = Path.home()
    secrets = password, marker
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)

    def wait(test) -> None:
        deadline = monotonic() + 10
        while monotonic() < deadline:
            app.processEvents()
            if test():
                return
            sleep(0.005)
        raise AssertionError("Desktop did not settle")

    # The user-selected source is external. Remove just this generated fixture
    # after indexing, before scanning everything under the private home.
    project = home / "source"
    project.mkdir()
    source = project / (marker + ".txt")
    source.write_text(marker)
    with patch("lynx_gui.start_llama_server"), patch("lynx_gui.stop_llama_server"):
        window = LynxMainWindow()
        window.showFullScreen()
        window.picker.create.click()
        form = window.pages.current
        form.name.setText("Local")
        form.new.setText(password)
        form.confirm.setText(password)
        form.apply.click()
        wait(lambda: not window.busy)
        window.picker.select(window.picker.names.currentItem())
        form = window.pages.current
        form.password.setText(password)
        form.apply.click()
        wait(lambda: window.view and not window.busy and not window.view._threads)
        view, session = window.view, window.session
        view.show_chat()
        chat = view.active_conversation_id
        message = view.db.save_message(chat, "user", marker)
        view.db.save_message(chat, "assistant", marker)
        view.db.save_fact(marker, "personal", chat, message)
        view.db.save_conversation_summary(chat, marker)
        view.input_box.setText(marker)
        view.selected_file_paths.append(str(source))
        save_settings(LynxSettings(user_name=marker, tts_voice_model=str(source)))
        if marker not in load_attachment_context([str(source)]).context:
            raise AssertionError("Expected a synthetic attachment")
        if "created" not in write_playground_file(marker + ".md", marker):
            raise AssertionError("Expected a private note")
        with closing(DocumentStore()) as documents:
            collection = documents.add(marker, project)
            if documents.refresh(collection).indexed != 1:
                raise AssertionError("Expected one private index entry")
        source.unlink()
        window.store.backup(session, password, home / "snapshot.lynx")
        view.show_settings()
        app.processEvents()
        _scan(home, secrets)
        if interrupt:
            # This fixture runs in a dedicated synthetic child. Bypass every
            # cleanup handler with committed settings and private widgets live.
            os.kill(os.getpid(), signal.SIGKILL)
        window.lock_button.click()
        if window.view.isVisible():
            raise AssertionError("Lock did not hide private data immediately")
        wait(lambda: not window.busy)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if active_session() or not session.closed or not window.picker.isVisible():
            raise AssertionError("Session remained active")
        _scan(home, secrets)
        window.request_exit()
        wait(lambda: not window.isVisible())
        _scan(home, secrets)


class ProcessPrivacy(unittest.TestCase):
    def environment(self, home: Path) -> dict[str, str]:
        env = {**os.environ, "HOME": str(home), "TMPDIR": str(home), "XDG_RUNTIME_DIR": str(home),
               "LYNX_DATA_DIR": str(home / "data"), "QT_QPA_PLATFORM": "offscreen"}
        for variable in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
            env[variable] = str(home / variable)
        return env

    def test_model_and_player_stop_when_the_client_is_killed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            program = "from tests.test_profile_privacy import _reap_children; _reap_children()"
            child = subprocess.run([sys.executable, "-B", "-c", program], env=self.environment(Path(folder)),
                                   capture_output=True, timeout=20, start_new_session=True)
            self.assertEqual(child.returncode, 0, "Check lifetime of model and speech processes")

    def test_interrupted_desktop_keeps_commits_and_backup_private_and_recoverable(self) -> None:
        from lynx_core.database import LynxDatabase
        from lynx_core.profile_storage import ProfileError
        from lynx_core.profiles import ProfileStore
        from lynx_core.settings import load_settings

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        secrets = uuid4().hex, "PRIVATE" + uuid4().hex
        program = "from tests.test_profile_privacy import _exercise; _exercise(interrupt=True)"
        child = subprocess.run([sys.executable, "-B", "-c", program], env=self.environment(home),
                               input=" ".join(secrets).encode(), start_new_session=True,
                               capture_output=True, timeout=35)
        self.assertEqual(child.returncode, -signal.SIGKILL)
        self.assertFalse(any(secret.encode() in child.stdout + child.stderr for secret in secrets))
        _scan(home, secrets)
        store = ProfileStore(home / "data")
        profile, = store.list_profiles()
        with self.assertRaises(ProfileError):
            store.unlock(profile.identifier, "incorrect")
        restored = store.restore(home / "snapshot.lynx", secrets[0], "Recovered")
        for item in (profile, restored):
            with (closing(store.unlock(item.identifier, secrets[0])) as session, session.bound(),
                  closing(LynxDatabase()) as db):
                self.assertTrue(db.search_conversations(secrets[1]))
                self.assertTrue(load_settings().user_name == secrets[1])
                self.assertTrue(session.read("playground", secrets[1] + ".md") == secrets[1].encode())
        _scan(home, secrets)

    def test_no_private_artifacts_in_home_temporary_output_or_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            env = self.environment(home)
            secrets = (uuid4().hex, "PRIVATE" + uuid4().hex)
            program = "from tests.test_profile_privacy import _exercise; _exercise()"
            for command, data in ((["-c", program], " ".join(secrets).encode()),
                                  (["lynx.py"], b"1\nq\n")):
                child = subprocess.run([sys.executable, "-B", *command], env=env, input=data,
                                       start_new_session=True, capture_output=True, timeout=35)
                self.assertFalse(any(secret.encode() in child.stdout + child.stderr for secret in secrets))
                self.assertEqual(child.returncode, 0, "Private desktop or terminal process failed")
                _scan(home, secrets)
                if command == ["lynx.py"]:
                    self.assertIn(b"private terminal is required", child.stdout)
                    self.assertNotIn(b"controller started", child.stdout)

            from lynx_core.database import LynxDatabase
            from lynx_core.profiles import ProfileStore

            store = ProfileStore(home / "data")
            profile, = store.list_profiles()
            with (closing(store.unlock(profile.identifier, secrets[0])) as session, session.bound(),
                  closing(LynxDatabase()) as db):
                self.assertTrue(db.search_conversations(secrets[1]))
            _scan(home, secrets)
