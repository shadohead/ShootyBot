"""The pictures of a session: its matches and what everyone did over them
together, and a server's sessions one below the other.

They have the match card's look, rows included, and are read on phones as well,
where a card is about 390 pixels wide. Everything drawn is handed in and worked
out already (``sessions``). Blocking: draw through ``chart_runtime``.
"""

from datetime import datetime
from io import BytesIO
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from canvas import small
from match_card import (BAR, EDGE, FACE, GOLD, HEAD, INDENT, INNER, PAD, ROW, SMALL, THEM, US, WIDTH,
                        Panel, Spacing, Table, best_of, cells, face, glyph, head, names_from,
                        panels, row)
from player_card import Gallery, Sheet, rank_badge
from replay_chart import BG, CHIP, INK2, _mark, _tint
from sessions import Climb, Game, Member, Night, story, tally

TINY = SMALL - 2
GAP = 10
TILE = 128                      # a match, painting and all; two rows still fit a panel
TILES = 20                      # the most to show
SQUARE = 46                     # a match in the list of sessions
LINE = 104                      # a session in it
ROWS = Spacing(ROW, FACE)
NAME = 350                      # the least room for a name, and for the rank below it


def day(at: datetime) -> str:
    return f"{at:%a, %b} {at.day}"


def outcome(games: Sequence[Game], start: datetime) -> str:
    won, lost, _ = tally(games)
    kind = "WINNING" if won > lost else "TOUGH" if lost > won else "EVEN"
    return f"{kind} {'DAY' if 5 <= start.hour < 17 else 'NIGHT'}"


def _badge(sheet: Sheet, won: Optional[bool], x: float, y: float, size: int) -> None:
    """A result by colour and by shape."""
    colour = CHIP if won is None else US if won else _tint(THEM, .92)
    sheet.box(x, y, x + size, y + size, colour, 6)
    mark = glyph({True: "bomb defused", False: "eliminated"}.get(won, ""), round(size * .6))
    sheet.paste(mark, x + (size - mark.width) / 2, y + (size - mark.height) / 2)


def per_row(matches: int) -> int:
    """Up to four next to each other, without a lonely one below if it can be."""
    if matches <= 4:
        return matches
    return 3 if matches <= 6 or matches % 4 == 1 and matches % 3 != 1 else 4


def _tile(sheet: Sheet, number: int, game: Game, x: int, y: int, wide: int, splash) -> None:
    from PIL import Image, ImageDraw, ImageOps
    tone = CHIP if game.won is None else US if game.won else THEM
    size = 3 * wide, 3 * TILE
    tile = Image.new("RGB", size, CHIP)
    if splash is not None:
        tile = ImageOps.fit(splash.convert("RGB"), size, Image.BILINEAR)
        tile = Image.blend(tile, Image.new("RGB", size, _tint(tone, .3)), .72)
    ImageDraw.Draw(tile).rectangle((0, 0, 24, size[1]), fill=tone)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), 30, fill=255)
    tile.putalpha(mask)
    sheet.paste(small(tile, (wide, TILE)), x, y)
    words = ("-".join(map(str, game.score)) if game.score else
             {True: "Won", False: "Lost"}.get(game.won, "Draw"))
    sheet.text(x + 24, y + 46, words, 44, bold=True, width=wide - 90)
    _badge(sheet, game.won, x + wide - 54, y + 14, 40)
    left = x + 24
    left += sheet.text(left, y + 102, str(number), 28, INK2, True) + 10
    sheet.text(left, y + 102, game.map, 28, width=x + wide - 12 - left)


