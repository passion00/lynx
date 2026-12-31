"""Optional local text-to-speech output for Lynx."""

from __future__ import annotations

import importlib.util
import os
import queue
import re
import shutil
import subprocess
import threading
import wave
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from itertools import chain
from pathlib import Path
from typing import Protocol

from lynx_core.paths import DATA_DIR
from lynx_core.permission_manager import get_permission_manager
from lynx_core.profile_storage import active_session, session_worker
from lynx_core.session_process import start_child
from lynx_core.text_normalization import normalize_display_text


DEFAULT_MAX_SPEECH_CHARS = 4_000
CODE_BLOCK_OMITTED = "Code block omitted."
DEFAULT_VOICE_DIRECTORY = DATA_DIR / "voices"


def find_installed_voice_models(
    configured_model: str | Path | None = None,
    *,
    voice_directory: str | Path = DEFAULT_VOICE_DIRECTORY,
) -> list[str]:
    """List complete local Piper voice pairs, retaining the configured path."""

    models: list[str] = []
    seen: set[Path] = set()

    def add_model(model: str | Path) -> None:
        try:
            path = Path(model).expanduser()
            identity = path.resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            return
        if identity in seen:
            return
        seen.add(identity)
        # Use the resolved path only for identity. Keep the configured
        # spelling (including ~) and the paths returned by directory discovery.
        models.append(str(model))

    if configured_model:
        add_model(configured_model)

    directory = Path(voice_directory).expanduser()
    if (not active_session() or get_permission_manager().permits_asset(directory, "voices")) and directory.is_dir():
        for model_path in sorted(directory.glob("*.onnx")):
            if Path(str(model_path) + ".json").is_file():
                add_model(model_path)
    return models


def normalize_text_for_speech(
    text: str,
    *,
    max_chars: int = DEFAULT_MAX_SPEECH_CHARS,
) -> str:
    """Derive bounded spoken prose without changing the visible response."""

    speech = normalize_display_text(text)
    speech = re.sub(
        r"```[^\n]*\n.*?```",
        f"\n{CODE_BLOCK_OMITTED}\n",
        speech,
        flags=re.DOTALL,
    )
    speech = re.sub(r"```.*?```", f" {CODE_BLOCK_OMITTED} ", speech, flags=re.DOTALL)
    speech = re.sub(r"```.*$", f" {CODE_BLOCK_OMITTED} ", speech, flags=re.DOTALL)
    speech = re.sub(r"^\s{0,3}#{1,6}\s+", "", speech, flags=re.MULTILINE)
    speech = re.sub(r"^\s*[-*+]\s+", ". ", speech, flags=re.MULTILINE)
    speech = re.sub(r"^\s*\d+[.)]\s+", ". ", speech, flags=re.MULTILINE)
    speech = re.sub(r"!\[([^]]*)\]\([^)]*\)", r"\1", speech)
    speech = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", speech)
    speech = re.sub(r"https?://\S+", "link", speech)
    speech = re.sub(r"`([^`]+)`", r"\1", speech)
    speech = re.sub(r"[*_~>|]", " ", speech)
    speech = re.sub(r"(?<=\d)\.(?=\d)", " point ", speech)
    speech = re.sub(r"(?<=\d):(?=\d)", " port ", speech)
    speech = " ".join(speech.split()).strip()

    if len(speech) <= max_chars:
        return speech
    suffix = ". Response shortened for speech."
    prefix = speech[: max(1, max_chars - len(suffix)) + 1]
    if " " not in prefix:
        return ""
    return prefix.rsplit(" ", 1)[0].rstrip() + suffix


class SpeechSynthesizer(Protocol):
    def availability_error(self) -> str | None: ...

    def initialize(self) -> None: ...

    def synthesize(
        self,
        text: str,
        output_path: Path,
        *,
        volume: float,
        length_scale: float,
    ) -> None: ...

    def shutdown(self) -> None: ...


class AudioPlayer(Protocol):
    def availability_error(self) -> str | None: ...

    def play(self, audio_path: Path, cancelled: Callable[[], bool]) -> None: ...

    def stop(self) -> None: ...


