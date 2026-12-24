"""What Argos draws over the screen: its companion, which moves with the voice, the place where it is about
to act and the marks it leaves to guide the user.

The windows let every click through, never take the focus and stay out of what the model sees, so neither it
nor the user trips over them. The user chooses whether other captures and streams show them. They live in their own process: drawing never delays the app."""
import ctypes
import math
import multiprocessing
import os
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes

COLORS = {"listening": (72, 214, 255), "thinking": (164, 108, 255), "speaking": (255, 184, 76),
          "asking": (255, 92, 138), "working": (164, 108, 255)}
WIDTH, HEIGHT = 460, 84  # of the companion, at 100 % scaling
FRAME = 1 / 30
MARKS, MARK_SECONDS = 12, 45
LINGERS = 10  # seconds the drawings stay after the explanation
TRAVEL = 0.18  # seconds the pointer takes to the beginning of each drawing
LINGER = 1.2  # the companion waits before it goes: between one turn and the next it must not blink
TARGET_SECONDS = 0.9
HAND = (0.15, 0.45, 3500)  # seconds the pointer takes at least and at most, and its speed in pixels a second
HAND_STAYS = 4.0  # after its last move
BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"}  # the interface may be open in one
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

    captured, all = False, []  # whether captures and streams show them

    @classmethod
    def capture(cls, on):
        cls.captured = on
        for layer in cls.all:
            layer.user.SetWindowDisplayAffinity(layer.window, 0 if on else 0x11)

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
        self.user.SetWindowDisplayAffinity(self.window, 0 if self.captured else 0x11)
        self.all.append(self)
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
        self.all.remove(self)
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


