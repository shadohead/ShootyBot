"""A picture that is laid out in one size and drawn in a larger one.

The cards are laid out 1080 pixels wide. Discord shows them 600 points wide, which
is 1200 pixels on a sharp screen, so there a card of 1080 would be blown up. A
``Canvas`` takes the places and sizes of the layout and draws everything ``SCALE``
times as large, with fonts and small pictures that really have those pixels. Nothing
else knows about it: it is used like Pillow's ``Image``, and its ``d`` like an
``ImageDraw``.

Each has a ``Look``: the colours, the corners and the headings of a kind of card.
What several kinds share is drawn in the look of the canvas it goes on.
"""

from functools import lru_cache
from typing import Tuple, Union

from replay_chart import BG, CHIP, INK, INK2, _fit, _font

SCALE = 1.5


def real(length):
    """A length in the layout, or places in it however they are nested, in pixels."""
    if isinstance(length, (tuple, list)):
        return tuple(map(real, length))
    return round(length * SCALE)


def small(large, size: Union[int, Tuple[int, int]]):
    """A picture drawn ``large``, made ``size`` for the layout. On a canvas it still
    has the pixels of the large one."""
    from PIL import Image
    picture = large.resize((size, size) if isinstance(size, int) else size, Image.LANCZOS)
    picture.large = large
    return picture


class Look:
    """The look of the cards. Another one overrides what is different."""
    ground = BG
    card = CHIP                 # what a row stands on
    empty = (38, 38, 37)        # a place with nothing in it
    rule = (70, 70, 68)
    ink, faint = INK, INK2

    def tint(self, colour, strength: float):
        """A colour as a background dark enough for white text."""
        return tuple(round(c * strength + g * (1 - strength)) for c, g in zip(colour, self.ground))

    def box(self, d, place, colour, radius: int = 10) -> None:
        d.rounded_rectangle(place, radius, fill=colour)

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
    return font.font_variant(size=real(font.size))


class Pen:
    """What the cards use of an ``ImageDraw``."""

    def __init__(self, image, look: Look) -> None:
        from PIL import ImageDraw
        self._d, self.look = ImageDraw.Draw(image), look

    def textlength(self, words: str, font) -> float:
        return self._d.textlength(words, font=_larger(font)) / SCALE

    def text(self, at, words: str, font, fill, anchor: str = "la") -> None:
        x, y = at
        self._d.text((x * SCALE, y * SCALE), words, font=_larger(font), fill=fill, anchor=anchor)

    def line(self, places, fill, width: int = 1) -> None:
        self._d.line(real(places), fill=fill, width=real(width))

    def polygon(self, places, fill) -> None:
        self._d.polygon(real(places), fill=fill)

    def ellipse(self, box, fill=None, outline=None, width: int = 1) -> None:
        self._d.ellipse(real(box), fill=fill, outline=outline, width=real(width))

    def rounded_rectangle(self, box, radius: int, fill) -> None:
        self._d.rounded_rectangle(real(box), real(radius), fill=fill)


class Canvas:
    """An empty picture, ``wide`` and ``tall`` in the layout. ``d`` draws on it."""

    def __init__(self, wide: int, tall: int, look: Look = Look()) -> None:
        from PIL import Image
        self.image, self.look = Image.new("RGB", (real(wide), real(tall)), look.ground), look
        self.d = Pen(self.image, look)

    def paste(self, picture, at, mask=None) -> None:
        from PIL import Image

        def full(part):
            return getattr(part, "large", part).resize(real(part.size), Image.LANCZOS)
        shown = full(picture)
        if mask is not None:
            mask = shown if mask is picture else full(mask)
        self.image.paste(shown, real(at), mask)

    def crop(self, box):
        """A part of it, as a picture with all of its pixels."""
        return self.image.crop(real(box))
