"""The picture of a face-off, in the look of a match recap.

Two players stand on either side and look at each other, with every stat between them and an
arrow to whoever won it, or with one stat as large as it gets. Three to five stand on a
podium. Whoever won has the crown and the gold, and in a duel the other one has lost their
colour. The joke is always at the bottom.

Everything is handed in and worked out already (``faceoff``). Blocking: draw through
``chart_runtime``.
"""

from functools import lru_cache
from typing import List, NamedTuple, Optional, Sequence, Tuple

from canvas import Canvas, real, small
from card_art import Art, head_of, without_edges
from faceoff import STATS, Bout, places, winner, wins
from highlights import SLASH, _ramp
from match_card import SMALL, TALLEST, WIDTH, _saved, scenery
from palette import GOLD
from replay_chart import _fit, _font

MIDDLE = WIDTH / 2
# Everyone else looks to the left in their portrait, or straight ahead.
LOOKS_RIGHT = {"clove", "jett", "killjoy", "phoenix", "viper", "yoru"}
WORDS = 594                     # the middle of the verdict
BAND = 562                      # where the dark behind it starts
LEAN = 40                       # how far the line between two players is from the middle at its ends
HAIR = 78                       # the top of the head of somebody in a duel
STEP = 48                       # from one stat to the next
TOPS = (232, 270, 302, 328, 348)        # of the podium, by place
STEPS = BAND - 10               # where its steps end
GAP = 10                        # between two of them
SEEN, FIGURE = 170, 560         # of an agent on it, and how tall one is from head to toe


class Player(NamedTuple):
    name: str
    agent: str
    games: str                  # how many, when everybody has their own


class Card(NamedTuple):
    players: Tuple[Player, ...]
    bouts: Tuple[Bout, ...]
    whole: bool                 # about everything, and not just one stat
    verdict: str

    @property
    def values(self) -> Sequence[Optional[float]]:
        """What decides it: the stat, or how many of them each one won."""
        return wins(self.bouts, len(self.players)) if self.whole else self.bouts[0].values


# ---------------------------------------------------------------------------
# Pieces
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8)
def _crown(size: int):
    from PIL import Image, ImageDraw
    big = 4 * size
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(image).polygon([(x * big, y * big) for x, y in (
        (.06, .24), (.30, .50), (.50, .12), (.70, .50), (.94, .24), (.84, .86), (.16, .86))],
        fill=(*GOLD, 255))
    return small(image, size)


def _crowned(canvas: Canvas, middle: float, hair: float, size: int) -> None:
    """The crown sits on the head of whoever won."""
    crown = _crown(size)
    canvas.paste(crown, (round(middle - size / 2), round(hair + size * .14 - size * .86)), crown)


def _shade(size: Tuple[int, int], *stops: Tuple[float, float], down: bool = False):
    """A mask that goes from one (part of the way, strength) to the next."""
    return _ramp(size, [(part * size[down], strength) for part, strength in stops], down)


def _figure(art: Art, agent: str, size: Tuple[int, int], middle: float, crown: float, tall: float,
            right: bool):
    """An agent from the head down, on a clear layer of ``size``: ``tall`` from head to toe,
    the ``middle`` and the ``crown`` of the head where they are wanted, and looking to the
    ``right`` or to the left. The small face when there is no portrait, or None."""
    from PIL import Image, ImageOps
    (wide, high), tall = real(size), real(tall)
    body, (across, top) = art.portraits.get(agent), head_of(agent)
    if body is None:
        body, across, top, tall = art.icons.get(agent), .5, 0, tall * .3
        if body is None:
            return None
    body = without_edges(body)
    if right != (agent.strip().lower() in LOOKS_RIGHT):
        body, across = ImageOps.mirror(body), 1 - across
    scale = tall / body.height
    body = body.crop((0, 0, body.width, min(body.height, round(1.2 * high / scale))))
    body = body.resize((round(body.width * scale), round(body.height * scale)), Image.LANCZOS)
    layer = Image.new("RGBA", (wide, high), (0, 0, 0, 0))
    layer.paste(body, (round(real(middle) - across * body.width),
                       round(real(crown) - top * tall)))
    return layer


def _named(d, x: float, y: float, name: str, width: float, size: int, won: bool,
           games: str = "") -> None:
    """A name around ``y``, in two lines if it has a space and needs them, and how many
    ``games`` it is about."""
    look, lines, bold = d.look, [name], _font(SMALL, True)
    if d.textlength(name, font=bold) > width:
        # About as long as each other, but if anything is cut off, only at the end.
        lines = min(([name[:k], name[k + 1:]] for k, c in enumerate(name) if c == " "
                     and d.textlength(name[:k], font=bold) <= width),
                    key=lambda pair: max(map(len, pair)), default=lines)
    for k, line in enumerate(lines):
        line, font = _fit(d, line, size if len(lines) == 1 else SMALL, width, True, SMALL)
        d.text((x, y + 28 * (k - (len(lines) - 1) / 2)), line, font=font,
               fill=GOLD if won else look.ink, anchor="mm")
    if games:
        d.text((x, y + 22 + 14 * len(lines)), games, font=_font(SMALL), fill=look.ink, anchor="mm")


