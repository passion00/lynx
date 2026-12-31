# Migration, backup and restore

Use the desktop for these actions. Close other Lynx clients before upgrading, renaming, changing a password or resetting. Keep the previous application and an independent consistent backup until you have opened and checked the result. A backup of old plaintext data is itself sensitive. Keep it on protected storage.

## Existing 0.4.0 and 0.4.1 profiles

0.4.2 uses the existing vault and archive formats. Keep a separate protected backup and use the same data root. There is no automatic conversion. **Preserve the old installation, its databases and the original project's playground.** A previous adoption may have omitted records, included an unrelated sibling or left a collection pointing to private plaintext. Neither 0.4.0 nor 0.4.1 migration records establish the selection and completeness required for cleanup. Keep those originals even after a successful restore.

Check for the lock indicator and an actual password prompt, especially after an earlier retry. For a profile inadvertently created without a password, use **Privacy & security → Change password**, then make and verify a new protected backup. Old archives retain their original protection. Keep any freely accessible copies on protected storage. A password change cannot recover a lost password or revoke an earlier copy.

Compare originals against a separate restore. To repeat adoption, use a **consistent copy** of the legacy data in a separate data root without profiles. Identify the old project explicitly. Keep the live catalog separate. A new adoption cannot merge later conversations or reconstruct deleted originals. Seek a compatible importer for extensions.

## Adopt 0.2.1 or 0.3.0

