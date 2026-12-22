"""The four pictures of the match page behind a recap's button.

* Scores: both teams' scoreboard.
* Duels: how often everyone in the squad killed and died to each opponent.
* Rounds: who won each round, with whose money and after whose first kill, and
  what the team made of its chances.
* Teamwork: trades, opening duels, and who backed up whom.

They share the match card's look and are read at the same size, about 390
pixels wide, so the same rules apply (``match_card``). A number that isn't
known is a dash. Blocking: run it on a worker thread.
"""

from io import BytesIO
from typing import Dict, List, NamedTuple, Optional

from match_card import (GOLD, PAD, SMALL, STRIP, WIDTH, Art, Columns, face, rounds_strip)
from match_facts import (Facts, Flow, backing, chances, duels, favourite, nemesis, support)
from replay_chart import (BG, CHIP, EDGE, INK, INK2, THEM, US, _fit, _font, _tint)
from round_replay import KEY_WEIGHT, SWING_LEAD, Story, key_rounds

VIEWS = {"scores": "Scores", "duels": "Duels", "rounds": "Rounds", "team": "Teamwork"}
INNER = WIDTH - 2 * PAD
LEFT, RIGHT = PAD - 16, WIDTH - PAD + 16    # rows of cards reach a little past the text
CELL, CELL_GAP = 146, 8         # a grid of five players against five
GRID = RIGHT - 5 * CELL + CELL_GAP
MOMENTS = 6                     # rounds told in words under the chart


class Page(NamedTuple):
    """Everything a view may draw, all known before drawing starts."""
    facts: Facts
    played: Flow
    ours: List[int]             # by index in the replay, best first
    theirs: List[int]
    names: Dict[int, str]       # everyone, as the font can draw them
    stories: List[Story]
    art: Art


class _Sheet:
    """A picture that grows downwards."""

    def __init__(self) -> None:
        from PIL import Image, ImageDraw
        self.image = Image.new("RGB", (WIDTH, 2400), BG)
        self.d = ImageDraw.Draw(self.image)
        self.y = 24

    def text(self, x, y, text, size=28, bold=False, fill=INK, anchor="lm", room=None):
        font = _font(size, bold)
        if room:
            text, font = _fit(self.d, text, size, room, bold, SMALL - 2)
        self.d.text((x, y), text, font=font, fill=fill, anchor=anchor)
        return self.d.textlength(text, font=font)

    def title(self, words: str, note: str = "") -> None:
        wide = self.text(PAD, self.y + 18, words, 30, True)
        if note:
            self.text(PAD + wide + 18, self.y + 18, note, SMALL - 2, fill=INK2,
                      room=INNER - wide - 18)
        self.y += 50

    def note(self, words: str) -> None:
        self.text(PAD, self.y + 14, words, SMALL - 2, fill=INK2, room=INNER)
        self.y += 40

    def paste(self, picture, x, middle) -> None:
        self.image.paste(picture, (round(x), round(middle - picture.height / 2)), picture)

    def save(self) -> BytesIO:
        out = BytesIO()
        self.image.crop((0, 0, WIDTH, round(self.y) + 12)).save(out, "PNG")
        out.seek(0)
        return out


def _show(value, unit: str = "") -> str:
    return "-" if value is None else f"{value}{unit}"


def _partial(page: Page) -> str:
    """What to say when some rounds have no kill times, else nothing."""
    missing = sum(not r["timed"] for r in page.facts.replay["rounds"])
    return (f"{missing} round{'s have' if missing > 1 else ' has'} no kill times and "
            f"{'are' if missing > 1 else 'is'} left out." if missing else "")


# ---------------------------------------------------------------------------
# Scores
# ---------------------------------------------------------------------------

_SCORES = (("K / D / A", 470, None, ""), ("ACS", 614, "acs", ""), ("ADR", 706, "adr", ""),
           ("HS", 798, "hs", "%"), ("KAST", 893, "kast", "%"), ("FK/FD", 1000, None, ""))


