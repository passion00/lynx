# Lynx 0.5.1 · Local profiles

Lynx is a local-first English and Turkish assistant for Linux. The Cold Signal desktop streams answers from llama.cpp, remembers facts across conversations and can speak completed replies through Piper. Ordinary chat runs offline on a CPU. No paid API, online account, embedding model or dedicated GPU is required.

Choose a local profile at every launch. Each has its own chats, memory, document search, permissions and settings. **Use a password for privacy. Losing it permanently loses access.** An empty password allows anyone with access to the files to reopen the profile. [Understand profile protection and its limits](docs/PROFILE_SECURITY.md).

![Fullscreen profile picker with three synthetic names and a padlock next to İpek](docs/images/profiles.png)

In Chat, choose **Instant**, **Auto** or **Deep**. Ask a question about a selected document or calculate from labeled records. For an indexed total, **Actions** shows the source revision, evidence, arithmetic and overall answer checks, along with the selected rows and operations. [Try a worksheet](docs/REASONING.md#try-a-worksheet) or [compare walking and driving totals](docs/REASONING.md#calculate-from-labeled-records).

## Run an existing installation

```bash
./run_lynx_gui.sh
```

The launcher resolves its own directory. Use `./run_lynx_gui.sh --version` to check the installation without starting a server. The legacy text client is available through `.venv/bin/python lynx.py`. The desktop provides the full memory, search, streaming and voice controls.

**Before upgrading from 0.2.1 or 0.3.0**  Close all clients. Preserve the old installation and a consistent, independently protected copy of the data and the project's `playground/`. Both versions saved notes there even with a custom `LYNX_DATA_DIR`. Choose **Adopt existing Lynx data** before creating the first profile. If Lynx moved, enter the original project folder and choose **Review inventory**. Check every filename. A playground suggested by a custom folder named `data` needs an explicit choice even if it is the only one. Choose **Leave out all playground files** to exclude it, or cancel to investigate. Suggestions and partial selections never qualify for cleanup.

**Choosing protection**  An intentionally blank password on a fresh form leaves the profile and backup accessible to anyone with the files. If you entered a password, a failed creation or adoption clears both fields. Re-enter and confirm it or explicitly choose **Use no password for this profile and its backups**. Correcting a name or accepting missing notes keeps the original protection request in effect. Check the live profile and [restore the migration archive separately](docs/MIGRATION.md#restore-a-backup) before considering cleanup. Originals stay in plaintext.

**Already on 0.4.0 or 0.4.1**  Keep the existing vault, password, local assets, compatible server and dependency pins. Check that your profile and each backup have the protection you intended. Earlier migration manifests cannot authorize deletion. Preserve the originals and follow the [recovery guidance](docs/MIGRATION.md#existing-040-and-041-profiles). An update cannot restore missing content or protect earlier unprotected archives.

**0.5.1 corrective release candidate**  Independent validation is pending. Hold personal upgrades. Calculations use the original passages in existing indexes, including protected profiles. The update requires no migration, reindex, new dependency, model or settings change. Refresh Sources after editing a file.

Ask “In my notes, how much distance did I walk in total?” With `Monday walking distance: 7 km` and `Tuesday walking distance: 11 km`, both records support 18 km. Append `- Cancelled after I missed the bus.` and only Monday's 7 km remains. Appending `- The bus was cancelled.` instead leaves both walks intact. For “Notlarımda yürüdüğüm toplam mesafe nedir?”, try `Pazartesi 7 km yürüdüm.`, `Salı 11 km yürüdüm.` and `- Bu yürüyüşü yapmadım.` on separate lines.

Keep one labeled measurement per line. A warning such as `Duplicate entry.` or `Mükerrer kayıt.` leaves the valid records in doubt. Lynx asks which entries to use and withholds the subtotal from **Actions**, chat history and speech. The source read can still be verified.

Lynx keeps a temporary record of measurements and corrections in document order. A separate check reads the full requested index scope before calculation and again before accepting the answer. Estimates, limits, unfinished goals, unclear ownership, routes without a completed trip and conflicting changes can require clarification. See the [bilingual examples and limits](docs/REASONING.md#calculate-from-labeled-records) and [validation status](PROJECT_STATUS.md#051-validation-status).

## New installation

The target environment is Debian 13, Python 3.13 and a recent llama.cpp build. Install Git, CMake, a C++ compiler and Python venv support. The following setup downloads software dependencies. It does not download model weights.

```bash
git clone --branch codex/lynx-development https://github.com/passion00/lynx.git
cd lynx
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
git clone https://github.com/ggml-org/llama.cpp.git llama.cpp
cmake -S llama.cpp -B llama.cpp/build -DGGML_NATIVE=ON
cmake --build llama.cpp/build --target llama-server -j2
./run_lynx_gui.sh
```

Create or select a profile. In **Settings → Model & reasoning**, enter a local `.gguf` path or an already cached Hugging Face model identifier. Relative paths start at the repository root. The default identifier is `llmware/qwen3-4b-instruct-gguf:Q4_K_M`. The default context is 4,096 tokens and GPU offload is zero. An uncached selection produces a startup error. Settings and conversation history remain accessible so you can select a model and retry.

The managed server binds to `127.0.0.1:8081` by default. **Settings → Server** controls loopback address, port, startup timeout, model inactivity timeout and Wikipedia timeout. A profile requires a free port for its own llama.cpp process. Lynx leaves independent servers running. Changing server settings restarts the managed process. Use a [llama.cpp server build](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) with `--offline`, `-np 1`, `--cache-ram 0` and `--api-key-file` support. The earlier 0.2.1 measurements used llama.cpp `7c082bc41`. Template and thinking controls depend on the server and model. Check **Actions** for the actual fallback.

The pinned storage dependencies are `sqlcipher3==0.7.0`, `argon2-cffi==25.1.0` and `cryptography==51.0.1`. The Debian 13 x86-64 build requires working SQLCipher 4 support in the Python binding. Missing encryption support stops profile access. See [storage checks](docs/PROFILE_SECURITY.md#storage-format).

## Using the desktop

The picker opens fullscreen. Use the **top-right restore button** or **F11** to toggle windowed mode. **Escape** navigates back. **Create Profile** asks for a name and optional password. The Testing checkbox enables a confirmed reset for that profile only. **Guest** opens a temporary in-memory session. **Lock** or **Ctrl+L** hides the session immediately, closes its work and returns to the picker. **Settings → Privacy & security** includes rename, password changes and backup. **Restore** on the picker creates a separate profile.

After unlocking, Home opens while the model starts. Use the mouse, **↑** and **↓**, or **Tab** to choose an action and **Enter** to open it. **Continue** resumes the current chat or latest usable history. A fresh profile starts on **New Chat**. The bottom strip shows model and startup status. **Retry server** appears if startup fails.

![Home with Continue selected and the bundled wallpaper](docs/images/home.png)

![Chat with a fictional English and Turkish exchange](docs/images/chat.png)

Click the **LYNX** wordmark or press **Escape** to go Home. If the conversations panel is open, Escape closes it first. **Continue** keeps the draft, attachments, transcript, scroll position and any streaming reply. Chat switching waits for that reply to finish or be stopped.

Choose **Settings → Appearance** to preview fonts, text size, wallpaper, independent Home and Chat opacity, accent color and reduced motion. **Apply** saves just the appearance preferences, **Cancel** restores the previous view and **Restore Defaults** previews the profile defaults. See the [desktop guide](docs/COLD_SIGNAL.md) for settings, keyboard controls and screenshots.

**Exit**, the window close button, **Alt+F4** and **Ctrl+Q** share one cleanup path. A launch with no completed turn skips summarization. If Lynx starts an optional summary on exit, use **Skip summary** or let it cancel automatically after 30 seconds. The window stays visible until cleanup finishes.

## Chat and memory

- Set **Default reasoning** in **Settings → Model & reasoning**. The Chat selector overrides it for this session. **Send** takes a snapshot. Auto handles a greeting in one generation. Recognized calculations can finish without inference. Deep requests assumptions and a check, and may take longer. It cannot guarantee correctness.
- **Stop Generation** interrupts planning, local tools and streaming. Partial replies stay visible as interrupted text until the chat reloads. Only completed replies enter SQLite and speech. The temporary thinking panel clears after the turn. Cited replies appear after the final source checks.
- Try `1/3 + 1/6`, `2,5 km kaç metredir?`, `sin(30 deg)`, `solve x² − 5x + 6 = 0` or `differentiate x^3 at x=2`. See [supported operations, inputs and limits](docs/REASONING.md#calculator).
- **Context** shows an approximate budget while typing. On Send, Lynx counts the actual prompt with the local tokenizer when available. The tooltip shows the reply reserve and omitted items. If required input cannot fit, the draft and selected files remain available for revision.
- Open **Conversations** from Home or the top-left menu in Chat. Search titles and messages and select a hit to jump to the highlighted message. **Rename** protects a title from automatic changes. **Delete** asks for confirmation and keeps saved facts independent of the deleted conversation.
- Open **Memory Manager** with **Ctrl+M**. Search by text and category, review conflicts and sources, add or edit a fact, or disable and reactivate it. Facts and descriptive titles are processed after a completed answer. A short initial title is available immediately.
- Under **Settings → Memory**, choose the maximum recalled items per turn, default 4. Zero turns off cross-chat retrieval for prompts. Active chat history and fact collection continue. Optional semantic search requires a user-managed loopback embedding endpoint and is off by default.

**Forgetting a fact** deletes it and its cached vector. Lynx disables matching duplicates. To prevent an old paraphrase from restoring it, the confirmation also excludes all existing chat text and summaries from future automatic context, including the open chat. Other saved facts and new turns remain available. You can still read and search the original transcripts. See [how memory works](docs/MEMORY_ARCHITECTURE.md).

See [search and source navigation](docs/COLD_SIGNAL.md#search-and-source-navigation) for examples.

## Files and network access

**Sources → Add file…** or **Add folder…** creates a named local collection. TXT, Markdown, text PDF and DOCX are supported. The index lives in the active profile database. Refresh after editing. Disabled, changed or deleted sources cannot supply new passages. **Clear text** empties an index and **Remove** deletes the collection. Neither changes originals or earlier chat history. See the [source controls and privacy guide](docs/COLD_SIGNAL.md#project-sources).

After adopting a 0.3.0 collection, check a search and open a citation in both the live profile and the separate restore. A verified playground source reads the private note in that unlock. If Sources reports a private note it cannot verify, keep the originals and follow the [collection checks](docs/MIGRATION.md#check-indexed-notes).

The **paperclip** attaches up to ten text files to the next turn. Each file must fit 128,000 bytes and 22,000 characters. The combined text limit is also 22,000 characters. Binary, oversized or unreadable selections stop the request. Invalid UTF-8 produces a warning. A completed reply clears the selection. Open **Settings → Files & permissions** for command help.

For larger supported documents, select **Search passages** in the attachment row. This uses a temporary index for those files instead of full-text attachment input or the active collection. A saved answer can quote the selected text.

Use a natural-language request such as “List the files in my Documents folder” or an explicit command.

```text
read file: ~/Documents/notes.txt
ls: ~/Documents
search files: notes in ~/Documents
search text: garden in ~/Documents
write playground: notes/example.txt <<< A new local note
read file: playground/notes/example.txt
```

The permission manager blocks sensitive locations, virtual filesystems, other profiles and linked private files. **Files & permissions** lets you disable external reads and new playground notes separately. Only an explicit playground command can request a write. It requires a working audit record and creates a new note inside the current database. The `playground/` prefix is a virtual path. Model plans and documents cannot authorize writes, network calls or shell commands.

An explicit request such as `wiki: Saturn` sends the search term to Wikipedia and fetches an article summary. Use ordinary chat for offline operation. The optional embedding service receives queries and active fact text locally. Choose a trusted service.

## Voice

Piper is optional. Select an installed shared read-only `.onnx` voice with its matching `.onnx.json` under **Settings → Voice**. The default pair is `en_GB-northern_english_male-medium` under `data/voices/`. You can enter the full path to an existing voice in a shared location. Lynx never downloads a voice or model on startup.

The **speaker** in the Chat header toggles Piper. With speech enabled, **Stop Voice** beside Send stops playback. Audio uses `pw-play`, `paplay` or `aplay`. Speech uses an anonymous Linux memory file and a local player. Reopened messages, interrupted answers and reasoning are silent. Lynx does not use a microphone.

## Data and diagnostics

The default data root is `data/` next to the application. Set `LYNX_DATA_DIR` before launch to use a separate catalog. Both clients still require explicit selection and unlock. The terminal supports `lock`, `switch` and `kill`. Use a private terminal because the terminal emulator controls scrollback.

Profile names, lock status and minimal unlock metadata are visible. SQLite data, settings, indexes, note contents, imported assets and audit records use a per-profile vault. Original documents, previous copies and operating system storage remain separate. [Review the security boundaries](docs/PROFILE_SECURITY.md#what-stays-outside) and [test a restore](docs/MIGRATION.md#restore-a-backup) before relying on a backup.

Diagnostics stay in memory. The managed model runs with offline flags. Both clients set `ORT_DISABLE_TELEMETRY=1` before native imports for supported ONNX Runtime builds. Speech stays lazy and also calls the runtime opt-out before loading Piper. A previous network alert remains unattributed. See [offline behavior and the open alert](docs/PROFILE_SECURITY.md#offline-behavior-and-the-open-alert).

**Settings → Diagnostics** shows in-memory timings, generation counts, context usage and server throughput when reported. See [performance](docs/PERFORMANCE.md), [project status](PROJECT_STATUS.md) and the [changelog](CHANGELOG.md).

## Bilingual evaluation

Validate the 100 synthetic cases without a model, server or network. A valid exam prints `VALIDATED 100`.

```bash
.venv/bin/python tools/benchmark_reasoning.py --validate-only
```

For inference, supply a local GGUF and the existing built server. Omit the limit to run all cases. Repeat a selection with the same model, seed and context to compare modes.

```bash
model=/path/to/local-model.gguf
.venv/bin/python tools/benchmark_reasoning.py --gguf "$model" --mode auto --limit 5
.venv/bin/python tools/benchmark_reasoning.py --gguf "$model" --mode auto
for mode in instant auto deep; do
  .venv/bin/python tools/benchmark_reasoning.py --gguf "$model" --mode "$mode" \
    --category tools --repeat 2 --context 4096 --seed 17
done
```

Use `--case tools-07` for one scenario or `--category uncertainty --review` in a terminal to inspect manual responses. The JSON lines separate scored results, missing tools, manual review, skipped cases, failures and timeouts. [Evaluation design and measurements](docs/PERFORMANCE.md#reasoning-evaluation-in-030) explain the denominators and comparison conditions.

## Optional live desktop checks

Use an existing offline llama-server build and a local Qwen3 4B Q4_K_M file. These checks run separately from unit discovery. They create disposable, password-protected Testing profiles, use free loopback ports, start a fresh Python process for each restart and replace the speech sink. They do not download a model or play audio.

```bash
export LYNX_TEST_GGUF=/path/to/Qwen3-4B-Q4_K_M.gguf
.venv/bin/python tools/check_desktop.py --case cat --mode auto --seed 17 --review
.venv/bin/python tools/check_desktop.py --case cat --mode auto --seed 29 --review
.venv/bin/python tools/check_desktop.py --case cat --mode auto --seed 43 --review
.venv/bin/python tools/check_desktop.py --case main --mode instant --seed 17 --review
.venv/bin/python tools/check_desktop.py --case main --mode deep --seed 17 --review
.venv/bin/python tools/check_desktop.py --case all --mode auto --seed 43 --review
```

`cat` also runs the combined question in a separate profile. `all` includes the longer memory scenarios, word problems, labeled choices and indexed notes with both search engines. The checks compare visible text, streamed deltas, persisted answers, speech calls and Actions. The main scenarios include a separate ordinary chat requiring streamed model output. The seed is passed to the server. Exact wording may vary.

`--review` prints synthetic transcripts and numeric provenance. For selected screenshots, add `--screenshots` with a new output directory outside version control. See [personal recall](docs/MEMORY_ARCHITECTURE.md#personal-questions-in-a-profile) and [everyday questions](docs/REASONING.md#everyday-questions) for limits.

## Development

```bash
.venv/bin/python -m pip check
.venv/bin/python -m compileall -q lynx.py lynx_gui.py lynx_core tests tools
./run_lynx_gui.sh --version
.venv/bin/python lynx.py --version
.venv/bin/python tools/benchmark_reasoning.py --validate-only

run_lynx_full_suite() (
    set -eu
    umask 077
    profile=$(mktemp -d)
    trap 'rm -rf -- "$profile"' EXIT
    export HOME="$profile" TMPDIR="$profile" LYNX_DATA_DIR="$profile/data"
    export XDG_CACHE_HOME="$profile/cache" XDG_CONFIG_HOME="$profile/config"
    export XDG_DATA_HOME="$profile/data-home" XDG_STATE_HOME="$profile/state"
    export XDG_RUNTIME_DIR="$profile"
    export QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR="$1"
    .venv/bin/python -m unittest discover -s tests -v
)
standard=0
scaled=0
run_lynx_full_suite 1 || standard=$?
run_lynx_full_suite 1.5 || scaled=$?
printf 'Full suite exit codes at 100%% and 150%% are %s and %s\n' "$standard" "$scaled"
test "$standard" -eq 0 && test "$scaled" -eq 0
```

Tests use synthetic data in disposable homes and loopback HTTP fixtures. They need no model, internet or audio device. Validation checks the exam format only. See [AGENTS.md](AGENTS.md) for repository guidance.

## License

The repository currently has no project license. [Piper](https://github.com/OHF-Voice/piper1-gpl), the selected voice and the language model have their own terms.

The [Cold Signal asset credits](assets/CREDITS.md) identify the independently generated wallpaper, font sources and both SIL Open Font License notices. Lynx registers Orbitron and Oxanium locally for the running application.
