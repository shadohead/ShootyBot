"""The picture of where a player keeps dying on a map. Blocking.

Every death in the place is a cross where it happened, with a line to whoever did
it, and their own spot has a sight on it. Next to the map the same crosses are
counted, and so are those of an average player.
"""

import math
from io import BytesIO
from typing import Callable, List, NamedTuple, Sequence

from canvas import Canvas, Look, small
from card_art import Art, face
from death_spots import Battles, Found, Spot
from map_scene import OWN, Scene, cross, sight
from match_card import RECAP
from replay_chart import THEM, _fit, _font
from replay_ground import CELL

WIDE, TALL = 1080, 630
_LEFT, _ACROSS, _EDGE = 670, 366, 20    # what is next to the map
_IN_A_ROW, _ONE_ROW = 15, 18    # crosses with room to spare, and at most in a single row
MOSTLY = .75                    # of the deaths, before it is said about all of them
SIDES = {"atk": "Attacking", "def": "Defending"}


# ---------------------------------------------------------------------------
# In words
# ---------------------------------------------------------------------------

def _times(count: int) -> str:
    return {1: "once", 2: "twice"}.get(count, f"{count} times")


def usual(spot: Spot) -> int:
    """What an average player has there, as a whole number."""
    return max(1, round(spot.usual))


def circumstances(spot: Spot, battles: Battles) -> List[str]:
    """What the deaths there have in common, if they do, and what they were for."""
    deaths, said = spot.deaths, []
    many = len(deaths)
    alone, traded = (sum(getattr(f, what) for f in deaths) for what in ("alone", "traded"))
    if alone == many:
        said.append("Always alone")
    elif alone >= MOSTLY * many:
        said.append(f"Alone {alone} of {many} times")
    elif many - alone >= MOSTLY * many:
        said.append(f"Alone only {_times(alone)}" if alone else "Never alone")
    said.append(f"Traded {_times(traded)}" if traded else "Never traded")
    where, there = battles.named([f.shot_from for f in deaths])
    if where != spot.name and there * 2 >= many:
        said.append(f"{there} of {many} from {where}")
    if spot.kills:
        said.append(f"Got {len(spot.kills)} kill{'s' * (len(spot.kills) > 1)} there")
    return said


def in_words(found: Found, battles: Battles, name: str, place: str) -> str:
    """The picture for who can't see it."""
    habit, own = found.habit, found.own
    said = [f"{name} {SIDES[(habit or own).side].lower()} on {place}, {len(found.matches)} games"]
    if habit:
        said += [f"{len(habit.deaths)} deaths in {habit.name}, {usual(habit)} for an average player",
                 *circumstances(habit, battles)]
    if own:
        said.append(f"{len(own.kills)} kills from {own.name}, {usual(own)} for an average player")
    return ". ".join(said) + "."


# ---------------------------------------------------------------------------
# The picture
# ---------------------------------------------------------------------------

def _icon(mark, size: int, colour, look: Look):
    from PIL import Image, ImageDraw
    big = Image.new("RGB", (size * 6,) * 2, look.empty)
    mark(ImageDraw.Draw(big), size * 3, size * 3, size * 2, colour, look.empty)
    return small(big, size)


class _Block(NamedTuple):
    """Something next to the map, and how to draw it from some height on."""
    tall: int
    draw: Callable[[int], None]


def _heading(canvas: Canvas, spot: Spot, played: int) -> _Block:
    def draw(y):
        look, d = canvas.look, canvas.d
        d.text((_LEFT, y + 14), f"{SIDES[spot.side]}, {played} games", font=_font(30),
               fill=look.faint, anchor="lm")
        look.heading(d, (_LEFT, y + 62), spot.name, 52, width=_ACROSS)
    return _Block(86, draw)


