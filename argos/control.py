"""Mouse and keyboard, in screenshot coordinates."""
import ctypes
import math
import os
import threading
import time
from contextlib import contextmanager, nullcontext
from ctypes import wintypes

from . import screen

ACTIONS = ("click", "double_click", "right_click", "move", "type", "key", "scroll")
KEYS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
        "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "space": 0x20, "up": 0x26, "down": 0x28,
        "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
        **{f"f{n}": 0x6F + n for n in range(1, 13)}}
EXTENDED = {0x2E, 0x2D, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x5B}
VK_ESCAPE = 0x1B
MOVED_PX = 40  # the user moving the mouse this far stops an action
GLIDE = 0.65  # seconds the pointer takes to the farthest place
ESC_WINDOW = 1.0  # two Esc presses this close together stop it


class _Mouse(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("data", ctypes.c_long),
                ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.c_void_p)]


class _Keyboard(ctypes.Structure):
    _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort), ("flags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("extra", ctypes.c_void_p)]


class _Union(ctypes.Union):
    _fields_ = [("mouse", _Mouse), ("keyboard", _Keyboard)]


class _Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("value", _Union)]


def real_point(found, monitor, x, y):
    """A screenshot is scaled down: translate its pixels back to the desktop."""
    if not 1 <= monitor <= len(found):
        raise ValueError(f"There is no monitor {monitor}")
    left, top, right, bottom = found[monitor - 1]
    scale = max(max(right - left, bottom - top) / screen.MAX_SIDE, 1)
    point = (left + round(x * scale), top + round(y * scale))
    if not (left <= point[0] < right and top <= point[1] < bottom):
        raise ValueError(f"That point is outside the screenshot of monitor {monitor}, which is {round((right - left) / scale)}x"
                         f"{round((bottom - top) / scale)}. One of all the monitors does not serve for clicks")
    return point


def parse_keys(text):
    codes = []
    for name in str(text).lower().replace(" ", "").split("+"):
        if name in KEYS:
            codes.append(KEYS[name])
        elif len(name) == 1 and name.isalnum():
            codes.append(ord(name.upper()))
        else:
            raise ValueError(f"Unknown key: {name}")
    return codes


_ALIASES = {"control": "ctrl", "del": "delete", "return": "enter"}
_MODIFIERS = ("ctrl", "shift", "alt", "win")


def normal_combo(text):
    """One spelling per combo, so the risky-key check sees 'control+W' and 'w+ctrl' as 'ctrl+w'."""
    names = [_ALIASES.get(k.strip().lower(), k.strip().lower()) for k in str(text or "").split("+") if k.strip()]
    mods = sorted((k for k in names if k in _MODIFIERS), key=_MODIFIERS.index)
    return "+".join(mods + [k for k in names if k not in _MODIFIERS])


def is_own_window(title):
    """Argos never operates itself: it could approve its own permission requests."""
    return title == "Argos" or title.startswith(("Argos - ", "Argos — "))


def _user32():
    if os.name != "nt":
        raise OSError("Mouse and keyboard control is only supported on Windows")
    user32 = ctypes.WinDLL("user32")
    user32.WindowFromPoint.restype, user32.WindowFromPoint.argtypes = wintypes.HWND, [wintypes.POINT]
    user32.GetAncestor.restype, user32.GetAncestor.argtypes = wintypes.HWND, [wintypes.HWND, ctypes.c_uint]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    return user32


@contextmanager
def _real_pixels(user32):
    previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        yield
    finally:
        user32.SetThreadDpiAwarenessContext(previous)


def _title(user32, window):
    text = ctypes.create_unicode_buffer(300)
    user32.GetWindowTextW(window, text, 300)
    return text.value


def _guard(user32, window):
    if is_own_window(_title(user32, window)):
        raise ValueError("The Argos window is in the way. Ask the user to move or minimize it")


def _cursor(user32):
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def _send(user32, items):
    array = (_Input * len(items))(*items)
    if user32.SendInput(len(items), array, ctypes.sizeof(_Input)) != len(items):
        raise OSError("Windows rejected the input (is the target running as administrator?)")


def _mouse(flags, data=0):
    return _Input(0, _Union(mouse=_Mouse(0, 0, data, flags, 0, None)))


def _key(vk, scan=0, flags=0):
    return _Input(1, _Union(keyboard=_Keyboard(vk, scan, flags | (1 if vk in EXTENDED else 0), 0, None)))


class Stopped(Exception):
    """The user stopped an action: Esc twice, or by moving the mouse."""


