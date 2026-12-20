"""What Argos draws by hand over the screen: circles, boxes, arrows, underlines, crosses and free lines.

Each drawing is a few strokes in desktop pixels. It is painted once and uncovered little by little along
the stroke, so it looks like somebody drawing and costs almost nothing."""
import math
import textwrap

SHAPES = ("circle", "box", "arrow", "underline", "cross", "draw")
GOLD = (255, 184, 76)
SPEED, QUICK, SLOW = 1700, 0.3, 0.75  # pixels a second, and the least and the most a stroke takes
LETTERS = 44  # of each line of a label


def _ellipse(box, scale):
    """One turn and a bit more, a little open, as a person does it. Squarer than an ellipse: it has to go around
    the corners of what it surrounds."""
    left, top, width, height = box
    x, y = left + width / 2, top + height / 2
    across, down = width / 2 * 1.12 + 13 * scale, height / 2 * 1.2 + 11 * scale
    points = []
    for n in range(81):
        k = n / 80
        a, grow = math.radians(-125 + 400 * k), 0.97 + 0.07 * k
        c, s = math.cos(a), math.sin(a)
        points.append((x + math.copysign(abs(c) ** 0.8, c) * across * grow, y + math.copysign(abs(s) ** 0.8, s) * down * grow))
    return [points]


def _frame(box, scale):
    pad, r = 7 * scale, 8 * scale
    left, top, right, bottom = box[0] - pad, box[1] - pad, box[0] + box[2] + pad, box[1] + box[3] + pad
    points = []
    for x, y, start in ((right - r, top + r, -90), (right - r, bottom - r, 0), (left + r, bottom - r, 90), (left + r, top + r, 180)):
        points += [(x + r * math.cos(math.radians(start + 15 * n)), y + r * math.sin(math.radians(start + 15 * n))) for n in range(7)]
    return [[*points, points[0]]]


def _edge(box, towards, pad):
    """Where the line from the middle of the box to a point leaves the box."""
    x, y = box[0] + box[2] / 2, box[1] + box[3] / 2
    dx, dy = towards[0] - x, towards[1] - y
    far = math.hypot(dx, dy) or 1
    reach = min((box[2] / 2 + pad) / abs(dx / far) if dx else math.inf, (box[3] / 2 + pad) / abs(dy / far) if dy else math.inf)
    return x + dx / far * min(reach, far), y + dy / far * min(reach, far)


def _arrow(box, source, monitor, scale):
    x, y = box[0] + box[2] / 2, box[1] + box[3] / 2
    if source:
        tail = _edge(source, (x, y), 6 * scale)
        tip = _edge(box, (source[0] + source[2] / 2, source[1] + source[3] / 2), 8 * scale)
    else:  # from the side where there is more room
        side = 1 if x < (monitor[0] + monitor[2]) / 2 else -1
        up = 1 if y < (monitor[1] + monitor[3]) / 2 else -1
        tip = _edge(box, (x + side * 100, y + up * 80), 8 * scale)
        tail = tip[0] + side * 120 * scale, tip[1] + up * 90 * scale
    dx, dy = tip[0] - tail[0], tip[1] - tail[1]
    middle = (tail[0] + tip[0]) / 2 + dy * 0.16, (tail[1] + tip[1]) / 2 - dx * 0.16
    shaft = [tuple((1 - k) ** 2 * a + 2 * k * (1 - k) * b + k * k * c for a, b, c in zip(tail, middle, tip))
             for k in (n / 30 for n in range(31))]
    angle = math.atan2(tip[1] - middle[1], tip[0] - middle[0])
    size = min(24 * scale, math.hypot(dx, dy) * 0.45)
    ends = [(tip[0] - size * math.cos(angle + turn), tip[1] - size * math.sin(angle + turn)) for turn in (0.5, -0.5)]
    return [shaft, [ends[0], tip, ends[1]]]


