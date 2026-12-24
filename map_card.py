"""Pictures of a map for a squad: where to plant, fight and be careful, and where
people die early in a round. Blocking.

The first is read on a phone while the game loads. So it says at most three things,
each with its own mark on the map, a colour and the name of the area next to it: the
spike where to plant, a sight from where to fight, and crosses where we die. The heat
maps come in pairs, everybody's and ours, drawn alike so that they can be compared.
The third picture is for looking back at one match, among the others of its page.
Nothing explains a colour or a mark.
"""

from io import BytesIO
from typing import FrozenSet, NamedTuple, Optional, Sequence, Tuple

from canvas import Canvas, Look, small
from map_facts import ATTACK, CAREFUL, DEFENSE, FIGHT, PLANT, Line, percent
from map_scene import OWN, Point, Scene, cross, sight
from match_card import PAD, SMALL
from palette import GOLD, THEM, US
from replay_assets import MAP_PIXELS
from replay_chart import _fit, _font
from replay_ground import CELL, SIZE, Ground
from vstats import smooth

WIDE, TALL = 1080, 630
SOURCE = "vstats.gg"            # stands on what uses its numbers
_LEFT, _ACROSS = 652, 404       # what is next to the map
_SIDE, _TITLE, _WORDS = 36, 46, 37      # how tall a line of each is
_COLOUR = {PLANT: GOLD, FIGHT: OWN, CAREFUL: THEM}
_SPIKE, _SIGHT, _CROSS = 27, 17, 7      # from the middle of a mark to its edge
_NAME = 28                      # the letters next to it
_MAP, _TOP = 508, 122           # each of two maps, and where they start
HEAT = ((0, (120, 30, 50)), (64, (214, 60, 70)), (140, (250, 150, 70)), (255, (255, 240, 190)))
BLUR = 4                        # cells; a few deaths are as smooth as a million


class Mark(NamedTuple):
    """What is drawn on the map for a line, next to its place or very spot."""
    cells: FrozenSet[Tuple[int, int]] = frozenset()
    falls: Tuple[Tuple[Point, Point], ...] = ()     # from where, and where


class Sheet(NamedTuple):
    map_name: str
    played: str                         # such as "15 of 29 won"
    lines: Tuple[Line, ...]
    marks: Tuple[Mark, ...]             # of each line
    sites: Tuple[Tuple[str, Point], ...]


class Heat(NamedTuple):
    """Where people die early on one side of a map."""
    side: str
    everybody: bytes                    # as a grey picture of the whole art
    ours: Tuple[Point, ...]
    sites: Tuple[Tuple[str, Point], ...]


class Site(NamedTuple):
    """What came of the spike on one site in a match."""
    name: str
    rounds: Tuple[Tuple[int, bool], ...]        # by number, and whether we won
    usual: Optional[float]                      # how often everybody wins them


class Match(NamedTuple):
    planted: Tuple[Tuple[str, Tuple[Site, ...]], ...]       # by whom
    early: Tuple[str, ...]                                  # about our early deaths
    falls: Tuple[Tuple[Point, Point], ...]
    sites: Tuple[Tuple[str, Point], ...]


def _whole(ground: Ground) -> Sequence[Point]:
    """The corners of the map's picture."""
    across = SIZE / ground.scale
    return (ground.left, ground.top), (ground.left + across, ground.top + across)


def _saved(canvas: Canvas) -> bytes:
    out = BytesIO()
    canvas.image.save(out, "JPEG", quality=90, subsampling=0)
    return out.getvalue()


# ---------------------------------------------------------------------------
# The brief
# ---------------------------------------------------------------------------

def _spike(d, x: float, y: float, r: float, colour, edge) -> None:
    """The spike, standing on its point."""
    half = ((0, 1), (.17, .65), (.25, .19), (.5, -.04), (.5, -.27), (.3, -.46), (.23, -.83), (.12, -1))
    for more, ink in ((r * .16, edge), (0, colour)):
        places = [(x + side * (i * r + bool(i) * more), y + j * (r + more))
                  for side, part in ((1, half), (-1, half[::-1])) for i, j in part]
        d.polygon(places, fill=ink)
    d.polygon([(x, y + r * .4), (x + r * .2, y - r * .1), (x, y - r * .5), (x - r * .2, y - r * .1)],
              fill=edge)


def _overlap(a, b) -> float:
    return (max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1])))


