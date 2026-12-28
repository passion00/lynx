# Performance and reproducibility

## Measured desktop latency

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

Run the separate managed-server check with the model already selected in Lynx.

```bash
.venv/bin/python tools/benchmark.py --managed-smoke
```

It copies the inference settings into a temporary profile, chooses a free local port and checks startup, deferred extraction with provenance, automatic titling, English and Turkish cross-chat recall, live cancellation, recovery after stopping the managed server, temporary attachment reading and shutdown. It expects a chat model that can follow the synthetic instructions. It never loads private chats or plays audio.

## Reading the diagnostics

Open **Tools → Performance diagnostics**. Measurements stay in memory and exclude prompts, tokens as text, file paths and answers.

- **First visible text** runs from Send to the first nonblank assistant content inserted into the conversation. The final reply is used if the server supplies a single chunk.
- **Total response time** runs from Send through saving and displaying the completed reply. The harness observes the Send control becoming available. **Idle** additionally waits for deferred work.
- **Answer generation** measures the streaming request. Server speed uses llama.cpp's reported prediction rate when present. Foreground generation counts reset on each turn. Background counts run for the session. Health, template, tokenizer and embedding requests are separate from chat generations.
- **Memory retrieval** includes lexical scoring and optional vector work. The context indicator counts prompt tokens against the configured window. A leading ≈ indicates a conservative estimate. Actual server usage replaces the preflight count when reported.

## How scheduling and budgeting work

One foreground turn or one background task owns inference. A new turn interrupts a running helper by closing its loopback transport. SQLite work flags preserve unfinished jobs for later. The managed server runs a single slot with a 128 MiB prompt-cache budget. Greetings skip extraction and descriptive titles. Explicit file commands run directly. Likely natural-language filesystem requests can add one foreground routing call.

Lynx renders the chat template and tokenizes it locally when the server supports `/apply-template` and `/tokenize`. Otherwise it estimates one token per UTF-8 byte plus role and template overhead. Automatic output reservation is a quarter of the window, capped at 2,048 tokens. The desktop allows generation to use the remaining free space. An explicit maximum reserves that many tokens.

The system prompt, current message, selected attachments and requested tool results must fit intact. Ranked facts and recent complete exchanges are fitted next. Older history may be dropped or represented by a stored summary. A very large memory can be skipped to retain smaller useful evidence. Overflow is shown to the user, with the draft and attachments preserved.

## Offline archive benchmark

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
