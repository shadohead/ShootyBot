"""An icon for every accolade in ``match_awards``: a coloured badge with one bold shape.

They are drawn at 50 to 90 pixels in a picture that Discord shows at a third to
a half of its size. So each is a single idea, usually the joke in the title, in
thick shapes with little inside them.

The ground tells what kind of accolade it is. The shapes are drawn in
hundredths of the badge by a ``_Pen``, much larger than they end up, and shrunk
so that their edges are smooth. ``award_icon`` is safe on any thread.
"""

import cmath
import math
from functools import lru_cache
from typing import Callable, Dict, List, NamedTuple, Sequence, Tuple

Colour = Tuple[int, ...]
Point = Tuple[float, float]

FINER = 6                       # how much larger a shape is drawn than it ends up
INK = (255, 253, 247)
YELLOW, BROWN = (255, 211, 84), (84, 44, 0)
RED, SKY = (238, 78, 80), (128, 200, 255)
CUT = (0, 0, 0, 0)              # as a fill it takes away what is there, down to the ground


class _Family(NamedTuple):
    ground: Colour
    accent: Colour
    rim: Colour
    round: bool = False


RARE = _Family((201, 134, 12), BROWN, (255, 214, 110))
FIGHT = _Family((205, 56, 60), YELLOW, (246, 132, 130))
MOMENT = _Family((128, 78, 212), YELLOW, (184, 148, 248))
TEAM = _Family((26, 142, 84), YELLOW, (98, 208, 150))
STYLE = _Family((40, 118, 224), YELLOW, (124, 182, 255))
GUN = _Family((98, 112, 134), YELLOW, (166, 180, 202))
ROAST = _Family((228, 80, 150), YELLOW, (255, 168, 208))    # for the ones that tease
SQUAD = _Family((24, 32, 58), YELLOW, (246, 196, 74), round=True)


class _Pen:
    """Draws in hundredths of the badge: (0, 0) is its top left, (100, 100) its
    bottom right. Angles are in degrees, clockwise from the right."""

    def __init__(self, d, accent: Colour, place: Callable[[complex], complex], unit: float) -> None:
        self._d, self.accent, self._place, self._unit = d, accent, place, unit

    def at(self, x: float, y: float, turn: float = 0, scale: float = 1,
           mirror: bool = False) -> "_Pen":
        """A pen with its (0, 0) at this point, turned, resized, or left and right swapped."""
        place, middle, by = self._place, complex(x, y), cmath.rect(scale, math.radians(turn))
        return _Pen(self._d, self.accent, lambda z: place(
            middle + by * (-z.conjugate() if mirror else z)), self._unit * scale)

    def both(self, x: float, y: float) -> Tuple["_Pen", "_Pen"]:
        """For what is the same on the right and on the left of this point."""
        return self.at(x, y), self.at(x, y, mirror=True)

    def _points(self, points: Sequence[Point]) -> List[Point]:
        placed = [self._place(complex(x, y)) for x, y in points]
        return [(z.real, z.imag) for z in placed]

    def poly(self, *points: Point, fill: Colour = INK, soft: float = 0) -> None:
        """A shape with straight sides, grown by ``soft`` with round corners."""
        self._d.polygon(self._points(points), fill=fill)
        if soft:
            self.line(*points, points[0], width=2 * soft, fill=fill)

    def blob(self, *points: Point, fill: Colour = INK) -> None:
        """A shape that flows through the points. One given twice is a corner."""
        self._d.polygon(self._points(_flow(points, closed=True)), fill=fill)

    def line(self, *points: Point, width: float = 9, fill: Colour = INK) -> None:
        """With round ends and corners."""
        at, half = self._points(points), width * self._unit / 2
        for (x, y), (x2, y2) in zip(at, at[1:]):
            long = math.hypot(x2 - x, y2 - y)
            if long:
                dx, dy = (y - y2) / long * half, (x2 - x) / long * half
                self._d.polygon([(x + dx, y + dy), (x2 + dx, y2 + dy), (x2 - dx, y2 - dy),
                                 (x - dx, y - dy)], fill=fill)
        for x, y in at:
            self._d.ellipse((x - half, y - half, x + half, y + half), fill=fill)

    def curve(self, *points: Point, width: float = 9, fill: Colour = INK) -> None:
        self.line(*_flow(points, closed=False), width=width, fill=fill)

    def oval(self, x: float, y: float, rx: float, ry: float, fill: Colour = INK) -> None:
        self._d.polygon(self._points(_arc(x, y, rx, ry)), fill=fill)

    def dot(self, x: float, y: float, r: float, fill: Colour = INK) -> None:
        self.oval(x, y, r, r, fill)

    def arc(self, x: float, y: float, r: float, start: float = 0, end: float = 360,
            width: float = 9, fill: Colour = INK) -> None:
        """``r`` is to the middle of the line."""
        self.line(*_arc(x, y, r, r, start, end), width=width, fill=fill)

    def box(self, x: float, y: float, x2: float, y2: float, r: float = 3,
            fill: Colour = INK) -> None:
        corners = ((x2 - r, y2 - r, 0), (x + r, y2 - r, 90), (x + r, y + r, 180), (x2 - r, y + r, 270))
        self._d.polygon(self._points([point for cx, cy, turn in corners
                                      for point in _arc(cx, cy, r, r, turn, turn + 90)]), fill=fill)

    def star(self, x: float, y: float, r: float, tips: int = 5, inner: float = .45,
             fill: Colour = INK) -> None:
        self.poly(*[(x + far * math.sin(k * math.pi / tips), y - far * math.cos(k * math.pi / tips))
                    for k in range(2 * tips) for far in (r * inner if k % 2 else r,)], fill=fill)


def _arc(x: float, y: float, rx: float, ry: float, start: float = 0, end: float = 360) -> List[Point]:
    steps = max(4, round(abs(end - start) / 9))
    turns = [math.radians(start + (end - start) * k / steps) for k in range(steps + 1)]
    return [(x + rx * math.cos(t), y + ry * math.sin(t)) for t in turns]


def _flow(points: Sequence[Point], closed: bool, steps: int = 8) -> List[Point]:
    """A smooth curve through all of the points (Catmull-Rom)."""
    around = [points[-1], *points, *points[:2]] if closed else [points[0], *points, points[-1]]
    found = []
    for a, b, c, e in zip(around, around[1:], around[2:], around[3:]):
        for k in range(steps if b != c else 0):
            t = k / steps
            found.append(tuple(.5 * (2 * q + (r - p) * t + (2 * p - 5 * q + 4 * r - s) * t * t
                                     + (3 * q - p - 3 * r + s) * t ** 3)
                               for p, q, r, s in zip(a, b, c, e)))
    return found if closed else [*found, points[-1]]


_DRAWN: Dict[str, Tuple[_Family, Callable[[_Pen], None]]] = {}


def _icon(key: str, family: _Family):
    def keep(draw: Callable[[_Pen], None]) -> Callable[[_Pen], None]:
        _DRAWN[key] = family, draw
        return draw
    return keep


# ---------------------------------------------------------------------------
# Rare feats
# ---------------------------------------------------------------------------

@_icon("ace", RARE)
def _ace(p):
    """The ace of spades."""
    p = p.at(50, 50, 9)
    p.box(-23, -33, 23, 33, 7)
    p.poly((0, -22), (15, 1), (0, 12), (-15, 1), fill=p.accent)
    for x in (-8, 8):
        p.dot(x, 5, 8.5, p.accent)
    p.poly((0, 2), (7, 22), (-7, 22), fill=p.accent)


@_icon("knife", RARE)
def _knife(p):
    p = p.at(47, 53, 45, 1.12)
    p.blob((-9, 8), (-9, 8), (-9, -26), (-3, -40), (-3, -40), (9, -24), (10, 8), (10, 8))
    p.box(-16, 6, 16, 15, 4)
    p.box(-7, 17, 7, 38, 6, p.accent)


@_icon("ninja", RARE)
def _ninja(p):
    """A hood with nothing but eyes, and the knot of the headband."""
    p.poly((69, 36), (84, 24), (81, 38), soft=3)
    p.poly((69, 40), (86, 46), (77, 53), soft=3)
    p.oval(43, 52, 29, 31)
    p.box(19, 41, 67, 60, 9.5, CUT)
    p.poly((26, 45), (39, 51), (37, 57), (29, 55), fill=p.accent, soft=1)
    p.poly((60, 45), (47, 51), (49, 57), (57, 55), fill=p.accent, soft=1)


