"""How the eyes, the bubble and their movement look. Geometry from docs/mockups/eyes-states.html, in Deck pixels (1280×800)."""
import math
import random
from dataclasses import astuple, dataclass

U = 12.8                                    # the mockup's cqw at 1280 pixels
INK, LINE, TEXT, DIM = (0.05, 0.03, 0.03), (0.23, 0.16, 0.14), (0.95, 0.92, 0.90), (0.70, 0.65, 0.62)
TEAR = (0.78, 0.92, 1.0)
# name: (upper part of the eye, lower part). No grey: grey means that there is no brain
COLOURS = {"red": ((0.96, 0.35, 0.16), (0.70, 0.20, 0.09)), "amber": ((1.0, 0.69, 0.13), (0.72, 0.46, 0.07)),
           "green": ((0.31, 0.85, 0.42), (0.16, 0.56, 0.26)), "blue": ((0.30, 0.76, 1.0), (0.13, 0.50, 0.72)),
           "violet": ((0.71, 0.48, 1.0), (0.47, 0.27, 0.74)), "pink": ((1.0, 0.44, 0.68), (0.72, 0.24, 0.45))}
BUBBLE_W, FONT, LEADING, PAD = 43 * U, 24, 34, 26
ICON = 22
KEY_ROW = 52                                 # room for the buttons under a question
SIDE, GAP = 4.5 * U, 13.4 * U               # bubble to the side of the screen, and to its top or bottom

# name: (column, row), each 0 for left/top, 0.5 for the middle, 1 for right/bottom
POSITIONS = {"top-left": (0, 0), "top": (0.5, 0), "top-right": (1, 0), "left": (0, 0.5), "center": (0.5, 0.5), "right": (1, 0.5),
             "bottom-left": (0, 1), "bottom": (0.5, 1), "bottom-right": (1, 1)}


def place(position: str, width: float, height: float, side: float, edge: float, screen: tuple[int, int], middle: float) -> tuple[float, float]:
    """Top left corner of a box: ``side`` and ``edge`` keep it off the screen's border, ``middle`` is its centre in the middle row."""
    column, row = POSITIONS[position]
    x = {0: side, 0.5: (screen[0] - width) / 2, 1: screen[0] - side - width}[column]
    y = {0: edge, 0.5: middle - height / 2, 1: screen[1] - edge - height}[row]
    return x, y


def eyes_box(p: "Pose", position: str, screen: tuple[int, int]) -> tuple[float, float]:
    return place(position, p.width, p.height, p.right, p.top, screen, 0.38 * screen[1])


def bubble_box(width: float, height: float, position: str, screen: tuple[int, int]) -> tuple[float, float]:
    """Below the eyes, or above them at the bottom of the screen."""
    x, y = place(position, width, height, SIDE, GAP, screen, 0)
    return x, 0.38 * screen[1] + 4.5 * U if POSITIONS[position][1] == 0.5 else y


@dataclass
class Pose:
    """One pose of the face. The two eyes are given by their left edge, width and height, relative to the face box."""
    top: float
    right: float
    width: float
    height: float
    left_x: float
    right_x: float
    eye_w: float
    left_h: float
    right_h: float
    curve: float = 0.22
    down: float = 0.0           # the eyes moved down, as a share of the box
    # lids: how much of each eye is covered, from the top and from the bottom, at its outer and at its inner edge
    left_top_out: float = 0.0
    left_top_in: float = 0.0
    right_top_out: float = 0.0
    right_top_in: float = 0.0
    low_out: float = 0.0
    low_in: float = 0.0
    arch: float = 0.0           # 1 turns the eyes into happy arches
    fire: float = 0.0
    tears: float = 0.0

    def towards(self, other: "Pose", amount: float) -> "Pose":
        return Pose(*(a + (b - a) * amount for a, b in zip(astuple(self), astuple(other))))

    def rounded(self) -> tuple:
        """Equal for poses nobody can tell apart."""
        return tuple(round(value, 2) for value in astuple(self))


