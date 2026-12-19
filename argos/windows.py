"""The windows on the desktop: which there are, and bringing one to the front."""
import ctypes
import time
from ctypes import wintypes

from . import control

_CLOAKED = 14
_RESTORE = 9
_PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM) if hasattr(ctypes, "WINFUNCTYPE") else None


def listing():
    """[(handle, title)] from front to back, without those of Argos and the ones Windows keeps hidden."""
    user32, found = control._user32(), []
    dwm = ctypes.WinDLL("dwmapi")

    @_PROC
    def each(window, _):
        title = control._title(user32, window)
        if title and user32.IsWindowVisible(wintypes.HWND(window)) and not control.is_own_window(title):
            cloaked = ctypes.c_int()
            dwm.DwmGetWindowAttribute(wintypes.HWND(window), _CLOAKED, ctypes.byref(cloaked), 4)
            if not cloaked.value and title != "Program Manager":
                found.append((window, title))
        return True

    user32.EnumWindows(each, 0)
    return found


def named(text):
    """The only window whose title is that or has it inside."""
    wanted, windows = text.strip().casefold(), listing()
    for same in (lambda t: t == wanted, lambda t: wanted in t):
        hits = [w for w in windows if wanted and same(w[1].casefold())]
        if len(hits) == 1:
            return hits[0][0]
        if hits:
            raise ValueError(f"{len(hits)} windows match {text!r}: " + "; ".join(t[:80] for _, t in hits[:10]))
    raise ValueError(f"No window named {text!r}. There are: " + "; ".join(t[:80] for _, t in windows[:20]))


def root(window):
    """The whole window a piece of it belongs to."""
    return control._user32().GetAncestor(window, 2)


def front(window):
    """Brings it to the front; whether it worked."""
    user32 = control._user32()
    if user32.IsIconic(wintypes.HWND(window)):
        user32.ShowWindow(wintypes.HWND(window), _RESTORE)
    # Windows only lets the program that gave the last input do this: a mouse event that does nothing
    control._send(user32, [control._mouse(0)])
    user32.SetForegroundWindow(wintypes.HWND(window))
    time.sleep(0.05)
    return user32.GetForegroundWindow() == window


def arrives(before, name, seconds=10):
    """Waits for the window of an app just opened and brings it to the front: a new one, or the one it
    already had. before: the handles there were."""
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        windows = listing()
        ours = [w for w, _ in windows if w not in before]
        if not ours and time.monotonic() - start > 0.7:  # it may have been open already
            ours = [w for w, title in windows if name.casefold() in title.casefold()]
        if ours and (control._user32().GetForegroundWindow() == ours[0] or front(ours[0])):
            return True
        time.sleep(0.05)
    return False
