"""The pictures of a match recap: the whole match at a glance.

There are three (``SECTIONS``), which go below each other. The first has the map,
the result, and who won every round and how. The second has the squad with the
numbers people look for, what the coach says, and the team against the other one.
The third is the wall: what everyone did well.

They are made to be read on a phone, where they are about 390 pixels wide, so
nothing here is smaller than ``SMALL``. On a computer Discord shrinks a picture until
it fits in ``SHOWN``, and one taller than ``TALLEST`` would lose some of its width.
None is: the rows move closer together when there is a lot to say (``_arranged``).
A session's card can be longer and is cut into pictures like that (``panels``).

They are drawn on a ``canvas``, with more pixels than they are laid out in and in
the ``RECAP`` look.

The look is the round replay's (``replay_chart``): the same fonts, team
colours and agent portraits. Everything drawn is handed in, pictures included
(``Art``), so drawing never waits for the network. Blocking all the same: run
it on a worker thread.
"""

import math
import unicodedata
from functools import lru_cache
from io import BytesIO
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from award_icons import award_icon
from canvas import Canvas, Look, real, small
from match_awards import Accolades, Award
from match_facts import Facts, Flow, Support, Together
from replay_chart import INK, INK2, THEM, TONES, US, _fit, _font, _tint, drawable

WIDTH = 1080
PAD = 40
INNER = WIDTH - 2 * PAD
SMALL = 26                      # about 9.5 px on a phone
HEAD = 336                      # the painting with the result on it
FACE, ROW = 84, 104             # a player's portrait and row, with a second line
GAP = 8                         # between two rows
SHOWN = 600, 350                # the most room Discord gives one picture on a computer
TALLEST = WIDTH * SHOWN[1] // SHOWN[0]      # what still gets all of the width
EDGE = 20                       # above and below what is on a panel
# The wall: a tile's head, an accolade, below the last one, between two tiles
TILE_HEAD, ACCOLADE, TILE_FOOT, TILE_GAP = 54, 64, 8, 10
ICON = 52
LONG_WORD = 12                  # letters
SPACE = 9                       # between two words of the smallest size
GOLD = (250, 199, 72)           # the best in the squad
WORK = (236, 131, 60)           # something to work on
APART, CLOSE, LEAST = 26, 18, 12    # between two columns: good, still good, for a very long name
RECAP = Look()                  # of a match recap's pictures, and only theirs
OUTCOME = {True: "VICTORY", False: "DEFEAT", None: "DRAW"}


# ---------------------------------------------------------------------------
# Names and pictures
# ---------------------------------------------------------------------------

def printable(name: Optional[str]) -> Optional[str]:
    """A name as the font can draw it, or None when too little of it is left.

    Fancy letters become plain ones, and emoji and decorations go. A name in a
    script the font doesn't have can't be drawn at all.
    """
    plain = unicodedata.normalize("NFKC", name or "")
    kept = "".join(c for c in plain
                   if unicodedata.category(c) not in ("Mn", "Me", "Cc", "Cf", "Co", "So")
                   and drawable(c if c.strip() else "x"))
    kept = " ".join(kept.split())
    if kept != " ".join(plain.split()):
        kept = kept.strip(" .,:;*-_~|=+'")      # left over from a decoration
    letters = sum(c.isalnum() for c in kept)
    wanted = sum(c.isalnum() for c in plain)
    return kept if letters and letters * 2 >= wanted else None


class Art:
    """The pictures one drawing needs, collected before it starts.

    ``fetch`` runs on a thread of its own that nobody has to wait for: a
    drawing uses what is here by then, and the rest is saved for next time.
    """

    def __init__(self, map_name: Optional[str] = None, hero: Optional[str] = None,
                 agents: Sequence[str] = ()) -> None:
        self._map, self._hero, self._agents = map_name, hero, tuple(dict.fromkeys(agents))
        self.splash = self.portrait = None
        self.icons: Dict[str, object] = {}

    def fetch(self, assets) -> "Art":
        """What matters most comes first."""
        for agent in self._agents:
            self.icons[agent] = assets.agent_icon(agent)
        if self._map:
            self.splash = assets.map_splash(self._map)
        if self._hero:
            self.portrait = assets.agent_portrait(self._hero)
        return self


