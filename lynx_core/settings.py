"""
settings.py

Profile settings, with explicit JSON paths for standalone fixtures.

Desktop preferences live in the session database. Model server settings require
a server restart before they apply.
"""

from __future__ import annotations

import ipaddress
import json
import math
import tempfile
from contextlib import closing
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from lynx_core.appearance import Appearance
from lynx_core.paths import DATA_DIR
from lynx_core.profile_storage import DB_ERRORS, ProfileError, active_session, in_profile_storage

SETTINGS_PATH: Path | None = None


@dataclass
class LynxSettings:
    # llama.cpp / model server settings
    model_name: str = "llmware/qwen3-4b-instruct-gguf:Q4_K_M"
    context_size: int = 4096
    gpu_layers: int = 0
    host: str = "127.0.0.1"
    port: int = 8081
    request_timeout: int = 120
    startup_timeout: int = 120
    network_timeout: int = 10

    # Chat completion settings
    temperature: float = 0.4
    max_response_tokens: int = 0  # Automatic, within the available context.

    # Internal helper model-call settings
    fact_extractor_max_tokens: int = 160

    # Local memory. The embedding service must be explicitly enabled.
    memory_top_k: int = 4
    semantic_enabled: bool = False
    embedding_endpoint: str = "http://127.0.0.1:8082/v1/embeddings"
    embedding_model: str = "local"

    # Optional local Piper text-to-speech settings
    tts_enabled: bool = False
    tts_voice_model: str = str(DATA_DIR / "voices" / "en_GB-northern_english_male-medium.onnx")
    tts_volume: float = 1.0
    tts_length_scale: float = 1.0
    tts_max_speech_chars: int = 4000

    # Presentation only. Never infer a speaker label from private memory or the OS.
    user_name: str = ""
    appearance: Appearance = field(default_factory=Appearance)
    reasoning_mode: str = "auto"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LynxSettings":
        allowed = {field.name for field in fields(cls)}
        clean_data = {key: value for key, value in data.items() if key in allowed}
        clean_data.setdefault("user_name", data.get("display_name", ""))
        settings = cls(**clean_data)
        settings.normalize()
        return settings

    def normalize(self) -> None:
        """Clamp obviously bad values so the app does not start with nonsense."""

        self.model_name = str(self.model_name).strip() or cls_default("model_name")
        self.host = str(self.host).strip() or cls_default("host")

        self.context_size = clamp_int(self.context_size, 512, 131072, 4096)
        self.gpu_layers = clamp_int(self.gpu_layers, 0, 999, 0)
        self.port = clamp_int(self.port, 1, 65535, 8081)
        self.request_timeout = clamp_int(self.request_timeout, 5, 600, 120)
        self.startup_timeout = clamp_int(self.startup_timeout, 5, 600, 120)
        self.network_timeout = clamp_int(self.network_timeout, 1, 60, 10)

        self.temperature = clamp_float(self.temperature, 0.0, 2.0, 0.4)
        self.max_response_tokens = clamp_int(self.max_response_tokens, 0, 32768, 0)
        self.fact_extractor_max_tokens = clamp_int(
            self.fact_extractor_max_tokens,
            32,
            2048,
            160,
        )
        self.memory_top_k = clamp_int(self.memory_top_k, 0, 20, 4)
        self.semantic_enabled = self.semantic_enabled is True
        self.embedding_endpoint = str(self.embedding_endpoint).strip()
        self.embedding_model = str(self.embedding_model).strip() or "local"
        self.tts_enabled = self.tts_enabled is True
        self.tts_voice_model = str(self.tts_voice_model).strip() or cls_default(
            "tts_voice_model"
        )
        self.tts_volume = clamp_float(self.tts_volume, 0.0, 2.0, 1.0)
        self.tts_length_scale = clamp_float(
            self.tts_length_scale,
            0.5,
            2.0,
            1.0,
        )
        self.tts_max_speech_chars = clamp_int(
            self.tts_max_speech_chars,
            200,
            20_000,
            4000,
        )
        name = self.user_name
        self.user_name = name.strip()[:64] if isinstance(name, str) and name.isprintable() else ""
        self.appearance = Appearance.from_value(self.appearance)
        mode = str(self.reasoning_mode).strip().lower()
        self.reasoning_mode = mode if mode in ("instant", "auto", "deep") else "auto"


