# Profiles and local privacy

Lynx opens a public picker every time. It reads names and lock indicators before it opens any history, preferences or model session. The picker always uses bundled artwork. A blank installation has no pre-created people. **Create Profile** asks for a name and an optional password.

![Profile creation with the optional Testing choice and password-loss warning](images/create.png)

## Choose the right session

| Choice | Access and retention |
| --- | --- |
| Personal with a password | Enter it to unlock. Losing the password permanently loses access to this copy. There is no recovery key, reset, online account or password hint. Use a long, unique password and save it in a trusted password manager. |
| Personal with no password | Anyone with access to the files can reopen it. Lock hides the screen. There is no secret preventing access. |
| Testing | Select **Designate as a Testing profile** at creation. It starts empty. The same password choices apply. A confirmed reset replaces its contents with defaults and keeps the name, identity and protection. Separate backups survive. Naming a personal profile “Testing” gives it no reset capability. |
| Guest | Temporary in-memory database, no backup, no saved preferences on exit. **End Guest**, Lock and Exit discard the session. External services and originals can have their own retention policies. |

Names can include Turkish letters and other printable Unicode. Use 1–48 characters without path separators. Whitespace is trimmed and equivalent names are rejected, including case variants and common dotted and dotless I variants. The directory uses a random opaque ID. Renaming leaves that ID unchanged. **General** changes your speaker label. The assistant remains Lynx and can adjust language, brevity and formality within your conversation.

