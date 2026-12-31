"""A match round by round: who won each round, and how it ended.

On a recap every half has a row (``halves``). The match page has them next to each
other, our rounds above theirs, in the ``Columns`` its charts have as well
(``two_rows``).

How a round ended is a small flat mark in the manner of the game's own: a ring with
a cross through it when a team was eliminated, pliers for a defuse, a blast rising
from the ground, and an hourglass when time ran out. They are drawn here in a square
of 100 by 100, one light colour each, and have to be clear without a legend. An
ending without a mark leaves its tile plain, which still says who won.
"""

from functools import lru_cache
from typing import List, Sequence, Tuple

from canvas import FINER, small
from match_facts import Flow, Part
from palette import INK, THEM, US
from replay_chart import _font

SMALL = 26                      # the names of the halves, and the numbers of rounds
SCORE = 28
BIG = .6                        # a mark on its tile: the calm space around it is part of the look
WIDEST = .72                    # ...unless there are so many rounds that the tiles are narrow
NOTHING = (0, 0, 0, 0)


# ---------------------------------------------------------------------------
# The marks
# ---------------------------------------------------------------------------

class _Shapes:
    def __init__(self, size: int, ink) -> None:
        from PIL import Image, ImageDraw
        self.image = Image.new("RGBA", (size, size), (*ink, 0))
        self._d, self._unit, self._ink = ImageDraw.Draw(self.image), size / 100, (*ink, 255)

    def polygon(self, *points, fill=None) -> None:
        self._d.polygon([(x * self._unit, y * self._unit) for x, y in points], fill=fill or self._ink)

    def mirrored(self, *right) -> None:
        """What is the same on both sides, from the points of its right half, top to bottom."""
        self.polygon(*right, *((100 - x, y) for x, y in reversed(right)))

    def disc(self, radius: float, fill=None) -> None:
        self._d.ellipse([v * self._unit for v in (50 - radius, 50 - radius, 50 + radius, 50 + radius)],
                        fill=fill or self._ink)


def _ring_and_cross(s: _Shapes) -> None:
    s.disc(40)
    s.disc(27.5, NOTHING)
    s.polygon((10, 0), (100, 90), (90, 100), (0, 10))
    s.polygon((90, 0), (100, 10), (10, 100), (0, 90))


def _pliers(s: _Shapes) -> None:
    s.mirrored((50, 38), (57, 38), (57, 4), (76, 18), (76, 40), (63, 53), (91, 96), (73, 96), (50, 65))


def _blast(s: _Shapes) -> None:
    s.mirrored((50, 2), (62, 42), (87, 23), (78, 59), (100, 57), (87, 96), (71, 96), (50, 64))


def _hourglass(s: _Shapes) -> None:
    s.mirrored((50, 6), (92, 6), (56, 50), (92, 94), (50, 94))
    s.polygon((29, 17), (71, 17), (50, 43), fill=NOTHING)


# How Henrik says that a round ended, its mark, and the word for it where there is no picture.
ENDINGS = {"eliminated": (_ring_and_cross, "elimination"), "bomb defused": (_pliers, "defuse"),
           "bomb detonated": (_blast, "detonation"), "round timer expired": (_hourglass, "time")}


@lru_cache(maxsize=64)
def mark(ending: str, size: int, ink: Tuple[int, int, int] = INK):
    """The mark of an ending that has one."""
    shapes = _Shapes(2 * FINER * size, ink)
    ENDINGS[ending][0](shapes)
    return small(shapes.image, size)


def _tile(image, d, x: float, y: float, wide: float, tall: int, won, ending: str) -> None:
    """A round: ours is cut off above and theirs below, so that not only the colour
    says who won."""
    look = d.look
    look.box(d, (x, y, x + wide, y + tall), look.empty if won is None else US if won else THEM,
             "round", upper=bool(won))
    if won is not None and ending in ENDINGS:
        picture = mark(ending, round(min(tall * BIG, wide * WIDEST)), look.ink)
        image.paste(picture, (x + (wide - picture.width) / 2, y + (tall - picture.height) / 2), picture)


# ---------------------------------------------------------------------------
# A row for each half
# ---------------------------------------------------------------------------

