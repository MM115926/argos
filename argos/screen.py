"""Screenshots of the user's monitors."""
import base64
import ctypes
import io
import os
import time
from contextlib import nullcontext

without = nullcontext  # what takes the drawings of Argos away while the picture is taken
MAX_SIDE = 1920  # enough to read text; the camera limit is too small for a screen


def monitors():
    """(left, top, right, bottom) of every monitor: the primary one first, then left to right."""
    if os.name != "nt":
        raise OSError("Screen capture is only supported on Windows")
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                       ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def collect(handle, dc, rect, data):
        r = rect.contents
        found.append((r.left, r.top, r.right, r.bottom))
        return True

    # Real pixels: with display scaling Windows would report smaller monitors than the capture
    set_awareness = user32.SetThreadDpiAwarenessContext
    set_awareness.restype, set_awareness.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    previous = set_awareness(ctypes.c_void_p(-4))
    try:
        user32.EnumDisplayMonitors(None, None, callback_type(collect), 0)
    finally:
        set_awareness(previous)
    # The primary monitor is the one at the origin
    return sorted(found, key=lambda m: (m[:2] != (0, 0), m[0], m[1]))


def describe(found):
    return "\n".join(f"{n}: {r - l}x{b - t} at ({l}, {t}){', primary' if (l, t) == (0, 0) else ''}"
                     for n, (l, t, r, b) in enumerate(found, 1))


def grab(number, found, drawings=False):
    """PIL image of one monitor, or of all of them when number is 0. drawings: with those of Argos, if the user lets
    captures show them."""
    with nullcontext() if drawings else without():
        return _take(number, found)


def settled(number, found, before=None, most=1.5):
    """A monitor once it stops changing, which is when a program has finished answering. before: a picture() from
    before acting on it; for a moment it is waited for something to change."""
    start = time.monotonic()
    with without():
        last = None
        while True:
            image = _take(number, found)
            now, passed = picture(image), time.monotonic() - start
            if passed > most or last is not None and not differ(last, now) and (
                    before is None or passed > 0.5 or differ(before, now)):
                return image
            last = now
            time.sleep(0.07)


def picture(image):
    """Few points of it, enough to notice changes."""
    import numpy

    return numpy.asarray(image)[::10, ::10].astype(numpy.int16)


def differ(one, other):
    """More than a caret that blinks."""
    return one.shape != other.shape or (abs(one - other).max(axis=-1) > 24).mean() > 0.0005


def _take(number, found):
    from PIL import ImageGrab

    try:
        return ImageGrab.grab(bbox=found[number - 1] if number else None, all_screens=True).convert("RGB")
    except OSError:
        raise OSError("Windows does not let the screen be seen now: the screen saver is on or the session is locked") from None


def holding(x, y):
    """Number of the monitor that shows a point of the desktop."""
    return next((n for n, (left, top, right, bottom) in enumerate(monitors(), 1)
                 if left <= x < right and top <= y < bottom), 1)


def encode(image):
    small = image.copy()
    small.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    small.save(out, "JPEG", quality=85)
    return base64.b64encode(out.getvalue()).decode()