class PiperSynthesizer:
    """Thin adapter around the current OHF Piper Python package."""

    def __init__(self, voice_model_path: str | Path):
        try:
            self.voice_model_path = Path(voice_model_path).expanduser()
        except RuntimeError:
            self.voice_model_path = Path()
        self.voice_config_path = Path(str(self.voice_model_path) + ".json")
        self._voice = None
        self._synthesis_config = None

    def availability_error(self) -> str | None:
        if importlib.util.find_spec("piper") is None:
            return "piper-tts is not installed in the Lynx virtual environment"
        if active_session():
            manager = get_permission_manager()
            if self.voice_model_path.suffix.lower() != ".onnx" or not all(
                manager.permits_asset(path, "voices")
                for path in (self.voice_model_path, self.voice_config_path)
            ):
                return "Choose a shared ONNX voice outside private profile storage."
        if not self.voice_model_path.is_file():
            return "Piper voice model not found."
        if not self.voice_config_path.is_file():
            return "Piper voice configuration not found."
        return None

    def initialize(self) -> None:
        # Reassert the startup policy if an embedding host changed the
        # environment between discovery and the first actual voice request.
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        error = self.availability_error()
        if error:
            raise RuntimeError(error)
        if self._voice is None:
            # Keep both native libraries out of discovery and disabled sessions.
            # Also disable events through the runtime API before Piper loads.
            import onnxruntime

            disable = getattr(onnxruntime, "disable_telemetry_events", None)
            if not callable(disable):
                raise RuntimeError("Speech runtime telemetry control unavailable.")
            disable()
            from piper import PiperVoice
            from piper.config import SynthesisConfig

            self._voice = PiperVoice.load(
                self.voice_model_path,
                config_path=self.voice_config_path,
            )
            self._synthesis_config = SynthesisConfig

    def synthesize(
        self,
        text: str,
        output_path: Path,
        *,
        volume: float,
        length_scale: float,
        cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self.initialize()
        synthesis_config = self._synthesis_config(
            volume=volume,
            length_scale=length_scale,
        )
        if cancelled and cancelled():
            return
        # Piper yields a chunk per sentence. Stop before requesting another
        # sentence when the voice is stopped, superseded or shutting down.
        chunks = iter(self._voice.synthesize(text, syn_config=synthesis_config))
        first = next(chunks, None)
        if first is None:
            raise RuntimeError("Piper produced no audio")
        with wave.open(str(output_path), "wb") as wav_file:
            wav_file.setnchannels(first.sample_channels)
            wav_file.setsampwidth(first.sample_width)
            wav_file.setframerate(first.sample_rate)
            for chunk in chain((first,), chunks):
                if cancelled and cancelled():
                    return
                wav_file.writeframes(chunk.audio_int16_bytes)

    def shutdown(self) -> None:
        self._voice = None
        self._synthesis_config = None


class SubprocessAudioPlayer:
    """Play WAV files through an available local Debian audio command."""

    PLAYER_COMMANDS = ("pw-play", "paplay", "aplay")

    def __init__(self):
        self.player_path = next(
            (shutil.which(command) for command in self.PLAYER_COMMANDS if shutil.which(command)),
            None,
        )
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None

    def availability_error(self) -> str | None:
        if self.player_path is None:
            return "no supported audio player found (pw-play, paplay, or aplay)"
        return None

    def play(self, audio_path: Path, cancelled: Callable[[], bool]) -> None:
        error = self.availability_error()
        if error:
            raise RuntimeError(error)
        process = start_child(
            [self.player_path, str(audio_path)],
            pass_fds=(int(audio_path.name),) if audio_path.parent == Path("/proc/self/fd") else (),
        )
        with self._lock:
            self._process = process
        try:
            while process.poll() is None:
                if cancelled():
                    self.stop()
                    try:
                        process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=1)
                    return
                try:
                    process.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass
            if process.returncode:
                raise RuntimeError("The audio player could not play this reply.")
        finally:
            with self._lock:
                if self._process is process:
                    self._process = None

    def stop(self) -> None:
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            process.terminate()


