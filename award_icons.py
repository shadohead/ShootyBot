"""An icon for every accolade in ``award_rules``, in the manner of the game's own ability icons.

A sharp off-white drawing with one accent stands on a dark plate with two corners
cut. The line round it has the colour of its kind of accolade. One that teases has
a filled corner as well, and one of the whole squad is dark on solid gold. When a
player broke a record, the drawing itself is golden.

They end up at about 100 pixels, and are seen at 37 on a computer and 22 on a phone,
so each is a single idea, usually the joke in the title, in large shapes. A ``_Pen``
draws them larger than they end up, and shrinking makes their edges smooth.
Everything is drawn here but the guns, whose silhouettes come from ``replay_assets``.

``award_icon`` can be called on any thread, and blocks: see there.
"""

import cmath
import math
from functools import lru_cache
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

import palette
from replay_assets import assets

Colour = Tuple[int, ...]
Point = Tuple[float, float]

FINER = 4                       # how much larger an icon is drawn than it ends up
BONE, NAVY, GOLD = palette.INK, palette.GROUND, (240, 190, 80)
RED, SKY, GRASS = (255, 70, 85), (70, 150, 255), (18, 104, 62)
CUT = (0, 0, 0, 0)              # as a fill it takes away what is there, down to the plate


class _Family(NamedTuple):
    line: Colour
    accent: Colour
    ground: Colour = NAVY
    ink: Colour = BONE
    corner: bool = False        # filled, and the drawing keeps clear of it


RARE = _Family(GOLD, GOLD)
FIGHT = _Family(RED, RED)
MOMENT = _Family((150, 105, 245), (150, 105, 245))
TEAM = _Family((31, 190, 165), (31, 190, 165))
STYLE = _Family(SKY, SKY)
GUN = _Family((140, 156, 176), (140, 156, 176))
TEASE = _Family((255, 105, 180), (255, 105, 180), corner=True)
SQUAD = _Family(GOLD, (178, 34, 52), GOLD, NAVY)
RECORD = _Family(GOLD, BONE, ink=GOLD)
WORST = TEASE._replace(ink=GOLD)


class _Sheet:
    """What the pens of one icon draw on."""

    def __init__(self, size: int, family: _Family) -> None:
        from PIL import Image, ImageDraw
        self.image = Image.new("RGBA", (FINER * size,) * 2, CUT)
        self.d, self.family = ImageDraw.Draw(self.image), family
        self.whole = True       # nothing had to stand in for a silhouette


class _Pen:
    """Draws in hundredths of the room inside the line, from (0, 0) at the top left. Two
    of its corners are cut: x and y are never more than 81 apart. Where the plate has a
    filled corner, they are never more than 177 together.
    Angles are in degrees, clockwise from the right. A shape without a ``fill``
    has the family's ink, and one with a ``gap`` clears that much room around it."""

    def __init__(self, sheet: _Sheet, place: Callable[[complex], complex], unit: float) -> None:
        self._sheet, self._place, self._unit = sheet, place, unit
        self.ink, self.accent = sheet.family.ink, sheet.family.accent

    def at(self, x: float, y: float, turn: float = 0, scale: float = 1,
           mirror: bool = False) -> "_Pen":
        """A pen with its (0, 0) at this point, turned, resized, or left and right swapped."""
        place, middle, by = self._place, complex(x, y), cmath.rect(scale, math.radians(turn))
        return _Pen(self._sheet, lambda z: place(
            middle + by * (-z.conjugate() if mirror else z)), self._unit * scale)

    def both(self, x: float, y: float) -> Tuple["_Pen", "_Pen"]:
        """For what is the same on the right and on the left of this point."""
        return self.at(x, y), self.at(x, y, mirror=True)

    def poly(self, *points: Point, fill: Optional[Colour] = None, gap: float = 0) -> None:
        placed = [self._place(complex(x, y)) for x, y in points]
        at = [(z.real, z.imag) for z in placed]
        if gap:
            self._sheet.d.line([*at, *at[:2]], width=round(2 * gap * self._unit), fill=CUT,
                               joint="curve")
        self._sheet.d.polygon(at, fill=self.ink if fill is None else fill)

    def bar(self, *points: Point, width: float = 9, fill: Optional[Colour] = None,
            gap: float = 0) -> None:
        """A thick line with flat ends and pointed corners."""
        right, left = [], []
        for a, b, c in zip((None, *points), points, (*points[1:], None)):
            before, after = _towards(a or b, b if a else c), _towards(b if c else a, c or b)
            across = before + after
            across *= 1j * width / 2 / (abs(across) * max(.35, abs(across) / 2))
            right.append((b[0] + across.real, b[1] + across.imag))
            left.append((b[0] - across.real, b[1] - across.imag))
        self.poly(*right, *reversed(left), fill=fill, gap=gap)

    def box(self, x: float, y: float, x2: float, y2: float, cut: float = 0,
            fill: Optional[Colour] = None, gap: float = 0) -> None:
        """With the top right and bottom left corners cut off, like the plate's."""
        self.poly((x, y), (x2 - cut, y), (x2, y + cut), (x2, y2), (x + cut, y2), (x, y2 - cut),
                  fill=fill, gap=gap)

    def gem(self, x: float, y: float, r: float, sides: int = 8, turn: float = 0,
            fill: Optional[Colour] = None, gap: float = 0) -> None:
        """A regular shape with a flat top, or with a point there when ``turn`` says so."""
        self.poly(*_around(x, y, r, sides, 90 + 180 / sides + turn), fill=fill, gap=gap)

    def star(self, x: float, y: float, r: float, tips: int = 5, inner: float = .42,
             fill: Optional[Colour] = None, gap: float = 0) -> None:
        far = _around(x, y, r, tips, -90)
        near = _around(x, y, r * inner, tips, 180 / tips - 90)
        self.poly(*[point for pair in zip(far, near) for point in pair], fill=fill, gap=gap)

    def ring(self, x: float, y: float, r: float, start: float = 0, end: float = 360,
             width: float = 8, fill: Optional[Colour] = None) -> None:
        """``r`` is to the middle of the line."""
        turns = [start + (end - start) * k / 40 for k in range(41)]
        self.poly(*[_off(x, y, r + width / 2, turn) for turn in turns],
                  *[_off(x, y, r - width / 2, turn) for turn in reversed(turns)], fill=fill)

    def gun(self, name: str, length: float, crop: Tuple[float, float] = (0, 1),
            fill: Optional[Colour] = None, gap: float = 0) -> None:
        """The part ``crop`` of a gun, which points left, with its middle at (0, 0)."""
        from PIL import Image
        art, real = _silhouette(name)
        self._sheet.whole = self._sheet.whole and real
        art = art.crop((round(art.width * crop[0]), 0, round(art.width * crop[1]), art.height))
        pen = self.at(0, 0, scale=length / art.width)
        corner, right, down = (pen._place(complex(x - art.width / 2, y - art.height / 2))
                               for x, y in ((0, 0), (1, 0), (0, 1)))
        right, down = right - corner, down - corner
        size = right.real * down.imag - right.imag * down.real
        mask = art.transform(self._sheet.image.size, Image.AFFINE, [part / size for part in (
            down.imag, -down.real, down.real * corner.imag - down.imag * corner.real,
            -right.imag, right.real, right.imag * corner.real - right.real * corner.imag)],
            Image.BICUBIC)
        for x, y in _around(0, 0, gap * self._unit, 12) if gap else ():
            self._sheet.image.paste(CUT, (round(x), round(y)), mask)
        self._sheet.image.paste(self.ink if fill is None else fill, (0, 0), mask)


def _towards(a: Point, b: Point) -> complex:
    way = complex(b[0] - a[0], b[1] - a[1])
    return way / abs(way)


def _off(x: float, y: float, r: float, turn: float) -> Point:
    return x + r * math.cos(math.radians(turn)), y + r * math.sin(math.radians(turn))


def _around(x: float, y: float, r: float, count: int, turn: float = 0) -> List[Point]:
    return [_off(x, y, r, turn + 360 * k / count) for k in range(count)]


# What stands in for a silhouette that can't be had: a size, and a shape in it
_RIFLE = (340, 95), ((0, 26), (70, 26), (70, 14), (250, 14), (262, 24), (340, 24), (340, 70), (322, 70),
                     (300, 46), (268, 46), (278, 90), (254, 90), (240, 52), (206, 52), (206, 90), (166, 90),
                     (160, 50), (70, 50), (70, 40), (0, 40))
_SNIPER = (470, 95), ((0, 26), (180, 26), (180, 14), (235, 14), (235, 0), (320, 0), (320, 14), (380, 20),
                      (470, 24), (470, 80), (445, 80), (400, 50), (370, 50), (378, 90), (354, 90), (344, 56),
                      (290, 56), (290, 72), (240, 72), (240, 50), (180, 46), (0, 40))
_PISTOL = (150, 90), ((0, 6), (129, 6), (140, 20), (131, 34), (150, 82), (113, 90), (97, 44), (78, 58),
                      (58, 58), (53, 36), (0, 36))


def _silhouette(name: str):
    """A gun as a mask, and whether it is the real one."""
    from PIL import Image, ImageDraw
    picture = assets.weapon_icon(name)
    if picture is not None:
        return picture.getchannel("A"), True
    size, points = (_PISTOL if name in ("Classic", "Sheriff") else
                    _SNIPER if name in ("Operator", "Marshal", "Outlaw") else _RIFLE)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).polygon(points, fill=255)
    return mask, False


_DRAWN: Dict[str, Tuple[_Family, Callable[[_Pen], None]]] = {}


def _icon(key: str, family: _Family):
    def keep(draw: Callable[[_Pen], None]) -> Callable[[_Pen], None]:
        _DRAWN[key] = family, draw
        return draw
    return keep


# ---------------------------------------------------------------------------
# Marks of the game that several drawings share, around (0, 0)
# ---------------------------------------------------------------------------

def _spike(p: _Pen, fill: Optional[Colour] = None, core: Optional[Colour] = None) -> None:
    """The spike: one closed body with a point, widest at its collar below the middle,
    tapering to two short prongs, and its core glowing in it. From -48 to 48, and 24
    to each side."""
    for side in p.both(0, 0):
        side.poly((0, -48), (8, -31), (12, -9), (24, 2), (24, 13), (14, 22), (11, 40), (6, 48),
                  (3, 36), (0, 36), fill=fill)
    p.poly((0, -15), (11, 5), (0, 27), (-11, 5), fill=CUT)
    p.poly((0, -7), (7, 5), (0, 18), (-7, 5), fill=core or p.accent)


