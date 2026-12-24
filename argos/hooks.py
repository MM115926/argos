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
        hooks = json.loads(file.read_text(encoding="utf-8-sig")).get("hooks", [])
    except (ValueError, OSError, AttributeError) as error:
        log.warning("hooks.json could not be read: %s", error)
        return []
    return [h for h in hooks if isinstance(h, dict) and h.get("when") in ("before", "after") and h.get("command")]


def _read(home):
    """The whole file, to change it: one that cannot be read is never written over."""
    file = path(home)
    if not file.is_file():
        return {"hooks": []}
    try:
        data = json.loads(file.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError(f"hooks.json is not valid JSON, so it was left as it is ({error}). The user can mend it in "
                         "Settings > Connections > Hooks") from None
    if not isinstance(data, dict) or not isinstance(data.setdefault("hooks", []), list):
        raise ValueError('hooks.json must hold {"hooks": [...]}: it was left as it is')
    return data


def describe(hook):
    if not isinstance(hook, dict):
        return f"not a hook: {hook}"
    return f"{hook.get('when')} {hook.get('tools') or 'any tool'}\n{hook.get('command')}"


def listing(home):
    return "\n".join(f"{n}. {describe(h)}" for n, h in enumerate(_read(home)["hooks"], 1)) or "There are no hooks"


def plan(home, args):
    """(the file as it would be, what changes in words) for add, change or remove. Nothing is written."""
    data, action = _read(home), args.get("action")
    if action not in ("add", "change", "remove"):
        raise ValueError("action is list, add, change or remove")
    hooks, old = data["hooks"], None
    if action != "add":
        number = args.get("number")
        if not isinstance(number, int) or not 1 <= number <= len(hooks):
            raise ValueError("number must be one of the list")
        old = hooks[number - 1]
    if action == "remove":
        del hooks[number - 1]
        return data, f"Remove this hook\n{describe(old)}"
    new = {**(old if isinstance(old, dict) else {}), **{k: str(args[k]).strip() for k in ("when", "tools", "command") if args.get(k)}}
    if new.get("when") not in ("before", "after"):
        raise ValueError("when is before or after")
    if not new.get("command"):
        raise ValueError("command is empty")
    try:
        re.compile(new.get("tools") or "")
    except re.error as error:
        raise ValueError(f"tools is not a valid regular expression: {error}") from None
    if action == "add":
        hooks.append(new)
        return data, f"Add a hook: it will run by itself every time\n{describe(new)}"
    hooks[number - 1] = new
    return data, f"Change this hook\n{describe(old)}\nto\n{describe(new)}"


def change(home, args):
    if args.get("action") == "list":
        return listing(home)
    data, _ = plan(home, args)
    file = path(home)
    temp = file.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(file)
    return "Saved; it counts from the next tool on. The hooks now:\n" + listing(home)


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
