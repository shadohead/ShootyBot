"""The part of a map that matters, as a picture to draw on. Blocking.

Places on it are given in the pixels of the map's art, as ``Ground.place`` returns
them, and sizes in the layout of the card it is for (``canvas``). What a mark means
is told by its shape: a cross is a death, and a sight is where kills come from.
"""

import math
from typing import Sequence, Tuple

from canvas import Look
from replay_chart import _font
from replay_ground import CELL, SIZE, Ground

OWN = (74, 201, 176)            # teal, as nothing else on a map is
FINER = 3                       # it is drawn this much larger, for smooth edges
_LEAST_SHOWN, _ROOM = .5, 30    # of the map, and around what matters on it

Point = Tuple[float, float]


class Scene:
    """The part of the map that matters, ``size`` in the layout, and what is put on it."""

    def __init__(self, ground: Ground, look: Look, size: int, around: Sequence[Point]) -> None:
        self.ground, self.look, self.size = ground, look, size
        (left, top), (right, bottom) = (tuple(f(v) for v in zip(*map(ground.pixel, around)))
                                        for f in (min, max))
        self.shown = min(max(right - left, bottom - top, _LEAST_SHOWN * SIZE) + 2 * _ROOM, SIZE)
        self.corner = tuple(min(max((low + high - self.shown) / 2, 0), SIZE - self.shown)
                            for low, high in ((left, right), (top, bottom)))
        # Without the colours of its own: here only what is marked has one.
        from PIL import Image, ImageOps
        dark = Image.new("RGB", (1, 1), look.ground).convert("L").getpixel((0, 0))
        plain = ground.view(*self.corner, self.shown, size * FINER).convert("L")
        self.image = ImageOps.colorize(plain, look.ground, look.tint(look.ink, .62),
                                       blackpoint=dark, whitepoint=140)

    def at(self, art: Point) -> Tuple[float, float]:
        """Art pixels to places on it, in the layout."""
        return tuple((v - low) * self.size / self.shown
                     for v, low in zip(self.ground.pixel(art), self.corner))

    def _drawn(self, colour, draw) -> None:
        """Paint what ``draw`` leaves on a mask, 0 to 255 strong."""
        from PIL import Image, ImageDraw
        mask = Image.new("L", self.image.size, 0)
        mask = draw(ImageDraw.Draw(mask), mask) or mask
        self.image.paste(colour, (0, 0), mask)

    def place(self, cells, colour) -> None:
        """A place as its floor, with rounded corners and an outline."""
        from PIL import ImageFilter

        def floor(d, mask):
            for x, y in cells:
                d.rectangle([v * FINER for corner in ((x, y), (x + 1, y + 1))
                             for v in self.at((corner[0] * CELL, corner[1] * CELL))], fill=255)
            return mask.filter(ImageFilter.GaussianBlur(4 * FINER)).point(
                lambda v: 0 if v < 90 else 230 if v < 150 else 90)
        self._drawn(colour, floor)

    def lines(self, pairs, colour) -> None:
        """Where shots came from: strongest where they hit."""
        def rays(d, _):
            for start, hit in pairs:
                (x0, y0), (x1, y1) = self.at(start), self.at(hit)
                steps = max(2, int(math.dist((x0, y0), (x1, y1)) / 6))
                for i in range(steps):
                    a, b = i / steps, (i + 1) / steps
                    d.line([v * FINER for v in (x0 + (x1 - x0) * a, y0 + (y1 - y0) * a,
                                                x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)],
                           fill=round(50 + 130 * b), width=2 * FINER)
        self._drawn(colour, rays)

    def marks(self, places, colour, mark, size: float) -> None:
        """``mark`` is ``cross`` or ``sight``, about ``size`` from its middle to its edge."""
        from PIL import ImageDraw
        d = ImageDraw.Draw(self.image)
        for place in places:
            x, y = self.at(place)
            mark(d, x * FINER, y * FINER, size * FINER, colour, self.look.ground)

    def letter(self, art: Point, words: str) -> None:
        """A site's, faint enough to be drawn over."""
        x, y = self.at(art)
        self._drawn(self.look.ink, lambda d, _: d.text(
            (x * FINER, y * FINER), words, font=_font(46 * FINER, True), fill=70, anchor="mm"))


def cross(d, x: float, y: float, r: float, colour, edge) -> None:
    """Somebody died."""
    for more, ink in ((r * .5, edge), (0, colour)):
        for slope in (1, -1):
            e = r + more * .35
            d.line((x - e, y - e * slope, x + e, y + e * slope), fill=ink,
                   width=round(r * .62 + more))


def sight(d, x: float, y: float, r: float, colour, edge) -> None:
    """What one aims with."""
    for more, ink in ((r * .24, edge), (0, colour)):
        w, ring, arm = round(r * .28 + more), r * .85 + more, r * 1.2 + more
        d.ellipse((x - ring, y - ring, x + ring, y + ring), outline=ink, width=w + round(more))
        for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            d.line((x + i * r * .5, y + j * r * .5, x + i * arm, y + j * arm), fill=ink, width=w)
