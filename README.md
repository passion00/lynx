# Lynx 0.3.0 · Intelligence & Reasoning

Lynx is a local-first personal assistant for Linux. The PySide6 desktop streams answers from llama.cpp, remembers facts across conversations in SQLite and can speak completed replies through Piper. Ordinary chat runs offline. No paid API, account, embedding model or dedicated GPU is required.

Choose **Instant**, **Auto** or **Deep** in Chat. Use **Sources** to select a worksheet folder, then ask “Find exercise 3 in my MAT219 notes, check my solution and explain the error.” Click a reference to read the passage. **Actions** shows the operations, checks and limitations. [Try a worked example](docs/REASONING.md#try-a-worksheet).

![Cold Signal Home with Continue selected and the bundled wallpaper](docs/images/home.png)

## Run an existing installation

```bash
./run_lynx_gui.sh
```

The launcher resolves its own directory. Use `./run_lynx_gui.sh --version` to check the installation without starting a server. The legacy text client is available through `.venv/bin/python lynx.py`. The desktop provides the full memory, search, streaming and voice controls.

**Upgrading from 0.2.x** — Close Lynx and [back up the private profile](docs/MEMORY_ARCHITECTURE.md#backup-and-migration) before updating. In the updated checkout run `.venv/bin/python -m pip install -r requirements.txt` in the project environment and check `./run_lynx_gui.sh --version`. The new local libraries are SymPy 1.14.0, mpmath 1.3.0, pypdf 7.4.2 and defusedxml 0.7.1. Keep the existing model, voices and bundled assets. Chat schema 4 is unchanged. Older settings default to Auto. No collection is selected on launch. The document cache can be rebuilt separately.

For an existing Git installation, confirm the published revision and check that the local development branch is clean and has no divergent commits. Use a fast-forward update only. Keep the previous version and backup until you have tested the upgrade. If you revert, close Lynx first. The document cache in `sources/` is independent of the chat database.

**Upgrading from 0.1.0** — Keep your existing data directory, model and voices. Close other Lynx processes and make a consistent SQLite backup before opening an existing database. Opening it upgrades the schema in place. See [backup and migration](docs/MEMORY_ARCHITECTURE.md#backup-and-migration) for the command and recovery procedure.

## New installation

The target environment is Debian 13, Python 3.13 and a recent llama.cpp build. Install Git, CMake, a C++ compiler and Python venv support. The following setup downloads software dependencies. It does not download model weights.

```bash
git clone --branch codex/lynx-development https://github.com/passion00/lynx.git
cd lynx
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
git clone https://github.com/ggml-org/llama.cpp.git llama.cpp
cmake -S llama.cpp -B llama.cpp/build -DGGML_NATIVE=ON
cmake --build llama.cpp/build --target llama-server -j2
./run_lynx_gui.sh
```

In **Settings → Model settings → Model**, enter a local `.gguf` path or an already cached Hugging Face model identifier. Relative paths start at the repository root. The default identifier is `llmware/qwen3-4b-instruct-gguf:Q4_K_M`. The default context is 4,096 tokens and GPU offload is zero. An uncached selection produces a startup error. Settings and conversation history remain accessible so you can select a model and retry.

The managed server binds to `127.0.0.1:8081` by default. The **Server** tab configures loopback address, port, startup timeout, model inactivity timeout and Wikipedia timeout. Server changes restart the managed process. A healthy server already listening there is reused and stays running on exit. Match its model and context settings to Lynx. Version 0.2.1 used llama.cpp `7c082bc41`, with `--offline`, `-np 1` and `--cache-ram` support. Template and separate thinking controls depend on the server and model. Check **Actions** for the actual fallback.

## Using the desktop

Home opens while the local model starts. Use the mouse, **↑** and **↓**, or **Tab** to choose an action and **Enter** to open it. **Continue** resumes the current chat or the latest usable history. A fresh profile starts on **New Chat**. The bottom strip shows the configured model and startup status. **Retry server** appears if startup fails.

![Chat with a fictional English and Turkish exchange](docs/images/chat.png)

Click the **LYNX** wordmark or press **Escape** to go Home. If the conversations panel is open, Escape closes it first. **Continue** keeps the draft, attachments, transcript, scroll position and any streaming reply. Chat switching waits for that reply to finish or be stopped.

Choose **Settings → Appearance** to preview fonts, text size, wallpaper, independent Home and Chat opacity, accent color and reduced motion. **Apply** saves just the appearance preferences, **Cancel** restores the previous view and **Restore Defaults** previews the profile defaults. See the [desktop guide](docs/COLD_SIGNAL.md) for settings, keyboard controls and screenshots.

**Exit**, the window close button, **Alt+F4** and **Ctrl+Q** share one cleanup path. A launch with no completed turn skips summarization. If Lynx starts an optional summary on exit, use **Skip summary** or let it cancel automatically after 30 seconds. The window stays visible until cleanup finishes.

## Chat and memory

- Set **Default reasoning** in **Settings → Model settings → Model**. The Chat selector overrides it for this session. **Send** takes a snapshot. Auto handles a greeting in one generation. Recognized calculations can finish without inference. Deep requests assumptions and a check, and may take longer. It cannot guarantee correctness.
- **Stop Generation** interrupts planning, local tools and streaming. Partial replies stay visible as interrupted text until the chat reloads. Only completed replies enter SQLite and speech. The temporary thinking panel clears after the turn. Cited replies appear after the final source checks.
- Try `1/3 + 1/6`, `2,5 km kaç metredir?`, `sin(30 deg)`, `solve x² − 5x + 6 = 0` or `differentiate x^3 at x=2`. See [supported operations, inputs and limits](docs/REASONING.md#calculator).
- **Context** shows an approximate budget while typing. On Send, Lynx counts the actual prompt with the local tokenizer when available. The tooltip shows the reply reserve and omitted items. If required input cannot fit, the draft and selected files remain available for revision.
- Open **Conversations** from Home or the top-left menu in Chat. Search titles and messages and select a hit to jump to the highlighted message. **Rename** protects a title from automatic changes. **Delete** asks for confirmation and keeps saved facts independent of the deleted conversation.
- Open **Memory Manager** with **Ctrl+M**. Search by text and category, review conflicts and sources, add or edit a fact, or disable and reactivate it. Facts and descriptive titles are processed after a completed answer. A short initial title is available immediately.
- Under **Settings → Model settings → Memory**, choose the maximum recalled items per turn, default 4. Zero turns off cross-chat retrieval for prompts. Active chat history and fact collection continue. Optional semantic search requires a user-managed loopback embedding endpoint and is off by default.

**Forgetting a fact** deletes it and its cached vector. Lynx disables matching duplicates. To prevent an old paraphrase from restoring it, the confirmation also excludes all existing chat text and summaries from future automatic context, including the open chat. Other saved facts and new turns remain available. You can still read and search the original transcripts. See [how memory works](docs/MEMORY_ARCHITECTURE.md).

See [search and source navigation](docs/COLD_SIGNAL.md#search-and-source-navigation) for examples.

## Files and network access

**Sources → Add file…** or **Add folder…** creates a named local collection. TXT, Markdown, text PDF and DOCX are supported. The separate plaintext index lives under `sources/` in the private profile. Refresh after editing. Disabled, changed or deleted sources cannot supply new passages. **Clear text** empties an index and **Remove** deletes the collection. Neither changes originals or earlier chat history. See the [source controls and privacy guide](docs/COLD_SIGNAL.md#project-sources).

The **paperclip** attaches up to ten text files to the next turn. Each file must fit 128,000 bytes and 22,000 characters. The combined text limit is also 22,000 characters. Binary, oversized or unreadable selections stop the request. Invalid UTF-8 produces a warning. A completed reply clears the selection. Open **Settings → Autonomous file tools** for command help.

For larger supported documents, select **Search passages** in the attachment row. This uses a temporary index for those files instead of full-text attachment input or the active collection. A saved answer can quote the selected text.

Use a natural-language request such as “List the files in my Documents folder” or an explicit command.

```text
read file: ~/Documents/notes.txt
ls: ~/Documents
search files: notes in ~/Documents
search text: garden in ~/Documents
write playground: notes/example.txt <<< A new local note
```

File operations go through the local permission manager. It blocks sensitive locations and virtual filesystems and records metadata-only audit events. Only the explicit playground command can request a write. It requires a working audit log and can only create new files under the project’s `playground/`. Plans and documents cannot issue file, network or shell commands.

An explicit request such as `wiki: Saturn` sends the search term to Wikipedia and fetches an article summary. Use ordinary chat for offline operation. The optional embedding service receives queries and active fact text locally. Choose a trusted service.

## Voice

Piper is optional. Select an installed `.onnx` voice with its matching `.onnx.json` file under **Settings → Model settings → Voice**. For a one-time download of the default voice, run the following command.

```bash
mkdir -p data/voices
.venv/bin/python -m piper.download_voices \
  --download-dir data/voices en_GB-northern_english_male-medium
```

The **speaker** in the Chat header toggles Piper. With speech enabled, **Stop Voice** beside Send stops playback. Audio uses `pw-play`, `paplay` or `aplay`. Temporary WAV files are removed after use. Reopened messages, interrupted answers and reasoning are silent. Lynx does not use a microphone.

## Data and diagnostics

The default private directory is `data/` next to the application. Set `LYNX_DATA_DIR` before launch to use a separate profile. Chats, summaries, saved facts, vectors, search indexes and web-source records are stored locally in `lynx.db`. Settings use `settings.json`. Protect this directory and any backups as private plaintext data. The application has no telemetry. Routine logs exclude conversation text, extracted facts, model output and tool contents. A saved reply can contain material quoted from an attachment.

**Settings → Performance diagnostics** displays in-memory timings, generation counts, context usage and server throughput when reported. See [performance measurements and reproduction](docs/PERFORMANCE.md), [development status](PROJECT_STATUS.md) and the [changelog](CHANGELOG.md).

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

## Development

```bash
.venv/bin/python -m compileall -q lynx.py lynx_gui.py lynx_core tests tools
.venv/bin/python -m pip check
(
  profile=$(mktemp -d)
  export HOME="$profile" TMPDIR="$profile" LYNX_DATA_DIR="$profile/data"
  export XDG_CACHE_HOME="$profile/cache" XDG_CONFIG_HOME="$profile/config"
  export XDG_DATA_HOME="$profile/data-home" XDG_STATE_HOME="$profile/state"
  export XDG_RUNTIME_DIR="$profile"
  QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
  QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.5 .venv/bin/python -m unittest discover -s tests -v
)
./run_lynx_gui.sh --version
```

Tests use synthetic data and loopback HTTP fixtures. They need no model or internet access. See [AGENTS.md](AGENTS.md) for repository guidance.

## License

The repository currently has no project license. [Piper](https://github.com/OHF-Voice/piper1-gpl), the selected voice and the language model have their own terms.

The [Cold Signal asset credits](assets/CREDITS.md) identify the independently generated wallpaper, font sources and both SIL Open Font License notices. Lynx registers Orbitron and Oxanium locally for the running application.
