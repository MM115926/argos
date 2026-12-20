"""What the orb of voice mode turns into: an emoji or a few letters, as a cloud of points."""
import functools
import math
import random
import re

POINTS, SIZE, DEEP = 3600, 300, 15
COLORS = {"red": "#ff4a4a", "orange": "#ff8c3c", "gold": "#ffc24a", "yellow": "#ffe14a", "green": "#4ade80", "cyan": "#40d8ff",
          "blue": "#4a8cff", "purple": "#9664ff", "pink": "#ff5c9e", "white": "#e6ecff"}
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u231A\u231B\u23E9-\u23FA\u2B50]")
JOINTS = re.compile("[\uFE0F\u200D\U0001F3FB-\U0001F3FF]")
FIGURE = re.compile(r"\b\d{1,2}:\d{2}\b|\b\d{1,4}(?:[.,]\d)?\s?(?:%|°C?)")


def of(sentence):
    """The shape that goes with a sentence: its emoji, or the time or the amount it says."""
    found = EMOJI.search(JOINTS.sub("", sentence)) or FIGURE.search(sentence)
    return found.group().replace(" ", "") if found else ""


def without_emoji(text):
    return " ".join(EMOJI.sub("", JOINTS.sub("", text)).split())


def _draw(text, name):
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype(name, SIZE)
    left, top, right, bottom = font.getbbox(text)
    image = Image.new("L", (max(right - left, 1), max(bottom - top, 1)))
    ImageDraw.Draw(image).text((-left, -top), text, font=font, fill=255)
    return image


def _heights(solid):
    """How far inside the drawing each pixel is, up to DEEP, and a blurred copy to know which way is out."""
    from PIL import Image, ImageChops, ImageFilter

    total, left = Image.new("L", solid.size), solid
    one = Image.new("L", solid.size, 255 // DEEP)
    for _ in range(DEEP):
        total = ImageChops.add(total, ImageChops.multiply(left, one))
        left = left.filter(ImageFilter.MinFilter(3))
    return total, total.filter(ImageFilter.GaussianBlur(3))


@functools.lru_cache(64)
def points(text):
    """A cloud in relief, inflated like a balloon: [x, y, z, nx, ny, nz] of each point, the last three where it faces.
    x and y go from -1 to 1 and z towards you is negative. Empty if no font can draw it."""
    from PIL import Image

    for name in ("seguisym.ttf", "seguiemj.ttf") if EMOJI.search(text) else ("seguisb.ttf", "segoeuib.ttf"):
        try:
            image = _draw(text, name)
            if image.getbbox() and image.tobytes() != _draw("\uFFFF", name).tobytes():
                break
        except OSError:
            continue
    else:
        return []
    wide, tall = image.width + 12, image.height + 12
    solid = Image.new("L", (wide, tall))
    solid.paste(image.point(lambda v: 255 * (v > 127)), (6, 6))
    height, soft = (part.tobytes() for part in _heights(solid))
    top = max(height)
    inside = [n for n, value in enumerate(height) if value]
    chance = random.Random(7)
    scale = min(1.2 / (wide / 2), 1 / (tall / 2))
    cloud = []
    # More of them near the border, which is where the form is read
    for n in chance.choices(inside, [1.6 - height[n] / top for n in inside], k=POINTS):
        y, x = divmod(n, wide)
        k = height[n] / top
        out_x, out_y = soft[n - 1] - soft[n + 1], soft[n - wide] - soft[n + wide]
        long, side = math.hypot(out_x, out_y) or 1.0, chance.choice((-1, -1, 1))
        lean, up = 1 - k, math.sqrt(1 - (1 - k) ** 2)
        normal = (out_x / long * lean, out_y / long * lean, side * max(up, 0.15))
        size = math.hypot(*normal)
        # A straight wall around it and a round lid on each face
        depth = side * (0.10 + 0.13 * up) if chance.random() < 0.8 or k > 0.4 else chance.uniform(-0.1, 0.1)
        cloud.append(((x + chance.random() - wide / 2) * scale, (y + chance.random() - tall / 2) * scale, depth,
                      *(v / size for v in normal)))
    # In order around the centre: from one face to another each point moves little
    cloud.sort(key=lambda at: math.atan2(at[1], at[0]))
    return [round(v, 3) for at in cloud for v in at]