class Swarm:
    """The particles of the Argos core (core.js), small enough to float over other programs."""

    COUNT, SHAPES = 260, 5
    PALETTE = ((255, 184, 76), (255, 92, 138), (164, 108, 255), (72, 214, 255))

    def __init__(self):
        import numpy

        self.np, n = numpy, self.COUNT
        rng = numpy.random.default_rng()
        self.place, self.speed = rng.uniform(-0.15, 0.15, (n, 3)), numpy.zeros((n, 3))
        self.phase = rng.uniform(0, math.tau, n)
        self.palette = numpy.array(self.PALETTE, float)
        self.hues = self.palette[numpy.arange(n) * 4 // n]
        self.kind, self.mix, self.since = 0, 1.0, 0.0
        self.angle = self.clock = self.energy = self.tint = 0.0
        self.color = self.palette[3]
        self.source = self.goal = self._shape(0)

    def _shape(self, kind):
        """Every shape puts particle i of n inside the unit ball."""
        np, n = self.np, self.COUNT
        i = np.arange(n)
        part, a = i / n, i * 2.39996
        if kind == 0:  # sphere
            y = 1 - 2 * (i + 0.5) / n
            r = np.sqrt(1 - y * y)
            points = r * np.cos(a), y, r * np.sin(a)
        elif kind == 1:  # trefoil knot
            t = part * math.tau
            points = ((np.sin(t) + 2 * np.sin(2 * t)) / 3.1 + 0.1 * np.cos(a),
                      (np.cos(t) - 2 * np.cos(2 * t)) / 3.1 + 0.1 * np.sin(a), -np.sin(3 * t) / 2.4 + 0.1 * np.cos(a * 1.7))
        elif kind == 2:  # spiral galaxy
            r = np.sqrt(part)
            turn = r * 7 + (i % 3) * math.tau / 3 + np.sin(i * 12.9) * 0.28
            points = r * np.cos(turn), np.sin(i * 78.2) * 0.12 * (1 - r), r * np.sin(turn)
        elif kind == 3:  # double helix
            turn, rung = part * math.tau * 3.2 + (i % 2) * math.pi, np.where(i % 9 == 0, (i % 27) / 13 - 1, 1)
            points = 0.45 * rung * np.cos(turn), part * 1.9 - 0.95, 0.45 * rung * np.sin(turn)
        else:  # torus
            u, v = part * math.tau * 23, part * math.tau
            r = 0.7 + 0.27 * np.cos(u)
            points = r * np.cos(v), 0.27 * np.sin(u), r * np.sin(v)
        return np.stack(points, 1)

    def _target(self):
        k = self.np.clip((self.mix - self.np.arange(self.COUNT) / self.COUNT * 0.35) / 0.65, 0, 1)[:, None]
        return self.source + (self.goal - self.source) * k * k * (3 - 2 * k)

    def draw(self, turn, level, seconds, side):
        from PIL import Image

        np, color = self.np, COLORS.get(turn, COLORS["working"])
        self.clock += seconds
        self.energy += ((1.0 if turn in ("thinking", "working") else 0.25) - self.energy) * 0.05
        self.tint += (0.7 - self.tint) * 0.08
        self.color = self.color + (np.array(color, float) - self.color) * 0.15
        self.since += seconds
        self.mix = min(1.0, self.mix + seconds / 2.4)
        if self.mix == 1 and self.since > 5 - self.energy * 2:
            self.source, self.kind = self._target(), (self.kind + 1) % self.SHAPES
            self.goal, self.mix, self.since = self._shape(self.kind), 0.0, 0.0
        self.angle += seconds * (0.4 + self.energy * 1.1)

        shake = 0.0025 + self.energy * 0.012
        self.speed += (self._target() - self.place) * 0.03
        self.speed[:, 0] += np.sin(self.clock * 3 + self.phase) * shake
        self.speed[:, 1] += np.cos(self.clock * 2.3 + self.phase * 1.7) * shake
        self.speed *= 0.84
        self.place += self.speed
        x, y, z = self.place.T
        tilt = 0.45 + math.sin(self.clock * 0.4) * 0.35
        x, z = x * math.cos(self.angle) - z * math.sin(self.angle), x * math.sin(self.angle) + z * math.cos(self.angle)
        y, z = y * math.cos(tilt) - z * math.sin(tilt), y * math.sin(tilt) + z * math.cos(tilt)
        depth = 2.6 / (2.6 + z)
        wave = 1 + level * 0.4 * np.sin(np.hypot(x, y) * 7 - self.clock * 13 + self.phase * 0.4)
        reach = side * 0.29 * depth * (1 + math.sin(self.clock * 2) * 0.03 + level * 0.22) * wave
        x, y = side / 2 + x * reach, side / 2 + y * reach

        # Every particle is a soft dot with a white middle; where they cross, the light adds up
        size = np.clip(side * 0.034 * depth ** 2 * (1 + level * 0.6), 1.5, 8)[:, None, None]
        near = np.arange(-8, 9)
        column, row = np.floor(x)[:, None, None] + near[None, None, :], np.floor(y)[:, None, None] + near[None, :, None]
        away = np.hypot(column - x[:, None, None], row - y[:, None, None]) / size
        light = np.interp(away, (0, 0.18, 0.45, 1), (0.95, 0.9, 0.22, 0)) * np.minimum(1, 0.25 + depth ** 2 * 0.55)[:, None, None]
        white = np.clip(1 - away / 0.3, 0, 1)
        tinted = np.where((self.phase / math.tau < self.tint)[:, None], self.color, self.hues)
        inside = (column >= 0) & (column < side) & (row >= 0) & (row < side) & (light > 0)
        spot = (row * side + column)[inside].astype(int)
        light, white = light[inside], white[inside]
        which = np.broadcast_to(np.arange(self.COUNT)[:, None, None], inside.shape)[inside]
        total = np.stack([np.bincount(spot, light * (tinted[which, c] + (255 - tinted[which, c]) * white), side * side)
                          for c in range(3)], 1).reshape(side, side, 3)
        grid = np.arange(side) - (side - 1) / 2
        middle = np.hypot(grid[None, :], grid[:, None]) / side
        total += (np.clip(1 - middle / (0.26 + level * 0.16), 0, 1) ** 2 * (0.3 + level * 0.4))[:, :, None] * self.color
        total *= np.clip((0.5 - middle) / 0.12, 0, 1)[:, :, None]
        alpha = np.clip(total.max(2, keepdims=True) / 255, 0, 1)
        flat = np.clip(total / np.maximum(alpha, 1e-3), 0, 255)
        return Image.fromarray(np.concatenate([flat, alpha * 255], 2).astype(np.uint8), "RGBA")


def companion(swarm, turn, level, text, seconds, scale, fonts):
    """The pill: the swarm, which follows the voice, and what is being heard or said."""
    from PIL import Image, ImageDraw

    color, text = COLORS.get(turn, COLORS["working"]), " ".join(text.split())
    if fonts.get("pill", [None])[0] != (color, text):  # the same for many frames
        fonts["pill"] = [(color, text), _pill(color, text, scale, fonts["text"])]
    image = fonts["pill"][1].copy()
    light = swarm.draw(turn, level, seconds, int(HEIGHT * min(scale, 1.5)))
    image.alpha_composite(light.resize((image.height, image.height), Image.BILINEAR), (int(4 * scale), 0))
    if not text:  # bars instead of words, when there are none yet
        pen, left, middle = ImageDraw.Draw(image), int(86 * scale), image.height / 2
        for n in range(24):
            tall = (2 + 13 * level * abs(math.sin(n * 1.7 + swarm.clock * 7))) * scale
            at = left + n * int(12 * scale)
            pen.line((at, middle - tall, at, middle + tall), (*color, 190), max(int(2.5 * scale), 1))
    return image


def in_argos(user):
    """Whether the user is in the Argos window, which already shows all this. By its program as well as its
    title: a folder may be called Argos too."""
    return is_argos(user, user.GetForegroundWindow())


def is_argos(user, window):
    from . import control

    if not window:
        return False
    process = wintypes.DWORD()
    user.GetWindowThreadProcessId(window, ctypes.byref(process))
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, process.value)
    if not handle:
        return False
    path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, path, ctypes.byref(size))
    kernel.CloseHandle(ctypes.c_void_p(handle))
    program = os.path.basename(path.value).lower()
    return program.startswith("argos-gui") or program in BROWSERS and control.is_own_window(control._title(user, window))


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