def _games(sheet: Sheet, games: Sequence[Game], art: Gallery) -> None:
    earlier, games = len(games) - TILES, games[-TILES:]
    if earlier > 0:
        sheet.text(PAD, sheet.y + 18, f"{earlier} earlier match{'es' * (earlier > 1)}, then", TINY, INK2)
        sheet.y += 42
    across = per_row(len(games))
    wide = (INNER - GAP * (across - 1)) // across
    for k, game in enumerate(games):
        _tile(sheet, max(earlier, 0) + k + 1, game, PAD + k % across * (wide + GAP),
              round(sheet.y) + k // across * (TILE + GAP), wide, art.maps.get(game.map))
    sheet.y += -(-len(games) // across) * (TILE + GAP)


def _climb(sheet: Sheet, climb: Optional[Climb], left: float, y: float) -> None:
    """The rank after the session, and what the session did to it."""
    if climb is None:
        return
    sheet.paste(rank_badge(climb.tier, 42), left - 5, y - 21)
    left += 44
    left += sheet.text(left, y, climb.tier, SMALL, bold=True) + 14
    if climb.rr is not None:
        tone = "good" if climb.rr > 0 else "bad" if climb.rr else None
        if tone:
            _mark(sheet.d, left + 6, y, tone)
            left += 20
        sheet.text(left, y, f"{abs(climb.rr)} RR", SMALL)


def squads_best(members: Sequence[Member], games: int) -> Dict[str, int]:
    """The best number in each column, among those who can be compared: a share
    of few rounds is luck, and fewer deaths may only mean fewer games."""
    regulars = [m for m in members if 2 * m.games >= games]
    best = best_of([m.line for m in regulars])
    if len({m.games for m in members}) > 1:
        best.pop("deaths", None)
    return best


def render_session(night: Night, names: Dict[str, str], notes: Dict[str, Sequence],
                   start: datetime, art: Gallery) -> List[Panel]:
    """The matches are the first block of the panels, and then there is one for
    each member. ``names`` and the coach's ``notes`` are by PUUID, and ``start``
    is in the players' time zone."""
    sheet, mvp = Sheet(1500 + 300 * len(night.members)), night.members[0]
    won, lost, _ = tally(night.games)
    head(sheet.image, sheet.d, art.splash, art.portraits.get(mvp.agent), day(start),
         outcome(night.games, start), won, lost, story(night.games))
    sheet.y = HEAD + 6
    _games(sheet, night.games, art)
    blocks = [(0, round(sheet.y) - GAP)]
    top = blocks[0][1] + EDGE
    sheet.y = top + 14
    squad = len(night.members) > 1
    grey = "grey is their usual" if any(m.usual for m in night.members) else ""
    best = squads_best(night.members, len(night.games))
    rows = [cells(m.line, best) for m in night.members]
    called = [(names[m.puuid], f"{m.games} game{'s' * (m.games != 1)}"
               if m.games < len(night.games) else "") for m in night.members]
    table = Table(sheet.d, names_from(FACE), rows, called, NAME, 32)
    table.head(sheet.y, squad * ("is best, " + grey if grey else "is best of the squad"))
    if not squad:
        sheet.text(PAD, sheet.y, grey.capitalize(), SMALL, INK2)
    sheet.y += 22
    for m, (name, aside), numbers in zip(night.members, called, rows):
        y = round(sheet.y)
        sheet.y = row(sheet.image, sheet.d, y, name, m.agent, table, numbers,
                      notes.get(m.puuid, ()), art, ROWS,
                      lambda left, at, m=m: _climb(sheet, m.climb, left, at),
                      cells(m.usual, {}) if m.usual else (), aside)
        if m is mvp and squad:
            _crown(sheet, y)
        blocks.append((top, sheet.y - ROWS.gap))
        top = sheet.y
    return panels(sheet.image, blocks)


def _crown(sheet: Sheet, y: int) -> None:
    """On the portrait of the best player."""
    middle = PAD + BAR + INDENT + FACE / 2
    sheet.box(middle - 34, y + ROW - 32, middle + 34, y + ROW - 4, GOLD, 8)
    sheet.text(middle, y + ROW - 18, "MVP", TINY, BG, True, "mm")


# ---------------------------------------------------------------------------
# A channel's sessions
# ---------------------------------------------------------------------------

class Entry(NamedTuple):
    day: str
    under: str                          # from when to when
    results: Tuple[Optional[bool], ...]
    agent: str                          # the best player's


def render_sessions(entries: Sequence[Entry], art: Gallery) -> BytesIO:
    sheet = Sheet()
    sheet.y = 24
    for entry in entries:
        y, middle = round(sheet.y), sheet.y + LINE / 2
        won, lost = entry.results.count(True), entry.results.count(False)
        sheet.box(PAD, y, WIDTH - PAD, y + LINE)
        sheet.box(PAD, y, PAD + 8, y + LINE, US if won > lost else THEM if lost > won else INK2, 4)
        sheet.paste(face(art, entry.agent, 76), PAD + 24, middle - 38)
        sheet.text(PAD + 120, middle - 18, entry.day, 34, bold=True, width=300)
        sheet.text(PAD + 120, middle + 22, entry.under, SMALL, INK2, width=300)
        x = 500
        for text, colour in ((str(won), US), ("-", INK2), (str(lost), THEM)):
            x += sheet.text(x, middle, text, 48, colour, True) + 10
        # The newest results that fit next to the score, and how many came before.
        end, step = WIDTH - PAD - 20, SQUARE + 6
        fit = int((end - x - 14 + 6) // step)
        shown = entry.results[-fit:] if len(entry.results) <= fit else entry.results[1 - fit:]
        x = end - len(shown) * step + 6
        if len(shown) < len(entry.results):
            sheet.text(x - 12, middle, f"+{len(entry.results) - len(shown)}", SMALL, INK2, anchor="rm")
        for result in shown:
            _badge(sheet, result, x, middle - SQUARE / 2, SQUARE)
            x += SQUARE + 6
        sheet.y += LINE + GAP
    sheet.y -= GAP
    return sheet.finish()