On a fresh creation or adoption form, leaving both fields blank deliberately creates an open profile. Once you enter either password field, the form remembers the request for protection. Errors clear the fields and their edit histories. Supply a fresh matching pair or explicitly choose **Use no password for this profile and its backups**. The terminal asks for `OPEN` on a blank creation retry after a password was entered. This choice applies only to creating a new profile. It cannot unlock an existing profile or archive. See [older profiles and backups](MIGRATION.md#existing-040-and-041-profiles) if an earlier retry may have left a copy unprotected.

Choose **Settings → Privacy & security** to rename, change a password, create a backup or lock. A protected profile requires the current password for these operations except locking. Enter and confirm a nonempty new password to add or change protection. Lynx locks before replacing the profile and always returns to the picker. Protection cannot be removed by submitting a blank password. Earlier snapshots, previous unprotected copies and old backups keep their original protection. Test a new [backup and restore](MIGRATION.md#back-up-one-profile) after changing a password.

![Privacy and security for an unprotected synthetic personal profile](images/security.png)

## Session boundaries

- **Ctrl+L** or **Lock** immediately replaces the private view with a neutral screen. It stops speech and generation, cancels indexing and deferred inference, waits for running work, closes connections and releases the managed server before allowing another login. A storage operation in progress must settle. Cleanup failure blocks another login until exit.
- Each worker captures the particular unlock session. Each thread opens its own SQLite connection. A new view owns a new scheduler, audio service, action reports, caches and signal targets, even when numeric chat IDs coincide. Unfinished fact and title jobs remain in the originating database. Lock skips the optional exit summary.
- Desktop and terminal share one catalog at `LYNX_DATA_DIR` or the installation's `data/`. Each persistent profile permits one open Lynx session at a time. A different data root still starts locked. The terminal requires private password entry. Use `lock` or `switch` to return to selection. Lynx requests a screen clear on interactive terminals that support it. Terminal scrollback and redirected output can retain earlier text.
- The local file policy excludes vaults, backups, traversal and private aliases. Reads of external files and creation of private notes have separate switches in **Files & permissions**. Existing notes and earlier chat quotes survive a settings change. The virtual path `playground/trip.md` refers only to the active profile. Writes are create-only. Stop ongoing work separately when revoking access.
- An adopted private collection uses only verified mappings inside the vault. An original path or matching basename cannot grant access. Lynx checks the requesting unlock, virtual note permission and digest. An unresolved entry keeps a notice and blocks complete calculations and original cleanup. Each citation belongs to its issuing unlock, even when a restored database contains the same document IDs.
- Model and Piper assets can be shared read-only. Each unlocked session starts its own loopback llama.cpp process with a single slot. RAM prompt caching and prompt reuse are disabled. An independently running server is left alone. Configure a different free port if necessary. Completed answers alone can be spoken. Playback uses an anonymous Linux memory file.
- If the client is killed, Linux stops the managed model and audio player through a [parent-death signal](https://man7.org/linux/man-pages/man2/PR_SET_PDEATHSIG.2const.html). Use ordinary foreground executables. A program that forks into the background or changes privileges can lose this protection. Already buffered system audio can still play.
- Lynx passes a fresh random [server credential](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) to the child through an inherited pipe. Requests use it only for the managed process at the selected endpoint. Health checks carry no profile information or credentials. The credential expires with that process. Lynx ignores inherited `LLAMA_ARG_*` options for the managed server. Configure it within the profile.

## Offline behavior and the open alert

The default chat server uses numeric loopback, `--offline` and the existing CPU settings. A model host of `localhost` selects `127.0.0.1`. Use `::1` for IPv6. The managed child drops inherited proxy options, token and endpoint overrides and receives offline and telemetry opt-out flags. Local model HTTP bypasses proxies and redirects. Embeddings are off by default. When enabled, use a trusted loopback endpoint. **An explicit Wikipedia request sends the requested topic online.**

The desktop, terminal and direct imports of the speech module set `ORT_DISABLE_TELEMETRY=1` through the shared package before native startup. This overrides inherited values such as `0` in the current process. Local model, playback, document and arithmetic children receive the same value. Nothing is written to a shell profile or user-wide environment. Voice discovery checks local files and package availability without importing Piper or ONNX Runtime.

Speech reasserts the flag on initialization and calls `onnxruntime.disable_telemetry_events()` before importing Piper and loading a voice. If the API is unavailable, speech initialization fails. The environment control depends on support in the installed runtime. A host that initialized ONNX Runtime before importing Lynx may already have created local state. A later opt-out cannot undo that initialization. Start the host with the flag already set in that case.

The December 31 review reported a Microsoft telemetry alert during an attempted suite result check. The report did not identify an originating process or the contents of any traffic. Static inspection found no explicit Microsoft destination in the application or test code. Avoiding unnecessary imports, opting out of runtime telemetry and eliminating unnecessary name lookups are precautions.

The independent review of [0.4.1 at `d572ecc`](../PROJECT_STATUS.md#041-validation-status) observed Python connections only to `127.0.0.1`. In separate socket-blocked probes with Piper 1.6.0 and ONNX Runtime 1.32.0, native import created a local device ID and database even when followed immediately by the Python opt-out. The reviewer saw neither with the flag set before import. ONNX Runtime is a transitive dependency and its version may vary. Local files alone establish no outbound transfer, originating process for the historical alert or payload.

The 0.4.2 regression uses fresh processes, disposable homes, real installed libraries and an invalid placeholder voice. It checks import order and looks for device IDs, databases and session files. These checks cannot prove the absence of network activity. Restrict egress and trace native connections by process and destination during isolated validation. Lynx cannot sandbox every library, child or OS service.

## Storage format

The target is Debian 13 on x86-64 with Python 3.13. Install [the pinned requirements](../requirements.txt) in the project environment. The 0.4.0 review used SQLCipher 4.22.0 community and SQLite 3.55.0. The existing pins include `sqlcipher3==0.7.0`, `argon2-cffi==25.1.0` and `cryptography==51.0.1`. The Python binding must include SQLCipher 4 with raw key support, authenticated pages and the required temporary-storage controls. A plain SQLite binding cannot stand in for it. Use a local Linux filesystem with reliable advisory locks, atomic directory renames and directory sync.

Each `profiles/<id>/` holds two permanent files.

| File | Contents |
| --- | --- |
| `profile.json` | Public display name, opaque ID, format, purpose, protection flag, random salt and nonce, and the authenticated wrapped data key. These are the fields the picker can inspect. Trust the name and flag only after successful unlock. |
| `vault.db` | Authenticated SQLCipher pages holding the internal identity and role, history, provenance, summaries, embeddings, search tables, source paths and text, preferences, imported files, wallpapers, notes, audit records and queued work. |

1. A new 32-byte random data key is independent of the password. A 16-byte random salt and the password feed Argon2id with 64 MiB, three passes and four lanes. The 32-byte result is used only for key wrapping. The parameters follow the [second recommended profile in RFC 9106](https://www.rfc-editor.org/rfc/rfc9106.html#section-4) using [argon2-cffi](https://argon2-cffi.readthedocs.io/en/stable/api.html#low-level).
2. [AES-GCM](https://cryptography.io/en/latest/hazmat/primitives/aead/#cryptography.hazmat.primitives.ciphers.aead.AESGCM) with a fresh 12-byte nonce authenticates the canonical metadata and protects the data key. Authentication verifies the password locally. There is no separate stored password hash usable as a key. An unprotected profile uses the known empty password, so the same storage format provides **no access control** in that case.
3. A keyed connection checks the actual backend and storage settings. Connections disable [trusted schema](https://www.sqlite.org/pragma.html#pragma_trusted_schema). SQLCipher page authentication, SQLite integrity, foreign keys and the internal profile identity are checked before entry. Wrong credentials, invalid metadata, missing encryption support or failed integrity checks stop access. Profile creation, reset, restore and password changes stage a newly keyed database and verify it before activation.
4. [SQLCipher's storage design](https://www.zetetic.net/sqlcipher/design/) covers database pages and rollback-journal or WAL page payloads. SQLite temporary tables and the guest database stay in memory. Lynx uses [SQLCipher memory and integrity controls](https://www.zetetic.net/sqlcipher/sqlcipher-api/), avoids keys in SQL strings and disables Linux process dumps in the clients. On close it wipes the mutable session key and releases handles. Python, native libraries and the operating system can hold other transient copies.

During [adoption](MIGRATION.md), review occurs before a profile exists. File paths and sizes are visible on that screen. The converter keeps original SQLite backup images in memory while preparing the independently keyed migration archive. That archive can retain old page contents and the original search structures. It deserves the same protection as the originals. The vault contains converted records and a private inventory proof. Restore creates a separate identity without deletion authority. A password change leaves the migration archive under its original password, including the known blank password when applicable.

## What stays outside

- Display names, the existence and size of files, modification times, lock status and backup filenames can be visible. Avoid secrets in names. Weak passwords can be guessed offline. A person able to replace all local storage can roll it back to an earlier valid copy or delete it. Keep independent backups.
- Selected source documents, full-text attachment originals, shared model and voice files, wallpaper originals and previous plaintext installations remain where you put them. Applying a new custom wallpaper saves its own copy inside the vault. The index keeps extracted passages. Your saved answer may quote an external file.
- A trusted, separately operated embedding service can receive queries and fact text when enabled. An explicit Wikipedia lookup sends the requested topic online. Local servers, system audio, the terminal and clipboard may retain information under their own policies. Use trusted assets and services.
- Protection at rest does not cover an unlocked session, a compromised OS, swap, hibernation, screen captures, device snapshots, terminal scrollback or independent copies. Lock, Reset, Forget and legacy cleanup offer no secure-erasure guarantee. Use suitable OS access controls and disk protection.
- If the application or computer is interrupted, encrypted staging files may remain. Keep the data intact, check the original and use [recovery instructions](MIGRATION.md#interruption-and-rollback). Never paste passwords or private files into diagnostic reports.