@_icon("clutch", RARE)
def _clutch(p):
    """It's in the genes."""
    p = p.at(50, 50, 24, .94)
    back, front = ([(side * 20 * math.sin(math.radians(y * 3.6)), y) for y in range(-34, 35, 2)]
                   for side in (-1, 1))
    for y, half in ((-28, 18), (-13, 12), (13, 12), (28, 18)):
        p.line((-half, y), (half, y), width=8, fill=p.accent)
    p.line(*back, width=10)
    p.line(*front[13:22], width=19, fill=CUT)
    p.line(*front, width=10)


@_icon("army", RARE)
def _army(p):
    """A helmet with a star on it."""
    p.line((26, 60), (40, 82), (60, 82), (74, 60), width=8)
    p.poly(*_arc(50, 54, 31, 36, 180, 360))
    p.box(12, 50, 88, 62, 5)
    p.star(50, 37, 13, fill=p.accent)


# ---------------------------------------------------------------------------
# Fights
# ---------------------------------------------------------------------------

@_icon("first_kills", FIGHT)
def _first_kills(p):
    """A boot, and a door that was in the way."""
    for y, turn, top, bottom in ((48, -13, -36, 1), (52, 13, -1, 36)):
        p.at(80, y, turn).box(-8, top, 8, bottom, 2, p.accent)
    boot = p.at(39, 48, -22, .88)
    for fat, fill in ((6, CUT), (0, INK)):
        boot.box(-22 - fat, 19, 37 + fat, 28 + fat, 2, fill)
        boot.blob((-22, -34), (-22, -34), (3, -34), (3, -34), (4, -12), (16, -7), (30 + fat, -5 - fat),
                  (36 + fat, 6), (34 + fat, 15), (34 + fat, 15), (-20, 15), (-20, 15), (-19, -8), fill=fill)
    boot.box(-22, 19, -4, 37, 2)


@_icon("openings", FIGHT)
def _openings(p):
    """The blue light of whoever gets there first."""
    p.box(20, 70, 80, 82, 4)
    p.box(31, 38, 69, 66, 3)
    p.poly(*_arc(50, 47, 19, 19, 180, 360))
    p.arc(50, 48, 9, 180, 270, 6, CUT)
    for x, y, x2, y2 in ((50, 12, 50, 18), (22, 22, 27, 27), (78, 22, 73, 27)):
        p.line((x, y), (x2, y2), fill=p.accent)


@_icon("trades", FIGHT)
def _trades(p):
    """Dark glasses, a suit and a tie."""
    p.poly((20, 84), (24, 66), (42, 58), (58, 58), (76, 66), (80, 84), soft=3)
    p.poly((38, 54), (62, 54), (50, 80), fill=CUT)
    p.poly((45, 60), (55, 60), (56, 76), (50, 84), (44, 76), fill=p.accent)
    p.oval(50, 34, 17, 21)
    for x in (41, 59):
        p.box(x - 8, 27, x + 8, 38, 4, CUT)
    p.line((32, 30), (68, 30), width=5, fill=CUT)


@_icon("last_alive", FIGHT)
def _last_alive(p):
    """Horns, a scowl and fangs."""
    for side in p.both(50, 50):
        side.blob((14, -12), (14, -12), (28, -18), (30, -38), (30, -38), (40, -18), (24, 2), (24, 2))
    p.blob((24, 40), (50, 30), (76, 40), (74, 64), (62, 84), (50, 86), (38, 84), (26, 64))
    for side in p.both(50, 50):
        side.poly((5, 6), (20, -3), (19, 8), (10, 11), fill=CUT, soft=1)
        side.poly((0, 19), (13, 19), (9, 28), (4, 22), (0, 22), fill=CUT, soft=1)


@_icon("doubles", FIGHT)
def _doubles(p):
    """Two warning signs."""
    for x, y, fill in ((31, 24, p.accent), (65, 38, INK)):
        sign = p.at(x, y)
        for spread, colour in ((9, CUT), (5, fill)):
            sign.poly((0, 0), (18, 36), (-18, 36), fill=colour, soft=spread)
        sign.line((0, 11), (0, 21), width=7, fill=CUT)
        sign.dot(0, 33, 4, CUT)


@_icon("multikills", FIGHT)
def _multikills(p):
    """A film reel."""
    p.box(46, 64, 88, 80, 2)
    p.dot(45, 48, 32)
    for k in range(5):
        turn = math.radians(72 * k - 90)
        p.dot(45 + 19 * math.cos(turn), 48 + 19 * math.sin(turn), 7.5, CUT)
    p.dot(45, 48, 4, p.accent)
    for x in (70, 80):
        p.box(x - 3, 69, x + 3, 75, 1, CUT)


@_icon("streak", FIGHT)
def _streak(p):
    p.blob((52, 10), (52, 10), (60, 30), (72, 40), (78, 60), (68, 80), (50, 88), (32, 80), (22, 62),
           (30, 42), (30, 42), (38, 50), (46, 34))
    p.blob((52, 48), (52, 48), (64, 64), (60, 78), (50, 82), (40, 78), (38, 66), fill=p.accent)


@_icon("victim", FIGHT)
def _victim(p):
    """A house in somebody's head."""
    p.blob((30, 86), (30, 86), (28, 70), (18, 54), (18, 36), (30, 20), (48, 14), (66, 19), (76, 34),
           (76, 46), (84, 58), (84, 58), (76, 62), (74, 74), (62, 75), (60, 86), (60, 86))
    p.poly((47, 24), (64, 42), (30, 42), fill=CUT, soft=2)
    p.box(34, 40, 60, 60, 1, CUT)
    p.box(43, 47, 51, 60, 1)


@_icon("giant", FIGHT)
def _giant(p):
    """The crown of the other team's best, broken."""
    for x, half in ((-1, p.at(43, 51, -8, .87)), (1, p.at(57, 53, 12, .87))):
        half.poly((x * 32, -18), (x * 17, -2), (0, -26), (6, -10), (-4, 4), (6, 14), (0, 28), (x * 27, 28),
                  soft=1)
        for tip in ((x * 32, -22), (x * 1.5, -30)):
            half.dot(*tip, 7, p.accent)


@_icon("damage", FIGHT)
def _damage(p):
    """On its cable, going through a wall."""
    for row, ends in enumerate(((63, 90), (63, 75, 90), (63, 90), (63, 75, 90))):
        for x, x2 in zip(ends, ends[1:]):
            p.box(x + 1, 14 + 19 * row, x2 - 2, 29 + 19 * row, 2, p.accent)
    p.dot(43, 58, 30, CUT)
    p.line((24, 14), (40, 50), width=8)
    p.dot(43, 58, 24)
    p.arc(43, 58, 13, 190, 260, 6, CUT)


@_icon("robin_hood", FIGHT)
def _robin_hood(p):
    p = p.at(46, 54, -45)
    p.curve((-4, -34), (12, -24), (18, 0), (12, 24), (-4, 34))
    p.line((-4, -34), (-16, 0), (-4, 34), width=5)
    p.line((-32, 0), (32, 0), width=8, fill=p.accent)
    p.poly((28, -10), (44, 0), (28, 10), fill=p.accent, soft=2)


@_icon("far", FIGHT)
def _far(p):
    """An eagle that has seen something."""
    p.blob((18, 86), (18, 86), (14, 58), (24, 30), (46, 16), (66, 24), (70, 40), (62, 56), (62, 56),
           (64, 84), (64, 84), (54, 74), (54, 74), (46, 88), (46, 88), (36, 76), (36, 76))
    p.blob((62, 26), (62, 26), (80, 30), (87, 44), (84, 62), (84, 62), (76, 52), (60, 50), (60, 50),
           fill=p.accent)
    p.poly((42, 32), (60, 40), (56, 45), (48, 43), fill=CUT, soft=1.5)


@_icon("early", FIGHT)
def _early(p):
    """The one that gets the worm."""
    p.poly((29, 51), (13, 38), (17, 58), soft=3)
    p.oval(43, 54, 22, 19)
    p.dot(56, 38, 15.5)
    p.poly((69, 30), (82, 39), (69, 45), fill=p.accent)
    p.dot(58, 35, 4, CUT)
    p.curve((28, 53), (38, 62), (50, 54), width=6, fill=CUT)
    for x in (37, 50):
        p.line((x, 71), (x, 83), width=7)
    p.curve((80, 43), (86, 52), (78, 61), (84, 72), width=7)


