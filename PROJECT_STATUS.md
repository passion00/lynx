# Lynx project status

**Version 0.2.0 — Memory & Performance** · 2026-12-28 · `codex/lynx-development`

Development and local validation are complete on the development branch. This is experimental, local-first desktop software. The desktop is the primary client. The legacy terminal remains available.

## Architecture and completed work

- PySide6 displays incremental visible text and transient thinking separately. Stop Generation interrupts work. Only completed answers reach SQLite and optional Piper speech.
- One managed, offline llama.cpp slot serves foreground chat and interruptible background inference. Bounded batches use durable message IDs for fact extraction and automatic titles. Explicit file commands bypass the model router.
- SQLite stores conversations, summaries, source-linked facts, terms and optional cached vectors. Ranked English and Turkish retrieval considers entities, attributes, confidence, corrections and pending statements. Local embeddings are opt-in.
- Memory Manager provides editing, search, review, activation, forgetting and source navigation. The sidebar searches titles and messages with FTS5 or a compatible fallback. It supports highlighted navigation, manual titles and confirmed deletion.
- Local template tokenization or a conservative byte estimate protects required context and reserves output. The desktop shows context use and optional numeric performance diagnostics.
- File tools use permission checks and metadata-only audits. New files can only be created within the playground. The launcher resolves its location. Existing model selection, settings and voices are retained.

## Validation

- The original 75 offline tests passed before development. The release suite passed **164 tests with zero failures, errors or skips** on 20 consecutive runs. Python compilation, dependency checks and synthetic offscreen GUI checks passed.
- SQLite upgraded from schema 0 to 4 after a consistent private backup. Both directions of an original-column comparison matched for every table. Integrity, foreign keys and FTS5 coverage passed. Reopening made zero changes. The settings checksum matched. An interrupted synthetic migration rolled back and retried successfully.
- The cached Qwen3 4B Q4_K_M model passed offline startup, deferred extraction with provenance, automatic titling, English and Turkish cross-chat recall, live interruption, server recovery, temporary attachment reading and shutdown. The installed Piper voice synthesized a valid WAV.
- Median time to first visible text in three runs per case fell from 59.949 to 7.567 seconds for a greeting, 61.386 to 12.901 for an ordinary question and 68.780 to 7.933 for a fact. Each scenario went from four foreground generations to one. See [measurements and reproduction](docs/PERFORMANCE.md).

## Limitations

- Retrieval and correction detection are heuristic. Forgetting excludes all earlier chat text and summaries from automatic context to prevent resurfacing. Original transcripts remain searchable. [Memory architecture](docs/MEMORY_ARCHITECTURE.md) describes the trade-off.
- Embedding integration was tested with simulated loopback services. No dedicated embedding model was available for a quality evaluation.
- GUI validation ran offscreen on Linux. Physical audio playback, other platforms and live Wikipedia access were outside the validation run. The offline suite uses mocked Wikipedia requests.
- CPU latency depends on the model, reasoning and prompt size. The live sample covers short, synthetic first turns.

## Recommended next priorities

1. Evaluate precision on a larger bilingual collection with multi-pet households and ambiguous corrections.
2. Measure retrieval quality, memory use and latency with a dedicated, locally provisioned embedding model.
3. Profile long conversations and test keyboard navigation, display scaling and speech playback on a physical desktop.
