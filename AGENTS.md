# Repository Guidelines

## Project Structure & Module Organization

Lynx is a local-first Python assistant. `lynx_gui.py` is the primary PySide6 application; `lynx.py` is the terminal entry point. Shared code lives in `lynx_core/`: model-server lifecycle and settings, SQLite persistence and memory retrieval, conversation summarization, fact extraction, Wikipedia lookup, and filesystem tools. `run_lynx_gui.sh` activates `.venv` and launches the GUI.

The ignored `llama.cpp/` directory is a separately versioned upstream checkout and build, not application source. Runtime databases, settings, logs, backups, and playground output live under `data/`, the repository root, or `playground/` and must not be committed. Timestamped `*.backup_*` files are historical working copies, not active modules. There is currently no test directory; add new tests under `tests/`.

## Build, Test, and Development Commands

- `./run_lynx_gui.sh` — run the desktop application with the repository virtual environment.
- `.venv/bin/python lynx.py` — run the legacy terminal interface.
- `.venv/bin/python -m compileall -q lynx.py lynx_gui.py lynx_core` — check Python syntax and imports without starting llama.cpp.
- `.venv/bin/python -m pytest` — run tests once pytest-based tests are added.
- `cmake --build llama.cpp/build -j` — rebuild the existing local llama.cpp build when its source changes.

Model-backed checks require `llama.cpp/build/bin/llama-server` and a locally available or cached model.

## Coding Style & Naming Conventions

Use Python 3 type hints, four-space indentation, `snake_case` for functions and modules, and `PascalCase` for classes. Keep UI code thin and put reusable behavior in `lynx_core`. Prefer `pathlib.Path`, bounded network timeouts, parameterized SQL, and explicit exception types. Preserve local-only operation; do not add OpenAI SDK or cloud-runtime dependencies.

## Testing Guidelines

Name files `tests/test_<module>.py` and tests `test_<behavior>()`. Use temporary directories/databases and fake HTTP servers; tests must not contact Wikipedia, Hugging Face, or a live model by default. Prioritize settings normalization, schema migrations, memory retrieval, path containment, model-response validation, and server lifecycle behavior.

## Commit & Pull Request Guidelines

History uses short imperative summaries such as `Add autonomous file tool routing`. Keep commits focused and avoid committing generated databases, logs, model caches, virtual environments, or backup files. Pull requests should explain behavior changes, local/offline impact, validation performed, and migration or security considerations. Include screenshots for visible GUI changes and note any required llama.cpp revision or model-setting changes.

## Security & Configuration

Treat model output, retrieved memory, and file contents as untrusted input. Keep model servers bound to `127.0.0.1` unless exposure is deliberate and secured. Never log or commit secrets, personal memory data, or local filesystem contents.
