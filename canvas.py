"""A picture that is laid out in one size and drawn in a larger one.

The cards are laid out 1080 pixels wide. Discord shows them 600 points wide, which
is 1200 pixels on a sharp screen, so there a card of 1080 would be blown up. A
``Canvas`` takes the places and sizes of the layout and draws everything ``SCALE``
times as large, with fonts and small pictures that really have those pixels. Nothing
else knows about it: it is used like Pillow's ``Image``, and its ``d`` like an
``ImageDraw``.

Each has a ``Look``: the colours (``palette``), margins, corners and headings, the same
for every card. They are the game's own screens: dark blue, with a corner cut off
everything, and square faces on the agent's colour.
"""

import math
from functools import lru_cache
from typing import Tuple, Union

import palette
from replay_chart import _fit, _font

SCALE = 1.5
FINER = 4                       # an edge is drawn so much larger and shrunk, which makes it smooth


def real(length):
    """A length in the layout, or places in it however they are nested, in pixels."""
    if isinstance(length, (tuple, list)):
        return tuple(map(real, length))
    return math.floor(length * SCALE + .5)      # a half always goes the same way


def small(large, size: Union[int, Tuple[int, int]]):
    """A picture drawn ``large``, made ``size`` for the layout. On a canvas it still
    has the pixels of the large one."""
    from PIL import Image
    picture = large.resize((size, size) if isinstance(size, int) else size, Image.LANCZOS)
    picture.large = large
    return picture


class Look:
    ground, card, empty = palette.GROUND, palette.CARD, palette.EMPTY
    rule, ink, faint = palette.RULE, palette.INK, palette.FAINT
    margin = 24                 # left and right
    corners = {"row": 16, "tile": 22, "round": 10, "bar": 0, "badge": 8}    # how much is cut off
    tint = staticmethod(palette.tint)

    def box(self, d, place, colour, kind: str = "row", more: int = 0, upper: bool = False) -> None:
        """What everything stands on, without its lower right corner or the ``upper`` one.
        A box around another of the same ``kind`` loses a little ``more`` there."""
        d.cut_rectangle(place, self.corners[kind] + more, colour, upper)

    def frame(self, d, size: int) -> None:
        """The outline of an agent's face, on the mask ``d``."""
        cut = round(size * .22)
        d.polygon([(0, 0), (size, 0), (size, size - cut), (size - cut, size), (0, size)], fill=255)

    def behind(self, art, agent: str):
        """The colour behind an agent's face."""
        return self.tint(art.colour(agent), .75)

    def wide(self, d, words: str, size: int, strong: bool = True) -> float:
        """How wide a heading comes out."""
        return d.textlength(words, font=_font(size, strong))

    def heading(self, d, at, words: str, size: int, colour=None, strong: bool = True,
                anchor: str = "lm", width: float = float("inf"), smallest: int = 26) -> float:
        """Returns how wide it came out, which is not more than ``width``."""
        words, font = _fit(d, words, size, width, strong, smallest)
        d.text(at, words, font=font, fill=colour or self.ink, anchor=anchor)
        return d.textlength(words, font=font)


@lru_cache(maxsize=None)
def _larger(font):
    """Rounded down, so that nothing needs more room than it has in the layout."""
    return font.font_variant(size=int(font.size * SCALE))


@lru_cache(maxsize=None)
def _corner(size: int, upper: bool):
    """The mask of a corner that is cut off, with a smooth edge."""
    from PIL import Image, ImageDraw
    big = size * FINER
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).polygon([(0, 0), (big, big) if upper else (big, 0), (0, big)], fill=255)
    return mask.resize((size, size), Image.BOX)


class Pen:
    """What the cards use of an ``ImageDraw``."""

    def __init__(self, image, look: Look) -> None:
        from PIL import ImageDraw
        self._image, self._d, self.look = image, ImageDraw.Draw(image), look

    def textlength(self, words: str, font) -> float:
        return self._d.textlength(words, font=_larger(font)) / SCALE

    def text(self, at, words: str, font, fill, anchor: str = "la") -> None:
        x, y = at
        self._d.text((x * SCALE, y * SCALE), words, font=_larger(font), fill=fill, anchor=anchor)

    def line(self, places, fill, width: int = 1) -> None:
        self._d.line(real(places), fill=fill, width=real(width))

    def polygon(self, places, fill) -> None:
        """With smooth edges, and not a pixel more than between its ``places``."""
        from PIL import Image, ImageDraw
        points = [(x * SCALE, y * SCALE) for x, y in places]
        left, top = (math.floor(min(side)) for side in zip(*points))
        right, bottom = (math.ceil(max(side)) for side in zip(*points))
        size = right - left, bottom - top
        mask = Image.new("L", (size[0] * FINER, size[1] * FINER), 0)
        ImageDraw.Draw(mask).polygon(
            [((x - left) * FINER, (y - top) * FINER) for x, y in points], fill=255)
        self._image.paste(fill, (left, top, right, bottom), mask.resize(size, Image.BOX))

    def ellipse(self, box, fill=None, outline=None, width: int = 1) -> None:
        self._d.ellipse(real(box), fill=fill, outline=outline, width=real(width))

    def cut_rectangle(self, box, cut: int, fill, upper: bool = False) -> None:
        """One without its lower right corner, or without the ``upper`` one."""
        (x0, y0, x1, y1), c = real(box), real(cut)
        self._image.paste(fill, (x0, y0, x1 - c, y1))
        self._image.paste(fill, (x1 - c, y0 + c, x1, y1) if upper else (x1 - c, y0, x1, y1 - c))
        if c:
            y = y0 if upper else y1 - c
            self._image.paste(fill, (x1 - c, y, x1, y + c), _corner(c, upper))


class Canvas:
    """An empty picture, ``wide`` and ``tall`` in the layout. ``d`` draws on it."""

    def __init__(self, wide: int, tall: int, look: Look = Look()) -> None:
        from PIL import Image
        self.image = Image.new("RGB", (real(wide), real(tall)), look.ground)
        self.look, self.wide = look, wide
        self.d = Pen(self.image, look)

    def paste(self, picture, at, mask=None) -> None:
        """It takes the same pixels as a box of its size there."""
        from PIL import Image
        (x, y), (wide, tall) = at, picture.size
        left, top, right, bottom = real((x, y, x + wide, y + tall))

        def full(part):
            return getattr(part, "large", part).resize((right - left, bottom - top), Image.LANCZOS)
        shown = full(picture)
        if mask is not None:
            mask = shown if mask is picture else full(mask)
        self.image.paste(shown, (left, top), mask)

    def cut_out(self, picture, at, kind: str = "tile") -> None:
        """``paste`` without the corner that a box of this ``kind`` loses."""
        wide, tall = picture.size
        shape = Canvas(wide, tall, self.look)
        shape.image.paste((0, 0, 0), (0, 0, *shape.image.size))
        self.look.box(shape.d, (0, 0, wide, tall), (255, 255, 255), kind)
        self.paste(picture, at, small(shape.image.convert("L"), picture.size))

    def crop(self, box):
        """A part of it, as a picture with all of its pixels."""
        return self.image.crop(real(box))
