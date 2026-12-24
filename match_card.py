"""The pictures of a match recap: the whole match at a glance.

The map and the result, who won every round and how, and the squad with the
numbers people look for and an award each. They are made to be read on a phone,
where they are about 390 pixels wide, so nothing here is smaller than ``SMALL``.

On a computer Discord shrinks a picture until it fits in ``SHOWN``. A tall card
would come out a third of its size there, so it is cut into wide ones that go
below each other (``panels``).

The look is the round replay's (``replay_chart``): the same fonts, team
colours and agent portraits. Everything drawn is handed in, pictures included
(``Art``), so drawing never waits for the network. Blocking all the same: run
it on a worker thread.
"""

import math
import unicodedata
from functools import lru_cache
from io import BytesIO
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from match_awards import Award
from match_facts import Facts, Flow
from replay_chart import (BG, CHIP, INK, INK2, THEM, TONES, US, _fit, _font, _tint, drawable)

WIDTH = 1080
PAD = 40
INNER = WIDTH - 2 * PAD
SMALL = 26                      # about 9.5 px on a phone
HEAD = 336                      # the painting with the result on it
FACE = 84
ROW, NOTE, GAP = 104, 38, 8     # a player's row, a coach's line in it, between two rows
SHOWN = 600, 350                # the most room Discord gives one picture on a computer
TALLEST = WIDTH * SHOWN[1] // SHOWN[0]      # what still gets all of the width
EDGE = 20                       # above and below what is on a panel
GOLD = (250, 199, 72)           # the best in the squad
WORK = (236, 131, 60)           # something to work on
# The columns: name, and where it is centred
COLUMNS = (("K / D / A", 628), ("ACS", 768), ("HS", 868), ("KAST", 972))
NAME_END = 520                  # where a name has to stop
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
    return image.resize((size, size), Image.LANCZOS)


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

    # From the last block up: how many panels, the tallest of them, and the slices.
    best: Dict[int, Tuple[int, int, tuple]] = {len(blocks): (0, 0, ())}
    for first in reversed(range(len(blocks))):
        best[first] = min(
            (best[end][0] + 1, max(best[end][1], tall(first, end)), ((first, end), *best[end][2]))
            for end in range(first + 1, len(blocks) + 1)
            if end == first + 1 or tall(first, end) <= TALLEST)
    return list(best[0][2])


def panels(image, blocks: Sequence[Block]) -> List[Panel]:
    """A tall card as pictures Discord shows as wide as it can, cut only between
    ``blocks``. The first one starts at the very top."""
    from PIL import Image
    cut = []
    for first, end in _spread(blocks):
        top, bottom = blocks[first][0], blocks[end - 1][1]
        above = EDGE if top else 0
        panel = Image.new("RGB", (WIDTH, above + bottom - top + EDGE), BG)
        panel.paste(image.crop((0, top, WIDTH, bottom)), (0, above))
        out = BytesIO()
        # A painting would make a PNG twice the size.
        panel.save(out, "JPEG", quality=90, subsampling=0)
        cut.append(Panel(out.getvalue(), range(first, end)))
    return cut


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
    return image.resize((size, size), Image.LANCZOS)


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
    y = top + 42
    for k, part in enumerate(played.parts):
        text = f"{'OT' if part.name == 'Overtime' else part.name} {part.us}-{part.them}".strip()
        # The last part can be shorter than its own label.
        x = columns.starts[part.first - 1]
        if k:
            x = min(x, columns.right - d.textlength(text, font=_font(SMALL, True)))
        d.text((x, top + 14), text, font=_font(SMALL, True), fill=INK2, anchor="lm")
    size = round(min(columns.tile, TILE) * .62)
    for x, won, rnd in zip(columns.starts, played.results, replay["rounds"]):
        for row, mine in enumerate((True, False)):
            above = y + row * (TILE + 6)
            colour = (38, 38, 37) if won is not mine else US if mine else _tint(THEM, .92)
            d.rounded_rectangle((x, above, x + columns.tile, above + TILE), 5, fill=colour)
            if won is mine:
                mark = glyph(rnd["end"], size)
                image.paste(mark, (round(x + (columns.tile - size) / 2),
                                   round(above + (TILE - size) / 2)), mark)
    y += 2 * TILE + 6 + 28
    font, end = _font(SMALL - 2, True), 0
    for number in sorted(numbered):
        x, half = columns.middle(number), d.textlength(str(number), font=font) / 2
        if x - half >= end:             # in a very long match they can be too close
            d.text((x, y - 6), str(number), font=font, fill=INK, anchor="mm")
            end = x + half + 4
    y += 30 * bool(numbered)
    seen = {rnd["end"] for rnd in replay["rounds"]}
    x = PAD
    for kind, words in ENDINGS:
        if kind in seen:
            mark = glyph(kind, 20, INK2)
            image.paste(mark, (round(x), y - 10), mark)
            d.text((x + 30, y), words, font=_font(SMALL - 2), fill=INK2, anchor="lm")
            x += 30 + d.textlength(words, font=_font(SMALL - 2)) + 34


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
        image.paste(Image.new("RGB", (WIDTH, tall), BG), (0, 0), shade.resize((WIDTH, tall)))


