# Lynx project status

**Version 0.5.1 · Corrections to indexed measurements · Release candidate**

Lynx is experimental, local-first desktop software. Run `./run_lynx_gui.sh` for the PySide6 desktop or `.venv/bin/python lynx.py` for the terminal. Both start with profile selection. Use the [pinned environment](requirements.txt). Before upgrading from 0.2.1 or 0.3.0, close old clients and read [migration, backup and restore](docs/MIGRATION.md). Choose adoption before creating the first profile to bring across existing data. Originals remain in place until verified, deliberate cleanup.

## Architecture and completed work

- A public fullscreen picker precedes private content. Each persistent profile has an opaque identifier and an independent SQLCipher database. A password protects its random key using Argon2id and AES-GCM. Empty passwords allow free entry. Lost passwords cannot be recovered. [Profile security](docs/PROFILE_SECURITY.md) covers the storage format, visible metadata and limits.
- The desktop supports authenticated rename, password changes, backup and restore to a new identity, explicitly designated Testing profiles with confirmed reset, and in-memory Guest sessions. Lock hides the workspace, retires jobs and services and closes storage before the picker returns. A failed cleanup blocks further login.
- The [Cold Signal desktop](docs/COLD_SIGNAL.md) keeps Settings, file selection, account controls, confirmations and source details in the same window. The restore control and F11 work from the picker onward. Escape navigates back. Within a profile, navigation preserves drafts, attachments, scroll position and active streams.
- The [reasoning guide](docs/REASONING.md) covers Instant, Auto and Deep, the session override, reviewed calculations and a reproducible cited worksheet example. The default stays at 4,096 context tokens. The default model remains Qwen3 4B Q4_K_M.
- The desktop and bilingual evaluator use one foreground implementation. A turn owns its cancellation token, settings snapshot, opaque operation results, checks and source references. Planning, extra work and local child processes have separate limits. A local calculation can finish without a model generation.
- Indexed calculations build immutable observations and corrections from original passage text. A separate auditor checks the proposal against all authorized lines in scope before the calculator runs and again during final verification. Actions separates the source revision, evidence, arithmetic and answer checks.
- Sources starts with no active collection. TXT, Markdown, PDF and DOCX indexes share the profile database. Explicitly selected roots, permission checks, descriptor reads and revision validation constrain search and citation opening. A completed answer may quote the source in searchable history. External originals stay on their original storage.
- The legacy file router cannot initiate writes. Only the explicit playground command can create a new file. Document data and planner steps have no authority to run commands or contact Wikipedia.
- After unlock, Home and Chat share a scheduler and conversation. Model startup is asynchronous. The desktop reuses empty chats and loads history on first access.
- The renderer caches the wallpaper, draws vector controls and registers two bundled fonts application-locally. Appearance previews apply live and save separately from model and voice settings. See [asset provenance and licenses](assets/CREDITS.md).
- Home Exit, the conversations panel, native close and keyboard shortcuts share one shutdown path. The GUI accepts the final close only after worker completion and database closure. Optional summary inference has a visible skip action and a 30-second deadline.
- PySide6 displays incremental visible text and transient thinking separately. Stop Generation interrupts work. Only completed answers reach SQLite and optional Piper speech.
- One managed, offline llama.cpp slot serves foreground chat and interruptible background inference. Bounded batches use durable message IDs for fact extraction and automatic titles. Explicit file commands bypass the model router.
- SQLite stores conversations, summaries, source-linked facts, terms and optional cached vectors. Ranked English and Turkish retrieval considers entities, attributes, confidence, corrections and pending statements. Local embeddings are opt-in.
- Memory Manager provides editing, search, review, activation, forgetting and source navigation. The sidebar searches titles and messages with FTS5 or a compatible fallback. It supports highlighted navigation, manual titles and confirmed deletion.
- Local template tokenization or a conservative byte estimate protects required context and reserves output. The desktop shows context use and optional numeric performance diagnostics.
- File tools use per-profile permission checks and metadata-only audits. New notes are create-only in the profile's virtual playground. Model weights and voice assets can be shared read-only. Piper playback uses anonymous memory.

## 0.5.1 validation status

