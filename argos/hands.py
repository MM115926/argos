"""Argos' own mouse and keyboard: what it does reaches each program directly, so the user's pointer, keys and
focus stay theirs and both can work at once, like two people at one desk.

A control that says what it is gets pressed through UI Automation; anything else gets the messages a mouse or
a keyboard would have caused, or a touch in the modern windows that ignore those of a mouse. Programs that read
the devices themselves (games, some terminals) notice nothing: those need the real mouse, which is asked for."""
import ctypes
import time
from contextlib import contextmanager
from ctypes import wintypes

from . import control, touch, uia, windows

# Plain text fields of Windows: what is typed goes where their caret is
FIELDS = ("edit", "richedit", "scintilla", "windowsforms10.edit", "windowsforms10.richedit")
# Pages, also inside other programs: text put in them by UI Automation goes unnoticed by many editors
PAGES = ("chrome_", "mozillawindowclass")
# Windows drawn by the system from a page or modern controls, such as WhatsApp: they ignore the messages of a mouse, and
# UI Automation says it has pressed what stays as it was
MODERN, DRAWN = "winuidesktopwin32windowclass", "microsoft.ui.content."
_ENTER, _SHIFT = 0x0D, 0x10
_MOVE, _LEFT, _RIGHT, _WHEEL = 0x200, (0x201, 0x202, 0x203, 1), (0x204, 0x205, 0x206, 2), 0x20A
_KEYDOWN, _KEYUP, _CHAR = 0x100, 0x101, 0x102
_MODIFIERS = {0x10, 0x11, 0x12, 0x5B}


class _Gui(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD), ("active", wintypes.HWND),
                ("focus", wintypes.HWND), ("capture", wintypes.HWND), ("menu", wintypes.HWND),
                ("moving", wintypes.HWND), ("caret", wintypes.HWND), ("place", wintypes.RECT)]


class NeedsMouse(ValueError):
    """This program only listens to the real mouse and keyboard."""


def _post(user32, window, message, first, second):
    if not user32.PostMessageW(wintypes.HWND(window), message, wintypes.WPARAM(first), wintypes.LPARAM(second)):
        raise NeedsMouse("That window refuses it (it may be running as administrator)")


def _pack(x, y):
    return (y & 0xFFFF) << 16 | (x & 0xFFFF)


def _class(user32, window):
    name = ctypes.create_unicode_buffer(100)
    user32.GetClassNameW(wintypes.HWND(window), name, 100)
    return name.value.lower()


def modern(window):
    """Whether clicks reach a whole window only as touches."""
    return _class(control._user32(), window) == MODERN


def _touch(user32, window, action, point, amount):
    if action == "right_click":
        raise NeedsMouse("That window takes a right click only from the real mouse")
    if action == "scroll":
        box = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(windows.root(window)), ctypes.byref(box))
        touch.swipe(user32, point, int(amount or -3), (box.left, box.top, box.right, box.bottom))
    else:
        touch.tap(user32, point, 2 if action == "double_click" else 1)


def _under(user32, point):
    window = user32.WindowFromPoint(wintypes.POINT(*point))
    control._guard(user32, user32.GetAncestor(window, 2))
    return window


def _focus(user32, window):
    """The piece of a program that gets its keys, and the thread it belongs to."""
    thread = user32.GetWindowThreadProcessId(wintypes.HWND(window), None)
    info = _Gui(ctypes.sizeof(_Gui))
    user32.GetGUIThreadInfo(thread, ctypes.byref(info))
    return info.focus or window, thread


def _click(user32, window, point, buttons, double=False):
    place = wintypes.POINT(*point)
    user32.ScreenToClient(wintypes.HWND(window), ctypes.byref(place))
    down, up, twice, held = buttons
    where = _pack(place.x, place.y)
    _post(user32, window, _MOVE, 0, where)
    _post(user32, window, down, held, where)
    _post(user32, window, up, 0, where)
    if double:
        _post(user32, window, twice, held, where)
        _post(user32, window, up, 0, where)


@contextmanager
def _keys_down(user32, thread, codes):
    """Programs ask Windows whether Ctrl is down: for a moment the answer is yes, only for that program."""
    kernel = ctypes.WinDLL("kernel32")
    own, state = kernel.GetCurrentThreadId(), (ctypes.c_ubyte * 256)()
    if not user32.AttachThreadInput(own, thread, True):
        raise NeedsMouse("That window does not take shortcuts from outside")
    try:
        user32.GetKeyboardState(state)
        before = bytes(state)
        for code in codes:
            state[code] = 0x80
        user32.SetKeyboardState(state)
        yield
        time.sleep(0.08)  # until the program has read them
        user32.SetKeyboardState((ctypes.c_ubyte * 256)(*before))
    finally:
        user32.AttachThreadInput(own, thread, False)


