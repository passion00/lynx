# Memory architecture

Lynx 0.4.2 separates the visible transcript, the context sent on one turn, explicitly selected documents and durable memories. A chat can remain readable and searchable even when its text is ineligible for automatic recall.

## Session ownership

The picker reads public catalog metadata. Only explicit unlock binds a profile session. Each persistent profile owns one SQLCipher database, including search and settings. Guest uses a separate in-memory database with a private anchor connection. Qt workers and the deferred scheduler capture the originating session when created. They bind that exact session on their own threads and open their own SQLite handles. Conversation and message IDs are meaningful only inside that database.

## Life of a turn

1. The GUI inserts the user message and passes its ID and conversation ID to a foreground worker. The worker preempts background inference and reads eligible history on a separate SQLite connection.
2. `ForegroundTurn` resolves explicit commands and bounded local actions inside the same scheduler slot. A direct result can finish without generation. When a model answer is needed, `memory_retriever.py` collects ranked evidence. The current message and facts derived from it are excluded. Messages already in the active history are excluded from historical fallback.
3. `context_budget.py` adds clearly delimited, untrusted evidence to a temporary prompt. Files and tool results are separate from stored messages. Only completed visible replies are saved. Temporary thinking content stays out of storage and Piper.
4. The reply transaction marks eligible user rows with `needs_facts` and `needs_title`. A single background worker reads batches of at most eight ID pairs by default. The SQLite flags survive cancellation, a full batch or restart. One retry is allowed for failed extraction on a later wake.
5. Each extracted fact is checked against the source row and its recall eligibility before insertion. A deleted source cannot receive a late result. Manual titles win over deferred generation.

### Selected documents

The active database stores named roots, file identity, revision, content digest, original passages, location labels, normalized terms and optionally FTS5 entries. Entering a profile starts with no collection selected. Chats and saved facts never become a project collection automatically. The document index does not use the embedding endpoint. Temporary passage attachments use an in-memory index and are re-read only through a current reference.

