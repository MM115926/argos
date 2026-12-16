# Argos

A local coding agent with eyes: it reads, edits and runs code with the model you choose, and can look through your camera and at your screens.

![Argos home screen with an animated particle core and suggested tasks](docs/images/home.png)

## Features

- **Any model, by URL.** llama-server, LM Studio and other OpenAI-compatible servers, Ollama, the Claude API and the OpenAI API.
- **Coding tools.** Read, search, write and edit files, and run PowerShell commands. File edits can be undone.
- **You stay in control.** Every write and command is shown before it happens, unless you turn on *Free mode*.
- **Skills.** `SKILL.md` skills, with one-click sync from Claude Code and Codex. The originals are only read.
- **Vision.** Webcam or iPhone camera, local object detectors, OCR and a small image model. Models that cannot see receive a text report. The model can ask for a camera picture or a screenshot of any monitor (you are asked first, unless free mode is on). The camera view can go full screen.
- **Models from Hugging Face.** Search the Hub, see downloads, likes, formats and file sizes, download, run the GGUF ones and unload them from memory.
- **A desktop app feel.** No console window, a built-in log viewer, start with Windows, desktop shortcut.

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

Model weights are not included. Put them in these places:

| What | Where |
|---|---|
| Object detectors, face detector | `weights/` (the file names are listed in `detector.py`) |
| OCR (PP-OCRv6 det, rec and dictionary) | `weights/ocr/` |
| Image model: `Qwen3.5-2B-Q4_K_M.gguf` and `mmproj-Qwen3.5-2B-BF16.gguf` | `%LOCALAPPDATA%\argos\models\` |

The **Download image model** button in the Vision panel fetches both image model files (1.9 GB); it only shows when they are missing and the main model cannot see.

**Hugging Face** under the Model selector searches the Hub (downloads, likes and formats shown) and downloads any public model. **Use** on a downloaded GGUF adds it as a model that Argos serves with `llama-server`. **Unload** takes out of memory what Argos loaded.

The image model also needs `llama-server` from llama.cpp on your `PATH`.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

They need no GPU and no models: the model server is simulated.

## Known limits

- The camera, the detectors, the OCR and the image model are not covered by the tests.
- Running a model downloaded from Hugging Face and unloading it have only been tested with a simulated server.
- Only public Hugging Face models can be downloaded, and only GGUF files can be run.
- The Claude, OpenAI and Ollama connections are tested against a simulated server.
- In Free mode a command can reach anything your Windows user can, including stored settings. Use it in folders you can afford to lose.
- Skills that depend on another agent's tools are marked *partial*.

## Layout

| Path | Contents |
|---|---|
| `argos/` | Server, agent loop, tools, providers, vision and the web interface |
| `detector.py` | Standalone real-time detection viewer (`detector.bat`) |
| `phone_camera.py`, `phone_page.html` | Use a phone as the camera over your local network |
| `tests/` | Test suite |

## Security

The interface listens only on the loopback address and requires a per-launch token. API keys are encrypted with Windows DPAPI.
