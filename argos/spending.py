"""What the models that are paid for cost: their prices, the money of one answer and that of each day."""
import json
import logging
import re
import threading
import time

from . import redact

log = logging.getLogger("argos")
DAYS = 400  # kept in the file

# Dollars per million tokens read and written, and what reading from the cache costs as a part of the first.
# From https://platform.claude.com/docs/en/about-claude/pricing, 27 December 2026
PRICES = {
    "claude-fable-5-2": (8, 40, 0.025), "claude-mythos-5-2": (8, 40, 0.025),
    "claude-fable-5-1": (10, 50, 0.025), "claude-mythos-5-1": (10, 50, 0.025),
    "claude-fable-5": (10, 50, 0.1), "claude-mythos-5": (10, 50, 0.1),
    "claude-opus-5-6": (4, 20, 0.05), "claude-opus-5-5": (4, 20, 0.05), "claude-opus-5": (5, 25, 0.1),
    "claude-opus-4-8": (5, 25, 0.1), "claude-opus-4-7": (5, 25, 0.1), "claude-opus-4-6": (5, 25, 0.1),
    "claude-opus-4-5": (5, 25, 0.1),
    "claude-sonnet-5-6": (2, 10, 0.05), "claude-sonnet-5-5": (2, 10, 0.05), "claude-sonnet-5": (2, 10, 0.1),
    "claude-sonnet-4-6": (3, 15, 0.1), "claude-sonnet-4-5": (3, 15, 0.1),
    "claude-haiku-5-5": (0.1, 0.5, 0.1), "claude-haiku-4-5": (1, 5, 0.1),
}
LONG = {"claude-haiku-5-5": (100_000, 5)}  # requests that read more than this cost so many times more
WRITING = 1.25  # what keeping something in the cache costs, against just reading it


def rates(profile):
    """(read, written, part paid for what comes from the cache), or None when the price is not known."""
    # Only the date of a version may follow: a newer model with a longer name has a price of its own
    name = re.sub(r"-(\d{8}|latest)$", "", str(profile.get("model") or ""))
    known = PRICES.get(name) if profile["type"] == "anthropic" else None
    own = profile.get("price")
    if own:
        return own[0], own[1], known[2] if known else 0.1 if profile["type"] == "anthropic" else 1
    if not redact.remote(profile["url"]):
        return 0, 0, 0
    return known


def cost(profile, usage):
    """Dollars of one request, or None when the price is not known."""
    found = rates(profile)
    if not found:
        return None
    read, written, part = found
    total, cached, kept = (usage.get(k) or 0 for k in ("input", "cached", "kept"))
    amount = ((total - cached - kept) + cached * part + kept * WRITING) * read + (usage.get("output") or 0) * written
    name = re.sub(r"-(\d{8}|latest)$", "", str(profile.get("model") or ""))
    if name in LONG and not profile.get("price") and total > LONG[name][0]:
        amount *= LONG[name][1]
    return amount / 1e6


def price(value):
    """The price typed for a model as [read, written], or None when it is left empty."""
    if not value or all(str(v if v is not None else "").strip() == "" for v in value):
        return None
    try:
        found = [float(str(v).strip().replace(",", ".")) for v in value]
    except ValueError:
        found = []
    if len(found) != 2 or not all(0 <= v < 100_000 for v in found):
        raise ValueError("The price is two amounts in dollars per million tokens: what is read and what is written")
    return found


def money(amount):
    return f"${amount:.2f}" if amount >= 0.1 or not amount else f"${amount:.4f}"


class Purse:
    """What one answer has cost, with its helpers."""

    def __init__(self):
        self.cost, self.unknown, self.lock = 0.0, False, threading.Lock()

    def add(self, amount):
        with self.lock:
            if amount is None:
                self.unknown = True
            else:
                self.cost += amount


class Ledger:
    """What each day has cost, in a file of the settings folder."""

    def __init__(self, home):
        self.path, self.lock = home / "spending.json", threading.Lock()
        self.days = self._read()

    def _read(self):
        try:
            return {str(k): float(v) for k, v in json.loads(self.path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def add(self, amount):
        if not amount:
            return
        with self.lock:
            self.days = self._read() or self.days  # python -m argos -p writes here too
            day = time.strftime("%Y-%m-%d")
            self.days[day] = self.days.get(day, 0.0) + amount
            self.days = dict(sorted(self.days.items())[-DAYS:])
            try:
                temp = self.path.with_suffix(".tmp")
                temp.write_text(json.dumps(self.days, indent=1), encoding="utf-8")
                temp.replace(self.path)
            except OSError as error:
                log.warning("The spending could not be saved: %s", error)

    def today(self):
        return self.days.get(time.strftime("%Y-%m-%d"), 0.0)

    def month(self):
        with self.lock:
            return sum(v for k, v in self.days.items() if k.startswith(time.strftime("%Y-%m-")))


def over(app, purse, ledger):
    """Why no more may be spent, or "". app: the settings with the limits, 0 for none."""
    answer, day = app.get("spend_answer") or 0, app.get("spend_day") or 0
    if answer and purse.cost >= answer:
        return (f"Paused: this answer has cost {money(purse.cost)}, and the limit is {money(answer)}. "
                "Write to go on with another as much, or change it in Settings → Assistant")
    if day and ledger.today() >= day:
        return (f"Paused: today has cost {money(ledger.today())}, and the limit of a day is {money(day)}. "
                "Change it in Settings → Assistant")
    return ""
