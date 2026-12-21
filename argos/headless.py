"""python -m argos -p "request": one answer in the terminal, without a window, for scripts."""
import sys
import time
from pathlib import Path

from . import local, mcp
from .agent import Agent
from .skills import Skills


def run(config, prompt, allow=False, model="", workspace="", quiet=False, out=sys.stdout, err=sys.stderr):
    """Return the exit code: 0 answered, 1 failed. What needs a yes is refused unless allow."""
    config.save = lambda: None  # the model and folder chosen here are for this run only, not the window's
    for stream in (out, err):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # a console in cp1252 cannot print every reply
    if model:
        if model not in [p["name"] for p in config.data["profiles"]]:
            err.write(f"There is no model called {model}\n")
            return 1
        config.data["active"] = model
    if workspace:
        folder = Path(workspace).expanduser().resolve()
        if not folder.is_dir():
            err.write(f"The folder does not exist: {folder}\n")
            return 1
        config.data["workspace"] = str(folder)
    llama, servers = local.LlamaServer(config, "model.log"), mcp.Manager(config.home)
    agent = Agent(config, Skills(config.home / "skills"), None, llama, servers)
    agent.chat_id = f"headless-{time.strftime('%Y%m%d-%H%M%S')}"
    failed = []

    def emit(event):
        kind = event["type"]
        if kind == "text":
            out.write(event["text"])
            out.flush()
        elif kind == "message_end":
            out.write("\n")
        elif kind == "error":
            failed.append(event["text"])
        elif not quiet and kind == "tool":
            detail = next(iter(event["args"].values()), "") if event["args"] else ""
            err.write(f"[{event['name']}] {str(detail)[:200]}\n")
        elif not quiet and kind == "notice":
            err.write(f"[{event['text']}]\n")

    def ask(call_id, tool, preview, rule="", options=None):
        if tool == "ask_user":
            return "deny"  # nobody to answer: the model goes on without it
        if not allow:
            err.write(f"[refused {tool}: run with --allow to let it act]\n")
        return "allow" if allow else "deny"

    try:
        agent.run(prompt, [], emit, ask)
    except Exception as error:  # the terminal is the only place it can be seen
        err.write(f"Error: {error}\n")
        return 1
    finally:
        servers.stop()
        llama.stop()
    if failed:
        err.write("\n".join(failed) + "\n")
        return 1
    return 0
