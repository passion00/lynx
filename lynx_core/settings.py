"""
settings.py

Persistent Lynx settings stored in ~/lynx/data/settings.json.

These settings are intentionally simple and human-editable. The GUI can change
most of them. Model-server settings require a server restart before they apply.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import json
from pathlib import Path
from typing import Any


SETTINGS_PATH = Path.home() / "lynx" / "data" / "settings.json"


@dataclass
class LynxSettings:
    # llama.cpp / model server settings
    model_name: str = "llmware/qwen3-4b-instruct-gguf:Q4_K_M"
    context_size: int = 4096
    gpu_layers: int = 0
    host: str = "127.0.0.1"
    port: int = 8081

    # Chat completion settings
    temperature: float = 0.4
    max_response_tokens: int = 0  # 0 means do not send max_tokens

    # Internal helper model-call settings
    fact_extractor_max_tokens: int = 160

    # Optional local Piper text-to-speech settings
    tts_enabled: bool = False
    tts_voice_model: str = (
        "~/lynx/data/voices/en_GB-northern_english_male-medium.onnx"
    )
    tts_volume: float = 1.0
    tts_length_scale: float = 1.0
    tts_max_speech_chars: int = 4000

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LynxSettings":
        allowed = {field.name for field in fields(cls)}
        clean_data = {key: value for key, value in data.items() if key in allowed}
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

        self.temperature = clamp_float(self.temperature, 0.0, 2.0, 0.4)
        self.max_response_tokens = clamp_int(self.max_response_tokens, 0, 32768, 0)
        self.fact_extractor_max_tokens = clamp_int(
            self.fact_extractor_max_tokens,
            32,
            2048,
            160,
        )
        self.tts_enabled = bool(self.tts_enabled)
        self.tts_voice_model = (
            str(self.tts_voice_model).strip()
            or cls_default("tts_voice_model")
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


def cls_default(field_name: str) -> Any:
    return getattr(LynxSettings(), field_name)


def clamp_int(value: Any, minimum: int, maximum: int, default: int) -> int:
    try:
        parsed = int(value)
    except Exception:
        return default
    return max(minimum, min(maximum, parsed))


def clamp_float(value: Any, minimum: float, maximum: float, default: float) -> float:
    try:
        parsed = float(value)
    except Exception:
        return default
    return max(minimum, min(maximum, parsed))


def load_settings(path: Path | None = None) -> LynxSettings:
    """Load settings from disk, creating the file with defaults if needed."""

    settings_path = path or SETTINGS_PATH

    if not settings_path.exists():
        settings = LynxSettings()
        save_settings(settings, settings_path)
        return settings

    try:
        raw_data = json.loads(settings_path.read_text(encoding="utf-8"))
    except Exception:
        settings = LynxSettings()
        save_settings(settings, settings_path)
        return settings

    if not isinstance(raw_data, dict):
        settings = LynxSettings()
        save_settings(settings, settings_path)
        return settings

    settings = LynxSettings.from_dict(raw_data)
    save_settings(settings, settings_path)
    return settings


def save_settings(settings: LynxSettings, path: Path | None = None) -> None:
    """Save settings to disk."""

    settings.normalize()
    settings_path = path or SETTINGS_PATH
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(
        json.dumps(settings.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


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