class Guard:
    """Watches Esc and the mouse while an action runs. Our own moves are expected, so they never count."""

    def __init__(self, pressed, cursor, clock=time.monotonic, dpi=nullcontext):
        self.pressed, self.cursor, self.clock, self.dpi = pressed, cursor, clock, dpi
        self.lock = threading.Lock()  # the watcher reads the pointer while we move it
        self.expected = None  # where our last move left the pointer
        self.escapes = []  # when Esc was pressed, lately
        self.quiet_until = 0.0  # our own Esc presses (a key action) do not count
        self.why, self.running, self.thread = "", False, None
        self.pressed(VK_ESCAPE)  # forget the presses from before this action

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()

    def close(self):
        self.running = False
        if self.thread:
            self.thread.join(1)

    def _watch(self):
        with self.dpi():  # the pointer is read in real pixels, as it is set
            while self.running:
                self.look()
                time.sleep(0.02)

    def look(self):
        """One reading of Esc and the mouse. Sets why when the user has stopped the action."""
        with self.lock:
            now = self.clock()
            if self.pressed(VK_ESCAPE) and now >= self.quiet_until:
                self.escapes = [t for t in self.escapes if now - t <= ESC_WINDOW] + [now]
            if len(self.escapes) >= 2 and not self.why:
                self.why = "You pressed Esc twice, so I stopped."
            if self.expected is not None and not self.why:
                x, y = self.cursor()
                if max(abs(x - self.expected[0]), abs(y - self.expected[1])) > MOVED_PX:
                    self.why = "You moved the mouse, so I stopped."

    def move(self, point, set_pointer):
        with self.lock:
            self.expected = None  # the pointer jumps here: that is not the user
            before = self.cursor()
            set_pointer()
            after = self.cursor()
            # Between monitors of different heights there are places the pointer cannot be in
            self.expected = point if after == before else after

    def ignore_escape(self, seconds=0.5):
        with self.lock:
            self.quiet_until = self.clock() + seconds
            self.escapes = []

    def check(self):
        if self.why:
            raise Stopped(self.why)

    def send(self, user32, items):
        self.check()
        _send(user32, items)

    def wait(self, seconds):
        """Sleep, still watching the user."""
        end = self.clock() + seconds
        while True:
            self.check()
            left = end - self.clock()
            if left <= 0:
                return
            time.sleep(min(0.02, left))


def _glide(user32, guard, point):
    """Takes the pointer there at a speed the eye can follow, instead of making it jump."""
    start, drift = _cursor(user32), 0
    far = math.hypot(point[0] - start[0], point[1] - start[1])
    seconds, began = min(0.2 + far / 2600, GLIDE), time.monotonic()
    while far > 4:
        k = min((time.monotonic() - began) / seconds, 1)
        if k == 1:
            break
        eased = k * k * (3 - 2 * k)
        step = tuple(round(a + (b - a) * eased) for a, b in zip(start, point))
        if guard.expected:  # the user's hand, against ours
            now = _cursor(user32)
            drift += max(abs(now[0] - guard.expected[0]), abs(now[1] - guard.expected[1]))
            if drift > MOVED_PX * 3:
                guard.why = guard.why or "You moved the mouse, so I stopped."
        guard.check()
        guard.move(step, lambda: user32.SetCursorPos(*step))
        time.sleep(0.007)
    guard.move(point, lambda: user32.SetCursorPos(*point))


def perform(action, point, text="", amount=0, pause=0.5):
    """One action with the user's own mouse and keyboard, at a point in real desktop pixels. Typing and keys click
    there first to take the focus. Esc twice, or moving the mouse by hand, stops it (Stopped)."""
    if action not in ACTIONS:
        raise ValueError(f"action must be one of: {', '.join(ACTIONS)}")
    codes = parse_keys(text) if action == "key" else []
    if action == "type" and not text:
        raise ValueError("type needs text")
    user32 = _user32()
    with _real_pixels(user32):
        _guard(user32, user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(*point)), 2))
        guard = Guard(lambda vk: bool(user32.GetAsyncKeyState(vk) & 1), lambda: _cursor(user32),
                      dpi=lambda: _real_pixels(user32))
        guard.start()
        try:
            _do(user32, guard, action, point, codes, text, amount)
            guard.wait(pause)
        finally:
            guard.close()


def keyboard(action, text):
    """Type text or press a combo in the window the user is in, without touching the mouse."""
    codes = parse_keys(text) if action == "key" else []
    user32 = _user32()
    _guard(user32, user32.GetForegroundWindow())
    guard = Guard(lambda vk: bool(user32.GetAsyncKeyState(vk) & 1), lambda: _cursor(user32))
    guard.start()
    try:
        _write(user32, guard, action, codes, text)
    finally:
        guard.close()


def tap(vk):
    """One press of a key that belongs to no window, such as the ones for music."""
    _send(_user32(), [_key(vk), _key(vk, flags=2)])


def scroll(amount):
    """Turn the wheel where the pointer is."""
    _send(_user32(), [_mouse(0x800, int(amount) * 120)])


def _do(user32, guard, action, point, codes, text, amount):
    _glide(user32, guard, point)
    if action == "move":
        return
    if action == "scroll":
        guard.send(user32, [_mouse(0x800, int(amount or -3) * 120)])
        return
    down, up = (0x8, 0x10) if action == "right_click" else (0x2, 0x4)
    for _ in range(2 if action == "double_click" else 1):
        guard.send(user32, [_mouse(down), _mouse(up)])
    if action not in ("type", "key"):
        return
    guard.wait(0.3)
    _guard(user32, user32.GetForegroundWindow())
    _write(user32, guard, action, codes, text)


def _write(user32, guard, action, codes, text):
    if action == "key":
        if VK_ESCAPE in codes:
            guard.ignore_escape()  # an Esc sent here is ours, not the user's
        guard.send(user32, [_key(c) for c in codes] + [_key(c, flags=2) for c in reversed(codes)])
        return
    for character in str(text)[:5000].replace("\r\n", "\n"):
        if character == "\n":
            guard.send(user32, [_key(0x0D), _key(0x0D, flags=2)])
            continue
        raw = character.encode("utf-16-le")
        units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
        guard.send(user32, [_key(0, u, 4) for u in units] + [_key(0, u, 6) for u in units])
        time.sleep(0.004)
