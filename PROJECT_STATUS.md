# Lynx project status

**Version 0.2.1 — Cold Signal** · 2026-12-28 · `codex/lynx-development`

Lynx is experimental, local-first desktop software. Run `./run_lynx_gui.sh` for the PySide6 desktop. The legacy terminal remains available. The 0.2.0 database schema, model configuration and voice setup carry over without migration.

## Architecture and completed work

- [Home and Chat](docs/COLD_SIGNAL.md) share a single main window, scheduler and conversation. Startup is asynchronous. The desktop reuses empty chats, loads history on first access and keeps the draft, attachments, selection, scroll and active stream across page changes.
- The renderer caches the wallpaper, draws vector controls and registers two bundled fonts application-locally. Appearance previews apply live and save separately from model and voice settings. See [asset provenance and licenses](assets/CREDITS.md).
- Home Exit, the conversations panel, native close and keyboard shortcuts share one shutdown path. The GUI accepts the final close only after worker completion and database closure. Optional summary inference has a visible skip action and a 30-second deadline.
- PySide6 displays incremental visible text and transient thinking separately. Stop Generation interrupts work. Only completed answers reach SQLite and optional Piper speech.
- One managed, offline llama.cpp slot serves foreground chat and interruptible background inference. Bounded batches use durable message IDs for fact extraction and automatic titles. Explicit file commands bypass the model router.
- SQLite stores conversations, summaries, source-linked facts, terms and optional cached vectors. Ranked English and Turkish retrieval considers entities, attributes, confidence, corrections and pending statements. Local embeddings are opt-in.
- Memory Manager provides editing, search, review, activation, forgetting and source navigation. The sidebar searches titles and messages with FTS5 or a compatible fallback. It supports highlighted navigation, manual titles and confirmed deletion.
- Local template tokenization or a conservative byte estimate protects required context and reserves output. The desktop shows context use and optional numeric performance diagnostics.
- File tools use permission checks and metadata-only audits. New files can only be created within the playground. The launcher resolves its location. Existing model selection, settings and voices are retained.

## Validation

- Debian 13, Intel Core i5-1135G7, Python 3.13.5 and PySide6 6.11.1. The baseline at `4d5e572` passed 164 tests. The updated offline suite passed **195 tests** at standard and 150% scaling. Compilation, dependency checks and launcher version checks passed. GUI tests used temporary profiles and synthetic data.
- The original idle shutdown test timed out after 12 seconds on 0.2.0. The final code passed 500 shutdown stress cases and 20 timed idle runs. Median click-to-exit time was 72.4 ms with fake services. Real managed sessions exited in 275.7 ms during startup, 271.0 ms at idle and 289.3 ms during streaming. All three reaped their owned server. See [measurements and reproduction](docs/PERFORMANCE.md).
- Real Qt event-loop tests cover both Exit controls, window close, Alt+F4, Ctrl+Q, repeated close, startup, foreground and background cancellation, failed and stalled summaries and Piper cleanup with fake audio. A separate stalled request exercised the normal 30-second deadline.
- Public [screenshots](docs/COLD_SIGNAL.md#reproduce-the-screenshots) use the bundled wallpaper and fictional data. Layout checks covered 720×460, 900×650, 1366×768, 1920×1080 and Qt scaling at 125%, 150% and 200%. Turkish glyphs were rendered in both type roles. A 2,000-message check exercised streaming, navigation and resize behavior.
- The managed smoke check passed with an already cached Qwen3 4B Q4_K_M, 8,192 context tokens, zero GPU layers and llama.cpp `7c082bc41`. It exercised offline startup, deferred extraction with provenance, automatic titling, English and Turkish cross-chat recall, live interruption, server recovery, temporary attachment reading and shutdown.

## Limitations

- Retrieval and correction detection are heuristic. Forgetting excludes all earlier chat text and summaries from automatic context to prevent resurfacing. Original transcripts remain searchable. [Memory architecture](docs/MEMORY_ARCHITECTURE.md) describes the trade-off.
- Embedding integration was tested with simulated loopback services. No dedicated embedding model was available for a quality evaluation.
- GUI checks ran offscreen on Linux. Native KDE focus and decoration behavior, physical audio playback, other platforms and live Wikipedia access were outside the validation run. Chintzy CPU BRK was unavailable locally. The screenshots use Orbitron Bold and Oxanium Medium.
- CPU latency depends on the model, reasoning and prompt size. Large transcripts can still pause during initial layout or a full rewrap after resizing.

## Recommended next priorities

1. Evaluate precision on a larger bilingual collection with multi-pet households and ambiguous corrections.
2. Measure retrieval quality, memory use and latency with a dedicated, locally provisioned embedding model.
3. Check focus, fractional scaling across displays and speech playback in a physical KDE session.
