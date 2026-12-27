"""Tasks that Argos does by itself at their time: every day, some days of the week, every so many minutes or once."""
import json
import logging
import threading
import time
import uuid
from datetime import date, datetime, timedelta

log = logging.getLogger("argos")
MOST = 50
SOONEST = 15  # minutes between two runs of the same task
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
AWAY = ("\n# Scheduled task\nThis is a task the user left for this hour, and they may not be there. Do it whole with what you have. What "
        "needs their yes waits a few minutes and is then refused: go on without it and say so. End with a short summary "
        "of the result, which is what they will read.\n")


def _days(value):
    words = [value] if isinstance(value, str) else list(value or [])
    found = set()
    for word in (str(w).strip().lower() for w in words):
        if word in ("daily", "every day", "all"):
            found |= set(range(7))
        elif word in ("weekdays", "workdays"):
            found |= set(range(5))
        elif word in ("weekend", "weekends"):
            found |= {5, 6}
        elif word.isdigit() and int(word) < 7:
            found.add(int(word))
        elif word[:3] in DAYS:
            found.add(DAYS.index(word[:3]))
        else:
            raise ValueError(f"{word!r} is not a day: use mon, tue, wed, thu, fri, sat, sun, daily or weekdays")
    return sorted(found)


def read(given):
    """A task as it is kept, from what the user or the model wrote; ValueError says what is wrong with it."""
    text = str(given.get("text") or "").strip()
    if not text:
        raise ValueError("Say what has to be done")
    if len(text) > 8000:
        raise ValueError("The task is too long: 8,000 characters at most")
    task = {"text": text, "name": " ".join(str(given.get("name") or text).split())[:60], "goal": given.get("goal") is True}
    if given.get("minutes"):
        minutes = int(float(given["minutes"]))
        if not SOONEST <= minutes <= 366 * 1440:
            raise ValueError(f"A task can be repeated every {SOONEST} minutes at most")
        return {**task, "minutes": minutes}
    try:
        task["at"] = datetime.strptime(str(given.get("at") or "").strip(), "%H:%M").strftime("%H:%M")
    except ValueError:
        raise ValueError("Give the time as 08:30, or how many minutes there are between two runs") from None
    if given.get("date"):
        try:
            task["date"] = date.fromisoformat(str(given["date"]).strip()).isoformat()
        except ValueError:
            raise ValueError("Give the date as 2027-01-31") from None
        return task
    return {**task, "days": _days(given.get("days")) or list(range(7))}


def following(task, after):
    """When it is next due after a moment, in seconds, or None when it will not be again."""
    if task.get("minutes"):
        return after + task["minutes"] * 60
    hour, minute = map(int, task["at"].split(":"))
    if task.get("date"):
        when = datetime.combine(date.fromisoformat(task["date"]), datetime.min.time()).replace(hour=hour, minute=minute).timestamp()
        return when if when > after else None
    first = datetime.fromtimestamp(after).replace(hour=hour, minute=minute, second=0, microsecond=0)
    for ahead in range(8):
        # In local time each day: adding 24 hours would move it when the clocks change
        when = first + timedelta(days=ahead)
        if when.weekday() in task["days"] and when.timestamp() > after:
            return when.timestamp()
    return None


def when(task):
    """In words, for the user and the model."""
    if task.get("minutes"):
        minutes = task["minutes"]
        if minutes % 60:
            return f"every {minutes} minutes"
        return "every hour" if minutes == 60 else f"every {minutes // 60} hours"
    if task.get("date"):
        return f"on {task['date']} at {task['at']}"
    days = task["days"]
    label = ("every day" if len(days) == 7 else "Monday to Friday" if days == list(range(5))
             else ", ".join(NAMES[d] for d in days))
    return f"{label} at {task['at']}"


class Schedule:
    """start(task) is called from a thread when one is due; False when it cannot be now, and it is asked again."""

    def __init__(self, home, start, settle=60):
        self.path, self.start = home / "schedule.json", start
        self.lock, self.changed, self.closed = threading.RLock(), threading.Event(), False
        self.ready = time.time() + settle  # what was missed while Argos was closed waits until it has settled
        try:
            self.items = [t for t in json.loads(self.path.read_text(encoding="utf-8"))
                          if isinstance(t, dict) and t.get("id") and t.get("text") and (t.get("minutes") or t.get("at"))]
        except (OSError, ValueError, TypeError):
            self.items = []

    def begin(self):
        """Once everything a task needs is there."""
        threading.Thread(target=self._run, daemon=True).start()

    def _save(self):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)
        self.changed.set()

    def get(self, number):
        with self.lock:
            found = next((t for t in self.items if t["id"] == number), None)
            if not found:
                raise ValueError("That task does not exist")
            return found

    def save(self, given, folder):
        """A new task, or another version of the one whose id is given."""
        task, now = read(given), time.time()
        due = following(task, now)
        if due is None:
            raise ValueError("That moment has already gone by")
        with self.lock:
            old = self.get(given["id"]) if given.get("id") else None
            if not old and len(self.items) >= MOST:
                raise ValueError("There are too many tasks: remove some first")
            task = {"id": old["id"] if old else uuid.uuid4().hex[:8], **task, "on": True, "next": due,
                    "folder": old["folder"] if old else str(folder), **({"last": old["last"]} if old and old.get("last") else {})}
            self.items = [task if t is old else t for t in self.items] if old else [*self.items, task]
            self._save()
        return task

    def remove(self, number):
        with self.lock:
            found = self.get(number)
            self.items = [t for t in self.items if t is not found]
            self._save()

    def switch(self, number, on):
        with self.lock:
            task = self.get(number)
            due = following(task, time.time()) if on else None
            if on and due is None:
                raise ValueError("Its moment has already gone by: change its date")
            task["on"], task["next"] = on, due
            self._save()

    def finished(self, number, **result):
        """How it went; the task may have been removed meanwhile."""
        with self.lock:
            for task in self.items:
                if task["id"] == number:
                    task["last"] = {"time": time.time(), **result}
                    self._save()

    def list(self):
        with self.lock:
            return [{**t, "when": when(t)} for t in self.items]

    def _due(self):
        with self.lock:
            now = time.time()
            waiting = [t for t in self.items if t.get("on") and t.get("next") and t["next"] <= now]
            return min(waiting, key=lambda t: t["next"], default=None) if now >= self.ready else None

    def _run(self):
        while not self.closed:
            task = self._due()
            if task:
                try:
                    began = self.start(dict(task))
                except Exception as error:
                    log.exception("A scheduled task could not start")
                    self.finished(task["id"], state="failed", text=str(error)[:300])
                    began = True
                if began:
                    with self.lock:
                        # However many times it was missed, it runs once
                        task["next"] = following(task, time.time())
                        task["on"] = task["next"] is not None
                        self._save()
                        self.changed.clear()
            with self.lock:
                soon = min((t["next"] for t in self.items if t.get("on") and t.get("next")), default=time.time() + 30) - time.time()
            self.changed.wait(5 if task else min(max(soon, 1), 30))  # no more than 30 s: the clock may be changed
            self.changed.clear()

    def close(self):
        self.closed = True
        self.changed.set()