def _skull(p: _Pen, fill: Optional[Colour] = None) -> None:
    """From -30 to 28, and 25 to each side."""
    p.poly((-13, -30), (13, -30), (25, -18), (25, 4), (17, 13), (17, 28), (-17, 28), (-17, 13), (-25, 4),
           (-25, -18), fill=fill)
    for side in p.both(0, 0):
        side.poly((5, -4), (19, -10), (19, 3), (12, 8), (5, 5), fill=CUT)
        side.poly((3.5, 18), (8.5, 18), (8.5, 28), (3.5, 28), fill=CUT)
    p.poly((0, 5), (4, 12), (-4, 12), fill=CUT)


def _credits(p: _Pen, r: float, fill: Optional[Colour] = None) -> None:
    """The sign for money: a ring with four ticks."""
    p.ring(0, 0, r, width=.5 * r, fill=fill)
    for turn in (45, 135, 225, 315):
        p.at(0, 0, turn).box(r, -.25 * r, 1.75 * r, .25 * r, fill=fill)


def _head(p: _Pen, fill: Optional[Colour] = None) -> None:
    """Somebody's, from -30 to 30, and 20 to each side."""
    p.poly((-11, -30), (11, -30), (20, -20), (20, 0), (11, 13), (11, 19), (20, 30), (-20, 30), (-11, 19),
           (-11, 13), (-20, 0), (-20, -20), fill=fill)


def _trophy(p: _Pen, one: bool = False) -> None:
    """A cup with two handles, from -44 to 42, with a 1 on it if need be."""
    for side in p.both(0, 0):
        side.bar((24, -33), (40, -33), (40, -18), (20, -1), width=7)
    p.poly((-28, -44), (28, -44), (24, -8), (10, 8), (-10, 8), (-24, -8))
    p.box(-6, 8, 6, 24)
    p.poly((-16, 24), (16, 24), (24, 42), (-24, 42), fill=p.accent)
    if one:
        p.bar((-9, -28), (2, -34), (2, -3), width=8, fill=CUT)


def _rocket(p: _Pen) -> None:
    """From -34 to 30, and 26 to each side."""
    for side in p.both(0, 0):
        side.poly((0, -34), (9, -24), (13, -8), (13, 30), (0, 30))
        side.poly((16, 0), (26, 12), (26, 30), (16, 30))
    p.gem(0, -8, 6, fill=CUT)


def _bowl(p: _Pen, r: float) -> None:
    """A bowling ball."""
    p.gem(0, 0, r, 12, fill=p.accent, gap=5)
    for x, y in ((-.4, -.35), (.1, -.5), (0, .05)):
        p.gem(x * r, y * r, .2 * r, 4, 45, fill=CUT)


def _tag(p: _Pen) -> None:
    """A price tag, from its hole at (0, 0) down."""
    p.poly((0, -14), (14, 0), (14, 32), (-14, 32), (-14, 0), fill=p.accent, gap=5)
    p.gem(0, 0, 5, 4, 45, fill=CUT)


def _heart(p: _Pen, fill: Optional[Colour] = None) -> None:
    """From -38 to 42, and 42 to each side."""
    p.poly((0, -22), (14, -38), (32, -36), (42, -18), (34, 6), (0, 42), (-34, 6), (-42, -18), (-32, -36),
           (-14, -38), fill=fill)


def _zed(p: _Pen, r: float, fill: Optional[Colour] = None) -> None:
    """Somebody is asleep."""
    p = p.at(0, 0, scale=r)
    p.poly((-1, -1), (1, -1), (1, -.5), (-.25, .5), (1, .5), (1, 1), (-1, 1), (-1, .5), (.25, -.5), (-1, -.5),
           fill=fill)


# ---------------------------------------------------------------------------
# Rare enough to be told whenever they happen
# ---------------------------------------------------------------------------

@_icon("ace", RARE)
def _ace(p):
    """A spade that is a skull, and the five it took."""
    p.poly((50, 8), (82, 38), (82, 54), (70, 64), (64, 64), (64, 73), (36, 73), (36, 64), (30, 64), (18, 54),
           (18, 38))
    for side in p.both(50, 44):
        side.poly((5, -1), (21, -8), (21, 6), (13, 11), (5, 7), fill=CUT)
        side.poly((3, 20), (7.5, 20), (7.5, 30), (3, 30), fill=CUT)
    p.poly((50, 51), (54, 58), (46, 58), fill=CUT)
    for x in (20, 35, 50, 65, 80):
        p.poly((x - 3, 79), (x + 7, 79), (x + 3, 90), (x - 7, 90), fill=p.accent)


@_icon("knife", RARE)
def _knife(p):
    p = p.at(48, 52, 45)
    p.poly((-3, -52), (10, -32), (10, 9), (-10, 9), (-10, -36))
    p.poly((-4, -26), (2, -32), (2, 2), (-4, 2), fill=CUT)
    p.poly((-19, 13), (19, 13), (15, 21), (-15, 21))
    p.poly((-7, 25), (7, 25), (9, 48), (0, 54), (-9, 48), fill=p.accent)
    for y in (31, 39):
        p.bar((-10, y + 3), (10, y - 3), width=3, fill=CUT)


@_icon("ninja", RARE)
def _ninja(p):
    """A hood with nothing but eyes, and the ends of its headband."""
    p.poly((66, 34), (92, 20), (86, 38), (70, 43), fill=p.accent)
    p.poly((68, 47), (95, 48), (84, 62), (66, 55), fill=p.accent)
    p.poly((30, 12), (56, 12), (74, 30), (76, 52), (66, 74), (43, 90), (20, 74), (10, 52), (12, 30), gap=4)
    p.poly((14, 36), (72, 36), (69, 57), (17, 57), fill=CUT)
    for side in p.both(43, 46):
        side.poly((4, 3), (24, -6), (21, 6), (8, 9), fill=p.accent)


@_icon("clutch", RARE)
def _clutch(p):
    """It's in the genes."""
    p = p.at(50, 50, 22, .92)
    back = (19, -45), (19, -34), (-19, -10), (-19, 10), (19, 34), (19, 45)
    for y, half in ((-40, 14), (-5, 14), (5, 14), (40, 14)):
        p.box(-half, y - 2.7, half, y + 2.7, fill=p.accent)
    p.bar(*back, width=10)
    for side in (1, -1):
        p.bar((-9, -27.7 * side), (9, -16.3 * side), width=19, fill=CUT)
    p.bar(*[(-x, y) for x, y in back], width=10)


@_icon("play", RARE)
def _play(p):
    """Play it again: the star of the match, with a play button on it."""
    p.star(50, 53, 48, inner=.6)
    p.poly((38, 33), (70, 54), (38, 75), fill=p.accent, gap=5)


@_icon("army", RARE)
def _army(p):
    """A helmet with a star on it, over eyes that mean it."""
    p.poly((14, 46), (22, 26), (38, 12), (62, 12), (78, 26), (86, 46), (94, 58), (6, 58))
    p.star(50, 36, 15, fill=p.accent, gap=4)
    p.poly((20, 63), (80, 63), (74, 82), (58, 92), (42, 92), (26, 82))
    for side in p.both(50, 70):
        side.poly((4, 4), (22, -2), (19, 7), (8, 10), fill=CUT)


@_icon("one_bullet", RARE)
def _one_bullet(p):
    """One, and one for free."""
    for x, fill in ((24, p.ink), (76, p.accent)):
        p.poly((x, 8), (x + 13, 28), (x + 13, 42), (x - 13, 42), (x - 13, 28), fill=fill)
        p.box(x - 13, 47, x + 13, 77, fill=fill)
        p.box(x - 13, 82, x + 13, 90, fill=fill)
    p.box(41, 58, 59, 65)
    p.box(46.5, 52.5, 53.5, 70.5)


@_icon("denied", RARE)
def _denied(p):
    """Stop, says the hand."""
    p.gem(50, 50, 46, fill=p.accent)
    p.gem(50, 50, 39)
    for x, y in ((36.5, 34), (45.5, 25), (54.5, 25), (63.5, 33)):
        p.box(x - 3.6, y, x + 3.6, 56, fill=CUT)
    p.poly((32.9, 53), (67.1, 53), (67.1, 66), (59, 77), (43, 77), (32.9, 66), fill=CUT)
    p.poly((36, 72), (21, 57), (26, 51), (38, 60), fill=CUT)


@_icon("arena", RARE)
def _arena(p):
    """The door is right there."""
    p.box(28, 18, 74, 90, fill=p.accent)
    p.bar((22, 90), (22, 13), (78, 13), (78, 90), width=9)
    p.poly((22, 13), (57, 27), (57, 97), (22, 86), gap=4)
    p.gem(48, 61, 4.5, 4, 45, fill=CUT)


@_icon("ace_thief", RARE)
def _ace_thief(p):
    """A raccoon: a brow, a mask from ear to ear with a stripe down its middle, and a pointed muzzle."""
    for side in p.both(50, 48):
        side.poly((15, -27), (22, -38), (34, -38), (40, -27), (37, -13))
        side.poly((24, -28), (27, -32), (32, -32), (34, -27), (33, -21), fill=CUT)
        side.poly((4, -27), (12, -27), (35, -10), (41, 0), (22, -8), (12, -5), (4, 6))
        side.poly((42, 6), (44, 16), (26, 24), (22, 18), (33, 13))
        side.poly((0, 11), (5, 10), (14, 17), (20, 21), (22, 27), (8, 42), (0, 42))
        side.poly((10, 4), (25, -2), (28, 6), (17, 12), fill=p.accent)
    p.poly((42, 74), (58, 74), (53, 82), (47, 82), fill=CUT)


@_icon("haunting", RARE)
def _haunting(p):
    """A ghost."""
    p.poly((38, 9), (62, 9), (78, 24), (82, 50), (90, 86), (74, 78), (62, 92), (50, 79), (38, 92), (26, 78),
           (10, 86), (18, 50), (22, 24))
    for side in p.both(50, 40):
        side.poly((5, -4), (21, -12), (21, 4), (13, 10), (5, 7), fill=p.accent)
    p.poly((43, 57), (57, 57), (54, 69), (46, 69), fill=CUT)


