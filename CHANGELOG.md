# Changelog

## 0.5.1 · Corrections to indexed measurements · Release candidate

- Distinguish the subject of a cancellation from its reason. A missed train or a meeting running late can explain why a walk was cancelled. A cancelled train or meeting leaves the walk intact.
- Associate English and Turkish denials with the participant, activity and day. A clear denial can withdraw a recorded trip, including across an indexed passage boundary. Conflicting changes, ambiguous references and a lone retracted record require clarification.
- Challenge duplicate, mistaken and invalid entries even when a warning has no quantity or status label. Preserve distinct equal measurements on different days. Check the source text independently before arithmetic and again before publishing the result.
- Keep the existing offline runtime, permissions, profiles, encryption, migration, telemetry opt-out, desktop and index format. No new model, dependency, setting or index rebuild is required. See the [examples and limits](docs/REASONING.md#calculate-from-labeled-records). [Validation is pending](PROJECT_STATUS.md#051-validation-status).

## 0.5.0 · Independent checks for indexed records · Release candidate

- Build an immutable, turn-local record of observations, section context and corrections from original indexed lines. Keep each occurrence distinct across revisions, files and passages.
- Audit the proposed inputs against fresh unranked evidence before calculation and during final verification. Check the participants, amounts, units, daily groups and requested operation order. A mismatch discards the provisional calculation.
- Recognize time and reason annotations in English and Turkish. After a Tuesday walk, `- Cancelled at 8:00.`, `- Cancelled (rain).` and `- Saat 8'de iptal edildi.` can retract just that walk. Unresolved targets and missing measurements require clarification.
- Show **Evidence** and **Arithmetic** separately in **Actions** alongside the source and answer checks. A mean of undated averages can have verified arithmetic and an inconclusive answer. Keep unverified totals out of history and speech.
- Preserve the offline runtime, permissions, profile protection, migration, dependencies and index formats. See the [0.5.0 validation history and subsequent review](PROJECT_STATUS.md#050-validation-status).

## 0.4.4 · Context for indexed measurements · Release candidate

- Follow later corrections and plain, bulleted or emphasized statuses in document order. A clear cancellation removes only the affected entry. Ambiguous references and estimates require clarification.
- Check who performed the activity before using a search match. For a personal total, distinguish `yürüdüm`, `koştum`, `yüzdüm` and `sürdüm` from third-person entries. Keep short diary labels and explicit requests across participants.
- Check limiting language in fields and values, preserve plan and estimate headings through sublabels, and ask whether a walking route was actually covered. Exact measurements of two and three hours still add to five hours.
- Recheck the original indexed occurrences independently of the ranked selection before calculation. Withhold unresolved values and operands from the answer and **Actions**. Keep the offline runtime, profile and index formats, permissions, telemetry opt-out, speech routing and settings unchanged.
- See the [examples and limitations](docs/REASONING.md#calculate-from-labeled-records). [Independent validation is pending](PROJECT_STATUS.md#044-validation-status).

## 0.4.3 · Indexed measurement correctness · Release candidate

- Require a complete, supported measurement before using an indexed value. With `Monday walking distance: 4 km`, an exact Tuesday walk of 10 km gives 14 km. “Under 10 km”, “almost 10 km” and “neredeyse 10 km” require clarification.
- Check wording before and after the value and follow section headings across passages. A completed-activity question can exclude a clear target. A target marked done still needs an actual measurement. Unrecognized qualifiers and partial lines can also require clarification.
- Match original records, positions and day groups against the unranked index before calculation. Recheck the sources and result before reporting **Answer · Verified**. A checked read can accompany a clarification without selected operands or a numerical answer.
- Keep the existing offline runtime, settings, dependencies and storage formats. This update requires no migration or manual deployment step. See the [record examples](docs/REASONING.md#calculate-from-labeled-records) and [pending validation](PROJECT_STATUS.md#043-validation-status).

## 0.4.2 · Corrective release candidate · 2026-12-31

- Separate the current project, a manually identified old project and suggested playgrounds. Require a choice for even one suggestion and offer inline exclusion. Keep cleanup disabled for suggestions, partial imports, unresolved private indexes and both earlier manifest formats. Recheck each adopted file, live data, protected archive and independent SQLite image before any confirmed removal.
- Preserve a request for password protection across invalid names, mismatched entries, inventory changes and missing-note warnings. Clear the secrets on failure. Require matching new entries or a separate passwordless decision. Apply the retry safeguard to desktop and terminal creation.
- Reconnect matching 0.3.0 Sources entries to the exact note inside the unlocked vault and its separate restore. Report unverifiable entries in Sources, retain their collections and block plaintext fallback. Bind citations to one unlock.
- Check row roles on both sides of a measurement and again in the unranked records. Handle English and Turkish summaries, plans, uncertainty, day groups and named dimensions. Distinguish arithmetic on undated averages from a verified answer.
- Set `ORT_DISABLE_TELEMETRY=1` before native loading, overriding inherited values for the clients and local children. Keep lazy discovery and the second ONNX Runtime opt-out. Add fresh-process checks with installed speech dependencies and an invalid synthetic voice.
- Keep the existing dependency pins, local CPU defaults, vault and archive formats, Cold Signal shell and model settings. Read the [upgrade guidance](docs/MIGRATION.md) and [validation status](PROJECT_STATUS.md#042-validation-status) before using this candidate.

## 0.4.1 · Repair candidate · 2026-12-31

- Inventory the original project playground independently of the data root. Support moved installations and require an inline choice between roots. Preserve undated facts, IDs, provenance and committed SQLite records.
- Reject unknown persistent schema and unsafe files before conversion. Verify the staged vault and a separate encrypted migration archive containing consistent SQLite snapshots. Require complete, current evidence in both copies before explicit cleanup. Disable cleanup for legacy 0.4.0 manifests and partial selections. See the [safe upgrade path](docs/MIGRATION.md).
- Calculate daily means from day totals. Preserve English and Turkish activity labels before and after the value. Check operands, days and citations against the unranked collection before verifying the arithmetic.
- Keep the Sources viewport and list items across reopening. Deliver results after the indexing thread exits and discard pending data when the session ends.
- Keep the optional speech runtime out of discovery, request its telemetry opt-out before voice loading and avoid hostname lookups in loopback fixtures. The [previous network alert](docs/PROFILE_SECURITY.md#offline-behavior-and-the-open-alert) remains unresolved.
- Keep the existing pins, CPU defaults, vault format, fullscreen shell and profile boundaries. [Validation status](PROJECT_STATUS.md) distinguishes the repair candidate from earlier results.

## 0.4.0 · Local profiles · 2026-12-31

- Preserve activity filters, labeled records, explicit days and inclusive weekday ranges in English and Turkish document calculations. Apply conversion and a final operation in order. Recheck selected records, units, source revisions and displayed results. Show inputs and operations in **Actions** with distinct answer and source checks.
- Keep the requested variable when a symbolic question asks for just its value. Ask for clarification on ambiguous measurements and unsupported worksheet steps.
- Open the Cold Signal desktop fullscreen at a profile picker. Add a persistent restore button, F11, Ctrl+L and inline navigation for Settings, file selection, confirmations, source excerpts and account controls. Preserve the active chat during navigation.
- Isolate personal profiles, explicitly designated Testing profiles and temporary Guest sessions. Require the desktop and terminal to select and unlock before reading private content. Stop services, release handles and discard session state on switch.
- Use independent random SQLCipher keys protected with Argon2id and AES-GCM. Keep managed indexes, preferences, private assets, notes, audits and backups inside encrypted storage. Use anonymous memory for playback and a separate managed llama.cpp process for each login.
- Add authenticated backup, restore into a new profile and optional adoption of 0.2.1 and 0.3.0 data. Original plaintext files remain until verified, deliberate cleanup. Password loss is permanent. Profiles with an empty password are freely accessible.

Install the new [pinned dependencies](requirements.txt). Read [migration and restore](docs/MIGRATION.md), [profile security](docs/PROFILE_SECURITY.md), [desktop controls](docs/COLD_SIGNAL.md) and [calculation limits](docs/REASONING.md) before upgrading. The default model remains Qwen3 4B Q4_K_M on CPU.

## 0.3.0 · Intelligence & Reasoning · 2026-12-29

- Add Instant, Auto and Deep to the Cold Signal desktop. Use Auto for existing and new profiles by default. Send captures the session choice, selected collection and attachments. **Actions** explains the choice and any server fallback.
- Share a cancellable foreground turn between Chat and the bilingual evaluation runner. Use deterministic local operations, a bounded planner for ambiguous requests, per-turn references and separate verification states. Keep normal chat streaming and the single inference slot.
- Add exact arithmetic, unit conversions, scientific functions, statistics, small matrices, real equations, elementary calculus and checked first-order linear ODEs. Run bounded local parsers in disposable Linux processes. Show contradictions and verified corrections.
- Add named collections, incremental indexing, optional attachment passage search and clickable excerpts for TXT, Markdown, text PDFs and DOCX. Validate permissions and revisions before reuse. Keep the separate plaintext cache out of memory retrieval. Preserve quoted answers in searchable history.
- Handle home directories beneath hidden parents while excluding hidden project content. Preserve configured Piper voice paths and deduplicate discovered voice pairs by resolved path.
- Limit model-selected legacy file actions to requested read-only locations. Keep the explicit create-only playground command and explicit Wikipedia lookup.
- Add offline exam validation, fresh-profile local inference runs, strict scoring, required tool events and breakdowns by language and category. See [measurement scope and outstanding checks](docs/PERFORMANCE.md#reasoning-evaluation-in-030).

The upgrade keeps chat schema 4, Qwen3 4B Q4_K_M, the existing context default, Piper configuration and the legacy terminal. Refresh the project environment with the pinned requirements for SymPy, mpmath, pypdf and defusedxml. See [upgrade instructions](README.md#run-an-existing-installation) and [worked examples](docs/REASONING.md).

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
