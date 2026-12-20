"""Figures that move, made of particles: rounded bars joined like a skeleton. Each one hangs from another and swings
around the place where it begins. The windows only turn the bones; what they look like is decided here."""
import json
import math
import random

POINTS, PARTS = 3600, 32
AXES = {"x": 0, "y": 1, "z": 2}
ANIMALS = ("dog", "cat", "horse", "elephant", "bird", "fish", "butterfly", "person")
ACTIONS = ("walk", "run", "jump", "stand", "wave", "dance")


def _bar(name, start, end, size, size_to=None, on="", wide=1, swing=0, phase=0, rest=0, rate=1, turn="z"):
    return {"name": name, "from": start, "to": end, "size": size, "size_to": size if size_to is None else size_to, "on": on,
            "wide": wide, "swing": swing, "phase": phase, "rest": rest, "rate": rate, "turn": turn}


def _gait(action):
    """How much the legs swing, how much they bend, the moment of each one and how the body moves."""
    return {"walk": (26, 24, (0, .25, .5, .75), {"speed": 1.0, "bob": .012}),
            "run": (44, 40, (0, .5, .12, .62), {"speed": 2.1, "hop": .07}),
            "jump": (30, 34, (0, .5, 0, .5), {"speed": .9, "hop": .34}),
            }.get(action, (0, 0, (0, 0, 0, 0), {"speed": .6, "bob": .006}))


def _beast(action, leg=.36, long=.40, fat=.20, neck=(.22, .24), head=.15, snout=(.17, -.05, .075), ear="floppy", tail=(-.32, .28, .045),
           thin=.07, trunk=False):
    swing, bend, moments, move = _gait(action)
    hips = -.12 + leg * .35
    chest = (long, hips + .10, 0)
    top = (chest[0] + neck[0], chest[1] + neck[1], 0)
    still = action not in ("walk", "run", "jump")
    bars = [_bar("body", (-long, hips + .07, 0), chest, fat * .9, fat * 1.08, swing=5 if action == "run" else 8 if action == "jump" else 0, phase=.2),
            _bar("neck", (chest[0] - .02, chest[1] + .04, 0), top, fat * .68, head * .78, "body", swing=7 if still else 5, phase=.1, rate=1 if still else 2),
            _bar("head", top, (top[0] + head * .5, top[1] + .02, 0), head, head * .92, "neck", swing=6 if still else 4, phase=.35)]
    nose = (top[0] + head * .8, top[1] - .03, 0)
    if trunk:
        at = nose
        for n in range(4):
            to = (at[0] + .085 - n * .03, at[1] - .16, 0)
            bars.append(_bar(f"trunk{n}", at, to, .075 - n * .012, .063 - n * .012, f"trunk{n - 1}" if n else "head", swing=13, phase=.12 * n))
            at = to
    else:
        bars.append(_bar("snout", nose, (nose[0] + snout[0], nose[1] + snout[1], 0), snout[2] * 1.25, snout[2], "head"))
    for side in (-1, 1):
        base = (top[0] - head * .1, top[1] + head * .72, side * head * .62)
        if ear == "floppy":
            bars.append(_bar(f"ear{side}", base, (base[0] - .09, base[1] - .22, side * head * 1.15), .05, .06, "head", swing=12, rate=2, turn="x", rest=side * 4))
        elif ear == "big":
            bars.append(_bar(f"ear{side}", (base[0] - .08, base[1] - .08, base[2]), (base[0] - .26, base[1] - .20, side * .34), .05, .05, "head", 3.2, 14, turn="y"))
        else:
            bars.append(_bar(f"ear{side}", base, (base[0] - .02, base[1] + .14, side * head * .75), .05, .015, "head", swing=4))
    end = (-long - fat * .7 + tail[0], hips + .12 + tail[1], 0)
    middle = (-long - fat * .7 + tail[0] * .5, hips + .12 + tail[1] * .42, 0)
    bars += [_bar("tail", (-long - fat * .55, hips + .14, 0), middle, tail[2] * 1.2, tail[2], "body", swing=20, turn="x" if still else "z", rate=3 if still else 2),
             _bar("tip", middle, end, tail[2], tail[2] * .5, "tail", swing=24, phase=-.15, rate=3 if still else 2)]
    for name, x, z, moment in (("hind-left", -long + .04, -1, moments[0]), ("front-left", long - .06, -1, moments[1]),
                               ("hind-right", -long + .04, 1, moments[2]), ("front-right", long - .06, 1, moments[3])):
        hip, knee, foot = (x, hips, z * fat * .62), (x + .02, hips - leg, z * fat * .68), (x, hips - leg * 2, z * fat * .68)
        bars += [_bar(name, hip, knee, thin * 1.5, thin, "body", swing=swing, phase=moment),
                 _bar(name + "-shin", knee, foot, thin * .95, thin * .75, name, swing=-bend, rest=-bend, phase=moment + .25),
                 _bar(name + "-foot", foot, (foot[0] + thin * 1.3, foot[1] - .01, foot[2]), thin * .85, thin * .75, name + "-shin")]
    return bars, {**move, "view": .42}