def _scores(page: Page) -> BytesIO:
    sheet, facts = _Sheet(), page.facts
    everyone = page.ours + page.theirs
    best = {}
    for key in ("kills", "assists", "acs", "adr", "hs", "kast", "first_kills"):
        values = [getattr(facts.lines[i], key) for i in everyone]
        best[key] = max((v for v in values if v is not None), default=None)

    def cell(x, y, value, key, unit=""):
        top = value is not None and value == best.get(key) and value > 0
        sheet.text(x, y, _show(value, unit), 28, top, GOLD if top else INK, "mm")

    def joined(x, y, pieces):
        """Numbers with slashes between them, centred as one."""
        parts = []
        for k, (value, key) in enumerate(pieces):
            top = value is not None and value == best.get(key) and value > 0
            parts += [("/", _font(28), INK2)] * (k > 0)
            parts.append((_show(value), _font(28, top), GOLD if top else INK))
        at = x - (sum(sheet.d.textlength(t, font=f) for t, f, _ in parts) + 4 * (len(parts) - 1)) / 2
        for text, font, colour in parts:
            sheet.d.text((at, y), text, font=font, fill=colour, anchor="lm")
            at += sheet.d.textlength(text, font=font) + 4

    for players, name, colour, score in ((page.ours, "Us", US, page.played.us),
                                         (page.theirs, "Them", THEM, page.played.them)):
        y = sheet.y + 20
        wide = sheet.text(PAD, y, name, 32, True, colour)
        sheet.text(PAD + wide + 16, y, str(score), 32, True)
        for label, x, _, _ in _SCORES:
            sheet.text(x, y, label, SMALL - 2, True, INK2, "mm")
        sheet.y += 50
        for i in players:
            line, top = facts.lines[i], sheet.y
            sheet.d.rounded_rectangle((LEFT, top, RIGHT, top + 82), 8, fill=CHIP)
            sheet.d.rounded_rectangle((LEFT, top, LEFT + 7, top + 82), 3, fill=colour)
            y = top + 41
            sheet.paste(face(page.art, facts.agent[i], 62), PAD, y)
            rank = (facts.totals[i] or {}).get("rank")
            sheet.text(PAD + 76, y - (17 if rank else 0), page.names[i], 28, True, room=270)
            if rank:
                sheet.text(PAD + 76, y + 19, rank, SMALL - 2, fill=INK2, room=270)
            joined(470, y, ((line.kills, "kills"), (line.deaths, None), (line.assists, "assists")))
            for _, x, key, unit in _SCORES:
                if key:
                    cell(x, y, getattr(line, key), key, unit)
            joined(1000, y, ((line.first_kills, "first_kills"), (line.first_deaths, None)))
            sheet.y += 90
        sheet.y += 18
    sheet.note("Gold: best of the match. FK/FD: first kills and first deaths.")
    return sheet.save()


# ---------------------------------------------------------------------------
# Duels
# ---------------------------------------------------------------------------

def _grid_head(sheet: _Sheet, page: Page, players: List[int], names: bool) -> None:
    for k, j in enumerate(players[:5]):
        x = GRID + k * CELL + (CELL - CELL_GAP) / 2
        sheet.paste(face(page.art, page.facts.agent[j], 60), x - 30, sheet.y + 30)
        if names:
            sheet.text(x, sheet.y + 82, page.names[j], SMALL - 2, fill=INK2, anchor="mm",
                       room=CELL - 10)
    sheet.y += 106 if names else 72


def _grid_row(sheet: _Sheet, page: Page, i: int, tall: int, cells) -> None:
    """A player and what they did with each of five others, as (text, bold, colour)."""
    y = sheet.y + tall / 2
    sheet.paste(face(page.art, page.facts.agent[i], 54), LEFT, y)
    sheet.text(LEFT + 66, y, page.names[i], SMALL, True, room=GRID - LEFT - 78)
    for k, (text, bold, colour) in enumerate(cells):
        x = GRID + k * CELL
        sheet.d.rounded_rectangle((x, sheet.y, x + CELL - CELL_GAP, sheet.y + tall), 8, fill=colour)
        sheet.text(x + (CELL - CELL_GAP) / 2, y, text, 32, bold, anchor="mm")
    sheet.y += tall + CELL_GAP


