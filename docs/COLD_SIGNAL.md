# Cold Signal desktop

Home and Chat use the same window, conversation, scheduler and local server. Home is available while the model starts. Resizing the window, switching pages and previewing a style do not request a new reply.

## Navigation

| Action | Control |
| --- | --- |
| Select a Home item | Mouse, ↑ or ↓ to move, Enter to select. Tab and Shift+Tab move focus. |
| Resume a chat | **Continue** or Escape from Home when Continue is available |
| Open history and search | **Conversations** or the three lines at the top left of Chat |
| Go Home | Click the **LYNX** wordmark. Escape dismisses the panel first, then returns Home. |
| Open Memory Manager | **Memory** or Ctrl+M |
| Change the session mode | Tab to the **Reasoning mode** combo box and use the arrow keys |
| Choose a local project | **Sources** in Chat, **Ctrl+Shift+S** or **Settings → Sources…** |
| Inspect the latest completed turn | **Actions** and its keyboard-focusable source buttons |
| Send the draft | Enter in the composer or the paper plane |
| Interrupt a reply | **Stop** replaces Send while generating |
| Control Piper | Speaker in the header to toggle speech, speaker with a square beside Send to stop playback |
| Quit | **Exit** on Home or in the conversations panel, Ctrl+Q, Alt+F4 or the window close button |

On launch, Lynx prefers the most recently updated chat with messages or an intentional title. With no history it selects **New Chat**. It reuses an untouched blank chat instead of adding a new row on every launch. A draft and attachments live in the current window. Switching between Home and Chat keeps them. Opening a different conversation clears them.

While a reply streams, Home and Appearance stay available. Starting a new chat, changing the active chat, editing memory and changing models are disabled until the turn ends. This keeps the reply tied to its original conversation. The temporary thinking panel clears when generation ends. Only completed answers go to SQLite and Piper.

The footer shows the configured model and current status. Hover over the model for the full identifier. If a model is unavailable, open **Settings → Model settings** to check the local selection or use **Retry server**. Hover over the Chat context meter for the output reserve, omitted items and percentage used. **≈** marks an estimate. The colored fraction represents used prompt tokens, capped at the configured window.

## Modes and checks

**Auto** is the default. Use **Instant** for a short answer and **Deep** to request assumptions, a check and remaining uncertainty. **Settings → Model settings → Model → Default reasoning** changes the saved preference without a restart. The Chat selector is temporary. Changing it while a request is running affects the next Send. Home and Continue keep it along with the selected collection.

Follow the status strip through actions such as **Searching notes**, **Checking equation** and **Answering**. **Stop** cancels the turn, including any unfinished local calculation. The draft and selected attachments remain available after an error. A timeout reports the interruption. No partial reply is spoken. Source answers wait for validation before appearing. Ordinary replies continue to stream.

Hover over **Actions** for the mode explanation. Open it to see the server fallback, interpreted expression, source checks and calculation results. The list contains no internal plan. A check can contradict an answer or remain inconclusive. See [reasoning examples](REASONING.md).

## Project sources

1. Start with no active collection. Choose **Add file…** or **Add folder…** and name the project. The selected root is the entire search scope. Select a small project folder containing documents you intend to share with the local model.
2. Check the file count, last refresh in UTC and the list of skipped files or pages. **Stop indexing** cancels the worker. Completed files can remain indexed. Refresh to continue. Closing the dialog alone lets indexing continue in the background.
3. Choose **Use selection** or double-click an enabled row. The active collection appears in the Chat header. Hover for its full name and status. **Use none** stops including project sources on new requests. Typing a greeting never automatically searches the collection.
4. Ask “Find exercise 3 in my notes” or “Seçili belgelerde atölye saatini ara.” A reference such as **Lab.md · lines 12–18** opens a read-only, highlighted excerpt. The same links can be reached with Tab in **Actions**. A missing or changed source shows an unavailable message. Ask again after refreshing.
5. **Rename…** changes the display name. **Refresh** incrementally indexes changed files. **Disable** blocks the collection and keeps its text. **Enable** makes it available for selection again. **Clear text** retains the root and name for a later **Refresh**. **Remove** deletes the collection and its index after confirmation.

The cache, including file locations and extracted text, is private plaintext. Chat history can contain the text of completed answers, including quotes. Removing a collection leaves earlier chats and saved facts in place. Source handles and action details are temporary. They expire after leaving the conversation, restarting, or exceeding the most recent 32 reports. Source files are never modified.

