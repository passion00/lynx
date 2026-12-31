"""The default desktop dependencies need no network, voice or model."""

from __future__ import annotations

import builtins
import os
import socket
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lynx_core import model_server
from lynx_core.model_http import request_json
from lynx_core.semantic_memory import LocalEmbeddings
from lynx_core.settings import LynxSettings
from lynx_core.text_to_speech import PiperSynthesizer, find_installed_voice_models
from lynx_core.wikipedia_tool import extract_wikipedia_query
from tests.local_http import server


class OfflineDefaults(unittest.TestCase):
    def test_041_discovery_and_default_settings_need_no_runtime_or_network(self):
        real_import = builtins.__import__

        def guarded(name, *args, **kwargs):
            if name.split(".")[0] in {"onnxruntime", "piper"}:
                self.fail("Discovery must not initialize a speech runtime")
            return real_import(name, *args, **kwargs)

        with (
            TemporaryDirectory() as directory,
            patch("builtins.__import__", guarded),
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS")) as dns,
            patch("socket.socket.connect", side_effect=AssertionError("Unexpected connection")) as connect,
            patch("requests.Session.send", side_effect=AssertionError("Unexpected HTTP")) as send,
        ):
            settings = LynxSettings()
            self.assertFalse(settings.tts_enabled)
            self.assertFalse(settings.semantic_enabled)
            self.assertFalse(extract_wikipedia_query("My note mentions wiki: planets"))
            self.assertEqual(LocalEmbeddings(settings).scores(None, "synthetic"), {})
            path = Path(directory) / "synthetic.onnx"
            path.touch()
            Path(str(path) + ".json").write_text("{}")
            self.assertEqual(find_installed_voice_models(voice_directory=directory), [str(path)])
            self.assertIsNone(PiperSynthesizer(path).availability_error())
            dns.assert_not_called()
            connect.assert_not_called()
            send.assert_not_called()

    def test_041_telemetry_opt_out_before_loading_an_enabled_voice(self):
        calls = []
        runtime = Mock()
        runtime.disable_telemetry_events.side_effect = lambda: calls.append("disable")
        voice = Mock()
        voice.load.side_effect = lambda *a, **kw: calls.append("load") or Mock()
        real_import = builtins.__import__

        def dependency(name, *args, **kwargs):
            if name == "onnxruntime":
                return runtime
            if name == "piper":
                calls.append("piper")
                return SimpleNamespace(PiperVoice=voice)
            if name == "piper.config":
                return SimpleNamespace(SynthesisConfig=Mock())
            return real_import(name, *args, **kwargs)

        synth = PiperSynthesizer("synthetic.onnx")
        with (
            patch("builtins.__import__", dependency),
            patch.object(synth, "availability_error", return_value=None),
        ):
            synth.initialize()
            synth.initialize()
            self.assertEqual(calls, ["disable", "piper", "load"])
            synth.shutdown()
            runtime.disable_telemetry_events.side_effect = RuntimeError("unavailable")
            with self.assertRaises(RuntimeError):
                synth.initialize()
            voice.load.assert_called_once()

    def test_041_managed_model_defaults_override_inherited_network_options(self):
        with (
            patch.dict(os.environ, {
                "LLAMA_ARG_OFFLINE": "false", "LLAMA_ARG_HOST": "0.0.0.0",
                "HF_HUB_OFFLINE": "0", "HF_HUB_DISABLE_TELEMETRY": "0",
                "HF_TOKEN": "fixture", "HF_HOME": "/synthetic/cache",
                "HF_ENDPOINT": "https://example.invalid", "http_proxy": "http://example.invalid",
            }),
            patch.object(model_server.subprocess, "Popen") as start,
        ):
            model_server._start_process(LynxSettings(), "")
            command = start.call_args.args[0]
            self.assertIn("--offline", command)
            self.assertEqual(command[command.index("--host") + 1], "127.0.0.1")
            env = start.call_args.kwargs["env"]
            self.assertEqual(env["HF_HUB_OFFLINE"], "1")
            self.assertEqual(env["HF_HUB_DISABLE_TELEMETRY"], "1")
            self.assertEqual(env["HF_HOME"], "/synthetic/cache")
            for key in ("LLAMA_ARG_OFFLINE", "LLAMA_ARG_HOST", "HF_TOKEN", "HF_ENDPOINT", "http_proxy"):
                self.assertNotIn(key, env)

    def test_041_loopback_mocks_use_no_hostname_lookup_or_proxy(self):
        original = socket.getaddrinfo
        addresses = []

        def numeric(host, *args, **kwargs):
            addresses.append(host)
            self.assertEqual(host, "127.0.0.1")
            return original(host, *args, **kwargs)

        def respond(handler, body):
            if body is None:
                handler.respond({"status": "ok"})
            else:
                handler.respond({"data": [{"index": 0, "embedding": [1, 0]}]})

        with (
            patch.dict(os.environ, HTTP_PROXY="http://example.invalid", NO_PROXY=""),
            patch("socket.getfqdn", side_effect=AssertionError("Unexpected reverse DNS")),
            patch("socket.getaddrinfo", numeric),
            server(respond) as port,
        ):
            settings = LynxSettings(host="localhost", port=port, semantic_enabled=True)
            settings.embedding_endpoint = f"http://127.0.0.1:{port}/v1/embeddings"
            self.assertEqual(request_json(settings, "/health"), {"status": "ok"})
            self.assertEqual(LocalEmbeddings(settings)._embed(["sample"]), [(1.0, 0.0)])
            self.assertEqual(addresses, ["127.0.0.1", "127.0.0.1"])
