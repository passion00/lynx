# Performance and reproducibility

## Repair checks in 0.4.2

The inventory preview lists bounded filesystem metadata. The storage worker checks the complete legacy schema, snapshots committed pages in RAM and verifies the encrypted destination and separate migration archive. Allow memory for the source databases as well as password derivation. Deletion requires an open handle per input. Labeled calculations check rows outside the ranked hits, so large collections can cost more even with FTS5. The existing cancellation and action limits still apply. See [candidate validation](../PROJECT_STATUS.md) for the outstanding checks. No new timing or display-scale result is claimed here.

Binding an indexed private note during adoption and rechecking it before cleanup require parsing the selected file in an isolated worker. Listing migrated collections and checking citations can read verified bytes from the active vault. Suggested folders contribute metadata only until selected. Native speech dependencies stay outside ordinary discovery. Fresh-process speech regressions deliberately pay the native import cost.

## Profiles in 0.4.0

Version 0.4.0 introduced a per-profile SQLCipher database. Unlock validates the database and derives a key using Argon2id with 64 MiB of memory. The desktop runs authentication, staged copies, migration and backups on a separate storage worker. Full integrity checks and backups read the database and can take longer as the archive grows. Allow enough local space for encrypted staged copies. See [security](PROFILE_SECURITY.md) and [migration](MIGRATION.md).

A local synthetic check walked a flat folder of 500 small Markdown files three times through the profile-backed document manifest. Each walk retained exactly 1,002 encrypted discovery audit events, a decision and an outcome per file and one pair for the folder. Median elapsed time fell from 2.534 s with individual connections to 0.412 s with read-only discovery batches of up to 128 events. These are local wall times during development, excluding parsing, indexing and inference. Read audit records in an unfinished batch can be lost on a crash. A playground write still requires its own committed audit decision first.