def _person(action):
    swing, bend, moments, move = _gait(action)
    facing = action in ("wave", "dance", "stand")
    bars = [_bar("hips", (0, -.06, 0), (0, .02, 0), .13, .13, swing=6 if action == "dance" else 0, turn="x", wide=1.1),
            _bar("chest", (0, .04, 0), (.02, .36, 0), .13, .17, "hips", swing=9 if action == "dance" else 2, phase=.5, turn="x" if action == "dance" else "z",
                 rest=-9 if action == "run" else 0),
            _bar("neck", (.02, .44, 0), (.03, .58, 0), .06, .06, "chest"),
            _bar("head", (.04, .70, 0), (.05, .76, 0), .145, .14, "neck", swing=6, phase=.25, turn="x" if facing else "z")]
    for name, side, moment in (("left", -1, 0), ("right", 1, .5)):
        hip, knee, foot = (0, -.10, side * .10), (.01, -.46, side * .11), (0, -.82, side * .11)
        step = {"dance": 14}.get(action, swing)
        bars += [_bar(name + "-leg", hip, knee, .085, .062, "hips", swing=step, phase=moment, turn="x" if action == "dance" else "z"),
                 _bar(name + "-shin", knee, foot, .06, .045, name + "-leg", swing=-bend, rest=-bend, phase=moment + .25),
                 _bar(name + "-foot", foot, (.13, -.85, side * .11), .045, .04, name + "-shin")]
        shoulder, elbow, hand = (.02, .38, side * .20), (.01, .12, side * .25), (.03, -.13, side * .26)
        up = action == "wave" and side == 1 or action == "dance"
        arm = {"turn": "x", "rest": -side * 130, "swing": 12 if action == "wave" else 22, "phase": 0} if up else \
            {"swing": step * .9, "phase": moment + .5}
        fore = {"turn": "x", "rest": -side * 25, "swing": 30, "rate": 2} if up else {"swing": 8, "rest": 55 if action == "run" else 16}
        bars += [_bar(name + "-arm", shoulder, elbow, .06, .048, "chest", **arm),
                 _bar(name + "-forearm", elbow, hand, .046, .036, name + "-arm", **fore),
                 _bar(name + "-hand", hand, (hand[0] + .01, hand[1] - .05, hand[2]), .045, .04, name + "-forearm")]
    if action == "dance":
        move = {"speed": 1.0, "hop": .05}
    return bars, {**move, "view": 1.45 if facing else .5}


def _bird(action):
    bars = [_bar("body", (-.28, 0, 0), (.22, .06, 0), .11, .15), _bar("head", (.34, .16, 0), (.40, .17, 0), .12, .11, "body", swing=4),
            _bar("beak", (.50, .16, 0), (.66, .13, 0), .05, .012, "head"),
            _bar("tail", (-.34, 0, 0), (-.68, .05, 0), .045, .03, "body", 1, 8, .3), _bar("tail2", (-.34, 0, .05), (-.64, .03, .14), .04, .03, "body", 1, 8, .3),
            _bar("tail3", (-.34, 0, -.05), (-.64, .03, -.14), .04, .03, "body", 1, 8, .3)]
    for side in (-1, 1):
        bars += [_bar(f"wing{side}", (0, .08, side * .10), (-.02, .12, side * .50), .05, .04, "body", 4, -side * 38, turn="x"),
                 _bar(f"feather{side}", (-.02, .12, side * .50), (-.16, .10, side * .92), .035, .015, f"wing{side}", 4.4, -side * 34, -.16, turn="x")]
    return bars, {"speed": 2.2 if action == "run" else 1.4, "bob": 0, "float": .05, "view": .85}