def face(art: Art, agent: str, size: int):
    """An agent's round portrait, or their initial when the art is missing."""
    from PIL import Image, ImageDraw
    big = size * 3
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    d.ellipse((0, 0, big - 1, big - 1), fill=(70, 70, 68))
    icon = art.icons.get(agent)
    if icon is None:
        d.text((big / 2, big / 2), agent[:1], font=_font(big // 2, True), fill=INK, anchor="mm")
    else:
        mask = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
        backed = image.copy()
        backed.alpha_composite(icon.resize((big, big), Image.LANCZOS))
        image.paste(backed, (0, 0), mask)
    return small(image, size)


# ---------------------------------------------------------------------------
# Panels
# ---------------------------------------------------------------------------

Block = Tuple[int, int]         # from where to where something has to stay in one piece


class Panel(NamedTuple):
    picture: bytes
    blocks: range               # which ones are on it


def _spread(blocks: Sequence[Block]) -> List[Tuple[int, int]]:
    """Which blocks share a panel, as slices: as few panels as can be, and those
    as even as can be. A block that is too tall by itself gets its own."""
    def tall(first: int, end: int) -> int:
        top = blocks[first][0]
        return blocks[end - 1][1] - top + (2 * EDGE if top else EDGE)

    # From the last block up: how many panels, how uneven they are, and the slices.
    # The squares of the heights, as one tall panel says nothing of the others.
    best: Dict[int, Tuple[int, int, tuple]] = {len(blocks): (0, 0, ())}
    for first in reversed(range(len(blocks))):
        best[first] = min(
            (best[end][0] + 1, best[end][1] + tall(first, end) ** 2, ((first, end), *best[end][2]))
            for end in range(first + 1, len(blocks) + 1)
            if end == first + 1 or tall(first, end) <= TALLEST)
    return list(best[0][2])


def panels(canvas: Canvas, blocks: Sequence[Block]) -> List[Panel]:
    """A tall card as pictures Discord shows as wide as it can, cut only between
    ``blocks``. The first one starts at the very top."""
    cut = []
    for first, end in _spread(blocks):
        top, bottom = blocks[first][0], blocks[end - 1][1]
        above = EDGE if top else 0
        panel = Canvas(WIDTH, above + bottom - top + EDGE, canvas.look).image
        panel.paste(canvas.crop((0, top, WIDTH, bottom)), (0, real(above)))
        cut.append(Panel(_saved(panel), range(first, end)))
    return cut


def _saved(picture) -> bytes:
    """As a JPEG, because a painting would make a PNG twice the size."""
    out = BytesIO()
    picture.save(out, "JPEG", quality=90, subsampling=0)
    return out.getvalue()


def described(cut: Sequence[Panel], words: Sequence[str]) -> List[Tuple[bytes, str]]:
    """Each picture with what is on it, for who can't see it. ``words`` has a
    text for each block."""
    return [(panel.picture, "\n".join(words[b] for b in panel.blocks)[:1024]) for panel in cut]


# ---------------------------------------------------------------------------
# Small shapes, drawn large and shrunk so their edges are smooth
# ---------------------------------------------------------------------------

@lru_cache(maxsize=64)
def glyph(kind: str, size: int, colour: Tuple[int, int, int] = INK):
    """How a round ended, as a shape: a cross, a tick, a burst or a clock."""
    from PIL import Image, ImageDraw
    big = 4 * size
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    width = max(4, round(big * .15))

    def line(*points):
        at = [(x * big, y * big) for x, y in points]
        d.line(at, fill=colour, width=width, joint="curve")
        for x, y in (at[0], at[-1]):
            d.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=colour)
    if kind == "eliminated":
        line((.2, .2), (.8, .8))
        line((.2, .8), (.8, .2))
    elif kind == "bomb defused":
        line((.13, .53), (.4, .8), (.87, .22))
    elif kind == "bomb detonated":
        d.polygon([(big * (.5 + (.5 if k % 2 == 0 else .21) * math.cos(k * math.pi / 8)),
                    big * (.5 + (.5 if k % 2 == 0 else .21) * math.sin(k * math.pi / 8)))
                   for k in range(16)], fill=colour)
    elif kind == "round timer expired":
        d.ellipse((big * .06, big * .06, big * .94, big * .94), outline=colour,
                  width=round(big * .12))
        line((.5, .26), (.5, .52), (.68, .62))
    else:
        d.ellipse((big * .36, big * .36, big * .64, big * .64), fill=colour)
    return small(image, size)


ENDINGS = (("eliminated", "Elimination"), ("bomb defused", "Defuse"),
           ("bomb detonated", "Detonation"), ("round timer expired", "Time"))


class Columns:
    """Where each round goes across the picture, with a gap at half-time."""
    BETWEEN = 22

    def __init__(self, played: Flow, left: int = PAD, right: int = WIDTH - PAD) -> None:
        parts, rounds = played.parts, max(1, len(played.results))
        self.right = right
        self.step = min((right - left - self.BETWEEN * (len(parts) - 1)) / rounds, 72)
        self.tile = self.step - 5
        self.starts = [left + self.step * (n - 1) + self.BETWEEN * k
                       for k, part in enumerate(parts) for n in range(part.first, part.last + 1)]

    def middle(self, number: int) -> float:
        return self.starts[number - 1] + self.tile / 2


TILE = 44                       # how tall a round's tile is
STRIP = 42 + 2 * TILE + 6 + 46  # and the whole strip, labels included


def rounds_strip(image, d, replay, played: Flow, top: int, columns: Columns,
                 numbered: Sequence[int] = ()) -> None:
    """Who won each round and how, ours above theirs, ``STRIP`` tall. The
    ``numbered`` rounds get their number below, which takes 30 more."""
    look, y = d.look, top + 42
    for k, part in enumerate(played.parts):
        text = f"{'OT' if part.name == 'Overtime' else part.name} {part.us}-{part.them}".strip()
        # The last part can be shorter than its own label.
        x = columns.starts[part.first - 1]
        if k:
            x = min(x, columns.right - look.wide(d, text, SMALL))
        look.heading(d, (x, top + 14), text, SMALL, look.faint)
    size = round(min(columns.tile, TILE) * .62)
    for x, won, rnd in zip(columns.starts, played.results, replay["rounds"]):
        for row, mine in enumerate((True, False)):
            above = y + row * (TILE + 6)
            colour = look.empty if won is not mine else US if mine else look.tint(THEM, .92)
            look.box(d, (x, above, x + columns.tile, above + TILE), colour, 5)
            if won is mine:
                mark = glyph(rnd["end"], size)
                image.paste(mark, (round(x + (columns.tile - size) / 2),
                                   round(above + (TILE - size) / 2)), mark)
    y += 2 * TILE + 6 + 28
    font, end = _font(SMALL, True), 0
    for number in sorted(numbered):
        x, half = columns.middle(number), d.textlength(str(number), font=font) / 2
        if x - half >= end:             # in a very long match they can be too close
            d.text((x, y - 6), str(number), font=font, fill=look.ink, anchor="mm")
            end = x + half + 4
    y += 30 * bool(numbered)
    seen = {rnd["end"] for rnd in replay["rounds"]}
    x = PAD
    for kind, words in ENDINGS:
        if kind in seen:
            mark = glyph(kind, 20, look.faint)
            image.paste(mark, (round(x), y - 10), mark)
            d.text((x + 30, y), words, font=_font(SMALL), fill=look.faint, anchor="lm")
            x += 30 + d.textlength(words, font=_font(SMALL)) + 34


# ---------------------------------------------------------------------------
# The card
# ---------------------------------------------------------------------------

def scenery(image, splash, tall: int) -> None:
    """A map's painting across the top of a card, dark enough on the left for
    words and fading into the card below."""
    from PIL import Image
    if splash is not None:
        scene = splash.convert("RGB")
        scene = scene.resize((WIDTH, round(scene.height * WIDTH / scene.width)), Image.LANCZOS)
        above = max(0, (scene.height - tall) // 2)
        image.paste(scene.crop((0, above, WIDTH, above + tall)), (0, 0))
    across = Image.new("L", (WIDTH, 1))
    across.putdata([round(225 - 135 * min(1, x / (WIDTH * .75))) for x in range(WIDTH)])
    down = Image.new("L", (1, tall))
    down.putdata([round(255 * max(0, (y - tall * .55) / (tall * .45)) ** 1.4)
                  for y in range(tall)])
    for shade in (across, down):
        image.paste(Image.new("RGB", (WIDTH, tall), image.look.ground), (0, 0),
                    shade.resize((WIDTH, tall)))


def hero(image, portrait, middle: float, tall: int, mirrored: bool = False) -> None:
    """An agent in front of the scenery, from the head to about the hip."""
    from PIL import Image, ImageChops, ImageOps
    if portrait is None:
        return
    shown = tall - 14                               # of an agent of 1.75 times ``tall``
    body = portrait.crop(portrait.getbbox())
    body = body.crop((0, 0, body.width, round(body.height * shown / (tall * 1.75))))
    if mirrored:
        body = ImageOps.mirror(body)
    fade, foot = Image.new("L", (1, body.height)), body.height * 90 / shown
    fade.putdata([round(255 * min(1, (body.height - y) / foot)) for y in range(body.height)])
    body.putalpha(ImageChops.multiply(body.getchannel("A"), fade.resize(body.size)))
    body = small(body, (round(body.width * shown / body.height), shown))
    image.paste(body, (round(middle - body.width / 2), 14), body)


def head(image, d, splash, portrait, above: str, outcome: str, us: int, them: int,
         below: str, beside: str = "") -> None:
    """The top of a card: how it ended, over the map and the best player's agent.
    ``beside`` goes in small letters behind what is ``above``."""
    look = d.look
    scenery(image, splash, HEAD)
    hero(image, portrait, WIDTH - PAD - 150, HEAD)
    x = PAD + look.heading(d, (PAD, 52), above.upper(), 34, look.faint) + 22
    d.text((x, 54), beside, font=_font(SMALL), fill=look.ink, anchor="lm")
    look.heading(d, (PAD - 4, 122), outcome, 84, width=660, smallest=60)
    x = PAD - 2
    for text, colour in ((str(us), US), ("-", look.faint), (str(them), THEM)):
        x += look.heading(d, (x, 216), text, 84, colour) + 22
    if below:
        words, font = _fit(d, below, 32, 640, True, SMALL)
        d.text((PAD, 294), words, font=font, fill=look.ink, anchor="lm")


Cell = List[Tuple[str, bool]]   # the parts of a number, and which is the squad's best


def cells(line, best, helped: Optional[Support] = None) -> List[Cell]:
    """A player's numbers, column by column. The last two need to know the kills."""
    def number(key, unit="", of=line):
        value = getattr(of, key)
        return ("-" if value is None else f"{value}{unit}",
                value is not None and value == best.get(key))
    found = [[number("kills"), number("deaths"), number("assists")],
             [number("acs")], [number("hs", "%")], [number("kast", "%")]]
    if helped:
        duels = f"{helped.openings_won}-{helped.openings_lost}"
        found += [[(duels, helped.openings_won == best.get("openings_won"))],
                  [number("trades", of=helped)]]
    return found


def _aside(d, words: str) -> float:
    """What goes behind a name, and the space in front of it."""
    return 12 + d.textlength(words, font=_font(SMALL)) if words else 0


class Table:
    """The columns of numbers behind the names, with the same gap between all of them.

    How wide one is depends on what is in it, so it has to know every row. A name
    gets the room it needs as long as the columns stay ``APART``, and what is left
    over spreads them out."""
    HEADINGS = (("K / D / A",), ("ACS",), ("HS",), ("KAST",), ("Openings", "Opens"), ("Trades",))
    INSIDE = 16                 # from the last number to the end of its row

    def __init__(self, d, left: int, rows: Sequence[Sequence[Cell]],
                 names: Sequence[Tuple[str, str]], room: float = 0, size: int = 30) -> None:
        """The names, each with its aside (``row``), start at ``left`` and have at
        least ``room``."""
        self.d, self.size = d, size
        columns = list(zip(*rows))
        needed, least = (max(room, *(d.textlength(name, font=_font(tall, True)) + _aside(d, aside)
                                     for name, aside in names)) for tall in (34, SMALL))
        for shorter in (0, -1):
            self.headings = [words[shorter] for words in self.HEADINGS[:len(columns)]]
            wide = [max(self._wide(cell, size) for cell in column) for column in columns]
            wide[-1] += 2 * self.INSIDE
            wide = [max(w, d.look.wide(d, words, SMALL, False))
                    for w, words in zip(wide, self.headings)]
            free = WIDTH - PAD - left - sum(wide)
            self.room = min(needed, max(least, free - APART * len(wide)))
            gap = (free - self.room) / len(wide)
            if gap >= CLOSE:
                break
        else:
            gap = max(gap, LEAST)
            self.room = free - gap * len(wide)
        self.boxes: List[Tuple[float, float]] = []      # from where to where each column is
        end = WIDTH - PAD
        for w in reversed(wide):
            self.boxes.insert(0, (end - w, end))
            end -= w + gap

    def _parts(self, cell: Cell, size: int):
        """The pieces of a number as (text, font, best), slashes included."""
        for k, (text, top) in enumerate(cell):
            if k:
                yield "/", _font(size), None
            yield text, _font(size, top), top

    def _wide(self, cell: Cell, size: int) -> float:
        parts = list(self._parts(cell, size))
        return (sum(self.d.textlength(text, font=font) for text, font, _ in parts)
                + size // 12 * (len(parts) - 1))

    def head(self, y: float, says: str = "is best of the squad") -> None:
        """What the columns are, and what gold ``says`` in them, if there is any."""
        look, x = self.d.look, PAD
        for text, strong, colour in (("Gold", True, GOLD), (says, False, look.faint)) if says else ():
            x += look.heading(self.d, (x, y), text, SMALL, colour, strong) + SPACE
        for words, (start, end) in zip(self.headings, self.boxes):
            look.heading(self.d, ((start + end) / 2, y), words, SMALL, look.faint, False, "mm")

    def numbers(self, y: float, row: Sequence[Cell], size: int = 0, ink=None) -> None:
        """A row's numbers, the squad's best in bold gold."""
        size, look = size or self.size, self.d.look
        for (start, end), cell in zip(self.boxes, row):
            x = (start + end - self._wide(cell, size)) / 2
            for text, font, top in self._parts(cell, size):
                self.d.text((x, y), text, font=font, anchor="lm", fill=GOLD if top else
                            look.faint if top is None else ink or look.ink)
                x += self.d.textlength(text, font=font) + size // 12


LINE = dict(kills=max, deaths=min, assists=max, acs=max, hs=max, kast=max)
HELP = dict(openings_won=max, trades=max)


def best_of(lines, picks=LINE) -> Dict[str, int]:
    """The best number in each column, when not everyone has the same."""
    best = {}
    for key, pick in picks.items():
        values = [getattr(line, key) for line in lines if getattr(line, key) is not None]
        if len(set(values)) > 1:
            best[key] = pick(values)
    return best


@lru_cache(maxsize=64)
def note_mark(mark: str, tone: str, played: float, reached: bool, size: int = 28):
    """What a coach's line is about: a triangle up or down, or a goal as a ring
    that fills with the games played for it, ticked off when it was reached."""
    from PIL import Image, ImageDraw
    big = 4 * size
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    if mark in ("up", "down"):
        tip, foot = (.12, .84) if mark == "up" else (.88, .16)
        d.polygon([(big * x, big * y) for x, y in ((.5, tip), (.9, foot), (.1, foot))],
                  fill=TONES["good"] if mark == "up" else WORK)
        return small(image, size)
    colour = {"good": TONES["good"], "bad": WORK}.get(tone, US if played < 1 else INK2)
    box, width = (big * .06, big * .06, big * .94, big * .94), round(big * .17)
    if reached:
        d.ellipse(box, fill=colour)
        tick = glyph("bomb defused", round(big * .56))
        image.alpha_composite(tick, ((big - tick.width) // 2, (big - tick.height) // 2))
    else:
        d.ellipse(box, outline=(84, 84, 82), width=width)
        d.arc(box, -90, -90 + 360 * played, fill=colour, width=width)
    return small(image, size)


class Spacing(NamedTuple):
    """How close together everything in the rows is."""
    row: int = 62               # a player without the coach's lines
    face: int = 50
    note: int = 38              # one of those lines
    gap: int = GAP
    cheer: bool = True          # whether what a goal came to gets a second line

    def of(self, note) -> int:
        """How much of a row a coach's note takes."""
        return self.note + bool(note.cheer) * (self.note + 14 if self.cheer else 6)


BAR, INDENT = 8, 12             # in front of a row, and on either side of its portrait
MARK = 34                       # what a coach's line is about, in front of it
NOTE_END = WIDTH - PAD - 20


def names_from(size: int) -> int:
    """Where the names start behind portraits of a ``size``."""
    return PAD + BAR + INDENT + size + INDENT


def _note(image, d, left: float, y: float, note, spacing: Spacing) -> None:
    """One note from the coach (``coach_recap.Note``), its first line around ``y``.
    A goal that was reached is something to celebrate."""
    look = d.look
    if note.cheer:
        top, tall = y - spacing.note // 2 + 3, spacing.of(note) - 8
        look.box(d, (left - 12, top, NOTE_END + 10, top + tall), look.tint(TONES["good"], .32))
        mark = note_mark(note.mark, note.tone, note.played, True, 48 if spacing.cheer else 26)
        image.paste(mark, (left - 2, top + (tall - mark.height) / 2), mark)
        left += mark.width + 12
        y = top + (22 if spacing.cheer else tall / 2)
        d.text((left, y), "Goal reached!", font=_font(28, True), fill=look.ink, anchor="lm")
        beside = left + d.textlength("Goal reached!", font=_font(28, True)) + 16
        second = note.cheer[0].upper() + note.cheer[1:]
        for x, below, text in ((beside, 0, note.text), (left, 36, second))[:1 + spacing.cheer]:
            text, font = _fit(d, text, SMALL, NOTE_END - x, False, SMALL)
            d.text((x, y + below), text, font=font, fill=look.ink, anchor="lm")
        return
    mark = note_mark(note.mark, note.tone, note.played, False)
    image.paste(mark, (left - 4, y - mark.height / 2), mark)
    left, right = left + MARK, NOTE_END
    if note.aside:
        ended = note.played >= 1
        font, tone = _font(SMALL, ended), {"good": TONES["good"], "bad": WORK}.get(note.tone)
        d.text((right, y), note.aside, font=font, anchor="rm",
               fill=tone if ended and tone else look.faint)
        right -= d.textlength(note.aside, font=font) + 20
    text, font = _fit(d, note.text, 28, right - left, False, SMALL)
    d.text((left, y), text, font=font, fill=look.ink, anchor="lm")


def _badge_width(d, words: str) -> float:
    return d.textlength(words, font=_font(SMALL, True)) + 52


def _promoted(d, x: float, y: float, words: str) -> None:
    """The badge of who ranked up with this match."""
    look = d.look
    look.box(d, (x, y - 17, x + _badge_width(d, words), y + 17), look.tint(TONES["good"], .55), 8)
    d.polygon([(x + 12, y + 8), (x + 32, y + 8), (x + 22, y - 9)], fill=look.ink)
    d.text((x + 40, y), words, font=_font(SMALL, True), fill=look.ink, anchor="lm")


def _beside(d, left: float, promoted: str, notes: Sequence) -> float:
    """How far the first of the coach's lines moves to the right for the badge in
    front of it, or 0 when it is too long for that and goes below."""
    if not promoted or not notes or notes[0].cheer:
        return 0
    note, wide = notes[0], _badge_width(d, promoted) + 18
    words = d.textlength(note.text, font=_font(SMALL)) + bool(note.aside) * (
        20 + d.textlength(note.aside, font=_font(SMALL, note.played >= 1)))
    return wide if left + wide + MARK + words <= NOTE_END else 0


def _row_height(d, notes: Sequence, promoted: str, spacing: Spacing) -> int:
    own_line = promoted and not _beside(d, names_from(spacing.face), promoted, notes)
    return spacing.row + sum(map(spacing.of, notes)) + bool(own_line) * spacing.note


def row(image, d, y: int, name: str, agent: str, table: Table, numbers: Sequence[Cell],
        notes: Sequence, art: Art, spacing: Spacing = Spacing(),
        under: Optional[Callable[[float, float], None]] = None, usual: Sequence[Cell] = (),
        aside: str = "", promoted: str = "") -> int:
    """A player: their numbers in the ``table`` and the coach's lines. ``under`` draws
    something from a point on below their name, and next to that go their ``usual``
    numbers. ``aside`` goes behind the name, and the rank they were just ``promoted``
    to below it. Returns where the next one goes."""
    look, left = d.look, names_from(spacing.face)
    tall = _row_height(d, notes, promoted, spacing)
    look.box(d, (PAD, y, WIDTH - PAD, y + tall), look.card)
    look.box(d, (PAD, y, PAD + BAR, y + tall), US, 4)
    portrait = face(art, agent, spacing.face)
    image.paste(portrait, (PAD + BAR + INDENT, y + (spacing.row - spacing.face) / 2), portrait)
    first = y + (32 if under else spacing.row / 2)
    room = table.room - _aside(d, aside)
    text, font = _fit(d, name, 34, room, True, SMALL)
    if text != name:                                # rather thin than cut off
        text, font = _fit(d, name, SMALL, room, False, SMALL)
    d.text((left, first), text, font=font, fill=look.ink, anchor="lm")
    d.text((left + d.textlength(text, font=font) + 12, first + 2), aside, font=_font(SMALL),
           fill=look.faint, anchor="lm")
    table.numbers(first, numbers)
    if under:
        table.numbers(y + 75, usual, SMALL, look.faint)
        under(left, y + 75)
    at = y + spacing.row + spacing.note * .3
    beside = _beside(d, left, promoted, notes)
    if promoted:
        _promoted(d, left, at, promoted)
        at += 0 if beside else spacing.note
    for k, note in enumerate(notes):
        _note(image, d, left + (0 if k else beside), at, note, spacing)
        at += spacing.of(note)
    return y + tall + spacing.gap


# ---------------------------------------------------------------------------
# The wall
# ---------------------------------------------------------------------------

class Tile(NamedTuple):
    name: str
    agents: Sequence[str]       # one, or a whole squad's
    accolades: Sequence[Award]
    everyone: bool = False      # what the squad did together


def _shortened(d, text: str, width: float):
    """The text and font that fit ``width``: a little smaller first, then with fewer
    words. Only a very long one, which is somebody's name, is cut itself."""
    fitting, font = _fit(d, text, SMALL, width, False, SMALL - 2)
    if fitting != text:
        whole = fitting[:-1].rsplit(" ", 1)[0]
        if len(text[len(whole):].split()[0]) <= LONG_WORD:
            fitting = whole + "…"
    return fitting, font


def _tile(image, d, x: int, y: int, wide: int, tall: int, tile: Tile, art: Art) -> None:
    """What one player did well, or everyone together: below each other, or next to
    each other on a tile as ``wide`` as the wall."""
    squad = tile.everyone
    d.rounded_rectangle((x, y, x + wide, y + tall), 14,
                        fill=_tint(GOLD, .34) if squad else _tint(US, .32))
    left, size = x + 14, 40
    for agent in tile.agents:
        portrait = face(art, agent, size)
        image.paste(portrait, (left, y + 9), portrait)
        left += 26 if squad else size
    left += 26 if squad else 12
    text, font = _fit(d, tile.name, 28, x + wide - 14 - left, True, SMALL - 2)
    d.text((left, y + 29), text, font=font, fill=INK, anchor="lm")
    across = (wide + TILE_GAP) // 2 if wide == INNER else 0     # the second one below a tile
    for k, award in enumerate(tile.accolades):
        left = x + 14 + k * across
        top = y + TILE_HEAD + (0 if across else k * ACCOLADE)
        icon = small(award_icon(award.key, 2 * ICON), ICON)
        image.paste(icon, (left, top + 4), icon)
        room = (across - TILE_GAP if across else wide) - 14 - ICON - 14 - 14
        left += ICON + 14
        text, font = _fit(d, award.title, 30, room, True, SMALL)
        d.text((left, top + 15), text, font=font, fill=INK if squad else GOLD, anchor="lm")
        text, font = _shortened(d, award.text, room)
        d.text((left, top + 45), text, font=font, fill=INK, anchor="lm")


def wall(image, d, y: int, tiles: Sequence[Tile], art: Art) -> int:
    """Two tiles next to each other, and one that is left over as wide as both.
    Returns where the wall ends."""
    half = (INNER - TILE_GAP) // 2
    for k in range(0, len(tiles), 2):
        pair = tiles[k:k + 2]
        most = max(len(tile.accolades) for tile in pair) if len(pair) == 2 else 1
        tall = TILE_HEAD + ACCOLADE * most + TILE_FOOT
        for n, tile in enumerate(pair):
            _tile(image, d, PAD + n * (half + TILE_GAP), y, half if len(pair) == 2 else INNER,
                  tall, tile, art)
        y += tall + TILE_GAP
    return y - TILE_GAP


# ---------------------------------------------------------------------------
# The card, section by section
# ---------------------------------------------------------------------------

class Scene(NamedTuple):
    """Everything a card shows. Players are indexes in the replay."""
    facts: Facts
    played: Flow
    squad: List[int]                    # whom to show, best first
    names: Dict[int, str]
    accolades: Accolades
    notes: Mapping[int, Sequence]       # the coach's lines (``coach_recap.Note``)
    art: Art
    support: Mapping[int, Support]      # opening duels and trades, empty when unknown
    us: Together                        # the whole team in numbers, and the other one
    them: Together
    kind: str = ""                      # the mode, and how long it took
    promoted: Mapping[int, Optional[str]] = {}      # who ranked up, and to what if it is known

    def tiles(self) -> List[Tile]:
        """The wall, the squad's own tile last."""
        agent = self.facts.agent
        everyone = [Tile(self.names[i], [agent[i]], self.accolades.get(i, ())) for i in self.squad]
        everyone.append(Tile("The whole squad", [agent[i] for i in self.squad],
                             self.accolades.get(None, ()), True))
        return [tile for tile in everyone if tile.accolades]


def _result(image, d, scene: Scene) -> int:
    replay, played, art = scene.facts.replay, scene.played, scene.art
    head(image, d, art.splash, art.portrait, str(replay["map"] or "Unknown map"),
         OUTCOME[played.won], played.us, played.them, played.story, scene.kind)
    rounds_strip(image, d, replay, played, HEAD + 6, Columns(played))
    return HEAD + 6 + STRIP


def _result_in_words(scene: Scene) -> str:
    replay, played = scene.facts.replay, scene.played
    lines = [f"{OUTCOME[played.won].capitalize()} {played.us}-{played.them} on "
             f"{replay['map'] or 'an unknown map'}" + (f", {scene.kind}" if scene.kind else ""),
             played.story]
    ended = dict(ENDINGS)
    for part in played.parts:
        rounds = zip(played.results[part.first - 1:part.last], replay["rounds"][part.first - 1:])
        lines.append(f"{part.name or 'Rounds'} {part.us}-{part.them}: " + ", ".join(
            {True: "won", False: "lost", None: "drawn"}[won]
            + (f" ({ended[rnd['end']].lower()})" if rnd["end"] in ended else "")
            for won, rnd in rounds))
    return "\n".join(filter(None, lines))


def _versus(scene: Scene) -> List[Tuple[str, str, str]]:
    """The team against the other one, as (what, ours, theirs)."""
    us, them = scene.us, scene.them
    found = []
    if None not in (us.openings, them.openings):
        found.append(("Openings", str(us.openings), str(them.openings)))
    if us.traded and them.traded and us.traded.of and them.traded.of:
        found.append(("Traded", *(f"{round(100 * side.won / side.of)}%"
                                  for side in (us.traded, them.traded))))
    if None not in (us.assists, them.assists):
        found.append(("Assists", str(us.assists), str(them.assists)))
    if us.after_first and us.after_first.of:
        won, of = us.after_first
        found.append(("After our first kill", f"{won}-{of - won}", ""))
    return found


VERSUS = 52                     # how tall the line with it is


def _team_line(d, y: int, versus: Sequence[Tuple[str, str, str]]) -> None:
    """The team against the other one, spread over the whole width."""
    look = d.look

    def numbers(ours: str, theirs: str):
        return ((ours, True, US), ("-" * bool(theirs), False, look.faint), (theirs, True, THEM))
    wide = [look.wide(d, what, SMALL, False) + SPACE
            + sum(d.textlength(text, font=_font(SMALL, bold)) for text, bold, _ in numbers(*both))
            for what, *both in versus]
    gap, x = (INNER - sum(wide)) / max(1, len(wide) - 1), PAD
    for (what, *both), w in zip(versus, wide):
        at = x + look.heading(d, (x, y + 14), what, SMALL, look.faint, False) + SPACE
        for text, bold, colour in numbers(*both):
            d.text((at, y + 14), text, font=_font(SMALL, bold), fill=colour, anchor="lm")
            at += d.textlength(text, font=_font(SMALL, bold))
        x += w + gap
    d.line((PAD, y + 38, WIDTH - PAD, y + 38), fill=look.rule, width=2)


def _worth(note) -> int:
    """Which of the coach's lines to keep when there is no room for all of them."""
    if note.mark == "goal":
        return 4 if note.cheer else 3 if note.played >= 1 else 0
    return 2 if note.mark == "down" else 1      # the wall has what went well


def _arranged(d, room: int, notes: Mapping[int, Sequence], badges: Mapping[int, str]
              ) -> Tuple[Spacing, Dict[int, list]]:
    """The widest spacing in which all the rows fit ``room``, and the coach's lines
    for them. When that is too much to say even for the closest one, the least
    important line of whoever has the most is left out."""
    kept = {i: list(own) for i, own in notes.items()}
    while True:
        for cheer in (True, False):
            for step in range(7):
                spacing = Spacing(62 - 2 * step, 50 - step, 38 - step, GAP - step // 2, cheer)
                tall = sum(_row_height(d, own, badges.get(i, ""), spacing) + spacing.gap
                           for i, own in kept.items()) - spacing.gap
                if tall <= room:
                    return spacing, kept
        most = max(kept.values(), key=len)
        if not most:
            return spacing, kept
        most.remove(min(most, key=_worth))


def _scoreboard(image, d, scene: Scene) -> int:
    lines, support, squad = scene.facts.lines, scene.support, scene.squad
    y, versus = EDGE, _versus(scene) if support else ()
    if versus:
        _team_line(d, y, versus)
        y += VERSUS
    badges = {i: rank or "Rank up" for i, rank in scene.promoted.items()}
    spacing, notes = _arranged(d, TALLEST - EDGE - y - 36,
                               {i: scene.notes.get(i, ()) for i in squad}, badges)
    best = {**best_of([lines[i] for i in squad]),
            **(best_of([support[i] for i in squad], HELP) if support else {})}
    rows = {i: cells(lines[i], best, support.get(i)) for i in squad}
    left = names_from(spacing.face)
    says = "is best of the squad" if len(squad) > 1 else ""
    legend = PAD - left + d.look.wide(d, "Gold", SMALL) + SPACE + d.look.wide(d, says, SMALL, False)
    table = Table(d, left, list(rows.values()), [(scene.names[i], "") for i in squad],
                  legend if says else 0)
    table.head(y + 14, says)
    y += 36
    for i in squad:
        y = row(image, d, y, scene.names[i], scene.facts.agent[i], table, rows[i], notes[i],
                scene.art, spacing, promoted=badges.get(i, ""))
    return y - spacing.gap


def _scoreboard_in_words(scene: Scene) -> str:
    words = [", ".join(f"{what} {ours}" + f"-{theirs}" * bool(theirs)
                       for what, ours, theirs in _versus(scene))] if scene.support else []
    for i in scene.squad:
        line, helped = scene.facts.lines[i], scene.support.get(i)
        numbers = ["/".join("-" if n is None else str(n)
                            for n in (line.kills, line.deaths, line.assists))]
        numbers += [text.format(n) for n, text in (
            (line.acs, "{} ACS"), (line.hs, "{}% headshots"), (line.kast, "{}% KAST"))
            if n is not None]
        if helped:
            numbers += [f"openings {helped.openings_won}-{helped.openings_lost}",
                        f"{helped.trades} trade{'s' * (helped.trades != 1)}"]
        if i in scene.promoted:
            rank = scene.promoted[i]
            numbers.append(f"ranked up to {rank}" if rank else "ranked up")
        words += [f"{scene.names[i]} ({scene.facts.agent[i]}): {', '.join(numbers)}",
                  *(note.words() + (f": {note.cheer}" if note.cheer else "")
                    for note in scene.notes.get(i, ()))]
    return "\n".join(filter(None, words))


def _praise(image, d, scene: Scene) -> int:
    tiles = scene.tiles()
    return wall(image, d, EDGE, tiles, scene.art) if tiles else 0


def _praise_in_words(scene: Scene) -> str:
    return "\n".join(
        f"{tile.name}: " + ". ".join(f"{award.title}, {award.text}" for award in tile.accolades)
        for tile in scene.tiles())


# The pictures from top to bottom. Each is drawn from the top of an empty canvas and tells
# how far down it got, 0 when it has nothing to show, and says the same in words.
SECTIONS: Tuple[Tuple[Callable[..., int], Callable[[Scene], str]], ...] = (
    (_result, _result_in_words),
    (_scoreboard, _scoreboard_in_words),
    (_praise, _praise_in_words),
)


def render_card(scene: Scene) -> List[Panel]:
    """The pictures of a match."""
    cut: List[Panel] = []
    for draw, _ in SECTIONS:
        canvas = Canvas(WIDTH, TALLEST, RECAP)
        bottom = draw(canvas, canvas.d, scene)
        if bottom:
            cut.append(Panel(_saved(canvas.crop((0, 0, WIDTH, bottom + EDGE))),
                             range(len(cut), len(cut) + 1)))
    return cut


def in_words(scene: Scene) -> List[str]:
    """What a card shows, with a text for each picture."""
    return [words for _, say in SECTIONS for words in [say(scene)] if words]
