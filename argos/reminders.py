"""Reminders and timers: kept on disk, so closing the app does not lose them."""
import json
import logging
import threading
import time
import uuid

log = logging.getLogger("argos")
MOST = 200


class Reminders:
    """due(text) is called from a thread when the time of one comes; text is empty for a timer."""

    def __init__(self, home, due):
        self.path, self.due = home / "reminders.json", due
        self.lock, self.changed, self.closed = threading.Lock(), threading.Event(), False
        try:
            self.items = [r for r in json.loads(self.path.read_text(encoding="utf-8"))
                          if isinstance(r.get("at"), (int, float)) and isinstance(r.get("text"), str) and r.get("id")]
        except (OSError, ValueError, AttributeError):
            self.items = []
        threading.Thread(target=self._run, daemon=True).start()

    def _save(self):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)

    def add(self, seconds, text):
        if not 1 <= seconds <= 366 * 86400:
            raise ValueError("A reminder can be set from one second to a year ahead")
        item = {"id": uuid.uuid4().hex[:8], "at": time.time() + seconds, "text": " ".join(str(text).split())[:300]}
        with self.lock:
            if len(self.items) >= MOST:
                raise ValueError("There are too many reminders: remove some first")
            self.items = sorted([*self.items, item], key=lambda r: r["at"])
            self._save()
        self.changed.set()
        return item

    def remove(self, number):
        with self.lock:
            left = [r for r in self.items if r["id"] != number]
            if len(left) == len(self.items):
                raise ValueError("That reminder does not exist")
            self.items = left
            self._save()
        self.changed.set()

    def list(self):
        with self.lock:
            return list(self.items)

    def _run(self):
        while not self.closed:
            with self.lock:
                now = time.time()
                ready = [r for r in self.items if r["at"] <= now]
                if ready:
                    self.items = self.items[len(ready):]
                    self._save()
                wait = min(self.items[0]["at"] - now, 30) if self.items else 30  # the clock may be changed
            for item in ready:
                try:
                    self.due(item["text"])
                except Exception:
                    log.exception("A reminder failed")
            self.changed.wait(max(wait, 0.05))
            self.changed.clear()

    def close(self):
        self.closed = True
        self.changed.set()
