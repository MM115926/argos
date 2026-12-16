"""Agent tools: files, search, commands, vision and skills."""
import difflib
import fnmatch
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

from . import screen

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "target", "dist", "build", ".godot"}


class ToolError(Exception):
    pass


def _spec(tool, description, required, **properties):
    return {"name": tool,"description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}}


_S = {"type": "string"}
_I = {"type": "integer"}
_B = {"type": "boolean"}

SPECS = [
    _spec("read_file", "Read a text file with line numbers.", ["path"], path=_S, offset=_I, limit=_I),
    _spec("write_file", "Create or overwrite a whole file.", ["path", "content"], path=_S, content=_S),
    _spec("edit_file", "Replace an exact fragment of a file. old must appear exactly once unless "
          "replace_all. Read the file first. Do not include line numbers.",
          ["path", "old", "new"], path=_S, old=_S, new=_S, replace_all=_B),
    _spec("list_dir", "List a folder.", [], path=_S),
    _spec("glob", "Find files by pattern, e.g. **/*.py", ["pattern"], pattern=_S, path=_S),
    _spec("grep", "Search file contents with a regular expression.", ["pattern"], pattern=_S, path=_S,
          glob=_S, ignore_case=_B),
    _spec("run_command", "Run a Windows PowerShell command in the working folder.", ["command"],
          command=_S, timeout=_I),
    _spec("look", "Take a picture with the camera (turning it on if needed) to see what is in front of it.",
          [], question=_S),
    _spec("screen", "Take a screenshot. monitor is a monitor number; omit it or use 0 for all monitors at "
          "once. The result lists the monitors, so you can then pick one to see it in detail.", [],
          monitor=_I, question=_S),
    _spec("skill", "Load a skill's instructions before doing a task it covers.", ["name"], name=_S),
]

ASK = {"write_file", "edit_file", "run_command"}


def read_text(path):
    """Return (text with \\n, encoding, newline) so the file can be rewritten without damage."""
    raw = path.read_bytes()
    if b"\0" in raw[:4096] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ToolError(f"{path} is a binary file")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    else:
        encoding = "utf-8"
    try:
        text = raw.decode(encoding)
    except UnicodeDecodeError:
        encoding = "cp1252"
        text = raw.decode(encoding, "replace")
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), encoding, newline


def _write(path, text, encoding, newline):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\n", newline).encode(encoding))


