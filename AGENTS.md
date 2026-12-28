# Repository guidelines

## Project structure

Lynx is a local-first Python assistant. `lynx_gui.py` is the primary PySide6 application. `lynx.py` is the legacy terminal client. The portable `run_lynx_gui.sh` launcher selects the project's virtual environment. Keep the application version in `lynx_core/__init__.py`.

Keep reusable behavior in `lynx_core/` and the GUI focused on Qt state and presentation.

- `database.py`, `memory_store.py` and `conversation_search.py` own SQLite migrations, persistence and optional FTS5 indexes.
- `memory_text.py`, `memory_retriever.py` and `semantic_memory.py` implement indexed bilingual and optional vector recall. `memory_dialog.py` provides the editor.
- `inference.py` schedules the foreground turn and deferred jobs. `model_http.py`, `model_response.py` and `model_server.py` own cancellation, streaming and llama.cpp lifecycle.
- `context_budget.py` protects required input and reserves output. `diagnostics.py` keeps numeric measurements in memory.
- Files, permission policy, Wikipedia, Piper, summaries, titles and extraction have separate modules. See [memory architecture](docs/MEMORY_ARCHITECTURE.md) and [performance](docs/PERFORMANCE.md).

The ignored `llama.cpp/` tree is a separate upstream checkout. Do not edit or commit it as application source. Keep runtime databases, backups, logs, settings, model weights, voice files, test output and `playground/` out of Git.

## Development and validation

Use Python 3.13 with the project virtual environment.

```bash
./run_lynx_gui.sh
.venv/bin/python lynx.py
.venv/bin/python -m compileall -q lynx.py lynx_gui.py lynx_core
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
```

After upstream changes, rebuild the existing local server with `cmake --build llama.cpp/build --target llama-server -j2`. Live testing is separate. `.venv/bin/python tools/benchmark.py --managed-smoke` requires a cached or local compatible model and runs on synthetic state. The benchmark accepts a local GGUF path. Never use private conversations as fixtures.

Name tests `tests/test_<module>.py` and methods `test_<behavior>()`. Use temporary directories, isolated settings, temporary databases and fake loopback HTTP servers. Default tests must never contact Wikipedia, Hugging Face, a real model or audio hardware. Cover migrations and data preservation, correction and forgetting behavior, vector fallback, worker cancellation and preemption, context limits, GUI and Piper routing, search, path containment and server recovery.

## Coding and privacy

Use Python type hints, four spaces, `snake_case` functions and modules, and `PascalCase` classes. Prefer `pathlib.Path`, parameterized SQL, bounded network timeouts and specific exception types. Keep model and embedding services on loopback. Do not add a cloud-runtime dependency or automatic model download.

Treat model output, memory and files as untrusted data. Run file operations through the permission manager. Keep playground writes create-only. Do not log conversations, extracted facts, reasoning, paths, secrets or local file contents. Only completed visible answers may enter storage or speech.

Use one SQLite connection per thread. Pass stable conversation and message IDs through deferred work. Communicate with widgets using Qt signals. Keep a consistent SQLite backup before applying a migration to a real database. Use `LYNX_DATA_DIR` for isolated profiles.

## Commits and pull requests

Use short imperative summaries such as `Rank memories by relevance`. Stage only intended source, tests and documentation. Check `git diff --cached --check` and review the staged files. Preserve existing history and user changes.

Explain behavior, offline impact, validation, migrations and security implications. Include synthetic screenshots for visible GUI changes and note any required llama.cpp revision or model settings.
