#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "$(realpath -- "${BASH_SOURCE[0]}")")"
exec .venv/bin/python lynx_gui.py "$@"