Use the paperclip for one-turn input. Leave **Search passages** unchecked to send all selected text within the original attachment limits. Check it to search up to ten selected TXT, MD, PDF or DOCX files in memory instead of the active collection. Temporary references reopen the original file and check its revision. The paperclip selection clears after a successful answer. See [format and size limits](REASONING.md#document-limits).

## Appearance

Open **Settings → Appearance** from either page. The samples and main window change together. **Cancel**, Escape and closing this dialog discard edits. **Restore Defaults** previews the automatic selections and default values. **Apply** atomically updates the appearance section of the profile’s `settings.json`. It leaves model, voice and unrelated settings intact. A save failure keeps the dialog open.

![Appearance controls with live Home and Chat samples](images/appearance.png)

| Setting | Default and behavior |
| --- | --- |
| Display font | Use an installed Chintzy CPU BRK when available, then bundled Orbitron Bold. Choose an installed family to override it. |
| Chat font | Oxanium Medium. Oxanium and system fonts provide fallback for missing glyphs, including Turkish letters. |
| Text size | 100%. The slider runs from 80% to 140%. Menu labels fit the available width. |
| Wallpaper | **Auto** looks for `appearance/wallpaper.webp` inside the current profile and otherwise uses bundled Cold Signal. **Cold Signal (bundled)** always selects the public image. |
| Home and Chat opacity | 65% and 20%. The renderer also darkens areas behind text. The controls remain opaque. |
| Accent | `#36E5F6`. Use the color picker or a sufficiently bright six-digit RGB hex value. Invalid or dark saved colors fall back to cyan. |
| Reduce motion | Off. Turn it on to keep the status bars still even during startup and generation. |

**Browse** selects a local PNG, JPEG, WebP or BMP. Lynx remembers its absolute path and reads it through the permission manager. The file stays in its original location. Images over 48 MiB or 32 million pixels, unreadable files and unsupported formats fall back to a dark gradient. To return to the bundled wallpaper, select it explicitly and apply. The image and two [bundled typefaces](../assets/CREDITS.md) require no network or system-wide font installation. The wordmark and control icons are drawn locally with Qt and two small SVG arrows.

Chat uses the optional top-level `user_name` string in `settings.json`, with `display_name` accepted on older profiles. The default is **You**. Lynx does not infer this label from saved facts or the operating system.

## Search and source navigation

Search matches titles and message text. Select a message result to highlight the match in the selectable transcript. Rename protects a title from automatic changes. Delete asks for confirmation.

![Searching fictional conversations for Miso](images/search.png)

In Memory Manager, **Open source** jumps to the supporting conversation and selects the original message when available. **Disable** is reversible. Review the [scope of forgetting](MEMORY_ARCHITECTURE.md#memory-controls-and-privacy) before deleting a fact.

![Memory Manager showing a synthetic correction with source information](images/memory.png)

## Closing Lynx

The first exit request stops new work and interrupts active requests. Repeated requests leave cleanup running. The window reports progress while the scheduler and Piper stop. Lynx can summarize the active chat if it completed a reply during this run and no request is active when closing. An idle launch, including reopening existing messages, skips this step.

**Skip summary** cancels optional summary inference. The same cancellation runs automatically after 30 seconds. This deadline applies to the summary. Worker completion, audio cleanup and stopping the managed server can take additional time. Lynx ends the chat, reaps its own server, waits for the last worker and closes the window’s database connection before accepting Qt’s final close. Independently started servers stay running.

## Reproduce the screenshots

The [Home and Chat images](../README.md) and the views above are Qt captures with synthetic conversations and facts. The capture tool sets up a disposable home and profile, supplies fake startup and voice services, checks the bundled wallpaper and exits through normal cleanup. It writes to a new directory.

```bash
output=$(mktemp -d)
.venv/bin/python tools/screenshots.py "$output/desktop"
QT_SCALE_FACTOR=1.5 .venv/bin/python tools/screenshots.py "$output/scaled" --width 900 --height 650
QT_SCALE_FACTOR=1.5 .venv/bin/python tools/screenshots.py "$output/worksheet" --width 720 --height 460 --reasoning
```

The examples embedded above predate the 0.3.0 header controls. The optional `--reasoning` captures include a synthetic worksheet, source list, actions and excerpt. Keep raw captures in a private temporary directory.