@_icon("denied", FIGHT)
def _denied(p):
    """Stop, says the hand."""
    p.poly(*_arc(50, 50, 38, 38, 22.5, 382.5)[::5], soft=2)
    for x, y in ((38, 37), (46, 30), (54, 30), (62, 36)):
        p.line((x, y), (x, 56), width=6.4, fill=CUT)
    p.box(34.8, 50, 65.2, 70, 8, CUT)
    p.line((38, 64), (28, 54), width=7, fill=CUT)


@_icon("blink", FIGHT)
def _blink(p):
    """Eyes shut at the wrong moment."""
    p = p.at(50, 50, 0, .9)
    p.curve((-28, -20), (0, -31), (28, -20), width=9, fill=p.accent)
    p.arc(0, -26, 36, 25, 155, 11)
    for turn in (38, 64, 90, 116, 142):
        p.at(0, -26, turn).line((36, 0), (53, 0), width=8.5)


@_icon("unarmoured", FIGHT)
def _unarmoured(p):
    """Down to the underwear."""
    p.box(18, 20, 82, 32, 3, p.accent)
    p.poly((20, 38), (80, 38), (87, 78), (57, 78), (50, 60), (43, 78), (13, 78), soft=2)
    for x, y in ((32, 50), (52, 47), (72, 52), (27, 68), (74, 69)):
        p.dot(x, y, 4.5, CUT)


@_icon("arena", FIGHT)
def _arena(p):
    """The door is right there."""
    p.box(27, 20, 75, 84, 0, p.accent)
    p.line((23, 84), (23, 16), (77, 16), (77, 84))
    p.poly((21, 18), (58, 28), (58, 94), (21, 84), fill=CUT)
    p.poly((20, 16), (52, 28), (52, 90), (20, 84), soft=1)
    p.dot(43, 60, 4.5, CUT)


@_icon("yoink", FIGHT)
def _yoink(p):
    """The claw."""
    p.dot(50, 65, 16, p.accent)
    p.line((50, 14), (50, 28), width=8)
    p.box(37, 25, 63, 38, 4)
    for side in p.both(50, 50):
        side.curve((8, -16), (28, -6), (30, 14), (14, 34), width=9)


@_icon("complicated", FIGHT)
def _complicated(p):
    """A pretzel."""
    rope = _flow(((33, 77), (43, 57), (57, 41), (68, 21), (85, 29), (84, 55), (68, 75), (50, 82), (32, 75),
                  (16, 55), (15, 29), (32, 21), (43, 41), (57, 57), (67, 77)), closed=False)
    p.line(*rope, width=11)
    p.line(*rope[97:104], width=19, fill=CUT)
    p.line(*rope[92:], width=11)


@_icon("kneecaps", FIGHT)
def _kneecaps(p):
    """That needs a plaster, or two."""
    p.line((23, 21), (66, 40), (49, 76), width=21)
    p.poly((42, 73), (58, 78), (80, 82), (80, 89), (39, 89), soft=1)
    for spread, fill in ((3, CUT), (0, p.accent)):
        for turn in (20, 110):
            p.at(66, 40, turn).box(-18 - spread, -5.5 - spread, 18 + spread, 5.5 + spread, 5, fill)


# ---------------------------------------------------------------------------
# Big moments
# ---------------------------------------------------------------------------

@_icon("overtime", MOMENT)
def _overtime(p):
    """A stopwatch with time added."""
    p.arc(50, 57, 27)
    p.box(39, 11, 61, 20, 3)
    p.box(46, 18, 54, 30, 1)
    p.line((76, 27), (80, 31))
    for x, y in ((12, 0), (0, 12)):
        p.line((50 - x, 57 - y), (50 + x, 57 + y), fill=p.accent)


@_icon("closer", MOMENT)
def _closer(p):
    """The chequered flag."""
    p.line((20, 15), (20, 86))
    wave = 0, 4, 3, -1, 1
    for column in range(4):
        for row in range(3):
            if (column + row) % 2 == 0:
                x, y = 27 + 15 * column, 15 + 15 * row
                p.poly((x, y + wave[column]), (x + 15, y + wave[column + 1]),
                       (x + 15, y + 15 + wave[column + 1]), (x, y + 15 + wave[column]))


@_icon("starter", MOMENT)
def _starter(p):
    """Lights out and away."""
    p.box(33, 12, 67, 88, 11)
    for y in (28, 50):
        p.dot(50, y, 8.5, CUT)
    p.dot(50, 72, 9.5, (30, 190, 96))
    for x in (16, 84):
        p.line((x - 4, 72), (x + 4, 72), fill=p.accent)


@_icon("second_wind", MOMENT)
def _second_wind(p):
    for y, end, r, turn, fill in ((34, 42, 10, -1, INK), (51, 71, 12, -1, p.accent), (68, 50, 9, 1, INK)):
        p.line((14, y), (end, y), fill=fill)
        p.arc(end, y + turn * r, r, -90 * turn, 120 * turn, fill=fill)


@_icon("pistols", MOMENT)
def _pistols(p):
    p.star(20, 38, 12, 8, .5, p.accent)
    p.box(34, 28, 87, 47, 3)
    p.poly((62, 47), (83, 47), (88, 78), (69, 78), soft=2)
    p.arc(57, 51, 11, 0, 180, 7)
    p.line((70, 34), (79, 34), width=5, fill=CUT)


@_icon("post_plant", MOMENT)
def _post_plant(p):
    """A bomb, planted."""
    p.curve((60, 25), (66, 16), (76, 20), width=7)
    p.star(79, 26, 11, 8, .5, p.accent)
    p.at(45, 42, 40).box(-9, -29, 9, -20, 2)
    p.dot(45, 42, 24)
    p.arc(45, 42, 14, 190, 255, 6, CUT)
    p.box(14, 55, 76, 70, 3, CUT)
    p.box(17, 59, 73, 70, 3, p.accent)
    p.poly((24, 72), (66, 72), (61, 88), (29, 88), fill=p.accent)


@_icon("attack", MOMENT)
def _attack(p):
    """A cannon at the gates."""
    p.at(44, 54, -28).poly((-26, -15), (30, -11), (30, 11), (-26, 15), soft=2)
    p.at(44, 54, -28).box(28, -15, 37, 15, 2)
    p.dot(42, 66, 24, CUT)
    p.arc(42, 66, 15, width=9)
    p.dot(42, 66, 5)
    p.dot(83, 20, 8, p.accent)


@_icon("defense", MOMENT)
def _defense(p):
    for y, ends in ((18, (14, 48, 86)), (41, (14, 30, 68, 86)), (64, (14, 48, 86))):
        for x, x2 in zip(ends, ends[1:]):
            p.box(x + 2, y, x2 - 2, y + 19, 2)


@_icon("last_second", MOMENT)
def _last_second(p):
    """The clock, the red wire and the blue wire."""
    p.curve((27, 40), (28, 18), (44, 14), (50, 34), width=8, fill=RED)
    p.curve((73, 40), (72, 18), (56, 14), (50, 34), width=8, fill=SKY)
    for x in (16, 39.5, 63):
        p.box(x, 36, x + 21, 88, 4)
    p.dot(50, 61, 24, CUT)
    p.dot(50, 61, 19, p.accent)
    p.line((50, 50), (50, 61), (58, 66), width=6, fill=CUT)


@_icon("haunting", MOMENT)
def _haunting(p):
    p = p.at(50, 50, 8)
    p.poly(*_arc(0, -8, 28, 28, 180, 360), (28, 34), (19, 25), (10, 34), (0, 25), (-10, 34), (-19, 25),
           (-28, 34), soft=2)
    for x in (-10, 12):
        p.oval(x, -9, 5, 7, CUT)
    p.oval(1, 9, 6, 7, CUT)


# ---------------------------------------------------------------------------
# For the team
# ---------------------------------------------------------------------------

@_icon("wingman", TEAM)
def _wingman(p):
    """A pilot's wings."""
    for side in p.both(50, 50):
        for x, y, x2, y2 in ((16, -10, 38, -16), (16, 3, 33, 1), (15, 16, 26, 17)):
            side.line((x, y), (x2, y2), width=11)
    p.poly((38, 34), (62, 34), (62, 54), (50, 70), (38, 54), fill=CUT, soft=6)
    p.poly((40, 36), (60, 36), (60, 53), (50, 67), (40, 53), fill=p.accent, soft=2)


@_icon("plants", TEAM)
def _plants(p):
    """A van in a hurry."""
    for x, y in ((16, 34), (12, 48), (16, 62)):
        p.line((x, y), (23, y), width=7, fill=p.accent)
    p.box(30, 26, 63, 68, 4)
    p.poly((69, 41), (77, 41), (88, 55), (88, 65), (69, 65), soft=3)
    p.poly((71, 44), (76, 44), (84, 54), (71, 54), fill=CUT)
    for x in (43, 75):
        p.dot(x, 70, 13, CUT)
        p.dot(x, 70, 9)