@_icon("kneecaps", RARE)
def _kneecaps(p):
    """That needs a plaster, or two."""
    for turn, fill in ((-45, p.accent), (45, p.ink)):
        plaster = p.at(50, 50, turn)
        plaster.box(-54, -15, 54, 15, 8, fill=fill, gap=5)
    plaster.box(-14, -8, 14, 8, fill=CUT)


# ---------------------------------------------------------------------------
# Fights
# ---------------------------------------------------------------------------

@_icon("first_kills", FIGHT)
def _first_kills(p):
    """A boot, and a door that was in the way."""
    p.at(80, 46, -14).box(-9, -38, 9, 1, fill=p.accent)
    p.at(80, 54, 14).box(-9, 1, 9, 38, fill=p.accent)
    p = p.at(40, 50, -20, .97)
    p.poly((-24, -38), (6, -38), (6, -12), (30, -4), (37, 6), (37, 16), (-24, 16), gap=5)
    p.poly((-24, 20), (37, 20), (37, 28), (-4, 28), (-8, 36), (-24, 36), gap=4)
    for y in (-28, -17):
        p.box(-6, y - 2.5, 8, y + 2.5, fill=CUT)


@_icon("trades", FIGHT)
def _trades(p):
    """Dark glasses, a suit and a tie."""
    p.poly((36, 8), (64, 8), (71, 22), (67, 44), (57, 56), (43, 56), (33, 44), (29, 22))
    p.box(26, 22, 74, 27, fill=CUT)
    for side in p.both(50, 0):
        side.poly((2, 24), (20, 24), (17, 38), (6, 38), fill=CUT)
        side.poly((15, 58), (35, 68), (40, 89), (4, 89))
    p.poly((44, 61), (56, 61), (53, 68), (58, 89), (42, 89), (47, 68), fill=p.accent, gap=3)


@_icon("last_alive", FIGHT)
def _last_alive(p):
    """Horns, a scowl and fangs."""
    for side in p.both(50, 52):
        side.poly((13, -18), (30, -22), (32, -44), (44, -20), (36, 0), (28, -8))
        side.poly((0, -14), (12, -14), (26, -4), (30, 10), (20, 30), (0, 40))
        side.poly((4, 6), (23, -3), (21, 8), (10, 13), fill=p.accent)
        side.poly((0, 19), (15, 19), (10, 30), (5, 24), (0, 24), fill=CUT)


@_icon("multikills", FIGHT)
def _multikills(p):
    """A film with a kill in it."""
    p.box(8, 12, 92, 88, 12)
    for x in (28, 50, 72):
        for y in (16, 76):
            p.box(x - 6, y, x + 6, y + 8, fill=CUT)
    p.box(17, 29, 83, 71, fill=CUT)
    _skull(p.at(50, 51, scale=.72), p.accent)


@_icon("streak", FIGHT)
def _streak(p):
    p.poly((54, 6), (62, 26), (74, 36), (82, 56), (76, 76), (62, 91), (38, 91), (24, 76), (18, 56), (28, 36),
           (36, 48), (44, 30))
    p.poly((52, 46), (66, 66), (60, 80), (50, 86), (40, 80), (36, 68), fill=p.accent, gap=4)


@_icon("victim", FIGHT)
def _victim(p):
    """Somebody lives in that head."""
    p.poly((30, 6), (70, 6), (88, 24), (88, 56), (75, 70), (75, 92), (25, 92), (25, 70), (12, 56), (12, 24))
    p.poly((50, 11), (74, 33), (68, 33), (68, 50), (32, 50), (32, 33), (26, 33), fill=CUT)
    p.poly((50, 17), (65, 31), (63, 31), (63, 46), (55, 46), (55, 35), (45, 35), (45, 46), (37, 46), (37, 31),
           (35, 31), fill=p.accent)
    for side in p.both(50, 60):
        side.poly((5, -1), (22, -7), (28, -5), (24, 8), (10, 10), fill=CUT)
        side.box(4, 21, 10, 32, fill=CUT)


@_icon("giant", FIGHT)
def _giant(p):
    """The crown of the other team's best, broken."""
    for x, half in ((-1, p.at(43, 53, -10, .95)), (1, p.at(57, 56, 13, .95))):
        half.poly((x * 34, -22), (x * 17, -4), (0, -32), (6, -14), (-4, 0), (6, 10), (0, 18), (x * 30, 18))
        half.poly((1, 23), (x * 30, 23), (x * 29, 32), (-1, 32), fill=p.accent)


@_icon("damage", FIGHT)
def _damage(p):
    """On its cable, going through a wall."""
    for row, ends in enumerate(((66, 94), (66, 78, 94), (66, 94), (66, 78, 94))):
        for x, x2 in zip(ends, ends[1:]):
            p.box(x + 1.5, 20 + 18 * row, x2 - 1.5, 34 + 18 * row, fill=p.accent)
    p.bar((14, 8), (40, 52), width=7, gap=4)
    p.gem(43, 60, 30, 10, gap=5)
    p.poly((29, 52), (38, 42), (42, 46), (34, 56), fill=CUT)


@_icon("robin_hood", FIGHT)
def _robin_hood(p):
    p = p.at(45, 55, -45)
    p.bar((-6, -42), (12, -26), (20, 0), (12, 26), (-6, 42), width=9)
    p.bar((-5, -38), (-22, 0), (-5, 38), width=4)
    p.box(-38, -4, 34, 4, fill=p.accent, gap=3)
    p.poly((30, -13), (52, 0), (30, 13), fill=p.accent, gap=3)


@_icon("far", FIGHT)
def _far(p):
    """An eagle that has seen something."""
    p.poly((16, 90), (10, 58), (22, 28), (44, 10), (62, 14), (67, 24), (58, 50), (68, 64), (72, 86), (58, 76),
           (48, 92), (38, 78), (28, 92))
    p.poly((71, 20), (86, 30), (93, 48), (87, 68), (78, 54), (62, 50), fill=p.accent)
    p.poly((40, 28), (62, 38), (56, 45), (46, 42), fill=CUT)


@_icon("kobe", FIGHT)
def _kobe(p):
    """Nothing but net."""
    for x, x2 in ((22, 42), (41, 62), (59, 38), (78, 58)):
        p.bar((x, 56), (x2, 92), width=5)
    p.box(14, 48, 86, 57)
    p.gem(50, 24, 20, 12, fill=p.accent)
    p.bar((32, 14), (68, 34), width=3.5, fill=CUT)
    p.bar((40, 42), (60, 6), width=3.5, fill=CUT)


@_icon("early", FIGHT)
def _early(p):
    """The one that gets the worm."""
    p.poly((8, 36), (30, 44), (44, 30), (52, 14), (70, 14), (78, 28), (74, 52), (58, 70), (36, 72), (20, 60))
    p.poly((26, 54), (54, 46), (44, 62), fill=CUT)
    p.gem(66, 25, 4.5, 4, 45, fill=CUT)
    p.poly((82, 22), (95, 31), (81, 38))
    for x in (38, 54):
        p.bar((x, 73), (x, 89), (x + 9, 89), width=5.5)
    p.bar((90, 40), (82, 50), (91, 60), (82, 70), (90, 80), width=7, fill=p.accent)


@_icon("blink", FIGHT)
def _blink(p):
    """Eyes shut at the wrong moment."""
    p.bar((16, 28), (50, 13), (84, 28), width=9, fill=p.accent)
    p.bar((10, 38), (30, 56), (50, 61), (70, 56), (90, 38), width=11)
    for side in p.both(50, 0):
        side.bar((30, 54), (42, 68), width=8)
        side.bar((15, 62), (21, 79), width=8)
    p.box(46, 64, 54, 86)


@_icon("real_agent", FIGHT)
def _real_agent(p):
    """A rank of its own, and genuine."""
    for side in p.both(50, 50):
        side.poly((27, -14), (44, -30), (44, -10), (27, 10), fill=p.accent)
        side.poly((27, 17), (42, 0), (38, 20), (22, 34), fill=p.accent)
    p.poly((50, 4), (74, 26), (74, 62), (50, 95), (26, 62), (26, 26), gap=4)
    p.bar((37, 46), (47, 57), (64, 34), width=9, fill=CUT)


@_icon("complicated", FIGHT)
def _complicated(p):
    """A pretzel."""
    p.bar((38, 28), (26, 15), (10, 26), (10, 52), (28, 74), (50, 80), (72, 74), (90, 52), (90, 26), (74, 15),
          (62, 28), width=11)
    for side in p.both(50, 0):
        side.bar((8, 38), (-26, 85), width=18, fill=CUT)
        side.bar((15.5, 22), (-26, 85), width=11)


@_icon("evil_twin", FIGHT)
def _evil_twin(p):
    """The same face twice, and one of them has horns."""
    left, right = p.at(28, 58, scale=.95), p.at(72, 58, scale=.95)
    for side in right.both(0, 0):
        side.poly((6, -31), (12, -48), (22, -34), (20, -20), (12, -29), fill=p.accent)
    _head(left)
    _head(right, p.accent)
    for side in right.both(0, -12):
        side.poly((3, 3), (14, -5), (13, 5), (6, 8), fill=CUT)
    for side in left.both(0, -12):
        side.box(4, -3, 12, 5, fill=CUT)


@_icon("cheat_code", FIGHT)
def _cheat_code(p):
    """A controller."""
    p.poly((26, 26), (74, 26), (90, 42), (96, 78), (84, 86), (66, 68), (34, 68), (16, 86), (4, 78), (10, 42))
    p.box(22, 42, 44, 50, fill=CUT)
    p.box(29, 35, 37, 57, fill=CUT)
    p.gem(62, 52, 7, fill=p.accent)
    p.gem(76, 41, 7, fill=p.accent)


@_icon("chaos", FIGHT)
def _chaos(p):
    """Arrows every way at once."""
    for k in range(8):
        arrow, fill = p.at(50, 50, 45 * k), None if k % 2 else p.accent
        arrow.box(6, -4, 32, 4, fill=fill)
        arrow.poly((28, -13), (47, 0), (28, 13), fill=fill)
    p.gem(50, 50, 13, gap=4)


