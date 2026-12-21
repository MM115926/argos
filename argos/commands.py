"""Saved prompts run with /name: Markdown files in the project or in the Argos folder."""
import re
from pathlib import Path

NAME = re.compile(r"[\w-]{1,60}")


def folders(home, workspace):
    """Where they are looked for, the first that has the name wins: this project, then every project."""
    workspace = Path(workspace)
    return [workspace / ".argos" / "commands", workspace / ".claude" / "commands", Path(home) / "commands"]


def _split(text):
    """(description from the front matter, body)."""
    match = re.match(r"---\n(.*?)\n---\n?", text.replace("\r\n", "\n"), re.S)
    if not match:
        return "", text
    found = re.search(r"^description:\s*(.+)$", match.group(1), re.M)
    return (found.group(1).strip().strip("\"'") if found else ""), text[match.end():]


def listing(home, workspace):
    seen = {}
    for folder in folders(home, workspace):
        for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
            if NAME.fullmatch(path.stem) and path.stem not in seen:
                description, body = _split(path.read_text(encoding="utf-8", errors="replace"))
                seen[path.stem] = description or body.strip().split("\n")[0][:100]
    return [{"name": name, "description": about} for name, about in seen.items()]


def expand(home, workspace, text):
    """The prompt for "/name arguments", or None when there is no such command."""
    name, _, arguments = text[1:].partition(" ")
    if not NAME.fullmatch(name):
        return None
    for folder in folders(home, workspace):
        path = folder / f"{name}.md"
        if path.is_file():
            body = _split(path.read_text(encoding="utf-8", errors="replace"))[1].strip()
            arguments = arguments.strip()
            if "$ARGUMENTS" in body:
                return body.replace("$ARGUMENTS", arguments)
            return f"{body}\n\n{arguments}" if arguments else body
    return None
