"""The pictures of a match recap: the whole match at a glance.

There are three (``SECTIONS``), which go below each other. The first has the map,
the result, and who won every round and how. The second has the squad with the
numbers people look for, what the coach says, and the team against the other one.
The third is what everyone did well (``highlights``).

They are made to be read on a phone, where they are about 390 pixels wide, so
nothing here is smaller than ``SMALL``. On a computer Discord shrinks a picture until
it fits in ``SHOWN``, and one taller than ``TALLEST`` would lose some of its width.
The first one is ``NARROW`` on purpose, and none of the others is too tall: the rows move closer together when there is a lot to say (``_arranged``).
A session's card can be longer and is cut into pictures like that (``panels``).

They are drawn on a ``canvas``, with more pixels than they are laid out in. The other
cards share the look, the fonts and most of the pieces here. No card explains its colours
or marks.

Everything drawn is handed in, pictures included (``card_art.Art``), so drawing never
waits for the network. Blocking all the same: run it on a worker thread.
"""

import unicodedata
from functools import lru_cache
from io import BytesIO
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

import highlights
from canvas import Canvas, Look, real, small
from card_art import Art, face, without_edges
from match_awards import Accolades
from match_facts import Facts, Flow, Support, Together
from palette import FAINT, GOLD, GOOD, INK, RULE, THEM, US, WORK
from replay_chart import _fit, _font, drawable
from round_strip import ENDINGS, halves

WIDTH = 1080
NARROW = 720                    # the first picture, which has little to say in a line
PAD = Look.margin
INNER = WIDTH - 2 * PAD
SMALL = 26                      # about 9.5 px on a phone
HEAD = 336                      # the painting with the result on it
FACE, ROW = 84, 104             # a player's portrait and row, with a second line
GAP = 8                         # between two rows
SHOWN = 600, 350                # the most room Discord gives one picture on a computer
TALLEST = WIDTH * SHOWN[1] // SHOWN[0]      # what still gets all of the width
EDGE = 20                       # above and below what is on a panel
SPACE = 9                       # between two words of the smallest size
APART, CLOSE, LEAST = 26, 18, 12    # between two columns: good, still good, for a very long name
OUTCOME = {True: "VICTORY", False: "DEFEAT", None: "DRAW"}
STACKS = {2: "Duo", 3: "Trio", 4: "4 stack", 5: "5 stack"}      # who queued together


# ---------------------------------------------------------------------------
# Names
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
def glyph(kind: str, size: int):
    """A tick, a cross, or a dot for neither."""
    from PIL import Image, ImageDraw
    big = 4 * size
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    width = max(4, round(big * .15))

    def line(*points):
        at = [(x * big, y * big) for x, y in points]
        d.line(at, fill=INK, width=width, joint="curve")
        for x, y in (at[0], at[-1]):
            d.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=INK)
    if kind == "cross":
        line((.2, .2), (.8, .8))
        line((.2, .8), (.8, .2))
    elif kind == "tick":
        line((.13, .53), (.4, .8), (.87, .22))
    else:
        d.ellipse((big * .36, big * .36, big * .64, big * .64), fill=INK)
    return small(image, size)


# ---------------------------------------------------------------------------
# The card
# ---------------------------------------------------------------------------

def scenery(image, splash, tall: int) -> None:
    """A map's painting across the top of a card, dark enough on the left for
    words and fading into the card below."""
    from PIL import Image
    wide = image.wide
    if splash is not None:
        scene = splash.convert("RGB")
        across = max(wide, round(scene.width * tall / scene.height))
        scene = scene.resize((across, round(scene.height * across / scene.width)), Image.LANCZOS)
        left, above = (across - wide) // 2, max(0, (scene.height - tall) // 2)
        image.paste(scene.crop((left, above, left + wide, above + tall)), (0, 0))
    across = Image.new("L", (wide, 1))
    across.putdata([round(225 - 135 * min(1, x / (wide * .75))) for x in range(wide)])
    down = Image.new("L", (1, tall))
    down.putdata([round(255 * max(0, (y - tall * .55) / (tall * .45)) ** 1.4)
                  for y in range(tall)])
    for shade in (across, down):
        image.paste(Image.new("RGB", (wide, tall), image.look.ground), (0, 0),
                    shade.resize((wide, tall)))