ROW, BETWEEN = 60, 12           # how tall a row is, and the space to the next one
LABEL = 150                     # what is in front of its rounds: "Overtime" and some air
APART = 6                       # between two rounds
WIDE = 36                       # the narrowest round when all of them share a row
HALF = 12                       # rounds in one, so that they are as wide in every match


def _places(d, played: Flow, inner: float) -> Tuple[List[Tuple[Part, float, float, int]], float]:
    """(part, where its label starts, where its rounds start, its row) for each part,
    and from one round to the next. A match goes in one row when it is as short as a swiftplay."""
    parts, start = played.parts, d.look.margin
    labels = [d.look.wide(d, part.name or "Rounds", SMALL) + 16 for part in parts]
    step = (inner - sum(labels) - 24 * (len(parts) - 1)) / len(played.results)
    if step >= WIDE + APART:
        step, x, found = min(step, 74), start, []
        for part, label in zip(parts, labels):
            found.append((part, x, x + label, 0))
            x += label + step * (part.last - part.first + 1) + 24
        return found, step
    most = max(HALF, *(part.last - part.first + 1 for part in parts))
    return ([(part, start, start + LABEL, k) for k, part in enumerate(parts)],
            (inner - LABEL + APART) / most)


def halves(image, d, replay, played: Flow, top: int, right: int) -> int:
    """Returns where the last row ends."""
    if not played.parts:
        return top
    places, step = _places(d, played, right - d.look.margin)
    for part, label, left, row in places:
        y = top + row * (ROW + BETWEEN)
        d.look.heading(d, (label, y + 15), part.name or "Rounds", SMALL, d.look.faint)
        font = _font(SCORE, True)
        for words, colour in ((str(part.us), US), ("-", d.look.faint), (str(part.them), THEM)):
            d.text((label, y + 46), words, font=font, fill=colour, anchor="lm")
            label += d.textlength(words, font=font)
        for n in range(part.first, part.last + 1):
            _tile(image, d, left + step * (n - part.first), y, step - APART, ROW,
                  played.results[n - 1], replay["rounds"][n - 1]["end"])
    return y + ROW


# ---------------------------------------------------------------------------
# Below a chart
# ---------------------------------------------------------------------------

TILE, LANE = 52, 5              # how tall a round is, and the space between ours and theirs
TWO_ROWS = 42 + 2 * TILE + LANE     # as tall as they are, labels included
NUMBERS = 34                    # the numbers of some rounds below them


class Columns:
    """Where each round goes across the picture, with a gap at half-time."""
    BETWEEN = 22

    def __init__(self, played: Flow, left: int, right: int) -> None:
        parts, rounds = played.parts, max(1, len(played.results))
        self.right = right
        self.step = min((right - left - self.BETWEEN * (len(parts) - 1)) / rounds, 72)
        self.tile = self.step - 5
        self.starts = [left + self.step * (n - 1) + self.BETWEEN * k
                       for k, part in enumerate(parts) for n in range(part.first, part.last + 1)]

    def middle(self, number: int) -> float:
        return self.starts[number - 1] + self.tile / 2


def two_rows(image, d, replay, played: Flow, top: int, columns: Columns,
             numbered: Sequence[int] = ()) -> None:
    """Our rounds above theirs, ``TWO_ROWS`` tall. The ``numbered`` ones get their
    number below, which takes ``NUMBERS`` more."""
    look = d.look
    for k, part in enumerate(played.parts):
        text = f"{'OT' if part.name == 'Overtime' else part.name} {part.us}-{part.them}".strip()
        # The last part can be shorter than its own label.
        x = columns.starts[part.first - 1]
        if k:
            x = min(x, columns.right - look.wide(d, text, SMALL))
        look.heading(d, (x, top + 14), text, SMALL, look.faint)
    for x, won, rnd in zip(columns.starts, played.results, replay["rounds"]):
        for row, ours in enumerate((True, False)):
            _tile(image, d, x, top + 42 + row * (TILE + LANE), columns.tile, TILE,
                  won if won is ours else None, rnd["end"])
    y, font, end = top + TWO_ROWS + 20, _font(SMALL, True), 0
    for number in sorted(numbered):
        x, half = columns.middle(number), d.textlength(str(number), font=font) / 2
        if x - half >= end:             # in a very long match they can be too close
            d.text((x, y), str(number), font=font, fill=look.ink, anchor="mm")
            end = x + half + 4