@_icon("defuses", TEAM)
def _defuses(p):
    """Scissors around the right wire."""
    p.curve((32, 13), (25, 32), (26, 50), (27, 68), (20, 86), width=8, fill=p.accent)
    p = p.at(53, 50, -90, .97)
    halves = p.both(0, 0)
    for spread, colour in ((4, CUT), (1, INK)):
        for side in halves:
            side.poly((-6, 5), (16, -39), (22, -31), (6, 9), fill=colour, soft=spread)
    for side in halves:
        side.line((1, 2), (12, 16), width=8)
        side.arc(16, 25, 9.5, width=8)
    p.dot(0, 2, 3.5, CUT)


@_icon("casts", TEAM)
def _casts(p):
    """A belt with pouches."""
    p.box(10, 32, 90, 47, 3)
    for x in (24, 76):
        p.box(x - 11, 52, x + 11, 76, 5)
        p.box(x - 4, 56, x + 4, 62, 1, CUT)
    p.box(33, 24, 67, 55, 4, CUT)
    p.box(37, 27, 63, 52, 4, p.accent)
    p.box(45, 35, 55, 44, 1, CUT)


@_icon("taken", TEAM)
def _taken(p):
    """A shield with somebody on it."""
    p.blob((50, 11), (50, 11), (64, 19), (82, 22), (82, 22), (80, 54), (50, 89), (50, 89), (20, 54),
           (18, 22), (18, 22), (36, 19))
    p.dot(50, 37, 10, CUT)
    p.poly(*_arc(50, 68, 18, 17, 180, 360), fill=CUT)


@_icon("spent", TEAM)
def _spent(p):
    """Banknotes."""
    back, front = p.at(56, 40, -10), p.at(46, 58, -10)
    back.box(-32, -18, 32, 18, 4, p.accent)
    front.box(-37, -23, 37, 23, 6, CUT)
    front.box(-32, -18, 32, 18, 4)
    front.dot(0, 0, 10, CUT)
    for x in (-22, 22):
        front.dot(x, 0, 4, CUT)


@_icon("survived", TEAM)
def _survived(p):
    p.curve((60, 80), (80, 78), (82, 62), (74, 50), fill=p.accent)
    p.blob((24, 86), (24, 86), (28, 62), (36, 46), (54, 46), (62, 62), (66, 86), (66, 86))
    p.oval(45, 34, 19, 16)
    for x, tip in ((27, 24), (63, 66)):
        p.poly((x, 34), (tip, 12), (45, 22))
    for x in (38, 52):
        p.oval(x, 34, 3.5, 5, CUT)


@_icon("clingy", TEAM)
def _clingy(p):
    """A koala and its tree."""
    p.box(11, 10, 27, 90, 3, p.accent)
    p.oval(56, 78, 22, 12)
    for x in (37, 79):
        p.dot(x, 25, 12)
    p.oval(58, 45, 27, 27, CUT)
    p.oval(58, 42, 25, 24)
    p.line((15, 74), (47, 76), width=20, fill=CUT)
    p.line((15, 74), (51, 76), width=12)
    p.oval(58, 47, 7, 11, CUT)
    for x in (44, 72):
        p.dot(x, 37, 4.5, CUT)


@_icon("retirement", TEAM)
def _retirement(p):
    """A piggy bank."""
    p.dot(46, 20, 11, p.accent)
    p.curve((20, 54), (10, 50), (12, 42), width=6)
    p.poly((58, 40), (74, 28), (74, 46), soft=2)
    p.oval(48, 58, 32, 22)
    p.box(72, 50, 90, 66, 5)
    for x in (28, 58):
        p.box(x, 70, x + 13, 87, 3)
    p.line((36, 43), (56, 43), width=5, fill=CUT)
    p.dot(68, 53, 4, CUT)


@_icon("procrastinator", TEAM)
def _procrastinator(p):
    """It will get there."""
    p.curve((14, 77), (50, 76), (76, 71), (80, 45), width=15)
    for x in (74, 90):
        p.line((82, 41), (x, 24), width=6)
    p.dot(42, 45, 31, CUT)
    p.dot(42, 45, 26, p.accent)
    p.curve((42, 46), (49, 41), (42, 33), (30, 41), (34, 57), (50, 59), width=5.5, fill=CUT)


# ---------------------------------------------------------------------------
# How they did it
# ---------------------------------------------------------------------------

@_icon("sidearm", STYLE)
def _sidearm(p):
    """A rocket, if a small one."""
    p = p.at(52, 48, 42)
    p.blob((0, 48), (0, 48), (-9, 34), (-8, 24), (-8, 24), (8, 24), (8, 24), (9, 34), fill=p.accent)
    for side in p.both(0, 0):
        side.poly((12, -4), (26, 14), (26, 28), (11, 18), soft=1)
    p.blob((0, -42), (0, -42), (15, -20), (15, 6), (10, 20), (10, 20), (-10, 20), (-10, 20), (-15, 6),
           (-15, -20))
    p.dot(0, -12, 6.5, CUT)


@_icon("ability", STYLE)
def _ability(p):
    """The power button, with real power in it."""
    p.arc(50, 55, 29, -52, 232)
    p.poly((58, 8), (36, 48), (49, 48), (42, 76), (66, 38), (53, 38), fill=p.accent, soft=1)


@_icon("real_agent", STYLE)
def _real_agent(p):
    """Verified."""
    for x, y in _arc(50, 50, 27, 27)[::5]:
        p.dot(x, y, 12)
    p.dot(50, 50, 28)
    p.line((36, 51), (46, 61), (65, 39), width=10, fill=CUT)


@_icon("kobe", STYLE)
def _kobe(p):
    """Paper, bin."""
    p.poly((14, 24), (20, 13), (29, 15), (37, 12), (43, 23), (39, 31), (41, 38), (28, 41), (17, 37), soft=1.5)
    for x, y in ((53, 15), (68, 24)):
        p.dot(x, y, 5, p.accent)
    p.box(32, 45, 88, 54, 3)
    p.poly((37, 58), (83, 58), (77, 88), (43, 88), soft=1)
    for x, x2 in ((52, 54), (68, 66)):
        p.line((x, 65), (x2, 81), width=5, fill=CUT)


@_icon("ace_thief", STYLE)
def _ace_thief(p):
    """A raccoon."""
    for side in p.both(50, 50):
        side.dot(25, -25, 12)
    p.blob((50, 20), (72, 28), (89, 58), (70, 73), (50, 86), (30, 73), (11, 58), (28, 28))
    for side in p.both(50, 50):
        side.blob((5, 6), (14, -8), (28, -4), (33, 9), (20, 17), fill=CUT)
        side.dot(17, 4, 5.5, p.accent)
    p.poly((45, 18), (55, 18), (51, 40), (49, 40), fill=CUT)
    p.oval(50, 77, 6.5, 5, CUT)


@_icon("lease", STYLE)
def _lease(p):
    """The key to the house."""
    p = p.at(50, 47, 45, .94)
    p.line((0, 0), (0, 40), width=11, fill=p.accent)
    for y in (24, 38):
        p.line((0, y), (14, y), width=9, fill=p.accent)
    p.poly((-19, -22), (0, -42), (19, -22), (19, 2), (-19, 2), soft=4)
    p.dot(0, -18, 7, CUT)


# ---------------------------------------------------------------------------
# Guns, by what they are called rather than what they look like
# ---------------------------------------------------------------------------

@_icon("gun:Op diff", GUN)
def _operator(p):
    """What you see just before it goes off."""
    p.arc(50, 50, 32)
    for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        p.line((50 + 30 * x, 50 + 30 * y), (50 + 16 * x, 50 + 16 * y), width=7)
    p.dot(50, 50, 6, p.accent)


@_icon("gun:New sheriff in town", GUN)
def _sheriff(p):
    p.star(50, 53, 33, fill=p.accent, inner=.5)
    for k in range(5):
        turn = math.radians(72 * k - 90)
        p.dot(50 + 34 * math.cos(turn), 53 + 34 * math.sin(turn), 6.5, p.accent)
    p.dot(50, 53, 10, CUT)


@_icon("gun:Judge and jury", GUN)
def _judge(p):
    """A gavel."""
    p.box(12, 76, 58, 87, 3, p.accent)
    p = p.at(42, 42, -45)
    p.box(-6, 8, 6, 56, 5)
    p.box(-19, -13, 19, 13, 1)
    for x in (-23, 23):
        p.box(x - 5, -17, x + 5, 17, 3)