def _smooth(points):
    """A curve through every point."""
    out = [points[0]]
    for n in range(len(points) - 1):
        a, b, c, d = points[max(n - 1, 0)], points[n], points[n + 1], points[min(n + 2, len(points) - 1)]
        for step in range(1, 9):
            k = step / 8
            out.append(tuple(0.5 * (2 * q + (r - p) * k + (2 * p - 5 * q + 4 * r - s) * k * k + (3 * q - p - 3 * r + s) * k ** 3)
                             for p, q, r, s in zip(a, b, c, d)))
    return out


def strokes(mark, monitor, scale):
    """The lines of a drawing, each a list of points."""
    shape, box = mark["shape"], mark["box"]
    if shape == "draw":
        points = [tuple(map(float, p)) for p in mark["path"]]
        return [_smooth(points) if len(points) > 2 else points]
    if shape == "box":
        return _frame(box, scale)
    if shape == "arrow":
        return _arrow(box, mark.get("source"), monitor, scale)
    if shape == "underline":
        left, width, y = box[0] - 3 * scale, box[2] + 6 * scale, box[1] + box[3] + 5 * scale
        return [[(left + width * n / 24, y + math.sin(n / 24 * math.pi * 2) * 1.8 * scale) for n in range(25)]]
    if shape == "cross":
        left, top, right, bottom = box[0], box[1], box[0] + box[2], box[1] + box[3]
        return [[(left, top), (right, bottom)], [(right, top), (left, bottom)]]
    return _ellipse(box, scale)


def _length(line):
    return sum(math.dist(a, b) for a, b in zip(line, line[1:]))


def part(lines, k):
    """What is drawn when the share k of the whole length is done. Ends where the pen is."""
    left, out = sum(map(_length, lines)) * k, []
    for line in lines:
        done = [line[0]]
        for a, b in zip(line, line[1:]):
            step = math.dist(a, b)
            if step >= left:
                if step:
                    done.append((a[0] + (b[0] - a[0]) * left / step, a[1] + (b[1] - a[1]) * left / step))
                return [*out, done]
            left -= step
            done.append(b)
        out.append(done)
    return out


def _paint(pen, lines, move, width, fill):
    for line in lines:
        points = [move(p) for p in line]
        if len(points) > 1:
            pen.line(points, fill, max(round(width), 1), joint="curve")
        for x, y in (points[0], points[-1]):  # round ends
            pen.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill)


