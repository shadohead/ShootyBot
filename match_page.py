"""The four pictures of the match page behind a recap's button.

* Scores: both teams' scoreboard.
* Duels: how often everyone in the squad killed and died to each opponent.
* Rounds: the chance of winning the match as it went, who won each round, with
  whose money and after whose first kill, the play of the match, and the rounds
  that turned the most.
* Team: trades, opening duels, and who backed up whom.

They share the look of the match card (``match_card``) and are read at the same size,
about 390 pixels wide. A number that isn't known is a dash. Blocking: run it on a
worker thread.
"""

from io import BytesIO
from typing import Dict, List, NamedTuple, Optional, Tuple

from canvas import Canvas
from card_art import Art, face
from match_card import BAR, GAP, INNER, PAD, SMALL, WIDTH
from match_facts import (Facts, Flow, backing, chances, duels, favourite, nemesis, support, together)
from palette import CARD, EMPTY, FAINT, GOLD, GROUND, INK, RULE, THEM, US, lighter, tint
from replay_chart import _fit, _font
from round_replay import SWING_LEAD, Story
from round_strip import NUMBERS, TWO_ROWS, Columns, two_rows
from win_chance import (TURNED, Course, Play, courses, deeds, percent, play_of_the_match,
                        turns)

VIEWS = {"scores": "Scores", "duels": "Duels", "rounds": "Rounds", "team": "Team"}
RIGHT = WIDTH - PAD
INSIDE = PAD + BAR + 12         # where a row's face starts, behind its bar
CELL = 146                      # a grid of five players against five
GRID = RIGHT - 5 * CELL + GAP
MOMENTS = 5                     # rounds told in words besides the play of the match
SPARK = 620                     # where the small charts of a round begin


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
        self.image = Canvas(WIDTH, 2400)
        self.d = self.image.d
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
            self.text(PAD + wide + 18, self.y + 18, note, SMALL - 2, fill=FAINT,
                      room=INNER - wide - 18)
        self.y += 50

    def note(self, words: str) -> None:
        self.text(PAD, self.y + 14, words, SMALL - 2, fill=FAINT, room=INNER)
        self.y += 40

    def box(self, x0, y0, x1, y1, colour=CARD, kind: str = "row") -> None:
        self.image.look.box(self.d, (x0, y0, x1, y1), colour, kind)

    def row(self, tall: int, colour) -> None:
        """What a player stands on, in their team's ``colour``."""
        self.box(PAD, self.y, RIGHT, self.y + tall)
        self.box(PAD, self.y, PAD + BAR, self.y + tall, colour, "bar")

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

_SCORES = (("K / D / A", 466, None, ""), ("ACS", 604, "acs", ""), ("ADR", 692, "adr", ""),
           ("HS", 779, "hs", "%"), ("KAST", 868, "kast", "%"), ("Openings", 984, None, ""))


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

    def joined(x, y, pieces, between="/"):
        """Numbers with a mark between them, centred as one."""
        parts = []
        for k, (value, key) in enumerate(pieces):
            top = value is not None and value == best.get(key) and value > 0
            parts += [(between, _font(28), FAINT)] * (k > 0)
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
            sheet.text(x, y, label, SMALL - 2, True, FAINT, "mm")
        sheet.y += 50
        for i in players:
            line, top = facts.lines[i], sheet.y
            sheet.row(82, colour)
            y = top + 41
            sheet.paste(face(page.art, facts.agent[i], 62), INSIDE, y)
            rank = (facts.totals[i] or {}).get("rank")
            sheet.text(INSIDE + 74, y - (17 if rank else 0), page.names[i], 28, True, room=270)
            if rank:
                sheet.text(INSIDE + 74, y + 19, rank, SMALL - 2, fill=FAINT, room=270)
            joined(466, y, ((line.kills, "kills"), (line.deaths, None), (line.assists, "assists")))
            for _, x, key, unit in _SCORES:
                if key:
                    cell(x, y, getattr(line, key), key, unit)
            joined(984, y, ((line.first_kills, "first_kills"), (line.first_deaths, None)), "-")
            sheet.y += 90
        sheet.y += 18
    sheet.y -= 18
    return sheet.save()


# ---------------------------------------------------------------------------
# Duels
# ---------------------------------------------------------------------------

def _grid_head(sheet: _Sheet, page: Page, players: List[int], names: bool) -> None:
    for k, j in enumerate(players[:5]):
        x = GRID + k * CELL + (CELL - GAP) / 2
        sheet.paste(face(page.art, page.facts.agent[j], 60), x - 30, sheet.y + 30)
        if names:
            sheet.text(x, sheet.y + 82, page.names[j], SMALL - 2, fill=FAINT, anchor="mm",
                       room=CELL - 10)
    sheet.y += 106 if names else 72


