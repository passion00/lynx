# Changelog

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