@_icon("headhunter", FIGHT)
def _headhunter(p):
    """Lined up."""
    _head(p.at(50, 51, scale=.62))
    p.ring(50, 50, 37, 0, 360, 7, p.accent)
    for turn in (0, 90, 180, 270):
        p.at(50, 50, turn).box(-3.5, -47, 3.5, -29, fill=p.accent)


@_icon("tenderizer", FIGHT)
def _tenderizer(p):
    """A mallet with teeth, and what is under it."""
    p.poly((10, 74), (28, 66), (72, 68), (92, 76), (86, 90), (20, 92), fill=p.accent)
    p.gem(74, 79, 6, 6, fill=CUT)
    p = p.at(44, 40, -20)
    p.box(16, -8, 54, 4)
    p.box(-26, -24, 16, 12)
    for x in (-26, -12, 2):
        p.poly((x, 12), (x + 14, 12), (x + 7, 23))


# ---------------------------------------------------------------------------
# When it mattered
# ---------------------------------------------------------------------------

@_icon("one_v_one", MOMENT)
def _one_v_one(p):
    """Two blades, crossed."""
    for turn, fill in ((-45, p.accent), (45, p.ink)):
        blade = p.at(50, 50, turn)
        blade.poly((0, -57), (7, -46), (7, 24), (-7, 24), (-7, -46), fill=fill, gap=4)
        blade.box(-17, 25, 17, 33, fill=fill, gap=3)
        blade.box(-5, 33, 5, 52, fill=fill)


@_icon("overtime", MOMENT)
def _overtime(p):
    """A stopwatch with time added."""
    p.gem(50, 58, 36)
    p.gem(50, 58, 26, fill=CUT)
    p.box(38, 5, 62, 14)
    p.box(45, 14, 55, 24)
    p.at(80, 24, 45).box(-7, -5, 7, 5)
    p.box(35, 53.5, 65, 62.5, fill=p.accent)
    p.box(45.5, 43, 54.5, 73, fill=p.accent)


@_icon("second_wind", MOMENT)
def _second_wind(p):
    p.bar((8, 35), (46, 35), (58, 24), (50, 12), (36, 12), width=9)
    p.bar((8, 51), (78, 51), (90, 38), (80, 25), (68, 25), width=9, fill=p.accent)
    p.bar((20, 67), (56, 67), (68, 78), (60, 90), (46, 90), width=9)


@_icon("pistols", MOMENT)
def _pistols(p):
    p.star(17, 34, 16, 8, .45, fill=p.accent)
    p.at(59, 54).gun("Classic", 72, gap=4)


@_icon("post_plant", MOMENT)
def _post_plant(p):
    """The spike, planted."""
    for side in p.both(50, 66):
        side.poly((2, 0), (14, -14), (28, -20), (44, -18), (36, -6), (22, 0))
    _spike(p.at(50, 38, scale=.78))
    p.box(24, 70, 76, 79, fill=p.accent, gap=4)
    p.poly((29, 83), (71, 83), (65, 96), (35, 96), fill=p.accent)


@_icon("attack", MOMENT)
def _attack(p):
    """A cannon at the gates."""
    p.at(44, 48, -28).poly((-14, -17), (28, -12), (28, 12), (-14, 17))
    p.at(44, 48, -28).box(32, -17, 43, 17)
    p.gem(37, 67, 25, gap=5)
    p.gem(37, 67, 14, fill=CUT)
    p.gem(37, 67, 6)
    p.gem(89, 20, 8, fill=p.accent)


@_icon("defense", MOMENT)
def _defense(p):
    for row, ends in enumerate(((8, 46, 92), (8, 26, 72, 92), (8, 50, 92))):
        for k, (x, x2) in enumerate(zip(ends, ends[1:])):
            y = 17 + 23 * row
            p.box(x + 2, y, x2 - 2, y + 19, 5, fill=p.accent if (row, k) == (1, 1) else None)


@_icon("last_second", MOMENT)
def _last_second(p):
    """The spike, its red wire and its blue one."""
    _spike(p.at(50, 51, scale=.9))
    for side, fill in zip(p.both(50, 0), (SKY, RED)):
        side.bar((29, 12), (29, 34), (39, 44), (39, 62), (22, 76), (12, 76), width=8, fill=fill, gap=3)


@_icon("procrastinator", MOMENT)
def _procrastinator(p):
    """It will get there."""
    p.poly((8, 86), (16, 74), (60, 74), (70, 64), (72, 42), (86, 38), (92, 48), (88, 74), (76, 86))
    for x, x2 in ((76, 70), (85, 90)):
        p.bar((x, 42), (x2, 20), width=5.5)
    p.gem(42, 46, 30, fill=p.accent, gap=5)
    p.bar((43, 46), (52, 46), (52, 36), (34, 36), (30, 42), (30, 58), (44, 62), (58, 60), width=5.5, fill=CUT)


# ---------------------------------------------------------------------------
# For the team
# ---------------------------------------------------------------------------

@_icon("wingman", TEAM)
def _wingman(p):
    for side in p.both(50, 48):
        side.poly((14, -18), (48, -29), (41, -14), (14, -5))
        side.poly((14, 0), (40, -9), (33, 5), (14, 12))
        side.poly((14, 17), (32, 10), (25, 23), (12, 29))
    p.poly((50, 18), (61, 32), (61, 60), (50, 80), (39, 60), (39, 32), fill=p.accent)
    p.poly((50, 35), (55, 46), (50, 57), (45, 46), fill=CUT)


@_icon("clingy", TEAM)
def _clingy(p):
    """A koala and its tree."""
    p.poly((12, 5), (28, 5), (31, 95), (17, 95), fill=p.accent)
    p.poly((46, 70), (78, 68), (88, 84), (78, 95), (48, 95))
    for x in (40, 84):
        p.gem(x, 23, 13)
    p.poly((44, 16), (78, 16), (90, 36), (86, 56), (72, 67), (50, 67), (36, 56), (33, 36), gap=4)
    p.poly((56, 38), (68, 38), (71, 54), (62, 60), (53, 54), fill=CUT)
    for x in (45, 79):
        p.gem(x, 36, 5.5, 4, 45, fill=CUT)
    p.bar((9, 76), (58, 82), width=14, gap=4)


@_icon("yoink", TEAM)
def _yoink(p):
    """The claw, and what it took from somebody."""
    p.box(45, 4, 55, 20)
    p.poly((36, 18), (64, 18), (70, 30), (30, 30))
    for side in p.both(50, 50):
        side.poly((14, -16), (27, -16), (42, 4), (40, 24), (16, 44), (12, 34), (29, 18), (30, 6))
    _skull(p.at(50, 59, scale=.68), p.accent)


@_icon("plants", TEAM)
def _plants(p):
    """The spike on the back of a lorry."""
    _spike(p.at(36, 34, scale=.66))
    p.poly((62, 28), (80, 28), (94, 48), (94, 76), (8, 76), (8, 66), (62, 66))
    p.poly((69, 36), (76, 36), (85, 49), (69, 49), fill=CUT)
    for x in (28, 76):
        p.gem(x, 79, 13, fill=p.accent, gap=4)


@_icon("defuses", TEAM)
def _defuses(p):
    """The spike, three quarters defused."""
    p.ring(50, 50, 42, -90, 180, 9, p.accent)
    _spike(p.at(50, 50, scale=.66))


@_icon("casts", TEAM)
def _casts(p):
    """A belt with pouches."""
    p.box(2, 32, 98, 48)
    for x in (6, 68):
        p.box(x, 53, x + 26, 82, 5)
    p.gem(50, 42, 25, 6, 30, fill=p.accent, gap=5)
    p.gem(50, 42, 10, 6, 30, fill=CUT)


@_icon("taken", TEAM)
def _taken(p):
    """Heavy armour, and somebody is it."""
    p.poly((50, 5), (62, 13), (78, 15), (76, 56), (50, 95), (24, 56), (22, 15), (38, 13))
    for side in p.both(50, 0):
        side.poly((33, 18), (45, 24), (42, 52), (31, 62), fill=p.accent)
    p.gem(50, 33, 11, fill=CUT)
    p.poly((38, 48), (62, 48), (68, 58), (50, 82), (32, 58), fill=CUT)


@_icon("reliable", TEAM)
def _reliable(p):
    """A cog that does its job."""
    for k in range(8):
        p.at(50, 50, 45 * k).poly((-11, -30), (-8, -47), (8, -47), (11, -30))
    p.gem(50, 50, 36, 16)
    p.gem(50, 50, 24, 16, fill=CUT)
    p.bar((36, 50), (47, 61), (66, 38), width=9, fill=p.accent, gap=3)


@_icon("double_double", TEAM)
def _double_double(p):
    """One ball for the kills, and one for the assists."""
    for x, y, fill in ((66, 34, p.accent), (35, 65, p.ink)):
        p.gem(x, y, 29, 12, fill=fill, gap=5)
        p.box(x - 30, y - 2, x + 30, y + 2, fill=CUT)
        for side in p.both(x, y):
            side.bar((24, -22), (11, -9), (11, 9), (24, 22), width=4, fill=CUT)


@_icon("point_guard", TEAM)
def _point_guard(p):
    """A play drawn on a board."""
    p.ring(24, 74, 13, width=9)
    for turn in (45, -45):
        p.at(74, 72, turn).box(-17, -4.5, 17, 4.5)
    p.bar((24, 52), (24, 36), (36, 24), (66, 24), width=9, fill=p.accent)
    p.poly((62, 7), (90, 24), (62, 41), fill=p.accent)


@_icon("full_service", TEAM)
def _full_service(p):
    """The bell on the counter, ringing."""
    p.box(44, 38, 56, 48)
    p.poly((20, 76), (24, 60), (38, 48), (62, 48), (76, 60), (80, 76))
    p.box(14, 81, 86, 91)
    p.box(45, 8, 55, 28, fill=p.accent)
    for side in p.both(50, 0):
        side.bar((22, 34), (33, 18), width=9, fill=p.accent)


@_icon("survived", TEAM)
def _survived(p):
    p.bar((66, 88), (88, 82), (90, 62), (78, 48), width=9, fill=p.accent)
    p.poly((32, 48), (58, 48), (72, 70), (72, 93), (18, 93), (20, 70), gap=3)
    p.poly((22, 6), (36, 18), (54, 18), (68, 6), (71, 32), (60, 46), (45, 52), (30, 46), (19, 32), gap=3)
    for side in p.both(45, 32):
        side.poly((5, 2), (17, -5), (15, 5), (8, 7), fill=CUT)