def _grid_row(sheet: _Sheet, page: Page, i: int, tall: int, cells) -> None:
    """A player and what they did with each of five others, as (text, bold, colour)."""
    y = sheet.y + tall / 2
    sheet.paste(face(page.art, page.facts.agent[i], 54), PAD, y)
    sheet.text(PAD + 66, y, page.names[i], SMALL, True, room=GRID - PAD - 78)
    for k, (text, bold, colour) in enumerate(cells):
        x = GRID + k * CELL
        sheet.box(x, sheet.y, x + CELL - GAP, sheet.y + tall, colour)
        sheet.text(x + (CELL - GAP) / 2, y, text, 32, bold, anchor="mm")
    sheet.y += tall + GAP


def _duels(page: Page) -> BytesIO:
    sheet, facts, table = _Sheet(), page.facts, duels(page.facts)
    sheet.title("Head to head")
    _grid_head(sheet, page, page.theirs, names=True)
    peak = max([abs(table[i, j] - table[j, i]) for i in page.ours for j in page.theirs] or [1]) or 1
    for i in page.ours[:5]:
        cells = []
        for j in page.theirs[:5]:
            won, lost = table[i, j], table[j, i]
            cells.append((f"{won} - {lost}", won != lost, CARD if won == lost else tint(
                US if won > lost else THEM, .25 + .4 * abs(won - lost) / peak)))
        _grid_row(sheet, page, i, 80, cells)
    sheet.y += 26

    start, gap = PAD + 66, 12
    wide = (RIGHT - start - gap) / 2
    for x, words in ((start, "Favourite victim"), (start + wide + gap, "Nemesis")):
        sheet.text(x, sheet.y + 16, words, 28, True)
    sheet.y += 46
    for i in page.ours[:5]:
        y = sheet.y + 36
        sheet.paste(face(page.art, facts.agent[i], 54), PAD, y)
        for x, found, colour in ((start, favourite(facts, i), US),
                                 (start + wide + gap, nemesis(facts, i), THEM)):
            sheet.box(x, sheet.y, x + wide, sheet.y + 72)
            if not found:
                sheet.text(x + 20, y, "nobody", 28, fill=FAINT)
                continue
            who, times, _ = found
            sheet.paste(face(page.art, facts.agent[who], 50), x + 14, y)
            sheet.text(x + 78, y, page.names[who], 28, room=wide - 160)
            sheet.text(x + wide - 22, y, str(times), 32, True, lighter(colour), "rm")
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

Points = List[Tuple[float, float]]      # how far along, and the chance


def _curve(sheet: _Sheet, points: Points, top: float, tall: int, width: int = 3) -> None:
    """A chance over time: above the middle it is ours, and below it theirs."""
    d, middle = sheet.d, top + tall / 2
    places = [(x, top + tall * (1 - chance)) for x, chance in points]
    for (x, y), (to, then) in zip(places, places[1:]):
        for colour, side in ((US, min), (THEM, max)):
            if to > x and (side(y, middle) != middle or side(then, middle) != middle):
                d.polygon(((x, middle), (x, side(y, middle)), (to, side(then, middle)), (to, middle)),
                          fill=tint(colour, .55))
    d.line((places[0][0], middle, places[-1][0], middle), fill=RULE, width=2)
    d.line(places, fill=INK, width=width)


def _along(told: Course, left: float, wide: float) -> Points:
    """A round's chance from its start to when it was decided, and how it ended."""
    end = (told.steps[-1].t or 1) / .95
    return [(left, told.start)] + [
        (left + wide * step.t / end, chance) for step in told.steps
        for chance in (step.before, step.after)] + [(left + wide, float(told.won))]


def _spark(sheet: _Sheet, told: Course, chance: float, top: float, tall: int) -> None:
    """One round as a small chart, and the chance it was won or lost from."""
    end = RIGHT - 20
    wide = sheet.d.textlength("won from 99%", font=_font(28, True)) + 18
    _curve(sheet, _along(told, SPARK, end - wide - SPARK), top, tall)
    sheet.text(end, top + tall / 2, f"{'won' if told.won else 'lost'} from {percent(chance)}",
               28, True, anchor="rm")


def _match_curve(sheet: _Sheet, page: Page, columns: Columns, told: Dict[int, Course]) -> None:
    us, tall, points = page.facts.team[page.ours[0]], 190, []
    for number, turn in enumerate(turns(page.facts, us), 1):
        x = columns.starts[number - 1]
        # A round nobody knows the kills of goes straight from one score to the next.
        points += [(at, turn.lost + chance * (turn.won - turn.lost)) for at, chance in (
            _along(told[number], x, columns.tile) if number in told else
            [(x, .5), (x + columns.tile, {True: 1, False: 0, None: .5}[page.played.results[number - 1]])])]
    sheet.title("Chance to win the match")
    top = sheet.y + 16
    _curve(sheet, points, top, tall)
    # How good it looked in a match we lost, and how bad in one we won.
    peak, low = (pick(points, key=lambda point: point[1]) for pick in (max, min))
    for x, chance in ([peak] if page.played.won is not True else []) + (
            [low] if page.played.won is not False else []):
        if abs(chance - .5) >= .05:
            half = sheet.d.textlength(percent(chance), font=_font(SMALL, True)) / 2
            sheet.text(min(max(x, PAD + half), columns.right - half),
                       top + tall * (1 - chance) + (-18 if chance > .5 else 18), percent(chance),
                       SMALL, True, anchor="mm")
    sheet.y += tall + 40