class Backups:
    """Copy of every file before the agent touches it, so changes can be undone."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def save(self, path):
        key = f"{time.time_ns()}-{uuid.uuid4().hex[:6]}"
        existed = path.exists()
        if existed:
            (self.folder / (key + ".bak")).write_bytes(path.read_bytes())
        (self.folder / (key + ".json")).write_text(
            json.dumps({"path": str(path), "existed": existed}), encoding="utf-8")

    def undo(self):
        entries = sorted(self.folder.glob("*.json"))
        if not entries:
            return "Nothing to undo"
        entry = entries[-1]
        data = json.loads(entry.read_text(encoding="utf-8"))
        path, copy = Path(data["path"]), entry.with_suffix(".bak")
        if data["existed"]:
            path.write_bytes(copy.read_bytes())
            copy.unlink()
            message = f"Restored {path}"
        else:
            path.unlink(missing_ok=True)
            message = f"Deleted {path} (the agent had created it)"
        entry.unlink()
        return message


class Toolbox:
    def __init__(self, workspace, home, skills, vision=None, limit=12000, cancel=None, disabled=(), sees=False):
        self.workspace = Path(workspace).resolve()
        self.home = Path(home).resolve()
        self.skills = skills
        self.vision = vision
        self.limit = limit
        self.cancel = cancel
        self.disabled = set(disabled)
        self.sees = sees
        self.backups = Backups(self.home / "backups")

    def resolve(self, path):
        path = Path(os.path.expandvars(str(path or "."))).expanduser()
        if not path.is_absolute():
            path = self.workspace / path
        path = path.resolve()
        # Not even in free mode: keys and permission settings live there
        if path.is_relative_to(self.home) and not path.is_relative_to(self.skills.folder.resolve()):
            raise ToolError("The Argos settings folder is protected")
        return path

    def needs_permission(self, name, args):
        """Writing, running and screenshots always; the camera only if it is off; reading only outside
        the working folder."""
        if name in ASK or name == "screen":
            return True
        if name == "look":
            return bool(self.vision) and not self.vision.running
        if name in ("read_file", "list_dir", "glob", "grep"):
            path = self.resolve(args.get("path"))
            inside = (self.workspace, self.skills.folder.resolve())
            pattern = str(args.get("pattern", "")) if name == "glob" else ""
            return ".." in pattern or not any(path.is_relative_to(root) for root in inside)
        return False

    def preview(self, name, args):
        """What the user sees before accepting."""
        if name == "run_command":
            return str(args.get("command", ""))
        if name == "look":
            return "The camera is off: it will be turned on, take one picture and be turned off."
        if name == "screen":
            number = args.get("monitor") or 0
            target = f"monitor {number}" if number else "all monitors"
            return f"Screenshot of {target}. Everything visible there is sent to the model."
        path = self.resolve(args.get("path"))
        if name in ("write_file", "edit_file"):
            old = read_text(path)[0] if path.is_file() else ""
            if name == "write_file":
                new = str(args.get("content", "")).replace("\r\n", "\n")
            else:
                new = self._replace(old, args)[0]
            diff = difflib.unified_diff(old.splitlines(), new.splitlines(), str(path), str(path), lineterm="")
            return "\n".join(list(diff)[:400]) or f"{path} (no changes)"
        return f"{name}: {path}"

    def run(self, name, args):
        """Return (text, images)."""
        if "_invalid" in args:
            raise ToolError("The arguments were not valid JSON. Repeat the call. Received: " + args["_invalid"])
        spec = next((s for s in SPECS if s["name"] == name), None)
        if not spec:
            raise ToolError(f"There is no tool called {name}")
        missing = [k for k in spec["parameters"]["required"] if k not in args]
        if missing:
            raise ToolError(f"Missing arguments: {', '.join(missing)}")
        result = getattr(self, "_" + name)(args)
        text, images = result if isinstance(result, tuple) else (result, [])
        if len(text) > self.limit:
            half = self.limit // 2
            text = f"{text[:half]}\n… [{len(text) - self.limit} characters trimmed] …\n{text[-half:]}"
        return text, images

    def _read_file(self, args):
        path = self.resolve(args["path"])
        if not path.is_file():
            raise ToolError(f"File not found: {path}")
        lines = read_text(path)[0].split("\n")
        start = max(int(args.get("offset") or 1), 1)
        count = max(int(args.get("limit") or 2000), 1)
        out, size = [], 0
        for number, line in enumerate(lines[start - 1:start - 1 + count], start):
            row = f"{number}\t{line[:1000]}"
            size += len(row) + 1
            if size > self.limit - 200 and out:
                break
            out.append(row)
        end = start + len(out) - 1
        if end < len(lines):
            out.append(f"… ({len(lines)} lines; continue with offset={end + 1})")
        return "\n".join(out)

    def _write_file(self, args):
        path = self.resolve(args["path"])
        content = str(args["content"]).replace("\r\n", "\n")
        _, encoding, newline = read_text(path) if path.is_file() else ("", "utf-8", "\n")
        self.backups.save(path)
        _write(path, content, encoding, newline)
        return f"Wrote {path} ({content.count(chr(10)) + 1} lines)"

    def _replace(self, text, args):
        old = str(args.get("old", "")).replace("\r\n", "\n")
        new = str(args.get("new", "")).replace("\r\n", "\n")
        if not old:
            raise ToolError("old is empty; use write_file to create a file")
        count = text.count(old)
        if count == 0:
            raise ToolError("old does not appear verbatim in the file. Read it again and copy the exact text, "
                            "with the same indentation and no line numbers")
        if count > 1 and not args.get("replace_all"):
            raise ToolError(f"old appears {count} times; add more context or use replace_all")
        return text.replace(old, new), count

    def _edit_file(self, args):
        path = self.resolve(args["path"])
        if not path.is_file():
            raise ToolError(f"File not found: {path}")
        text, encoding, newline = read_text(path)
        changed, count = self._replace(text, args)
        self.backups.save(path)
        _write(path, changed, encoding, newline)
        return f"Edited {path} ({count} replacement(s))"

    def _list_dir(self, args):
        path = self.resolve(args.get("path"))
        if not path.is_dir():
            raise ToolError(f"Folder not found: {path}")
        entries = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        rows = [p.name + "/" if p.is_dir() else f"{p.name}  ({p.stat().st_size} B)" for p in entries[:500]]
        return "\n".join(rows) or "(empty)"

    def _walk(self, root):
        deadline = time.monotonic() + 20
        for folder, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and Path(folder, d).resolve() != self.home)
            for name in files:
                yield Path(folder, name)
            if time.monotonic() > deadline or (self.cancel and self.cancel.is_set()):
                return

    def _glob(self, args):
        root = self.resolve(args.get("path"))
        pattern = str(args["pattern"]).replace("\\", "/")
        regex = re.escape(pattern).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*")
        regex = re.compile(regex.replace(r"\*", "[^/]*").replace(r"\?", "[^/]") + r"\Z", re.I)
        found = []
        for path in self._walk(root):
            if regex.match(path.relative_to(root).as_posix()):
                found.append(path.relative_to(root).as_posix())
                if len(found) >= 300:
                    break
        return "\n".join(found) or "No results"

    def _grep(self, args):
        root = self.resolve(args.get("path"))
        try:
            regex = re.compile(args["pattern"], re.I if args.get("ignore_case") else 0)
        except re.error as error:
            raise ToolError(f"Invalid regular expression: {error}") from None
        pattern = args.get("glob")
        found = []
        for path in [root] if root.is_file() else self._walk(root):
            if pattern and not fnmatch.fnmatch(path.name, pattern.rsplit("/", 1)[-1]):
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
                lines = read_text(path)[0].split("\n")
            except (OSError, ToolError):
                continue
            for number, line in enumerate(lines, 1):
                if regex.search(line):
                    found.append(f"{path}:{number}: {line.strip()[:200]}")
                    if len(found) >= 200:
                        return "\n".join(found) + "\n… (more results)"
        return "\n".join(found) or "No results"

    def _run_command(self, args):
        timeout = min(max(int(args.get("timeout") or 120), 1), 1800)
        script = ("$ProgressPreference='SilentlyContinue';"
                  "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$OutputEncoding=[Text.Encoding]::UTF8;\n"
                  f"{args['command']}\n"
                  "if ($LASTEXITCODE) { exit $LASTEXITCODE } elseif (-not $?) { exit 1 }")
        # To a file, not a pipe: a grandchild that inherits it cannot leave us hanging
        log = self.home / f"cmd-{uuid.uuid4().hex}.log"
        status = None
        try:
            with open(log, "wb") as out:
                process = subprocess.Popen(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", script], cwd=self.workspace,
                    stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                start = time.monotonic()
                while process.poll() is None:
                    if self.cancel and self.cancel.is_set():
                        status = "cancelled by the user"
                    elif time.monotonic() - start > timeout:
                        status = f"still running after {timeout} s, process killed"
                    if status:
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        process.wait(10)
                        break
                    time.sleep(0.05)
            output = log.read_bytes()[-200_000:].decode("utf-8", "replace").replace("\r\n", "\n").strip()
        finally:
            try:
                log.unlink(missing_ok=True)
            except OSError:
                pass  # a process still alive keeps it open
        return f"{output or '(no output)'}\n[{status or f'exit code {process.returncode}'}]"

    def _look(self, args):
        if not self.vision:
            raise ToolError("Vision is not available")
        return self.vision.look(str(args.get("question") or ""), self.sees, self.cancel)

    def _screen(self, args):
        if not self.sees and not self.vision:
            raise ToolError("The model cannot see and local vision is disabled")
        found = screen.monitors()
        number = int(args.get("monitor") or 0)
        if not 0 <= number <= len(found):
            raise ToolError(f"There is no monitor {number}. Monitors:\n{screen.describe(found)}")
        image = screen.grab(number, found)
        shown = f"monitor {number}" if number else "all monitors"
        text = f"Screenshot of {shown}. Monitors:\n{screen.describe(found)}"
        if not self.sees:
            import numpy

            frame = numpy.asarray(image)[:, :, ::-1].copy()  # the local models expect BGR
            text += "\n" + self.vision.analyze(frame, str(args.get("question") or ""), objects=False)
        return text, [screen.encode(image)]

    def _skill(self, args):
        skill = self.skills.get(str(args["name"]).lstrip("/"))
        if not skill or skill["name"] in self.disabled:
            raise ToolError(f"There is no enabled skill called {args['name']}")
        folder = Path(skill["path"])
        extra = [p.relative_to(folder).as_posix() for p in folder.rglob("*")
                 if p.is_file() and p.name not in ("SKILL.md", ".argos-sync.json")]
        files = f"\nSkill files (read them with read_file): {', '.join(extra[:60])}" if extra else ""
        return f"Skill folder: {folder}{files}\n\n{skill['body']}"
