# Lynx 0.2.0 development

The desktop uses PySide6, SQLite, llama.cpp on loopback and optional Piper. Work starts from `c1f62d9` on `codex/lynx-development`. The existing 75 offline tests passed. A consistent SQLite backup passed integrity and foreign key checks before any migration.

## Progress

- Baseline and synthetic desktop benchmark harness prepared.
- Indexed lexical recall, corrections, provenance and recall boundaries implemented. All 87 offline tests pass, including 12 new memory and migration cases.
- Local embedding batches with cache invalidation, a Settings tab and lexical fallback tested with simulated services. All 94 offline tests pass.
- Inference is serialized with durable per-turn work flags and bounded batches. Synthetic first-turn baseline medians were 59.949 s (greeting), 61.386 s (ordinary), and 68.780 s (fact). All 102 offline tests pass.
- Streaming, cancellation, ephemeral reasoning and completed-only speech tested with loopback HTTP and offscreen Qt. All 111 tests passed on 20 consecutive runs after hardening thread cleanup.
- Template-aware budgets cover messages, tools, files, memory and reserved output. Oversized requests retain the draft. All 119 tests pass.
- Memory Manager and searchable sidebar are implemented. All 129 offline tests pass, including FTS5, fallback, Unicode navigation, source links and confirmed deletion. Synthetic offscreen screens reviewed.
- One-slot offline server startup, bounded timeouts, safe reconnect, metadata-only logging and a portable launcher are in place. All 140 offline tests pass.
- Live testing exposed two helper failures. Quoting messages as data and disabling reasoning for short helper calls restored extraction and kept partial outputs out of storage. Managed offline startup, deferred extraction, cross-chat recall, a temporary attachment and shutdown passed. Piper synthesized a valid WAV.
- Both launchers report 0.2.0. Tools → Performance diagnostics shows numeric in-memory timings, context and generation counts. The synthetic benchmark checks request totals against the HTTP client. All 144 offline tests pass.
- Pending English and Turkish corrections take precedence while extraction is preempted. Legacy competing values stay available for review, low confidence guesses stay inactive, and forgetting disables normalized duplicates. The expanded live check passed automatic titles, mid-stream cancellation and managed server recovery. All 150 tests pass.
- Explicit file commands still work with selected attachments. File reads are bounded and create-only writes use directory handles to refuse changed symlinks. All 153 offline tests pass.
- The context planner keeps smaller relevant evidence when a larger item cannot fit. The optional embedding service has bounded replies and cache recovery after a vector-width change. All 157 offline tests pass, and 2,000 synthetic budget checks respected the current message and response reserve.
- The local database migrated from schema 0 to 4 with every original row and column verified against its private snapshot. A second open made zero changes. The settings file is unchanged. Release benchmark medians for first visible text were 7.619 s, 12.812 s and 7.905 s for greeting, question and fact respectively.
- All 157 tests passed on 20 consecutive runs. A new regression for interrupting Piper during synthesis brings the passing count to 158. A real voice produced a nonempty WAV without speaker playback.
- With 2,002 synthetic facts and 5,001 messages, removing repeated text normalization and filtering unlikely matches reduced the median time to apply a correction from 259.900 to 15.629 ms across nine operations. All 159 tests pass, including English and Turkish history exclusions.
- Next – finish release documentation, independent verification and publication.

No new model downloads or required services are planned. Keep local conversations, voice files, settings, model paths and raw logs out of Git and synthetic fixtures.
