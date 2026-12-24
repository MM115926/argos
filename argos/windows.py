"""The windows on the desktop: which there are, and bringing one to the front."""
import ctypes
import re
import time
import webbrowser
from ctypes import wintypes

from . import control, screen

_CLOAKED = 14
_RESTORE = 9
BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi"}
_ADDRESS = re.compile(r"https?:|www\.")
_PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM) if hasattr(ctypes, "WINFUNCTYPE") else None


# Programs that hold others: what matters is the page or the app they show
PAGES = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "applicationframehost"}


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


def minimized(window):
    return bool(control._user32().IsIconic(wintypes.HWND(window)))


def in_front(window):
    """Whether it is the active window, or a dialog of its own is."""
    user32 = control._user32()
    active = user32.GetForegroundWindow()
    return bool(active) and window in (active, user32.GetAncestor(active, 3))


def front(window):
    """Brings it to the front, also from the taskbar; whether it worked."""
    user32, kernel, handle = control._user32(), ctypes.WinDLL("kernel32"), wintypes.HWND(window)
    for turn in range(3):
        if user32.IsIconic(handle):
            user32.ShowWindowAsync(handle, _RESTORE)  # a program that is busy starting must not hold us
            time.sleep(0.15)
        # Windows only lets the program that gave the last input do this: a mouse event that does nothing
        control._send(user32, [control._mouse(0)])
        if turn == 0:
            user32.SetForegroundWindow(handle)
        elif turn == 1:
            user32.SwitchToThisWindow(handle, True)
        else:  # as part of the program in front, which may always give its place away
            own = kernel.GetCurrentThreadId()
            active = user32.GetWindowThreadProcessId(wintypes.HWND(user32.GetForegroundWindow()), None)
            joined = active and active != own and user32.AttachThreadInput(own, active, True)
            try:
                user32.BringWindowToTop(handle)
                user32.SetForegroundWindow(handle)
            finally:
                if joined:
                    user32.AttachThreadInput(own, active, False)
        for _ in range(6):
            if in_front(window) and not user32.IsIconic(handle):
                return True
            time.sleep(0.03)
    return False


def program(window):
    """Name of the program a window belongs to, such as chrome."""
    kernel, number, size = ctypes.WinDLL("kernel32"), wintypes.DWORD(), wintypes.DWORD(1000)
    control._user32().GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(number))
    kernel.OpenProcess.restype = wintypes.HANDLE
    process = kernel.OpenProcess(0x1000, False, number)
    if not process:
        return ""
    try:
        path = ctypes.create_unicode_buffer(size.value)
        kernel.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, path, ctypes.byref(size))
        return path.value.rsplit("\\", 1)[-1].rsplit(".", 1)[0].casefold()
    finally:
        kernel.CloseHandle(wintypes.HANDLE(process))


def _ours(before, hint, waited):
    """The windows of what was just opened, the likeliest first: new ones, or those the program already had."""
    windows, hint = listing(), hint.casefold()
    new = [w for w, _ in windows if w not in before]
    if new or waited < 0.7:
        return new

    def its(window, title):
        name = program(window)
        return (len(name) > 2 and re.search(rf"\b{re.escape(name)}\b", hint) or hint in title.casefold()
                or name in BROWSERS and _ADDRESS.search(hint))

    known = [(w, title) for w, title in windows if its(w, title)]
    # A browser opens a page in a window it had, whose title changes; the same page again changes nothing
    changed = [w for w, title in known if before.get(w) != title]
    return changed or ([w for w, _ in known] if waited > 2 else [])


def arrives(before, hint, seconds=10, stop=None):
    """Waits for the window of something just opened and brings it to the front. Its handle, or None.
    before: dict(listing()) from before opening it. hint: the name of the app, or the command that opened it."""
    start, shown, since = time.monotonic(), None, 0.0
    while time.monotonic() - start < seconds and not (stop and stop()):
        ours = _ours(before, hint, time.monotonic() - start)
        if shown not in ours:
            shown = None  # a splash screen makes way for the real window
        if ours and not shown and front(ours[0]):
            shown, since = ours[0], time.monotonic()
        if shown and time.monotonic() - since > 0.6:
            return shown
        time.sleep(0.05)
    return shown


def browse(url):
    """Opens a page in the user's browser and brings it to the front."""
    before = dict(listing())
    webbrowser.open(url)
    return arrives(before, url)


def under(x, y):
    """The whole window under a point in real pixels."""
    user32 = control._user32()
    with control._real_pixels(user32):
        return root(user32.WindowFromPoint(wintypes.POINT(int(x), int(y))))


def purpose(window):
    """What it is used for: the name of its program and, where that says nothing, the title of its page."""
    name = program(window)
    return f"{name} {control._title(control._user32(), window)}" if name in PAGES else name


def monitor(window):
    """Number of the monitor it is on."""
    user32, rect = control._user32(), wintypes.RECT()
    with control._real_pixels(user32):
        user32.GetWindowRect(wintypes.HWND(window), ctypes.byref(rect))
    return screen.holding((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)


def place(window):
    """Its title and the monitor it is on, to tell the model where to look."""
    return f"\"{control._title(control._user32(), window)[:80]}\" is in front, on monitor {monitor(window)}"
