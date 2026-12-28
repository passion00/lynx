"""Desktop defaults shared by the renderer and the appearance editor."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lynx_core.paths import DATA_DIR, PROJECT_ROOT

ASSETS = PROJECT_ROOT / "assets"
BUNDLED = ASSETS / "cold-signal.png"
ACCENT = "#36E5F6"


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

    def wallpaper_path(self) -> Path:
        """An empty preference follows this profile. 'bundled' always uses the asset."""
        if self.wallpaper == "bundled":
            return BUNDLED
        if self.wallpaper:
            return Path(self.wallpaper)
        local = DATA_DIR / "appearance" / "wallpaper.webp"
        try:
            if local.resolve().is_relative_to(DATA_DIR) and local.is_file():
                return local
        except (OSError, RuntimeError):
            pass
        return BUNDLED
