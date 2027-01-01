"""Talking with Argos: decides what each sentence heard is for, and reads the replies aloud.

The sound itself lives in another process (ears.py). Whoever is near the microphone can speak, so a
sentence only counts when it starts with Argos' name, follows its reply or comes with the button held,
and a risky action needs a whole spoken yes after its own question."""
import collections
import ctypes
import difflib
import json
import logging
import os
import queue
import re
import threading
import time
from ctypes import wintypes
from urllib.parse import urlsplit

from . import control, ears, figures, own_voice, shapes, sound, speech
from .calls import Calls
from .instant import EARLY, Instant, NotHere
from .phrases import Phrases, fold
from .shapes import COLORS

log = logging.getLogger("argos")
AWAKE = 8  # seconds it keeps listening without its name after being called or answering
SPOKEN = "phone-voice-"  # how the numbers of the messages said aloud begin
ANSWER = 20  # seconds a question waits for its yes or no
ECHO = 10  # seconds what it has just said can still come back through the microphone
SHAPES = ("sphere", "knot", "galaxy", "helix", "ring", "orbits", "ribbon")  # the families of swarm.rs and core.js
SAME_VOICE = 0.5  # likeness to the user's voice print
SENTENCES, LETTERS = 5, 500  # of each reply read aloud; the rest is on the screen
HOLD = 0.35  # seconds: a shorter press of the shortcut is a tap
TURNS = ("off", "loading", "idle", "waiting", "listening", "thinking", "asking", "speaking")


def windows_language():
    if os.name != "nt":
        return "en"
    name = ctypes.create_unicode_buffer(85)
    ctypes.windll.kernel32.GetUserDefaultLocaleName(name, 85)
    return name.value.split("-")[0].lower() or "en"