def _duels(page: Page) -> BytesIO:
    sheet, facts, table = _Sheet(), page.facts, duels(page.facts)
    sheet.title("Head to head", "our kills - our deaths")
    _grid_head(sheet, page, page.theirs, names=True)
    peak = max([abs(table[i, j] - table[j, i]) for i in page.ours for j in page.theirs] or [1]) or 1
    for i in page.ours[:5]:
        cells = []
        for j in page.theirs[:5]:
            won, lost = table[i, j], table[j, i]
            cells.append((f"{won} - {lost}", won != lost, CHIP if won == lost else _tint(
                US if won > lost else THEM, .3 + .6 * abs(won - lost) / peak)))
        _grid_row(sheet, page, i, 80, cells)
    sheet.y += 26

    start, gap = LEFT + 66, 12
    wide = (RIGHT - start - gap) / 2
    for x, words in ((start, "Favourite victim"), (start + wide + gap, "Nemesis")):
        sheet.text(x, sheet.y + 16, words, 28, True)
    sheet.y += 46
    for i in page.ours[:5]:
        y = sheet.y + 36
        sheet.paste(face(page.art, facts.agent[i], 54), LEFT, y)
        for x, found, colour in ((start, favourite(facts, i), US),
                                 (start + wide + gap, nemesis(facts, i), THEM)):
            sheet.d.rounded_rectangle((x, sheet.y, x + wide, sheet.y + 72), 8, fill=CHIP)
            if not found:
                sheet.text(x + 20, y, "nobody", 28, fill=INK2)
                continue
            who, times, _ = found
            sheet.paste(face(page.art, facts.agent[who], 50), x + 14, y)
            sheet.text(x + 78, y, page.names[who], 28, room=wide - 160)
            sheet.text(x + wide - 22, y, str(times), 32, True, colour, "rm")
        sheet.y += 80
    sheet.y += 6
    # Falls, own abilities and the like are deaths nobody gets a kill for.
    other = sum((facts.lines[i].deaths or 0) - sum(table[j, i] for j in page.theirs)
                for i in page.ours) if facts.complete else 0
    if _partial(page):
        sheet.note(_partial(page))
    elif other > 0:
        sheet.note(f"{other} death{'s' * (other > 1)} without an enemy's kill "
                   f"{'are' if other > 1 else 'is'} not counted here.")
    return sheet.save()


# ---------------------------------------------------------------------------
# Rounds
# ---------------------------------------------------------------------------

