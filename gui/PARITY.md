# Native window: what has been checked

The window talks to the same local server as the web interface, which is still there (`ARGOS_WEB=1`).
"Seen" means it was exercised in a running window against a simulated model. "Written" means the code is
there and compiles but nobody has used it yet.

## Seen

- Start screen: animated core, title, suggestion cards, key hints
- Sending a message, streamed reply, bold, inline code and lists, statistics line
- Command card while it runs, its output, **To background**
- Queuing a message and the model receiving it between commands
- Permission card and **Allow**
- Header: title, work time, tokens per second, context meter, mode badge
- Chat list, opening a chat
- Memory notes shown in Settings
- Following a task started outside the window, as the phone does
- Settings, model configuration (including a failed connection), Hugging Face search, log panel
- Confirmation dialog, Skills tab with no skills, Vision panel with the camera off
- Voice: the core, the bar and the microphone button following each turn, a tap and a hold on the button, its settings
- Voice mode with its shapes and forms, the Reactivity setting, the System panel

## Written, not yet used

- Renaming and deleting chats, Ctrl+K, Ctrl+B
- Syncing, searching and toggling skills
- **Always in this chat**, **Deny**, file diffs, reasoning blocks, images in tool cards and enlarging them
- Attaching, dropping and pasting files; **Stop**, **Send now**, removing a queued message, Undo
- Saving or deleting a model; Hugging Face files, downloads and models on this PC
- Changing settings, custom instructions, desktop shortcut, phone access and its code, Quit
- Teaching and forgetting a voice, dictation, choosing devices, downloading the speech models, the reminder list
- Camera frames, full screen, "What do you see?", model and weight downloads
- Sending a queued message while minimized; a real phone driving a task

## Differences from the web interface

- Fonts, spacing and animations are close, not identical.
- Text in a reply cannot be selected across several paragraphs at once.
- Window size and position are remembered in `%APPDATA%\Argos`.