def pose(state: str, mood: str = "neutral") -> Pose:
    if state in ("idle", "offline"):
        h = 0.34 if state == "idle" else 0.14
        return Pose(2.6 * U, 3 * U, 7 * U, 3.8 * U, 0.08, 0.59, 0.33, h, h)
    p = Pose(4.2 * U, 4.5 * U, 13 * U, 7 * U, 0.08, 0.59, 0.33, 0.88, 0.88)
    if state == "listening":
        p.left_h = p.right_h = 1.0
        p.eye_w = 0.36
    elif state == "thinking":
        p.left_h = p.right_h = 0.46
        p.left_x, p.right_x = 0.19, 0.70
    elif state == "asking":
        p.left_h, p.right_h = 1.0, 0.62
    else:
        for name, value in MOODS.get(mood, {}).items():
            setattr(p, name, value)
    return p


def _lids(out: float, inside: float) -> dict:
    return {"left_top_out": out, "right_top_out": out, "left_top_in": inside, "right_top_in": inside}


MOODS = {
    "amused": {"left_h": 0.8, "right_h": 0.8, "curve": 0.3, "low_out": 0.3, "low_in": 0.42, **_lids(0.1, 0.1)},
    "doubtful": {"right_h": 0.8, "right_top_out": 0.5, "right_top_in": 0.38},
    "alarmed": {"left_h": 1.04, "right_h": 1.04, "eye_w": 0.28, "curve": 0.4},
    "smug": {"left_h": 0.92, "right_h": 0.92, "fire": 1.0, **_lids(0.04, 0.5)},
    "annoyed": {"left_h": 0.8, "right_h": 0.8, **_lids(0.52, 0.52)},
    "kind": {"left_h": 0.84, "right_h": 0.84, **_lids(0.46, 0.04)},
    "delighted": {"left_h": 0.95, "right_h": 0.95, "eye_w": 0.38, "curve": 0.5, "low_out": 0.3, "low_in": 0.3, "arch": 1.0},
    "crying": {"left_h": 0.74, "right_h": 0.74, "tears": 1.0, **_lids(0.5, 0.0)},
}


def glance(across: float, down: float) -> Pose:
    """The small resting eyes, opened for a look: -1 is left or up, 1 is right or down, 0 and 0 look straight at the player."""
    p = pose("idle")
    p.left_h, p.right_h = 0.72 - 0.12 * max(0, -across), 0.72 - 0.12 * max(0, across)     # the eye further away is smaller
    p.left_x, p.right_x, p.down = p.left_x + 0.15 * across, p.right_x + 0.15 * across, 0.18 * down
    for name, value in _lids(*(0.24 * max(0, down),) * 2).items():
        setattr(p, name, value)
    p.low_out = p.low_in = 0.18 * max(0, -down)
    return p


def look_in(position: str) -> Pose:
    """Wide open and turned to the middle of the screen: the sign that a picture of the game is being taken."""
    column, row = POSITIONS[position]
    p = pose("answer")
    p.left_h = p.right_h = 1.1
    p.left_x, p.right_x, p.down = p.left_x + 0.08 * (1 - 2 * column), p.right_x + 0.08 * (1 - 2 * column), 0.12 * (1 - 2 * row)
    p.eye_w, p.curve = 0.38, 0.5
    return p


class Glances:
    """While nothing happens, a look at the game every now and then: from the corner or edge where the eyes are towards the middle of
    the screen, from the middle to any side, and sometimes at the player."""
    PAUSE_S, LOOK_S, AT_PLAYER = (9, 24), (1.0, 2.2), 0.25

    def __init__(self, chance=random) -> None:
        self._chance, self._next, self._until, self._pose = chance, None, 0.0, None

    def forget(self) -> None:
        """Something happens; the next look is a full pause away."""
        self._next, self._until = None, 0.0

    def at(self, now: float, position: str) -> Pose | None:
        """The look at this moment, or None while the eyes rest."""
        if self._next is None:
            self._next = now + self._chance.uniform(*self.PAUSE_S)
        if now >= self._next:
            column, row = POSITIONS[position]
            across, down = 1 - 2 * column, 1 - 2 * row
            if self._chance.random() < self.AT_PLAYER:
                across = down = 0
            elif not across and not down:
                across, down = self._chance.choice(((-1, 0), (1, 0), (0, -1), (0, 1)))
            self._pose = glance(across, down)
            self._until = now + self._chance.uniform(*self.LOOK_S)
            self._next = self._until + self._chance.uniform(*self.PAUSE_S)
        return self._pose if now < self._until else None