def hero(image, portrait, middle: float, tall: int, mirrored: bool = False) -> None:
    """An agent in front of the scenery, from the head to about the hip."""
    from PIL import Image, ImageOps
    if portrait is None:
        return
    body = portrait.crop(portrait.getbbox())
    height = round(tall * 1.75)
    body = body.resize((round(body.width * height / body.height), height), Image.LANCZOS)
    body = body.crop((0, 0, body.width, tall - 14))
    if mirrored:
        body = ImageOps.mirror(body)
    fade = Image.new("L", (1, body.height))
    fade.putdata([round(255 * min(1, (body.height - y) / 90)) for y in range(body.height)])
    shaded = Image.new("L", body.size, 0)
    shaded.paste(body.getchannel("A"), (0, 0), fade.resize(body.size))
    image.paste(body, (round(middle - body.width / 2), 14), shaded)


def head(image, d, splash, portrait, above: str, outcome: str, us: int, them: int,
         below: str) -> None:
    """The top of a card: how it ended, over the map and the best player's agent."""
    scenery(image, splash, HEAD)
    hero(image, portrait, WIDTH - PAD - 150, HEAD)
    d.text((PAD, 52), above.upper(), font=_font(34, True), fill=INK2, anchor="lm")
    words, font = _fit(d, outcome, 84, 660, True, 60)
    d.text((PAD - 4, 122), words, font=font, fill=INK, anchor="lm")
    x = PAD - 2
    for text, colour in ((str(us), US), ("-", INK2), (str(them), THEM)):
        d.text((x, 216), text, font=_font(84, True), fill=colour, anchor="lm")
        x += d.textlength(text, font=_font(84, True)) + 22
    if below:
        words, font = _fit(d, below, 32, 640, True, SMALL)
        d.text((PAD, 294), words, font=font, fill=INK, anchor="lm")


def table_head(d, y: float, says: str = "is best of the squad") -> None:
    """What the columns of the rows below are, and what gold ``says`` in them, if
    there is any."""
    x = PAD
    for text, bold, colour in (("Gold", True, GOLD), (says, False, INK2)) if says else ():
        d.text((x, y), text, font=_font(SMALL - 2, bold), fill=colour, anchor="lm")
        x += d.textlength(text + " ", font=_font(SMALL - 2, bold))
    for name, at in COLUMNS:
        d.text((at, y), name, font=_font(SMALL - 2, True), fill=INK2, anchor="mm")


def _numbers(d, y: float, line, best, size: int = 32, ink=INK) -> None:
    """A row's numbers, the squad's best in bold gold."""
    def look(key, size=size):
        value = getattr(line, key)
        top = value is not None and value == best.get(key)
        return "-" if value is None else str(value), _font(size, top), GOLD if top else ink

    def first_column(size):
        slash = "/", _font(size), INK2
        pieces = [look("kills", size), slash, look("deaths", size), slash, look("assists", size)]
        return pieces, sum(d.textlength(t, font=f) for t, f, _ in pieces) + 6 * (len(pieces) - 1)
    # A whole session can have three digits everywhere, and they stay clear of the ACS.
    pieces, wide = next((p, w) for p, w in map(first_column, range(size, 0, -2))
                        if w <= 2 * (COLUMNS[0][1] - NAME_END - 12))
    x = COLUMNS[0][1] - wide / 2
    for text, f, colour in pieces:
        d.text((x, y), text, font=f, fill=colour, anchor="lm")
        x += d.textlength(text, font=f) + 6
    for (_, at), key in zip(COLUMNS[1:], ("acs", "hs", "kast")):
        text, f, colour = look(key)
        if key != "acs" and text != "-":
            text += "%"
        d.text((at, y), text, font=f, fill=colour, anchor="mm")