@_icon("gun:Bullet hose", GUN)
def _odin(p):
    """A hydrant that isn't on water."""
    p.box(28, 12, 38, 22, 2)
    p.poly(*_arc(33, 36, 17, 17, 180, 360))
    p.box(12, 36, 54, 45, 2)
    p.box(17, 49, 49, 78, 1)
    p.box(10, 78, 56, 88, 2)
    p.box(47, 54, 60, 70, 2)
    for turn in (-32, 0, 32):
        shot = p.at(52, 62, turn)
        shot.box(16, -5, 27, 5, 1, p.accent)
        shot.oval(27, 0, 10, 5, p.accent)


@_icon("gun:Marshal law", GUN)
def _marshal(p):
    """The hat."""
    p.blob((28, 60), (28, 60), (31, 30), (42, 20), (50, 26), (58, 20), (69, 30), (72, 60), (72, 60))
    p.box(26, 46, 74, 64, 0, p.accent)
    p.blob((8, 46), (8, 46), (28, 57), (50, 60), (72, 57), (92, 46), (92, 46), (82, 68), (50, 76),
           (18, 68))


@_icon("gun:Wanted outlaw", GUN)
def _outlaw(p):
    """The poster, of someone with a hat and a scarf over their face."""
    p.box(18, 12, 82, 90, 3)
    p.dot(50, 14, 6, p.accent)
    p.box(28, 24, 72, 32, 1, CUT)
    p.box(39, 38, 61, 52, 3, CUT)
    p.box(27, 49, 73, 56, 3, CUT)
    for x in (43, 57):
        p.dot(x, 61, 3, CUT)
    p.poly((34, 67), (66, 67), (50, 84), fill=CUT, soft=1)


@_icon("gun:One-tap club", GUN)
def _guardian(p):
    """A tap that drips once."""
    p.box(12, 34, 22, 62, 2)
    p.box(20, 41, 62, 55, 1)
    p.poly(*_arc(58, 59, 18, 18, 270, 360), (76, 66), (62, 66), (62, 55), (58, 55))
    p.box(38, 26, 46, 44, 0)
    p.box(24, 16, 60, 26, 5)
    p.blob((69, 70), (69, 70), (76, 82), (69, 89), (62, 82), fill=p.accent)


@_icon("gun:Run and gun", GUN)
def _spectre(p):
    p.dot(60, 20, 9)
    p.line((54, 36), (44, 56), width=13)
    p.line((44, 56), (60, 66), (56, 84))
    p.line((43, 57), (34, 72), (16, 72))
    p.line((52, 34), (34, 36), (26, 48), width=8)
    p.line((56, 36), (66, 46), (76, 42), width=8)
    p.box(70, 32, 92, 40, 1, p.accent)
    p.box(74, 36, 81, 48, 1, p.accent)


@_icon("gun:Killer bee", GUN)
def _stinger(p):
    p = p.at(49, 54, -20)
    p.at(4, -14, 20).oval(0, -10, 10, 18)
    p.at(-6, -14, -24).oval(0, -10, 10, 18)
    p.poly((24, 0), (42, 12), (24, 20), fill=p.accent)
    p.oval(2, 10, 28, 18, p.accent)
    p.dot(-26, 6, 11)
    for x in (-8, 6, 20):
        p.box(x - 3.5, -9, x + 3.5, 29, 0, CUT)


@_icon("gun:Bulldog believer", GUN)
def _bulldog(p):
    """All jowls, with the lower teeth sticking out."""
    p.box(28, 79, 72, 89, 4, p.accent)
    halves = p.both(50, 50)
    p.oval(50, 40, 27, 26)
    p.box(34, 60, 66, 81, 8)
    for side in halves:
        for spread, colour in ((6, CUT), (2, INK)):
            side.poly((19, -30), (35, -34), (37, -13), (28, -16), fill=colour, soft=spread)
        side.oval(16, 12, 20, 17, CUT)
        side.oval(17, 12, 16, 13)
        side.dot(11, -12, 5, CUT)
    p.box(47, 56, 53, 70, 0, CUT)
    p.oval(50, 52, 11, 7.5, CUT)
    for side in halves:
        side.poly((5, 26), (13, 26), (9, 15), fill=CUT, soft=3)
        side.poly((5, 28), (13, 28), (9, 15), soft=.5)


@_icon("gun:Buckeroo", GUN)
def _bucky(p):
    """A buck."""
    for side in p.both(50, 50):
        side.curve((8, 2), (22, -10), (28, -34), width=7.5)
        side.line((23, -12), (38, -20), width=7.5)
        side.line((14, -4), (12, -22), width=7.5)
        side.blob((8, 4), (8, 4), (28, 2), (28, 2), (12, 16), (12, 16))
    p.blob((36, 52), (50, 46), (64, 52), (59, 72), (50, 89), (41, 72))
    p.oval(50, 79, 5, 4, CUT)
    for x in (43, 57):
        p.dot(x, 62, 3.5, CUT)


@_icon("gun:Prison warden", GUN)
def _warden(p):
    """A cell door."""
    p.box(16, 14, 84, 86, 4)
    for x in (25, 42, 59):
        p.box(x - 1, 23, x + 10, 77, 1, CUT)
    p.box(52, 40, 84, 64, 4, CUT)
    p.box(57, 44, 84, 60, 3, p.accent)
    p.dot(70, 52, 4, CUT)


@_icon("one_bullet", GUN)
def _one_bullet(p):
    """One, and one for free."""
    for x, fill in ((26, INK), (74, p.accent)):
        p.blob((x - 13, 42), (x - 13, 42), (x - 11, 26), (x, 11), (x, 11), (x + 11, 26), (x + 13, 42),
               (x + 13, 42), fill=fill)
        p.box(x - 13, 47, x + 13, 76, 2, fill)
        p.box(x - 13, 80, x + 13, 88, 2, fill)
    p.line((43, 60), (57, 60), width=6)
    p.line((50, 53), (50, 67), width=6)


@_icon("commitment", GUN)
def _commitment(p):
    """A ring that didn't last."""
    p.arc(50, 63, 23)
    p.line((56, 72), (68, 78), (62, 88), (76, 94), width=6, fill=CUT)
    p.poly((36, 12), (64, 12), (76, 25), (50, 46), (24, 25), fill=CUT, soft=5)
    p.poly((36, 12), (64, 12), (76, 25), (50, 46), (24, 25), fill=p.accent, soft=1)
    p.line((28, 26), (72, 26), width=4, fill=CUT)


@_icon("soulmates", GUN)
def _soulmates(p):
    arrow = p.at(52, 49, -36, .9)
    arrow.line((-46, 0), (40, 0), width=8, fill=p.accent)
    arrow.poly((34, -9), (49, 0), (34, 9), fill=p.accent, soft=2)
    for x in (-44, -32):
        arrow.line((x - 3, -10), (x + 6, 0), (x - 3, 10), width=6, fill=p.accent)
    for size, fill in ((.86, CUT), (.72, INK)):
        heart = p.at(51, 48, 0, size)
        heart.blob((0, -22), (0, -22), (12, -34), (30, -30), (36, -12), (26, 10), (0, 36), (0, 36), (-26, 10),
                   (-36, -12), (-30, -30), (-12, -34), fill=fill)


@_icon("thrift", GUN)
def _thrift(p):
    """Second-hand, with the tag still on."""
    p.arc(50, 17, 7, 170, 380, 6)
    p.line((57, 19), (50, 28), (50, 36), width=6)
    p.poly((40, 36), (60, 36), (86, 48), (80, 62), (70, 59), (70, 86), (30, 86), (30, 59), (20, 62), (14, 48),
           soft=2)
    p.oval(50, 33, 9, 7, CUT)
    p.line((50, 24), (50, 36), width=6)
    tag = p.at(68, 72, 20)
    tag.box(-13, -10, 13, 19, 2, CUT)
    tag.box(-9, -6, 9, 15, 2, p.accent)
    tag.dot(0, 0, 3, CUT)


# ---------------------------------------------------------------------------
# For a quiet game
# ---------------------------------------------------------------------------

@_icon("hat_trick", STYLE)
def _hat_trick(p):
    """The rabbit out of the hat."""
    for side in p.both(50, 50):
        ear = side.at(11, -20, 12)
        ear.oval(0, 0, 9, 21)
        ear.oval(0, 2, 3, 12, CUT)
    p.poly(*_arc(50, 54, 19, 16, 180, 360))
    p.box(14, 48, 86, 60, 5, CUT)
    p.box(16, 52, 84, 62, 5)
    p.poly((27, 62), (73, 62), (69, 88), (31, 88))
    p.poly((27.5, 65), (72.5, 65), (71, 74), (29, 74), fill=p.accent)


