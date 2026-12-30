# Migration, backup and restore

Use the desktop for these actions. Close other Lynx clients before upgrading, renaming, changing a password or resetting. Keep the previous application and an independent consistent backup until you have opened and checked the result. A backup of old plaintext data is itself sensitive. Keep it on protected storage.

## Adopt 0.2.1 or 0.3.0

1. Confirm the data location. By default this is the installation’s `data/`. A custom `LYNX_DATA_DIR` must point to the existing data root, without traversal or links. Use an account-owned local directory and leave room for the new database, backup and encrypted staging copies. Keep the model weights and voice pairs in their shared location.
2. With the old version closed, preserve the whole legacy installation’s private state, including SQLite sidecars and any playground files. Never make a file-by-file copy of a running SQLite database. If an old installation is still writing, stop it before proceeding. Keep that copy outside the source tree. For databases older than chat schema 4, first use the matching old version and its supported upgrade path on a backed-up copy.
3. Install [the pinned requirements](../requirements.txt) in a Python 3.13 virtual environment. Check `./run_lynx_gui.sh --version`. Launch the desktop at the same data root. With no profile present, the picker offers **Adopt existing Lynx data** when it finds `lynx.db`, `settings.json` or `sources/index.sqlite3`. Discovery checks for files without opening chats. A fresh root simply offers creation. **Guest** leaves the adoption option available.
4. Choose **Adopt existing Lynx data**, name the first personal profile and enter and confirm a new password for protection. **A lost password cannot be recovered.** A blank password lets anyone reopen the profile and the migration backup. Creating a separate first profile or restoring one instead requires acknowledging that the old installation will stay separate. This closes adoption for that catalog.
5. After successful activation select the new profile, unlock it and check older messages, dates, saved facts and their sources, search, settings, voice, appearance and document collections. A missing reasoning preference defaults to Auto. Choose the collection again and refresh against the original files if necessary. No model or voice download is part of adoption.

The importer reads each legacy database in a consistent read-only transaction, including committed WAL records. It checks database integrity, foreign keys and the supported schema, copies known columns and sequence counters, and compares row counts. The encrypted destination retains original IDs, timestamps, recall flags, provenance, summaries, web sources, embeddings and deferred flags. Search indexes are derived again locally. Settings, the legacy permission audit, local appearance, attachments, notes and playground files are carried over. The default installation uses the project’s sibling `playground/`. A custom data root uses its own `playground/`. Shared assets and external source originals remain outside. Linked inputs, malformed settings, more than 10,000 legacy files or an individual non-database file over 64 MiB can stop adoption.

Lynx checks a manifest of the input bytes before and after conversion. It validates the staged database, creates and reads back a complete `backups/legacy-<id>.lynx` snapshot under the data root, then activates the new directory atomically. The migration snapshot has the protection chosen during adoption. The original installation stays in place. **Plaintext originals, old snapshots, separate backups and external files remain readable under their original permissions.**

### Optional cleanup

Only the adopted profile offers **Settings → Privacy & security → Clean up originals**. First verify your imported data and [test restoring the migration backup](#restore-a-backup). Stop the old client, select the confirmation box and authenticate. If you changed the password, select **I changed the password since adoption** and supply the original backup password, leaving that field blank if the original backup was unprotected.

Lynx checks the corresponding migration archive and compares the original files against its recorded manifest. Changed inputs or a missing or damaged backup stop cleanup. This action deletes the verified legacy inputs. It leaves unrelated files, external originals, model and voice assets, the migration backup and previous independent copies alone. A restored copy cannot authorize cleanup. Deletion is deliberate and irreversible through this UI. It cannot guarantee secure erasure. If removal is interrupted or permissions fail, some files may remain. Check the originals and backups before retrying.

## Back up one profile

1. Open the profile, finish important work and choose **Settings → Privacy & security → Backup**. For a protected profile supply the current password.
2. Browse to a private folder or enter a new absolute filename ending in `.lynx`, outside profile storage. Existing destinations, parent traversal and symbolic links are rejected. Prefer a neutral filename. Allow space for both an encrypted temporary database and the finished archive.
3. Wait for **Backup saved**. Keep the file and its password safe. Old backups retain the password from creation, even after a password change. A backup of an unprotected profile is freely accessible. Guest has no backup.

The snapshot uses SQLite’s online backup API to copy a consistent committed state to a fresh encrypted database. It includes managed profile objects and indexes, excluding external originals, unsent drafts, live action reports and shared software or weights. The header wraps a random key and the SHA-256 digest of the ciphertext under authenticated encryption. The final file is synced and published atomically without overwriting any destination. Use Restore to verify readability. Avoid copying the active vault by hand or opening it with a system SQLite tool.

## Restore a backup

From the picker choose **Restore…**. Select the archive, enter a **new, unique name** and supply its original password if protected. The file browser offers **Lynx backups** for migration archives. No existing profile is replaced. Only restore backups from a trusted source.

Lynx authenticates the archive header and exact encrypted contents, verifies database integrity, foreign keys and source identity, then creates a distinct ID and key. The restored profile keeps its protection and original role. A restored Testing profile still supports confirmed Reset. Open the new copy and check search, a few messages, memory, settings, notes and any linked documents. Source references need their original external files. A different computer may need different model or voice paths.

## Interruption and rollback

- An incorrect password or failed verification does not authorize a replacement. Keep the originals. Check the password belonging to that specific copy, the pinned backend, folder permissions and available space. If another session holds the profile, close that client and retry.
- After interrupted adoption, check the picker. If nothing was activated, correct the issue and retry adoption with the original files unchanged. A finished archive may already exist. After an interrupted backup, use Restore to validate any complete file, and choose a new filename for a retry.
- A crash may leave hidden staging directories or SQLite sidecars. Keep them with the original data until recovery is verified. Do not rename an incomplete directory into an active profile, strip a lock flag, delete a WAL or replace a running database.
- If activation and its rollback both fail, the picker shows only the active directory. A hidden `.stage-…` directory may contain the previous encrypted copy. Preserve both directories and their respective passwords. Check the active profile and verify a separate restore before considering any cleanup.
- To return to an older client, close Lynx and use the untouched legacy data with the matching old application. New activity stays in the new profile. Old clients cannot read the new vault. If the originals were cleaned up, use your separately retained pre-upgrade backup with that old application. A `.lynx` backup requires a compatible new client.

See [profile security](PROFILE_SECURITY.md) for what is visible, the encryption format and its limits.
