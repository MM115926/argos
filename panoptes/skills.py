"""SKILL.md skills and sync from Claude Code and Codex (sources are only read)."""
import hashlib
import json
import re
import shutil
from pathlib import Path

MARK = ".panoptes-sync.json"
IGNORE = ("node_modules", ".git", "__pycache__", ".venv", MARK)
MAX_FILE = 5 * 1024 * 1024
NEEDS_OTHER_AGENT = re.compile(r"mcp__|\bsubagents?\b|\bAgent tool\b|\bWorkflow tool\b|\bTodoWrite\b|^allowed-tools:", re.M)


def frontmatter(text):
    match = re.match(r"﻿?---\s*\n(.*?)\n---\s*(?:\n|\Z)", text, re.S)
    if not match:
        return {}, text
    data, key, block = {}, None, []

    def close():
        if key:
            data[key] = " ".join(block).strip().strip("\"'")

    for line in match.group(1).splitlines():
        top = re.match(r"([A-Za-z_][\w-]*):\s*(.*)$", line)
        if top:
            close()
            key, value = top.group(1), top.group(2).strip()
            block = [] if value in (">", "|", ">-", "|-", "") else [value]
        elif key:
            block.append(line.strip())
    close()
    return data, text[match.end():]


def read_skill(folder):
    text = (folder / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    data, body = frontmatter(text)
    return {
        "name": folder.name,
        "description": data.get("description", "") or body.strip().split("\n")[0][:200],
        "body": body,
        "path": str(folder),
        "partial": bool(NEEDS_OTHER_AGENT.search(text)),
    }


def sources(home=Path.home()):
    """Skill folders of each agent."""
    claude, codex = [], []
    base = home / ".claude"
    claude += sorted(p.parent for p in (base / "skills").glob("*/SKILL.md"))
    try:
        installed = json.loads((base / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
        for entries in installed.get("plugins", {}).values():
            for entry in entries:
                folder = Path(entry["installPath"])
                claude += sorted(p.parent for p in folder.glob("skills/*/SKILL.md"))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    for root in (home / ".codex" / "skills", home / ".agents" / "skills"):
        codex += sorted(p.parent for p in root.rglob("SKILL.md"))
    return {"claude": claude, "codex": codex}


def _files(folder):
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if any(part in IGNORE for part in relative.parts) or path.is_symlink() or not path.is_file():
            continue
        if path.stat().st_size <= MAX_FILE:
            yield path, relative


def _digest(folder):
    digest = hashlib.sha256()
    for path, relative in _files(folder):
        digest.update(relative.as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def _slug(name):
    return re.sub(r"[^\w.-]+", "-", name).strip("-.") or "skill"


class Skills:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def list(self):
        found = []
        for path in sorted(self.folder.glob("*/SKILL.md")):
            try:
                found.append(read_skill(path.parent))
            except OSError:
                continue
        return found

    def get(self, name):
        return next((s for s in self.list() if s["name"] == name), None)

    def sync(self, origin, home=Path.home()):
        result = {"new": [], "updated": [], "same": [], "kept": [], "failed": []}
        seen = set()
        for source in sources(home)[origin]:
            # The same skill can be standalone and inside a plugin: the first one (the user's) wins
            if _slug(source.name) in seen:
                continue
            seen.add(_slug(source.name))
            try:
                self._sync_one(source, origin, result)
            except OSError as error:
                result["failed"].append(f"{source.name}: {error}")
        return result

    def _sync_one(self, source, origin, result):
        name = _slug(source.name)
        for candidate in (name, f"{name}-{origin}"):
            target = self.folder / candidate
            mark = self._mark(target)
            if not target.exists() or (mark and Path(mark["source"]) == source):
                break
        else:
            result["kept"].append(name)  # there is already an own skill or another one with that name
            return
        fresh = _digest(source)
        if target.exists():
            if _digest(target) != mark["digest"]:
                result["kept"].append(target.name)  # edited here: never overwritten
                return
            if fresh == mark["digest"]:
                result["same"].append(target.name)
                return
            shutil.rmtree(target)
            bucket = "updated"
        else:
            bucket = "new"
        for path, relative in _files(source):
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
        (target / MARK).write_text(json.dumps({"source": str(source), "digest": _digest(target)}),
                                   encoding="utf-8")
        result[bucket].append(target.name)

    def _mark(self, target):
        try:
            return json.loads((target / MARK).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def index(skills, budget):
    """List for the prompt. When descriptions do not fit, names remain."""
    lines, used = [], 0
    for position, skill in enumerate(skills):
        line = f"- {skill['name']}: {skill['description'][:160]}"
        if used + len(line) > budget:
            rest = ", ".join(s["name"] for s in skills[position:])
            lines.append("- Also (no description, to save space): " + rest)
            break
        lines.append(line)
        used += len(line)
    return "\n".join(lines)