def _fish(action):
    bars = [_bar("head", (.50, 0, 0), (.22, 0, 0), .12, .18, wide=1.35, swing=6, turn="y"),
            _bar("middle", (.22, 0, 0), (-.16, 0, 0), .18, .14, "head", 1.45, 10, -.12, turn="y"),
            _bar("back", (-.16, 0, 0), (-.48, 0, 0), .14, .05, "middle", 1.35, 18, -.26, turn="y"),
            _bar("fin-up", (-.48, 0, 0), (-.78, .24, 0), .05, .045, "back", 1.6, 26, -.4, turn="y"),
            _bar("fin-down", (-.48, 0, 0), (-.78, -.24, 0), .05, .045, "back", 1.6, 26, -.4, turn="y"),
            _bar("crest", (.16, .24, 0), (-.16, .34, 0), .04, .025, "middle", 1.8)]
    bars += [_bar(f"side{side}", (.18, -.08, side * .15), (.02, -.20, side * .38), .035, .03, "head", 2.2, side * 24, turn="x", rate=2) for side in (-1, 1)]
    return bars, {"speed": 1.8 if action == "run" else .9, "float": .04, "view": .35}


def _butterfly(action):
    bars = [_bar("body", (-.30, 0, 0), (.22, 0, 0), .035, .05), _bar("head", (.29, .01, 0), (.31, .01, 0), .06, .06, "body")]
    for side in (-1, 1):
        bars += [_bar(f"feeler{side}", (.34, .04, side * .02), (.56, .16, side * .14), .012, .012, "head", swing=5),
                 _bar(f"wing{side}", (.06, .02, side * .05), (.24, .02, side * .72), .03, .05, "body", 6.5, -side * 46, turn="x"),
                 _bar(f"low{side}", (-.10, .02, side * .05), (-.30, .02, side * .50), .03, .045, "body", 5, -side * 42, -.07, turn="x")]
    return bars, {"speed": 1.5, "float": .06, "view": -1.25, "tip": 50}


def ready_made(name, action):
    beasts = {"dog": {}, "cat": {"fat": .155, "leg": .31, "neck": (.14, .20), "head": .145, "snout": (.07, -.02, .06), "ear": "up",
                                 "tail": (-.34, .46, .034), "thin": .05},
              "horse": {"leg": .42, "long": .42, "fat": .20, "neck": (.26, .40), "head": .11, "snout": (.26, -.14, .075), "ear": "up",
                        "tail": (-.22, -.34, .055), "thin": .052},
              "elephant": {"leg": .28, "long": .36, "fat": .30, "neck": (.36, .16), "head": .21, "ear": "big", "tail": (-.14, -.28, .022),
                           "thin": .10, "trunk": True}}
    if name in beasts:
        return _beast(action, **beasts[name])
    return {"bird": _bird, "fish": _fish, "butterfly": _butterfly, "person": _person}[name](action)


# -- what the model draws ---------------------------------------------------------
def _number(value, low, high, what):
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} has to be a number") from None
    if not math.isfinite(value):
        raise ValueError(f"{what} has to be a number")
    return min(max(value, low), high)


def read_parts(parts):
    """The bars the model sends, checked one by one."""
    if isinstance(parts, str):
        try:
            parts = json.loads(parts)
        except ValueError:
            raise ValueError("parts is not valid JSON") from None
    if not isinstance(parts, list) or not 1 <= len(parts) <= PARTS or not all(isinstance(p, dict) for p in parts):
        raise ValueError(f"parts has to be a list of 1 to {PARTS} objects")
    bars, names = [], {""}
    for number, part in enumerate(parts):
        name = str(part.get("name") or number)
        ends = []
        for key in ("from", "to"):
            at = part.get(key)
            if not isinstance(at, (list, tuple)) or len(at) not in (2, 3):
                raise ValueError(f"{name}: {key} has to be [x, y, z]")
            ends.append(tuple(_number(v, -1.2, 1.2, f"{name}: {key}") for v in (*at, 0)[:3]))
        on, turn = str(part.get("on") or ""), str(part.get("turn") or "z")
        if on not in names:
            raise ValueError(f"{name}: it hangs from {on}, which has to be in the list before it")
        if name in names:
            raise ValueError(f"{name}: the name is repeated")
        if turn not in AXES:
            raise ValueError(f"{name}: turn has to be x, y or z")
        names.add(name)
        size = _number(part.get("size", .08), .008, .6, f"{name}: size")
        numbers = {key: _number(part.get(key, value), low, high, f"{name}: {key}") for key, value, low, high in (
            ("size_to", size, .008, .6), ("wide", 1, .2, 8), ("swing", 0, -180, 180), ("phase", 0, -10, 10), ("rest", 0, -360, 360), ("rate", 1, 0, 8))}
        bars.append(_bar(name, *ends, size, on=on, turn=turn, **numbers))
    return bars