def _names(canvas: Canvas, about, taken) -> None:
    """The name of each area next to it, where it covers the least."""
    look, d = canvas.look, canvas.d
    taken, put = list(taken), []
    for words, (left, top, right, bottom), colour in about:
        wide, tall = d.textlength(words, font=_font(_NAME, True)) + 12, _NAME + 8
        middle, height = (left + right - wide) / 2, (top + bottom - tall) / 2
        places = [(x, y, x + wide, y + tall) for x, y in (
            (middle, top - tall - 4), (middle, bottom + 4), (right + 4, height), (left - wide - 4, height),
            (right + 4, top - tall), (left - wide, top - tall), (right + 4, bottom), (left - wide, bottom),
            *((middle, y) for other in put for y in (other[3] + 4, other[1] - tall - 4)))]
        places = [(x := min(max(place[0], 6), TALL - 6 - wide), y := min(max(place[1], 6), TALL - 6 - tall),
                   x + wide, y + tall) for place in places]
        place = min(places, key=lambda place: sum(_overlap(place, other) for other in taken))
        taken.append(place)
        put.append(place)
        look.box(d, place, look.ground, "bar")
        d.text(((place[0] + place[2]) / 2, (place[1] + place[3]) / 2), words, font=_font(_NAME, True),
               fill=colour, anchor="mm")


def _map(canvas: Canvas, ground: Ground, sheet: Sheet) -> None:
    look = canvas.look
    scene = Scene(ground, look, TALL, _whole(ground))
    about = [(line, mark, _COLOUR[line.kind]) for line, mark in zip(sheet.lines, sheet.marks)]
    for _, mark, colour in about:
        scene.place(mark.cells, colour)
    for _, mark, colour in about:
        scene.lines(mark.falls, colour)
    for name, at in sheet.sites:
        scene.letter(at, name)
    for _, mark, colour in about:
        scene.marks([at for _, at in mark.falls], colour, cross, _CROSS)
    names, taken = [], []
    for line, mark, colour in about:
        if line.at:
            size, draw = (_SPIKE, _spike) if line.kind == PLANT else (_SIGHT, sight)
            scene.marks([line.at], colour, draw, size)
            x, y = scene.at(line.at)
            taken.append((x - size, y - size, x + size, y + size))
        corners = [scene.at((x * CELL, y * CELL)) for i, j in mark.cells
                   for x, y in ((i, j), (i + 1, j + 1))]
        if corners:
            xs, ys = zip(*corners)
            names.append((line.place, (min(xs), min(ys), max(xs), max(ys)), colour))
            taken.append(names[-1][1])
    canvas.paste(small(scene.image, TALL), (0, 0))
    _names(canvas, names, taken + [(x - 20, y - 24, x + 20, y + 24) for x, y in (
        scene.at(at) for _, at in sheet.sites)])


def render(sheet: Sheet, ground: Ground) -> bytes:
    canvas = Canvas(WIDE, TALL)
    look = canvas.look
    d = canvas.d
    _map(canvas, ground, sheet)
    look.heading(d, (_LEFT, 54), sheet.map_name, 56, width=_ACROSS)
    d.text((_LEFT, 102), sheet.played, font=_font(28), fill=look.faint, anchor="lm")
    if any(line.everybody for line in sheet.lines):
        d.text((look.margin, TALL - 30), SOURCE, font=_font(26), fill=look.faint, anchor="lm")

    sides = [(side, [line for line in sheet.lines if line.side == side])
             for side in (ATTACK, DEFENSE)]
    tall = sum(_SIDE * bool(lines) + sum(_TITLE + _WORDS * len(line.words) for line in lines)
               for _, lines in sides)
    size = next((size for size in range(38, 27, -1) if all(
        look.wide(d, line.title, size) <= _ACROSS for line in sheet.lines)), 28)
    top, bottom = 118, TALL - 24
    gap = min((bottom - top - tall) / len(sheet.lines), 40)
    y = top
    for side, lines in sides:
        for k, line in enumerate(lines):
            y += gap
            if k == 0:
                d.text((_LEFT, y + _SIDE / 2), side.capitalize(), font=_font(28), fill=look.faint,
                       anchor="lm")
                y += _SIDE
            look.heading(d, (_LEFT, y + _TITLE / 2), line.title, size, _COLOUR[line.kind],
                         width=_ACROSS)
            y += _TITLE
            for words in line.words:
                words, font = _fit(d, words, 30, _ACROSS, False, 26)
                d.text((_LEFT, y + _WORDS / 2), words, font=font, fill=look.ink, anchor="lm")
                y += _WORDS
    return _saved(canvas)


# ---------------------------------------------------------------------------
# Everybody next to us
# ---------------------------------------------------------------------------

def _heated(ground: Ground, grid, sites) -> Scene:
    """A map with the ``grid`` over all of its art as a glow."""
    import numpy as np
    from PIL import Image
    scene = Scene(ground, Look(), _MAP, _whole(ground))
    glow = smooth(grid, BLUR)
    glow /= max(glow.max(), 1e-9)
    levels, colours = zip(*HEAT)
    painted = np.stack([np.interp(glow * 255, levels, channel) for channel in zip(*colours)]
                       + [np.clip(glow * 3, 0, .95) * 255], -1).astype(np.uint8)
    size, step = scene.image.width, SIZE / scene.image.width / ground.scale * len(grid) / MAP_PIXELS
    left, top = (corner * len(grid) / MAP_PIXELS for corner in (ground.left, ground.top))
    painted = Image.fromarray(painted, "RGBA").transform(
        (size, size), Image.AFFINE, (step, 0, left, 0, step, top), resample=Image.BICUBIC)
    scene.image.paste(painted, (0, 0), painted)
    for name, at in sites:
        scene.letter(at, name)
    return scene