For [adopted private notes](MIGRATION.md#check-indexed-notes), `private_sources.py` stores the verified correspondence or an unresolved entry in an encrypted profile object. This preserves the original document rows. A restore keeps these bindings and receives a fresh identity. Collection access uses a virtual note permission check, reads from the bound session and verifies the bytes. Unresolved entries produce `Collection.issues` and cannot supply passages. Citation handles carry an in-memory token specific to an unlock, so identical document and passage IDs in another copy do not transfer access.

Calculations filter whole rows before the passage limit, track the collection generation, and check for changes to the set of files. The application checks permission, no-follow containment, metadata and digest before reusing a passage. It checks again before returning an answer or displaying an excerpt. A refresh owns a collection generation number. Clearing, disabling, removing or starting a new refresh invalidates earlier writers. The final generation check occurs under the same SQLite write lock as the update. Removing a collection cascades to its documents and passages. A cancelled refresh may retain already committed documents.

The user message and completed visible answer follow the usual transcript rules. Source-backed answers use the existing `recall_allowed=0` flag, keeping quoted documents out of subsequent automatic context and summaries. The transcript remains searchable. Tool turns do not schedule model-based extraction or title generation. The immediate title comes from the conversation. Plans, source handles and intermediate results have no chat database representation. Only the completed visible answer can go to Piper.

For recognized single-valued conflicts between retrieved memory and a selected passage, Lynx asks which to use. This heuristic can miss differently phrased claims. Turning recall off prevents cross-chat evidence. Disabling or forgetting a fact does not edit an independently selected file. Removing a collection does not delete an earlier quote from history, erase a backup or forget a saved fact.

### Closing a desktop session

Home and Chat share a single active conversation. Opening either page or reviewing a previous transcript does not count as a completed turn. At exit, the desktop requests a summary of eligible text only if the active conversation received a saved reply in this run and there is no active request. **Skip summary** interrupts the loopback request, as does the 30-second summary deadline. A cancellation check precedes summary storage. The worker ends the conversation even when the optional summary fails.

Lock hides the existing view immediately, skips summarization and stops foreground work, speech and indexing. No other profile can open until cleanup succeeds. A new unlock creates a new view and scheduler. Stopping background inference leaves unfinished work flagged on the original rows. Each worker uses a separate SQLite connection. The GUI closes its connection after all workers are finished. See the [desktop guide](COLD_SIGNAL.md#closing-lynx).

## Personal questions in a profile

For supported English and Turkish questions, the desktop resolves each requested attribute before starting visible generation. For example, knowing a cat's name, age and coat color supports those three answers. Its eye color remains unknown. A combined question can receive the known name and an explicit gap. An ambiguous reference such as “my cat” after two cats are named prompts a clarification.

- `personal_claims.py` parses positive user statements into separate subject, attribute and value records. A pronoun needs one local referent. Questions, quotations and hypothetical colors supply no new value. Clear declarations can be confirmed directly. Ordinary conversation and mixed requests retain the normal generation path.
- `personal_memory.py` checks up to 200 recent user rows and looks up eligible saved facts by key. It resolves a name to a relation only when the link is unambiguous. It orders the evidence by the original statement or explicit edit, so a delayed extraction cannot undo a correction. A pending assertion can answer the next chat immediately. The deferred worker still calls the local model and separately checks covered attributes against the source. For a statement it can parse completely, it saves only the explicit declarations. Personal model suggestions imported through the legacy API without a source row remain inactive pending review.
- Only current, eligible user evidence can establish a covered value. Assistant replies, summaries, similarity scores and the suggested answer inside a question cannot establish it. Saved direct replies remain readable, with automatic recall disabled for that assistant row. The speech service receives the same completed answer.
- At **0** cross-chat items, a new chat starts without recalled personal details. Eligible statements in the current chat remain available. **Disable**, **Forget** and explicit edits still use the existing memory controls. The repair uses the existing tables and indexes without changing the database version.

This is a bounded grammar for common relatives, pets and attributes such as name, age, eyes, coat, collar, breed, birthday, weight and preferences. Unfamiliar wording, very long messages and distant references can fall outside it. Check important saved details in **Memory Manager**. The standalone, unprofiled evaluation path still exercises lexical retrieval and model generation for an isolated name question.

## Retrieval and corrections

`memory_text.py` case-folds text, handles Turkish dotted and dotless I, strips diacritics and maps common English and Turkish terms and inflections to shared words. The original text is preserved. Indexed terms in `fact_terms` make older facts eligible even outside a recent-message window.

The lexical ranker checks entities and requested attributes before scoring shared terms, matched phrases, category and coverage. Confidence scales the score. Timestamp and ID break ties. A question about a cat's name therefore retrieves Luna even if a newer fact names the user's father Alex. Results carry fact, chat and message IDs when available. Normalized overlap and single-valued keys suppress repetition. The default is four items, configurable from 0 to 20.

- Recognized single-valued claims include names, residence and favorite color. A new supported value deactivates an older one and links it through `superseded_by`. Older competing rows stay available for review. When a legacy database has several active values, the most recently updated eligible one wins without altering the original fields.
- A newly submitted claim with confidence below 35% starts inactive. A user can approve it explicitly. Edits, disabling and supersession exclude stale source material from future prompts.
- While extraction is pending, the ranker checks up to 32 recent pending user rows for clear declarations. A newer correction can override a saved value before the model finishes extracting it. Unrelated statements and questions do not replace durable facts.
- If there is no ranked fact or pending evidence, Lynx scores individual eligible sentences from recent summaries and user messages. This fallback is bounded. It excludes direct questions and assistant messages.
- The matcher is heuristic. Multiple pets, ambiguous pronouns, translated names and implicit corrections may require review in **Memory Manager**. Use a manual edit to resolve uncertain values.

## Optional local embeddings

Enable **Use local embeddings** under **Settings → Memory** only for a service you trust. Set its loopback HTTP or HTTPS endpoint, including the port and path, and model identifier. The default URL is `http://127.0.0.1:8082/v1/embeddings`. Lynx does not start a second model or fetch weights.

The endpoint accepts a JSON object with `model` and `input` (an array of strings). It returns `data` entries with a zero-based `index` and numeric `embedding`. Each retrieval sends the query and up to eight missing active facts in one request. Query vectors are temporary. Lynx validates finite, nonzero vectors of consistent width, normalizes them and stores packed float32 fact vectors in `fact_embeddings`. The local cache is keyed by fact and provider identity.

Cosine similarity of at least 0.78 adds evidence to lexical scores, subject to entity and attribute checks. A high similarity can surface a paraphrase with no shared terms. The implementation scans compatible cached vectors locally. It is intended for personal collections. Cache filling spans multiple queries. A change of endpoint, model ID or vector width causes incremental regeneration. Edits and active-state changes invalidate vectors by trigger. Deletion cascades. Replacing a model behind the same ID with the same width requires a new model ID to force a refresh.

Requests bypass proxy settings and reject redirects. Invalid URLs, malformed responses, excessive output and connection errors leave lexical retrieval available. Disabling semantic search stops embedding requests. Previously cached vectors remain in the local database.

## Memory controls and privacy

**Disable** keeps a reversible fact. **Reactivate** makes it eligible and resolves recognized competing values. **Forget** requires confirmation and deletes the selected row, its terms and vector. Recognized duplicate facts are disabled. No forgotten-text blacklist is kept.

To prevent resurfacing through arbitrary paraphrases, forgetting also marks **all existing messages and summaries in this profile** ineligible for automatic context, including the current chat, and clears their pending jobs. This deliberately reduces automatic historical recall. It leaves unrelated durable facts and later turns available. Existing conversations are still readable and searchable. Deleting a conversation separately removes its messages and summaries, while independently saved facts lose their source links. Backups remain private copies of their original contents. These operations do not promise secure erasure of storage media.

Title and transcript search uses a contentless SQLite FTS5 trigram index maintained by triggers. Short queries and SQLite builds without the required tokenizer use a case- and accent-folded substring scan. Search terms are treated literally. Search is an explicit user action and does not add results to prompts.

## Backup and migration

Earlier upgrades of minimal facts could reach chat schema 4 with a missing creation time. Adoption keeps that value as SQL `NULL` and preserves the source conversation and message IDs. Memory Manager shows unknown dates explicitly. Searches and recall still use the text and provenance. A new fact records both timestamps. Later edits can supply a modification time while the creation time stays unknown.

The profile format wraps the schema 4 chat tables and stores the document tables, settings, private objects and permissions alongside them. Standard SQLite cannot open a locked profile. Use the per-profile **Backup** and **Restore** actions. [Migration and recovery](MIGRATION.md) describes opt-in adoption of 0.2.1 and 0.3.0 without rewriting the originals. [Profile security](PROFILE_SECURITY.md) explains password loss, storage, session isolation and remaining plaintext boundaries.