def hand(scale, font):
    """Argos' own pointer, with its name: nobody takes it for theirs. Also where its tip is in the picture."""
    from PIL import Image, ImageDraw, ImageFilter

    big, edge = 4, int(6 * scale)
    width, height = int(96 * scale), int(58 * scale)
    arrow = [(0, 0), (0, 25), (6.2, 19.4), (10.2, 28.6), (14.6, 26.7), (10.6, 17.7), (18.6, 17.2)]
    points = [((edge + x * scale) * big, (edge + y * scale) * big) for x, y in arrow]
    shape = Image.new("L", (width * big, height * big), 0)
    ImageDraw.Draw(shape).polygon(points, 255)
    rim = shape.copy()
    ImageDraw.Draw(rim).line([*points, *points[:2]], 255, int(3 * scale * big), joint="curve")
    shape, rim = (m.resize((width, height), Image.LANCZOS) for m in (shape, rim))
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    image.paste((0, 0, 0, 110), (0, 0), rim.filter(ImageFilter.GaussianBlur(2.5 * scale)))
    image.alpha_composite(Image.merge("RGBA", (*Image.new("RGB", image.size, (255, 255, 255)).split(), rim)))
    warm = Image.linear_gradient("L").resize((1, int(30 * scale))).resize((width, int(30 * scale)))
    paint = Image.new("RGB", image.size, COLORS["asking"])
    paint.paste(Image.composite(Image.new("RGB", warm.size, COLORS["asking"]),
                                Image.new("RGB", warm.size, COLORS["speaking"]), warm), (0, edge))
    image.alpha_composite(Image.merge("RGBA", (*paint.split(), shape)))
    pen, left, top = ImageDraw.Draw(image), edge + 20 * scale, edge + 25 * scale
    right = left + font.getlength("Argos") + 14 * scale
    pen.rounded_rectangle((left, top, right, top + 20 * scale), 10 * scale, (13, 14, 22, 235), (255, 184, 76, 200), 1)
    pen.text(((left + right) / 2, top + 10 * scale), "Argos", (255, 240, 214, 255), font, anchor="mm")
    return image, edge


