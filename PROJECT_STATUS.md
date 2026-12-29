# Lynx project status

**Version 0.3.0 · Intelligence & Reasoning** · 2026-12-29 · `codex/lynx-development`

Lynx is experimental, local-first desktop software. Run `./run_lynx_gui.sh` for the PySide6 desktop. The legacy terminal remains available. The 0.2.x chat schema, model configuration and voice setup carry over without migration. Update the project virtual environment with the supplied pins for SymPy, mpmath, pypdf and defusedxml. Keep a consistent backup before opening an existing profile.

## Architecture and completed work

- The [reasoning guide](docs/REASONING.md) covers Instant, Auto and Deep, the session override, reviewed calculations and a reproducible cited worksheet example. The default stays at 4,096 context tokens. The default model remains Qwen3 4B Q4_K_M.
- The desktop and bilingual evaluator use one foreground implementation. A turn owns its cancellation token, settings snapshot, opaque operation results, checks and source references. Planning, extra work and local child processes have separate limits. A local calculation can finish without a model generation.
- Sources starts with no active collection. TXT, Markdown, PDF and DOCX passage indexes are local plaintext, separate from the chat database. Explicitly selected roots, permission checks, descriptor reads and revision validation constrain search and citation opening. A completed answer may quote the source in searchable history.
- The legacy file router cannot initiate writes. Only the explicit playground command can create a new file. Document data and planner steps have no authority to run commands or contact Wikipedia.
- [Home and Chat](docs/COLD_SIGNAL.md) share a single main window, scheduler and conversation. Startup is asynchronous. The desktop reuses empty chats, loads history on first access and keeps the draft, attachments, selection, scroll and active stream across page changes.
- The renderer caches the wallpaper, draws vector controls and registers two bundled fonts application-locally. Appearance previews apply live and save separately from model and voice settings. See [asset provenance and licenses](assets/CREDITS.md).
- Home Exit, the conversations panel, native close and keyboard shortcuts share one shutdown path. The GUI accepts the final close only after worker completion and database closure. Optional summary inference has a visible skip action and a 30-second deadline.
- PySide6 displays incremental visible text and transient thinking separately. Stop Generation interrupts work. Only completed answers reach SQLite and optional Piper speech.
- One managed, offline llama.cpp slot serves foreground chat and interruptible background inference. Bounded batches use durable message IDs for fact extraction and automatic titles. Explicit file commands bypass the model router.
- SQLite stores conversations, summaries, source-linked facts, terms and optional cached vectors. Ranked English and Turkish retrieval considers entities, attributes, confidence, corrections and pending statements. Local embeddings are opt-in.
- Memory Manager provides editing, search, review, activation, forgetting and source navigation. The sidebar searches titles and messages with FTS5 or a compatible fallback. It supports highlighted navigation, manual titles and confirmed deletion.
- Local template tokenization or a conservative byte estimate protects required context and reserves output. The desktop shows context use and optional numeric performance diagnostics.
- File tools use permission checks and metadata-only audits. New files can only be created within the playground. The launcher resolves its location. Existing model selection, settings and voices are retained.

## 0.3.0 development validation