def _rounds(page: Page) -> BytesIO:
    sheet, facts, played = _Sheet(), page.facts, page.played
    replay, d = facts.replay, sheet.d
    columns = Columns(played)
    middles = [columns.middle(n) for n in range(1, facts.rounds + 1)]
    end = columns.starts[-1] + columns.tile
    us = facts.team[page.ours[0]]
    them = facts.team[page.theirs[0]] if page.theirs else None

    # The lead, round by round
    leads, lead = [], 0
    for won in played.results:
        lead += {True: 1, False: -1, None: 0}[won]
        leads.append(lead)
    sheet.title("Lead", "rounds ahead or behind")
    tall = 150
    high, low = max(max(leads), 1), min(min(leads), -1)
    scale = tall / (high - low)
    zero = sheet.y + 22 + high * scale
    for x, value in zip(columns.starts, leads):
        if value:
            box = sorted((zero, zero - value * scale))
            d.rounded_rectangle((x, box[0], x + columns.tile, box[1]), 4,
                                fill=US if value > 0 else _tint(THEM, .92))
    d.line((PAD, zero, end, zero), fill=EDGE, width=2)
    for peak, above in ((max(leads), True), (min(leads), False)):
        if peak > 0 if above else peak < 0:
            k = leads.index(peak)
            sheet.text(middles[k], zero - peak * scale + (-16 if above else 16),
                       f"{peak:+d}", SMALL, True, anchor="mm")
    sheet.y += tall + 60

    told = [s for s in key_rounds(page.stories, MOMENTS) if s.weight >= KEY_WEIGHT]
    rounds_strip(sheet.image, d, replay, played, sheet.y, columns, [s.number for s in told])
    sheet.y += STRIP + 14 + 30 * bool(told)

    # Whose first kill it was, under the round it belongs to
    openings = {k.round: facts.team[k.killer] == us for k in facts.kills if k.opening}
    sheet.title("First kill", "whose it was")
    for number, x in enumerate(middles, 1):
        if number in openings:
            mine = openings[number]
            y = sheet.y + (10 if mine else 34)
            d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=US if mine else THEM)
    d.line((PAD, sheet.y + 22, end, sheet.y + 22), fill=EDGE, width=1)
    sheet.y += 62

    # What each team brought, ours up and theirs down
    gear = [(facts.loadout(n, us), facts.loadout(n, them) if them else None)
            for n in range(1, facts.rounds + 1)]
    most = max([v for pair in gear for v in pair if v is not None] or [0])
    if most:
        sheet.title("Gear", f"ours up, theirs down, up to {most / 1000:.0f}k credits")
        tall, zero = 82, sheet.y + 82
        for x, (ours, theirs) in zip(columns.starts, gear):
            for value, colour, sign in ((ours, US, -1), (theirs, _tint(THEM, .92), 1)):
                if value:
                    box = sorted((zero + sign, zero + sign * (1 + value / most * tall)))
                    d.rounded_rectangle((x, box[0], x + columns.tile, box[1]), 3, fill=colour)
        sheet.y += 2 * tall + 30

    made = chances(facts, us)
    tiles = [(made["first"], "after our", "first kill"), (made["second"], "after their", "first kill"),
             (made["richer"], "with much", "better gear"),
             (made["ahead"], f"once {SWING_LEAD} or more", "players up")]
    sheet.title("Rounds we won")
    wide = (INNER - 3 * 14) / 4
    for k, (chance, *words) in enumerate(tiles):
        x = PAD + k * (wide + 14)
        d.rounded_rectangle((x, sheet.y, x + wide, sheet.y + 138), 10, fill=CHIP)
        known = facts.complete or chance.of
        sheet.text(x + wide / 2, sheet.y + 40, f"{chance.won} of {chance.of}" if known else "-",
                   38, True, anchor="mm")
        for n, text in enumerate(words):
            sheet.text(x + wide / 2, sheet.y + 82 + 30 * n, text, SMALL - 2, fill=INK2, anchor="mm",
                       room=wide - 16)
    sheet.y += 160

    if told:
        sheet.title("Rounds that mattered")
        for story in told:
            y = sheet.y + 26
            colour = {True: US, False: _tint(THEM, .92), None: EDGE}[story.won]
            d.rounded_rectangle((PAD, sheet.y, PAD + 58, sheet.y + 50), 6, fill=colour)
            sheet.text(PAD + 29, y, str(story.number), SMALL, True, anchor="mm")
            sheet.text(PAD + 80, y, story.headlines[0], 28, room=INNER - 80)
            sheet.y += 60
    if _partial(page):
        sheet.note(_partial(page))
    return sheet.save()


# ---------------------------------------------------------------------------
# Teamwork
# ---------------------------------------------------------------------------

def _versus(sheet: _Sheet, words: str, ours: Optional[float], theirs: Optional[float],
            say=lambda v: f"{v:.0f}") -> None:
    """One measure of both teams as two bars meeting in the middle."""
    d, y = sheet.d, sheet.y
    middle, room = WIDTH / 2, INNER / 2 - 110
    sheet.text(middle, y + 14, words, SMALL, fill=INK2, anchor="mm")
    top = max(ours or 0, theirs or 0) or 1
    for value, colour, sign in ((ours, US, -1), (theirs, _tint(THEM, .92), 1)):
        if value:
            box = sorted((middle + sign * 2, middle + sign * (2 + room * value / top)))
            d.rounded_rectangle((box[0], y + 36, box[1], y + 60), 5, fill=colour)
        at = middle + sign * (16 + (room * value / top if value else 0))
        sheet.text(at, y + 48, "-" if value is None else say(value), 30, True,
                   anchor="rm" if sign < 0 else "lm")
    sheet.y += 84


