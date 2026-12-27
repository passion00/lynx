from __future__ import annotations

import subprocess
import unittest
from unittest.mock import Mock, patch

from lynx_core import model_server
from lynx_core.model_http import (
    Cancellation,
    Cancelled,
    ModelError,
    inference_scope,
    request_json,
)
from lynx_core.settings import LynxSettings
from tests.local_http import server


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(model_server, "server_process", None))
        self.popen = self.enterContext(patch("lynx_core.model_server.subprocess.Popen"))
        self.settings = LynxSettings()
        self.child = self.popen.return_value
        self.child.poll.return_value = None

    def test_offline_defaults_one_slot_local_paths_and_refuse_external(self):
        command = model_server.build_server_command(self.settings)
        self.assertIn("--offline", command)
        self.assertEqual(command[command.index("--host") + 1], "127.0.0.1")
        self.assertEqual(command[command.index("-np") + 1], "1")
        self.assertIn("-hf", command)
        self.settings.model_name = "models/tiny.gguf"
        command = model_server.build_server_command(self.settings)
        self.assertTrue(command[command.index("-m") + 1].endswith("models/tiny.gguf"))
        self.assertNotIn("-hf", command)
        for host in ("example.org", "0.0.0.0", "192.0.2.9"):
            with self.assertRaises(ValueError):
                model_server.start_llama_server(LynxSettings(host=host))
        self.popen.assert_not_called()

    def test_health_requires_success_and_leaves_external_server_running(self):
        status = 404

        def health(handler, body):
            handler.respond({"status": "ok"}, status)

        with server(health) as port:
            self.settings.port = port
            self.assertFalse(model_server.is_server_running(self.settings))
            status = 200
            model_server.start_llama_server(self.settings)
            model_server.stop_llama_server()
        self.popen.assert_not_called()

    def test_early_exit_does_not_leave_dead_server_reference_or_log_prompt(self):
        self.child.poll.return_value = 1
        with (
            patch.object(model_server, "is_server_running", return_value=False),
            patch("pathlib.Path.is_file", return_value=True),
            self.assertRaises(ModelError),
        ):
            model_server.start_llama_server(self.settings)
        self.assertIsNone(model_server.server_process)
        self.assertEqual(self.popen.call_args.kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(self.popen.call_args.kwargs["stdout"], subprocess.DEVNULL)

    def test_start_timeout_reaps_our_process_and_next_attempt_succeeds(self):
        self.settings.startup_timeout = 1
        with (
            patch.object(model_server, "is_server_running", return_value=False),
            patch("pathlib.Path.is_file", return_value=True),
            patch("lynx_core.model_server.time.monotonic", side_effect=[0, 2]),
            self.assertRaises(TimeoutError),
        ):
            model_server.start_llama_server(self.settings)
        self.child.terminate.assert_called_once()
        self.assertIsNone(model_server.server_process)
        with (
            patch.object(model_server, "is_server_running", side_effect=[False, True]),
            patch("pathlib.Path.is_file", return_value=True),
        ):
            model_server.start_llama_server(self.settings)
        self.assertIs(model_server.server_process, self.child)
        self.child.wait.side_effect = [subprocess.TimeoutExpired("server", 5), 0]
        model_server.stop_llama_server()
        self.child.kill.assert_called_once()
        self.assertIsNone(model_server.server_process)

    def test_cancel_during_startup_reaps_owned_child(self):
        token = Cancellation()

        def health(*a, **kwargs):
            if self.popen.called:
                token.cancel()
            return False

        with (
            patch.object(model_server, "is_server_running", side_effect=health),
            patch("pathlib.Path.is_file", return_value=True),
            patch("lynx_core.model_server.time.sleep"),
            self.assertRaises(Cancelled),
            inference_scope(token),
        ):
            model_server.start_llama_server(self.settings)
        self.child.terminate.assert_called_once()
        self.assertIsNone(model_server.server_process)

    def test_connection_refusal_recovers_once_before_sending(self):
        recovered = Mock()
        with (
            server(lambda handler, data: handler.respond({"received": True})) as port,
            inference_scope(Cancellation(recover=recovered)),
        ):
            self.settings.port = port
            from http.client import HTTPConnection

            real = HTTPConnection.connect
            count = 0

            def connect(connection):
                nonlocal count
                count += 1
                if count in (1, 3):
                    raise ConnectionRefusedError
                real(connection)

            with patch.object(HTTPConnection, "connect", connect):
                self.assertTrue(request_json(self.settings, "/tokenize", {})["received"])
                with self.assertRaises(ConnectionRefusedError):
                    request_json(self.settings, "/tokenize", {})
        recovered.assert_called_once()

    def test_network_timeouts_clamped(self):
        settings = LynxSettings.from_dict(
            dict(request_timeout=0, startup_timeout=9999, network_timeout="bad")
        )
        self.assertEqual(
            (settings.request_timeout, settings.startup_timeout, settings.network_timeout),
            (5, 600, 10),
        )