def hero(image, portrait, middle: float, tall: int) -> None:
    """An agent in front of the scenery, from the head to about the hip."""
    from PIL import Image, ImageChops
    if portrait is None:
        return
    shown = tall - 14                               # of an agent of 1.75 times ``tall``
    body = without_edges(portrait)
    body = body.crop((0, 0, body.width, round(body.height * shown / (tall * 1.75))))
    fade, foot = Image.new("L", (1, body.height)), body.height * 90 / shown
    fade.putdata([round(255 * min(1, (body.height - y) / foot)) for y in range(body.height)])
    body.putalpha(ImageChops.multiply(body.getchannel("A"), fade.resize(body.size)))
    body = small(body, (round(body.width * shown / body.height), shown))
    image.paste(body, (round(middle - body.width / 2), 14), body)


def head(image, d, splash, portrait, above: str, outcome: str, us: int, them: int,
         below: str, beside: str = "", middle: float = 190) -> float:
    """The top of a card: how it ended, over the map and the best player's agent, whose
    ``middle`` is so far from the right. ``beside`` goes in small letters behind what is
    ``above``. Returns where the score ends."""
    look = d.look
    scenery(image, splash, HEAD)
    hero(image, portrait, image.wide - middle, HEAD)
    left = look.margin
    x = left + look.heading(d, (left, 52), above, 34, look.faint) + 22
    d.text((x, 54), beside, font=_font(SMALL), fill=look.ink, anchor="lm")
    look.heading(d, (left - 4, 122), outcome, 84, width=660, smallest=60)
    x = left - 2
    for text, colour in ((str(us), US), ("-", look.faint), (str(them), THEM)):
        x += look.heading(d, (x, 216), text, 84, colour) + 22
    if below:
        words, font = _fit(d, below, 32, 640, True, SMALL)
        d.text((left, 294), words, font=font, fill=look.ink, anchor="lm")
    return x


def _mvp(d, left: float, right: float, y: float, name: str) -> None:
    """Who the agent on a card is, between ``left`` and ``right``: the player with the
    best score of the team. The tag is in front of the name, or above a long one."""
    look, tag, room = d.look, 88, right - left - 28
    words, font = _fit(d, name, 32, room - tag, True, SMALL)
    above = words != name
    if above:
        words, font = _fit(d, name, 32, room, True, SMALL)
        if words != name:                           # rather thin than cut off
            words, font = _fit(d, name, SMALL, room, False, SMALL)
    start = right - d.textlength(words, font=font) - 28
    x, top = (start, y - 72) if above else (start - tag, y - 24)
    look.box(d, (start, y - 24, right, y + 24), look.card, "round")
    look.box(d, (x, top, x + tag, top + 48), GOLD, "bar")
    d.text((x + tag / 2, top + 24), "MVP", font=_font(30, True), fill=look.ground, anchor="mm")
    d.text((start + 14, y), words, font=font, fill=look.ink, anchor="lm")


class Cell(NamedTuple):
    parts: List[Tuple[str, bool]]       # of a number, and which is the squad's best
    moved: int = 0                      # 1 or -1 far above or below their usual


def cells(line, best, helped: Optional[Support] = None, moved: Mapping[str, int] = {}) -> List[Cell]:
    """A player's numbers, column by column. The last two need to know the kills.
    Those that ``moved`` away from the player's usual get an arrow."""
    def number(key, unit="", of=line):
        value = getattr(of, key)
        return ("-" if value is None else f"{value}{unit}",
                value is not None and value == best.get(key))
    found = [Cell([number("kills"), number("deaths"), number("assists")])]
    found += [Cell([number(key, unit)], moved.get(key, 0))
              for key, unit in (("acs", ""), ("hs", "%"), ("kast", "%"))]
    if helped:
        duels = f"{helped.openings_won}-{helped.openings_lost}"
        found += [Cell([(duels, helped.openings_won == best.get("openings_won"))]),
                  Cell([number("trades", of=helped)])]
    return found