def _eye(canvas, x: float, y: float, w: float, h: float, r: float, lids: tuple) -> None:
    """Limit drawing to one eye. ``lids``: covered shares at the top left, top right, bottom right and bottom left."""
    canvas.rounded(x, y, w, h, r)
    canvas.clip()
    if any(lids):
        a, b, c, d = lids
        canvas.new_path()
        canvas.move_to(x, y + a * h)
        for px, py in ((x + w, y + b * h), (x + w, y + h - c * h), (x, y + h - d * h)):
            canvas.line_to(px, py)
        canvas.close_path()
        canvas.clip()


def _flames(canvas, x: float, y: float, w: float, colours: tuple, left: bool, size: float, now: float) -> None:
    """Tongues behind one eye, higher towards the outside, in the colour of the eyes with a hot core."""
    hot = tuple(0.45 * v + 0.55 * h for v, h in zip(colours[0], (1.0, 0.95, 0.75)))
    for colour, share, alpha in ((colours[1], 1.0, 0.9), (colours[0], 0.72, 0.95), (hot, 0.42, 0.95)):
        canvas.set_source_rgba(*colour, alpha)
        for i in range(5):
            outside = (4 - i if left else i) / 4
            flicker = 0.72 + 0.28 * math.sin(now * (9 + 1.7 * i) + 2.1 * i + left)
            height = size * share * (34 + 26 * outside) * flicker
            middle, half = x + w * (0.1 + 0.2 * i), w * 0.17 * (0.6 + 0.4 * share)
            sway = 5 * math.sin(now * 6 + i * 1.3) * share
            base = y + 46 - 30 * outside
            canvas.new_path()
            canvas.move_to(middle - half, base)
            canvas.curve_to(middle - half * 1.2, base - height * 0.5, middle + sway - 3, base - height * 0.6, middle + sway, base - height)
            canvas.curve_to(middle + sway + 3, base - height * 0.6, middle + half * 1.2, base - height * 0.5, middle + half, base)
            canvas.close_path()
            canvas.fill()


def _tears(canvas, x: float, y: float, w: float, h: float, amount: float, now: float, shift: float) -> None:
    """Drops that well up in the eye, run down and fade."""
    for i in range(3):
        way = (now * 0.75 + i / 3 + shift) % 1
        cx, cy, r = x + w * (0.3 + 0.2 * i), y + h * 0.55 + way * way * 92, 3.5 + 3.5 * min(1, way * 3)
        canvas.set_source_rgba(*TEAR, amount * min(1, way * 5, (1 - way) * 4))
        canvas.new_path()
        canvas.move_to(cx, cy - 2.4 * r)
        canvas.curve_to(cx + 0.4 * r, cy - 1.2 * r, cx + r, cy - 0.7 * r, cx + r, cy)
        canvas.arc(cx, cy, r, 0, math.pi)
        canvas.curve_to(cx - r, cy - 0.7 * r, cx - 0.4 * r, cy - 1.2 * r, cx, cy - 2.4 * r)
        canvas.close_path()
        canvas.fill()


