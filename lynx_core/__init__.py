"""Shared components of the local Lynx desktop and terminal assistants."""

import os

# This package is the first Lynx import in both clients and also runs for
# direct imports of text_to_speech. Some ORT builds initialize telemetry
# during the native import, before the Python disable API is available.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

__project_name__ = "Lynx"
__version__ = "0.4.2"