- The starting revision was `8da7a70c61212faf25e6f30de1859417ca14ebd5`. The isolated environment used Python 3.13.5, PySide6 and Qt 6.11.1, and SQLite 3.46.1 with FTS5. Counting the baseline test methods confirmed 195. An independent baseline run was unavailable.
- A temporary profile under a hidden ancestor exposed failures in selected-root access and Piper path display. Regression tests now cover home-relative exclusions, external paths and preservation of configured and discovered voice paths. Validation used a temporary home beneath a hidden directory with the temporary file directory set to that same home.
- The candidate adds 137 tests and retains every original test. Both full offscreen runs discovered 332 tests. At 100% and 150% the same 19 baseline tests were blocked by `PermissionError: [Errno 1] Operation not permitted` during local socket creation. They generated 15 errors and six failure reports including subtests. Separate runs excluding only those 19 passed all 313 remaining tests at each scale. Full loopback validation remains outstanding.
- As a supplement, an in-memory HTTP substitution exercised 15 affected tests and six separate Qt process exit scenarios at both scales. These passed without opening sockets. Compilation, `pip check`, `--validate-only`, the GUI launcher version and the terminal version also passed.
- The [bilingual exam](docs/PERFORMANCE.md#reasoning-evaluation-in-030) passes offline schema validation. A synthetic transport completed all 100 scenarios in each mode with the required operations recorded for all 15 tool cases. The model, human review and actual server performance remain unscored. The separate synthetic archive benchmark exercised 2,002 facts, 5,001 messages, 501 conversations and correction handling.
- The desktop was inspected offscreen with the bundled wallpaper, Turkish text and a long worksheet name at 720×460, 900×650 and 1366×768, each at 100% and 150%. Raw captures are private. Real Qt subprocess tests close during planning, calculation, indexing and streaming using synthetic local services.
- In the first development pass repeated collection operations exposed a Qt worker handoff stall. After the fix, 250 consecutive collection lifecycles at 100% and 200 at 150% completed. A second pass repeated three tests 25 times at each scale, covering collection lifecycle, rapid worker handoff and cancellation with a pending removal. All 150 repetitions passed. A [501-file collection check](docs/PERFORMANCE.md#collection-limit-and-refresh-in-030) also verified the file limit, selective refresh, stale citations and eviction.
- No built llama.cpp server or local GGUF was available. Live Qwen generation, template controls, the paired 0.2.1 performance comparison, physical KDE focus and scaling, audio hardware and Wikipedia remain unchecked. No model change is proposed for this release.

## Historical 0.2.1 evidence

- Debian 13, Intel Core i5-1135G7, Python 3.13.5 and PySide6 6.11.1. The baseline at `4d5e572` passed 164 tests. The updated offline suite passed **195 tests** at standard and 150% scaling. Compilation, dependency checks and launcher version checks passed. GUI tests used temporary profiles and synthetic data.
- The original idle shutdown test timed out after 12 seconds on 0.2.0. The final code passed 500 shutdown stress cases and 20 timed idle runs. Median click-to-exit time was 72.4 ms with fake services. Real managed sessions exited in 275.7 ms during startup, 271.0 ms at idle and 289.3 ms during streaming. All three reaped their owned server. See [measurements and reproduction](docs/PERFORMANCE.md).
- Real Qt event-loop tests cover both Exit controls, window close, Alt+F4, Ctrl+Q, repeated close, startup, foreground and background cancellation, failed and stalled summaries and Piper cleanup with fake audio. A separate stalled request exercised the normal 30-second deadline.
- Public [screenshots](docs/COLD_SIGNAL.md#reproduce-the-screenshots) use the bundled wallpaper and fictional data. Layout checks covered 720×460, 900×650, 1366×768, 1920×1080 and Qt scaling at 125%, 150% and 200%. Turkish glyphs were rendered in both type roles. A 2,000-message check exercised streaming, navigation and resize behavior.
- The managed smoke check passed with an already cached Qwen3 4B Q4_K_M, 8,192 context tokens, zero GPU layers and llama.cpp `7c082bc41`. It exercised offline startup, deferred extraction with provenance, automatic titling, English and Turkish cross-chat recall, live interruption, server recovery, temporary attachment reading and shutdown.

## Limitations

- A source match identifies an excerpt. It cannot establish the truth of a document or the quality of a model interpretation. Extraction has no OCR. Unsupported algebra, ambiguous units and unresolved evidence can require a narrower request.
- Template options depend on the running server. If no separate thinking budget is advertised, only bounded orchestration and ordinary response limits apply. The development results above contain no live latency or accuracy comparison.
- Retrieval and correction detection are heuristic. Forgetting excludes all earlier chat text and summaries from automatic context to prevent resurfacing. Original transcripts remain searchable. [Memory architecture](docs/MEMORY_ARCHITECTURE.md) describes the trade-off.
- Embedding integration was tested with simulated loopback services. No dedicated embedding model was available for a quality evaluation.
- GUI checks ran offscreen on Linux. Native KDE focus and decoration behavior, physical audio playback, other platforms and live Wikipedia access were outside the validation run. Chintzy CPU BRK was unavailable locally. The screenshots use Orbitron Bold and Oxanium Medium.
- CPU latency depends on the model, reasoning and prompt size. Large transcripts can still pause during initial layout or a full rewrap after resizing.

## Recommended next priorities

1. Run the independent full suite with loopback available and the opt-in local smoke and evaluation checks with the current Qwen model. Compare model alternatives separately in 0.3.1.
2. Check focus, fractional scaling across displays and speech playback in a physical KDE session.
3. Evaluate larger bilingual source and memory collections, ambiguous corrections and optionally a dedicated local embedding model.
