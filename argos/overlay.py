"""What Argos draws over the screen: its companion, which moves with the voice, the place where it is about
to act and the marks it leaves to guide the user.

The windows let every click through, never take the focus and stay out of screenshots, so neither the
user nor the model trips over them. They live in their own process: drawing never delays the app."""
import ctypes
import math
import multiprocessing
import os
import threading
import time
from ctypes import wintypes

COLORS = {"listening": (72, 214, 255), "thinking": (164, 108, 255), "speaking": (255, 184, 76),
          "asking": (255, 92, 138), "working": (164, 108, 255)}
WIDTH, HEIGHT = 460, 84  # of the companion, at 100 % scaling
FRAME = 1 / 30
MARKS, MARK_SECONDS = 12, 45
TARGET_SECONDS = 0.9
TEXT = 70  # characters of what is heard or said


class _Blend(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_ubyte)]


class _Bitmap(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
                ("image", wintypes.DWORD), ("x", wintypes.LONG), ("y", wintypes.LONG),
                ("used", wintypes.DWORD), ("important", wintypes.DWORD)]


class Layer:
    """A picture with transparency floating over everything."""

    def __init__(self):
        self.user, self.gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        handle = ctypes.c_void_p
        self.user.CreateWindowExW.restype = handle
        self.user.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                              ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                              handle, handle, handle, handle]
        self.user.UpdateLayeredWindow.argtypes = [handle, handle, handle, handle, handle, handle, wintypes.DWORD,
                                                  handle, wintypes.DWORD]
        self.user.ShowWindow.argtypes = [handle, ctypes.c_int]
        self.user.DestroyWindow.argtypes = [handle]
        self.user.SetWindowPos.argtypes = [handle, handle, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_uint]
        self.user.SetWindowDisplayAffinity.argtypes = [handle, wintypes.DWORD]
        self.gdi.CreateCompatibleDC.restype, self.gdi.CreateCompatibleDC.argtypes = handle, [handle]
        self.gdi.CreateDIBSection.restype = handle
        self.gdi.CreateDIBSection.argtypes = [handle, handle, ctypes.c_uint, handle, handle, wintypes.DWORD]
        self.gdi.SelectObject.restype, self.gdi.SelectObject.argtypes = handle, [handle, handle]
        self.gdi.DeleteObject.argtypes = self.gdi.DeleteDC.argtypes = [handle]
        # Layered, transparent to clicks, on top, out of the taskbar, never active
        style = 0x80000 | 0x20 | 0x8 | 0x80 | 0x8000000
        self.window = self.user.CreateWindowExW(style, "STATIC", "", 0x80000000, 0, 0, 1, 1, None, None, None, None)
        if not self.window:
            raise OSError("The overlay could not be created")
        self.user.SetWindowDisplayAffinity(self.window, 0x11)  # not in any screenshot
        self.shown = False
        self.context, self.bitmap, self.size, self.bits = self.gdi.CreateCompatibleDC(None), None, None, None

    def draw(self, image, x, y, alpha=255):
        import numpy

        width, height = image.size
        if self.size != image.size:
            if self.bitmap:
                self.gdi.SelectObject(self.context, self.before)
                self.gdi.DeleteObject(self.bitmap)
            head, self.bits = _Bitmap(40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0), ctypes.c_void_p()
            self.bitmap = self.gdi.CreateDIBSection(self.context, ctypes.byref(head), 0, ctypes.byref(self.bits), None, 0)
            self.before = self.gdi.SelectObject(self.context, self.bitmap)
            self.size = image.size
        pixels = numpy.asarray(image, numpy.uint16)
        solid = pixels[:, :, 3:]
        data = numpy.concatenate([pixels[:, :, 2::-1] * solid // 255, solid], 2).astype(numpy.uint8)
        ctypes.memmove(self.bits, data.ctypes.data, data.nbytes)
        place, size, zero = wintypes.POINT(int(x), int(y)), wintypes.SIZE(width, height), wintypes.POINT(0, 0)
        blend = _Blend(0, 0, int(alpha), 1)
        self.user.UpdateLayeredWindow(self.window, None, ctypes.byref(place), ctypes.byref(size), self.context,
                                      ctypes.byref(zero), 0, ctypes.byref(blend), 2)
        if not self.shown:
            self.user.ShowWindow(self.window, 8)  # without activating it
            self.user.SetWindowPos(self.window, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x13)
            self.shown = True

    def hide(self):
        if self.shown:
            self.user.ShowWindow(self.window, 0)
            self.shown = False

    def close(self):
        self.user.DestroyWindow(self.window)
        if self.bitmap:
            self.gdi.SelectObject(self.context, self.before)
            self.gdi.DeleteObject(self.bitmap)
        self.gdi.DeleteDC(self.context)


def _font(size):
    from PIL import ImageFont

    for name in ("segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, int(size))
        except OSError:
            continue
    return ImageFont.load_default()


def companion(turn, level, text, clock, scale, fonts):
    """The pill: a drop of light whose rings follow the voice, and what is being heard or said."""
    import numpy
    from PIL import Image, ImageDraw

    color, text = COLORS.get(turn, COLORS["working"]), " ".join(text.split())
    if fonts.get("pill", [None])[0] != (color, text):  # the same for many frames
        fonts["pill"] = [(color, text), _pill(color, text, scale, fonts["text"])]
    image = fonts["pill"][1].copy()
    side = HEIGHT  # the light is soft: drawn at 100 % and enlarged
    y, x = numpy.mgrid[0:side, 0:side].astype(numpy.float32) - (side - 1) / 2
    distance, angle = numpy.hypot(x, y), numpy.arctan2(y, x)
    if turn in ("thinking", "working"):  # turns by itself: there is no voice to follow
        level = 0.25 + 0.15 * math.sin(clock * 3)
        wave = numpy.sin(angle * 2 + clock * 5) * 0.5 + 0.5
    else:
        wave = numpy.sin(angle * 5 + clock * 4) * numpy.sin(angle * 3 - clock * 3) * level
    size = 10 + 9 * level + 3.5 * wave * (0.4 + level)
    light = numpy.clip(1.15 - distance / numpy.maximum(size, 1), 0, 1) ** 0.7
    ring = numpy.exp(-((distance - size - 5 - 5 * level) / 1.5) ** 2) * (0.25 + 0.75 * level)
    glow = numpy.exp(-(distance / (14 + 12 * level)) ** 2) * (0.35 + 0.4 * level)
    alpha = numpy.clip(light + ring + glow, 0, 1) * numpy.clip((side / 2 - distance) / 5, 0, 1)
    orb = numpy.zeros((side, side, 4), numpy.uint8)
    for channel in range(3):
        orb[:, :, channel] = color[channel] + (255 - color[channel]) * light ** 3 * 0.8
    orb[:, :, 3] = alpha * 255
    image.alpha_composite(Image.fromarray(orb, "RGBA").resize((image.height, image.height), Image.BILINEAR),
                          (int(4 * scale), 0))
    if not text:  # bars instead of words, when there are none yet
        pen, left, middle = ImageDraw.Draw(image), int(86 * scale), image.height / 2
        for n in range(24):
            tall = (2 + 13 * level * abs(math.sin(n * 1.7 + clock * 7))) * scale
            at = left + n * int(12 * scale)
            pen.line((at, middle - tall, at, middle + tall), (*color, 190), max(int(2.5 * scale), 1))
    return image


def _pill(color, text, scale, font):
    from PIL import Image, ImageDraw

    width, height, edge = int(WIDTH * scale), int(HEIGHT * scale), int(10 * scale)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle((edge, edge, width - edge, height - edge), (height - 2 * edge) // 2, (13, 14, 22, 232),
                          (*color, 120), max(int(1.5 * scale), 1))
    left, cut = int(86 * scale), text
    room = width - left - int(28 * scale)
    while cut and font.getlength(cut) > room:  # the end is what has just been said
        cut = cut[max(len(cut) // 20, 1):]
    if cut != text:
        cut = "…" + cut[1:].lstrip()
    if cut:
        pen.text((left, height / 2), cut, (240, 240, 248, 255), font, anchor="lm")
    return image


def target(age, scale):
    """A ring closing on the place where Argos is about to act."""
    from PIL import Image, ImageDraw

    side = int(120 * scale)
    image = Image.new("RGBA", (side * 2, side * 2), (0, 0, 0, 0))
    pen, middle, k = ImageDraw.Draw(image), side, min(age / 0.35, 1)
    radius, fade = (52 - 34 * k * (2 - k)) * scale * 2, int(255 * min(1, (TARGET_SECONDS - age) / 0.3))
    if fade <= 0:
        return image.resize((side, side))
    pen.ellipse((middle - radius, middle - radius, middle + radius, middle + radius), None, (255, 184, 76, fade),
                int(5 * scale))
    dot = 5 * scale * 2
    pen.ellipse((middle - dot, middle - dot, middle + dot, middle + dot), (255, 92, 138, fade))
    return image.resize((side, side), Image.LANCZOS)


def mark(width, height, text, number, scale, fonts, above):
    """A frame around something, or a dot when it has no size, with a numbered label."""
    from PIL import Image, ImageDraw

    font, pad = fonts["text"], int(8 * scale)
    label = f"{number}  {text}" if number else text
    wide, tall = int(font.getlength(label)) + 3 * pad, int(30 * scale)
    frame_w, frame_h = max(width, int(26 * scale)) + 2 * pad, max(height, int(26 * scale)) + 2 * pad
    image = Image.new("RGBA", (max(wide, frame_w), frame_h + (tall + pad if label else 0)), (0, 0, 0, 0))
    pen, top = ImageDraw.Draw(image), tall + pad if above and label else 0
    for grow, alpha in ((0, 70), (int(3 * scale), 255)):
        pen.rounded_rectangle((grow, top + grow, frame_w - 1 - grow, top + frame_h - 1 - grow), pad, None,
                              (255, 184, 76, alpha), max(int(3 * scale), 2))
    if label:
        at = 0 if above else frame_h + pad
        pen.rounded_rectangle((0, at, wide - 1, at + tall - 1), tall // 2, (13, 14, 22, 240), (255, 184, 76, 255), 1)
        pen.text((int(1.5 * pad), at + tall / 2), label, (255, 240, 214, 255), font, anchor="lm")
    return image, pad, top + pad


def serve(pipe):
    """Main function of the overlay process."""
    user = ctypes.WinDLL("user32")
    user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    from . import screen

    scale = max(user.GetDpiForSystem() / 96, 1)
    fonts = {"text": _font(15 * scale)}
    pill = ring = None
    marks, state = [], {"turn": "", "level": 0.0, "text": ""}
    shown, level, aim, message = 0.0, 0.0, None, wintypes.MSG()
    while True:
        # Asleep while there is nothing on the screen
        idle = not state["turn"] and not shown and not aim and not marks
        try:
            while pipe.poll(None if idle else 0):
                idle = False
                kind, *values = pipe.recv()
                if kind == "state":
                    state = values[0]
                elif kind == "target":
                    aim = (*values, time.monotonic())
                elif kind == "clear":
                    for layer, _ in marks:
                        layer.close()
                    marks = []
                elif kind == "mark" and len(marks) < MARKS:
                    left, top, width, height, text, number = values
                    above = top > 60 * scale
                    image, dx, dy = mark(width, height, text, number, scale, fonts, above)
                    layer = Layer()
                    layer.draw(image, left - dx, top - dy)
                    marks.append((layer, time.monotonic() + MARK_SECONDS))
        except (EOFError, OSError):
            return
        began = time.monotonic()
        while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            user.TranslateMessage(ctypes.byref(message))
            user.DispatchMessageW(ctypes.byref(message))
        shown = min(max(shown + (0.15 if state["turn"] else -0.12), 0.0), 1.0)
        level += (state["level"] - level) * (0.6 if state["level"] > level else 0.25)
        if shown:
            pill = pill or Layer()
            turn = state["turn"] or turn
            left, top, right, bottom = screen.monitors()[0]
            image = companion(turn, level, state["text"], began, scale, fonts)
            rise = int((1 - shown) * 24 * scale)
            pill.draw(image, (left + right - image.width) // 2, bottom - image.height - int(64 * scale) + rise,
                      255 * shown)
        elif pill:
            pill.hide()
        if aim:
            age = began - aim[2]
            if age < TARGET_SECONDS:
                ring = ring or Layer()
                image = target(age, scale)
                ring.draw(image, aim[0] - image.width // 2, aim[1] - image.height // 2)
            else:
                ring.hide()
                aim = None
        for layer, until in marks:
            if began > until:
                layer.close()
        marks = [m for m in marks if began <= m[1]]
        time.sleep(max(FRAME - (time.monotonic() - began), 0.004))


class Overlay:
    """The app's side. Nothing starts until there is something to draw; a failure only means no drawing."""

    def __init__(self):
        self.lock, self.process, self.pipe, self.before, self.steps = threading.Lock(), None, None, None, 0

    def _send(self, *order):
        if os.name != "nt":
            return False
        with self.lock:
            try:
                if not self.process or not self.process.is_alive():
                    context = multiprocessing.get_context("spawn")
                    self.pipe, child = context.Pipe()
                    self.process = context.Process(target=serve, args=(child,), daemon=True)
                    self.process.start()
                    child.close()
                self.pipe.send(order)
                return True
            except OSError:
                return False

    def show(self, turn, level, text):
        """turn is empty to hide the companion."""
        now = {"turn": turn, "level": level, "text": text[-TEXT * 3:]}
        if now != self.before and (turn or self.before):
            self.before = now if turn else None
            self._send("state", now)

    def target(self, x, y):
        self._send("target", x, y)

    def mark(self, left, top, width, height, text):
        self.steps += 1
        if self.steps > MARKS:
            raise ValueError("There are too many marks: clear them first")
        if not self._send("mark", left, top, width, height, text[:120], self.steps):
            raise OSError("The screen cannot be drawn on")
        return self.steps

    def clear(self):
        self.steps = 0
        if self.process:
            self._send("clear")

    def close(self):
        with self.lock:
            process, pipe, self.process, self.pipe = self.process, self.pipe, None, None
        if pipe:
            pipe.close()
        if process:
            process.join(3)
            if process.is_alive():
                process.kill()