def best_of(lines) -> Dict[str, int]:
    """The best number in each column, when not everyone has the same."""
    best = {}
    for key, pick in (("kills", max), ("deaths", min), ("assists", max), ("acs", max),
                      ("hs", max), ("kast", max)):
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
        return image.resize((size, size), Image.LANCZOS)
    colour = {"good": TONES["good"], "bad": WORK}.get(tone, US if played < 1 else INK2)
    box, width = (big * .06, big * .06, big * .94, big * .94), round(big * .17)
    if reached:
        d.ellipse(box, fill=colour)
        tick = glyph("bomb defused", round(big * .56))
        image.alpha_composite(tick, ((big - tick.width) // 2, (big - tick.height) // 2))
    else:
        d.ellipse(box, outline=(84, 84, 82), width=width)
        d.arc(box, -90, -90 + 360 * played, fill=colour, width=width)
    return image.resize((size, size), Image.LANCZOS)


def _note(image, d, left: int, y: int, note) -> None:
    """One line from the coach (``coach_recap.Note``)."""
    mark = note_mark(note.mark, note.tone, note.played, bool(note.cheer))
    image.paste(mark, (left - 4, y - mark.height // 2), mark)
    left, right = left + 34, WIDTH - PAD - 20
    if note.aside:
        ended = note.played >= 1
        font = _font(SMALL, ended)
        d.text((right, y), note.aside, font=font, anchor="rm",
               fill={"good": TONES["good"], "bad": WORK}.get(note.tone, INK2) if ended else INK2)
        right -= d.textlength(note.aside, font=font) + 20
    text, font = _fit(d, note.text, 28, right - left, False, SMALL)
    d.text((left, y), text, font=font, fill=INK, anchor="lm")


def _award(d, award: Award, left: float, y: float) -> None:
    title = _font(SMALL, True)
    wide = d.textlength(award.title, font=title) + 28
    d.rounded_rectangle((left, y - 20, left + wide, y + 20), 8, fill=_tint(US, .5))
    d.text((left + 14, y), award.title, font=title, fill=INK, anchor="lm")
    text, font = _fit(d, award.text, 28, WIDTH - PAD - 20 - left - wide - 16, False, SMALL)
    d.text((left + wide + 16, y), text, font=font, fill=INK, anchor="lm")


def row(image, d, y: int, name: str, agent: str, line, best, under: Callable[[float, float], None],
        notes: Sequence, art: Art, usual=None, aside: str = "") -> int:
    """A player: their numbers, what ``under`` draws from a point on below their
    name, their ``usual`` numbers next to that and the coach's lines. ``aside``
    goes behind the name. Returns where the next one goes."""
    tall = ROW + NOTE * len(notes)
    d.rounded_rectangle((PAD, y, WIDTH - PAD, y + tall), 10, fill=CHIP)
    d.rounded_rectangle((PAD, y, PAD + 8, y + tall), 4, fill=US)
    portrait = face(art, agent, FACE)
    image.paste(portrait, (PAD + 22, y + (ROW - FACE) // 2), portrait)
    left = PAD + 22 + FACE + 22
    first, second = y + 32, y + 75
    small = _font(SMALL - 2)
    room = NAME_END - left - (d.textlength(aside, font=small) + 12 if aside else 0)
    text, font = _fit(d, name, 34, room, True, SMALL)
    d.text((left, first), text, font=font, fill=INK, anchor="lm")
    d.text((left + d.textlength(text, font=font) + 12, first + 2), aside, font=small, fill=INK2,
           anchor="lm")
    _numbers(d, first, line, best)
    if usual:
        _numbers(d, second, usual, {}, SMALL, INK2)
    under(left, second)
    for k, note in enumerate(notes):
        _note(image, d, left, y + ROW + 12 + k * NOTE, note)
    return y + tall + GAP


def render_card(facts: Facts, played: Flow, squad: List[int], names: Dict[int, str],
                given: Dict[int, Award], notes: Dict[int, Sequence], art: Art) -> List[Panel]:
    """The panels of a match. Their first block is how it went, and then there is
    one for each of ``squad``: the players to show, best first, by index in the
    replay. ``notes`` are the coach's lines (``coach_recap.Note``), for whoever
    has some."""
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (WIDTH, 5000), BG)     # cut to what was used
    d = ImageDraw.Draw(image)
    head(image, d, art.splash, art.portrait, str(facts.replay["map"] or "Unknown map"),
         OUTCOME[played.won], played.us, played.them, played.story)
    rounds_strip(image, d, facts.replay, played, HEAD + 6, Columns(played))
    y = HEAD + 6 + STRIP
    blocks = [(0, y)]

    lines = {i: facts.lines[i] for i in squad}
    best = best_of(lines.values())
    top = y + EDGE
    table_head(d, top + 14)
    y = top + 36
    for i in squad:
        def under(left: float, at: float, award: Optional[Award] = given.get(i)) -> None:
            if award:
                _award(d, award, left, at)
        y = row(image, d, y, names[i], facts.agent[i], lines[i], best, under, notes.get(i, ()), art)
        blocks.append((top, y - GAP))
        top = y
    return panels(image, blocks)