def draw_eyes(canvas, p: Pose, position: str = "top-right", *, blink: bool = False, talk: float = 0.0, grey: bool = False,
              colour: str = "red", now: float = 0.0) -> None:
    """``now`` in seconds moves fire and tears."""
    x0, y0 = eyes_box(p, position, (canvas.width, canvas.height))
    colours = COLOURS[colour]
    if grey:
        colours = tuple((sum(c) / 3 * 0.8,) * 3 for c in colours)
    eyes = ((True, p.left_x, p.left_h, (p.left_top_out, p.left_top_in, p.low_in, p.low_out)),
            (False, p.right_x, p.right_h, (p.right_top_in, p.right_top_out, p.low_out, p.low_in)))
    for left, x, h, lids in eyes:
        w, h = p.eye_w * p.width, (0.09 if blink else h * (1 - 0.22 * talk)) * p.height
        x, y, r = x0 + x * p.width, y0 + (p.height - h) / 2 + p.down * p.height, p.eye_w * p.width * p.curve
        lids = (0,) * 4 if blink else lids
        if p.fire > 0.02:
            _flames(canvas, x, y, w, colours, left, p.fire, now)
        canvas.save()
        _eye(canvas, x - 4, y - 4, w + 8, h + 8, r + 4, lids)
        canvas.set_source_rgba(*INK, 0.55)
        canvas.paint()
        canvas.restore()
        canvas.save()
        _eye(canvas, x, y, w, h, r, lids)
        for part, top, size in ((colours[0], 0, 0.58), (colours[1], 0.58, 0.42)):
            canvas.set_source_rgba(*part, 1)
            canvas.rectangle(x, y + top * h, w, size * h + 1)
            canvas.fill()
        canvas.set_source_rgba(0, 0, 0, 0.16)
        for line in range(int(h) // 3 + 1):
            canvas.rectangle(x, y + 3 * line, w, 1)
        canvas.fill()
        canvas.restore()
        if p.arch > 0.02 and not blink:
            hole = 0.7 * h * p.arch
            canvas.rounded(x + 0.25 * w, y + h - hole, 0.5 * w, hole + 0.3 * w, 0.25 * w)
            canvas.set_operator(0)          # CLEAR: the whole picture is drawn as one transparent layer
            canvas.fill()
            canvas.set_operator(2)
        if p.tears > 0.02:
            _tears(canvas, x, y, w, h, p.tears, now, 0 if left else 0.17)


def wrap(text: str, width: float, measure) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        longer = f"{line} {word}".strip()
        if line and measure(longer) > width:
            lines.append(line)
            line = word
        else:
            line = longer
    return [*lines, line] if line else lines


def _key_width(canvas, key: str) -> float:
    return canvas.text_width(key.replace("⧉", "")) + (ICON if "⧉" in key else 0)


def _draw_key(canvas, x: float, y: float, key: str) -> None:
    """A button's name. SteamOS' font lacks the sign of the View button, so its two windows are drawn."""
    if key.startswith("⧉"):
        canvas.set_line_width(2)
        canvas.rectangle(x + 1, y - 17, 11, 11)
        canvas.stroke()
        canvas.rectangle(x + 6, y - 12, 11, 11)
        canvas.set_source_rgba(*INK, 1)
        canvas.fill_preserve()
        canvas.set_source_rgba(*TEXT, 1)
        canvas.stroke()
        x, key = x + ICON, key[1:]
    canvas.text(x, y, key)


def draw_bubble(canvas, heard: str, text: str, position: str = "top-right", keys: tuple = ()) -> None:
    canvas.set_font_size(FONT)
    lines = [(DIM, line) for line in wrap(heard, BUBBLE_W - 2 * PAD, canvas.text_width)]
    lines += [(TEXT, line) for line in wrap(text, BUBBLE_W - 2 * PAD, canvas.text_width)]
    if not lines:
        return
    row = [(key, meaning, _key_width(canvas, key) + 20, canvas.text_width(meaning)) for key, meaning in keys]
    h = len(lines) * LEADING + 2 * PAD - 10 + (KEY_ROW if row else 0)
    w = max([canvas.text_width(line) for _, line in lines] + [sum(k + m + 46 for *_, k, m in row)]) + 2 * PAD         # no wider than the text needs
    x, y = bubble_box(w, h, position, (canvas.width, canvas.height))
    canvas.rounded(x, y, w, h, 14)
    canvas.set_source_rgba(*INK, 0.9)
    canvas.fill_preserve()
    canvas.set_source_rgba(*LINE, 1)
    canvas.set_line_width(1.5)
    canvas.stroke()
    for i, (colour, line) in enumerate(lines):
        canvas.set_source_rgba(*colour, 1)
        canvas.text(x + PAD, y + PAD + FONT * 0.8 + i * LEADING, line)
    x, y = x + PAD, y + h - PAD - 30
    for key, meaning, key_w, meaning_w in row:
        canvas.rounded(x, y, key_w, 36, 7)
        canvas.set_source_rgba(*DIM, 1)
        canvas.set_line_width(1.5)
        canvas.stroke()
        canvas.set_source_rgba(*TEXT, 1)
        _draw_key(canvas, x + 10, y + 26, key)
        canvas.text(x + key_w + 12, y + 26, meaning)
        x += key_w + meaning_w + 46
