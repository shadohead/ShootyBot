"""The third picture of a recap: a tile for each player with what they did well, and one for
the whole squad.

A player's agent stands on the left of their tile, with the name over it, and the accolades
have the rest. All tiles are the same size, two in a row. When the squad's own would be alone
in the last one, it is as wide as the picture and half as tall.

``python highlights.py heads.png`` draws every agent, or those named behind it, the way a
tile shows them, next to a ruler, to check ``card_art.HEADS`` or to read off a line for
somebody new: the middle of the face from left to right, and the top of the hair.
"""

from typing import List, NamedTuple, Sequence, Tuple

from award_icons import award_icon
from award_rules import RULES, SQUAD_RULES
from canvas import Canvas, Look, Navy, real, small
from card_art import Art, head_of, without_edges
from match_awards import LINE, ROOM, TITLE, Award
from replay_chart import _fit, _font

HEADING, TOP = 32, 62           # the middle of the heading, and where the tiles start
GAP = 8                         # between two tiles
TILE, FLAT = 177, 96            # how tall they are, and the squad's when it is alone in a row
FACE = 148                      # of a tile's left for the portrait, and then the icons start
ICON, AIR = 66, 15              # an icon, and the space above, between and below the two
WORDS = ICON + 9                # from there to an accolade's words
TITLE_SIZE, LINE_SIZE = 31, 28  # when there is room; ``match_awards`` has the smallest ones
NAME, SIDE, ABOVE = (26, 22), 8, 20     # over the portrait, and how far from the tile's edges
NAME_ROOM, NAME_STEP = 138, 29  # for one line, and to the next one
ZOOM, HEAD_AT = 2.7, 77         # how many tiles a portrait is tall, and where the head's middle is
FADE = 70                       # how far the colour behind it goes on under the icons
GOLD, PINK = (250, 199, 72), (255, 160, 204)    # the squad's accolades, and those that tease
SLASH, QUIET = (255, 70, 85), (205, 208, 206)   # before the heading, and the line under a title
TEASING = {rule.key for rule in (*RULES, *SQUAD_RULES) if rule.tease}


class Tile(NamedTuple):
    name: str                   # a player's, or what the squad is called
    accolades: Sequence[Award]
    agent: str = ""             # nobody's on the squad's


# ---------------------------------------------------------------------------
# A player
# ---------------------------------------------------------------------------

def in_lines(d, name: str) -> Tuple[List[str], object]:
    """A name in the lines it takes over a portrait, and their font. It is broken at a space
    or else before a capital or a number, and only cut when that isn't enough."""
    def broken(places):
        return [[name[:k].rstrip(), name[k:].lstrip()] for k in places]
    inner = range(1, len(name))
    spaces = [k for k in inner if name[k] == " "]
    humps = [k for k in inner if name[k].isupper() and name[k - 1].isalnum()
             and not name[k - 1].isupper() or name[k].isdigit() and name[k - 1].isalpha()]
    most, least = NAME
    for ways in ([[name]], broken(spaces), broken(humps)):
        if ways:
            font = _font(least)
            lines = min(ways, key=lambda way: max(d.textlength(line, font=font) for line in way))
            fitted = [_fit(d, line, most, NAME_ROOM, False, least) for line in lines]
            if [line for line, _ in fitted] == lines:
                return lines, min((font for _, font in fitted), key=lambda font: font.size)
    line, font = _fit(d, name, least, NAME_ROOM, False, least)
    return [line], font


def _ramp(size: Tuple[int, int], stops: Sequence[Tuple[float, float]], down: bool = False):
    """A mask that goes from one (place, strength) to the next, from left to right or down."""
    from PIL import Image
    values = []
    for at in range(size[down]):
        (a, first), (b, last) = next(
            (pair for pair in zip(stops, stops[1:]) if at <= pair[1][0]), stops[-2:])
        values.append(round(255 * (first + (last - first) * min(1, (at - a) / (b - a)))))
    mask = Image.new("L", (1, len(values)) if down else (len(values), 1))
    mask.putdata(values)
    return mask.resize(size)


