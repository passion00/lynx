"""The default desktop dependencies need no network, voice or model."""

from __future__ import annotations

import builtins
import os
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lynx_core import isolated, model_server
from lynx_core.model_http import Cancellation, request_json
from lynx_core.semantic_memory import LocalEmbeddings
from lynx_core.session_process import start_child
from lynx_core.settings import LynxSettings
from lynx_core.text_to_speech import PiperSynthesizer, find_installed_voice_models
from lynx_core.wikipedia_tool import extract_wikipedia_query
from tests.local_http import server


_SPEECH_PROBE = """
import importlib
import os
import sys
import time
import unittest
from pathlib import Path

check = unittest.TestCase()
key = "ORT_DISABLE_TELEMETRY"
check.assertEqual(os.environ.get(key, "absent"), sys.argv[2])
native = {"onnxruntime", "piper"}
check.assertTrue(native.isdisjoint(sys.modules))
imports = []

def observe(event, args):
    if event == "import" and args[0].partition(".")[0] in native:
        imports.append((args[0], os.environ.get(key)))

sys.addaudithook(observe)
importlib.import_module(sys.argv[1])
check.assertEqual(os.environ.get(key), "1")
from lynx_core.text_to_speech import PiperSynthesizer, find_installed_voice_models

home = Path.home()
empty = home / "empty.onnx"
empty.touch()
empty.with_suffix(".onnx.json").write_text("{}")
synth = PiperSynthesizer(empty)
check.assertEqual(find_installed_voice_models(voice_directory=home), [str(empty)])
check.assertIsNone(synth.availability_error())
check.assertFalse(imports)
check.assertTrue(native.isdisjoint(sys.modules))

# Change the setting again after startup. Even a failing configuration
# should exercise both real libraries under the pre-import policy.
os.environ[key] = "0"
with check.assertRaises((KeyError, ValueError, TypeError, RuntimeError, OSError)):
    synth.initialize()
check.assertIsNone(synth._voice)
check.assertEqual(os.environ[key], "1")
check.assertEqual({flag for _, flag in imports}, {"1"})
check.assertEqual(imports[0][0], "onnxruntime")
check.assertIn("onnxruntime.capi.onnxruntime_pybind11_state", sys.modules)
check.assertTrue(callable(sys.modules["onnxruntime"].disable_telemetry_events))
check.assertTrue(callable(sys.modules["piper"].PiperVoice.load))
time.sleep(1)
# Runtime shutdown may remove a session file. Inspect it before exit too.
for item in home.rglob("*"):
    name = item.name.casefold()
    check.assertNotIn(name, {".onnxruntime", "deviceid", "onnxruntime.db"})
    check.assertFalse(name.startswith("onnxruntime.db-") or name.endswith(".ses"))
"""


class OfflineDefaults(unittest.TestCase):
    def test_042_real_speech_startup_discovery_and_failed_initialization(self):
        for entry in ("lynx", "lynx_gui", "lynx_core.text_to_speech"):
            for initial in ("absent", "0"):
                with self.subTest(entry=entry, initial=initial), TemporaryDirectory() as folder:
                    home = Path(folder).resolve()
                    env = dict(os.environ, HOME=str(home), TMPDIR=str(home), QT_QPA_PLATFORM="offscreen",
                               LYNX_DATA_DIR=str(home / "data"), XDG_RUNTIME_DIR=str(home))
                    for name in ("CACHE", "CONFIG", "STATE", "DATA"):
                        env[f"XDG_{name}_HOME"] = str(home / name.lower())
                    env.pop("ORT_DISABLE_TELEMETRY", None)
                    if initial != "absent":
                        env["ORT_DISABLE_TELEMETRY"] = initial
                    subprocess.run(
                        [sys.executable, "-B", "-c", _SPEECH_PROBE, entry, initial],
                        cwd=Path(__file__).resolve().parents[1], env=env, stdin=subprocess.DEVNULL,
                        timeout=45, check=True,
                    )
                    names = {item.name.casefold() for item in home.rglob("*")}
                    self.assertTrue(names.isdisjoint({".onnxruntime", "deviceid", "onnxruntime.db", ".ses"}))
                    self.assertFalse(any(n.startswith("onnxruntime.db-") or n.endswith(".ses") for n in names))

    def test_042_children_override_conflicting_runtime_policy(self):
        with patch.dict(os.environ, ORT_DISABLE_TELEMETRY="0"):
            with patch.object(model_server.subprocess, "Popen") as launch:
                model_server._start_process(LynxSettings(), "")
                self.assertEqual(launch.call_args.kwargs["env"]["ORT_DISABLE_TELEMETRY"], "1")
            with (patch.object(isolated.subprocess, "Popen") as launch,
                  patch.object(isolated, "_exchange", return_value=b"{}")):
                launch.return_value.__enter__.return_value.returncode = 0
                isolated.run_isolated("txt", b"", Cancellation())
                self.assertEqual(launch.call_args.kwargs["env"]["ORT_DISABLE_TELEMETRY"], "1")
            check = "import os, sys; sys.exit(os.environ.get('ORT_DISABLE_TELEMETRY') != '1')"
            with start_child([sys.executable, "-B", "-S", "-c", check], pass_fds=()) as child:
                self.assertEqual(child.wait(timeout=10), 0)
            self.assertEqual(os.environ["ORT_DISABLE_TELEMETRY"], "0")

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
