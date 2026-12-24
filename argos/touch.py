"""A finger on the screen, for programs that ignore the messages of a mouse, such as those that hold a web page
inside a modern window. What is under the point receives it, so its window has to be on top there."""
import ctypes
import time
from ctypes import wintypes

from . import control

_FINGER, _NO_TRACE = 2, 3
_DOWN, _MOVE, _UP = 0x10006, 0x20006, 0x40000
_LEFT_EDGE, _TOP_EDGE = 76, 77
NOTCH = 100  # pixels of one step of the wheel
SWIPE = 0.25  # seconds


class _Pointer(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_uint32), ("id", ctypes.c_uint32), ("frame", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                ("device", wintypes.HANDLE), ("window", wintypes.HWND), ("at", wintypes.POINT), ("fine", wintypes.POINT),
                ("raw", wintypes.POINT), ("raw_fine", wintypes.POINT), ("time", wintypes.DWORD), ("history", ctypes.c_uint32),
                ("data", ctypes.c_int32), ("keys", wintypes.DWORD), ("count", ctypes.c_uint64), ("button", ctypes.c_int32)]


class _Touch(ctypes.Structure):
    _fields_ = [("pointer", _Pointer), ("flags", ctypes.c_uint32), ("mask", ctypes.c_uint32), ("contact", wintypes.RECT),
                ("raw_contact", wintypes.RECT), ("orientation", ctypes.c_uint32), ("pressure", ctypes.c_uint32)]


class _Event(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_uint32), ("touch", _Touch)]


def _finger(user32, moves):
    """moves: [(flags, (x, y), seconds to wait after it)]. The pointer of the user goes back to where it was."""
    user32.CreateSyntheticPointerDevice.restype = wintypes.HANDLE
    device = user32.CreateSyntheticPointerDevice(_FINGER, 1, _NO_TRACE)
    if not device:
        raise OSError("Windows does not allow touches on this PC")
    # Counted from the corner of all the monitors together, not from that of the main one
    left, top = user32.GetSystemMetrics(_LEFT_EDGE), user32.GetSystemMetrics(_TOP_EDGE)
    before, point = control._cursor(user32), None
    try:
        for flags, point, wait in moves:
            event = _Event(_FINGER)
            event.touch.pointer.kind, event.touch.pointer.flags = _FINGER, flags
            event.touch.pointer.at = wintypes.POINT(point[0] - left, point[1] - top)
            if not user32.InjectSyntheticPointerInput(wintypes.HANDLE(device), ctypes.byref(event), 1):
                raise OSError("Windows rejected the touch (is the target running as administrator?)")
            time.sleep(wait)
    finally:
        user32.DestroySyntheticPointerDevice(wintypes.HANDLE(device))
    now = control._cursor(user32)
    if now != before and max(abs(now[0] - point[0]), abs(now[1] - point[1])) <= 2:  # not if the user moved it meanwhile
        user32.SetCursorPos(*before)


def tap(user32, point, times=1):
    _finger(user32, [(_DOWN, point, 0.04), (_UP, point, 0.08)] * times)


def swipe(user32, point, amount, box):
    """What turning the wheel does: a positive amount goes up. The finger stays inside box, the window."""
    left, top, right, bottom = box
    end = min(max(point[1] + amount * NOTCH, top + 20), bottom - 20)
    steps = 15
    path = [(point[0], round(point[1] + (end - point[1]) * n / steps)) for n in range(1, steps + 1)]
    # It stops before it lifts, or the page would go on sliding by itself
    _finger(user32, [(_DOWN, point, 0.02), *((_MOVE, step, SWIPE / steps) for step in path), (_MOVE, path[-1], 0.12),
                     (_UP, path[-1], 0.05)])