def validate_host(host: str) -> None:
    if host.lower() != "localhost" and not ipaddress.ip_address(host).is_loopback:
        raise ValueError("The local model requires a loopback address")


def model_address(host: str) -> str:
    """Use the same numeric loopback for binds and requests, bypassing DNS."""
    validate_host(host)
    return "127.0.0.1" if host.lower() == "localhost" else host


def cls_default(field_name: str) -> Any:
    return getattr(LynxSettings(), field_name)


def clamp_int(value: Any, minimum: int, maximum: int, default: int) -> int:
    try:
        parsed = int(value)
    except (ValueError, TypeError, OverflowError):
        return default
    return max(minimum, min(maximum, parsed))


def clamp_float(value: Any, minimum: float, maximum: float, default: float) -> float:
    try:
        parsed = float(value)
        if not math.isfinite(parsed):
            return default
    except (ValueError, TypeError, OverflowError):
        return default
    return max(minimum, min(maximum, parsed))


def _read_settings(path: Path | None) -> dict:
    session = active_session()
    if session:
        if path is not None:
            raise ProfileError("Use the unlocked profile's settings.")
        raw = json.loads(session.read("settings", "desktop") or b"{}")
    elif path is not None and in_profile_storage(path.resolve()):
        raise ProfileError("Unlock the profile to access preferences.")
    elif path is None or not path.exists():
        return {}
    else:
        raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Expected a settings object")
    return raw


def load_settings(path: Path | None = None) -> LynxSettings:
    """Read without mutating a running application's settings or replacing malformed files."""
    try:
        return LynxSettings.from_dict(_read_settings(path or SETTINGS_PATH))
    except (*DB_ERRORS, OSError, ValueError):
        if active_session():
            raise ProfileError("Could not read private preferences.") from None
        return LynxSettings()


def save_settings(settings: LynxSettings, path: Path | None = None) -> None:
    """Replace atomically and preserve unrelated local configuration."""
    settings.normalize()
    _save_fields(path or SETTINGS_PATH, settings.to_dict())


def save_appearance(appearance: Appearance, path: Path | None = None, *,
                    wallpaper: bytes | None = None) -> None:
    """Update only desktop appearance, including when editing an older profile."""
    _save_fields(path or SETTINGS_PATH, {"appearance": asdict(Appearance.from_value(appearance))},
                 wallpaper=wallpaper)


def _save_fields(destination: Path | None, updates: dict, *, wallpaper: bytes | None = None) -> None:
    values = _read_settings(destination)
    if isinstance(values.get("appearance"), dict) and "appearance" in updates:
        updates["appearance"] = {**values["appearance"], **updates["appearance"]}
    values.update(updates)
    if session := active_session():
        try:
            with closing(session.connect()) as db, db:
                if wallpaper is not None:
                    db.execute("INSERT OR REPLACE INTO lynx_objects VALUES('appearance','custom',?)",
                               (wallpaper,))
                db.execute("INSERT OR REPLACE INTO lynx_objects VALUES('settings','desktop',?)",
                           (json.dumps(values, ensure_ascii=False).encode(),))
        except DB_ERRORS:
            raise OSError("Could not save private preferences.") from None
        return
    if destination is None:
        raise ProfileError("Unlock a profile before saving preferences.")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=destination.parent, delete=False
    ) as output:
        temporary = Path(output.name)
        try:
            json.dump(values, output, indent=2, ensure_ascii=False)
            output.write("\n")
            output.flush()
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def server_restart_required(old: LynxSettings, new: LynxSettings) -> bool:
    """Return True if changed settings require llama-server restart."""

    return any(
        [
            old.model_name != new.model_name,
            old.context_size != new.context_size,
            old.gpu_layers != new.gpu_layers,
            old.host != new.host,
            old.port != new.port,
        ]
    )