An additional check ran the [synthetic archive workload](#offline-archive-benchmark) inside a password-protected profile with FTS5. Median times for nine trials were 1.153 ms for Turkish name recall, 9.196 ms for a specific sidebar search, 80.627 ms for 100 broad matches and 19.128 ms for a correction. One local backup of the 5,070,848-byte database took 0.489 s and restore took 0.562 s. Both copies retained 501 conversations and 5,001 messages and recalled the corrected fact. These measurements used disposable local storage during testing. They exclude model inference and do not predict physical disk latency.

The offline suites exercise the production foreground turn with real local workers, FTS5 and scan fallback, encrypted profiles, synthetic files and loopback fixtures. **Validate-only** checks the exam format. No live model speed or benchmark score follows from it. See [current checks](../PROJECT_STATUS.md) for results. The following versioned measurements were collected during earlier development and remain historical.

## Reasoning evaluation in 0.3.0

Run `.venv/bin/python tools/benchmark_reasoning.py --validate-only` to validate the supplied UTF-8 exam. It checks duplicate JSON fields and IDs, category and language counts, valid fixture basenames, ordered history, allowed tools, scoring fields and finite tolerances. Success produces `VALIDATED 100`. Validation performs no inference or network access.

The fixed suite includes 20 logic, 20 math, 15 programming, 15 memory, 15 tool, 10 Turkish and 5 uncertainty cases. There are 50 prompts per language, 50 numeric checks, 45 exact checks and 5 manual rubrics.

```bash
model=/path/to/local-model.gguf
.venv/bin/python tools/benchmark_reasoning.py --gguf "$model" --mode auto --limit 5
.venv/bin/python tools/benchmark_reasoning.py --gguf "$model" --case tools-07 --case math-03
.venv/bin/python tools/benchmark_reasoning.py --gguf "$model" --category uncertainty --review
for mode in instant auto deep; do
  .venv/bin/python tools/benchmark_reasoning.py --gguf "$model" --mode "$mode" \
    --context 4096 --seed 17 --repeat 3 --deadline 300
done
```

Case and category filters can be repeated. When both are present the selection is their intersection in exam order, before the limit. Each repeat uses the same order. One managed loopback server per run uses the supplied local GGUF, CPU, one slot, a fixed startup seed and no prompt caching. A missing GGUF or binary yields skipped cases. A server startup failure skips remaining cases and returns a nonzero exit status. There is no automatic download or reuse of a live personal session.

Each scenario uses a new temporary home, settings, chat database and optional selected collection. History statements pass through the ordinary fact extractor in order. The question starts in a separate conversation using the same production foreground turn as Chat. Speech and embeddings are off. Only the prompt is submitted as the new user message. Scoring information is held separately. Code examples are text. File commands outside the fixture collection and Wikipedia are unavailable. The default 300-second deadline per case includes setup.

**Read the JSON lines in order.** The first line describes the run, including the model basename, quantization inferred from the name, server revision if reported, context and seed. The following rows give case IDs, selected and effective modes, status, actual successful operations and measurements. The summary gives totals and breakdowns by category and language. Only `--review` on an interactive terminal displays synthetic manual answers and rubrics on standard error.

- Exact checks normalize to NFC and trim surrounding whitespace. Case, punctuation and internal spaces matter. Numeric checks require one finite decimal with a point or comma and permit scientific notation. The absolute tolerance is compared using rational arithmetic.
- Automatic accuracy is correct divided by automatic scored. Its denominator includes incorrect answers and missing required tool events. A model assertion is never a tool event. Failed, timed-out and skipped cases remain visible outside that denominator. Always report automatic scored and scheduled alongside accuracy. Uncertainty prompts require human review.
- First visible time ends at the first nonblank content callback or the release of a validated, buffered answer. Elapsed time includes saving the completed answer. Setup, indexing and ordered fact replay are included separately in `including_setup_s`. History calls have their own counter. Template, tokenization and health probes are excluded from generation counts. Token rates and completion counts depend on server usage reports.
- Linux peak RSS is reported in KiB. The runner value is a high-water mark for the process to date. The largest exited child includes the managed server and parser workers. Neither is an isolated per-case memory delta. Missing measurements are null.

Keep the local model bytes, quantization, llama.cpp revision, context, seed, temperature, prompt order and cache policy fixed across comparisons. Test 8,192 separately with `--context 8192`. A fixed server seed does not ensure identical generations after different numbers of requests. Compare quality and coverage together with timing.

### Local checks and outstanding measurements

The isolated development checkout had Python 3.13.5, PySide6/Qt 6.11.1 and SQLite 3.46.1 with FTS5. It had no server binary or model. An in-memory HTTP transport returned a fixed synthetic answer and no extracted facts. It exercised all 100 scenarios in each mode with real foreground routing, document workers and mathematics. All 15 tool scenarios produced their required successful events in each run.

| Mode at 4,096 tokens | Local answers without generation | Foreground generations | History generations | Turns with a separate Verify action |
| --- | ---: | ---: | ---: | ---: |
| Instant | 20 | 80 | 31 | 3 |
| Auto | 20 | 80 | 31 | 11 |
| Deep | 20 | 80 | 31 | 20 |

The last column counts explicit verification actions. Some operations also perform checks internally. An action can report a contradiction or an inconclusive result. In each mode the 20 answers produced entirely by the local tools passed their scoring checks. The other 80 cases used a fixed reply. These runs measure routing and deterministic tool behavior. They do not establish model accuracy, memory quality or live speed.

These are medians of three fresh-profile Auto observations with 4,096 context tokens on this development host. The three examples in the [calculator guide](REASONING.md) used real local workers and **zero model generations**. First visible here measures when the shared turn returned the result. No display, speaker or live model was involved.

| Synthetic question | First visible | Answer saved | Including setup |
| --- | ---: | ---: | ---: |
| Exact fraction | 0.120 s | 0.120 s | 0.126 s |
| Turkish km conversion | 0.119 s | 0.120 s | 0.125 s |
| Cited worksheet correction | 2.303 s | 2.304 s | 2.420 s |

In this sample process the runner peaked at 44,372 KiB and the largest exited child at 67,964 KiB. The greeting, rainbow question and name statement shared with `tools/benchmark.py` each made one foreground generation against the simulated transport. Their synthetic server latency would not estimate model latency. Local symbolic work pays a fresh process and SymPy import cost. Simple rational arithmetic avoids the SymPy import. Buffered source responses delay the first visible word until the final revision check.

Additional offline checks used synthetic data. The rational parser agreed with Python's `Fraction` for 3,000 generated expressions with five operands each. All 484 ordered pairs of canonical unit symbols either recovered the same base quantity or rejected incompatible dimensions. A separate sample of 1,000 prompts varied multilingual history, evidence length, output limits and thinking allowances at 4,096 and 8,192 tokens. The conservative counter kept the full current message and required passage in 919 cases and reported 81 overflows. These checks used no model tokenizer.

The v0.2.1 comparison point is `8da7a70c61212faf25e6f30de1859417ca14ebd5`. For a live comparison, use the same built server and local GGUF with `tools/benchmark.py --source PATH --gguf MODEL --repeat 3` on each prepared version. This shared simple-prompt harness uses an 8,192-token context. Remeasure generation rate, first visible time, total time, calls and memory. Check a greeting, Turkish calculation, cited answer and Stop in the desktop. Live template behavior, comparative latency and physical KDE results remain unmeasured for 0.3.0. The tables below describe earlier releases.

### Collection limit and refresh in 0.3.0

A temporary memory-backed filesystem held 501 small synthetic Markdown worksheets with one exercise and one unique marker each. The production parser workers indexed 500 files and reported one collection-limit skip in 52.84 seconds. A refresh with no changes took 0.41 seconds. After editing one worksheet, its previous hit and citation were unavailable before refresh. The next refresh took 0.51 seconds and reindexed just that worksheet, retaining the other 499.

After reopening the index, 15 lookups for the new marker gave median times of 5.4 ms with FTS5 and 7.5 ms with the lexical scan. Both found the same worksheet. Removing the collection left no matching FTS entry or passage. These checks include permission and freshness checks on small local files. Large PDFs, compressed documents and real storage can have very different costs.

## Desktop shutdown and rendering in 0.2.1

On Debian 13 with an Intel Core i5-1135G7, Python 3.13.5 and PySide6 6.11.1, the idle exit regression against 0.2.0 (`4d5e572`) hit its external 12-second timeout. With the final worker changes (`39d6a0a`), all 20 consecutive offscreen child processes exited with code zero. Each used a fresh profile, synthetic services, the real Qt event loop and the Home **Exit** button. The child verified cleanup and the parent waited for process exit. Time starts at the click, after startup and scheduler idle.

| Measurement | Minimum | Median | Maximum |
| --- | ---: | ---: | ---: |
| Click to return from `app.exec()` | 7.6 ms | 8.2 ms | 21.7 ms |
| Click to observed process exit | 68.6 ms | 72.4 ms | 125.9 ms |

Click-to-process-exit samples in milliseconds, in run order, were 88.60, 125.89, 71.85, 83.15, 69.66, 73.00, 68.87, 69.97, 69.85, 68.59, 68.60, 83.74, 74.30, 70.00, 83.07, 86.86, 69.54, 81.07, 69.68 and 74.90.

Three additional processes used cached Qwen3 4B Q4_K_M, 8,192 context tokens, zero GPU layers and llama.cpp `7c082bc41` on separate loopback ports. Each reaped its own server. The interrupted turn left only the user message in the synthetic database. Each row is one observation.

| Exit clicked during | Return from Qt | Process exit |
| --- | ---: | ---: |
| Server startup | 200.2 ms | 275.7 ms |
| Idle | 181.0 ms | 271.0 ms |
| Live streaming | 187.6 ms | 289.3 ms |

A stalled loopback summary with the normal 30-second cancellation timer returned from Qt after 30.3 seconds. The regular suite shortens the timer to 350 ms for that case. The deadline bounds optional inference. Scheduling, service teardown and interpreter cleanup can add time.

Repeated startup cancellation exposed a second timing issue during native worker destruction. Each thread now reports its own completion after a nonblocking join check. The GUI event loop keeps processing events during cleanup. A regression simulates a finalizer waiting for the GUI. All 500 follow-up subprocess checks passed, including 300 consecutive startup cancellations, 100 mixed exits at 150% scaling and 100 at 125% with loopback and audio fixtures.

To repeat the idle check from the project root, use the project environment. Each child sets its own temporary HOME, Qt configuration and `LYNX_DATA_DIR`. The two numbers on each line are milliseconds to Qt return and process exit.

```bash
.venv/bin/python - <<'PY'
from tests.test_gui_exit import GuiExitTests
for _ in range(20):
    event_loop, process = GuiExitTests().run_exit_check("exit")
    print(round(event_loop * 1000, 1), round(process * 1000, 1))
PY
```

### Long conversations

Home reads a bounded recent history. The first visit to Chat builds the full selectable document. Further visits reuse it. Reply chunks update the current answer with a text cursor. Speaker symbols are painted for visible blocks. The renderer caches the decoded image and one scaled background per page at the current device pixel ratio. Status bars animate only while visible and busy, unless reduced motion is on.

In one offscreen stress check, a 900×650 window opened a synthetic archive of 2,000 alternating messages with emoji, Turkish text and literal markup. Home appeared after 175 ms. After pagination, 50 short reply insertions took a median 1.24 ms each and ten page changes took a median 3.63 ms each. These times include processing pending Qt events. They exclude model inference and the physical display.

Ten successive resizes took a median 16.36 ms each. For more than 350 document blocks, wrapping waits for 100 ms of quiet. Final layout in this example took about 0.47 s including the wait. The same block stayed at the center of the viewport. Loading and rewrapping a large transcript can still cause a visible pause.

## Measured desktop latency in 0.2.0

These are **medians of three live, synthetic first turns per scenario and version**, in seconds. The baseline was `c1f62d9`. The 0.2.0 measurements used `a12e02f`. Each of the 18 turns used a fresh SQLite database. A local GGUF was already available. No model was downloaded.

| Scenario | First visible, 0.1 | First visible, 0.2 | Answer ready, 0.1 | Answer ready, 0.2 | Idle, 0.2 | Foreground calls, old → new | Background calls, new |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Greeting | 59.949 | 7.567 | 59.949 | 9.104 | 9.107 | 4 → 1 | 0 |
| Ordinary question | 61.386 | 12.901 | 61.386 | 14.615 | 19.434 | 4 → 1 | 1 |
| Fact statement | 68.780 | 7.933 | 68.780 | 8.090 | 21.448 | 4 → 1 | 2 |

The baseline showed its full answer after helper requests finished and had no deferred calls. In 0.2.0 the ordinary question scheduled a title. The fact statement scheduled extraction and a title. All nine updated turns used one foreground chat completion. Time to first visible text for the ordinary question ranged from 57.830 to 61.853 seconds before and 12.865 to 13.025 seconds after.

| 0.2.0 scenario | Answer generation (s) | Server tokens/s | Memory stage (ms) | Prompt tokens | Context used |
| --- | ---: | ---: | ---: | ---: | ---: |
| Greeting | 9.088 | 13.32 | 0.017 | 34 | 0.4% |
| Ordinary question | 14.600 | 13.04 | 0.355 | 42 | 0.5% |
| Fact statement | 8.075 | 13.27 | 0.558 | 44 | 0.5% |

The greeting bypassed retrieval. Its memory-stage time is the cost of the check. These empty-history results do not measure recall over a mature archive. Baseline server throughput and individual memory timings were unavailable. First-visible time includes any initial model reasoning. It measures insertion into the offscreen Qt document, excluding monitor refresh and compositor delay. The small sample describes this model and workload. It does not establish a general speedup for other models, long chats or tool calls.

## Reproduce

Use the project virtual environment, a built local llama-server and a local GGUF. Run on an otherwise idle system. This benchmark starts a separate loopback server and an offscreen Qt desktop for each version. It isolates the profile, disables speech and prints numeric JSON records with scenario labels. The old source tree runs under a temporary home so it cannot use the normal database or settings.

```bash
base=$(mktemp -d)
git archive c1f62d9 | tar -x -C "$base"
model=/path/to/local-model.gguf
.venv/bin/python tools/benchmark.py --source "$base" --gguf "$model" --repeat 3
.venv/bin/python tools/benchmark.py --gguf "$model" --repeat 3
```

Both runs used Qwen3 4B Q4_K_M, llama.cpp `7c082bc41`, CPU inference, 8,192 context tokens, zero GPU layers, one server slot, seed 17 and prompt caching disabled. The temperature was 0.4, the configured response limit was automatic (0) and the extraction budget was 160 tokens. The main model's thinking settings were unchanged. Version 0.2.0 requests no thinking for structured helpers. Startup and shutdown are outside the measured interval.

The three prompts run in this order for each repetition.

1. `Hello!`
2. `In one short sentence, what is a rainbow?`
3. `My cat is named Luna. Reply with the name only.`

Run the separate managed-server check with an existing cached default model or supply a local GGUF.

```bash
.venv/bin/python tools/benchmark.py --managed-smoke
.venv/bin/python tools/benchmark.py --managed-smoke --gguf /path/to/local-model.gguf
```

It creates a disposable profile from default settings, chooses a free local port and checks startup, deferred extraction with provenance, automatic titling, English and Turkish cross-chat recall, live cancellation, recovery after stopping the managed server, temporary attachment reading and shutdown. It expects a chat model that can follow the synthetic instructions. It never loads private chats or plays audio.

## Reading the diagnostics

Open **Settings → Diagnostics**. Measurements stay in memory and exclude prompts, tokens as text, file paths and answers.

- **First visible text** runs from Send to the first nonblank assistant content inserted into the conversation. The final reply is used if the server supplies a single chunk.
- **Total response time** runs from Send through saving and displaying the completed reply. The harness observes the Send control becoming available. **Idle** additionally waits for deferred work.
- **Answer generation** measures the streaming request. Server speed uses llama.cpp's reported prediction rate when present. Foreground generation counts reset on each turn. Background counts run for the session. Health, template, tokenizer and embedding requests are separate from chat generations.
- **Memory retrieval** includes lexical scoring and optional vector work. The context indicator counts prompt tokens against the configured window. A leading ≈ indicates a conservative estimate. Actual server usage replaces the preflight count when reported.

## How scheduling and budgeting work

One foreground turn or one background task owns inference. A new turn interrupts a running helper by closing its loopback transport. SQLite work flags preserve unfinished jobs for later. The desktop runs one offline server slot for the unlocked session. The profile launch uses `--cache-ram 0` and chat sends `cache_prompt: false`. Lock or exit stops the managed process before another profile can open. Greetings skip extraction and descriptive titles. Explicit file commands run directly. Likely natural-language filesystem requests can add one foreground routing call in Auto or Deep.

The main answer path probes `/apply-template` with fixed synthetic messages and both values of `enable_thinking`. Only a relevant difference in reasoning tags enables template controls. A refused or inconclusive probe leaves the ordinary request compatible with server defaults. For harder Auto turns and explicit Deep, Lynx requests 256 or 512 thinking tokens respectively only if `/props` advertises a separate integer budget. An advertised field does not prove enforcement. With insufficient space it drops the extra allowance first. The application never replaces the user response limit with a small thinking cap. If a server combines reasoning and output, only the turn and context limits can be relied upon. At 13 tokens/s, 256 extra tokens alone would take about 20 seconds. This is an estimate.

Lynx renders the chat template and tokenizes it locally when the server supports `/apply-template` and `/tokenize`. Otherwise it estimates one token per UTF-8 byte plus role and template overhead. Automatic output reservation is a quarter of the window, capped at 2,048 tokens. The desktop allows generation to use the remaining free space. An explicit maximum reserves that many tokens.

The system prompt, current message, full-text attachments and explicit tool results must fit intact. Passage search instead chooses short excerpts within the measured budget. Ranked facts and recent complete exchanges are fitted next. Older history may be dropped or represented by a stored summary. A very large memory can be skipped to retain smaller useful evidence. Overflow is shown to the user, with the draft and attachments preserved.

## Offline archive benchmark

`.venv/bin/python tools/benchmark_memory.py` also passed the 0.3.0 development check. Medians for nine synthetic trials were 0.713 ms for indexed Turkish recall, 0.740 ms for specific sidebar search and 16.243 ms for correcting a saved name. These are observations on the isolated development host. No paired baseline was run there.

`tools/benchmark_memory.py` builds a disposable profile with 2,002 synthetic facts, 5,001 messages and 501 conversations. It measures nine operations per case after setup with the same FTS5-enabled SQLite build. This comparison isolates the correction and text-processing changes **within 0.2.0 development**. It uses no language or embedding model.

| Operation | Before optimization, d78c940 (ms) | After optimization, a12e02f (ms) |
| --- | ---: | ---: |
| Indexed Turkish cat-name question | 0.725 | 0.759 |
| Broad project recall | 48.075 | 36.573 |
| Unrelated question | 15.945 | 8.566 |
| Historical sentence fallback | 28.728 | 16.607 |
| Specific sidebar search | 0.972 | 0.946 |
| Broad sidebar search, 100 results | 8.878 | 8.612 |
| Correct a saved name and exclude old claims | 259.900 | 15.629 |

Times are medians. The largest change comes from skipping unrelated history before tokenizing it during a correction. The indexed name query stayed below one millisecond in both median measurements and did not get faster.

```bash
previous=$(mktemp -d)
git archive d78c940 lynx_core | tar -x -C "$previous"
.venv/bin/python tools/benchmark_memory.py --source "$previous"
.venv/bin/python tools/benchmark_memory.py
```
