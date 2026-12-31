# Cold Signal desktop

Lynx launches fullscreen at a public profile picker. No chat, speaker label, previous wallpaper or inference preference appears before selection and unlock. **Create Profile** works on the first run. Select a name with the mouse or use the arrow keys and Enter. A padlock means a password is required. **Guest** starts an empty temporary session. [Profile security](PROFILE_SECURITY.md) explains unprotected accounts and the explicit Testing choice. See [migration](MIGRATION.md) before choosing the first profile on an older installation.

![Profile picker on a 1366×768 display at 150 percent scaling](images/profiles-150.png)

**Adopt existing Lynx data** opens an inventory inside the same window. If you moved the application, enter the old project folder and choose **Review inventory**. Check the full paths and sizes. Multiple locations or even one **Suggestion only** require a choice. Select a playground you recognize or check **Leave out all playground files**. **Cancel** returns to the picker without importing files. Review [backup, restore and cleanup eligibility](MIGRATION.md) before proceeding. In Memory Manager, an older fact without a recorded timestamp shows **unknown**.

For **Adopt** and **Create Profile**, a failed attempt clears password entries. If you requested protection, re-enter and confirm the password. To deliberately leave the new copy open, choose **Use no password for this profile and its backups** separately. Confirming a partial import cannot change protection. Rechecking the inventory clears consent. Cancel and reopen to start a fresh form.

Inside a profile, Home and Chat share the same window, conversation, scheduler and managed server. Home is available while the model starts. Resizing the window, switching pages and previewing a style do not request a new reply.

## Navigation

| Action | Control |
| --- | --- |
| Restore the window or enter fullscreen | The top-right restore or expand button, or F11. The adjacent minus button minimizes Lynx. |
| Lock or switch profiles | **Lock** or Ctrl+L. **End Guest** discards the guest session. |
| Go back | **Back** or Escape. Escape keeps the current fullscreen state. |
| Select a Home item | Mouse, ↑ or ↓ to move, Enter to select. Tab and Shift+Tab move focus. |
| Resume a chat | **Continue** or Escape from Home when Continue is available |
| Open history and search | **Conversations** or the three lines at the top left of Chat |
| Go Home | Click the **LYNX** wordmark. Escape dismisses the panel first, then returns Home. |
| Open Memory Manager | **Memory** or Ctrl+M |
| Change the session mode | Tab to the **Reasoning mode** combo box and use the arrow keys |
| Choose a local project | **Sources** in Chat, **Ctrl+Shift+S** or **Settings → Sources** |
| Inspect the latest completed turn | **Actions** and its keyboard-focusable source buttons |
| Send the draft | Enter in the composer or the paper plane |
| Interrupt a reply | **Stop** replaces Send while generating |
| Control Piper | Speaker in the header to toggle speech, speaker with a square beside Send to stop playback |
| Quit | **Exit** on Home or in the conversations panel, Ctrl+Q, Alt+F4 or the window close button |

After unlock, Lynx prefers the most recently updated chat with messages or an intentional title. With no history it selects **New Chat**. It reuses an untouched blank chat instead of adding a new row on every launch. A draft and attachments live in the current session. Moving among Chat, Home and Settings keeps them, the scroll position and any streaming reply. Opening a different conversation clears them. In a narrow window the turn controls move to a second row. History can use the full chat pane. Choose a conversation or press Escape to return.

While a reply streams, Home and Appearance stay available. Starting a new chat, changing the active chat, editing memory and changing models are disabled until the turn ends. This keeps the reply tied to its original conversation. The temporary thinking panel clears when generation ends. Only completed answers go to SQLite and Piper.

The footer shows the configured model and current status. Hover over the model for the full identifier. If a model is unavailable, open **Settings → Model & reasoning** to check the local selection or use **Retry server**. Hover over the Chat context meter for the output reserve, omitted items and percentage used. **≈** marks an estimate. The colored fraction represents used prompt tokens, capped at the configured window.

## Settings and inline views

The Settings button opens a category list and a content pane directly in the window. Use arrow keys to choose a category and Tab to reach its controls. **Apply** saves edits. **Back**, **Cancel**, Escape or selecting a different category discards an uncommitted preview. When a panel is wider or taller than the available space, scroll within the pane. On narrow windows the appearance samples follow the controls.