def bust(art: Art, agent: str, look: Look, lines: int):
    """The left of a player's tile: the agent from the chest up on their own colour, which
    fades into the tile, and dark behind the ``lines`` of a name. Without a portrait there
    is only the small face, or nothing."""
    from PIL import Image, ImageChops
    size = wide, high = real((FACE + FADE, TILE))
    own = art.colour(agent)
    picture = Image.new("RGB", size, look.card)
    picture.paste(look.tint(own, .9), (0, 0, *size), _ramp(size, ((0, 1), (wide, 0))))
    until = _ramp(size, ((0, 1), (real(FACE - 26), 1), (real(FACE + 20), 0), (wide, 0)))
    body, tall, (middle, crown) = art.portraits.get(agent), high * ZOOM, head_of(agent)
    if body:
        body = without_edges(body)
    else:
        body, tall, middle, crown = art.icons.get(agent), high * .95, .5, 0
    if body:
        above = round(high * .05 - crown * tall)
        scale = tall / body.height
        body = body.crop((0, 0, body.width, min(body.height, round((high - above) / scale))))
        body = body.resize((round(body.width * scale), round(body.height * scale)), Image.LANCZOS)
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        layer.paste(body, (round(real(HEAD_AT) - middle * body.width), above))
        picture.paste(layer, (0, 0), ImageChops.multiply(layer.getchannel("A"), until))
    first = TILE - ABOVE - NAME_STEP * (lines - 1) - 11     # the top of the name
    dark = _ramp(size, ((0, 0), (real(first - 34), 0), (real(first), .84), (high, .95)), True)
    picture.paste(look.tint(own, .12), (0, 0, *size), ImageChops.multiply(dark, until))
    return small(picture, (FACE + FADE, TILE))


def _player(canvas: Canvas, x: int, y: int, tile: Tile, art: Art) -> None:
    d, look = canvas.d, canvas.look
    lines, font = in_lines(d, tile.name)
    canvas.paste(bust(art, tile.agent, look, len(lines)), (x, y))
    for k, line in enumerate(reversed(lines)):
        d.text((x + SIDE, y + TILE - ABOVE - NAME_STEP * k), line, font=font, fill=look.ink,
               anchor="lm")


# ---------------------------------------------------------------------------
# The picture
# ---------------------------------------------------------------------------

def _squad(d, x: int, y: int, tall: int, name: str) -> None:
    """The left of the squad's tile: "Duo", or a large "5" over "stack"."""
    wide, slant = FACE - 6, tall * .15
    d.polygon([(x, y), (x + wide, y), (x + wide - slant, y + tall), (x, y + tall)],
              d.look.tint(GOLD, .27))
    middle = x + (wide - slant / 2) / 2
    number, _, word = name.partition(" ")
    if word:
        (large, up), (less, down) = ((112, .39), (34, .80)) if tall == TILE else ((52, .34), (28, .80))
        d.text((middle, y + tall * up), number, font=_font(large, True), fill=GOLD, anchor="mm")
        d.text((middle - 4, y + tall * down), word, font=_font(less, True), fill=GOLD, anchor="mm")
    else:
        words, font = _fit(d, name, 44, wide - slant / 2 - 16, True)
        d.text((middle, y + tall / 2), words, font=font, fill=GOLD, anchor="mm")


def _accolade(canvas: Canvas, art: Art, x: int, y: int, award: Award, colour) -> None:
    icon = small(art.awards.get(award.key) or award_icon(award.key), ICON)
    canvas.paste(icon, (x, y), icon)
    for words, size, (least, bold), down, fill in (
            (award.title, TITLE_SIZE, TITLE, 17, PINK if award.key in TEASING else colour),
            (award.text, LINE_SIZE, LINE, 50, QUIET)):
        words, font = _fit(canvas.d, words, size, ROOM, bold, least)
        canvas.d.text((x + WORDS, y + down), words, font=font, fill=fill, anchor="lm")