class Hand:
    """Where Argos' pointer is and where it goes: it travels, so the eye can follow it."""

    def __init__(self, place, now):
        self.start = self.goal = place
        self.began, self.seconds, self.stays = now, 0.0, HAND_STAYS

    def go(self, x, y, now, stays=None):
        self.stays = HAND_STAYS if stays is None else stays
        self.start, self.goal, self.began = self.at(now), (x, y), now
        far = math.hypot(x - self.start[0], y - self.start[1])
        self.seconds = min(HAND[0] + far / HAND[2], HAND[1]) if far > 2 else 0.0
        return self.seconds

    def at(self, now):
        k = min((now - self.began) / self.seconds, 1) if self.seconds else 1
        k = k * k * (3 - 2 * k)
        (x, y), (to_x, to_y) = self.start, self.goal
        # A slight curve, as a wrist makes
        bend = math.sin(k * math.pi) * 0.06
        return x + (to_x - x) * k - (to_y - y) * bend, y + (to_y - y) * k + (to_x - x) * bend

    def arrived(self, now):
        return now - self.began >= self.seconds

    def light(self, now):
        return min(max((self.began + self.seconds + self.stays - now) / 0.4, 0), 1)


class Mark:
    """A drawing on the screen. It goes by itself when what it was drawn over moves or is covered."""

    def __init__(self, drawing, box, until, desktop):
        self.drawing, self.until, self.layer = drawing, until, Layer()
        self.light, self.drawn = 1.0, None
        self.middle = wintypes.POINT(int(box[0] + box[2] / 2), int(box[1] + box[3] / 2))
        self.window = desktop.GetAncestor(desktop.WindowFromPoint(self.middle), 2)
        self.place, self.lost = self._place(desktop), 0

    def _place(self, desktop):
        rect = wintypes.RECT()
        desktop.GetWindowRect(wintypes.HWND(self.window), ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom, bool(desktop.IsWindowVisible(wintypes.HWND(self.window)))

    def check(self, desktop, now):
        under = desktop.GetAncestor(desktop.WindowFromPoint(self.middle), 2)
        # A hint or a menu that opens over it is not another window in front
        covered = under != self.window and under == desktop.GetForegroundWindow()
        self.lost = self.lost + 1 if covered or self._place(desktop) != self.place else 0
        if self.lost > 1:
            self.until = min(self.until, now)

    def draw(self, now):
        if now < self.drawing.began:
            return
        light = self.light * min(max((self.until + 0.3 - now) / 0.3, 0), 1)
        state = self.drawing.progress(now), light
        if state != self.drawn:  # finished drawings cost nothing
            self.drawn = state
            self.layer.draw(self.drawing.frame(now), self.drawing.left, self.drawing.top, 255 * light)


def serve(pipe, captured=False):
    """Main function of the overlay process."""
    Layer.captured = captured
    user = ctypes.WinDLL("user32")
    user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    from . import control, screen, sketch

    desktop = control._user32()
    scale = max(user.GetDpiForSystem() / 96, 1)
    fonts = {"text": _font(15 * scale)}
    pill = ring = pointer = own_hand = None
    marks, drawing, checked, state = [], None, 0.0, {"turn": "", "level": 0.0, "text": ""}
    shown, level, aim, message = 0.0, 0.0, None, wintypes.MSG()
    swarm, last, looked, own, near, heard = Swarm(), 0.0, 0.0, False, 0.0, 0.0
    while True:
        # Asleep while there is nothing on the screen
        idle = not state["turn"] and not shown and not aim and not marks and not own_hand
        try:
            while pipe.poll(None if idle else 0):
                idle = False
                kind, *values = pipe.recv()
                if kind == "state":
                    if values[0]["turn"]:
                        state, heard = values[0], float("inf")
                    elif state["turn"]:  # what it showed, for the moment it takes to go
                        heard, state["level"] = time.monotonic(), 0.0
                elif kind == "target":
                    now = time.monotonic()
                    if not own_hand:  # it comes out from where the companion is
                        left, top, right, bottom = screen.monitors()[0]
                        own_hand = Hand(((left + right) / 2, bottom - 100 * scale), now)
                        arrow, tip = hand(scale, _font(11 * scale))
                        pointer = pointer or Layer()
                    aim = (*values, now + own_hand.go(*values, now))
                    pipe.send(aim[2] - now)
                elif kind == "capture":
                    Layer.capture(values[0])
                    if values[1]:
                        pipe.send(0.0)
                elif kind == "clear":
                    for mark in marks:
                        mark.until = min(mark.until, time.monotonic())
                    drawing = None
                elif kind == "linger":
                    for mark in marks:
                        mark.until = min(mark.until, time.monotonic() + values[0])
                elif kind == "dim":
                    for mark in marks:
                        mark.light = 0.45
                elif kind == "mark" and len(marks) < MARKS * 2:
                    now, spec = time.monotonic(), values[0]
                    monitor = screen.monitors()[screen.holding(spec["box"][0] + spec["box"][2] // 2, spec["box"][1] + spec["box"][3] // 2) - 1]
                    # One pen: each drawing begins when the one before is done and the pointer has got there
                    begins = max(now, drawing.began + drawing.seconds if drawing else 0) + TRAVEL
                    drawing = sketch.Drawing(spec, monitor, scale, fonts["text"], begins)
                    marks.append(Mark(drawing, spec["box"], begins + MARK_SECONDS, desktop))
                    if not own_hand:
                        x, y = drawing.tip(now)
                        own_hand = Hand((x + 90 * scale, y + 110 * scale), now)
                        arrow, tip = hand(scale, _font(11 * scale))
                        pointer = pointer or Layer()
        except (EOFError, OSError):
            return
        began = time.monotonic()
        if began - heard > LINGER:
            state["turn"] = ""
        while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            user.TranslateMessage(ctypes.byref(message))
            user.DispatchMessageW(ctypes.byref(message))
        place = None
        if state["turn"] or shown:
            left, top, right, bottom = screen.monitors()[0]
            width, height = int(WIDTH * scale), int(HEIGHT * scale)
            place = (left + right - width) // 2, bottom - height - int(64 * scale)
            if began - looked > 0.1:
                middle = wintypes.POINT(place[0] + width // 2, place[1] + height // 2)  # clicks go through the pill
                under = desktop.GetAncestor(desktop.WindowFromPoint(middle), 2)
                looked, own = began, in_argos(desktop) or is_argos(desktop, under)
            x, y = control._cursor(desktop)
            if place[0] <= x < place[0] + width and place[1] <= y < place[1] + height:
                near = began  # the pointer is there: it gets out of the way
        wanted = state["turn"] and not own and began - near > 0.4
        shown = min(max(shown + (0.15 if wanted else -0.2), 0.0), 1.0)
        level += (state["level"] - level) * (0.6 if state["level"] > level else 0.25)
        if shown:
            pill = pill or Layer()
            turn = state["turn"] or turn
            image = companion(swarm, turn, level, state["text"], min(began - last, 0.08), scale, fonts)
            last = began
            rise = int((1 - shown) * 24 * scale)
            pill.draw(image, place[0], place[1] + rise, 255 * shown)
        elif pill:
            pill.hide()
        if aim:
            age = began - aim[2]
            if age < 0:
                pass  # the pointer is still on its way
            elif age < TARGET_SECONDS:
                ring = ring or Layer()
                image = target(age, scale)
                ring.draw(image, aim[0] - image.width // 2, aim[1] - image.height // 2)
            else:
                if ring:
                    ring.hide()
                aim = None
        if drawing and own_hand:
            now = next((m.drawing for m in marks if m.drawing.began + m.drawing.seconds > began), None)
            if not now:
                own_hand.go(*own_hand.at(began), began, stays=1.0)
                drawing = None
            elif began >= now.began:
                own_hand.start = own_hand.goal = now.tip(began)
                own_hand.began, own_hand.seconds = began, 0.0
            elif own_hand.goal != now.tip(began):
                own_hand.go(*now.tip(began), began)
                own_hand.seconds = max(now.began - began, 0.01)
        if own_hand:
            light = own_hand.light(began)
            if light:
                x, y = own_hand.at(began)
                pointer.draw(arrow, x - tip, y - tip, 255 * light)
            else:
                pointer.hide()
                own_hand = None
        if marks and began - checked > 0.3:
            checked = began
            for mark in marks:
                mark.check(desktop, began)
        for mark in marks:
            mark.draw(began)
            if began > mark.until + 0.3:
                mark.layer.close()
        marks = [m for m in marks if began <= m.until + 0.3]
        moving = own_hand and not own_hand.arrived(began) or drawing
        time.sleep(max((FRAME / 3 if moving else FRAME) - (time.monotonic() - began), 0.004))


class Overlay:
    """The app's side. Nothing starts until there is something to draw; a failure only means no drawing."""

    def __init__(self):
        self.lock, self.process, self.pipe, self.before = threading.Lock(), None, None, None
        self.captured = False
        self.steps, self.marked, self.turn = 0, 0.0, 0  # turn: changes when the drawings so far no longer count

    def _send(self, *order):
        if os.name != "nt":
            return False
        with self.lock:
            try:
                if not self.process or not self.process.is_alive():
                    context = multiprocessing.get_context("spawn")
                    self.pipe, child = context.Pipe()
                    self.process = context.Process(target=serve, args=(child, self.captured), daemon=True)
                    self.process.start()
                    child.close()
                self.pipe.send(order)
                return True
            except OSError:
                return False

    def capture(self, on):
        """Whether captures and streams show the drawings."""
        if on != self.captured:
            self.captured = on
            if self.process:
                self._send("capture", on, False)

    @contextmanager
    def unseen(self):
        """The model never sees them: they would cover what it looks at."""
        hide = self.captured and self.process and self.process.is_alive()
        if hide:
            while self.pipe.poll():
                self.pipe.recv()
            if self._send("capture", False, True) and self.pipe.poll(1):
                self.pipe.recv()
                time.sleep(0.04)  # the next time Windows paints the screen
        try:
            yield
        finally:
            if hide:
                self._send("capture", self.captured, False)

    def show(self, turn, level, text):
        """turn is empty to hide the companion."""
        now = {"turn": turn, "level": level, "text": text[-TEXT * 3:]}
        if now != self.before and (turn or self.before):
            self.before = now if turn else None
            self._send("state", now)

    def target(self, x, y):
        """Sends Argos' pointer there and waits until it arrives, so that what happens is seen to come from it."""
        while self.pipe and self.pipe.poll():
            self.pipe.recv()  # an answer that came too late for its own wait
        if not self._send("target", x, y) or not self.pipe:
            return
        try:
            if self.pipe.poll(3):  # the first time, its process has to start
                time.sleep(self.pipe.recv())
        except (EOFError, OSError):
            pass

    def mark(self, spec, numbered=True):
        """spec: a drawing as guide.py describes it."""
        now = time.monotonic()
        if now > self.marked + MARK_SECONDS:
            self.steps = 0
        self.steps, self.marked = self.steps + 1, now
        if self.steps > MARKS and numbered:
            raise ValueError("There are too many drawings: clear them first")
        if not self._send("mark", {**spec, "number": self.steps if numbered else 0}):
            raise OSError("The screen cannot be drawn on")
        return self.steps

    def dim(self):
        self._send("dim")

    def linger(self):
        self._send("linger", LINGERS)

    def wipe(self):
        """Removes the drawings; what is being explained goes on."""
        self.steps = 0
        if self.process:
            self._send("clear")

    def clear(self):
        self.turn += 1
        self.wipe()

    def close(self):
        with self.lock:
            process, pipe, self.process, self.pipe = self.process, self.pipe, None, None
        if pipe:
            pipe.close()
        if process:
            process.join(3)
            if process.is_alive():
                process.kill()
