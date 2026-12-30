"""Resolve the installation independently of the shell's current directory."""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("LYNX_DATA_DIR") or PROJECT_ROOT / "data").expanduser().absolute()