def render_heat(heat: Heat, ground: Ground) -> bytes:
    import numpy as np
    from PIL import Image
    canvas = Canvas(WIDE, _TOP + _MAP)
    look = canvas.look
    d = canvas.d
    look.heading(d, (look.margin, 40), f"Early deaths on {heat.side}", 36)
    d.text((WIDE - look.margin, 40), SOURCE, font=_font(26), fill=look.faint, anchor="rm")
    everybody = np.asarray(Image.open(BytesIO(heat.everybody)), dtype=float)
    ours = np.zeros_like(everybody)
    for x, y in heat.ours:
        ours[tuple(int(v * len(ours) / MAP_PIXELS) for v in (y, x))] += 1
    for x, whose, grid in ((0, "Everyone", everybody), (WIDE - _MAP, "You", ours)):
        canvas.paste(small(_heated(ground, grid, heat.sites).image, _MAP), (x, _TOP))
        d.text((x + look.margin, _TOP - 18), whose, font=_font(32), fill=look.ink, anchor="lm")
    return _saved(canvas)


# ---------------------------------------------------------------------------
# One match
# ---------------------------------------------------------------------------

_SEEN, _ROWS = 560, 594         # the map, and what is next to it
_TILE, _APART, _ROW, _HEAD = 46, 6, 66, 48


def _site(canvas: Canvas, site: Site, y: float) -> None:
    look, d, right = canvas.look, canvas.d, WIDE - PAD
    d.text((_ROWS, y + _TILE / 2), site.name, font=_font(36, True), fill=look.ink, anchor="lm")
    left = _ROWS + 44
    step = min(_TILE + _APART, (right - 84 - left) / len(site.rounds))
    room = step - _APART - 4
    size = next((size for size in range(SMALL, 15, -1) if all(
        d.textlength(str(number), font=_font(size, True)) <= room for number, _ in site.rounds)), 16)
    for k, (number, won) in enumerate(site.rounds):
        x = left + k * step
        look.box(d, (x, y, x + step - _APART, y + _TILE), US if won else THEM, "round")
        if not won:             # hollow, so that not only the colour says it
            look.box(d, (x + 3, y + 3, x + step - _APART - 3, y + _TILE - 3), look.ground, "round", -2)
        d.text((x + (step - _APART) / 2, y + _TILE / 2), str(number), font=_font(size, True),
               fill=look.ink, anchor="mm")
    if site.usual is not None:
        d.text((right, y + _TILE / 2), percent(site.usual), font=_font(30), fill=look.ink,
               anchor="rm")


def render_match(match: Match, ground: Ground) -> bytes:
    """Where the spike went down in a match and what came of it, next to where we died
    early."""
    canvas = Canvas(WIDE, TALL)
    look, d = canvas.look, canvas.d
    scene = Scene(ground, look, _SEEN, _whole(ground))
    scene.lines(match.falls, THEM)
    for name, at in match.sites:
        scene.letter(at, name)
    scene.marks([at for _, at in match.falls], THEM, cross, 9)
    canvas.paste(small(scene.image, _SEEN), (10, (TALL - _SEEN) // 2))

    blocks = [(title, sites) for title, sites in match.planted if sites]
    tall = sum(_HEAD + _ROW * len(sites) for _, sites in blocks) + _HEAD + 38 * len(match.early)
    gap = min((TALL - 40 - tall) / (len(blocks) + 1), 34)
    y, credit = (TALL - tall - gap * len(blocks)) / 2, False
    for title, sites in blocks:
        d.text((_ROWS, y + 18), title, font=_font(32, True), fill=look.ink, anchor="lm")
        if any(site.usual is not None for site in sites):
            d.text((WIDE - PAD, y + 18), "Everyone won", font=_font(SMALL), fill=look.faint, anchor="rm")
            credit = True
        y += _HEAD
        for site in sites:
            _site(canvas, site, y)
            y += _ROW
        y += gap
    d.text((_ROWS, y + 18), "Early deaths", font=_font(32, True), fill=look.ink, anchor="lm")
    for k, words in enumerate(match.early):
        d.text((_ROWS, y + _HEAD + 14 + 38 * k), words, font=_font(28), fill=look.ink, anchor="lm")
    if credit:
        d.text((24, TALL - 30), SOURCE, font=_font(SMALL), fill=look.faint, anchor="lm")
    out = BytesIO()
    canvas.image.save(out, "PNG")
    return out.getvalue()