@_icon("rival", STYLE)
def _rival(p):
    """A boxing glove."""
    p = p.at(50, 50, 12)
    p.blob((-20, 18), (-20, 18), (-22, -8), (-16, -28), (4, -37), (24, -28), (30, -6), (23, 12), (20, 18),
           (20, 18))
    p.curve((-14, 12), (-28, 2), (-24, -14), width=24, fill=CUT)
    p.curve((-14, 11), (-27, 2), (-23, -13), width=14)
    p.box(-20, 23, 22, 37, 3, p.accent)


@_icon("trusty", STYLE)
def _trusty(p):
    """A hammer and a spanner."""
    hammer, spanner = p.at(50, 52, 45), p.at(50, 52, -45)
    spanner.line((0, -20), (0, 34), width=11)
    spanner.dot(0, -26, 14)
    spanner.box(-5, -44, 5, -25, 2, CUT)
    hammer.line((0, -20), (0, 34), width=20, fill=CUT)
    hammer.line((0, -20), (0, 34), width=10, fill=p.accent)
    hammer.box(-18, -38, 18, -20, 3)


@_icon("helper", STYLE)
def _helper(p):
    """A piece that fits."""
    p.box(20, 34, 66, 80, 4)
    p.dot(43, 27, 10)
    p.dot(73, 57, 10)
    p.dot(24, 57, 9, CUT)
    p.dot(43, 76, 9, CUT)


@_icon("double", STYLE)
def _double(p):
    """Two cherries on one stem."""
    p.curve((62, 18), (42, 32), (33, 54), width=7)
    p.curve((62, 18), (64, 36), (66, 54), width=7)
    p.blob((60, 18), (60, 18), (72, 10), (88, 20), (88, 20), (76, 30), fill=p.accent)
    for x, y in ((32, 66), (67, 70)):
        p.dot(x, y, 16)
        p.arc(x, y, 8, 190, 260, 5, CUT)


def _pin(p, fill=INK):
    p.blob((0, -39), (10, -31), (8, -15), (17, 9), (12, 38), (12, 38), (-12, 38), (-12, 38), (-17, 9),
           (-8, -15), (-10, -31), fill=fill)


@_icon("steady", STYLE)
def _steady(p):
    """The last pin, and the ball that missed it."""
    _pin(p.at(37, 50))
    p.box(25, 29, 49, 35, 0, CUT)
    p.dot(70, 71, 21, CUT)
    p.dot(70, 71, 17, p.accent)
    for x, y in ((67, 63), (76, 66)):
        p.dot(x, y, 3.5, CUT)


@_icon("support", STYLE)
def _support(p):
    """A heart that is glad to be here."""
    p.blob((50, 28), (50, 28), (62, 16), (80, 20), (86, 38), (76, 60), (50, 86), (50, 86), (24, 60),
           (14, 38), (20, 20), (38, 16))
    for x in (38, 62):
        p.dot(x, 38, 5, CUT)
    p.arc(50, 47, 14, 20, 160, 7, CUT)


# ---------------------------------------------------------------------------
# Teases
# ---------------------------------------------------------------------------

@_icon("first_deaths", ROAST)
def _first_deaths(p):
    """A crash test dummy."""
    p = p.at(51, 48, 10, .94)
    p.blob((-26, -34), (4, -40), (26, -30), (33, -10), (28, 8), (18, 20), (18, 20), (-14, 20), (-14, 20),
           (-25, 14), (-26, 6), (-36, 0), (-36, 0), (-28, -16))
    p.dot(4, -10, 19, CUT)
    for turn in (0, 180):
        p.poly((4, -10), *_arc(4, -10, 16, 16, turn, turn + 90), fill=p.accent)
    p.box(-12, 25, 18, 32, 2)
    p.box(-20, 37, 28, 45, 3)


@_icon("priciest", ROAST)
def _priciest(p):
    """For them, with a bow on it."""
    for side in p.both(50, 32):
        side.blob((0, 0), (0, 0), (8, -19), (25, -18), (24, -4), fill=p.accent)
        side.blob((7, -5), (12, -12), (18, -11), (17, -6), fill=CUT)
    p.box(16, 34, 84, 50, 3)
    p.box(22, 54, 78, 86, 3)
    p.box(40, 34, 60, 86, 0, CUT)
    p.box(44, 34, 56, 86, 0, p.accent)


@_icon("legs", ROAST)
def _legs(p):
    """All jaws."""
    upper, lower = p.at(22, 59, -20), p.at(22, 61, 8)
    for x in (20, 34, 48):
        upper.poly((x - 6, -7), (x + 6, -7), (x, 7))
        lower.poly((x - 1, 7), (x + 11, 7), (x + 5, -6))
    upper.poly((55, -7), (67, -7), (61, 7))
    upper.box(-4, -20, 71, -5, 5)
    lower.box(-4, 5, 66, 18, 5)
    upper.dot(65, -18, 7)
    upper.dot(14, -20, 11)
    upper.dot(14, -20, 5.5, p.accent)


@_icon("temu", ROAST)
def _temu(p):
    """A paper bag with a face on it, and the price."""
    p.poly((17, 24), (26, 15), (36, 24), (45, 15), (54, 24), (64, 15), (73, 24), (73, 86), (17, 86), soft=2)
    p.dot(33, 42, 7, CUT)
    p.dot(56, 45, 4.5, CUT)
    p.curve((29, 66), (39, 60), (53, 67), width=6, fill=CUT)
    tag = p.at(72, 70, 24)
    for spread, fill in ((5, CUT), (1, p.accent)):
        tag.poly((-11, -8), (0, -18), (11, -8), (11, 15), (-11, 15), fill=fill, soft=spread)
    tag.dot(0, -7, 3.5, CUT)


@_icon("chef", ROAST)
def _chef(p):
    for x, y, r in ((27, 36, 16), (50, 27, 18), (73, 36, 16)):
        p.dot(x, y, r)
    p.poly((29, 36), (71, 36), (67, 66), (33, 66), soft=1)
    for x in (43, 57):
        p.line((x, 47), (x, 61), width=5, fill=CUT)
    p.box(27, 71, 73, 86, 3, p.accent)


@_icon("left_on_read", ROAST)
def _left_on_read(p):
    """Seen. Nothing after that."""
    p.box(11, 16, 89, 70, 14)
    p.poly((26, 64), (26, 88), (50, 64), soft=1)
    p.line((24, 45), (34, 55), (52, 32), width=8, fill=CUT)
    p.line((49, 52), (52, 55), (72, 32), width=8, fill=CUT)


@_icon("bystander", ROAST)
def _bystander(p):
    """Popcorn."""
    for x, y, r in ((29, 38, 11), (43, 27, 12), (60, 27, 12), (72, 38, 11), (50, 38, 13), (82, 17, 6)):
        p.dot(x, y, r, p.accent)
    p.poly((20, 46), (80, 46), (71, 88), (29, 88), fill=CUT, soft=2)
    for x, x2 in ((22, 32), (43, 45), (64, 58)):
        p.poly((x, 50), (x + 14, 50), (x2 + 10, 87), (x2, 87), soft=1)


@_icon("beeping", ROAST)
def _beeping(p):
    """Headphones on, and the reason that was a mistake."""
    p.star(50, 64, 21, 9, .58, p.accent)
    p.arc(50, 52, 32, 180, 360, 10)
    for x in (13, 71):
        p.box(x, 50, x + 16, 80, 6)


@_icon("left_chat", ROAST)
def _left_chat(p):
    """A phone, and the way out."""
    p.box(16, 10, 62, 90, 8)
    p.box(25, 21, 53, 75, 2, CUT)
    p.dot(39, 82.5, 3.5, CUT)
    for fat, fill in ((5, CUT), (0, p.accent)):
        p.line((38, 48), (74, 48), width=10 + 2 * fat, fill=fill)
        p.poly((70, 32), (90, 48), (70, 64), fill=fill, soft=1 + fat)


@_icon("passenger", ROAST)
def _passenger(p):
    """A car with a crown on."""
    p.poly((36, 29), (34, 13), (43, 20), (50, 11), (57, 20), (66, 13), (64, 29), fill=p.accent, soft=1.5)
    p.poly((30, 54), (37, 37), (63, 37), (70, 54), soft=4)
    p.poly((36, 52), (40, 42), (60, 42), (64, 52), fill=CUT, soft=1)
    p.box(16, 54, 84, 78, 8)
    for x in (18, 68):
        p.box(x, 74, x + 14, 89, 3)
    for x in (30, 70):
        p.dot(x, 66, 5.5, CUT)
    p.line((44, 67), (56, 67), width=5, fill=CUT)


