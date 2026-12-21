"""Secrets never reach a model on another computer: each is replaced by a mark that only this PC can undo."""
import hashlib
import ipaddress
import re
from urllib.parse import urlsplit

PATTERNS = [
    r"sk-ant-[A-Za-z0-9_\-]{20,}",
    r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{32,}",
    r"gh[pousr]_[A-Za-z0-9]{36,}",
    r"github_pat_[A-Za-z0-9_]{40,}",
    r"glpat-[A-Za-z0-9_\-]{20,}",
    r"xox[abposr]-[A-Za-z0-9\-]{10,}",
    r"AKIA[0-9A-Z]{16}",
    r"AIza[0-9A-Za-z_\-]{35}",
    r"hf_[A-Za-z0-9]{30,}",
    r"nvapi-[A-Za-z0-9_\-]{30,}",
    r"sk-or-v1-[a-f0-9]{40,}",
    r"gsk_[A-Za-z0-9]{40,}",
    r"[rs]k_live_[A-Za-z0-9]{20,}",
    r"\d{8,10}:AA[A-Za-z0-9_\-]{33}",  # Telegram bot
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----",
]
SECRET = re.compile("|".join(f"(?:{p})" for p in PATTERNS))
# Card numbers in groups of four, as people write them: plain runs of digits are too often ids
CARD = re.compile(r"(?<![\d-])(?:\d{4}[ -]){3}\d{1,4}(?![\d-])")
MARK = re.compile(r"\[hidden secret ([0-9a-f]{10})\]")

_known = {}  # mark: the secret, for this run only


def _luhn(digits):
    total = 0
    for i, d in enumerate(reversed(digits)):
        d = int(d) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def _mark(secret):
    mark = f"[hidden secret {hashlib.sha256(secret.encode()).hexdigest()[:10]}]"
    _known[mark] = secret
    return mark


def _card(match):
    digits = re.sub(r"\D", "", match.group())
    return _mark(match.group()) if 13 <= len(digits) <= 19 and _luhn(digits) else match.group()


def hide(text):
    if not isinstance(text, str) or not text:
        return text
    return CARD.sub(_card, SECRET.sub(lambda m: _mark(m.group()), text))


def _deep(value, change):
    if isinstance(value, str):
        return change(value)
    if isinstance(value, dict):
        return {k: _deep(v, change) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep(v, change) for v in value]
    return value


def messages(history):
    """A copy of the history with every secret in text and in tool arguments marked."""
    return [{**m, "content": hide(m.get("content")),
             **({"tool_calls": [{**c, "args": _deep(c["args"], hide)} for c in m["tool_calls"]]}
                if m.get("tool_calls") else {})} for m in history]


def restore(args):
    """The real secrets back in place of their marks, in what the model asked to write."""
    return _deep(args, lambda text: MARK.sub(lambda m: _known.get(m.group(), m.group()), text))


def remote(url):
    """Whether the model runs on another computer. This PC and the local network count as here."""
    host = urlsplit(url or "").hostname or ""
    if host == "localhost" or host.endswith(".local"):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (address.is_loopback or address.is_private or address.is_link_local)
