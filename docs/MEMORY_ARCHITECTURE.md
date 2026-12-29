# Memory architecture

Lynx 0.3.0 separates the visible transcript, the context sent on one turn, explicitly selected documents and durable memories. A chat can remain readable and searchable even when its text is ineligible for automatic recall.

## Life of a turn

1. The GUI inserts the user message and passes its ID and conversation ID to a foreground worker. The worker preempts background inference and reads eligible history on a separate SQLite connection.
2. `ForegroundTurn` resolves explicit commands and bounded local actions inside the same scheduler slot. A direct result can finish without generation. When a model answer is needed, `memory_retriever.py` collects ranked evidence. The current message and facts derived from it are excluded. Messages already in the active history are excluded from historical fallback.
3. `context_budget.py` adds clearly delimited, untrusted evidence to a temporary prompt. Files and tool results are separate from stored messages. Only completed visible replies are saved. Temporary thinking content stays out of storage and Piper.
4. The reply transaction marks eligible user rows with `needs_facts` and `needs_title`. A single background worker reads batches of at most eight ID pairs by default. The SQLite flags survive cancellation, a full batch or restart. One retry is allowed for failed extraction on a later wake.
5. Each extracted fact is checked against the source row and its recall eligibility before insertion. A deleted source cannot receive a late result. Manual titles win over deferred generation.

### Selected documents

The separate `sources/index.sqlite3` stores named roots, file identity, revision, content digest, original passages, location labels, normalized terms and optionally FTS5 entries. Opening a new client starts with no collection selected. Chats and saved facts never become a project collection automatically. The document index does not use the embedding endpoint. Temporary passage attachments use an in-memory index and are re-read only through a current reference.

The application checks permission, no-follow containment, metadata and digest before reusing a passage. It checks again before returning an answer or displaying an excerpt. A refresh owns a collection generation number. Clearing, disabling, removing or starting a new refresh invalidates earlier writers. The final generation check occurs under the same SQLite write lock as the update. Removing a collection cascades to its documents and passages. A cancelled refresh may retain already committed documents.

The user message and completed visible answer follow the usual transcript rules. Source-backed answers use the existing `recall_allowed=0` flag, keeping quoted documents out of subsequent automatic context and summaries. The transcript remains searchable. Tool turns do not schedule model-based extraction or title generation. The immediate title comes from the conversation. Plans, source handles and intermediate results have no chat database representation. Only the completed visible answer can go to Piper.

For recognized single-valued conflicts between retrieved memory and a selected passage, Lynx asks which to use. This heuristic can miss differently phrased claims. Turning recall off prevents cross-chat evidence. Disabling or forgetting a fact does not edit an independently selected file. Removing a collection does not delete an earlier quote from history, erase a backup or forget a saved fact.

### Closing a desktop session

Home and Chat share a single active conversation. Opening either page or reviewing a previous transcript does not count as a completed turn. At exit, the desktop requests a summary of eligible text only if the active conversation received a saved reply in this run and there is no active request. **Skip summary** interrupts the loopback request, as does the 30-second summary deadline. A cancellation check precedes summary storage. The worker ends the conversation even when the optional summary fails.

