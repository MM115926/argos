"""Commands of the user's own that run before or after the agent's tools, from hooks.json.

{"hooks": [{"when": "after", "tools": "write_file|edit_file", "command": "ruff format $env:ARGOS_PATH"}]}

The command gets the call as JSON on its input, and ARGOS_TOOL and ARGOS_PATH. Before a tool, exit code 2
stops the call and what it printed is told to the model; after one, what it prints is added to the result.
"""
import json
import logging
import os
import re
import subprocess
from pathlib import Path

log = logging.getLogger("argos")
TIMEOUT = 60
EXAMPLE = ('{\n  "hooks": [\n    {"when": "after", "tools": "write_file|edit_file", '
           '"command": "Write-Output \\"edited $env:ARGOS_PATH\\""}\n  ]\n}\n')


def path(home):
    return Path(home) / "hooks.json"


def load(home):
    file = path(home)
    if not file.is_file():
        return []
    try:
        hooks = json.loads(file.read_text(encoding="utf-8")).get("hooks", [])
    except (ValueError, OSError, AttributeError) as error:
        log.warning("hooks.json could not be read: %s", error)
        return []
    return [h for h in hooks if isinstance(h, dict) and h.get("when") in ("before", "after") and h.get("command")]


def _matches(hook, name):
    try:
        return re.fullmatch(str(hook.get("tools") or ".*"), name) is not None
    except re.error:
        return False


def run(home, workspace, when, name, args, output=None, target=""):
    """(blocked, message) of the hooks for this moment of this tool."""
    messages = []
    for hook in load(home):
        if hook["when"] != when or not _matches(hook, name):
            continue
        payload = json.dumps({"tool": name, "args": args, **({"output": output[:20000]} if output is not None else {})},
                             ensure_ascii=False)
        script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$OutputEncoding=[Text.Encoding]::UTF8;\n" + hook["command"]
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], cwd=workspace,
                                  input=payload.encode("utf-8"), capture_output=True, timeout=TIMEOUT,
                                  env={**os.environ, "ARGOS_TOOL": name, "ARGOS_PATH": str(target)},
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as error:
            messages.append(f"Hook failed: {error}")
            continue
        text = (done.stdout + done.stderr).decode("utf-8", "replace").replace("\r\n", "\n").strip()[:2000]
        if when == "before" and done.returncode == 2:
            return True, text or "A hook of the user stopped this call"
        if text or done.returncode:
            messages.append(text + (f" (exit code {done.returncode})" if done.returncode else ""))
    return False, "\n".join(messages)
