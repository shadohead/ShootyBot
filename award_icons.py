"""An icon for every accolade in ``match_awards``: a coloured badge with one bold shape.

They are drawn at 52 pixels in a picture that a computer shows at about half
its size and a phone at a third. So each is a single idea, usually the joke in
the title, in thick shapes with little inside them.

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
    """A boot against a door that is coming down."""
    boot = p.at(39, 50, -28, .88)
    boot.blob((-22, -34), (-22, -34), (2, -34), (2, -34), (3, -14), (14, -8), (28, -6), (35, 4), (34, 14),
              (34, 14), (-20, 14), (-20, 14), (-19, -8))
    for y in (-22, -10):
        boot.line((-2, y), (6, y), width=5, fill=CUT)
    boot.box(-21, 18, 36, 26, 2)
    boot.box(-21, 18, -4, 34, 2)
    p.at(82, 47, 10).box(-5, -34, 5, 34, 2, p.accent)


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
    for side in (p.at(50, 50), p.at(50, 50, mirror=True)):
        side.blob((14, -12), (14, -12), (28, -18), (30, -38), (30, -38), (40, -18), (24, 2), (24, 2))
    p.blob((24, 40), (50, 30), (76, 40), (74, 64), (62, 84), (50, 86), (38, 84), (26, 64))
    for side in (p.at(50, 50), p.at(50, 50, mirror=True)):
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


# ---------------------------------------------------------------------------
# For the team
# ---------------------------------------------------------------------------

@_icon("wingman", TEAM)
def _wingman(p):
    """A pilot's wings."""
    for side in (p.at(50, 50), p.at(50, 50, mirror=True)):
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
    halves = p, p.at(0, 0, mirror=True)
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


# ---------------------------------------------------------------------------
# How they did it
# ---------------------------------------------------------------------------

@_icon("sidearm", STYLE)
def _sidearm(p):
    """A rocket, if a small one."""
    p = p.at(52, 48, 42)
    p.blob((0, 48), (0, 48), (-9, 34), (-8, 24), (-8, 24), (8, 24), (8, 24), (9, 34), fill=p.accent)
    for side in (p, p.at(0, 0, mirror=True)):
        side.poly((12, -4), (26, 14), (26, 28), (11, 18), soft=1)
    p.blob((0, -42), (0, -42), (15, -20), (15, 6), (10, 20), (10, 20), (-10, 20), (-10, 20), (-15, 6),
           (-15, -20))
    p.dot(0, -12, 6.5, CUT)


@_icon("ability", STYLE)
def _ability(p):
    """The power button, with real power in it."""
    p.arc(50, 55, 29, -52, 232)
    p.poly((58, 8), (36, 48), (49, 48), (42, 76), (66, 38), (53, 38), fill=p.accent, soft=1)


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
    p.curve((84, 82), (60, 84), (32, 80), (20, 66), (28, 54), width=11)
    nozzle = p.at(40, 47, -30)
    nozzle.box(-13, -10, -6, 10, 2)
    nozzle.poly((-1, -8), (15, -13), (15, 13), (-1, 8), soft=2)
    for turn in (-58, -30, -2):
        shot = p.at(40, 47, turn)
        shot.box(27, -5.5, 37, 5.5, 1, p.accent)
        shot.oval(37, 0, 8, 5.5, p.accent)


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
    halves = p.at(50, 50), p.at(50, 50, mirror=True)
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
    for side in (p.at(50, 50), p.at(50, 50, mirror=True)):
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


# ---------------------------------------------------------------------------
# For a quiet game
# ---------------------------------------------------------------------------

@_icon("hat_trick", STYLE)
def _hat_trick(p):
    """The rabbit out of the hat."""
    for side in (p.at(50, 50), p.at(50, 50, mirror=True)):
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


@_icon("steady", STYLE)
def _steady(p):
    """The last pin, and the ball that missed it."""
    p.blob((37, 11), (47, 19), (45, 35), (54, 59), (49, 88), (49, 88), (25, 88), (25, 88), (20, 59), (29, 35),
           (27, 19))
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
    p.blob((42, 12), (42, 12), (58, 40), (62, 58), (42, 78), (22, 58), (26, 40), fill=(238, 78, 80))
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


KEYS = frozenset(_DRAWN)


def _rosette(p: _Pen) -> None:
    """For an accolade nobody has drawn yet."""
    for side in (p.at(50, 50), p.at(50, 50, mirror=True)):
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