Stopping background inference leaves unfinished work flagged on the original rows. Each worker uses a separate SQLite connection. The GUI closes its connection after all workers are finished. See the [desktop guide](COLD_SIGNAL.md#closing-lynx).

## Retrieval and corrections

`memory_text.py` case-folds text, handles Turkish dotted and dotless I, strips diacritics and maps common English and Turkish terms and inflections to shared words. The original text is preserved. Indexed terms in `fact_terms` make older facts eligible even outside a recent-message window.

The lexical ranker checks entities and requested attributes before scoring shared terms, matched phrases, category and coverage. Confidence scales the score. Timestamp and ID break ties. A question about a cat's name therefore retrieves Luna even if a newer fact names the user's father Alex. Results carry fact, chat and message IDs when available. Normalized overlap and single-valued keys suppress repetition. The default is four items, configurable from 0 to 20.

- Recognized single-valued claims include names, residence and favorite color. A new supported value deactivates an older one and links it through `superseded_by`. Older competing rows stay available for review. When a legacy database has several active values, the most recently updated eligible one wins without altering the original fields.
- A newly submitted claim with confidence below 35% starts inactive. A user can approve it explicitly. Edits, disabling and supersession exclude stale source material from future prompts.
- While extraction is pending, the ranker checks up to 32 recent pending user rows for clear declarations. A newer correction can override a saved value before the model finishes extracting it. Unrelated statements and questions do not replace durable facts.
- If there is no ranked fact or pending evidence, Lynx scores individual eligible sentences from recent summaries and user messages. This fallback is bounded. It excludes direct questions and assistant messages.
- The matcher is heuristic. Multiple pets, ambiguous pronouns, translated names and implicit corrections may require review in **Memory Manager**. Use a manual edit to resolve uncertain values.

## Optional local embeddings

Enable **Use local embeddings** under **Settings → Model settings → Memory** only for a service you trust. Set its loopback HTTP or HTTPS endpoint, including the port and path, and model identifier. The default URL is `http://127.0.0.1:8082/v1/embeddings`. Lynx does not start a second model or fetch weights.

The endpoint accepts a JSON object with `model` and `input` (an array of strings). It returns `data` entries with a zero-based `index` and numeric `embedding`. Each retrieval sends the query and up to eight missing active facts in one request. Query vectors are temporary. Lynx validates finite, nonzero vectors of consistent width, normalizes them and stores packed float32 fact vectors in `fact_embeddings`. The local cache is keyed by fact and provider identity.

Cosine similarity of at least 0.78 adds evidence to lexical scores, subject to entity and attribute checks. A high similarity can surface a paraphrase with no shared terms. The implementation scans compatible cached vectors locally. It is intended for personal collections. Cache filling spans multiple queries. A change of endpoint, model ID or vector width causes incremental regeneration. Edits and active-state changes invalidate vectors by trigger. Deletion cascades. Replacing a model behind the same ID with the same width requires a new model ID to force a refresh.

Requests bypass proxy settings and reject redirects. Invalid URLs, malformed responses, excessive output and connection errors leave lexical retrieval available. Disabling semantic search stops embedding requests. Previously cached vectors remain in the local database.

## Memory controls and privacy

**Disable** keeps a reversible fact. **Reactivate** makes it eligible and resolves recognized competing values. **Forget** requires confirmation and deletes the selected row, its terms and vector. Recognized duplicate facts are disabled. No forgotten-text blacklist is kept.

To prevent resurfacing through arbitrary paraphrases, forgetting also marks **all existing messages and summaries** ineligible for automatic context, including the current chat, and clears their pending jobs. This deliberately reduces automatic historical recall. It leaves unrelated durable facts and later turns available. Existing conversations are still readable and searchable. Deleting a conversation separately removes its messages and summaries, while independently saved facts lose their source links. Backups remain private copies of their original contents. These operations do not promise secure erasure of storage media.

Title and transcript search uses a contentless SQLite FTS5 trigram index maintained by triggers. Short queries and SQLite builds without the required tokenizer use a case- and accent-folded substring scan. Search terms are treated literally. Search is an explicit user action and does not add results to prompts.

## Backup and migration

Version 0.3.0 keeps schema 4 from 0.2.x. Appearance and the reasoning default live in the profile’s JSON settings. Missing or invalid mode preferences default to Auto. No upgrade rewrites chat rows for this feature. Back up the profile including settings and any local customizations before updating. Keep the previous application and consistent backup until the upgrade has been tested. With Lynx closed, the separate document cache can be set aside and rebuilt by selecting the original roots again. The following database procedure also applies to older profiles.

Close running clients first. This command creates a private, consistent snapshot in the active profile using SQLite's backup API.

```bash
.venv/bin/python - <<'PY'
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from lynx_core.paths import DATA_DIR

os.umask(0o077)
source = DATA_DIR / "lynx.db"
assert source.is_file(), "There is no existing database to back up"
folder = DATA_DIR / "backups"
folder.mkdir(exist_ok=True, mode=0o700)
target = folder / datetime.now(timezone.utc).strftime("lynx-%Y%m%dT%H%M%S%fZ.db")
with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
    with closing(sqlite3.connect(target)) as copy:
        original.backup(copy)
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not copy.execute("PRAGMA foreign_key_check").fetchall()
print(target.name)
PY
```

`LynxDatabase` upgrades earlier schemas in a transaction to `PRAGMA user_version = 4`. It adds missing columns, indexes original facts, preserves original IDs and content and defaults pre-existing chat text to recallable. FTS setup is a separate, repeatable operation. New connections enable foreign keys and reuse the schema.

For recovery, close all clients and preserve the current database and any matching journal, WAL and SHM files together in a separate directory. Copy the verified snapshot to the profile as `lynx.db`. Use the matching application version or allow Lynx to migrate it again. Never replace a live database.