# ---------------------------------------------------------------------------
# How they did it
# ---------------------------------------------------------------------------

@_icon("sidearm", STYLE)
def _sidearm(p):
    """A rocket in a pocket."""
    _rocket(p.at(52, 34, 14))
    p.poly((20, 48), (80, 48), (80, 82), (50, 97), (20, 82), fill=p.accent, gap=4)
    p.bar((28, 48), (28, 77), (50, 88), (72, 77), (72, 48), width=3, fill=CUT)
    p.box(20, 56, 80, 59, fill=CUT)


@_icon("ability", STYLE)
def _ability(p):
    """An ultimate, charged."""
    for start in (-70, 50, 170):
        p.ring(50, 50, 41, start, start + 100, 9)
    p.poly((60, 10), (28, 55), (46, 55), (39, 90), (72, 42), (54, 42), fill=p.accent, gap=4)


@_icon("unarmoured", STYLE)
def _unarmoured(p):
    """Down to the underwear."""
    p.box(16, 16, 84, 31, fill=p.accent)
    p.poly((18, 36), (82, 36), (92, 84), (58, 84), (50, 60), (42, 84), (12, 84))
    for x, y in ((32, 50), (55, 47), (74, 55), (26, 70), (77, 74)):
        p.gem(x, y, 6, 4, 45, fill=CUT)


@_icon("commitment", STYLE)
def _commitment(p):
    """A ring in two halves."""
    p.ring(42, 65, 25, 95, 275, 11)
    p.ring(58, 65, 25, -95, 85, 11)
    p.poly((34, 5), (66, 5), (80, 20), (50, 46), (20, 20), fill=p.accent, gap=4)
    p.bar((24, 21), (76, 21), width=3.5, fill=CUT)


@_icon("soulmates", STYLE)
def _soulmates(p):
    """The arrow was a bullet."""
    _heart(p.at(50, 50, scale=.98))
    shot = p.at(50, 50, -35)
    shot.poly((-46, -9), (24, -9), (40, -5), (52, 0), (40, 5), (24, 9), (-46, 9), fill=p.accent, gap=4)
    shot.box(-35, -10, -31, 10, fill=CUT)


@_icon("lease", STYLE)
def _lease(p):
    """The key to the house."""
    p = p.at(53, 47, 45)
    p.poly((0, -46), (25, -22), (25, 6), (-25, 6), (-25, -22))
    p.gem(0, -16, 9, 4, 45, fill=CUT)
    p.box(-6, 10, 6, 54, fill=p.accent)
    p.box(6, 25, 18, 34, fill=p.accent)
    p.box(6, 43, 21, 54, fill=p.accent)


@_icon("retirement", STYLE)
def _retirement(p):
    """A piggy bank."""
    p.gem(42, 17, 16, fill=p.accent)
    _credits(p.at(42, 17), 6.4, CUT)
    p.bar((16, 56), (8, 48), (12, 40), width=6)
    p.poly((24, 40), (58, 40), (72, 28), (76, 42), (84, 52), (94, 52), (94, 67), (84, 70), (76, 78), (76, 92),
           (62, 92), (60, 82), (40, 82), (38, 92), (24, 92), (22, 78), (13, 66), (14, 52))
    p.box(32, 46, 54, 51, fill=CUT)
    p.gem(70, 56, 5, 4, 45, fill=CUT)


@_icon("bargain", STYLE)
def _bargain(p):
    """Scissors, along the dotted line."""
    for x in (10, 30, 50, 70):
        p.box(x, 82, x + 13, 89, fill=p.accent)
    for side in p.both(50, 42):
        side.poly((-4, 2), (24, -36), (28, -24), (8, 10))
        side.ring(-20, 20, 11, width=7)


@_icon("balanced", STYLE)
def _balanced(p):
    """As all things should be."""
    p.gem(50, 14, 8, fill=p.accent)
    p.box(46, 20, 54, 84)
    p.box(10, 26, 90, 33)
    p.poly((36, 84), (64, 84), (72, 93), (28, 93))
    for side in p.both(50, 0):
        side.bar((16, 62), (30, 32), (44, 62), width=3.5)
        side.poly((12, 60), (48, 60), (41, 72), (19, 72), fill=p.accent)


@_icon("thrift", STYLE)
def _thrift(p):
    """Second hand, on a hanger."""
    p.bar((41, 14), (50, 7), (59, 14), (50, 24), (50, 32), width=6)
    p.bar((10, 54), (50, 32), (90, 54), width=7)
    p.at(50, 65).gun("Vandal", 92, gap=3)
    _tag(p.at(73, 66, -12, .8))


# ---------------------------------------------------------------------------
# Guns with a title of their own
# ---------------------------------------------------------------------------

@_icon("gun:Op diff", GUN)
def _operator(p):
    """What you see just before it goes off."""
    p.ring(50, 50, 33, fill=p.accent)
    for turn in (0, 90, 180, 270):
        p.at(50, 50, turn).box(22, -3, 46, 3, fill=p.accent)
    p.at(50, 52, 32, mirror=True).gun("Operator", 104, (.27, 1), gap=4)


@_icon("gun:New sheriff in town", GUN)
def _sheriff(p):
    p.star(50, 29, 25, fill=p.accent)
    for x, y in _around(50, 29, 24, 5, -90):
        p.gem(x, y, 5, fill=p.accent)
    p.at(50, 74).gun("Sheriff", 82, gap=3)


@_icon("gun:Judge and jury", GUN)
def _judge(p):
    """Justice, weighed."""
    p.box(45, 40, 55, 84)
    p.poly((28, 93), (36, 82), (64, 82), (72, 93))
    for side in p.both(50, 0):
        side.bar((17, 64), (31, 40), (45, 64), width=5, fill=p.accent)
        side.poly((13, 62), (49, 62), (39, 76), (23, 76), fill=p.accent)
    p.at(50, 26).gun("Judge", 94, gap=3)


@_icon("gun:Bullet hose", GUN)
def _odin(p):
    """There is a lot more where that came from."""
    p.at(50, 26).gun("Odin", 95, (.2, 1))
    for x in (17.5, 39, 60.5, 82):
        p.poly((x, 49), (x + 8, 61), (x + 8, 77), (x - 8, 77), (x - 8, 61), fill=p.accent)
        p.box(x - 8, 82, x + 8, 90, fill=p.accent)


@_icon("gun:Marshal law", GUN)
def _marshal(p):
    """The hat."""
    p.poly((30, 44), (34, 14), (44, 8), (50, 14), (56, 8), (66, 14), (70, 44))
    p.box(29, 33, 71, 41, fill=p.accent)
    p.poly((6, 34), (24, 46), (76, 46), (94, 34), (84, 56), (16, 56))
    p.at(50, 76).gun("Marshal", 92, (.3, 1), gap=3)


@_icon("gun:Wanted outlaw", GUN)
def _outlaw(p):
    """The poster."""
    p.box(14, 6, 86, 95, 10)
    p.box(26, 15, 70, 25, fill=CUT)
    p.at(50, 47, -12).gun("Outlaw", 66, (.36, 1), CUT)
    _credits(p.at(35, 78), 6.5, CUT)
    p.box(50, 73, 76, 83, fill=CUT)


@_icon("gun:One-tap club", GUN)
def _guardian(p):
    """A tap, and one bullet."""
    p.poly((96, 22), (96, 42), (50, 42), (50, 51), (26, 51), (26, 34), (38, 22), fill=p.accent)
    p.box(62, 13, 74, 22, fill=p.accent)
    p.box(48, 4, 84, 13, fill=p.accent)
    p.box(28, 56, 48, 62)
    p.poly((28, 66), (48, 66), (48, 80), (38, 96), (28, 80))


@_icon("gun:Run and gun", GUN)
def _spectre(p):
    """It has legs."""
    p.at(52, 28).gun("Spectre", 82)
    p.bar((56, 48), (76, 62), (70, 84), width=10, gap=3)
    p.bar((46, 48), (32, 68), (12, 68), width=10, gap=3)
    p.poly((76, 80), (76, 91), (52, 91), (56, 83), fill=p.accent, gap=2)
    p.poly((16, 60), (7, 58), (4, 80), (14, 78), fill=p.accent, gap=2)


@_icon("gun:Killer bee", GUN)
def _stinger(p):
    """The gun is what it stings with."""
    p.at(37, 70, -20).gun("Stinger", 66, (0, .75))
    for x, turn in ((48, -30), (68, 12)):
        p.at(x, 34, turn).poly((0, 16), (-13, -4), (-9, -27), (9, -27), (13, -4))
    p = p.at(65, 54, -20)
    p.poly((-30, 0), (-14, -18), (12, -18), (30, -8), (30, 8), (12, 18), (-14, 18), fill=GOLD, gap=4)
    for x in (-15, -1, 13):
        p.box(x - 3.5, -20, x + 3.5, 20, fill=CUT)


@_icon("gun:Bulldog believer", GUN)
def _bulldog(p):
    """It fetches."""
    p.poly((34, 10), (66, 10), (82, 34), (80, 80), (64, 94), (36, 94), (20, 80), (18, 34))
    for side in p.both(50, 0):
        side.poly((18, 6), (38, 10), (46, 30), (34, 40), gap=4)
        side.poly((6, 34), (20, 28), (18, 38), (10, 41), fill=CUT)
    p.poly((40, 44), (60, 44), (54, 54), (46, 54), fill=CUT)
    p.at(50, 71).gun("Bulldog", 96, fill=p.accent, gap=4)


@_icon("gun:Buckeroo", GUN)
def _bucky(p):
    """A buck, over the gun that did it."""
    for side in p.both(50, 0):
        side.bar((7, 38), (21, 28), (26, 4), width=7)
        side.bar((22, 24), (38, 12), width=6)
        side.bar((14, 32), (9, 14), width=6)
        side.poly((10, 42), (30, 34), (26, 46), (13, 50))
    p.poly((38, 38), (62, 38), (64, 50), (57, 66), (55, 74), (45, 74), (43, 66), (36, 50))
    p.at(52, 85).gun("Bucky", 92, fill=p.accent)


