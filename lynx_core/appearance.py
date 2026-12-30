"""Desktop defaults shared by the renderer and the appearance editor."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

from lynx_core.paths import DATA_DIR, PROJECT_ROOT

ASSETS = PROJECT_ROOT / "assets"
BUNDLED = ASSETS / "cold-signal.png"
CUSTOM_WALLPAPER = Path("lynx-custom-wallpaper")
PRIVATE_WALLPAPER = Path("lynx-profile-wallpaper")
ACCENT = "#36E5F6"


def readable_accent(value: object) -> bool:
    """Require an opaque RGB color with strong contrast against the dark ink."""
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return False

    def linear(start: int) -> float:
        channel = int(value[start : start + 2], 16) / 255
        if channel <= 0.04045:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    return 0.2126 * linear(1) + 0.7152 * linear(3) + 0.0722 * linear(5) >= 0.21


@dataclass(frozen=True)
class Appearance:
    display_font: str = ""
    chat_font: str = ""
    font_scale: int = 100
    wallpaper: str = ""
    home_opacity: int = 65
    chat_opacity: int = 20
    accent: str = ACCENT
    reduced_motion: bool = False

    @classmethod
    def from_value(cls, value: object) -> Appearance:
        """Validate untrusted JSON without importing Qt into the terminal client."""
        if isinstance(value, cls):
            value = asdict(value)
        if not isinstance(value, dict):
            return cls()

        def text(key: str, limit: int = 160) -> str:
            item = value.get(key)
            if isinstance(item, str) and len(item) <= limit and item.isprintable():
                return item.strip()
            return ""

        def percent(key: str, default: int, low: int = 0, high: int = 100) -> int:
            item = value.get(key)
            return max(low, min(high, item)) if type(item) is int else default

        wallpaper = text("wallpaper", 4096)
        if wallpaper not in {"bundled", "custom"} and not Path(wallpaper).is_absolute():
            wallpaper = ""
        accent = text("accent")
        return cls(
            display_font=text("display_font"),
            chat_font=text("chat_font"),
            font_scale=percent("font_scale", 100, 80, 140),
            wallpaper=wallpaper,
            home_opacity=percent("home_opacity", 65),
            chat_opacity=percent("chat_opacity", 20),
            accent=accent.upper() if readable_accent(accent) else ACCENT,
            reduced_motion=value.get("reduced_motion") is True,
        )

    def wallpaper_path(self) -> Path:
        """An empty preference follows this profile. 'bundled' always uses the asset."""
        if self.wallpaper == "bundled":
            return BUNDLED
        if self.wallpaper == "custom":
            return CUSTOM_WALLPAPER
        if self.wallpaper:
            return Path(self.wallpaper)
        from lynx_core.profile_storage import active_session

        if session := active_session():
            return PRIVATE_WALLPAPER if session.contains("appearance", "wallpaper.webp") else BUNDLED
        local = DATA_DIR / "appearance" / "wallpaper.webp"
        try:
            if local.resolve().is_relative_to(DATA_DIR) and local.is_file():
                return local
        except (OSError, RuntimeError):
            pass
        return BUNDLED