**Runtime validation is pending. Hold personal upgrades.** In the independent review of 0.5.0 at `42a1518`, the desktop showed verified totals that included disputed or retracted entries. The same text reached saved replies and the speech interface. Correct arithmetic alone could not detect that the wrong entries were included.

The 0.5.1 selector separates the reason for a change from its subject and binds changes to occurrences within one document. The independent auditor checks the words around each predicate and tests the possible owners and targets against raw authorized lines, including unranked notices. Both checks use original passage text. A warning such as `Bu kayıt hatalı.` can stop a calculation before arithmetic. A failed final check discards the provisional result. See the [record examples and limits](docs/REASONING.md#calculate-from-labeled-records).

The change is local to indexed calculations. There is no migration, index rebuild, dependency, configuration, model or server change. The profile format, encryption, permission checks, telemetry opt-out, history and speech routes stay in place. Existing saved answers are unchanged. Refresh Sources after editing a document.

The original 597 tests and their 3,680 generated pairs are unchanged. The 48 new `test_051_` methods include a separate matrix of 1,152 cases. It varies four activities, two languages, spelling, causes, participants, amounts, record order and passage boundaries. The tests also challenge the auditor with forged journals that preserve every source line, span and fingerprint. Indexed cases cover FTS5 and scan search in plain and protected profiles and changes during verification. Protected desktop cases inspect Actions, saved text and the mock speech argument.

The release driver ran 637 tests on the first 0.5.1 candidate at each of 100% and 150% scale. Both runs reported the same failure. After two walks, `Not sure.` left both measurements in a verified total. The English adjective shares a folded spelling with Turkish `süre` (duration). Both checks treated the qualifier as a field name. This revision separates status phrases from field labels and adds regressions for both readings, including an intact but misleading journal.

**Self-review.** The selector reads the main clause and records its proposed links. The auditor independently scans the original words around each change and checks possible matches across that file. Both rely on a bounded bilingual vocabulary. Unfamiliar expressions can still escape recognition, and a line with competing changes can require clarification even when a reader could resolve it. The existing publication path holds back the calculation until the final evidence and arithmetic checks finish. When the records are disputed, Actions can still show a verified read. History and speech receive only the clarification.

Python syntax and diff checks passed for this revision. Runtime validation is pending. The driver handles the complete offscreen runs, independent cases and historical protected-index checks. No personal upgrade, live inference, audio playback or publication is claimed.

## 0.5.0 validation status

The 31 December independent review of `42a1518` reported 597 distinct passes without skips at 100% scale, all 30 new regressions passing at 150%, and 3,680 generated pairs. The review also reported 108 successful queries against six protected indexes from 0.4.2 through 0.4.4 without rebuilding. On the protected desktop, five controls passed and six additional cases failed at each scale. The failures involved reasons mentioning a missed bus, a Turkish denial and plain duplicate warnings. The review also reproduced the problem with missed trains, late meetings, weights and durations.

The following notes describe the earlier development work. In 0.4.4 the selector and inventory guard shared the same interpretation of each row. They could both miss a cancellation containing a time or misread a reason in parentheses. Correct arithmetic on the resulting operands could still produce an incorrect verified answer.

In 0.5.0, `record_evidence` carries source locations, normalized labels, quantities, ownership, sections and the reasons for selection or exclusion. `indexed_evidence` checks the authorized inventory against original passage boundaries. `evidence_audit` independently challenges the proposed occurrences, including unranked lines and changes without measurements. `operand_audit` checks the calculator request and expected value in the recorded units. The final check also compares the worker result and its displayed form with the calculation in standard units. A veto withholds the total and its inputs. A stale source invalidates its handles.

For example, `- Cancelled (rain).` after a Tuesday walk of 10 km leaves Monday's 4 km. If there are several plausible targets or no actual measurement remains, Lynx asks which records to use. The grammar is bounded and cannot resolve arbitrary free text or infer a correction across documents. See the [English and Turkish examples](docs/REASONING.md#calculate-from-labeled-records).

The changes use the existing permission checks and profile-bound indexes. No new storage, migration, reindex, dependency, server revision, model setting or network service is required. Profile protection, password handling, telemetry opt-out and audio routing are unchanged.

The 567 existing tests are unchanged. The 30 new `test_050_` methods include a deterministic matrix of 3,680 bilingual diaries, injected faults, real foreground turns with FTS5 and scan search, ordinary and protected storage, a reopened protected index with simulated older tokens, and the desktop's saved replies, speech routing and Actions panel.

The isolated driver ran an earlier 0.5.0 candidate's 28 new regressions at 100% and 150%. Both runs reported the same failure. The auditor blocked a bad total under a nested estimates heading, but the test expected one citation for a file with two matching passages. The revised regression checks both line ranges, distinct passage identities and the shared revision. Additional checks cover clock placement, detached qualifiers and a conflicting message from the arithmetic worker.

## 0.4.4 validation status

The following notes describe the earlier candidate and its validation plan. The later review found the shared interpretation issue described above.

**Independent validation is pending. Hold personal upgrades.** The 31 December review of 0.4.3 at `7487673` reported 136 successful qualifier checks, then demonstrated incorrect verified totals for cancelled walks and other people's activities. It also identified three older gaps involving limits, nested planning labels and route lengths. The protected desktop saved an incorrect 14 km reply and showed **Answer · Verified**.

This candidate checks original wording and document order in the ranked selection and again in an independent scan of the requested sources. An unambiguous cancellation of Tuesday's 10 km walk leaves Monday's 4 km as the sole operand. A limit, estimate, uncertain owner or unresolved walking route can stop the calculation even when another record is exact. The [reasoning guide](docs/REASONING.md#calculate-from-labeled-records) describes the supported English and Turkish forms and the remaining limits of this grammar.

The changes stay in the local indexed calculation path. The existing profile, password and index formats, permissions, migration, telemetry opt-out, models, settings, speech service and desktop design are unchanged. Existing indexes supply their stored text without a refresh for the version change. Refresh after editing a source.

The new `test_044_` methods use synthetic indexed foreground turns, deliberately incorrect selections and protected desktop turns. They check input occurrences, daily groups, source changes, saved messages, speech routing with a mock and the actual Actions panel. The launcher still needs to run both full suites at 100% and 150%, independent bilingual and desktop checks, and compatibility checks on 0.4.2 and 0.4.3 encrypted indexes without refreshing them. No dynamic results, live inference or personal upgrade are claimed for this candidate.

## 0.4.3 validation status

The commit record for `7487673` reports 543 tests passing at each display scale with zero skips. The subsequent independent review found the issues described above. The following notes retain the original candidate's validation history.

**Independent validation is pending. Hold personal upgrades.** The review of 0.4.2 at `6bddc22` reproduced a verified 14 km from a recorded 4 km and a Tuesday entry of “under 10 km”. The desktop also accepted “neredeyse 10 km”. Both answers treated uncertain quantities as exact.

This candidate checks the complete wording of English and Turkish records and carries heading context across indexed passages. The independent scan checks each selected occurrence against its original document revision, passage and line before the calculator runs. Exact 4 km and 10 km walks support 14 km. A goal marked done without an actual distance requires clarification. The supported forms are deliberately limited. See the [reasoning guide](docs/REASONING.md#calculate-from-labeled-records).

The change is local to indexed calculations. It requires no profile migration or manual deployment step and changes no privacy, network, telemetry, model or speech settings. Existing source permissions and revision checks still apply.

The new `test_043_` regressions cover synthetic foreground turns, SQLCipher and ordinary databases, FTS5 and fallback search, selector errors, stale sources and the protected desktop's saved answer and Actions panel.

The first 0.4.3 candidate failed both full suites at 100% and 150% scale. A Qt callback raised `ProgrammingError` during profile creation in the first new desktop case, before the question was sent. The revised fixture processes pending widget deletions before opening its window. It retains the callback and cleanup assertions. The driver still needs to validate this revision at both scales and run the independent qualifier and desktop checks. No live-model evaluation is claimed.

## 0.4.2 validation status

The following notes describe the earlier 0.4.2 candidate and its validation plan.

**Independent validation of the revised candidate is pending. Hold personal upgrades.** This worktree revises `d572ecc`. It makes no change to an installed profile, legacy originals, dependencies or model settings. Preserve a separate consistent pre-upgrade backup on protected storage. Check the [migration and restore procedure](docs/MIGRATION.md) before making any cleanup decision.

The first 0.4.2 candidate ran 520 tests at each display scale. Both runs failed the same tool evaluation case, `tools-09`. The question named a rectangle when requesting its dimensions and referred to its area later. Selection used that name, but verification also considered another rectangle. The revised selector carries the requested identifier through retrieval and verification. The evaluation case and scoring checks are unchanged. Both full suites still need to run on this revision.

The new `test_042_` cases cover root selection and omission, concurrent writers and rollback, authenticated older proofs, password retries, indexed vault notes, separate restores, bilingual calculations and real speech imports. The 485 baseline test identities remain. The moved 0.2.1 fixture now checks refusal before explicitly choosing the suggested folder and running its original round-trip checks. A single suggested folder previously implied consent.

Release checks still to run in disposable installations include the following.

- Run both full unfiltered offscreen suites at 100% and 150% in fresh isolated homes. Repeat `ReasoningGuiTests.test_back_to_back_jobs_work_off_thread_and_deliver_on_gui` immediately before `test_collection_controls_and_independent_lifecycle` in the same process at each scale. Check reopen, rename, deferred deletion, switch and exit. Inspect synthetic captures of the changed inline controls.
- Check both entry-point versions, compilation, pinned dependencies, compatibility and the bilingual exam format. Exercise the historical writers at `8da7a70` and `ad0eac6`, default and custom storage, undated upgrades and unsupported schemas. Compare originals, the live vault, independent SQLite images, archive restore, passwords and private and external search.
- Exercise calculation inputs, operations, citation authority and answer status with both search modes and both plain and protected storage. Keep deterministic turns independent of the planner and model.
- Restrict the suite and children to loopback. Check real speech startup separately with sockets blocked, a disposable home, no voice weights and both absent and conflicting opt-out settings. Native tracing, physical KDE, live playback and model quality require separate evidence. No current run or personal conversion is claimed here.

## 0.4.1 validation status

The December 31 review of `b7a1f33` found a missing playground with custom storage, omitted extension data during conversion and cleanup, an undated fact rejected by the new database, four incorrectly verified calculations and an ordered Sources crash at 150%. The repairs add synthetic `test_041_` regressions to the existing suite.

The first 0.4.1 candidate completed 477 tests at each scale in the isolated runner. **Both runs failed** with the same six assertions on named rectangular areas. The ordered Sources pair and repeated reopen regression completed at both scales. The revised parser kept the original heading separate from dimensions and activity qualifiers.

The later independent review of **0.4.1 at `d572ecc`** reported 485 passes with zero skips at both scales. The ordered Sources pair passed in six fresh processes. Both versions, the ten pins, compatibility checks, compilation and 100-case exam format passed. The native cause of the earlier exit 139 remains unconfirmed.

Additional probes on that same revision exposed unintended sibling import and cleanup, passwordless retries, lost private source matches, incorrect verified totals and local telemetry state on real ONNX Runtime import. Python socket observations in those suites were loopback only. They cannot attribute the [historic alert](docs/PROFILE_SECURITY.md#offline-behavior-and-the-open-alert) or establish a payload. These are historical results only.

## Historical 0.4.0 development validation

These are the original development results. The later independent review could not confirm two complete passes and reported the failures above.

- The isolated checkout started at `ad0eac6164e80bd0536b72dd546cbb723bd74f51`. Checks use Python 3.13.5, Qt 6.11.1 and temporary synthetic homes. The pinned database binding reports SQLCipher 4.22.0 community, OpenSSL and SQLite 3.55.0 with FTS5.
- Both unfiltered offscreen suites passed all **446 tests** at 100% and 150%, with zero failures, errors or skips. The suite retains the original 367 tests and adds 79. Dependency checking and compilation passed. The launcher and terminal each reported `Lynx 0.4.0`.
- During development an appearance test needed its isolated permission policy in the inline picker. A speech test also started deferred work after its foreground fixture ended. It now uses a temporary loopback server until both jobs settle. A separate Python socket audit of all 446 tests observed 146 connections on 24 high-numbered loopback ports, with none to the default model port or external destinations.
- Foreground regressions reproduced lost filters, omitted weekdays, missing follow-up operations and wrong dimensions on 0.3.0. The bilingual tests index actual synthetic files with FTS5 and fallback search and fail on unexpected planner or model use. They check the selected records, citations, operations and final answer status, including rejected stale and incomplete requests.
- The bilingual exam passed its 100-case format check. In a separate offline exercise using a synthetic transport, all 100 scenarios completed in each of Instant, Auto and Deep. The 15 tool cases used their required operations in each mode. The 10 direct math answers per mode matched the scoring rules with zero model calls. This exercise does not measure live model quality.
- Storage checks exercise both legacy formats, independent profiles with overlapping IDs, password rejection and changes, role checks, malformed data, verified backup and restore, failure recovery and interruption. They check for synthetic markers during use, after locking, after exit and after forced termination. Qt tests include shutdown while indexing, generating, speaking and running deferred work. The local socket restriction encountered in the historical 0.3.0 validation did not recur.
- Additional synthetic fixtures used the database and settings writers from the historical 0.2.1 and 0.3.0 revisions. Adoption and archive restore preserved the records, source links, vectors and preferences in all four combinations of version and password choice. The original file checksums stayed unchanged.
- At 150% scaling, 60 consecutive switches among protected, unprotected and Guest sessions released the previous view, session, database, scheduler and speech service after Qt deferred deletion and garbage collection. The process had one Python thread and 10 open file descriptors at each checkpoint.
- Repeating three Qt interruption and startup-recovery tests five times at each scale passed all 30 runs. A two-process check rejected concurrent unlock, rename and password changes for a busy profile while allowing the second process to work in a different profile with matching message IDs and note names.
- Without a server binary, the offscreen desktop at both scales completed three verified local calculations per run with no foreground model requests. A separate private pseudo-terminal check used a synthetic loopback service, rejected an incorrect password and kept two profiles’ first conversations separate across a port reuse.
- Recovery checks included killing an unlocked desktop process, removing archive read or write permissions and imposing an 8 KiB file-size limit on a disposable process during backup, restore and password rotation. Scans found no plaintext markers in managed files. The original profile remained usable and retries succeeded.
- An abrupt client death previously left running children behind. In 20 consecutive process tests, the managed server survived the end of the startup worker and both server and player stopped when the client was killed. Both executables were synthetic and used the normal credential and playback descriptors. A separate 100-launch check of ordinary exits and immediate cancellation found no remaining children, extra threads or extra file descriptors.
- [Synthetic desktop captures](docs/COLD_SIGNAL.md#reproduce-the-screenshots) cover fullscreen and restored windows at both display scales. See the [collection timing](docs/PERFORMANCE.md#profiles-in-040) and validation scope below. Live model quality, physical audio, KDE and Wikipedia were outside these checks.

## Historical 0.3.0 evidence

- The starting revision was `8da7a70c61212faf25e6f30de1859417ca14ebd5`. The isolated environment used Python 3.13.5, PySide6 and Qt 6.11.1, and SQLite 3.46.1 with FTS5. Counting the baseline test methods confirmed 195. An independent baseline run was unavailable.
- A temporary profile under a hidden ancestor exposed failures in selected-root access and Piper path display. Regression tests now cover home-relative exclusions, external paths and preservation of configured and discovered voice paths. Validation used a temporary home beneath a hidden directory with the temporary file directory set to that same home.
- The 0.3.0 candidate added 137 tests and retained every original test. Both full offscreen runs discovered 332 tests. At 100% and 150% the same 19 baseline tests were blocked by `PermissionError: [Errno 1] Operation not permitted` during local socket creation. They generated 15 errors and six failure reports including subtests. Separate runs excluding only those 19 passed all 313 remaining tests at each scale.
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

1. Run the opt-in local smoke and evaluation checks with the current Qwen model in an isolated profile. Independently review storage and recovery behavior on target hardware before relying on it as the only copy of important data.
2. Check focus, fractional scaling across displays and speech playback in a physical KDE session.
3. Evaluate larger bilingual source and memory collections, ambiguous corrections and optionally a dedicated local embedding model.