@dataclass(frozen=True)
class SpeechRequest:
    generation: int
    text: str


class TextToSpeechService:
    """A single, non-blocking latest-response-wins speech pipeline."""

    def __init__(
        self,
        voice_model_path: str | Path,
        *,
        volume: float = 1.0,
        length_scale: float = 1.0,
        max_speech_chars: int = DEFAULT_MAX_SPEECH_CHARS,
        synthesizer: SpeechSynthesizer | None = None,
        audio_player: AudioPlayer | None = None,
        error_callback: Callable[[str], None] | None = None,
    ):
        self.session = active_session()
        self.volume = volume
        self.length_scale = length_scale
        self.max_speech_chars = max_speech_chars
        self.synthesizer = synthesizer or PiperSynthesizer(voice_model_path)
        self.audio_player = audio_player or SubprocessAudioPlayer()
        self.error_callback = error_callback
        self._queue: queue.Queue[SpeechRequest | None] = queue.Queue(maxsize=1)
        self._lock = threading.Lock()
        self._generation = 0
        self._thread: threading.Thread | None = None
        self._shutdown = False

    def availability_error(self) -> str | None:
        return self.synthesizer.availability_error() or self.audio_player.availability_error()

    def is_available(self) -> bool:
        return self.availability_error() is None

    def initialize(self) -> None:
        """Validate eagerly; model loading remains on the speech worker."""

        error = self.availability_error()
        if error:
            raise RuntimeError(error)

    def speak(self, text: str) -> bool:
        speech_text = normalize_text_for_speech(
            text,
            max_chars=self.max_speech_chars,
        )
        if not speech_text:
            return False
        with self._lock:
            if self._shutdown:
                return False
            self._generation += 1
            request = SpeechRequest(self._generation, speech_text)
            self.audio_player.stop()
            self._discard_queued_request()
            self._queue.put_nowait(request)
            self._ensure_worker()
        return True

    def stop(self) -> None:
        with self._lock:
            if self._shutdown:
                return
            self._generation += 1
            self._discard_queued_request()
            self.audio_player.stop()

    def shutdown(self) -> None:
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            self._discard_queued_request()
            self._queue.put_nowait(None)
            self.audio_player.stop()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join()
        if thread is None:
            self.synthesizer.shutdown()

    def _ensure_worker(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._run,
                name="lynx-tts",
                daemon=True,
            )
            self._thread.start()

    def _discard_queued_request(self) -> None:
        try:
            self._queue.get_nowait()
        except queue.Empty:
            pass

    def _is_cancelled(self, generation: int) -> bool:
        with self._lock:
            return self._shutdown or generation != self._generation

    @session_worker
    def _run(self) -> None:
        try:
            self._process_queue()
        finally:
            self.synthesizer.shutdown()

    def _process_queue(self) -> None:
        while True:
            request = self._queue.get()
            if request is None:
                return
            descriptor = None
            try:
                if self._is_cancelled(request.generation):
                    continue
                # Only the chosen player inherits this anonymous file. Even
                # forced termination cannot leave a WAV on the filesystem.
                descriptor = os.memfd_create("lynx-audio", os.MFD_CLOEXEC)
                audio_path = Path("/proc/self/fd") / str(descriptor)
                cancelled = partial(self._is_cancelled, request.generation)
                synthesize = self.synthesizer.synthesize
                if isinstance(self.synthesizer, PiperSynthesizer):
                    synthesize = partial(synthesize, cancelled=cancelled)
                synthesize(
                    request.text,
                    audio_path,
                    volume=self.volume,
                    length_scale=self.length_scale,
                )
                if not cancelled():
                    self.audio_player.play(audio_path, cancelled)
            except Exception:
                if not self._is_cancelled(request.generation):
                    self._report_error("Check the selected voice and audio player.")
            finally:
                if descriptor is not None:
                    os.close(descriptor)

    def _report_error(self, message: str) -> None:
        if self.error_callback is not None:
            self.error_callback(f"Voice output unavailable: {message}")