class Table:
    """The columns of numbers behind the names, with the same gap between all of them.

    How wide one is depends on what is in it, so it has to know every row. A name
    gets the room it needs as long as the columns stay ``APART``, and what is left
    over spreads them out. A column in which nobody has a number is left out."""
    HEADINGS = (("K / D / A",), ("ACS",), ("HS",), ("KAST",), ("Openings", "Opens"), ("Trades",))
    INSIDE = 16                 # from the last number to the end of its row
    ARROW = 24                  # an arrow behind a number, and the space in front of it

    def __init__(self, d, left: int, rows: Sequence[Sequence[Cell]], names: Sequence[str],
                 size: int = 30) -> None:
        """The names start at ``left``."""
        self.d, self.size = d, size
        right = WIDTH - d.look.margin
        columns = list(zip(*rows))
        self.known = [k for k, column in enumerate(columns)
                      if not k or any(text != "-" for cell in column for text, _ in cell.parts)]
        columns = [columns[k] for k in self.known]
        needed, least = (max(d.textlength(name, font=_font(tall, True)) for name in names)
                         for tall in (34, SMALL))
        for shorter in (0, -1):
            self.headings = [self.HEADINGS[k][shorter] for k in self.known]
            wide = [max(self._wide(cell) for cell in column)
                    + 2 * (self.ARROW - LEAST // 2) * any(cell.moved for cell in column)
                    for column in columns]
            wide[-1] += 2 * self.INSIDE
            wide = [max(w, d.look.wide(d, words, SMALL, False))
                    for w, words in zip(wide, self.headings)]
            free = right - left - sum(wide)
            self.room = min(needed, max(least, free - APART * len(wide)))
            gap = (free - self.room) / len(wide)
            if gap >= CLOSE:
                break
        else:
            gap = max(gap, LEAST)
            self.room = free - gap * len(wide)
        self.boxes: List[Tuple[float, float]] = []      # from where to where each column is
        end = right
        for w in reversed(wide):
            self.boxes.insert(0, (end - w, end))
            end -= w + gap

    def _parts(self, cell: Cell):
        """The pieces of a number as (text, font, best), slashes included."""
        for k, (text, top) in enumerate(cell.parts):
            if k:
                yield "/", _font(self.size), None
            yield text, _font(self.size, top), top

    def _wide(self, cell: Cell) -> float:
        parts = list(self._parts(cell))
        return (sum(self.d.textlength(text, font=font) for text, font, _ in parts)
                + self.size // 12 * (len(parts) - 1))

    def head(self, y: float) -> None:
        """What the columns are."""
        look = self.d.look
        for words, (start, end) in zip(self.headings, self.boxes):
            look.heading(self.d, ((start + end) / 2, y), words, SMALL, look.faint, False, "mm")

    def numbers(self, y: float, row: Sequence[Cell]) -> None:
        """A row's numbers, the squad's best in bold gold. An arrow hangs behind its
        number, so that the numbers of a column stay below each other."""
        look, space = self.d.look, self.size // 12
        for (start, end), cell in zip(self.boxes, (row[k] for k in self.known)):
            x = (start + end - self._wide(cell)) / 2
            for text, font, top in self._parts(cell):
                self.d.text((x, y), text, font=font, anchor="lm",
                            fill=GOLD if top else look.faint if top is None else look.ink)
                x += self.d.textlength(text, font=font) + space
            if cell.moved:
                x, tip = x - space + self.ARROW - 9, 8 * cell.moved
                self.d.polygon([(x, y - tip), (x + 9, y + tip), (x - 9, y + tip)],
                               fill=GOOD if cell.moved > 0 else WORK)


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
                  fill=GOOD if mark == "up" else WORK)
        return small(image, size)
    colour = {"good": GOOD, "bad": WORK}.get(tone, US if played < 1 else FAINT)
    box, width = (big * .06, big * .06, big * .94, big * .94), round(big * .17)
    if reached:
        d.ellipse(box, fill=colour)
        tick = glyph("tick", round(big * .56))
        image.alpha_composite(tick, ((big - tick.width) // 2, (big - tick.height) // 2))
    else:
        d.ellipse(box, outline=RULE, width=width)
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


BAR, INDENT = 8, 12             # in front of a row, and on either side of its face
MARK = 34                       # what a coach's line is about, in front of it


def names_from(look: Look, size: int) -> int:
    """Where the names start behind faces of a ``size``."""
    return look.margin + BAR + INDENT + size + INDENT


def _notes_end(look: Look) -> int:
    return WIDTH - look.margin - 20


def _note(image, d, left: float, y: float, note, spacing: Spacing) -> None:
    """One note from the coach (``coach_recap.Note``), its first line around ``y``.
    A goal that was reached is something to celebrate."""
    look, end = d.look, _notes_end(d.look)
    if note.cheer:
        top, tall = y - spacing.note // 2 + 3, spacing.of(note) - 8
        look.box(d, (left - 12, top, end + 10, top + tall), look.tint(GOOD, .32))
        mark = note_mark(note.mark, note.tone, note.played, True, 48 if spacing.cheer else 26)
        image.paste(mark, (left - 2, top + (tall - mark.height) / 2), mark)
        left += mark.width + 12
        y = top + (22 if spacing.cheer else tall / 2)
        d.text((left, y), "Goal reached!", font=_font(28, True), fill=look.ink, anchor="lm")
        beside = left + d.textlength("Goal reached!", font=_font(28, True)) + 16
        second = note.cheer[0].upper() + note.cheer[1:]
        for x, below, text in ((beside, 0, note.text), (left, 36, second))[:1 + spacing.cheer]:
            text, font = _fit(d, text, SMALL, end - x, False, SMALL)
            d.text((x, y + below), text, font=font, fill=look.ink, anchor="lm")
        return
    mark = note_mark(note.mark, note.tone, note.played, False)
    image.paste(mark, (left - 4, y - mark.height / 2), mark)
    left, right = left + MARK, end
    if note.aside:
        ended = note.played >= 1
        font, tone = _font(SMALL, ended), {"good": GOOD, "bad": WORK}.get(note.tone)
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
    look.box(d, (x, y - 17, x + _badge_width(d, words), y + 17), look.tint(GOOD, .55), "badge")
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
    return wide if left + wide + MARK + words <= _notes_end(d.look) else 0


def _row_height(d, notes: Sequence, promoted: str, spacing: Spacing) -> int:
    own_line = promoted and not _beside(d, names_from(d.look, spacing.face), promoted, notes)
    return spacing.row + sum(map(spacing.of, notes)) + bool(own_line) * spacing.note


def row(image, d, y: int, name: str, agent: str, table: Table, numbers: Sequence[Cell],
        notes: Sequence, art: Art, spacing: Spacing = Spacing(),
        under: Optional[Callable[[float, float], None]] = None, promoted: str = "") -> int:
    """A player: their numbers in the ``table`` and the coach's lines. ``under`` draws
    something from a point on below their name, and the rank they were just ``promoted``
    to goes there as well. Returns where the next one goes."""
    look, start, left = d.look, d.look.margin, names_from(d.look, spacing.face)
    tall = _row_height(d, notes, promoted, spacing)
    look.box(d, (start, y, WIDTH - start, y + tall), look.card)
    look.box(d, (start, y, start + BAR, y + tall), US, "bar")
    portrait = face(art, agent, spacing.face, look)
    image.paste(portrait, (start + BAR + INDENT, y + (spacing.row - spacing.face) / 2), portrait)
    first = y + (32 if under else spacing.row / 2)
    text, font = _fit(d, name, 34, table.room, True, SMALL)
    if text != name:                                # rather thin than cut off
        text, font = _fit(d, name, SMALL, table.room, False, SMALL)
    d.text((left, first), text, font=font, fill=look.ink, anchor="lm")
    table.numbers(first, numbers)
    if under:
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
    party: bool = False                 # whether the squad queued together

    def mvp(self) -> Optional[int]:
        """Who had the best score of the team, or None when nobody's is known."""
        best = self.squad[0]
        return best if self.facts.lines[best].acs else None

    def tiles(self) -> List[highlights.Tile]:
        """What everyone did well, the squad's own tile last."""
        called = STACKS.get(len(self.squad)) if self.party else None
        everyone = [highlights.Tile(self.names[i], self.accolades.get(i, ()), self.facts.agent[i])
                    for i in self.squad]
        everyone.append(highlights.Tile(called or "Team", self.accolades.get(None, ())))
        return [tile for tile in everyone if tile.accolades]


def _result(image, d, scene: Scene) -> int:
    replay, played, art, mvp = scene.facts.replay, scene.played, scene.art, scene.mvp()
    right = image.wide - d.look.margin
    end = head(image, d, art.splash, art.portraits.get(scene.facts.agent[scene.squad[0]]),
               str(replay["map"] or "Unknown map").upper(), OUTCOME[played.won], played.us,
               played.them, played.story, scene.kind, 112)
    if mvp is not None:
        _mvp(d, end, right, 232, scene.names[mvp])
    # As much air below as there is on both sides.
    return halves(image, d, replay, played, HEAD + 8, right) + d.look.margin - EDGE


def _result_in_words(scene: Scene) -> str:
    replay, played = scene.facts.replay, scene.played
    lines = [f"{OUTCOME[played.won].capitalize()} {played.us}-{played.them} on "
             f"{replay['map'] or 'an unknown map'}" + (f", {scene.kind}" if scene.kind else ""),
             played.story]
    if scene.mvp() is not None:
        lines.append(f"MVP: {scene.names[scene.mvp()]} ({scene.facts.agent[scene.mvp()]})")
    for part in played.parts:
        rounds = zip(played.results[part.first - 1:part.last], replay["rounds"][part.first - 1:])
        lines.append(f"{part.name or 'Rounds'} {part.us}-{part.them}: " + ", ".join(
            {True: "won", False: "lost", None: "drawn"}[won]
            + (f" ({ENDINGS[rnd['end']][1]})" if rnd["end"] in ENDINGS else "")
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
    x, end = look.margin, WIDTH - look.margin
    gap = (end - x - sum(wide)) / max(1, len(wide) - 1)
    d.line((x, y + 38, end, y + 38), fill=look.rule, width=2)
    for (what, *both), w in zip(versus, wide):
        at = x + look.heading(d, (x, y + 14), what, SMALL, look.faint, False) + SPACE
        for text, bold, colour in numbers(*both):
            d.text((at, y + 14), text, font=_font(SMALL, bold), fill=colour, anchor="lm")
            at += d.textlength(text, font=_font(SMALL, bold))
        x += w + gap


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
    table = Table(d, names_from(d.look, spacing.face), list(rows.values()),
                  [scene.names[i] for i in squad])
    table.head(y + 14)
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
    return highlights.draw(image, tiles, scene.art) if tiles else 0


def _praise_in_words(scene: Scene) -> str:
    return "\n".join(
        f"{tile.name if tile.agent else 'The whole squad'}: " + ". ".join(f"{award.title}, {award.text}" for award in tile.accolades)
        for tile in scene.tiles())


# The pictures from top to bottom, and how wide each is. It is drawn from the top of an empty canvas and tells
# how far down it got, 0 when it has nothing to show, and says the same in words.
SECTIONS: Tuple[Tuple[Callable[..., int], Callable[[Scene], str], int], ...] = (
    (_result, _result_in_words, NARROW),
    (_scoreboard, _scoreboard_in_words, WIDTH),
    (_praise, _praise_in_words, WIDTH),
)


def render_card(scene: Scene) -> List[Panel]:
    """The pictures of a match."""
    cut: List[Panel] = []
    for draw, _, wide in SECTIONS:
        canvas = Canvas(wide, TALLEST)
        bottom = draw(canvas, canvas.d, scene)
        if bottom:
            cut.append(Panel(_saved(canvas.crop((0, 0, wide, bottom + EDGE))),
                             range(len(cut), len(cut) + 1)))
    return cut


def in_words(scene: Scene) -> List[str]:
    """What a card shows, with a text for each picture."""
    return [words for _, say, _ in SECTIONS for words in [say(scene)] if words]