# -- from bars to particles ---------------------------------------------------------
def _sub(a, b): return [x - y for x, y in zip(a, b)]
def _dot(a, b): return sum(x * y for x, y in zip(a, b))
def _unit(a): return [x / (math.hypot(*a) or 1) for x in a]
def _cross(a, b): return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _inside(point, bar):
    along = _sub(bar["to"], bar["from"])
    k = min(max(_dot(_sub(point, bar["from"]), along) / (_dot(along, along) or 1), 0), 1)
    near = [a + b * k for a, b in zip(bar["from"], along)]
    return math.dist(point, near) < (bar["size"] + (bar["size_to"] - bar["size"]) * k) * .93


def build(bars, speed=1.0, bob=0.0, hop=0.0, float=0.0, view=0.4, tip=0.0):
    """What a window needs to draw it: each point with its bone, and how each bone turns. There y grows downwards."""
    chance = random.Random(5)
    weights = []
    for bar in bars:
        long, size = math.dist(bar["from"], bar["to"]), (bar["size"] + bar["size_to"]) / 2
        weights.append((long + size) * size * (1 + bar["wide"]) / 2)
    total = sum(weights)
    weights = [max(w / total, .012) for w in weights]
    solid = [bar for bar in bars if bar["wide"] <= 1.5]
    points, tries = [], 0
    for index in chance.choices(range(len(bars)), weights, k=POINTS * 4):
        if len(points) >= POINTS:
            break
        tries += 1
        bar = bars[index]
        start, along = bar["from"], _sub(bar["to"], bar["from"])
        long = math.hypot(*along)
        ahead = _unit(along) if long > 1e-6 else [1, 0, 0]
        # A wide bar is wide forwards, like a wing, or upwards when it already goes forwards, like a fish
        side = [0, 1, 0] if abs(ahead[0]) > .75 else [1, 0, 0]
        side = _unit(_sub(side, [v * _dot(side, ahead) for v in ahead]))
        other = _cross(ahead, side)
        turn, big = chance.uniform(0, math.tau), bar["size"] + bar["size_to"]
        # On the tube or on one of the round ends
        if chance.random() * (long + big * .7) < long:
            k, lean = chance.random(), 0.0
        else:
            k = 1 if chance.random() * big < bar["size_to"] else 0
            lean = math.asin(chance.random()) * (1 if k else -1)
        size = bar["size"] + (bar["size_to"] - bar["size"]) * k
        a, b, c = math.cos(turn) * math.cos(lean), math.sin(turn) * math.cos(lean), math.sin(lean)
        at = [start[n] + along[n] * k + size * (side[n] * a * bar["wide"] + other[n] * b + ahead[n] * c) for n in range(3)]
        if tries < POINTS * 3 and any(other is not bar and _inside(at, other) for other in solid):
            continue
        out = _unit([side[n] * a / bar["wide"] + other[n] * b + ahead[n] * c for n in range(3)])
        points.append((index + 1, at[0], -at[1], at[2], out[0], -out[1], out[2]))
    points.sort(key=lambda p: p[0])
    # In the middle and as big as it fits
    sides = [(min(p[n] for p in points), max(p[n] for p in points)) for n in (1, 2, 3)]
    middle = [(low + high) / 2 for low, high in sides]
    fit = min(1.84 / max(*(high - low for low, high in sides), 1e-6), 3)
    points = [(p[0], *((p[n + 1] - middle[n]) * fit for n in range(3)), *p[4:]) for p in points]
    numbers = {bar["name"]: n + 1 for n, bar in enumerate(bars)}
    # The first bone is the whole figure, turned towards the user. Each one: the bone it hangs from, where, axis, rest, swing, phase, rate
    bones = [[-1, 0, 0, 0, 1, round(view, 4), 0, 0, 0]]
    for bar in bars:
        sign = 1 if bar["turn"] == "y" else -1  # y is upside down
        bones.append([numbers.get(bar["on"], 0), *(round((v - m) * fit, 4) for v, m in zip((bar["from"][0], -bar["from"][1], bar["from"][2]), middle)), AXES[bar["turn"]],
                      round(sign * math.radians(bar["rest"]), 4), round(sign * math.radians(bar["swing"]), 4), bar["phase"], bar["rate"]])
    return {"points": [round(v, 3) for p in points for v in p], "bones": bones, "speed": speed, "bob": bob, "hop": hop, "float": float,
            "tip": round(math.radians(tip), 4)}


def make(name="", action="walk", parts=None, speed=1.0):
    if parts:
        return build(read_parts(parts), speed=_number(speed, .05, 5, "speed"))
    bars, move = ready_made(name, action)
    return build(bars, **{**move, "speed": move["speed"] * _number(speed, .2, 4, "speed")})