@_icon("gun:Prison warden", GUN)
def _warden(p):
    """On guard in front of the bars."""
    for x in (15, 38.3, 61.6, 85):
        p.box(x - 5, 10, x + 5, 90, fill=p.accent)
    p.at(50, 50).gun("Warden", 98, (.2, 1), gap=6)


# ---------------------------------------------------------------------------
# For whoever led nothing worth telling
# ---------------------------------------------------------------------------

@_icon("hat_trick", STYLE)
def _hat_trick(p):
    """The hat, and the three it took."""
    p.poly((24, 8), (76, 8), (70, 56), (30, 56))
    p.poly((28, 40), (72, 40), (70.4, 52), (29.6, 52), fill=p.accent)
    p.poly((4, 48), (20, 56), (80, 56), (96, 48), (86, 68), (14, 68))
    for x in (30, 50, 70):
        p.poly((x - 3, 76), (x + 8, 76), (x + 3, 92), (x - 8, 92), fill=p.accent)


@_icon("helper", STYLE)
def _helper(p):
    """The piece that fits."""
    p.box(51, 24, 94, 76, fill=p.accent)
    p.gem(72, 20, 11, fill=p.accent)
    p.gem(54, 50, 17, fill=CUT)
    p.box(6, 24, 46, 76)
    p.gem(54, 50, 12)
    p.gem(26, 78, 11, fill=CUT)


@_icon("steady", STYLE)
def _steady(p):
    """Everybody else is lying down."""
    p.gem(50, 12, 11)
    for side in p.both(50, 0):
        side.poly((0, 27), (16, 27), (13, 52), (17, 75), (6, 75), (0, 56))
        side.bar((12, 31), (30, 40), (15, 52), width=7.5)
    for side in p.both(50, 87):
        side.poly((3, -5), (19, -7), (23, 0), (19, 6), (3, 5), fill=p.accent)
        side.gem(31, 0, 6.5, fill=p.accent)


@_icon("support", STYLE)
def _support(p):
    """It's the thought that counts."""
    p.poly((8, 58), (22, 52), (46, 60), (60, 60), (60, 69), (40, 70), (62, 73), (88, 58), (95, 65), (68, 88),
           (34, 88), (22, 82), (8, 84))
    _heart(p.at(52, 32, scale=.56), p.accent)


# ---------------------------------------------------------------------------
# All in good fun
# ---------------------------------------------------------------------------

@_icon("first_deaths", TEASE)
def _first_deaths(p):
    """The mark on a crash test dummy."""
    p.gem(50, 50, 45, 12)
    p.gem(50, 50, 36, 12, fill=CUT)
    p.gem(50, 50, 30, 12, fill=p.accent)
    for turn in (0, 180):
        p.at(50, 50, turn).poly((0, 0), (31, 0), (22, 22), (0, 31))
    p.box(48, 18, 52, 82, fill=CUT)
    p.box(18, 48, 82, 52, fill=CUT)


@_icon("priciest", TEASE)
def _priciest(p):
    """A gift, and it was all in there."""
    for side in p.both(50, 30):
        side.poly((0, 0), (10, -20), (28, -22), (30, -8), fill=p.accent)
    p.box(10, 32, 90, 47)
    p.box(16, 52, 84, 92)
    _credits(p.at(50, 72), 9, CUT)


@_icon("legs", TEASE)
def _legs(p):
    """A crocodile, and an ankle."""
    p.poly((54, 2), (74, 2), (74, 66), (90, 76), (90, 86), (54, 86), fill=p.accent)
    p.poly((4, 40), (12, 26), (26, 24), (34, 34), (86, 40), (84, 48), (30, 52), (22, 58), (30, 64), (82, 66),
           (82, 74), (28, 80), (8, 74), gap=4)
    for x in (36, 50, 64, 77):
        p.poly((x - 5, 47), (x + 5, 46.5), (x, 57))
        p.poly((x - 12, 66), (x - 2, 66), (x - 7, 56))
    p.gem(20, 36, 5, 4, 45, fill=CUT)


@_icon("temu", TEASE)
def _temu(p):
    """A paper bag of a mask, with its price still on."""
    p.poly((24, 26), (34, 14), (44, 24), (54, 14), (64, 24), (74, 14), (84, 26), (84, 88), (24, 88))
    p.poly((76, 40), (60, 46), (60, 54), (72, 54), fill=CUT)
    p.poly((50, 50), (32, 43), (35, 53), (47, 57), fill=CUT)
    p.poly((70, 74), (62, 65), (47, 68), (47, 74), (60, 71.5), (65, 79), fill=CUT)
    _tag(p.at(23, 60, 16))


@_icon("trust_fund", TEASE)
def _trust_fund(p):
    """It begins with a bottle."""
    p.poly((44, 4), (56, 4), (59, 15), (66, 22), (34, 22), (41, 15), fill=p.accent)
    p.box(28, 25, 72, 35, fill=p.accent)
    p.poly((34, 39), (66, 39), (72, 48), (72, 88), (66, 94), (34, 94), (28, 88), (28, 48))
    _credits(p.at(50, 67), 11, CUT)


@_icon("chef", TEASE)
def _chef(p):
    """The one they fed off."""
    p.poly((30, 36), (16, 30), (16, 14), (28, 7), (39, 11), (50, 3), (61, 11), (72, 7), (84, 14),
           (84, 30), (70, 36))
    for x in (41, 59):
        p.box(x - 1.8, 22, x + 1.8, 36, fill=CUT)
    p.box(30, 39, 70, 48, fill=p.accent)
    _skull(p.at(50, 75, scale=.8))


@_icon("left_on_read", TEASE)
def _left_on_read(p):
    """Seen, and that was it."""
    p.poly((22, 14), (94, 14), (94, 56), (82, 68), (50, 68), (28, 90), (28, 68), (6, 68), (6, 30))
    p.bar((18, 42), (31, 55), (52, 28), width=8.5, fill=CUT)
    p.bar((47, 50), (52, 55), (74, 28), width=8.5, fill=CUT)


@_icon("bystander", TEASE)
def _bystander(p):
    """With popcorn."""
    for x, y, r in ((30, 30, 12), (50, 20, 14), (70, 30, 12), (42, 36, 11), (59, 37, 11)):
        p.gem(x, y, r, 7, gap=2)
    p.poly((18, 44), (82, 44), (73, 93), (27, 93), gap=4)
    for x, x2 in ((32, 36), (58, 56)):
        p.poly((x, 44), (x + 13, 44), (x2 + 10, 93), (x2, 93), fill=p.accent)


@_icon("beeping", TEASE)
def _beeping(p):
    """The spike, and headphones."""
    p.bar((17, 58), (17, 34), (36, 14), (64, 14), (83, 34), (83, 58), width=9)
    for side in p.both(50, 0):
        side.poly((24, 48), (41, 48), (41, 78), (34, 85), (24, 85), gap=3)
    _spike(p.at(50, 58, scale=.66), p.accent, p.ink)


@_icon("left_chat", TEASE)
def _left_chat(p):
    """Muted."""
    p.poly((36, 14), (44, 6), (56, 6), (64, 14), (64, 46), (56, 54), (44, 54), (36, 46))
    p.bar((23, 38), (23, 50), (36, 66), (64, 66), (77, 50), (77, 38), width=7)
    p.box(46, 66, 54, 84)
    p.box(32, 83, 68, 91)
    p.bar((14, 14), (84, 86), width=10, fill=p.accent, gap=5)


@_icon("passenger", TEASE)
def _passenger(p):
    """A car that somebody else drives, for somebody with a crown."""
    p.poly((33, 32), (29, 9), (42, 20), (50, 5), (58, 20), (71, 9), (67, 32), fill=p.accent)
    p.poly((36, 37), (64, 37), (74, 54), (89, 59), (89, 81), (11, 81), (11, 59), (26, 54))
    p.poly((40, 43), (60, 43), (66, 54), (34, 54), fill=CUT)
    for side in p.both(50, 0):
        side.poly((14, 66), (32, 62), (32, 69), (17, 72), fill=CUT)
        side.poly((17, 81), (34, 81), (32, 92), (19, 92))


@_icon("refund", TEASE)
def _refund(p):
    """The receipt."""
    p.poly((18, 6), (82, 6), (82, 92), (71, 82), (61, 92), (50, 82), (39, 92), (29, 82), (18, 92))
    p.box(28, 17, 62, 24, fill=CUT)
    p.box(28, 30, 50, 37, fill=CUT)
    p.bar((72, 60), (72, 48), (32, 48), width=8, fill=p.accent, gap=4)
    p.poly((42, 33), (42, 63), (22, 48), fill=p.accent, gap=4)


@_icon("allergic", TEASE)
def _allergic(p):
    """No heads."""
    _head(p.at(50, 50))
    p.ring(50, 50, 41, width=9, fill=p.accent)
    p.bar((22, 22), (78, 78), width=9, fill=p.accent, gap=4)


@_icon("empty_calories", TEASE)
def _empty_calories(p):
    """A doughnut with a bite out of it."""
    p.gem(48, 50, 44, 12, fill=p.accent)
    p.poly((48, 12), (70, 17), (82, 32), (84, 50), (76, 64), (64, 70), (56, 82), (42, 78), (30, 80), (24, 66),
           (12, 56), (14, 34), (28, 17))
    for x, y, turn in ((32, 28, 40), (24, 48, 90), (38, 68, 20), (62, 62, -50)):
        p.at(x, y, turn).box(-6, -2.5, 6, 2.5, fill=CUT)
    p.gem(48, 48, 13, fill=CUT)
    for x, y, r in ((66, 10, 12), (80, 24, 15), (92, 42, 12)):
        p.gem(x, y, r, 7, fill=CUT)


@_icon("vegan", TEASE)
def _vegan(p):
    """No meat, and a carrot instead of a knife."""
    p = p.at(47, 53, 45)
    for turn in (-32, 0, 32):
        p.at(0, -20, turn).poly((-4, 0), (-7, -20), (0, -34), (7, -20), (4, 0))
    p.poly((-15, -18), (15, -18), (18, -8), (3, 52), (-3, 52), (-18, -8), fill=p.accent)
    for y, x, x2 in ((0, -18, -3), (12, 2, 16), (24, -12, 0)):
        p.box(x, y, x2, y + 4, fill=CUT)


