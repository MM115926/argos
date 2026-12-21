"""Explaining things on the screen: what to draw, over what, and at which words.

A whole explanation arrives in one call, so the voice never waits for the model between one step and the
next: each drawing starts when its sentence starts to sound."""
import re
import threading
import time
from ctypes import wintypes

from . import control, screen, sketch, uia
from .shapes import COLORS

STEPS, LETTERS = 12, 400
CLICK = 90  # seconds it waits for the user to click where it says
READ = 1.2, 17  # without voice: seconds each step stays alone, and letters read a second


class Places:
    """Turns what the model gives (a name, or pixels of a screenshot) into pixels of the desktop."""

    def __init__(self):
        self.monitors, self.listed = screen.monitors(), {}

    def _controls(self, window):
        if window not in self.listed:
            try:
                self.listed[window] = uia.controls(window, uia.CLICKABLE | {"Edit", "ComboBox"})
            except (OSError, ValueError):
                self.listed[window] = []
        return self.listed[window]

    def point(self, args, monitor):
        return control.real_point(self.monitors, monitor, int(args["x"]), int(args["y"]))

    def box(self, args, monitor):
        if args.get("name"):
            return tuple(uia.find(self._controls(uia.foreground()), str(args["name"]), args.get("amount") or None)["box"])
        if "x" not in args or "y" not in args:
            raise ValueError("Say where: the name of a control, or monitor, x and y")
        x, y = self.point(args, monitor)
        edges = self.monitors[monitor - 1]
        scale = max(max(edges[2] - edges[0], edges[3] - edges[1]) / screen.MAX_SIDE, 1)
        width, height = round(int(args.get("width") or 0) * scale), round(int(args.get("height") or 0) * scale)
        if not (width and height):
            return self.snap(x, y, edges)
        # x and y are the middle, as in a click: models give the same point for both. Kept on its monitor.
        width, height = min(width, edges[2] - edges[0]), min(height, edges[3] - edges[1])
        left = min(max(x - width // 2, edges[0]), edges[2] - width)
        top = min(max(y - height // 2, edges[1]), edges[3] - height)
        return left, top, width, height

    def snap(self, x, y, edges):
        """A bare point is meant for the control under it: the drawing goes around the whole of it."""
        best = None
        for item in self._controls(_window_at(x, y)):
            left, top, width, height = item["box"]
            if left - 4 <= x <= left + width + 4 and top - 4 <= y <= top + height + 4 \
                    and width * height < (edges[2] - edges[0]) * (edges[3] - edges[1]) / 12 \
                    and (best is None or width * height < best[2] * best[3]):
                best = tuple(item["box"])
        return best or (x - 14, y - 14, 28, 28)


def _window_at(x, y):
    user = control._user32()
    with control._real_pixels(user):
        return user.GetAncestor(user.WindowFromPoint(wintypes.POINT(x, y)), 2)


def _color(name):
    name = COLORS.get(str(name or "gold").strip().lower(), str(name).strip().lower())
    if not re.fullmatch(r"#[0-9a-f]{6}", name):
        raise ValueError(f"Unknown colour. Use one of these or #rrggbb: {', '.join(COLORS)}")
    return tuple(int(name[n:n + 2], 16) for n in (1, 3, 5))


def read(args):
    """The steps of a call, checked and with everything in its place: [(words, [marks], clear)]."""
    given = args.get("steps") or ([args] if args.get("name") or "x" in args or args.get("points") or args.get("say") else [])
    if not isinstance(given, list) or not all(isinstance(step, dict) for step in given):
        raise ValueError("steps must be a list of objects")
    if len(given) > STEPS:
        raise ValueError(f"At most {STEPS} steps in one call")
    places, steps = Places() if given else None, []
    for number, step in enumerate(given, 1):
        try:
            say, marks = " ".join(str(step.get("say") or "").split())[:LETTERS], []
            if step.get("name") or "x" in step or step.get("points"):
                marks.append(_mark(step, places, int(step.get("monitor") or args.get("monitor") or 1)))
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"Step {number}: {error}" if len(given) > 1 else str(error)) from None
        if say or not steps:
            steps.append((say, marks, step is not args and bool(step.get("clear"))))
        else:  # without words of its own it goes with the ones before
            steps[-1][1].extend(marks)
    return steps


def _mark(step, places, monitor):
    shape = str(step.get("shape") or ("draw" if step.get("points") else "circle")).lower()
    if shape not in sketch.SHAPES:
        raise ValueError(f"Unknown shape. Use one of these: {', '.join(sketch.SHAPES)}")
    mark = {"shape": shape, "text": str(step.get("text") or "")[:160], "color": _color(step.get("color"))}
    if shape == "draw":
        points = step.get("points")
        if not isinstance(points, list) or not 2 <= len(points) <= 200:
            raise ValueError("draw needs points: from 2 to 200 pairs [x, y]")
        path = [places.point({"x": p[0], "y": p[1]}, monitor) for p in points]
        xs, ys = [p[0] for p in path], [p[1] for p in path]
        return {**mark, "path": path, "box": (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))}
    mark["box"] = places.box(step, monitor)
    if shape == "arrow" and isinstance(step.get("from"), dict):
        mark["source"] = places.box(step["from"], int(step["from"].get("monitor") or monitor))
    return mark


def show(steps, overlay, narrator, stopped):
    """Draws the steps at the pace of the voice, or of somebody reading when it is silent. Returns whether they
    are being said."""
    if not any(say for say, _, _ in steps):
        for _, marks, _ in steps:
            for mark in marks:
                overlay.mark(mark)
        return False
    overlay.clear()
    turn = overlay.turn

    def cue(marks, clear, caption=""):
        if overlay.turn != turn:
            return  # it was silenced or something else is being shown
        if clear:
            overlay.wipe()
        elif marks:
            overlay.dim()
        for n, mark in enumerate(marks):
            overlay.mark({**mark, "text": mark["text"] or (caption if n == 0 else "")}, numbered=False)

    def ended(whole):
        if overlay.turn == turn:
            overlay.linger() if whole else overlay.clear()

    if narrator and narrator.tell([(say, lambda marks=marks, clear=clear: cue(marks, clear)) for say, marks, clear in steps], ended):
        return True

    def read_along():
        for say, marks, clear in steps:
            if stopped() or overlay.turn != turn:
                return
            cue(marks, clear, say)
            time.sleep(READ[0] + len(say) / READ[1])

    threading.Thread(target=read_along, daemon=True).start()
    return False


def clicked(box, stopped, seconds=CLICK):
    """Waits until the user clicks there with their own mouse. False if they do not."""
    user, pad, end = control._user32(), 12, time.monotonic() + seconds
    before = True  # a button that was already down is not a click on it
    while time.monotonic() < end and not stopped():
        down = bool(user.GetAsyncKeyState(1) & 0x8000)
        if down and not before:
            with control._real_pixels(user):
                x, y = control._cursor(user)
            if box[0] - pad <= x <= box[0] + box[2] + pad and box[1] - pad <= y <= box[1] + box[3] + pad:
                return True
        before = down
        time.sleep(0.015)
    return False