def plain(text):
    """A line of a reply as it would be said: no marks, and the site instead of a whole address."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", lambda m: urlsplit(m.group()).hostname or "", text)
    text = re.sub(r"^\s*(?:#{1,6}|[-*+>]|\d+[.)])\s+", "", text)
    text = re.sub(r"[*_`~|]+", "", text)
    return " ".join(text.split())


class Reader:
    """Cuts a reply into sentences while it is still being written, skipping code and tables."""

    def __init__(self):
        self.rest, self.code, self.count, self.letters, self.skipped = "", False, 0, 0, False

    def add(self, text, end=False):
        self.rest += text
        out = []
        while True:
            line, found, after = self.rest.partition("\n")
            if found or end:
                self.rest = after if found else ""
                out += self._line(line)
                if not found:
                    break
                continue
            if self.code or self.rest.lstrip().startswith(("`", "|")):
                break
            # A full stop inside 3.5 or server.py has no space after it
            cut = re.match(r"(.{12,}?[.!?:…])\s+(?=\S)", self.rest)
            if not cut and self.count == 0:  # the first words should sound soon
                cut = re.match(r"(.{50,}?[,;])\s+(?=\S)", self.rest)
            if not cut:
                break
            out += self._line(cut.group(1))
            self.rest = self.rest[cut.end():]
        return out

    def _line(self, line):
        if line.strip().startswith("```"):
            self.code, self.skipped = not self.code, True
            return []
        if self.code or line.strip().startswith("|"):
            self.skipped = True
            return []
        out = []
        for piece in re.split(r"(?<=[.!?…])\s+", plain(line)):
            if not any(c.isalnum() for c in piece):
                if out:  # an emoji after the full stop goes with what it follows
                    out[-1] += f" {piece}"
                continue
            if self.count >= SENTENCES or self.letters >= LETTERS:
                self.skipped = True
                break
            self.count, self.letters = self.count + 1, self.letters + len(piece)
            out.append(piece[:LETTERS])
        return out


class Voice:
    def __init__(self, app):
        self.app, self.home = app, app.config.home
        self.phrases = Phrases(self.home)
        self.download = speech.Download(self.home)
        self.instant = Instant(self.phrases, self._confirm, lambda seconds, text: app.reminders.add(seconds, text),
                               self._save_picture)
        self.instant.show = lambda x, y: app.overlay.target(x, y) if self.settings["overlay"] else None
        self.instant.ask_sends = lambda: app.config.data["app"].get("ask_sends", True)
        self.worker = None
        self.calls = Calls(self)
        self.lock = threading.RLock()
        self.changed = threading.Condition()
        self.version = 0
        self.ready = self.microphone = self.speech = False
        self.held = self.dictating = False
        self.attentive = True  # what the voice process was last told
        self.shown, self.shown_until = {"shape": "", "form": "", "tint": ""}, 0.0  # chosen by the model
        self.figures, self.figure_number = collections.OrderedDict(), 0  # the last ones that move
        self.forms = {}  # of each sentence being said
        self.awake_until = 0.0
        self.invited = False  # by the button or the shortcut: whose voice it is does not matter
        self.open = False  # the sentence being said began while it was listening: it may end much later
        self.partial, self.last, self.said, self.error = "", "", "", ""
        self.user_level = self.argos_level = 0.0
        self.speaking = collections.OrderedDict()  # number: text of what is waiting to sound or sounding
        self.spoken = collections.deque(maxlen=12)  # [when it ended, words, number] lately said, to know its own echo
        self.numbers = 0
        self.cues, self.ending = {}, {}  # by sentence: what to do when it starts, and after the last of an explanation
        self.tour, self.told_run = [], 0  # sentences of the explanation, and the run it belongs to
        self.caught = None  # (run, events) already read from the feed
        self.question = None  # (what to do with a yes, with a no, until when)
        self.permission = None  # the same for the agent's requests: (id, until)
        self.over = False  # the sentence being heard began while Argos was talking
        self.early, self.candidate = 0, 0  # commands already done of the sentence being said
        self.enrolling = None
        self.runs = set()  # runs whose reply is read aloud
        self.muted = set()  # those the user silenced: what is left of the reply is only shown
        self.closed = False
        self.orders = queue.Queue()
        threading.Thread(target=self._work, daemon=True).start()
        self.hotkey_error = ""
        threading.Thread(target=self._tick, daemon=True).start()
        threading.Thread(target=self._follow, daemon=True).start()
        threading.Thread(target=self._companion, daemon=True).start()
        self.keys = threading.Thread(target=self._shortcut, daemon=True)
        self.keys.start()

    # -- state for the interface ----------------------------------------------
    @property
    def settings(self):
        return self.app.config.data["voice"]

    def _touch(self):
        with self.changed:
            self.version += 1
            self.changed.notify_all()

    def turn(self):
        if not self.worker:
            return "off"
        if not self.ready:
            return "loading"
        if self.question or self.permission:
            return "asking"
        if self.speaking:
            return "speaking"
        if self.held or self.dictating or time.monotonic() < self.awake_until \
                or self.open_ear and not self.app.busy.locked() or (self.speech and self.open) \
                or (self.speech and self.phrases.called(self.partial) is not None):
            return "listening"
        if self.app.busy.locked():
            return "thinking"
        return "waiting" if self.microphone and self.settings["wake"] else "idle"

    def live(self):
        """What changes all the time: the interface draws it."""
        turn = self.turn()
        # The noise of the room while nobody talks to it would make every window draw itself all the time
        level = self.argos_level if turn == "speaking" else \
            self.user_level if self.microphone and turn in ("listening", "asking") else 0.0
        return {"turn": turn, "level": round(min(level * 6, 1.0), 3), "microphone": self.microphone,
                "partial": self.partial if turn == "listening" or self.dictating else "", "last": self.last,
                "said": next(iter(self.speaking.values()), ""), "form": self.form(turn), **self.look(turn),
                "dictating": self.dictating, "conversation": self.conversation,
                "error": self.error, "enrolling": self.enrolling, "call": self.calls.live()}

    def show(self, form="", color="", seconds=30, action="", parts=None, speed=1.0):
        """What the model wants the particles to look like for a while."""
        form, color = form.strip(), color.strip().lower()
        color = COLORS.get(color, color)
        if color and not re.fullmatch(r"#[0-9a-f]{6}", color):
            raise ValueError(f"Unknown colour. Use one of these or #rrggbb: {', '.join(COLORS)}")
        shape = form.lower() if form.lower() in SHAPES else ""
        if parts or form.lower() in figures.ANIMALS:
            action = action.strip().lower() or "walk"
            if action not in figures.ACTIONS:
                raise ValueError(f"Unknown action. Use one of these: {', '.join(figures.ACTIONS)}")
            figure = figures.make(form.lower(), action, parts, speed)
            self.figure_number += 1
            form = f"figure:{self.figure_number}"
            self.figures[form] = figure
            while len(self.figures) > 4:
                self.figures.popitem(last=False)
        if form.lower() in ("", "auto") and not color:
            self.shown_until = 0.0
        else:
            if form not in self.figures and not shape and form.lower() not in ("", "auto") and (len(form) > 8 or not len(shapes.points(form))):
                raise ValueError(f"That cannot be drawn. Use an emoji, up to 8 letters, parts or: {', '.join(SHAPES + figures.ANIMALS)}")
            self.shown = {"shape": shape, "form": "" if shape or form.lower() == "auto" else form, "tint": color}
            self.shown_until = time.monotonic() + min(max(seconds, 1), 300)
        self._touch()
        return "Done: it is seen in voice mode"

    def shape(self, text):
        """What a window needs to draw a form: the points of some letters, or a figure that moves."""
        return self.figures.get(text) or shapes.points(text[:8])

    def look(self, turn):
        seen = turn != "asking" and time.monotonic() < self.shown_until
        return {"shape": self.shown["shape"] if seen else "", "tint": self.shown["tint"] if seen else ""}

    def form(self, turn):
        """What the orb of voice mode looks like now: an emoji, some letters or just an orb."""
        if turn != "asking" and time.monotonic() < self.shown_until and self.shown["form"]:
            return self.shown["form"]
        return "?" if turn == "asking" else self.forms.get(next(iter(self.speaking), 0), "") if turn == "speaking" else ""

    def status(self):
        settings = dict(self.settings)
        try:
            microphones, speakers = sound.devices("in"), sound.devices("out")
        except OSError:
            microphones, speakers = [], []
        return {**self.live(), "settings": settings, "installed": speech.installed(), "models": self.download.status(),
                "microphones": microphones, "speakers": speakers, "voices": 10, "line": self.calls.ready() if self.settings["calls"] != "off" else None, "own_voice": own_voice.exists(self.home, self.download.folder),
                "known": self._profile() is not None, "shortcut_error": self.hotkey_error,
                "reminders": self.app.reminders.list(), "language": settings["language"] or windows_language()}

    def watch(self, send):
        """Sends live() every time it changes, at most 30 times a second."""
        before, seen, quiet = None, -1, 0.0
        while not self.closed and not self.app.quit.is_set():
            with self.changed:
                if self.version == seen:
                    self.changed.wait(0.5)
                seen = self.version
            now = self.live()
            if now != before or time.monotonic() - quiet > 2:  # the second case finds a closed window
                send(now)
                before, quiet = now, time.monotonic()
            time.sleep(1 / 30)

    def _companion(self):
        seen = -1
        while not self.closed:
            with self.changed:
                if self.version == seen:
                    self.changed.wait(1)
                seen = self.version
            now = self.live()
            turn = now["turn"] if now["turn"] in ("listening", "speaking", "asking") else \
                "thinking" if now["turn"] == "thinking" and self.runs else ""
            if self.open_ear and turn == "listening" and not self.speech:
                turn = ""  # it always listens: only while somebody talks
            text = now["said"] if turn in ("speaking", "asking") else now["partial"] if turn == "listening" else now["last"]
            self.app.overlay.show(turn if self.settings["overlay"] else "", now["level"], text)
            time.sleep(1 / 30)

    # -- turning on and off ------------------------------------------------------
    def start(self):
        if not speech.installed():
            raise ValueError("The voice package is missing. Run: uv pip install sherpa-onnx")
        if self.download.missing():
            raise ValueError("Download the voice models first")
        with self.lock:
            if self.worker:
                return
            self.error, self.ready, self.attentive = "", False, True
            self.worker = ears.Worker(self.download.folder, self.home, self._event)
            self.worker.start()
            self._configure()
            self.worker.call("load")
        threading.Thread(target=self.instant.apps.list, daemon=True).start()
        self._touch()

    def resume(self):
        """As it was left when Argos was closed."""
        if self.settings["enabled"]:
            try:
                self.start()
            except ValueError as error:
                log.warning("The voice was on and cannot start: %s", error)

    def stop(self):
        self.calls.leave()
        with self.lock:
            worker, self.worker = self.worker, None
        if worker:
            worker.close()
        self.ready = self.microphone = self.speech = self.held = self.dictating = False
        self.question = self.permission = self.enrolling = None
        self.speaking.clear()
        self.partial, self.user_level, self.argos_level = "", 0.0, 0.0
        self._touch()

    def close(self):
        self.closed = True
        self.orders.put((None, ()))
        self.stop()

    def _configure(self):
        settings = {**self.settings, "language": self.settings["language"] or windows_language()}
        self._call("configure", settings, self._profile() if settings["only_me"] else None)

    def _call(self, *order):
        worker = self.worker
        if worker:
            worker.call(*order)

    def save(self, body):
        settings = self.settings
        for key in ("wake", "only_me", "overlay", "captured", "call_aloud", "follow_up"):
            if key in body:
                settings[key] = body[key] is True
        self.app.overlay.capture(settings["captured"])
        for key in ("microphone", "speaker"):
            if key in body:
                settings[key] = str(body[key])[:100]
        if body.get("speak") in ("voice", "always", "never"):
            settings["speak"] = body["speak"]
        if body.get("calls") in ("off", "ask", "auto"):
            settings["calls"] = body["calls"]
        if body.get("call_voice") in ("", "mine"):
            settings["call_voice"] = body["call_voice"]
        for key, most in (("call_device", 100), ("call_name", 80), ("call_notes", 4000)):
            if key in body:
                settings[key] = str(body[key]).strip()[:most]
        if "call_wait" in body:
            settings["call_wait"] = min(max(int(float(body["call_wait"] or 0)), 0), 30)
        if "voice" in body:
            settings["voice"] = min(max(int(body["voice"]), 0), 9)
        for key, low, high in (("speed", 0.6, 1.8), ("volume", 0.1, 1.5)):
            if key in body:
                settings[key] = min(max(float(body[key]), low), high)
        if "language" in body:
            settings["language"] = re.sub(r"[^a-z]", "", str(body["language"]).lower())[:3]
        if "shortcut" in body:
            combo = control.normal_combo(body["shortcut"])
            if combo:
                _hotkey(combo)
            settings["shortcut"] = combo
        if settings["only_me"] and self._profile() is None:
            settings["only_me"] = False
            self.app.config.save()
            raise ValueError("Teach it your voice first")
        if "enabled" in body:
            if body["enabled"] is True:
                self.start()
            else:
                self.stop()
            settings["enabled"] = body["enabled"] is True
        self.app.config.save()
        if self.worker and self.ready:
            self._configure()
            self._microphone()
        self._touch()

    def _profile(self):
        try:
            mark = json.loads((self.home / "voice-print.json").read_text(encoding="utf-8"))
            return mark if isinstance(mark, list) and mark else None
        except (OSError, ValueError):
            return None

    def enroll(self, on):
        """The next sentences make the voice print."""
        self._need()
        self.enrolling = [0, ears.VOICE_SAMPLES] if on else None
        self._call("enroll", on)
        self._microphone()
        self._touch()

    def forget(self):
        (self.home / "voice-print.json").unlink(missing_ok=True)
        self.settings["only_me"] = False
        self.app.config.save()
        self._configure()

    def _microphone(self):
        """Open only while it is needed: without the name, the button opens it and the sentence closes it."""
        wanted = bool(self.settings["wake"] or self.conversation or self.held or self.dictating
                      or self.enrolling or self.question or self.permission or self.speech or time.monotonic() < self.awake_until)
        if self.calls.talking and not self.held:
            wanted = False  # what the user says to the other person is not for Argos
        if wanted != self.microphone and self.ready:
            self.microphone = wanted  # corrected by the process if it cannot
            self._call("listen", wanted)

    # -- the button and the shortcut -----------------------------------------------
    def talk(self, on):
        """Held down: everything until it is released is for Argos."""
        self._need()
        if on:
            self.hush()
            self.held = True
            self._microphone()
            self._call("hold", True)
        elif self.held:
            self._call("hold", False)
        self._touch()

    def listen(self):
        """One tap: the next sentence is for Argos, without its name and whoever says it. Another tap before
        speaking takes it back."""
        self._need()
        if self.invited and not self.speech and time.monotonic() < self.awake_until:
            self.invited, self.awake_until = False, 0.0
            return self._touch()
        self.hush()
        self._invite()

    def _invite(self):
        self.invited = self.open = True
        self._wake()

    @property
    def conversation(self):
        """Voice mode: it listens until it is turned off, also after starting it again."""
        return bool(self.worker and self.settings["conversation"])

    @property
    def open_ear(self):
        """Everything said is for Argos: in voice mode, unless the user wants to call it by its name."""
        return self.conversation and not self.settings["wake"]

    def converse(self, on):
        """Voice mode: no button, and no name unless the user wants it; talking over Argos interrupts it."""
        if on and not self.worker:
            self.save({"enabled": True})
        if not on and self.conversation:
            self.hush()
        self.settings["conversation"], self.awake_until = on, 0.0
        self.app.config.save()
        self._microphone()
        self._touch()

    def dictate(self, on):
        """What is said is typed in the window in front until it is turned off."""
        self._need()
        self.dictating = on
        self._microphone()
        self._touch()

    def _need(self):
        if not self.worker:
            raise ValueError("Voice is off: turn it on in Settings")
        if not self.ready:
            raise ValueError("The voice models are still loading")

    def _wake(self, seconds=AWAKE):
        self.awake_until = time.monotonic() + seconds
        self._microphone()
        self._touch()

    def _shortcut(self):
        """A global shortcut: tap it to be heard once, hold it to talk until it is released."""
        if os.name != "nt":
            return
        user32, message, current = ctypes.WinDLL("user32"), wintypes.MSG(), None
        while not self.closed:
            wanted = self.settings["shortcut"] if self.worker else ""
            if wanted != current:
                if current:
                    user32.UnregisterHotKey(None, 1)
                current, self.hotkey_error = wanted, ""
                if wanted:
                    try:
                        modifiers, key = _hotkey(wanted)
                    except ValueError as error:
                        self.hotkey_error = str(error)
                    else:
                        if not user32.RegisterHotKey(None, 1, modifiers | 0x4000, key):
                            self.hotkey_error = f"Another program already uses {wanted}"
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                if message.message == 0x0312 and current:
                    self._pressed(user32, _hotkey(current)[1])
            time.sleep(0.03)

    def _pressed(self, user32, key):
        try:
            self.talk(True)
            began = time.monotonic()
            while user32.GetAsyncKeyState(key) & 0x8000 and not self.closed:
                time.sleep(0.01)
            if time.monotonic() - began < HOLD:
                self._invite()
            self.talk(False)
        except ValueError as error:
            self.error = str(error)
            self._touch()

    # -- what the voice process tells ------------------------------------------------
    def _event(self, kind, *values):
        if kind.startswith("call_"):
            self.calls.event(kind[5:], *values)
            return self._touch()
        handler = getattr(self, "_on_" + kind, None)
        if handler:
            handler(*values)
            self._attend()
            self._touch()

    def _attend(self):
        """Tells the process whether everything said matters now or only what begins with the name."""
        wanted = bool(self.held or self.dictating or self.open_ear or self.speaking or self.question or self.permission
                      or self.enrolling or time.monotonic() < self.awake_until)
        if self.ready and wanted != self.attentive:
            self.attentive = wanted
            self._call("attend", wanted)

    def _on_ready(self, seconds):
        self.ready = True
        log.info("Voice ready in %.1f s", seconds)
        self._microphone()

    def _on_microphone(self, on):
        self.microphone = on

    def _on_level(self, who, level):
        if who == "argos":
            self.argos_level = level
        else:
            self.user_level = level

    def _on_error(self, text):
        log.warning("Voice: %s", text)
        self.error = text

    def _on_gone(self):
        if self.worker:
            self.stop()
            self.error = "The voice process stopped unexpectedly (see voice.log)"

    def _on_speech(self, on):
        self.speech = on
        if on:
            self.open = self.open_ear or time.monotonic() < self.awake_until
            self.over = bool(self.speaking)
            self.partial, self.error = "", ""
            self.early = self.candidate = 0

    def _on_enrolling(self, done, total):
        self.enrolling = [done, total]

    def _on_enrolled(self, mark):
        (self.home / "voice-print.json").write_text(json.dumps(mark), encoding="utf-8")
        self.enrolling = None
        self.settings["only_me"] = True
        self.app.config.save()
        self._configure()
        self.say(self.phrases.reply("done"))

    def _on_saying(self, number, text):
        self.spoken.append([time.monotonic(), set(re.findall(r"\w+", fold(text))), number])

    def _on_sounding(self, number):
        cue = self.cues.pop(number, None)
        if cue:
            self._do(cue)

    @staticmethod
    def _do(work, *args):
        try:
            work(*args)
        except (OSError, ValueError) as error:
            log.warning("The screen could not be drawn on: %s", error)

    def _on_said(self, number):
        self._on_sounding(number)  # it could not be spoken: what goes with it is still shown
        self.speaking.pop(number, None)
        ended = self.ending.pop(number, None)
        if ended:
            self._do(ended, True)
        for sentence in self.spoken:
            if sentence[2] == number:
                sentence[0] = time.monotonic()
        if not self.speaking:
            self.argos_level = 0.0
            if self.question or self.permission:
                self._extend_question()
            elif self.runs and not self.app.busy.locked():
                self.runs.clear()
                self.muted.clear()
                if self.settings["follow_up"]:
                    self._wake()  # the user may answer without saying its name again

    def _echo(self):
        """Words that may be coming back now: of what is sounding, what comes next and what has just ended. With
        those of the whole reply, anything the user says would look like something it has said."""
        now, sounding = time.monotonic(), list(self.speaking)
        return set().union(*(words for when, words, number in self.spoken
                             if (number in sounding[:2] if number in sounding else now - when < ECHO)))

    def _own(self, text):
        """Whether this is Argos' own voice coming back through the microphone."""
        words = re.findall(r"\w+", fold(text))
        echo = self._echo()
        return bool(words and echo) and sum(w in echo for w in words) / len(words) >= 0.6

    def _interrupts(self, text):
        """A stop said over its own voice arrives in a sentence that is mostly echo: at its end, or in the
        middle when the recognizer mixes both voices."""
        echo, words = self._echo(), fold(text).split()
        known = [set(re.findall(r"\w+", word)) <= echo for word in words]
        for count in range(1, 5):
            for start in range(len(words) - count, -1, -1):
                end = start + count
                rest = known[:start] + known[end:]
                if all(known[start:end]) or end < len(words) and sum(rest) < len(rest) * 0.6:
                    continue
                found = self.phrases.match(" ".join(words[start:end]))
                if found and found[0] in ("stop", "quiet"):
                    return found[0]
        wake = {fold(w) for w in self.phrases.wake}
        return "wake" if wake & set(re.findall(r"\w+", " ".join(words))) - echo else None

    def _over(self, text):
        """The user talking over a reply, in a conversation: words that are not what Argos is saying. Its own
        ones may come back misheard, so those that look alike do not count."""
        if self.question or self.permission or not (self.speaking and (self.conversation or self.runs)):
            return False
        words, echo = re.findall(r"\w+", fold(text)), self._echo()
        new = [w for w in words if w not in echo and not difflib.get_close_matches(w, echo, 1, 0.7)]
        return len(new) >= 2 and len("".join(new)) >= 8 and len(new) >= len(words) * 0.6

    def _on_partial(self, text):
        self.partial = text
        if self.speaking and not self._interrupts(text) and self._over(text):
            self.hush()
            self.open = True
            return
        if self.speaking:
            found = self._interrupts(text)
            if found:
                self.hush()
                if found == "wake":
                    self._wake()
                elif found == "stop":
                    self._stop_work()
            return
        if not self._addressed(text) or self.dictating or self.question or self.permission:
            return
        rest = self.phrases.called(text)
        done, _ = self.phrases.leading(text if rest is None else rest)
        # Seen twice the same: the recognizer may still change the last words
        ready = [c for c in done[:self.candidate] if c[0] in EARLY]
        self.candidate = len(done)
        if len(ready) < self.candidate and any(c[0] not in EARLY for c in done[:len(ready) + 1]):
            return
        while self.early < len(ready):
            command = ready[self.early]
            self.early += 1
            self._background(self._run, [command], text)

    def _addressed(self, text):
        return self.held or self.open_ear or time.monotonic() < self.awake_until or self.phrases.called(text) is not None

    def _background(self, function, *args):
        """Orders take time (apps, the screen): the events keep flowing meanwhile. One at a time and in the
        order they were said, or what is typed could get ahead of the app it is for."""
        self.orders.put((function, args))

    def _work(self):
        while True:
            function, args = self.orders.get()
            if self.closed:
                return
            try:
                function(*args)
            except Exception as error:
                log.exception("A spoken order failed")
                self.error = str(error) or type(error).__name__
                self.say(self.phrases.reply("failed"))
            self._touch()

    def _on_heard(self, text, seconds, same, held):
        held, self.held = held or self.held, False
        self.partial = ""
        early, self.early, self.candidate = self.early, 0, 0
        if not any(c.isalnum() for c in text):
            if held:  # a slow click, or held in silence: it goes on listening as after a tap
                self._invite()
            return
        now = time.monotonic()
        if not self._interrupts(text) and self._over(text):
            self.hush()
            self.open = True
        opened, self.open = self.open or self.open_ear or now < self.awake_until + 1.5, False
        invited, self.invited = held or self.invited and opened, False
        if self.settings["only_me"] and same is not None and same < SAME_VOICE and not invited:
            found = self._interrupts(text) if self.speaking or self.app.busy.locked() else None
            if found in ("stop", "quiet"):  # mixed with the voice of Argos nobody sounds like themselves
                return self._interrupt(found)
            log.info("Another voice was ignored (%.2f)", same)
            if opened or self.phrases.called(text) is not None:
                self.error = "That did not sound like your voice. Use the button, or teach it your voice again in Settings"
            return
        if not held:  # its own words, when some get through, come before the user's
            pieces = re.split(r"(?<=[.!?…])\s+", text)
            while len(pieces) > 1 and self._own(pieces[0]):
                pieces.pop(0)
            text = " ".join(pieces)
        answer = self.phrases.match(text)
        if (self.question or self.permission) and answer and answer[0] in ("yes", "no"):
            # It ends by asking "yes or no": its own yes must never count, nor the user's be taken for it
            return None if self.over and not held else self._answer(answer[0] == "yes")
        if not held and self._own(text):
            found = self._interrupts(text)
            if found == "stop":
                self._stop_work()
            return
        rest = self.phrases.called(text)
        said = text if rest is None else rest
        command = self.phrases.match(said)
        if (self.speaking or self.app.busy.locked()) and not command and self.phrases.begins(said) == "stop":
            command = ("stop", {})
        if command and command[0] in ("stop", "quiet", "sleep") and (
                self._addressed(text) or held or self.speaking or self.app.busy.locked() or self.question
                or self.permission or self.dictating):
            return self._interrupt(command[0])
        if (self.question or self.permission) and command and command[0] in ("yes", "no"):
            return self._answer(command[0] == "yes")
        if self.dictating:
            return self._background(control.keyboard, "type", text + " ")
        if not (held or rest is not None or opened):
            return
        if self.open_ear and rest is None and not invited and not command and len(said.strip(" .,!?…")) < 4:
            return  # a cough or a noise taken for a word
        if self.speaking:  # accepted: it stops talking, whatever it was saying
            self.hush()
        self.last = said or text
        if not any(c.isalnum() for c in said):
            return self._wake()  # only its name: it waits for the order
        self.awake_until = 0.0
        commands = self.phrases.chain(said)
        self._background(self._run, commands[early:], said) if commands else self._ask_model(said, early)

    # -- orders ----------------------------------------------------------------------
    def _run(self, commands, sentence):
        answers = []
        for number, (command, values) in enumerate(commands):
            if command in ("yes", "no"):
                continue
            if command == "repeat":
                answers.append(self.said or self.phrases.reply("nothing"))
            elif command == "new_chat":
                self.app.action("/api/chat/new", {})
                answers.append(self.phrases.reply("done"))
            else:
                try:
                    answers.append(self.instant.run(command, values))
                except NotHere:
                    if number == 0:
                        return self._ask_model(sentence)
                    answers.append(self.phrases.reply("failed"))
                if number + 1 < len(commands):
                    time.sleep(1.2 if command == "open" else 0.15)  # its window has to come to the front
        answer = " ".join(a for a in answers if a)
        if answer:
            self.say(answer)

    def _ask_model(self, text, early=0):
        done = self.phrases.leading(text)[0][:early] if early else []
        if done:
            names = ", ".join(" ".join([c.replace("_", " "), *map(str, v.values())]) for c, v in done)
            text += f"\n[Already done by the voice commands: {names}]"
        self.app.enqueue(text, voice=True)

    def interrupt(self):
        """The button: silence, and an end to what it was doing."""
        self._interrupt("stop" if self.app.busy.locked() else "quiet")

    def _interrupt(self, command):
        self.hush()
        if command == "quiet":
            return
        if command == "sleep" and self.conversation:
            return self.converse(False)
        if command == "sleep":
            self.dictating, self.awake_until = False, 0.0
            self.settings["wake"] = False
            self.app.config.save()
            self._microphone()
            return
        if self.dictating:
            self.dictating = False
            return
        self._stop_work()

    def _stop_work(self):
        while not self.orders.empty():  # what was asked and has not begun
            try:
                self.orders.get_nowait()
            except queue.Empty:
                break
        question, self.question, self.permission = self.question, None, None
        self.awake_until = 0.0
        if self.app.busy.locked():
            self.app.stop()
            self.say(self.phrases.reply("stopped"))
        elif question:
            self.say(self.phrases.reply("cancelled"))

    def _confirm(self, text, action):
        """Ask before an action of the voice itself; the next yes does it."""
        self.question = [action, time.monotonic() + ANSWER]
        self._microphone()
        return text

    def _extend_question(self):
        """The time to answer counts from the end of the question."""
        if self.question:
            self.question[1] = time.monotonic() + ANSWER
        if self.permission:
            self.permission[1] = time.monotonic() + ANSWER

    def _answer(self, yes):
        permission, question = self.permission, self.question
        self.permission = self.question = None
        self.hush()
        if permission:
            self.app.action("/api/permission", {"id": permission[0], "decision": "allow" if yes else "deny"})
        elif yes:
            def act():
                text = question[0]()
                if text:
                    self.say(text)

            self._background(act)
        else:
            self.say(self.phrases.reply("cancelled"))

    def _save_picture(self, image):
        from .config import pictures

        folder = pictures() / "Screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        image.save(folder / f"Argos {time.strftime('%Y-%m-%d %H%M%S')}.png")

    # -- speaking ----------------------------------------------------------------------
    def say(self, text, form=""):
        if not text or not self.worker:
            return
        self.said = text
        for sentence in re.split(r"(?<=[.!?…])\s+", text):
            self._say(sentence, form)

    def _say(self, sentence, form="", cue=None):
        form, sentence = form or shapes.of(sentence), shapes.without_emoji(sentence)
        with self.lock:
            self.numbers += 1
            number = self.numbers
            self.speaking[number] = sentence
            if cue:
                self.cues[number] = cue
            self.forms = {**{n: f for n, f in self.forms.items() if n in self.speaking}, number: form}
        self._call("say", number, sentence)
        self._touch()
        return number

    def tell(self, steps, ended):
        """An explanation of the model: [(words, what to do when they start to sound)]. ended(whole) is called at
        its end. False, and nothing happens, if this reply is not read aloud."""
        aloud = self.settings["speak"] == "always" or self.runs - self.muted
        if not self.worker or not self.ready or self.settings["speak"] == "never" or not aloud:
            return False
        run, _, at, _ = self.app.feed.read(-1, 0)
        end = time.monotonic() + 1
        while self.caught != (run, at) and time.monotonic() < end:  # what the model wrote before goes first
            time.sleep(0.01)
            run, _, at, _ = self.app.feed.read(-1, 0)
        numbers = []
        for say, cue in steps:
            for sentence in re.split(r"(?<=[.!?…])\s+", say) if say else ["\u2026"]:
                numbers.append(self._say(sentence, cue=cue))
                cue = None
        self.tour, self.told_run = numbers, run
        self.said = " ".join(say for say, _ in steps)
        self.ending[numbers[-1]] = ended
        return True

    def telling(self):
        return bool(self.ending)

    def told(self):
        """The user has already done it: no need to finish explaining it."""
        self.ending.clear()
        for number in self.tour:
            self.cues.pop(number, None)
        self._overtaken(self.tour)

    def _overtaken(self, numbers, left=0):
        """The actions these sentences tell about are done, all but `left`: those that wait their turn are not
        said and the one sounding goes faster. The actions never wait for the voice."""
        with self.lock:
            waiting = [n for n in self.speaking if n in numbers]
            if not waiting:
                return
            first = next(iter(self.speaking))
            late = [n for n in waiting if n != first]
            late = late[:max(len(late) - left, 0)]
            for number in late:
                self.speaking.pop(number, None)
            for sentence in [s for s in self.spoken if s[2] in late]:
                self.spoken.remove(sentence)
        if late:
            self._call("skip", late)
        if first in numbers and not left:
            self._call("hurry", first)
        self._touch()

    def hush(self):
        sounding = list(self.speaking)
        for sentence in list(self.spoken):
            if sentence[2] in sounding[1:]:
                self.spoken.remove(sentence)  # it never sounded
            elif sentence[2] in sounding:
                sentence[0] = time.monotonic()
        self.speaking.clear()
        self.cues.clear()
        while self.ending:
            self._do(self.ending.popitem()[1], False)
        self.muted |= self.runs
        self._call("hush")
        self._touch()

    def announce(self, text):
        """A reminder: said even if nobody has spoken."""
        self.say(self.phrases.reply("reminder", text=text) if text else self.phrases.reply("timer_done"), "\u23F0")

    def test(self):
        self._need()
        self.hush()
        self.say(self.phrases.reply("help"))

    def _follow(self):
        """Reads aloud the replies that were asked for aloud, whichever window is watching."""
        feed, run, at, reader, read, talked = self.app.feed, 0, 0, Reader(), "", False
        mine, telling, left, names = [], [], 0, {}  # sentences of this message, of the one whose tools run, tools to go
        while not self.closed:
            current, events, at, done = feed.read(run, at, 0.5)
            if current != run:
                run, reader, read, talked = current, Reader(), "", False
                mine, telling, left, names = [], [], 0, {}
            for event in events:
                if not self.worker:
                    continue
                kind = event.get("type")
                if kind == "user" and (event.get("voice") and self.settings["speak"] != "never"
                                       or self.settings["speak"] == "always"):
                    self.runs.add(run)
                    self.muted.discard(run)
                if kind == "steered" and event["id"].startswith(SPOKEN) and self.settings["speak"] != "never":
                    self.runs.add(run)  # the user spoke over the task: what comes now is the answer
                    self.muted.discard(run)
                    reader, read, talked = Reader(), "", False
                if kind == "permission":
                    self._permission(event)
                elif kind == "permission_done" and self.permission and self.permission[0] == event["id"]:
                    self.permission = None
                    self._touch()
                if kind == "tool":
                    names[event["id"]] = event["name"]
                    if event["name"] == "point":
                        telling = []  # it leads to the explanation, which waits for it
                if kind == "tool_result" and names.get(event["id"]) != "point":  # that one explains, it does not act
                    left = max(left - 1, 0)
                    self._overtaken(telling, left)
                if run not in self.runs:
                    continue
                # It begins to write the order for a tool: what it has said before is whole. Waiting for the end of
                # the order, the action and its words would start at the same time, and the voice takes longer
                if kind in ("text", "message_end", "error") or kind == "call" and reader.rest:
                    sentences = reader.add(event["text"]) if kind == "text" else reader.add("", end=True)
                    if kind == "error":
                        sentences = ["\u26A0 " + self.phrases.reply("failed")]
                    for sentence in sentences:
                        read, talked = f"{read} {shapes.without_emoji(sentence)}".strip(), True
                        self.said = read
                        if run not in self.muted:
                            if not mine:
                                self._overtaken(telling)
                            mine.append(self._say(sentence))
                    if kind == "message_end":
                        if event.get("calls"):
                            telling, left = mine, event["calls"]
                        mine = []
                        skipped, reader = reader.skipped, Reader()
                        if skipped and run not in self.muted:
                            self._say(self.phrases.reply("finished"))
                        read = ""
            self.caught = (run, at)
            if done and not events and run in self.runs:
                if not talked and self.told_run != run and run not in self.muted:
                    self._say(self.phrases.reply("done"), "\u2714")
                    talked = True
                time.sleep(0.2)
            elif done and not events:
                time.sleep(0.1)

    def _permission(self, event):
        """Ask for it aloud only if the request was spoken: the windows show it anyway."""
        if not self.runs and not self.conversation and self.settings["speak"] != "always":
            return
        if event["tool"] == "ask_user":  # a choice, not a yes or no: read it, and it is answered in the window
            self._say(". ".join([event["preview"], *event.get("options", [])]))
            return
        self.permission = [event["id"], time.monotonic() + ANSWER]
        key = "tool_" + event["tool"]
        what = self.phrases.reply(key)
        if what == key:
            what = self.phrases.reply("tool_other")
        self._say(self.phrases.reply("confirm_tool", what=what))
        self._microphone()

    # -- clock ----------------------------------------------------------------------
    def _tick(self):
        before = ""
        while not self.closed:
            time.sleep(0.25)
            if not self.worker:
                continue
            now = time.monotonic()
            if not self.speaking:
                if self.question and now > self.question[1]:
                    self.question = None  # silence is not a yes
                if self.permission and now > self.permission[1]:
                    self.permission = None  # it stays on the screen
            self._microphone()
            turn = self.turn()
            if turn != before:
                before = turn
                self._touch()


def _hotkey(combo):
    """(modifiers, key) as Windows wants them."""
    names = combo.split("+")
    modifiers = sum({"alt": 1, "ctrl": 2, "shift": 4, "win": 8}.get(n, 0) for n in names)
    keys = [n for n in names if n not in ("alt", "ctrl", "shift", "win")]
    if len(keys) != 1 or not modifiers:
        raise ValueError("The shortcut needs ctrl, alt, shift or win and one more key")
    return modifiers, control.parse_keys(keys[0])[0]