def _count(canvas: Canvas, name: str, words: str, many: int, a_row: int, mark, colour,
           portrait=None) -> _Block:
    """How many somebody has, and under it a mark for each. A long name gives way to
    the number."""
    each = _ACROSS / a_row

    def draw(y):
        d, x, strong = canvas.d, _LEFT, bool(portrait)
        if portrait:
            canvas.paste(portrait, (x, y), portrait)
            x += 60
        room = _LEFT + _ACROSS - x
        whole, font = _fit(d, name + words, 32, room, strong, 26)
        if whole != name + words:
            whole = _fit(d, name, 26, room - d.textlength(words, font=font), strong, 26)[0] + words
        d.text((x, y + 24), whole, font=font, anchor="lm",
               fill=canvas.look.ink if portrait else canvas.look.faint)
        icon = _icon(mark, round(each) + 2, colour, canvas.look)
        for i in range(many):
            canvas.paste(icon, (_LEFT - 1 + i % a_row * each, y + 54 + i // a_row * each))
    return _Block(54 + round(-(-many // a_row) * each), draw)


def _lines(canvas: Canvas, lines: Sequence[str]) -> _Block:
    def draw(y):
        for i, words in enumerate(lines):
            words, font = _fit(canvas.d, words, 31, _ACROSS, False)
            canvas.d.text((_LEFT, y + 20 + 40 * i), words, font=font, fill=canvas.look.ink, anchor="lm")
    return _Block(40 * len(lines), draw)


def _own(canvas: Canvas, spot: Spot) -> _Block:
    """Their own spot in short, below what they should work on."""
    def draw(y):
        canvas.paste(_icon(sight, 44, OWN, canvas.look), (_LEFT - 2, y))
        canvas.look.heading(canvas.d, (_LEFT + 54, y + 22), spot.name, 40, OWN, width=_ACROSS - 54)
        _lines(canvas, [f"{len(spot.kills)} kills, average {usual(spot)}"]).draw(y + 48)
    return _Block(90, draw)


def render(found: Found, battles: Battles, name: str, art: Art) -> BytesIO:
    """What stands out about ``name`` on this map."""
    look = RECAP
    canvas = Canvas(WIDE, TALL, look)
    habit, own = found.habit, found.own
    portrait = face(art, found.agent, 48, look)
    around = [((x + i) * CELL, (y + i) * CELL) for spot in (habit, own) if spot
              for x, y in spot.cells for i in (0, 1)]
    scene = Scene(battles.ground, look, TALL,
                   around + [f.shot_from for f in (habit.deaths if habit else ())])
    if own:
        scene.place(own.cells, OWN)
    if habit:
        scene.place(habit.cells, THEM)
        scene.lines([(f.shot_from, f.at) for f in habit.deaths], THEM)
    for place, at in battles.names:
        if place.endswith(" Site"):
            scene.letter(at, place[0])
    if own:
        scene.marks([own.middle], OWN, sight, 25)
    if habit:
        scene.marks([f.at for f in habit.deaths], THEM, cross, 8)
    canvas.paste(small(scene.image, TALL), (0, 0))

    look.box(canvas.d, (_LEFT - 24, _EDGE, _LEFT + _ACROSS + 24, TALL - _EDGE), look.empty)
    main = habit or own
    many, what, mark, colour = ((len(habit.deaths), "deaths", cross, THEM) if habit else
                                (len(own.kills), "kills", sight, OWN))
    a_row = max(_IN_A_ROW, math.ceil(many / (1 if many <= _ONE_ROW else 2)))
    blocks = [_heading(canvas, main, len(found.matches)),
              _count(canvas, name, f": {many} {what}", many, a_row, mark, colour, portrait),
              _count(canvas, "Average", f": {usual(main)}", usual(main), a_row, mark, look.faint)]
    if habit:
        blocks.append(_lines(canvas, circumstances(habit, battles)))
        if own:
            blocks.append(_own(canvas, own))
    room = TALL - 2 * (_EDGE + 20)
    gap = min((room - sum(b.tall for b in blocks)) / (len(blocks) - 1), 44)
    y = _EDGE + 20
    for block in blocks:
        block.draw(round(y))
        y += block.tall + gap
    out = BytesIO()
    canvas.image.save(out, "JPEG", quality=90, subsampling=0)
    out.seek(0)
    return out
