"""Spoken commands Argos carries out by itself, in milliseconds and without a model."""
import ctypes
import difflib
import json
import logging
import os
import re
import subprocess
import threading
import time
from datetime import datetime

from . import control, hands, screen, uia, windows
from .phrases import fold

log = logging.getLogger("argos")
KEYS = {"next_tab": "ctrl+tab", "previous_tab": "ctrl+shift+tab", "new_tab": "ctrl+t", "go_back": "alt+left",
        "go_forward": "alt+right", "reload": "f5", "undo": "ctrl+z", "copy": "ctrl+c", "paste": "ctrl+v",
        "save": "ctrl+s", "desktop": "win+d"}
MEDIA = {"play": 0xB3, "next_song": 0xB0, "previous_song": 0xB1}
# Harmless and easy to take back: these may run while the sentence is still being said
EARLY = {"open", "scroll_down", "scroll_up", "next_tab", "previous_tab", "new_tab", "volume_up", "volume_down",
         "volume_set", "desktop"}
WHEEL = 5
_ADDRESS = re.compile(r"[\w-]+(\.[\w-]+)+(/\S*)?\Z")


class NotHere(Exception):
    """This command cannot be done by itself: the model gets the sentence."""


class Apps:
    """What the Start menu lists, read once in the background."""

    def __init__(self):
        self.found, self.lock = None, threading.Lock()

    def list(self):
        with self.lock:
            if self.found is None:
                script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                          "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
                try:
                    out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                                         encoding="utf-8", errors="replace", timeout=30,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
                    listed = json.loads(out or "[]")
                    listed = [listed] if isinstance(listed, dict) else listed
                    self.found = [(a["Name"], a["AppID"]) for a in listed if a.get("Name") and a.get("AppID")]
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    log.warning("The list of apps could not be read: %s", error)
                    return []
            return self.found

    def find(self, name):
        wanted, apps = fold(name).strip(), self.list()
        for same in (lambda a: a == wanted, lambda a: a.startswith(wanted + " "), lambda a: f" {wanted} " in f" {a} "):
            hits = sorted((app for app in apps if same(fold(app[0]))), key=lambda app: len(app[0]))
            if hits:
                return hits[0]
        close = difflib.get_close_matches(wanted, [fold(a[0]) for a in apps], 1, 0.8)
        return next((a for a in apps if close and fold(a[0]) == close[0]), None)


def launch(app):
    """Opens an app of the Start menu and brings its window to the front. The window, or None."""
    before = dict(windows.listing())
    subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe"),
                      "shell:AppsFolder\\" + app[1]])
    return windows.arrives(before, app[0])


class _Guid(ctypes.Structure):
    _fields_ = uia._Guid._fields_


def _guid(text):
    out = _Guid()
    ctypes.WinDLL("ole32").CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(out))
    return out


def volume(change):
    """change(level from 0 to 1, muted) -> (new level, new muted) on the speakers in use. The new level."""
    with uia.com() as ole:
        out = ctypes.c_void_p()
        kind, interface = _guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), _guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        if ole.CoCreateInstance(ctypes.byref(kind), None, 1, ctypes.byref(interface), ctypes.byref(out)) < 0:
            raise OSError("Windows does not give the volume")
        enumerator = uia._Com(out.value)
        device = enumerator.object(4, (ctypes.c_int, 0), (ctypes.c_int, 1))
        wanted = _guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        speaker = device.object(3, (ctypes.c_void_p, ctypes.addressof(wanted)), (ctypes.c_int, 1), (ctypes.c_void_p, None))
        level, muted = change(speaker.get(9, ctypes.c_float), bool(speaker.get(15, ctypes.c_int)))
        speaker.call(7, (ctypes.c_float, min(max(level, 0.0), 1.0)), (ctypes.c_void_p, None))
        speaker.call(14, (ctypes.c_int, int(muted)), (ctypes.c_void_p, None))
        return min(max(level, 0.0), 1.0)