def _large(d, x: float, y: float, words: str, width: float, size: int, colour) -> None:
    words, font = _fit(d, words, size, width, True, 40)
    d.text((x, y), words, font=font, fill=colour, anchor="mm")


def _last_word(canvas: Canvas, words: str) -> None:
    d, look = canvas.d, canvas.look
    d.polygon([(0, BAND), (WIDTH, BAND), (WIDTH, TALLEST), (0, TALLEST)], look.ground)
    words, font = _fit(d, words, 38, WIDTH - 2 * look.margin - 60, True, SMALL)
    half = d.textlength(words, font=font) / 2
    for x in (MIDDLE - half - 30, MIDDLE + half + 12):          # the slash from the headings
        d.polygon([(x + 8, WORDS - 15), (x + 18, WORDS - 15), (x + 10, WORDS + 15), (x, WORDS + 15)],
                  SLASH)
    d.text((MIDDLE, WORDS), words, font=font, fill=look.ink, anchor="mm")


# ---------------------------------------------------------------------------
# Two players
# ---------------------------------------------------------------------------

def _half(canvas: Canvas, art: Art, player: Player, left: bool, lost: bool, middle: float,
          dark: Sequence[Tuple[float, float]]) -> None:
    """A half of the picture: the agent on their own colour, which fades to the inside.
    ``middle`` is how far their head is from the edge, and ``dark`` where words are."""
    from PIL import Image, ImageDraw, ImageOps
    look, wide = canvas.look, WIDTH // 2 + LEAN
    size = real((wide, TALLEST))
    half = Image.new("RGB", size, look.ground)
    edge = ((0, .95), (.9, .1)) if left else ((0, .1), (.1, .1), (1, .95))
    half.paste(look.tint(art.colour(player.agent), .85), (0, 0, *size), _shade(size, *edge))
    figure = _figure(art, player.agent, (wide, TALLEST), middle if left else wide - middle, HAIR,
                     840, right=left)
    if figure:
        half.paste(figure, (0, 0), figure)
    if lost:
        half = ImageOps.colorize(ImageOps.grayscale(half), look.ground, (150, 164, 176))
    half.paste(look.ground, (0, 0, *size), _shade(size, *dark, down=True))
    # The line between the two leans like the slash that goes there.
    shape = Image.new("L", size, 0)
    ImageDraw.Draw(shape).polygon(real(
        [(0, 0), (wide, 0), (wide - 2 * LEAN, TALLEST), (0, TALLEST)] if left else
        [(2 * LEAN, 0), (wide, 0), (wide, TALLEST), (0, TALLEST)]), fill=255)
    canvas.image.paste(half, (0 if left else real(WIDTH - wide), 0), shape)


def _slash(d, top: int) -> None:
    """Between the two of them."""
    def at(y):
        return MIDDLE + LEAN - 2 * LEAN * y / TALLEST
    d.polygon([(at(top) - 4, top), (at(top) + 4, top), (at(BAND) + 4, BAND), (at(BAND) - 4, BAND)], SLASH)


def _stat(d, y: int, bout: Bout, left: float, right: float) -> None:
    """A row between them, with an arrow to whoever won it."""
    look, first, tall = d.look, winner(bout.values), 40
    d.polygon([(left, y), (right, y), (right, y + tall), (left, y + tall)], look.card)
    middle = y + tall / 2
    if first is not None:
        edge, inner = (left, left + 118) if first == 0 else (right, right - 118)
        tip = edge - 14 if first == 0 else edge + 14
        d.polygon([(tip, middle), (edge, y), (inner, y), (inner, y + tall), (edge, y + tall)], GOLD)
    d.text((MIDDLE, middle), bout.stat.label, font=_font(SMALL), fill=look.ink, anchor="mm")
    for k, x in enumerate((left + 56, right - 56)):
        words, font = _fit(d, bout.sides[k].text, 29, 104, True, 22)
        d.text((x, middle), words, font=font, fill=look.ground if first == k else look.faint,
               anchor="mm")


def _everything(canvas: Canvas, card: Card, first: Optional[int]) -> None:
    """The score, and a row for each stat."""
    d, look = canvas.d, canvas.look
    d.text((MIDDLE, 62), "-", font=_font(80, True), fill=look.faint, anchor="mm")
    for k, (x, anchor) in enumerate(((MIDDLE - 40, "rm"), (MIDDLE + 40, "lm"))):
        d.text((x, 62), str(card.values[k]), font=_font(100, True),
               fill=GOLD if first == k else look.ink, anchor=anchor)
    y = 122 + (len(STATS) - len(card.bouts)) * STEP // 2
    for bout in card.bouts:
        _stat(d, y, bout, MIDDLE - 230, MIDDLE + 230)
        y += STEP