| Category | Controls |
| --- | --- |
| General | Your speaker label and a shortcut reference |
| Appearance | Live Home and Chat previews, fonts, wallpaper, colors, opacity and motion |
| Model & reasoning, Server | Model, context, default reasoning, generation limits, loopback port and timeouts |
| Voice | Local Piper model, enable switch, volume, speech pace and length |
| Memory, Memory Manager | Recall limit, opt-in loopback embeddings, facts and their sources |
| Sources | Add, index, refresh, select, disable and remove local collections |
| Files & permissions | Per-profile read and note switches, file commands and playground examples |
| Privacy & security | Lock, rename, password, backup and applicable Testing or migration actions |
| Diagnostics, About | Session measurements, version and local service information |

The file browser, choices, confirmations, errors, color controls, password fields, Actions and excerpts open inline. Use **Parent** or enter a full path in the local browser. Enter opens a directory. Use **Choose** or **Choose folder** to confirm. The directory listing is bounded. Type a full path for an item outside the listing. Access is checked again before use.

Use **Browse…** in **Model & reasoning** for a local `.gguf` file, or enter an already cached identifier. Under **Voice**, browse to an existing `.onnx` voice with its matching `.onnx.json`. The picker offers a shortcut to the shared `models/` or `voices/` folder when present under the data root. Selecting an asset leaves the original in place. Apply saves the selection for this profile. Each settings category validates its own fields, so an invalid legacy preference can be repaired separately.

![Settings in a small restored window](images/appearance-small.png)

## Modes and checks

**Auto** is the default. Use **Instant** for a short answer and **Deep** to request assumptions, a check and remaining uncertainty. **Settings → Model & reasoning → Default reasoning** changes the saved preference without a restart. The Chat selector is temporary. Changing it while a request is running affects the next Send. Home and Continue keep it along with the selected collection.

Follow the status strip through actions such as **Searching notes**, **Checking equation** and **Answering**. **Stop** cancels the turn, including any unfinished local calculation. The draft and selected attachments remain available after an error. A timeout reports the interruption. No partial reply is spoken. Source answers wait for validation before appearing. Ordinary replies continue to stream.

Hover over **Actions** for the mode explanation. Open it to see the server fallback, interpreted expression, selected records, ordered steps and calculation results. The answer status is separate from the status of each source revision. The list contains no internal plan. A check can contradict an answer or remain inconclusive. See [reasoning examples](REASONING.md).

## Project sources

1. Start with no active collection. Choose **Add file…** or **Add folder…** and name the project. The selected root is the entire search scope. Select a small project folder containing documents you intend to share with the local model.
2. Check the file count, last refresh in UTC and the list of skipped files or pages. **Stop indexing** cancels the worker. Completed files can remain indexed. Refresh to continue. Leaving the page lets indexing continue in the background.
3. Choose **Use selection** or double-click an enabled row. The active collection appears in the Chat header. Hover for its full name and status. **Use none** stops including project sources on new requests. Typing a greeting never automatically searches the collection.
4. Ask “Find exercise 3 in my notes” or “Seçili belgelerde atölye saatini ara.” A reference such as **Lab.md · lines 12–18** opens a read-only, highlighted excerpt. The same links can be reached with Tab in **Actions**. A missing or changed source shows an unavailable message. Ask again after refreshing.
5. **Rename…** changes the display name. **Refresh** incrementally indexes changed files. **Disable** blocks the collection and keeps its text. **Enable** makes it available for selection again. **Clear text** retains the root and name for a later **Refresh**. **Remove** deletes the collection and its index after confirmation.