# What each player did for the others, and where it is centred
_SUPPORT = (("Openings", "won - lost", 580), ("Trades", "made", 760), ("Deaths", "traded", 940))


def _team(page: Page) -> BytesIO:
    sheet, facts = _Sheet(), page.facts
    helped = {i: support(facts, i) for i in page.ours + page.theirs}
    known = facts.complete or bool(facts.kills)

    def total(players, field) -> int:
        return sum(getattr(helped[i], field) for i in players)

    def traded(players) -> Optional[float]:
        chances_to = total(players, "deaths_traded") + total(players, "deaths_left")
        return 100 * total(players, "deaths_traded") / chances_to if known and chances_to else None

    def assists(players) -> Optional[int]:
        values = [facts.lines[i].assists for i in players]
        return None if None in values else sum(values)
    sheet.text(PAD, sheet.y + 18, "Us", 32, True, US)
    sheet.text(WIDTH - PAD, sheet.y + 18, "Them", 32, True, THEM, "rm")
    sheet.y += 36
    _versus(sheet, "Opening duels won", *(total(p, "openings_won") if known else None
                                          for p in (page.ours, page.theirs)))
    _versus(sheet, "Deaths a teammate traded", traded(page.ours), traded(page.theirs),
            lambda v: f"{v:.0f}%")
    _versus(sheet, "Assists", assists(page.ours), assists(page.theirs))
    sheet.y += 16

    for first, second, x in _SUPPORT:
        sheet.text(x, sheet.y + 12, first, SMALL - 2, True, INK2, "mm")
        sheet.text(x, sheet.y + 40, second, SMALL - 2, fill=INK2, anchor="mm")
    sheet.y += 62
    opened = max(helped[i].openings_won for i in page.ours)
    avenged = max(helped[i].trades for i in page.ours)
    for i in page.ours:
        s, y = helped[i], sheet.y + 34
        sheet.d.rounded_rectangle((LEFT, sheet.y, RIGHT, sheet.y + 68), 8, fill=CHIP)
        sheet.d.rounded_rectangle((LEFT, sheet.y, LEFT + 7, sheet.y + 68), 3, fill=US)
        sheet.paste(face(page.art, facts.agent[i], 52), PAD, y)
        sheet.text(PAD + 66, y, page.names[i], 28, True, room=350)
        for (_, _, x), text, best in zip(_SUPPORT, (
                f"{s.openings_won} - {s.openings_lost}", str(s.trades),
                f"{s.deaths_traded} of {s.deaths_traded + s.deaths_left}"),
                (0 < s.openings_won == opened, 0 < s.trades == avenged, False)):
            best = best and known
            sheet.text(x, y, text if known else "-", 30, best, GOLD if best else INK, "mm")
        sheet.y += 76
    sheet.y += 18

    pairs = {pair: sum(n) for pair, n in backing(facts).items()
             if pair[0] in page.ours and pair[1] in page.ours}
    if pairs:
        most = max(pairs.values())
        sheet.title("Who backed up whom", "assists and trades, row for column")
        _grid_head(sheet, page, page.ours, names=False)
        for i in page.ours[:5]:
            _grid_row(sheet, page, i, 64, [
                ("", False, BG) if i == j else
                ("0", False, CHIP) if (i, j) not in pairs else
                (str(pairs[i, j]), pairs[i, j] == most, _tint(US, .2 + .7 * pairs[i, j] / most))
                for j in page.ours[:5]])
    sheet.y += 6
    sheet.note(_partial(page) or "Traded: a teammate got the killer within 3 seconds.")
    return sheet.save()


_DRAW = {"scores": _scores, "duels": _duels, "rounds": _rounds, "team": _team}


def render_view(view: str, page: Page) -> BytesIO:
    return _DRAW[view](page)
