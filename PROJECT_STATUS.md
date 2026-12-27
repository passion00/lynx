# Lynx 0.2.0 development

The desktop uses PySide6, SQLite, llama.cpp on loopback and optional Piper. Work starts from `c1f62d9` on `codex/lynx-development`. The existing 75 offline tests passed. A consistent SQLite backup passed integrity and foreign key checks before any migration.

## Progress

- Baseline and synthetic desktop benchmark harness prepared.
- Indexed lexical recall, corrections, provenance and recall boundaries implemented. All 87 offline tests pass, including 12 new memory and migration cases.
- Local embedding batches with cache invalidation, a Settings tab and lexical fallback tested with simulated services. All 94 offline tests pass.
- Next – inference scheduling, streaming, budgeting, memory management, search, diagnostics, release validation and publication.

No new model downloads or required services are planned. Keep local conversations, voice files, settings, model paths and raw logs out of Git and synthetic fixtures.