For a migrated playground collection, **Refresh** uses the verified private notes inside this unlock. It never reaches back to the old plaintext location. If the notice under the list says a private source could not be verified, keep the originals and [check the note in a separate restore](MIGRATION.md#check-indexed-notes). An unresolved private source prevents cleanup.

The Chat shortcut and **Settings → Sources** share one collection view for this unlock. You can return through Home and Continue without losing your draft. Reopening keeps the same scroll viewport while the list refreshes. A worker finishes and joins before the GUI accepts its result. Lock and Exit cancel outstanding indexing and prevent late progress or results from entering the next session.

The active profile database holds the file locations and extracted text. Use a profile password for protection at rest. Original files remain external. Chat history can contain the text of completed answers, including quotes. Removing a collection leaves earlier chats and saved facts in place. Source handles and action details are temporary. They expire after leaving the conversation, restarting, or exceeding the most recent 32 reports. Source files are never modified.

Use the paperclip for one-turn input. Leave **Search passages** unchecked to send all selected text within the original attachment limits. Check it to search up to ten selected TXT, MD, PDF or DOCX files in memory instead of the active collection. Temporary references reopen the original file and check its revision. The paperclip selection clears after a successful answer. See [format and size limits](REASONING.md#document-limits).

## Appearance

Open **Settings → Appearance** from either page. The samples and main window change together. **Cancel**, Escape and changing categories discard edits. **Restore Defaults** previews the automatic selections and default values. **Apply** saves appearance and any new image together in the profile database. It leaves model, voice and unrelated settings intact. A save failure keeps the pane open.

![Appearance controls with live Home and Chat samples](images/appearance.png)

| Setting | Default and behavior |
| --- | --- |
| Display font | Use an installed Chintzy CPU BRK when available, then bundled Orbitron Bold. Choose an installed family to override it. |
| Chat font | Oxanium Medium. Oxanium and system fonts provide fallback for missing glyphs, including Turkish letters. |
| Text size | 100%. The slider runs from 80% to 140%. Menu labels fit the available width. |
| Wallpaper | **Auto** looks for an adopted profile wallpaper and otherwise uses bundled Cold Signal. **Cold Signal (bundled)** always selects the public image. |
| Home and Chat opacity | 65% and 20%. The renderer also darkens areas behind text. The controls remain opaque. |
| Accent | `#36E5F6`. Use the color picker or a sufficiently bright six-digit RGB hex value. Invalid or dark saved colors fall back to cyan. |
| Reduce motion | Off. Turn it on to keep the status bars still even during startup and generation. |

**Browse** selects a local PNG, JPEG, WebP or BMP. Lynx reads it through the permission manager. Apply saves a copy in the profile and leaves the original file untouched. A legacy absolute path can still depend on its original until you browse and apply again. Images over 48 MiB or 32 million pixels, unreadable files and unsupported formats fall back to a dark gradient. To return to the bundled wallpaper, select it explicitly and apply. The image and two [bundled typefaces](../assets/CREDITS.md) require no network or system-wide font installation. The wordmark and control icons are drawn locally with Qt and two small SVG arrows.

Set your chat label in **Settings → General**. Adoption also recognizes an older `display_name` value. The default is **You**. Lynx does not infer this label from saved facts or the operating system.

## Search and source navigation

Search matches titles and message text. Select a message result to highlight the match in the selectable transcript. Rename protects a title from automatic changes. Delete asks for confirmation.

![Searching fictional conversations for Miso](images/search.png)

In Memory Manager, **Open source** jumps to the supporting conversation and selects the original message when available. **Disable** is reversible. Review the [scope of forgetting](MEMORY_ARCHITECTURE.md#memory-controls-and-privacy) before deleting a fact.

![Memory Manager showing a synthetic correction with source information](images/memory.png)

## Closing Lynx

Lock hides the session immediately and skips the optional summary. Exit and Lock wait for profile storage and workers before another login or final close. A cleanup failure blocks reopening another profile.

The first exit request stops new work and interrupts active requests. Repeated requests leave cleanup running. The window reports progress while the scheduler and Piper stop. Lynx can summarize the active chat if it completed a reply during this run and no request is active when closing. An idle launch, including reopening existing messages, skips this step.

**Skip summary** cancels optional summary inference. The same cancellation runs automatically after 30 seconds. This deadline applies to the summary. Worker completion, audio cleanup and stopping the managed server can take additional time. Lynx ends the chat, reaps its own server, waits for the last worker and closes the window’s database connection before accepting Qt’s final close. Independently started servers stay running.

## Reproduce the screenshots

The [Home and Chat images](../README.md) and guide images are earlier offscreen Qt captures using synthetic conversations and facts. They predate the 0.4.1 repairs. The tool sets a private temporary home, supplies fake startup and speech services, checks for one visible window and the bundled wallpaper, and exits through normal cleanup. With `--reasoning` it also indexes a synthetic document and performs a verified calculation. Choose a new output folder per run.

Add `--inventory` to capture `adoption.png`, `playgrounds.png` and `protection-retry.png` from a separate synthetic installation with two different notes named `İzmir.txt`. The tool selects omission, triggers a confirmation error, checks that the fields cleared and cancels before adoption. New 0.4.2 captures are pending validation.

```bash
output=$(mktemp -d)
for factor in 1 1.5; do
  QT_SCALE_FACTOR="$factor" .venv/bin/python tools/screenshots.py "$output/full-$factor" --fullscreen --reasoning
  QT_SCALE_FACTOR="$factor" .venv/bin/python tools/screenshots.py "$output/small-$factor" --width 720 --height 460 --reasoning
done
```

Fullscreen uses a 1366×768 physical display by default. Windowed sizes are logical pixels. Offscreen captures cannot validate window-manager behavior on physical KDE displays.