1. Confirm the data location. By default this is the installation’s `data/`. A custom `LYNX_DATA_DIR` must point to the existing data root, without traversal or links. Use an account-owned local directory and leave room for the new database, backup and encrypted staging copies. Keep the model weights and voice pairs in their shared location.
2. With the old version closed, preserve the whole legacy installation’s private state, including SQLite sidecars and any playground files. Never make a file-by-file copy of a running SQLite database. If an old installation is still writing, stop it before proceeding. Keep that copy outside the source tree. For databases older than chat schema 4, first use the matching old version and its supported upgrade path on a backed-up copy.
3. Use [the pinned requirements](../requirements.txt) in a Python 3.13 virtual environment. Check `./run_lynx_gui.sh --version`. Launch the desktop at the legacy data root. The picker checks for legacy names without opening the chats. Choose **Adopt existing Lynx data** before creating or restoring a first profile. **Guest** leaves this choice available.
4. Review the filenames and sizes in private. Both versions wrote notes under the **project's** `playground/`, even with a custom `LYNX_DATA_DIR`. Lynx recognizes that project location and the default project's `data/playground/` layout. If Lynx moved, type the absolute path of the **old project folder** and choose **Review inventory**. This identifies the project containing `playground/`.
5. A playground in a custom data root or next to a custom folder named `data` is a **suggestion** unless independently identified. Even a sole suggestion requires a decision. Choose one location in the inline list, choose **Leave out all playground files**, or **Cancel**. Compare full paths, especially for identical filenames. Only metadata is inventoried. Unselected note files are never opened for import. Unsafe suggestions are unavailable for selection. Lynx never merges playgrounds. If you need several roots, stop and preserve them all.
6. Name the first personal profile and enter and confirm a new password. **A lost password cannot be recovered.** Leaving a fresh form blank allows anyone with file access to open the profile and its migration archive. Select **Adopt** only when the inventory is correct. Keep the old client closed and the files unchanged through activation.
7. Unlock the profile and check messages, dates, saved facts, their sources, search, preferences, voice, appearance and collections. An absent reasoning preference defaults to Auto. Select a collection and refresh against its external originals if necessary. Check a note with `read file: playground/folder/note.txt` using its actual relative name. [Restore the migration archive separately](#restore-a-backup) and repeat the checks there. Adoption requires no model or voice download.

**Missing notes**  The old permission audit records successful creates without filenames. More saves than selected files, an unfinished write or an unreadable audit entry can indicate missing data. Locate the project and review again. If you intentionally left notes out, you can explicitly accept a partial import. Cleanup stays disabled. Matching counts cannot identify a project or authorize deletion.

**Retrying**  After a failed creation or adoption, both password fields clear. Once either field had a value, re-enter and confirm the password or separately choose **Use no password for this profile and its backups**. A new name, a changed path or a partial-import acknowledgment cannot opt out. Reviewing another inventory resets consent. Cancel closes the form and discards its choices.

### Check indexed notes

In **Sources**, select each adopted 0.3.0 collection. Search for a known word and open its citation. Repeat in the separate restore, including a search in an ordinary external document. External documents still need their originals.

For selected private notes, Lynx compares the exact source location, file and collection identities, recorded revision, digest and freshly parsed passages. A verified collection reads its note from the unlocked vault. Refresh is limited to its original verified selections. It cannot pick up new vault notes or read the old plaintext. A different root with the same filename or bytes cannot substitute for the original.

If verification fails, the collection stays listed with a notice. **Keep the originals** and check the note using its virtual path. Compare an independent restore. For a missing selection, repeat adoption from a consistent copy with the correct project identified. A copied or moved file may have a new identity and still require attention. Earlier archives lack the new binding information. Refreshing, clearing the cache or acknowledging missing notes cannot manufacture this proof. The old SQLite index and its protected backup image may themselves contain cached passages even if a note file was excluded. Protect those copies too.

### What conversion checks

- Before staging, Lynx checks the reviewed inventory, chat schema 4, the optional 0.3.0 Sources schema, table fields including hidden columns, types, keys, counters, references, integrity and known index structures. Unrecognized persistent tables such as `custom_notes`, extra columns, views, unexpected triggers and lookalike search tables stop conversion. Keep that database intact. Removing a table or changing a version number to pass the check can lose data.
- Each database uses a consistent read transaction including committed WAL records. Lynx copies values into application-defined tables and compares individual fields. It retains IDs, known dates, source IDs, recall flags, summaries, web records, embeddings and pending work. Older minimal facts upgraded to schema 4 can have `NULL` dates. They stay unknown in both copies. Search indexes and document search terms are derived locally. No source schema script is run.
- Lynx carries over preferences, the old permission audit, supported appearance files, attachments, notes and the selected playground. It leaves model and voice assets, previous backups and external originals in place. Links, aliases, nonregular files, unexpected data-root or index entries, incomplete sidecars, rollback journals, invalid preferences, more than 10,000 inspected entries or a non-database input over 64 MiB can block adoption.
- The migration archive includes a separately keyed snapshot of the converted profile and consistent SQLite backup images of the original databases inside its protected contents. The original pages can include unused space and older content. Keep the archive private. Allow RAM for complete in-memory database images and space for encrypted staging copies. The archive uses the password chosen at adoption.
- Lynx checks input identities and digests, reopens the staged vault, authenticates and reads back the archive, and verifies both against the inputs. It publishes `backups/legacy-<id>.lynx` without replacement before activating the profile directory atomically. **Plaintext originals, previous copies, old backups and external files remain readable under their original permissions.**

### Optional cleanup

Only an eligible adopted profile offers **Settings → Privacy & security → Clean up originals**. First verify the imported data and the independent restore. Retain your protected pre-upgrade copy. Stop the old client, re-enter the old project folder if needed, select the confirmation box and authenticate. If you changed the password, select **I changed the password since adoption** and supply the original backup password, leaving that field blank if the original backup was unprotected.

Cleanup requires fresh identification of the same roots and a complete 0.4.2 migration proof in the adopted vault and its matching archive. For a manually identified installation, enter that same project again. Selecting a suggestion for import alone never enables cleanup, even if you later enter a project path. Multiple roots, omitted files, unresolved private sources, SQLite sidecars, older or missing proof and incomplete or changed copies block removal. A restored profile cannot authorize it.

Lynx checks the live filesystem, schema, identities, bytes, original records, source bindings and imported objects in both copies. It recreates the SQLite images from unchanged originals in memory and compares them with the authenticated archive. An ordinary backup cannot substitute for the migration archive. Editing imported preferences, refreshing a collection or changing a memory or chat may invalidate the comparison. Keep the originals protected if this happens.

Cleanup pins and locks all inputs before renaming them within their own folders and rechecking them. It needs a local Linux filesystem with advisory locks and enough file descriptors for the whole set. Stop other writers first. Locks cannot prevent arbitrary programs from ignoring them. On a caught failure Lynx tries to restore the pinned bytes without overwriting newly created files. A crash, power loss or a second storage failure can interrupt recovery. Preserve hidden `.lynx-cleanup-…` files and the migration archive. Deletion has no Undo or secure-erasure guarantee.

## Back up one profile

1. Open the profile, finish important work and choose **Settings → Privacy & security → Backup**. For a protected profile supply the current password.
2. Browse to a private folder or enter a new absolute filename ending in `.lynx`, outside profile storage. Existing destinations, parent traversal and symbolic links are rejected. Prefer a neutral filename. Allow space for both an encrypted temporary database and the finished archive.
3. Wait for **Backup saved**. Keep the file and its password safe. Old backups retain the password from creation, even after a password change. A backup of an unprotected profile is freely accessible. Guest has no backup.

The snapshot uses SQLite’s online backup API to copy a consistent committed state to a fresh encrypted database. It includes managed profile objects and indexes, excluding external originals, unsent drafts, live action reports and shared software or weights. The header wraps a random key and the SHA-256 digest of the ciphertext under authenticated encryption. The final file is synced and published atomically without overwriting any destination. Use Restore to verify readability. Avoid copying the active vault by hand or opening it with a system SQLite tool.

## Restore a backup

From the picker choose **Restore…**. Select the archive, enter a **new, unique name** and supply its original password if protected. The file browser offers **Lynx backups** for migration archives. No existing profile is replaced. Only restore backups from a trusted source.

Lynx authenticates the archive header and exact encrypted contents, verifies database integrity, foreign keys and source identity, then creates a distinct ID and key. The restored profile keeps its protection and original role. A restored Testing profile still supports confirmed Reset. Open the new copy and check search, a few messages, memory, settings, notes and any linked documents. Verified private collections use the restored vault. External collections need their original documents. A different computer may need different model or voice paths.

Restoring a migration archive uses the verified converted tables and files. The source SQLite images and deletion proof stay out of the new profile. Keep the original migration archive for recovery. The desktop has no export command for the internal SQLite images.

## Interruption and rollback

- An incorrect password or failed verification does not authorize a replacement. Keep the originals. Check the password belonging to that specific copy, the pinned backend, folder permissions and available space. If another session holds the profile, close that client and retry.
- After interrupted adoption, check the picker. If nothing was activated, correct the issue and retry adoption with the original files unchanged. A finished archive may already exist. After an interrupted backup, use Restore to validate any complete file, and choose a new filename for a retry.
- A crash may leave hidden staging directories or SQLite sidecars. Keep them with the original data until recovery is verified. Do not rename an incomplete directory into an active profile, strip a lock flag, delete a WAL or replace a running database.
- If activation and its rollback both fail, the picker shows only the active directory. A hidden `.stage-…` directory may contain the previous encrypted copy. Preserve both directories and their respective passwords. Check the active profile and verify a separate restore before considering any cleanup.
- To return to an older client, close Lynx and use the untouched legacy data with the matching old application. New activity stays in the new profile. Old clients cannot read the new vault. If the originals were cleaned up, use your separately retained pre-upgrade backup with that old application. A `.lynx` backup requires a compatible new client.

See [profile security](PROFILE_SECURITY.md) for what is visible, the encryption format and its limits.