def _one_stat(canvas: Canvas, bout: Bout, first: Optional[int], at: Sequence[float]) -> None:
    d, look = canvas.d, canvas.look
    look.heading(d, (MIDDLE, 44), bout.stat.label, 44, anchor="mm")
    _slash(d, 84)
    for k, (side, x) in enumerate(zip(bout.sides, at)):
        _large(d, x, 432, side.text, 440, 128, GOLD if first == k else look.ink)
        words, font = _fit(d, side.behind.replace("|", ""), 32, 460, False, SMALL)
        d.text((x, 522), words, font=font, fill=look.ink, anchor="mm")


def _duel(canvas: Canvas, card: Card, art: Art) -> None:
    first = winner(card.values)
    side, under, width, size, dark = (
        (140, 500, 250, 34, ((0, 0), (.62, 0), (.84, .9), (1, 1))) if card.whole else
        (262, 336, 420, 42, ((0, 0), (.36, 0), (.56, .6), (.8, .92), (1, 1))))
    at = side, WIDTH - side
    for k, player in enumerate(card.players):
        _half(canvas, art, player, k == 0, first not in (None, k), side, dark)
    if first is not None:
        _crowned(canvas, at[first], HAIR, 88)
    if card.whole:
        _everything(canvas, card, first)
    else:
        _one_stat(canvas, card.bouts[0], first, at)
    for k, (player, x) in enumerate(zip(card.players, at)):
        _named(canvas.d, x, under, player.name, width, size, first == k,
               player.games if card.whole else "")


# ---------------------------------------------------------------------------
# Three to five
# ---------------------------------------------------------------------------

def _in_order(found: Sequence[int]) -> List[int]:
    """Who stands where, from left to right: the best in the middle, the next one on their
    left, and so on."""
    order: List[int] = []
    for k in sorted(range(len(found)), key=found.__getitem__):
        order.insert(0 if len(order) % 2 else len(order), k)
    return order


def _wrapped(d, words: Sequence[str], width: float, size: int) -> List[str]:
    """A list in as few lines as it fits in."""
    lines: List[str] = []
    for k, word in enumerate(words):
        word += "," * (k < len(words) - 1)
        if lines and d.textlength(f"{lines[-1]} {word}", font=_font(size)) <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def _won(stats: Sequence[str], every: Sequence[str]) -> List[str]:
    """What to list under how many stats somebody won, as short as it can be said."""
    missing = [stat for stat in every if stat not in stats]
    if stats and not missing:
        return ["Everything"]
    if len(missing) < 3 and len(stats) > 4:
        return [f"All but {missing[0]}", *missing[1:]]
    return list(stats)


def _podium(canvas: Canvas, card: Card, art: Art) -> None:
    from PIL import ImageChops
    d, look, count = canvas.d, canvas.look, len(card.players)
    found, first = places(card.values), winner(card.values)
    won, every = [winner(b.values) for b in card.bouts], [b.stat.label for b in card.bouts]
    wide = (WIDTH - 2 * look.margin - GAP * (count - 1)) // count
    scenery(canvas, art.splash, BAND)
    if not card.whole:
        look.heading(d, (look.margin, 44), every[0], 44)
    for column, k in enumerate(_in_order(found)):
        player, place = card.players[k], found[k]
        x, top, colour = look.margin + column * (wide + GAP), TOPS[place - 1], art.colour(player.agent)
        middle, bold = x + wide / 2, GOLD if place == 1 else look.ink
        figure = _figure(art, player.agent, (wide, top), wide / 2, top - SEEN, FIGURE,
                         right=column < count // 2)
        if figure:
            sides = _shade(figure.size, (0, 0), (.12, 1), (.88, 1), (1, 0))
            canvas.paste(small(figure, (wide, top)), (x, 0),
                         small(ImageChops.multiply(figure.getchannel("A"), sides), (wide, top)))
        if k == first:
            _crowned(canvas, middle, top - SEEN, 72)
        look.box(d, (x, top, x + wide, STEPS), GOLD if place == 1 else look.tint(colour, .75), "tile")
        look.box(d, (x + 4, top + 4, x + wide - 4, STEPS - 4), look.tint(colour, .4), "tile", -2)
        _named(d, middle, top + 34, player.name, wide - 20, 32, place == 1)
        if card.whole:
            value, under = str(card.values[k]), _wrapped(d, _won(
                [stat for stat, who in zip(every, won) if who == k], every), wide - 16, SMALL)
            if player.games:
                d.text((middle, STEPS - 26), player.games, font=_font(SMALL), fill=look.faint,
                       anchor="mm")
        else:
            side = card.bouts[0].sides[k]
            value, under = side.text, [side.behind.replace("|", "")]
            if d.textlength(under[0], font=_font(SMALL)) > wide - 20:
                under = [part.strip() for part in side.behind.split("|")]
        _large(d, middle, top + 94, value, wide - 24, 64, bold)
        for line, words in enumerate(under):
            words, font = _fit(d, words, SMALL, wide - 12, False, 22)
            d.text((middle, top + 142 + 29 * line), words, font=font, fill=look.ink, anchor="mm")


def render(card: Card, art: Art) -> bytes:
    canvas = Canvas(WIDTH, TALLEST)
    (_duel if len(card.players) == 2 else _podium)(canvas, card, art)
    _last_word(canvas, card.verdict)
    return _saved(canvas.image)