@_icon("peaked", TEASE)
def _peaked(p):
    """In school."""
    p.poly((26, 52), (50, 66), (74, 52), (74, 72), (50, 85), (26, 72))
    p.poly((50, 14), (94, 37), (50, 60), (6, 37), gap=4)
    p.bar((50, 36), (82, 46), (82, 66), width=5, fill=p.accent, gap=3)
    p.poly((77, 64), (87, 64), (91, 82), (73, 82), fill=p.accent, gap=3)


@_icon("groundhog", TEASE)
def _groundhog(p):
    """Out of its hole again."""
    for side in p.both(50, 0):
        side.gem(24, 22, 10)
    p.poly((38, 10), (62, 10), (76, 26), (80, 48), (76, 72), (24, 72), (20, 48), (24, 26), gap=3)
    for side in p.both(50, 0):
        side.gem(13, 31, 6, 4, 45, fill=CUT)
    p.poly((41, 39), (59, 39), (50, 49), fill=CUT)
    for side in p.both(50, 0):
        side.bar((0, 47), (0, 53), (12, 57), width=3.5, fill=CUT)
        side.box(1, 57, 8, 66, fill=CUT)
        side.box(1, 57, 6, 64)
    p.poly((11, 90), (18, 74), (32, 68), (50, 74), (68, 68), (80, 74), (85, 90), fill=p.accent, gap=4)


@_icon("back_pain", TEASE)
def _back_pain(p):
    """From carrying."""
    p.gem(24, 30, 12)
    p.bar((34, 42), (56, 44), (68, 60), width=16)
    p.bar((66, 56), (62, 74), (68, 92), width=11)
    p.bar((60, 66), (50, 76), (50, 92), width=9)
    p.bar((34, 46), (24, 60), width=8)
    p.bar((16, 58), (24, 58), (24, 92), width=6, fill=p.accent, gap=2)
    p.star(72, 28, 19, 8, .45, fill=p.accent)


@_icon("peek", TEASE)
def _peek(p):
    """Just one."""
    p.poly((32, 8), (64, 8), (78, 22), (78, 60), (18, 60), (18, 22))
    for x in (35, 61):
        p.box(x - 11, 24, x + 11, 41, 5, fill=CUT)
        p.box(x - 1, 28, x + 7, 41, fill=p.accent)
    p.box(6, 48, 94, 66, fill=CUT)
    for y, ends in ((52, (6, 34, 62, 94)), (72, (6, 20, 48, 76))):
        for x, x2 in zip(ends, ends[1:]):
            p.box(x + 2, y, x2 - 2, y + 16, fill=p.accent)


@_icon("hr", TEASE)
def _hr(p):
    """It's marked urgent."""
    p.poly((6, 26), (90, 26), (90, 86), (6, 86))
    p.bar((4, 28), (48, 62), (92, 28), width=5, fill=CUT)
    p.gem(80, 24, 20, fill=p.accent, gap=4)
    p.poly((75, 11), (85, 11), (83, 26), (77, 26), fill=CUT)
    p.box(76.5, 30, 83.5, 36.5, fill=CUT)


@_icon("one_shot", TEASE)
def _one_shot(p):
    """The nose of somebody who says that."""
    p.poly((18, 12), (48, 8), (62, 22), (63, 42), (60, 64), (52, 72), (52, 92), (14, 92), (14, 70), (6, 50),
           (8, 26))
    p.poly((40, 30), (56, 24), (55, 34), (44, 38), fill=CUT)
    p.poly((44, 60), (60, 56), (60, 62), (46, 66), fill=CUT)
    p.poly((60, 40), (96, 34), (96, 44), (60, 54), fill=p.accent, gap=3)


@_icon("pacifist", TEASE)
def _pacifist(p):
    """Peace."""
    for x, turn in ((42, -14), (60, 14)):
        p.at(x, 56, turn).poly((-7, 0), (-7, -44), (-3, -49), (3, -49), (7, -44), (7, 0))
    p.poly((30, 54), (70, 54), (74, 72), (64, 92), (38, 92), (26, 74))
    p.poly((44, 58), (72, 52), (76, 62), (72, 70), (46, 72), fill=p.accent, gap=3)
    p.poly((24, 52), (34, 50), (36, 66), (26, 70), gap=3)


# ---------------------------------------------------------------------------
# What the whole squad did together
# ---------------------------------------------------------------------------

@_icon("team:heist", SQUAD)
def _heist(p):
    """The bag."""
    p.poly((34, 8), (44, 14), (50, 7), (56, 14), (66, 8), (61, 25), (39, 25))
    p.box(36, 28, 64, 35, fill=p.accent)
    p.poly((38, 38), (62, 38), (82, 58), (88, 78), (76, 92), (24, 92), (12, 78), (18, 58))
    _credits(p.at(50, 67), 11, CUT)


@_icon("team:run", SQUAD)
def _run(p):
    """It doesn't stop."""
    _bowl(p.at(63, 50), 33)
    for y, x, x2 in ((26, 12, 30), (42, 4, 24), (58, 10, 24), (74, 20, 32)):
        p.box(x, y - 4, x2, y + 4)


@_icon("team:untouched", SQUAD)
def _untouched(p):
    """Not a scratch on that shield."""
    p.poly((50, 6), (84, 18), (82, 56), (50, 94), (18, 56), (16, 18))
    p.star(50, 46, 28, 4, .3, fill=CUT)
    p.star(82, 78, 16, 4, .3, fill=p.accent, gap=3)


@_icon("team:first", SQUAD)
def _team_first(p):
    """A drop, and what it is worth."""
    p.poly((50, 5), (66, 30), (80, 52), (80, 70), (66, 90), (34, 90), (20, 70), (20, 52), (34, 30),
           fill=p.accent)
    p.bar((40, 48), (52, 40), (52, 76), width=10, fill=CUT)


@_icon("team:odds", SQUAD)
def _odds(p):
    """Two dice."""
    for x, y, turn, dots, fill in ((34, 64, -14, 6, p.ink), (67, 32, 18, 5, p.accent)):
        die = p.at(x, y, turn)
        die.box(-24, -24, 24, 24, 7, fill=fill, gap=4)
        for dot in ([(a, b) for a in (-9, 9) for b in (-14, 0, 14)] if dots == 6 else
                    [(-12, -12), (12, -12), (0, 0), (-12, 12), (12, 12)]):
            die.gem(*dot, 5, 4, 45, fill=CUT)


@_icon("team:traded", SQUAD)
def _traded(p):
    """Back to back."""
    for side, fill in zip(p.both(50, 0), (p.ink, p.accent)):
        side.gem(15, 17, 11, fill=fill)
        side.poly((2, 31), (24, 31), (26, 58), (30, 92), (18, 92), (13, 64), (13, 92), (2, 92), fill=fill)
        side.bar((20, 37), (36, 40), width=9, fill=fill)
        side.poly((32, 28), (50, 28), (50, 35), (42, 35), (40, 46), (32, 46), fill=fill)


@_icon("team:sweep", SQUAD)
def _sweep(p):
    """With a broom."""
    p.at(30, 28, 14).gun("Classic", 50, fill=p.accent)
    p = p.at(56, 50, 38)
    p.box(-4, -46, 4, 6)
    p.box(-14, 6, 14, 14)
    p.poly((-15, 17), (15, 17), (23, 42), (-23, 42))
    for x in (-10, 0, 10):
        p.poly((x - 1.5, 26), (x + 1.5, 26), (x * 1.5 + 2, 42), (x * 1.5 - 2, 42), fill=CUT)


@_icon("team:strike", SQUAD)
def _strike(p):
    for x, y, turn in ((21, 42, -38), (79, 42, 38), (50, 34, 5)):
        pin = p.at(x, y, turn, .72)
        pin.poly((-5, -40), (5, -40), (10, -31), (5, -16), (15, 6), (11, 36), (-11, 36), (-15, 6), (-5, -16),
                 (-10, -31))
        pin.box(-14, -16, 14, -11, fill=CUT)
    _bowl(p.at(50, 70), 22)


@_icon("team:project", SQUAD)
def _project(p):
    """One carries it, and the others are on it too."""
    p.gem(50, 50, 9, fill=p.accent)
    p.poly((36, 62), (64, 62), (60, 94), (40, 94), fill=p.accent)
    for side in p.both(50, 0):
        side.bar((11, 66), (24, 58), (24, 38), width=7, fill=p.accent)
    p.box(6, 30, 94, 38)
    for x in (20, 50, 80):
        p.gem(x, 9, 6)
        p.box(x - 9, 17, x + 9, 30)


@_icon("team:doubt", SQUAD)
def _doubt(p):
    """Perfectly calm."""
    p.gem(50, 22, 12)
    p.poly((36, 37), (64, 37), (61, 68), (39, 68))
    for side in p.both(50, 0):
        side.bar((12, 41), (27, 56), (36, 70), width=8)
        side.poly((0, 73), (30, 73), (44, 82), (36, 92), (0, 88))
        side.ring(0, 48, 41, -65, -10, 6, p.accent)


@_icon("team:bedtime", SQUAD)
def _bedtime(p):
    """The moon, and somebody who should be asleep."""
    p.gem(46, 52, 43, 14)
    p.gem(64, 38, 38, 14, fill=CUT)
    p.star(47, 28, 12, 4, .32, fill=p.accent)
    _zed(p.at(76, 38), 17)


@_icon("team:robbed", SQUAD)
def _robbed(p):
    """The one who did it."""
    p.poly((32, 8), (68, 8), (82, 26), (82, 40), (18, 40), (18, 26))
    p.poly((18, 58), (82, 58), (74, 82), (58, 93), (42, 93), (26, 82))
    p.poly((4, 38), (96, 38), (88, 60), (62, 62), (50, 56), (38, 62), (12, 60), fill=p.accent, gap=3)
    for side in p.both(50, 49):
        side.poly((8, 2), (28, -5), (24, 5), (13, 7), fill=CUT)


@_icon("team:no_pistols", SQUAD)
def _no_pistols(p):
    p.at(50, 54, mirror=True).gun("Classic", 66)
    p.ring(50, 50, 41, width=8, fill=p.accent)
    p.bar((22, 22), (78, 78), width=7, fill=p.accent, gap=3)


