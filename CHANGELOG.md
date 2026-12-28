# Changelog

## 0.2.1 — Cold Signal · 2026-12-28

### Shutdown

- Fix the idle exit hang. The main window now accepts Qt’s final close after the workers stop and the GUI database closes. Repeated close requests share one cleanup path.
- Keep the GUI responsive through native thread cleanup. Each thread reports its identity after it exits, avoiding a race while cancelling startup.
- Cancel startup, generation and background inference on exit. Stop Piper and reap the managed server while keeping the window responsive. Reopening a chat alone never triggers a summary.
- Add a visible **Skip summary** action and cancel optional summary inference after 30 seconds. Keep Stop Generation and Stop Voice independent of Exit.

### Desktop

- Add keyboard-accessible Home and Chat pages, a collapsible conversations panel and a shared model status strip. Keep live replies, drafts, attachments and scroll position across Home and Continue.
- Render speaker headings, vector icons and selectable text. Preserve message positions across streamed and reloaded text, including emoji and line breaks split between chunks. Show proportional context use, estimates and the reply reserve.
- Add **Settings → Appearance** with live previews, separate fonts, size, local wallpaper, two opacity controls, a validated accent and reduced motion. Preserve other settings and keep model and voice services running.
- Cache artwork at the active display scale. Pause busy indicators when minimized, including when a new status arrives.
- Bundle the Cold Signal image and application-local Orbitron and Oxanium fonts with [provenance and licenses](assets/CREDITS.md). Add [synthetic Qt screenshots and a desktop guide](docs/COLD_SIGNAL.md).

### Upgrade and validation

Schema 4, retrieval, inference policy and the terminal client remain compatible with 0.2.0. No model, voice, server or system font changes are required. See the [exit and rendering measurements](docs/PERFORMANCE.md#desktop-shutdown-and-rendering-in-021) and [validation notes](PROJECT_STATUS.md).

## 0.2.0 — Memory & Performance · 2026-12-28

### Memory and history

- Rank indexed English and Turkish memories by relevance and confidence, with recency as a tie-breaker. Retain source links, suppress duplicates and handle pending corrections.
- Add optional loopback embeddings, incremental local vector caching and lexical fallback. No embedding model is required.
- Add Memory Manager for search, categories, dates, source navigation, editing, conflicts, activation and forgetting.
- Search titles and messages with FTS5 or a literal substring fallback. Jump to highlighted matches, rename chats and confirm deletion.

### Responsiveness

- Stream visible text into the desktop, support Stop Generation and keep temporary reasoning and incomplete replies out of storage and speech.
- Prioritize new turns over deferred extraction and title generation. Skip model-based file routing for ordinary chat.
- Budget the active context with local token counts or a conservative estimate. Preserve full required input and restore the draft on overflow.
- Add numeric diagnostics and reproducible [live and offline benchmarks](docs/PERFORMANCE.md).

### Reliability and privacy

- Use loopback-only model services, offline startup, configurable timeouts, one managed inference slot and recovery on connection refusal.
- Make the launcher relocatable, keep diagnostics free of chat content and remove obsolete tracked backups.
- Keep file writes create-only, refuse redirected playground paths and bound file reads. Interrupt Piper between sentences and release the voice after cleanup.

### Upgrade notes

[Back up SQLite](docs/MEMORY_ARCHITECTURE.md#backup-and-migration) before opening an older database. Schema 4 adds indexes, provenance, eligibility flags and pending work without replacing chat content. Existing model and voice settings carry over. The managed server expects an already cached model or a local GGUF.

Forgetting deletes the chosen fact and its vector, disables matching duplicates and excludes existing messages and summaries from automatic recall. Transcripts remain available through explicit search. Deleting a conversation is separate and keeps saved facts.