def _press(user32, window, codes):
    target, thread = _focus(user32, window)
    held, keys = [c for c in codes if c in _MODIFIERS], [c for c in codes if c not in _MODIFIERS]
    if not keys or 0x5B in held or 0x12 in held:
        raise NeedsMouse("Shortcuts with Alt or the Windows key need the real keyboard")

    def send():
        for key in keys:
            scan = user32.MapVirtualKeyW(key, 0) << 16 | 1
            _post(user32, target, _KEYDOWN, key, scan)
            _post(user32, target, _KEYUP, key, scan | 0xC0000000)

    if held:
        with _keys_down(user32, thread, held):
            send()
    else:
        send()


def _type(user32, window, point, text):
    """The line break at the end is the Enter key, which sends or accepts; those inside only start a new line."""
    text = text.replace("\r\n", "\n")
    text, enter = text.removesuffix("\n"), text.endswith("\n")
    target, _ = _focus(user32, window)
    plain = next((w for w in (window, target) if _class(user32, w).startswith(FIELDS)), None)
    page = any(_class(user32, w).startswith(PAGES) for w in (window, target))
    if text and (plain or page or not point or not uia.write(*point, text)):
        for number, line in enumerate(text.split("\n") if page else [text.replace("\n", "\r")]):
            if number:
                _press(user32, window, [_SHIFT, _ENTER])  # Enter alone would send half a message
            encoded = line.encode("utf-16-le")
            for at in range(0, len(encoded), 2):
                _post(user32, plain or target, _CHAR, int.from_bytes(encoded[at:at + 2], "little"), 1)
                if at % 64 == 62:
                    time.sleep(0.005)  # a queue holds 10,000 messages: it must not fill up
    if enter:
        time.sleep(0.08)  # the program takes the text in first
        _press(user32, window, [_ENTER])


def perform(action, point, text="", amount=0, show=None, window=None):
    """One action at a point in real pixels; without it, type and key go where the caret of window is. show(x, y)
    takes Argos' pointer there and returns when it has arrived. Esc twice stops it. Returns the window it used."""
    if action not in control.ACTIONS:
        raise ValueError(f"action must be one of: {', '.join(control.ACTIONS)}")
    codes = control.parse_keys(text) if action == "key" else []
    if action == "type" and not text:
        raise ValueError("type needs text")
    if not point and (action not in ("type", "key") or not window):
        raise ValueError(f"{action} needs a place")
    user32 = control._user32()
    with control._real_pixels(user32), watching() as guard:
        before = user32.GetForegroundWindow()
        if point:
            window = _under(user32, point)
        else:
            control._guard(user32, window)
        if show and point:
            show(*point)
            window = _under(user32, point)  # it may have changed meanwhile
        guard.check()
        drawn = point and _class(user32, window).startswith(DRAWN)
        if not point and _class(user32, window) == MODERN and not windows.in_front(window):
            windows.front(window)  # behind others it has no caret, and what is typed would be lost
            guard.wait(0.2)
        if drawn and action != "move":
            _touch(user32, window, action if action in ("scroll", "right_click", "double_click") else "click", point, amount)
            if action in ("type", "key"):
                guard.wait(0.25)
                _type(user32, window, point, text) if action == "type" else _press(user32, window, codes)
        elif action == "scroll":
            _post(user32, window, _WHEEL, (int(amount or -3) * 120 & 0xFFFF) << 16, _pack(*point))
        elif action == "right_click":
            _click(user32, window, point, _RIGHT)
        elif action == "double_click":
            _click(user32, window, point, _LEFT, double=True)
        elif action in ("click", "type", "key"):
            if point:
                if not uia.touch(*point):
                    _click(user32, window, point, _LEFT)
                guard.wait(0.1)
            if action != "click":
                _type(user32, window, point, text) if action == "type" else _press(user32, window, codes)
        used = windows.root(window)
        stay(before, used)
        guard.check()
    return used


@contextmanager
def watching():
    user32 = control._user32()
    guard = control.Guard(lambda vk: bool(user32.GetAsyncKeyState(vk) & 1), lambda: (0, 0))
    guard.start()
    try:
        yield guard
    finally:
        guard.close()


def stay(before, used):
    """Some programs come to the front when they are used: the user goes on where they were."""
    if before and before != used:
        time.sleep(0.15)
        if windows.root(uia.foreground()) == used:
            windows.front(before)