def _play(sheet: _Sheet, page: Page, best: Play, told: Course) -> None:
    """Which of ours made the play of the match, and what it did."""
    sheet.title("Play of the match", f"round {best.round}")
    top, tall = sheet.y, 112
    sheet.row(tall, US)
    sheet.paste(face(page.art, page.facts.agent[best.player], 84), INSIDE, top + tall / 2)
    left = INSIDE + 100
    sheet.text(left, top + 36, page.names[best.player], 32, True, room=SPARK - left - 20)
    sheet.text(left, top + 78, best.deed, 28, room=SPARK - left - 20)
    _spark(sheet, told, best.chance, top + 14, tall - 28)
    sheet.y += tall + 26


def _did(sheet: _Sheet, name: str, deed: str, room: float) -> str:
    """What a player did, in one line. A long name gives way before any of that does."""
    size = SMALL - 2            # as small as it gets
    left = room - sheet.d.textlength(f" {deed}", font=_font(size))
    return f"{_fit(sheet.d, name, size, left, smallest=size)[0]} {deed}"


def _rounds(page: Page) -> BytesIO:
    sheet, facts, played = _Sheet(), page.facts, page.played
    replay, d = facts.replay, sheet.d
    columns = Columns(played, PAD, WIDTH - PAD)
    middles = [columns.middle(n) for n in range(1, facts.rounds + 1)]
    end = columns.starts[-1] + columns.tile
    us = facts.team[page.ours[0]]
    them = facts.team[page.theirs[0]] if page.theirs else None
    told = courses(facts, us)

    _match_curve(sheet, page, columns, told)
    best = play_of_the_match(facts, us)
    turned = [n for n, one in told.items()
              if abs(one.won - one.turned) >= TURNED and not (best and n == best.round)]
    turned = sorted(sorted(turned, key=lambda n: -told[n].weight)[:MOMENTS])
    shown = turned + ([best.round] if best else [])
    two_rows(sheet.image, d, replay, played, sheet.y, columns, shown)
    sheet.y += TWO_ROWS + 34 + NUMBERS * bool(shown)

    # Whose first kill it was, under the round it belongs to
    openings = {k.round: facts.team[k.killer] == us for k in facts.kills if k.opening}
    sheet.title("First kill")
    for number, x in enumerate(middles, 1):
        if number in openings:
            mine = openings[number]
            y = sheet.y + (10 if mine else 34)
            d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=US if mine else THEM)
    d.line((PAD, sheet.y + 22, end, sheet.y + 22), fill=RULE, width=1)
    sheet.y += 62

    # What each team brought, ours up and theirs down
    gear = [(facts.loadout(n, us), facts.loadout(n, them) if them else None)
            for n in range(1, facts.rounds + 1)]
    most = max([v for pair in gear for v in pair if v is not None] or [0])
    if most:
        sheet.title("Gear")
        tall, zero, named = 82, sheet.y + 98, False
        for x, (ours, theirs) in zip(columns.starts, gear):
            for value, colour, sign in ((ours, US, -1), (theirs, THEM, 1)):
                if value:
                    box = sorted((zero + sign, zero + sign * (1 + value / most * tall)))
                    sheet.box(x, box[0], x + columns.tile, box[1], colour, "bar")
                if value == most and not named:         # says how tall the others are
                    named = sheet.text(min(x + columns.tile / 2, RIGHT - 28), zero + sign * (tall + 17),
                                       f"{most / 1000:.0f}k", SMALL - 2, True, anchor="mm")
        sheet.y += 2 * tall + 62

    made = chances(facts, us)
    tiles = [(made["first"], "after our", "first kill"), (made["second"], "after their", "first kill"),
             (made["richer"], "with much", "better gear"),
             (made["ahead"], f"once {SWING_LEAD} or more", "players up")]
    sheet.title("Rounds we won")
    wide = (INNER - 3 * 14) / 4
    for k, (chance, *words) in enumerate(tiles):
        x = PAD + k * (wide + 14)
        sheet.box(x, sheet.y, x + wide, sheet.y + 138)
        known = facts.complete or chance.of
        sheet.text(x + wide / 2, sheet.y + 40, f"{chance.won} of {chance.of}" if known else "-",
                   38, True, anchor="mm")
        for n, text in enumerate(words):
            sheet.text(x + wide / 2, sheet.y + 82 + 30 * n, text, SMALL - 2, fill=FAINT, anchor="mm",
                       room=wide - 16)
    sheet.y += 160

    if best:
        _play(sheet, page, best, told[best.round])
    if turned:
        sheet.title("Rounds that mattered")
        plays = deeds(facts, us)
        for number in turned:
            one = told[number]
            sheet.box(PAD, sheet.y, RIGHT, sheet.y + 60)
            sheet.box(PAD, sheet.y, PAD + 58, sheet.y + 60, US if one.won else THEM, "bar")
            sheet.text(PAD + 29, sheet.y + 30, str(number), SMALL, True, GROUND, "mm")
            play, room = plays.get(number), SPARK - PAD - 96
            words = (_did(sheet, page.names[play.player], play.deed, room) if play else
                     page.stories[number - 1].headlines[0])
            sheet.text(PAD + 76, sheet.y + 30, words, 28, room=room)
            _spark(sheet, one, one.turned, sheet.y + 6, 48)
            sheet.y += 68
    if _partial(page):
        sheet.note(_partial(page))
    return sheet.save()


