"""Mouse and keyboard, in screenshot coordinates."""
import ctypes
import os
import time
from contextlib import contextmanager
from ctypes import wintypes

from . import screen

ACTIONS = ("click", "double_click", "right_click", "move", "type", "key", "scroll")
KEYS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
        "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "space": 0x20, "up": 0x26, "down": 0x28,
        "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
        **{f"f{n}": 0x6F + n for n in range(1, 13)}}
EXTENDED = {0x2E, 0x2D, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x5B}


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
        raise ValueError("That point is outside the monitor's screenshot")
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


def _send(user32, items):
    array = (_Input * len(items))(*items)
    if user32.SendInput(len(items), array, ctypes.sizeof(_Input)) != len(items):
        raise OSError("Windows rejected the input (is the target running as administrator?)")


def _mouse(flags, data=0):
    return _Input(0, _Union(mouse=_Mouse(0, 0, data, flags, 0, None)))


def _key(vk, scan=0, flags=0):
    return _Input(1, _Union(keyboard=_Keyboard(vk, scan, flags | (1 if vk in EXTENDED else 0), 0, None)))


def act(action, monitor, x, y, text="", amount=0):
    """One action at a point of a monitor. Typing and keys click there first to take the focus."""
    if action not in ACTIONS:
        raise ValueError(f"action must be one of: {', '.join(ACTIONS)}")
    codes = parse_keys(text) if action == "key" else []
    if action == "type" and not text:
        raise ValueError("type needs text")
    point = real_point(screen.monitors(), int(monitor), int(x), int(y))
    user32 = _user32()
    with _real_pixels(user32):
        _guard(user32, user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(*point)), 2))
        user32.SetCursorPos(*point)
        if action == "move":
            return
        if action == "scroll":
            _send(user32, [_mouse(0x800, int(amount or -3) * 120)])
            return
        down, up = (0x8, 0x10) if action == "right_click" else (0x2, 0x4)
        for _ in range(2 if action == "double_click" else 1):
            _send(user32, [_mouse(down), _mouse(up)])
        if action not in ("type", "key"):
            return
        time.sleep(0.3)
        _guard(user32, user32.GetForegroundWindow())
        if action == "key":
            _send(user32, [_key(c) for c in codes] + [_key(c, flags=2) for c in reversed(codes)])
            return
        for character in str(text)[:5000].replace("\r\n", "\n"):
            if character == "\n":
                _send(user32, [_key(0x0D), _key(0x0D, flags=2)])
                continue
            raw = character.encode("utf-16-le")
            units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
            _send(user32, [_key(0, u, 4) for u in units] + [_key(0, u, 6) for u in units])
            time.sleep(0.004)