def heading(canvas: Canvas, words: str) -> None:
    """A few words behind a slash, and a thin line that ends in a bend."""
    d, look, y = canvas.d, canvas.look, HEADING
    left, right = look.margin, canvas.wide - look.margin
    d.polygon([(left + 8, y - 14), (left + 18, y - 14), (left + 10, y + 14), (left, y + 14)], SLASH)
    x = left + 30 + look.heading(d, (left + 30, y), words, 32) + 20
    bend = right - 14
    d.polygon([(x, y - 1), (bend + .4, y - 1), (right, y + 11), (right, y + 13.6), (bend - .4, y + 1),
               (x, y + 1)], look.rule)


def draw(canvas: Canvas, tiles: Sequence[Tile], art: Art) -> int:
    """The tiles in their order, the squad's last. Returns where they end."""
    d, look, y = canvas.d, canvas.look, TOP
    heading(canvas, "Highlights")
    whole = canvas.wide - 2 * look.margin
    half = (whole - GAP) // 2
    for k, tile in enumerate(tiles):
        alone = not tile.agent and k % 2 == 0
        wide, tall = (whole, FLAT) if alone else (half, TILE)
        x = look.margin + k % 2 * (half + GAP)
        if not tile.agent:
            look.box(d, (x - 2, y - 2, x + wide + 2, y + tall + 2), GOLD, "tile", 1)
        look.box(d, (x, y, x + wide, y + tall), look.card, "tile")
        if tile.agent:
            _player(canvas, x, y, tile, art)
        else:
            _squad(d, x, y, tall, tile.name)
        for n, award in enumerate(tile.accolades):
            across, down = ((wide - FACE) // 2, 0) if alone else (0, ICON + AIR)
            _accolade(canvas, art, x + FACE + n * across, y + AIR + n * down, award,
                      look.ink if tile.agent else GOLD)
        if k % 2 or k == len(tiles) - 1:
            y += tall + GAP
    return y - GAP


# ---------------------------------------------------------------------------
# A sheet to read off where the heads are
# ---------------------------------------------------------------------------

def sheet(art: Art, agents: Sequence[str], look: Look = Navy(), across: int = 5):
    """Every agent as on a tile, with two lines for a name, and next to that the upper half
    of their portrait: a line every tenth from left to right, and every twentieth down."""
    from PIL import Image, ImageDraw
    wide, tall = 620, 330
    page = Image.new("RGB", (across * wide, -(-len(agents) // across) * tall), look.ground)
    d = ImageDraw.Draw(page)
    for k, agent in enumerate(agents):
        x, y = k % across * wide + 10, k // across * tall + 40
        d.text((x, y - 34), "{} {:.3f}, {:.3f}".format(agent, *head_of(agent)), font=_font(22),
               fill=look.ink)
        page.paste(bust(art, agent, look, 2).large.crop((0, 0, *real((FACE, TILE)))), (x, y))
        body = art.portraits.get(agent)
        if body is None:
            continue
        body = without_edges(body)
        body = body.crop((0, 0, body.width, body.height // 2))
        body.thumbnail((360, 280))
        x += real(FACE) + 14
        page.paste(look.card, (x, y, x + body.width, y + body.height))
        page.paste(body, (x, y), body)
        for part in range(1, 10):
            for start, end, place in (((x + body.width * part / 10, y), (0, body.height), part),
                                      ((x, y + body.height * part / 10), (body.width, 0), part / 2)):
                d.line((*start, start[0] + end[0], start[1] + end[1]), fill=GOLD if part == 5 else QUIET)
                d.text(start, f"{place / 10:g}"[1:], font=_font(11), fill=PINK)
    return page


if __name__ == "__main__":
    import sys

    from card_art import HEADS
    from replay_assets import assets
    names = sys.argv[2:] or sorted(HEADS)
    sheet(Art(heroes=names).fetch(assets), names).save(sys.argv[1])