@_icon("team:reported", SQUAD)
def _reported(p):
    """A siren."""
    p.poly((28, 72), (28, 46), (40, 32), (60, 32), (72, 46), (72, 72), fill=p.accent)
    p.poly((38, 66), (38, 49), (45, 41), (49, 41), (49, 66), fill=CUT)
    p.box(18, 76, 82, 91)
    p.box(46, 6, 54, 24)
    for side in p.both(50, 52):
        side.at(0, 0, -45).box(34, -4, 52, 4)
        side.box(30, -4, 45, 4)


@_icon("team:polite", SQUAD)
def _polite(p):
    """After you. Tea?"""
    p.bar((70, 44), (90, 44), (90, 63), (68, 67), width=7)
    p.poly((16, 36), (78, 36), (73, 67), (61, 77), (33, 77), (21, 67))
    p.box(16, 81, 84, 90)
    for x in (34, 54):
        p.bar((x, 30), (x + 6, 23), (x - 2, 14), (x + 4, 5), width=6, fill=p.accent)


@_icon("team:dominoes", SQUAD)
def _dominoes(p):
    """One goes, and they all go."""
    for x, turn, fill in ((70, 0, None), (48, -40, p.accent)):
        tile = p.at(x, 88, turn)
        tile.box(0, -72, 25, 0, 6, fill=fill)
        tile.box(0, -38, 25, -34, fill=CUT)
        for y in (-17, -55):
            tile.gem(12.5, y, 7, 4, 45, fill=CUT)


@_icon("team:nap", SQUAD)
def _nap(p):
    for x, y, r, fill in ((34, 70, 20, None), (63, 36, 13, p.accent), (84, 17, 7, None)):
        _zed(p.at(x, y), r, fill)


@_icon("team:effort", SQUAD)
def _effort(p):
    """Five make one."""
    for k in range(5):
        p.at(50, 54, 72 * k).poly((0, -5), (12, -20), (0, -50), (-12, -20), fill=None if k else p.accent)


# ---------------------------------------------------------------------------
# What has never happened before
# ---------------------------------------------------------------------------

@_icon("record:server", RECORD)
def _server_record(p):
    p.poly((6, 24), (28, 46), (50, 10), (72, 46), (94, 24), (86, 70), (14, 70))
    p.box(14, 77, 86, 90, fill=p.accent)


@_icon("record:server_acs", RECORD)
def _server_high_score(p):
    """An arcade cabinet."""
    p.box(22, 4, 78, 15)
    p.poly((22, 19), (78, 19), (78, 56), (92, 72), (78, 72), (78, 96), (22, 96), (22, 72), (8, 72), (22, 56))
    p.box(32, 28, 68, 52, fill=p.accent, gap=4)
    for x in (36, 56):
        p.box(x, 61, x + 8, 68, fill=CUT)


@_icon("record:kills", RECORD)
def _personal_best(p):
    _trophy(p.at(50, 50), one=True)


@_icon("record:acs", RECORD)
def _high_score(p):
    """A visitor from space, in pixels."""
    for y, row in enumerate((".#.....#.", "..#...#..", ".#######.", "##.###.##", "#########", "#.#####.#",
                             "#.#...#.#", "...#.#...")):
        for x, pixel in enumerate(row):
            if pixel == "#":
                p.box(5 + 10 * x, 10 + 10 * y, 15.2 + 10 * x, 20.2 + 10 * y)


@_icon("record:server_map", RECORD)
def _summit(p):
    """A flag on the map."""
    for x, y, y2 in ((10, 59, 51), (37, 51, 59), (64, 59, 51)):
        p.poly((x, y), (x + 25, y2), (x + 25, y2 + 32), (x, y + 32))
    p.box(45, 6, 53, 70, gap=4)
    p.poly((53, 6), (88, 20), (53, 35), fill=p.accent)


@_icon("record:assists", RECORD)
def _most_helpful(p):
    """Two open hands, and what they give."""
    for side in p.both(50, 0):
        side.poly((4, 94), (4, 76), (20, 58), (32, 28), (41, 31), (38, 66), (26, 94))
    p.box(42, 14, 58, 50, fill=p.accent)
    p.box(32, 24, 68, 40, fill=p.accent)


@_icon("record:heads", RECORD)
def _sharpest_aim(p):
    p.ring(50, 50, 34, width=9)
    for turn in (0, 90, 180, 270):
        p.at(50, 50, turn).box(28, -4.5, 49, 4.5)
    _head(p.at(50, 50, scale=.8), p.accent)


@_icon("record:map", RECORD)
def _best_map(p):
    p.poly((34, 5), (66, 5), (84, 23), (84, 46), (50, 97), (16, 46), (16, 23))
    p.star(50, 37, 24, fill=CUT)


@_icon("record:agent", RECORD)
def _best_agent(p):
    """A mask with a star."""
    p.poly((16, 8), (84, 8), (86, 50), (68, 82), (50, 95), (32, 82), (14, 50))
    p.star(50, 28, 17, fill=CUT)
    for side in p.both(50, 54):
        side.poly((7, 4), (28, -6), (25, 6), (12, 11), fill=CUT)


@_icon("record:deaths", WORST)
def _personal_worst(p):
    """The same, the wrong way up."""
    _trophy(p.at(49, 49, 180, .94), one=True)


@_icon("record:legs", WORST)
def _leg_day(p):
    p.box(4, 14, 96, 22)
    for x in (12, 76):
        p.box(x, 2, x + 12, 34, fill=p.accent)
    p.poly((36, 27), (66, 27), (62, 52), (65, 64), (58, 80), (78, 87), (78, 95), (40, 95),
           (42, 80), (37, 64), (41, 52))


@_icon("team:record_wins", SQUAD)
def _win_streak(p):
    """To the moon."""
    p = p.at(56, 42, 45)
    _rocket(p.at(0, 0, scale=1.15))
    p.poly((-10, 38), (10, 38), (0, 66), fill=p.accent)


@_icon("team:record_comeback", SQUAD)
def _comeback(p):
    """Almost at the top."""
    p.poly((14, 94), (64, 20), (96, 62), (96, 94))
    p.gem(38, 20, 8, fill=p.accent)
    p.bar((34, 34), (24, 50), (32, 62), width=10, fill=p.accent, gap=3)
    p.bar((34, 36), (56, 26), width=8, fill=p.accent, gap=3)


@_icon("team:record_rounds", SQUAD)
def _chain(p):
    for x, y, fill in ((34, 66, p.ink), (66, 34, p.accent)):
        p.at(x, y, -45).bar((0, -15), (20, -15), (28, -7), (28, 7), (20, 15), (-20, 15), (-28, 7), (-28, -7),
                            (-20, -15), (0, -15), width=10, fill=fill, gap=4)


@_icon("team:record_length", SQUAD)
def _hourglass(p):
    for y in (6, 84):
        p.box(18, y, 82, y + 10)
    p.poly((26, 20), (74, 20), (54, 50), (74, 80), (26, 80), (46, 50))
    p.poly((34, 24), (66, 24), (60, 33), (40, 33), fill=CUT)
    p.poly((50, 58), (64, 80), (36, 80), fill=p.accent, gap=3)


@_icon("team:record_throw", SQUAD)
def _throw(p):
    """There it goes."""
    _trophy(p.at(58, 45, 26, .75))
    for x, y, x2 in ((4, 32, 22), (8, 46, 32), (8, 60, 26)):
        p.box(x, y, x2, y + 7, fill=p.accent)


@_icon("team:record_losses", SQUAD)
def _grass(p):
    for x, turn, tall in ((50, 0, 70), (38, -16, 58), (62, 16, 58), (28, -34, 44), (72, 34, 44)):
        p.at(x, 80, turn).poly((-7, 0), (0, -tall), (7, 0), fill=GRASS)
    p.box(10, 80, 90, 90)


KEYS = frozenset(_DRAWN)


def _rosette(p: _Pen) -> None:
    """For an accolade nobody has drawn yet."""
    for side in p.both(50, 50):
        side.poly((3, 14), (22, 8), (28, 42), (15, 34), (7, 44), fill=p.accent)
    p.gem(50, 40, 33, 10, gap=4)
    p.star(50, 40, 21, fill=CUT)


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------

_PLATE = (4, 4), (78, 4), (96, 22), (96, 96), (22, 96), (4, 78)
_INSIDE = (8, 8), (76.4, 8), (92, 23.6), (92, 92), (23.6, 92), (8, 76.4)
_NOTCH = (85, 4), (96, 4), (96, 15)
_CORNER = (93, 63), (93, 93), (63, 93)


def _pen(sheet: _Sheet) -> _Pen:
    unit = sheet.image.width / 100
    return _Pen(sheet, lambda z: z * unit, unit)


@lru_cache(maxsize=64)
def _plate(family: _Family, size: int):
    """What an icon is drawn on, still as large as it is drawn."""
    sheet = _Sheet(size, family)
    p = _pen(sheet)
    p.poly(*_PLATE, fill=family.line)
    p.poly(*_INSIDE, fill=family.ground)
    p.poly(*_NOTCH, fill=family.line)
    if family.corner:
        p.poly(*_CORNER, fill=family.line)
    return sheet.image


def _glyph(key: str, size: int) -> _Sheet:
    """The drawing without its plate, still as large as it is drawn."""
    family, draw = _DRAWN.get(key, (RARE, _rosette))
    sheet = _Sheet(size, family)
    scale, middle = (.79, 47.5) if family.corner else (.84, 50)
    draw(_pen(sheet).at(middle - 50 * scale, middle - 50 * scale, scale=scale))
    return sheet


_ready: Dict[Tuple[str, int], object] = {}      # few sizes are asked for, so it stays small


def award_icon(key: str, size: int = 99) -> "Image.Image":  # noqa: F821 - Pillow is imported late
    """The icon of an accolade by its key, or a rosette for one that has none.
    It is shared, so paste it and don't draw on it.

    Blocking: a gun's silhouette is read from the disk the first time, and fetched
    if it isn't there, which can take some seconds. So call it on the thread that
    draws. Without the silhouette there is a plain gun in its place, and that icon
    isn't kept, so a later one can have the real gun.
    """
    from PIL import Image
    icon = _ready.get((key, size))
    if icon is None:
        sheet = _glyph(key, size)
        whole = Image.alpha_composite(_plate(sheet.family, size), sheet.image)
        icon = whole.resize((size, size), Image.LANCZOS)
        if sheet.whole:
            _ready[key, size] = icon
    return icon