# ---------------------------------------------------------------------------
# Team
# ---------------------------------------------------------------------------

def _versus(sheet: _Sheet, words: str, ours: Optional[float], theirs: Optional[float],
            say=lambda v: f"{v:.0f}") -> None:
    """One measure of both teams as two bars meeting in the middle."""
    y = sheet.y
    middle, room = WIDTH / 2, INNER / 2 - 110
    sheet.text(middle, y + 14, words, SMALL, fill=FAINT, anchor="mm")
    top = max(ours or 0, theirs or 0) or 1
    for value, colour, sign in ((ours, US, -1), (theirs, THEM, 1)):
        if value:
            box = sorted((middle + sign * 2, middle + sign * (2 + room * value / top)))
            sheet.box(box[0], y + 36, box[1], y + 60, colour, "bar")
        at = middle + sign * (16 + (room * value / top if value else 0))
        sheet.text(at, y + 48, "-" if value is None else say(value), 30, True,
                   anchor="rm" if sign < 0 else "lm")
    sheet.y += 84


# What each player did for the others, and where it is centred
_SUPPORT = (("Openings", "won - lost", 580), ("Trades", "made", 760), ("Deaths", "traded", 940))


def _team(page: Page) -> BytesIO:
    sheet, facts = _Sheet(), page.facts
    helped = {i: support(facts, i) for i in page.ours}
    known = facts.kills_known
    ours, theirs = (together(facts, facts.team[players[0]] if players else None)
                    for players in (page.ours, page.theirs))

    def share(traded) -> Optional[float]:
        return 100 * traded.won / traded.of if traded and traded.of else None
    sheet.text(PAD, sheet.y + 18, "Us", 32, True, US)
    sheet.text(WIDTH - PAD, sheet.y + 18, "Them", 32, True, THEM, "rm")
    sheet.y += 36
    _versus(sheet, "Opening duels won", ours.openings, theirs.openings)
    _versus(sheet, "Deaths a teammate traded", share(ours.traded), share(theirs.traded),
            lambda v: f"{v:.0f}%")
    _versus(sheet, "Assists", ours.assists, theirs.assists)
    sheet.y += 16

    for first, second, x in _SUPPORT:
        sheet.text(x, sheet.y + 12, first, SMALL - 2, True, FAINT, "mm")
        sheet.text(x, sheet.y + 40, second, SMALL - 2, fill=FAINT, anchor="mm")
    sheet.y += 62
    opened = max(helped[i].openings_won for i in page.ours)
    avenged = max(helped[i].trades for i in page.ours)
    for i in page.ours:
        s, y = helped[i], sheet.y + 34
        sheet.row(68, US)
        sheet.paste(face(page.art, facts.agent[i], 52), INSIDE, y)
        sheet.text(INSIDE + 64, y, page.names[i], 28, True, room=350)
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
        sheet.title("Who backed up whom", "assists and trades")
        _grid_head(sheet, page, page.ours, names=False)
        for i in page.ours[:5]:
            _grid_row(sheet, page, i, 64, [
                ("", False, EMPTY) if i == j else
                ("0", False, CARD) if (i, j) not in pairs else
                (str(pairs[i, j]), pairs[i, j] == most, tint(US, .2 + .45 * pairs[i, j] / most))
                for j in page.ours[:5]])
    if _partial(page):
        sheet.y += 6
        sheet.note(_partial(page))
    return sheet.save()


_DRAW = {"scores": _scores, "duels": _duels, "rounds": _rounds, "team": _team}


def render_view(view: str, page: Page) -> BytesIO:
    return _DRAW[view](page)