class Drawing:
    """One mark on its way to the screen: frame(now) is its picture and tip(now) where the pen is."""

    def __init__(self, mark, monitor, scale, font, began):
        from PIL import Image, ImageDraw, ImageFilter

        self.lines = strokes(mark, monitor, scale)
        self.began = began
        self.seconds = min(max(sum(map(_length, self.lines)) / (SPEED * scale), QUICK), SLOW * (2 if mark["shape"] == "draw" else 1))
        width, color = 4.5 * scale, tuple(mark.get("color") or GOLD)
        self.wide = width * 4
        xs, ys = [p[0] for line in self.lines for p in line], [p[1] for line in self.lines for p in line]
        edge = width * 2.5
        area = [min(xs) - edge, min(ys) - edge, max(xs) + edge, max(ys) + edge]
        label = self._label(mark, font, scale, color)
        if label:
            x, y, w, h = mark["box"]  # an underline is only its lower edge: the label must not cover the rest
            around = [min(area[0], x), min(area[1], y - 6 * scale), max(area[2], x + w), max(area[3], y + h)]
            place = self._beside(mark, around, label, monitor, scale)
            area = [min(area[0], place[0]), min(area[1], place[1]), max(area[2], place[0] + label.width), max(area[3], place[1] + label.height)]
        area = [max(area[0], monitor[0]), max(area[1], monitor[1]), min(area[2], monitor[2]), min(area[3], monitor[3])]
        self.left, self.top = math.floor(area[0]), math.floor(area[1])
        size = max(math.ceil(area[2]) - self.left, 1), max(math.ceil(area[3]) - self.top, 1)
        fine = 3 if size[0] * size[1] < 400_000 else 2 if size[0] * size[1] < 1_500_000 else 1  # smooth edges
        large = Image.new("L", (size[0] * fine, size[1] * fine), 0)
        _paint(ImageDraw.Draw(large), self.lines, lambda p: ((p[0] - self.left) * fine, (p[1] - self.top) * fine), width * fine, 255)
        line = large.resize(size, Image.LANCZOS) if fine > 1 else large
        # A dark edge first: it has to be seen over white pages too
        shade = line.filter(ImageFilter.GaussianBlur(2.2 * scale)).point(lambda v: min(int(v * 1.5), 165))
        self.picture = Image.new("RGBA", size, (8, 8, 14, 0))
        self.picture.putalpha(shade)
        solid = Image.new("RGBA", size, (*color, 0))
        solid.putalpha(line)
        self.picture.alpha_composite(solid)
        self.label = None
        if label:
            self.label = Image.new("RGBA", size, (0, 0, 0, 0))
            self.label.paste(label, (round(place[0]) - self.left, round(place[1]) - self.top))

    @staticmethod
    def _label(mark, font, scale, color):
        from PIL import Image, ImageDraw

        text = " ".join(str(mark.get("text") or "").split())
        if mark.get("number"):
            text = f"{mark['number']}  {text}".strip()
        if not text:
            return None
        rows, pad, tall = textwrap.wrap(text, LETTERS)[:4], int(11 * scale), int(21 * scale)
        width, height = int(max(font.getlength(row) for row in rows)) + 2 * pad, tall * len(rows) + int(9 * scale)
        image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        pen = ImageDraw.Draw(image)
        pen.rounded_rectangle((0, 0, width - 1, height - 1), min(height / 2, 14 * scale), (13, 14, 22, 242), (*color, 255), max(int(1.5 * scale), 1))
        for n, row in enumerate(rows):
            pen.text((pad, int(4.5 * scale) + tall * (n + 0.5)), row, (255, 244, 224, 255), font, anchor="lm")
        return image

    def _beside(self, mark, area, label, monitor, scale):
        """Where the label goes: over the drawing, or under it if there is no room. With an arrow, at its tail."""
        gap = 6 * scale
        if mark["shape"] == "arrow" and not mark.get("source"):
            tail, tip = self.lines[0][0], self.lines[0][-1]
            x, y = tail[0] - label.width / 2, tail[1] + gap if tail[1] > tip[1] else tail[1] - gap - label.height
        else:
            x, y = area[0] + gap, area[1] - label.height
            if y < monitor[1]:
                y = area[3]
        return (min(max(x, monitor[0]), max(monitor[2] - label.width, monitor[0])),
                min(max(y, monitor[1]), max(monitor[3] - label.height, monitor[1])))

    def progress(self, now):
        return min(max((now - self.began) / self.seconds, 0), 1)

    def tip(self, now):
        return part(self.lines, self._eased(now))[-1][-1]

    def _eased(self, now):
        k = self.progress(now)
        return k * (2 - k) if k < 1 else 1

    def frame(self, now):
        from PIL import Image, ImageChops, ImageDraw

        if self.progress(now) >= 1:
            image = self.picture.copy()
        else:
            seen = Image.new("L", self.picture.size, 0)
            _paint(ImageDraw.Draw(seen), part(self.lines, self._eased(now)), lambda p: (p[0] - self.left, p[1] - self.top), self.wide, 255)
            image = self.picture.copy()
            image.putalpha(ImageChops.multiply(image.getchannel("A"), seen))
        if self.label:
            label, light = self.label, min(self.progress(now) * 2, 1)
            if light < 1:
                label = label.copy()
                label.putalpha(label.getchannel("A").point(lambda v: int(v * light)))
            image.alpha_composite(label)
        return image
