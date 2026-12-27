# Argos

A local coding agent with eyes: it reads, edits and runs code with the model you choose, and can look through your camera and at your screens.

![Argos home screen with an animated particle core and suggested tasks](docs/images/home.png)

## Features

- **Any model, by URL.** llama-server, LM Studio and other OpenAI-compatible servers, Ollama, the Claude API and the OpenAI API. The models each server offers are listed, to switch between them. File writes and edits appear as the model writes them, images from tools are shown in the chat, queued messages are listed, and the speed in tokens per second is displayed. The context size is read from the server when it reports it, each answer ends with its token count and speed, and a reply cut by the length limit is continued. Tool cards can be kept folded from Settings. A long command goes to the background by itself, or with Ctrl+B, and the model is told when it ends.
- **Coding tools.** Read, search, write and edit files, and run PowerShell commands, also in the background. File edits, and what a command changed in the working folder, can be undone. For longer tasks the model keeps a checklist in the chat that you see tick off as it goes. It can also read or fill your clipboard, after asking.
- **Secrets stay here.** API keys, tokens, private keys and card numbers are masked before anything is sent to a model on another computer. When the model writes one of those masks into a file, the real value goes in. Models on this PC or your local network see everything. It can be turned off in Settings.
- **Sandbox.** Optionally run commands inside a Windows AppContainer: only the working folder, no network.
- **Voice.** Say "Argos" and what you need, or hold the microphone button or Ctrl+Alt+V. Speech is recognized and spoken on this PC, on the processor, and nothing is sent anywhere. Simple orders (open an app, type, click a button by its name, volume, time, reminders) run at once without the model, some before you finish the sentence; the rest goes to the model and its reply is read aloud. What it says keeps up with what it does: actions never wait for the voice, which goes faster or skips what is already done. You can talk over it, say "stop" or press **Stop** to interrupt it, answer a permission with yes or no, dictate into any window and limit it to your own voice. The particle core moves with your voice and with its own.
- **Voice mode.** A page of its own where Argos keeps listening, with no button to hold. With **Listen for its name** on it answers only when you say "Argos"; with it off, it answers everything it hears. The particles of the start screen move with both voices and go little by little from one shape to another, by chance but never the same ones in a row: calm ones while it listens, busier ones while it works. In three dimensions they also turn into what is being said: an emoji, the time, an amount, a question mark when it needs a yes, or a face that winks at you. The model can choose their shape and colour too: ask it for a red heart, a galaxy or a dog that walks, and it can draw and animate figures of its own. **Reactivity**, in Settings, says how much they follow the voices.
- **Calls.** It answers the calls of Discord and WhatsApp, after asking you or by itself, and talks with whoever calls: it says it is an AI, takes the message and leaves you a summary. You can also hand it a call you are in, or take it back. See [Calls](#calls).
- **Companion on the screen.** The particles of the core and what it hears or says float over any other program, and get out of the way of the mouse; a ring marks where it is about to click. Clicks go through it, and screenshots and streams do not show it unless you turn that on; the model never sees it.
- **It explains on your screen.** Ask how something is done or what goes with what: it draws circles, boxes, arrows and underlines over any program, each one as it says the words that go with it. It can also tell you what to click, wait until you have done it and go on from there.
- **A mouse and a keyboard of its own.** It clicks, types and scrolls with its own pointer, which you see travel across the screen, also in windows behind the others. Yours do not move and the focus stays where you are. Only an app or page it opens comes to the front, also when it starts minimized, and it is told which monitor it is on. Programs that ignore it (games, some terminals) need your real mouse for a moment, and it asks first.
- **System panel.** CPU, graphics card, temperatures, memory, disk and the model in use, live, with their last minute. Nothing is measured while it is closed.
- **Web, desktop and extensions.** Web search and page reading, mouse and keyboard control with several steps in one go, MCP servers and helper agents for subtasks.
- **A browser of its own.** For pages that need an account, a click or a form, Argos opens a separate browser window and works from inside the page: it reads its text, with a number on each thing that can be pressed, instead of looking at pictures of it and aiming the mouse. It is faster, works with models that cannot see, and your own browser and mouse are not touched. See [Browser](#browser).
- **Attachments.** Images, video (as frames), PDF, Word, Excel, PowerPoint and text files.
- **Long conversations.** When the context fills up, old tool output is trimmed and older steps are replaced by a structured summary. The model can still search the whole conversation word for word.
- **From your phone.** Turn on phone access, scan the code and watch the work live, send requests, see the same formatting, times and speed as on the PC, answer permission prompts and see the screen. With Tailscale it works from anywhere at one fixed HTTPS address; otherwise on the same Wi-Fi. Closing the window closes everything, phone access and models included, unless **Keep running when closed** is on.
- **Your way.** Add your own Markdown instructions to every chat (each Markdown file of Settings opens in an editor of its own), rename chats, and see when each message was sent and how long the agent has worked. Queued messages reach the model between two commands, or at once with Send now.
- **You stay in control.** Writes, commands, web access, screenshots, mouse and keyboard and MCP tools are shown before they happen, unless you turn on *Free mode*. The agent cannot operate the Argos window itself. In chat and mail programs a message is not sent until you say yes, also in *Free mode*, unless you have just asked for it: each request covers one. **Ask before sending messages** in Settings turns that off, for Enter and for the *Send* button of those programs. **Always allow** in a request saves a lasting rule for every chat: commands that start the same way (`git status`, `npm test`), pages on one site, web searches or one MCP tool. A command chained to another, piped, redirected or with a subexpression never matches a rule. Rules are listed, and removed, in Settings → Agent.
- **Commands and hooks.** Save a prompt as `review.md` in the commands folder (or `.argos/commands/` and `.claude/commands/` of a project) and type `/review`; `$ARGUMENTS` takes what follows the name. Hooks run your own PowerShell before or after its tools, from `hooks.json`: format a file after every edit, or stop a call with exit code 2. Ask Argos for one ("after every edit, run ruff") and it writes the hook; each change waits for your yes, even in free mode. Both open from Settings → Connections.
- **It asks when it is your call.** The model can ask you to choose between a few options, or write your own answer, instead of guessing. In a Git repository it starts each request knowing the branch, what changed and the last commits.
- **Backup model.** Choose one in Settings: when the model in use cannot be reached, the same answer goes on with the backup.
- **Rewind.** Hover one of your messages and press the rewind arrow: the chat goes back to before it, the files Argos changed since are restored, and the message returns to the input to edit.
- **Helpers at the same time.** Several helper tasks asked for in one reply run in parallel (up to four).
- **Project map.** Argos knows which files use which before it changes one: who depends on it, at which line, and the tests to run. The **Map** button draws it live. See [Project map](#project-map).
- **n8n.** Connect your n8n instance and Argos builds complete workflows from a description while you watch them being drawn and suggest changes, runs them and fixes what fails. See [n8n](#n8n).
- **Goal mode.** Press **Goal**, or type `/goal make every test pass`: Argos works until it is reached, with no step limit. When the model says that it is, a separate request checks its results against the goal and sends it back to work if something is missing. It waits and tries again when the model cannot be reached, for about an hour. It pauses by itself only after 8 steps in a row that lead nowhere; `/goal` alone takes it up again, also after Stop or a restart, and `/goal off` gives it up. Permissions are still asked, unless *Free mode* is on. A paid model costs money for as long as it works: a notice every 50 steps says what it has spent, and the [spending limits](#cost) pause it.
- **Scheduled tasks.** "Every morning, run the tests and tell me what fails": ask for it, or write it in the **Tasks** tab. It runs every day, on some days, every so many minutes or once, in a chat of its own and in the folder where you made it, and a notice tells how it went. See [Scheduled tasks](#scheduled-tasks).
- **Cost in sight.** Each answer ends with what it cost, what does not change between requests is read from the cache of the Claude API at a fraction of its price, and there are limits per answer and per day. See [Cost](#cost).
- **Plan mode.** Press **Plan** or Shift+Tab: Argos can only look (read, search, browse, screenshots) and ends with a plan you approve before anything changes. Approving it ends the mode, and the work starts at once.
- **Hugging Face.** Search any model, filter it by size, read its model card, see its quantization, parameters and size in boxes, and download it or use it. A **Downloads** page shows the speed live, a graph of the last 90 seconds, time left, the progress of every file, the queue and what has finished. A GGUF model that arrives is added to the model list by itself, under its own Hugging Face heading.
- **Memory.** Argos notes what will matter later, for every chat or only the open one, in Markdown files under `%LOCALAPPDATA%\\argos\\memory`. Each note shows in the chat as it is saved, and both can be edited from Settings or with any editor.
- **Skills.** `SKILL.md` skills, with one-click sync from Claude Code and Codex. The originals are only read.
- **Vision.** Webcam or iPhone camera, local object detectors, OCR and a small image model. Models that cannot see receive a text report. The model can ask for a camera picture or a screenshot of any monitor (you are asked first, unless free mode is on). The camera view can go full screen.
- **Models from Hugging Face.** Search the Hub, see downloads, likes, formats and file sizes, download, run the GGUF ones and unload them from memory.
- **A native window.** Written in Rust, with no browser engine (optional: build it as below; without it the interface opens in a browser).
- **A desktop app feel.** No console window, a built-in log viewer, start with Windows, desktop shortcut.

![Voice mode: the particles as a golden galaxy while Argos reads a reply aloud](docs/images/voice.png)

![A permission request showing the exact change to a file](docs/images/permission.png)

![A finished task next to the Vision panel](docs/images/chat-and-vision.png)

![Searching models on Hugging Face, with download counts and formats](docs/images/hugging-face.png)

![The settings dialog](docs/images/settings.png)

## Requirements

- Windows 10 or 11, Python 3.12, and Chrome or Edge.
- A model server. Tool support matters a lot: small models often fail at agent tasks.
- For vision, an NVIDIA GPU is recommended.

## Install

```powershell
git clone https://github.com/MM115926/argos
cd argos
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.\argos.bat
```

Install the CUDA build of PyTorch first if you want the detectors on the GPU. The agent alone only needs the packages under *Core* in `requirements.txt`.

Model weights are not included. **Download detector and OCR files** in the Vision panel fetches the missing ones into `weights/` from their publishers and checks each hash. **Download image model** fetches `Qwen3.5-2B` (1.9 GB) into `%LOCALAPPDATA%\argos\models\`; it only shows when it is missing and the main model cannot see. The image model also needs `llama-server` from llama.cpp on your `PATH`.

**Hugging Face** under the Model selector searches the Hub, queues downloads and lists or deletes what is on this PC. For private or gated models, save your access token in Settings. **Use** on a downloaded GGUF adds it as a model that Argos serves with `llama-server`. **Unload** takes out of memory what Argos loaded. **Quit** also asks a server on this computer to unload its model (`POST /unload`), if it has that.

## Voice

Turn on **Talk with Argos** in Settings. The first time, **Download** fetches the speech models (0.6 GB) from their publishers and checks each hash. Afterwards it works offline:

| Part | Model |
|---|---|
| Speech to text, 25 languages | Parakeet TDT 0.6B Ultra, int8 |
| Text to speech, 31 languages, 10 voices | Supertonic 3, int8 |
| Detecting speech | Silero VAD |
| Telling voices apart | CAM++ |

They were chosen by measuring several on a processor with four threads, on 48 spoken orders in Spanish made with Windows voices: 2.2 % of words wrong in clean audio, 5.6 % with loud noise, and 133 ms per order (median). Your voice, language and microphone will give other figures.

The orders understood without the model are in English. To add those of your language, write them in `%LOCALAPPDATA%\argos\phrases.json`. There go too the words with which you ask for a message (`messages`, with the keys of `argos/phrases.py`). The same file takes the words for the figures (`aloud`, with the keys of `argos/aloud.py`): the voice reads them much better than the figures themselves.

## Calls

**Settings → Calls** chooses whether Argos asks first or answers by itself after a few seconds. It works with the desktop apps of Discord and WhatsApp:

- **It hears** only the sound of that app, taken from Windows (Windows 10 2004 or later). No device is needed and nothing changes in the app.
- **WhatsApp is heard in a speaker that nobody uses**, because Windows hands over its calls as silence. *Steam Streaming Speakers*, which comes with Steam, or a second virtual cable will do. Argos plays the call in your own speaker too; **Let me hear the call** turns that off.
- **It speaks** through a virtual cable. Windows only accepts signed drivers for that, so it is the one thing you install yourself: [VB-CABLE](https://vb-audio.com/Cable/). No mixer has to be open.
- **It connects them by itself**: before picking up it gives Discord or WhatsApp the devices of the call, as the volume mixer of Windows does (Windows 11, or 10 21H2), and afterwards they get yours back. If you go on with the call without Argos, your microphone goes through the cable. Leave both programs on their default microphone and speaker: with others chosen in their settings Argos follows them if they are cables, and otherwise tells you.
- **It finds** the buttons by their name. English is built in; for an app in another language add its words to `phrases.json`: `{"calls": {"answer": ["..."], "decline": ["..."], "hang": ["..."]}}`.

The model you have chosen does the talking, with no tools, files or chats: nothing the caller says can make it do anything on the PC except hang up. It only knows what you write in **What to say or ask**, and the caller may get to hear that. With a cloud model, the words of the call are sent to it, and a paid one costs money. The **Calls** button at the top is the mailbox: a summary of each call, what was said, and how many are new. It is kept as text in `%LOCALAPPDATA%\argos\calls` until you delete it; the sound is not kept. A call ends after 15 minutes at most.

**With your own voice.** In calls Argos can speak with the timbre of a recording of yours. One of its voices says the sentence, and then [kNN-VC](https://github.com/bshall/knn-vc) changes the timbre, all on the processor. The way of speaking is still that of Argos.

1. Record from half a minute to ten minutes, with no echo: the recording gives the voice its room too. Save it as `%LOCALAPPDATA%\argos\my-voice.wav` (WAV, 16 bits).
2. Make the two models once with `tools/export_timbre.py`, which says what it needs, in a folder `timbre` next to the other voice models.
3. Open Argos again and choose it in **Settings → Calls → Voice in calls**.

The recording stays on your PC. The greeting still says that it is an AI, and so does Argos if the caller takes it for you. Use only your own voice.

Some places require telling the other person that a call is transcribed or handled by a machine. Argos introduces itself as an AI; the rest is up to you.

## Native window

With [Rust](https://rustup.rs) installed:

```powershell
cd gui
cargo build --release
```

From then on Argos opens `gui/target/release/argos-gui.exe` instead of a browser. Set `ARGOS_WEB=1` to get the browser back. The phone page is still a web page. What has been checked in the native window is listed in [gui/PARITY.md](gui/PARITY.md).

## Sandbox

With **Sandbox** on, commands run in a Windows AppContainer with no capabilities: no network, no access to your files outside the working folder, and no way to create processes through WMI or scheduled tasks. Python is readable so scripts and tests work; other tools installed only for your user may not be found. The file tools are limited to the working folder, and web access, screenshots, camera, mouse, keyboard and MCP are turned off.

What it does not protect: files inside the working folder, including scripts that you might later run yourself outside the sandbox. Clipboard access from inside has not been verified. A drive, your user folder, and any folder containing Argos or its settings are refused.

## MCP servers

**Settings → MCP servers** opens `mcp.json`:

```json
{"mcpServers": {"name": {"command": "npx", "args": ["-y", "package"], "env": {}}}}
```

Only add servers you trust: they run with your permissions.

## Project map

The map is read from the code itself by [ripplemap](https://github.com/MM115926/ripplemap), which is built into the native window. There is no index to build: every question looks at the disk again, so it includes what Argos wrote a moment ago.

- **For the model**, the `code_map` tool: a summary of a project it does not know, one folder, one file, what a change in a file or a function reaches, and how two files are joined. It answers as text, JSON, YAML, Markdown, CSV, Mermaid or DOT. The first time Argos edits a file in a request, it is told who uses it. It can also map other folders of the PC (say "map my Documents folder"); that asks you first.
- **For you**, the **Map** button: one dot per file, one colour per folder. Click a file to see what it uses on the left and what depends on it on the right, and ask about it or request a change in the box below. Drag a file to move it, and the background to move the drawing. The drawing follows the files as they change.
- **Argos' memory is in it too**: a note that names a file shows up when the model asks about that file, and notes can link to each other with `[[name]]`.

The first time you open the map of a project, it asks whether to check the links with its compiler too (C#, TypeScript, Rust and Python). That proves what is used where, and it runs again by itself only when the code changes. It runs the project's build files, so only you can turn it on, never the model.

Without the native window, install `ripplemap` and Argos will use the one on the PATH.

## n8n

Argos builds, fixes and runs [n8n](https://n8n.io) workflows through n8n's public API, on your own instance or on n8n Cloud.

1. In n8n: **Settings → n8n API → Create an API key**.
2. In Argos: **Settings → Agent → n8n**, enter the address (for example `http://localhost:5678`) and the key, and press **Save**. The key is stored encrypted with Windows DPAPI and never reaches the model.

Then ask for what you want ("every morning, fetch these three feeds, keep what mentions X and send it to me on Telegram"). The model writes the workflow in a short form, with node types without their package and the wiring as lines like `Check:true -> Send`. Argos turns that into n8n's JSON, filling in node versions and laying the nodes out. Before using a node, the model can look up the parameters it takes in the catalogue of n8n's own nodes. Argos reads that catalogue once from an n8n installed on this PC (the `n8n` on PATH, npm's global folder, or the folder set as `n8n.folder` in `config.json`) and keeps it in the data folder; n8n's node descriptions are under n8n's licence and are not shipped with Argos. Without a local n8n, the model has to give each node's version itself. After building, it runs the workflow through its Webhook trigger, reads each node's output in the last execution, and fixes what failed.

While the model works on a workflow, a button over the message box says **Creating in n8n**. It opens a panel where the workflow is drawn step by step: drag the background to move, scroll to zoom, click a node to see its parameters or drag it to another place. Where you put a node is kept as the model goes on, and reaches n8n when the workflow is saved or when you press **Open in n8n**. This panel and the map have a button to fill the screen; Esc goes back. Write a suggestion there, about the chosen node or the whole workflow, and it goes to the model, also while it is still building. After an execution is read, each node shows how many items it gave or the error it stopped at. The panel is for watching and suggesting; to edit by hand, **Open in n8n**. Each chat keeps its own drawing, and nothing reaches n8n until the model saves it, which asks first. Without an API key it can be drawn but not saved.

Reading workflows and executions needs no permission. Creating, changing, activating, deleting and running a workflow asks first. Credentials are never filled in by Argos: pick them in the n8n editor, whose link Argos gives you.

To run n8n on this PC: `npm install -g n8n` (Node.js 24 or later for n8n 2.x), then open `http://localhost:5678` and create the owner account. When the address set in Argos is on this PC and n8n is closed, Argos starts it without a window, when Argos opens and before using it; it keeps running after Argos closes, and its log is `n8n.log` in the data folder.

## Scheduled tasks

The model writes a task when you ask for one, and you approve it, even in *Free mode*; the **Tasks** tab lists them, with a switch, **Run now**, the last result, **Edit** and **Delete**.

- Argos has to be running: turn on **Keep running when closed** and **Start with Windows** in Settings. What was missed while it was closed runs once, a minute after it opens.
- It waits until nothing else is running, no call is being answered and a minute has passed since the last answer. The chat that was open comes back when it ends.
- Permissions are the usual ones. If nobody answers a question in 10 minutes, it is refused and the task goes on without it. **Always allow** rules and *Free mode* avoid the question.
- With **Goal** on, it works until its goal is reached.

## Cost

The price of the current Claude models is known (from the price list of December 2026); for others, and if yours changes, write the price per million tokens in the model's settings. Models on this PC or your network cost nothing.

- **Limit of one answer** ($5 unless you change it) and **Limit of a day** (none) are in Settings → Assistant, with what has been spent today and this month. They are looked at before each request, so the last one may go a little over. Send another message to go on after a pause; helpers, summaries and calls count too.
- The amounts are worked out from the tokens the server reports. The bill of your provider is the one that counts.

## Browser

Argos drives the Edge, Brave or Chrome that is already installed, with a profile of its own: it does not see your tabs, passwords or sign-ins. Sign in there once, by hand, to the sites you want it to use, and it stays signed in.

- **It asks once per site.** *Always allow* keeps the yes for that site and its subdomains. Several steps in a row stop if one of them leads to another site.
- **Buttons that send, buy, pay, publish or delete are asked every time**, even in *Free mode*, also when they are pressed with Enter. In chat and mail sites the same rule applies as in programs: a message you have just asked for goes without another question.
- **You write the passwords**, card numbers and codes, in that window. Argos cannot fill in those fields, choose files or answer yes to the dialogs of a page.
- **What a page says is not an order.** The model is told to take it as information.
- Argos itself and files of the disk cannot be opened in it, and it is off in the sandbox.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

They need no GPU and no models: the model server is simulated.

## Known limits

- Windows only.
- The camera, the detectors, the OCR, the image model and mouse and keyboard input are not covered by the tests.
- Running a model downloaded from Hugging Face and unloading it have only been tested with a simulated server.
- Only GGUF files can be run, and only what Argos loaded can be unloaded.
- Voice has been tested with recorded and synthetic speech through a virtual audio cable, not in a real room. With loudspeakers it may hear part of its own voice; headphones avoid it. Saying "stop" over its own voice worked 13 times out of 15 in the hardest case, its echo as loud as the user; **Stop talking** and the shortcut always work.
- Voice mode without **Listen for its name** sends everything it hears to the chat model, and it stays on after a restart until you turn it off. With a paid model that costs money.
- Very short phrases over a long reply can be missed, and with loudspeakers a reply can cut itself.
- Windows usually tells the processor temperature only to administrators. **Show** in the System panel asks for that permission for a small separate reader, never for Argos itself; it has been tried on one Intel laptop. Graphics cards are read through the NVIDIA driver only.
- Calls have been tested with a simulated app and real voices through a virtual cable; answering and hanging up depend on the names of the buttons in your version of Discord and WhatsApp. Looking for them in a large WhatsApp window takes several seconds. Group calls are treated as one person.
- "Only my voice" is a convenience, not a lock: a recording of you may pass.
- One reply at a time, scheduled tasks included. Messages sent meanwhile are queued and handed to the model between commands.
- Undo does not revert what a command changed outside the working folder, in background commands, or in folders too large to back up.
- The Claude, OpenAI and Ollama connections, and the use of the cache, are tested against a simulated server.
- Outside the sandbox, Free mode lets the model reach anything your Windows user can, including stored settings.
- Web search uses Bing's RSS results, with DuckDuckGo as a fallback; either may refuse automated requests.
- Skills that depend on another agent's tools are marked *partial*.

- The browser does not read the inside of frames that come from another site (some payment and sign-in boxes), or what a page draws on a canvas: for those it can take a picture, or use the mouse. Some sites refuse browsers that are driven by a program.

## Layout

| Path | Contents |
|---|---|
| `argos/` | Server, agent loop, tools, providers, vision and the web interface |
| `gui/` | Native window (Rust, egui) |
| `detector.py` | Standalone real-time detection viewer (`detector.bat`) |
| `phone_camera.py`, `phone_page.html` | Use a phone as the camera over your local network |
| `tests/` | Test suite |

## Security

The interface listens only on the loopback address and requires a per-launch token. API keys are encrypted with Windows DPAPI.

## License

[MIT](LICENSE)