@_icon("refund", ROAST)
def _refund(p):
    """The receipt."""
    edge = [(22 + 8 * k, 14 + 6 * (k % 2 == 0)) for k in range(6)]
    p.poly(*edge, *[(x, 102 - y) for x, y in reversed(edge)], soft=2)
    for y, x in ((34, 52), (47, 52), (60, 38)):
        p.line((32, y), (x, y), width=6, fill=CUT)
    p.dot(68, 66, 25, CUT)
    p.arc(68, 66, 14, -120, 150, 8, p.accent)
    p.poly((64, 42), (64, 64), (49, 53), fill=p.accent, soft=1)


@_icon("allergic", ROAST)
def _allergic(p):
    """Mid sneeze."""
    p.dot(50, 46, 35)
    for side in p.both(50, 38):
        side.line((22, -8), (10, 0), (22, 8), width=7, fill=CUT)
    p.poly((22, 60), (34, 52), (42, 57), (50, 50), (58, 57), (66, 52), (78, 60), (74, 88), (62, 82), (50, 90),
           (38, 82), (26, 88), fill=CUT, soft=6)
    p.poly((22, 60), (34, 52), (42, 57), (50, 50), (58, 57), (66, 52), (78, 60), (74, 88), (62, 82), (50, 90),
           (38, 82), (26, 88), fill=p.accent, soft=1.5)


@_icon("empty_calories", ROAST)
def _empty_calories(p):
    """A doughnut that somebody has started."""
    p.dot(50, 50, 38)
    for x, y in _arc(50, 50, 25, 25)[::5]:
        p.dot(x, y, 8.5, p.accent)
    p.dot(50, 50, 27, p.accent)
    p.dot(50, 50, 15)
    p.dot(50, 50, 11, CUT)
    for turn in (20, 80, 145, 215):
        p.at(50, 50, turn).line((23, -3), (25, 3), width=5, fill=CUT)
    for x, y in ((66, 14), (80, 20), (88, 34)):
        p.dot(x, y, 12, CUT)


@_icon("vegan", ROAST)
def _vegan(p):
    p = p.at(49, 51, 42)
    for turn in (-32, 0, 32):
        p.at(0, -10, turn).oval(0, -17, 7, 17)
    p.oval(0, -4, 20, 12, CUT)
    p.blob((-15, -4), (0, -10), (15, -4), (10, 20), (0, 46), (0, 46), (-10, 20), fill=p.accent)
    for x, y in ((14, 8), (-14, 18), (10, 28)):
        p.line((x, y), (x * .3, y), width=5, fill=CUT)


@_icon("peaked", ROAST)
def _peaked(p):
    """The hat from back then."""
    p.poly((26, 54), (50, 65), (74, 54), (74, 72), (50, 82), (26, 72), soft=2)
    p.poly((50, 18), (94, 40), (50, 62), (6, 40), fill=CUT, soft=3)
    p.poly((50, 20), (88, 39), (50, 58), (12, 39), soft=2)
    p.line((84, 42), (84, 66), width=6, fill=p.accent)
    p.box(79, 64, 89, 82, 2, p.accent)


@_icon("groundhog", ROAST)
def _groundhog(p):
    """Out of the hole, again."""
    for x in (28, 72):
        p.dot(x, 30, 7)
    p.blob((50, 11), (67, 18), (73, 38), (80, 58), (70, 80), (70, 80), (30, 80), (30, 80), (20, 58), (27, 38),
           (33, 18))
    for x in (39, 61):
        p.dot(x, 34, 5, CUT)
    p.oval(50, 47, 9, 6, CUT)
    p.box(38, 57, 62, 76, 2, CUT)
    for x in (41.5, 51.5):
        p.box(x, 55, x + 7, 71, 1)
    p.poly(*_arc(50, 91, 43, 21, 180, 360), fill=CUT)
    p.poly(*_arc(50, 87, 35, 13, 180, 360), fill=p.accent)


@_icon("back_pain", ROAST)
def _back_pain(p):
    """From all that carrying."""
    p.star(26, 32, 15, 8, .5, p.accent)
    p.dot(74, 30, 10)
    p.curve((62, 42), (48, 42), (38, 56), width=14)
    p.line((38, 58), (32, 86), width=9)
    p.line((40, 58), (50, 70), (50, 86), width=9)
    p.line((60, 44), (66, 60), (78, 60), width=8)
    p.line((78, 56), (78, 87), width=7, fill=p.accent)


@_icon("peek", ROAST)
def _peek(p):
    """Over the wall, with the dot already on the forehead."""
    p.poly(*_arc(50, 56, 31, 42, 180, 360))
    for x in (37, 63):
        p.dot(x, 47, 6, CUT)
    p.dot(50, 29, 6.5, CUT)
    p.dot(50, 29, 6, p.accent)
    p.box(8, 62, 92, 87, 3)
    for side in p.both(50, 62):
        side.box(17, -10, 39, 12, 5, CUT)
        for x in (23, 33):
            side.line((x, -3), (x, 6), width=8)


@_icon("hr", ROAST)
def _hr(p):
    """You've got mail."""
    p.box(10, 30, 80, 82, 5)
    p.line((14, 37), (45, 60), (76, 37), width=6, fill=CUT)
    p.dot(76, 30, 21, CUT)
    p.dot(76, 30, 17, p.accent)
    p.line((76, 21), (76, 31), width=6, fill=CUT)
    p.dot(76, 40, 3.5, CUT)


@_icon("one_shot", ROAST)
def _one_shot(p):
    """The nose gives it away."""
    p.dot(37, 50, 27)
    p.line((60, 50), (88, 46), width=18, fill=CUT)
    p.line((56, 50), (87, 46), width=11, fill=p.accent)
    p.dot(46, 36, 4.5, CUT)
    p.dot(28, 38, 4.5, CUT)
    p.curve((24, 60), (36, 67), (48, 62), width=6, fill=CUT)


@_icon("pacifist", ROAST)
def _pacifist(p):
    """Peace, whatever the others think."""
    p.arc(50, 50, 32, width=11, fill=p.accent)
    p.line((50, 22), (50, 78), width=11)
    for x in (30, 70):
        p.line((50, 48), (x, 69), width=11)


# ---------------------------------------------------------------------------
# The whole squad
# ---------------------------------------------------------------------------

@_icon("team:heist", SQUAD)
def _heist(p):
    """The loot."""
    p.poly((36, 16), (64, 16), (57, 30), (43, 30), soft=3)
    p.blob((42, 36), (58, 36), (76, 58), (74, 78), (50, 84), (26, 78), (24, 58))
    p.line((41, 33), (59, 33), width=7, fill=p.accent)
    p.curve((58, 52), (50, 48), (43, 53), (50, 60), (57, 67), (50, 72), (42, 68), width=5.5, fill=CUT)
    p.line((50, 44), (50, 76), width=5, fill=CUT)


@_icon("team:untouched", SQUAD)
def _untouched(p):
    """A cactus."""
    p.line((28, 80), (72, 80), fill=p.accent)
    p.line((50, 24), (50, 74), width=18)
    p.line((50, 60), (27, 60), (27, 42), width=11)
    p.line((50, 50), (73, 50), (73, 34), width=11)
    for y in (26, 42, 58):
        p.line((50, y), (50, y + 5), width=5, fill=CUT)


@_icon("team:sweep", SQUAD)
def _sweep(p):
    p = p.at(48, 52, 40)
    p.line((0, -42), (0, 0), width=10)
    p.box(-14, -4, 14, 6, 3, p.accent)
    p.poly((-14, 10), (14, 10), (21, 32), (-21, 32), soft=1)
    for x in (-6, 6):
        p.line((x, 19), (x * 1.4, 34), width=4.5, fill=CUT)


@_icon("team:run", SQUAD)
def _run(p):
    """A die, still rolling."""
    p.arc(56, 50, 41, 155, 205, 7, p.accent)
    p = p.at(56, 50, 18)
    p.box(-24, -24, 24, 24, 8)
    for x, y in ((-12, -12), (0, 0), (12, 12)):
        p.dot(x, y, 5.5, CUT)


