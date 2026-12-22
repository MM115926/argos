"""The map of the project: which files use which, drawn for the user and told to the model.

ripplemap reads the code. It comes inside the native window's program; without that one, a ripplemap
on the PATH does. Each question reads the disk again, so there is no index to keep up to date.

In the projects the user turned it on for, the compiler proves the links beside it, when the code changes.
Only the user can turn it on: it runs the project's build files.
"""
import shutil
import subprocess
import threading

from .desktop import NATIVE

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ACTIONS = {"summary": ("part",), "overview": ("part",), "file": ("file",), "impact": ("file", "name"),
           "find": ("name",), "path": ("file", "to")}
OPTIONAL = {"summary": "part", "overview": "part", "impact": "name"}


class MapError(Exception):
    pass


_known = {}  # (path, modified): whether that build of the window has the map
_lock = threading.Lock()


def program():
    """The command that answers, or None."""
    try:
        key = (str(NATIVE), NATIVE.stat().st_mtime_ns)
    except OSError:
        key = None
    if key:
        with _lock:
            if key not in _known:
                # A window built before the map takes the word for an address: it must not be opened
                _known[key] = b"ripplemap: which files" in NATIVE.read_bytes()
            if _known[key]:
                return [str(NATIVE), "map"]
    found = shutil.which("ripplemap")
    return [found] if found else None


def ask(folders, words, notes=(), form="", timeout=60):
    command = program()
    if not command:
        raise MapError("The map needs the native window built with this version (cargo build --release in gui), "
                       "or ripplemap installed")
    for folder in folders:
        command += ["-C", str(folder)]
    for name, file in notes:
        command += ["--notes", f"{name}={file}"]
    if form:
        command += ["--format", form]
    try:
        done = subprocess.run([*command, *words], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MapError(f"The map did not answer: {error}") from None
    if done.returncode:
        raise MapError(done.stderr.decode("utf-8", "replace").strip()[:2000] or "The map failed")
    return done.stdout.decode("utf-8", "replace").strip()


def check(folder, on):
    """Turns the compiler's check on or off for a project, and says how it is."""
    return ask([folder], ["check", "on" if on else "off"])


def notes(home, chat):
    """Argos' own memory is in the map too: what it says about a file shows up beside it."""
    files = [("memory/global.md", home / "memory" / "global.md"),
             ("memory/chat.md", home / "memory" / "chats" / f"{chat}.md")]
    return [(name, file) for name, file in files if file.is_file()]


def question(args):
    """The words of a call of the tool."""
    action = str(args.get("action") or "summary")
    if action not in ACTIONS:
        raise MapError(f"action is {', '.join(ACTIONS)}")
    words = [action]
    for key in ACTIONS[action]:
        value = str(args.get(key) or "").strip()
        if not value and OPTIONAL.get(action) != key:
            raise MapError(f"{key} is missing")
        if value.startswith("-"):
            raise MapError(f"{key} cannot start with a dash")
        if value:
            words.append(value)
    return words