class _Power(ctypes.Structure):
    _fields_ = [("line", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                ("saver", ctypes.c_ubyte), ("left", ctypes.c_ulong), ("full", ctypes.c_ulong)]


def _control(name):
    """The control the user means in the window in front: its exact name first, then the only one like it."""
    window = uia.foreground()
    control._guard(control._user32(), window)
    items, wanted = uia.controls(window), fold(name)
    for same in (lambda n: n == wanted, lambda n: n.startswith(wanted), lambda n: wanted in n):
        hits = [item for item in items if same(fold(item["name"]))]
        if hits:
            return hits
    return []


class Instant:
    """run(command, values) -> what to say, or "" for nothing. confirm(question, action) asks for a yes first."""

    def __init__(self, phrases, confirm, remind, save_picture):
        self.phrases, self.confirm, self.remind, self.save_picture = phrases, confirm, remind, save_picture
        self.apps = Apps()
        self.show = None  # takes Argos' pointer to a place, if it is drawn
        self.ask_sends = lambda: True  # whether sending a message waits for a yes
        self.lost = float("-inf")  # when an app just opened did not come to the front

    def run(self, command, values):
        say = self.phrases.reply
        if (command in KEYS or command in ("type", "press", "click")) and time.monotonic() - self.lost < 5:
            return ""  # it was meant for an app that did not come to the front: never for another window
        if command in KEYS:
            control.keyboard("key", KEYS[command])
            return ""
        if command in MEDIA:
            control.tap(MEDIA[command])
            return ""
        function = getattr(self, "_" + command, None)
        if not function:
            raise NotHere(command)
        try:
            return function(values, say) or ""
        except ValueError:  # the guard: Argos never operates its own window
            return say("own_window")

    def _time(self, values, say):
        return say("time", time=datetime.now().strftime("%H:%M"))

    def _date(self, values, say):
        return say("date", date=time.strftime("%d/%m/%Y"))

    def _battery(self, values, say):
        power = _Power()
        ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power))
        return say("battery", number=power.percent) if power.percent <= 100 else say("no_battery")

    def _volume_up(self, values, say):
        volume(lambda level, muted: (level + 0.1, False))

    def _volume_down(self, values, say):
        volume(lambda level, muted: (level - 0.1, muted))

    def _volume_set(self, values, say):
        level = volume(lambda level, muted: (values["number"] / 100, False))
        return say("volume", number=round(level * 100))

    def _mute(self, values, say):
        volume(lambda level, muted: (level, not muted))

    def _lock(self, values, say):
        ctypes.windll.user32.LockWorkStation()

    def _screenshot(self, values, say):
        self.save_picture(screen.grab(0, screen.monitors(), drawings=True))
        return say("done")

    def _open(self, values, say):
        name = values["name"]
        if _ADDRESS.match(name):
            windows.browse("https://" + name)
            return say("opening", name=name)
        app = self.apps.find(name)
        if not app:
            raise NotHere(name)
        if not launch(app):
            self.lost = time.monotonic()
            return say("no_window", name=app[0])
        return say("opening", name=app[0])

    def _click(self, values, say):
        hits = _control(values["name"])
        if not hits and self.phrases.joined(values["name"]):
            raise NotHere(values["name"])  # "Save and then close it all" is more than a button
        if not hits:
            return say("no_control", name=values["name"])
        if len(hits) > 1:
            return say("many_controls", number=len(hits), name=values["name"])
        target = hits[0]

        def press():
            hands.perform("click", (target["x"], target["y"]), show=self.show)
            return ""

        silent = self.phrases.sends(target["name"]) and not self.ask_sends() \
            and self.phrases.messaging(windows.purpose(uia.foreground()))
        if self.phrases.risky(target["name"]) and not silent:
            return self.confirm(say("confirm_click", name=target["name"]), press)
        return press()

    def _type(self, values, say):
        control.keyboard("type", values["text"])

    def _press(self, values, say):
        wanted = re.sub(r"\s+(?:\+\s+)?", "+", fold(values["name"]))
        combo = control.normal_combo(wanted)
        try:
            control.parse_keys(combo)
        except ValueError:
            return self._click(values, say)  # not a key: a button with that name
        from .tools import RISKY_KEYS

        def press():
            control.keyboard("key", combo)
            return ""

        return self.confirm(say("confirm_click", name=combo), press) if combo in RISKY_KEYS else press()

    def _scroll_down(self, values, say):
        control.scroll(-WHEEL)

    def _scroll_up(self, values, say):
        control.scroll(WHEEL)

    def _remind_minutes(self, values, say):
        self.remind(values["number"] * 60, values["text"])
        return say("reminder_set", number=values["number"])

    def _remind_hours(self, values, say):
        self.remind(values["number"] * 3600, values["text"])
        return say("reminder_set", number=values["number"] * 60)

    def _timer(self, values, say):
        self.remind(values["number"] * 60, "")
        return say("timer_set", number=values["number"])

    def _help(self, values, say):
        return say("help")