@_icon("team:first", SQUAD)
def _first(p):
    """Blood, and the coin it earns."""
    p.blob((42, 12), (42, 12), (58, 40), (62, 58), (42, 78), (22, 58), (26, 40), fill=RED)
    p.dot(64, 64, 22, CUT)
    p.dot(64, 64, 18, p.accent)
    p.star(64, 65, 12, fill=CUT)


@_icon("team:odds", SQUAD)
def _odds(p):
    """The small one outweighs the big one."""
    p.poly((50, 58), (64, 82), (36, 82), soft=2)
    p = p.at(50, 54, -14)
    p.line((-34, 0), (34, 0), width=8)
    p.dot(22, -21, 16)
    p.dot(-27, -13, 8.5, p.accent)


@_icon("team:traded", SQUAD)
def _traded(p):
    """Two people back to back."""
    for side, fill in ((p.at(50, 50), INK), (p.at(50, 50, mirror=True), p.accent)):
        side.dot(11, -22, 9, fill)
        side.box(3, -9, 17, 14, 5, fill)
        side.line((10, -4), (34, -4), width=8, fill=fill)
        side.line((8, 12), (8, 32), width=8, fill=fill)
        side.line((12, 12), (20, 32), width=8, fill=fill)


@_icon("team:effort", SQUAD)
def _effort(p):
    """Everybody in it together."""
    for x, y, size, fill in ((28, 39, .8, p.accent), (72, 39, .8, p.accent), (50, 34, 1, INK)):
        one = p.at(x, y, 0, size)
        for spread, colour in ((4, CUT), (0, fill)):
            one.dot(0, 0, 11 + spread, colour)
            one.poly(*_arc(0, 37, 21 + spread, 22 + spread, 180, 360), fill=colour)
            one.box(-21 - spread, 33, 21 + spread, 42, 3, colour)


@_icon("team:robbed", SQUAD)
def _robbed(p):
    """The mask of whoever did it."""
    for side in p.both(50, 50):
        side.blob((0, -10), (0, -10), (18, -18), (39, -12), (35, 10), (18, 19), (6, 11), (0, 7), (0, 7))
        side.blob((8, 0), (18, -8), (29, -4), (20, 7), fill=CUT)
        side.dot(18, -1, 4, p.accent)


@_icon("team:no_pistols", SQUAD)
def _no_pistols(p):
    """All that was left to shoot with."""
    p = p.at(47, 54, 16)
    p.line((0, 32), (0, 6), width=12)
    for side in p.both(0, 0):
        side.curve((0, 8), (20, -3), (22, -28), width=10)
    p.line((-22, -26), (0, -12), (22, -26), width=6, fill=p.accent)
    p.dot(0, -13, 9, p.accent)


@_icon("team:reported", SQUAD)
def _reported(p):
    p.poly((32, 20), (80, 20), (70, 38), (80, 56), (32, 56), fill=RED, soft=2)
    p.line((30, 16), (30, 84))
    p.line((52, 28), (52, 39), width=7)
    p.dot(52, 49, 4)


@_icon("team:polite", SQUAD)
def _polite(p):
    """More tea?"""
    p.arc(71, 49, 10, -90, 90, 8)
    p.blob((22, 37), (22, 37), (72, 37), (72, 37), (70, 57), (59, 70), (35, 70), (24, 57))
    p.line((28, 80), (68, 80), width=8, fill=p.accent)
    for x in (39, 55):
        p.curve((x, 29), (x - 3, 25), (x, 21), (x + 3, 17), (x, 13), width=6)


@_icon("team:dominoes", SQUAD)
def _dominoes(p):
    for x, turn, fill in ((21, 0, INK), (39, 20, INK), (56, 58, p.accent)):
        tile = p.at(x, 70, turn, .87)
        tile.box(-11.5, -49, 11.5, 0, 2, CUT)
        tile.box(-8.5, -46, 8.5, 0, 2, fill)
        tile.line((-5, -23), (5, -23), width=4, fill=CUT)
        for y in (-35, -11):
            tile.dot(0, y, 4, CUT)


@_icon("team:strike", SQUAD)
def _strike(p):
    for x, y, turn in ((27, 41, -32), (73, 41, 32), (50, 33, 6)):
        _pin(p.at(x, y, turn, .62), CUT)
        _pin(p.at(x, y, turn, .48))
    p.dot(50, 67, 23, CUT)
    p.dot(50, 67, 19, p.accent)
    for x, y in ((44, 60), (54, 58), (51, 68)):
        p.dot(x, y, 3.5, CUT)


@_icon("team:project", SQUAD)
def _project(p):
    """One carries, three ride."""
    for x in (28, 50, 72):
        p.dot(x, 20, 7.5)
        p.poly(*_arc(x, 40, 10, 10.5, 180, 360))
    p.box(13, 42, 87, 50, 3)
    p.dot(50, 62, 7.5, p.accent)
    for side in p.both(50, 48):
        side.line((0, 27), (19, 22), (21, 8), width=7, fill=p.accent)
        side.line((0, 27), (0, 31), (9, 40), width=7, fill=p.accent)


@_icon("team:doubt", SQUAD)
def _doubt(p):
    """Calm on the outside."""
    p.dot(48, 54, 30)
    p.line((20, 43), (76, 43), width=6, fill=CUT)
    for x in (25, 51):
        p.box(x, 41, x + 20, 55, 6, CUT)
    p.curve((38, 68), (48, 72), (60, 66), width=6, fill=CUT)
    for size, fill in ((1.35, CUT), (1, SKY)):
        p.at(75, 26, 0, size).blob((0, -12), (0, -12), (7, 1), (0, 8), (-7, 1), fill=fill)


@_icon("team:nap", SQUAD)
def _nap(p):
    """There is always room for one more."""
    p.line((56, 16), (69, 16), (56, 30), (69, 30), width=6)
    for x in (19, 81):
        p.line((x, 46), (x, 74), width=8)
    for x in (34, 50, 66):
        p.dot(x, 48, 7.5)
    p.box(25, 58, 75, 73, 4, p.accent)


@_icon("team:bedtime", SQUAD)
def _bedtime(p):
    p.dot(45, 52, 33, p.accent)
    p.dot(60, 42, 28, CUT)
    p.star(66, 38, 14)
    p.star(78, 62, 8)


KEYS = frozenset(_DRAWN)


def _rosette(p: _Pen) -> None:
    """For an accolade nobody has drawn yet."""
    for side in p.both(50, 50):
        side.poly((2, 10), (20, 6), (25, 37), (14, 32), (6, 38), fill=p.accent)
    for x, y in _arc(50, 41, 22, 22)[::4]:
        p.dot(x, y, 9)
    p.dot(50, 41, 24)
    p.star(50, 41, 17, fill=CUT)


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------

@lru_cache(maxsize=32)
def _ground(family: _Family, size: int):
    """The badge without a shape: lighter at the top, with a bright edge."""
    from PIL import Image, ImageDraw
    big = FINER * size

    def shape(edge: float):
        mask = Image.new("L", (big, big), 0)
        inset = edge * big / 100
        ImageDraw.Draw(mask).rounded_rectangle(
            (inset, inset, big - 1 - inset, big - 1 - inset),
            (50 if family.round else 26) * big / 100 - inset, fill=255)
        return mask
    image = Image.new("RGBA", (big, big), (*family.rim, 0))
    image.paste(Image.new("RGBA", (big, big), (*family.rim, 255)), (0, 0), shape(0))
    shade = Image.linear_gradient("L").resize((big, big)).point(lambda v: 255 - v)
    lit = Image.composite(Image.new("RGBA", (big, big), (*(min(255, c + 22) for c in family.ground), 255)),
                          Image.new("RGBA", (big, big), (*family.ground, 255)), shade)
    image.paste(lit, (0, 0), shape(4))
    return image.resize((size, size), Image.LANCZOS)


def _glyph(key: str, size: int):
    """The shape without its badge."""
    from PIL import Image, ImageDraw
    family, draw = _DRAWN.get(key, (RARE, _rosette))
    big = FINER * size
    image = Image.new("RGBA", (big, big), CUT)
    draw(_Pen(ImageDraw.Draw(image), family.accent, lambda z: z * big / 100, big / 100))
    return image.resize((size, size), Image.LANCZOS)


@lru_cache(maxsize=256)
def award_icon(key: str, size: int = 52) -> "Image.Image":  # noqa: F821 - Pillow is imported late
    """The icon of an award by its key, or a rosette for one that has none.
    It is shared, so paste it and don't draw on it."""
    image = _ground(_DRAWN.get(key, (RARE, _rosette))[0], size).copy()
    image.alpha_composite(_glyph(key, size))
    return image
