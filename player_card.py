"""The pictures of a player: their last games and stats against their own
usual, their agents and maps, their guns and records, two players next to each
other, and the server's leaderboard.

They have the match card's look and are read on phones as well, where a card is
about 390 pixels wide. Everything drawn is handed in and worked out already
(``player_facts``). Blocking: draw through ``chart_runtime``.
"""

from functools import lru_cache
from io import BytesIO
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

import coach
from match_card import (GOLD, INNER, PAD, SMALL, WIDTH, Art, face, hero, scenery)
from player_facts import (NOTABLE, RECENT, Arsenal, Duel, Group, Measure, Place, Standing, Streaks,
                          Together)
from replay_chart import (BG, CHIP, DOWN, INK, INK2, SPIKE_INK, THEM, TONES, US, _fit, _font,
                          _mark, _tint)

HEAD = 336
TINY = SMALL - 2
TIERS = {
    "Iron": (112, 110, 108), "Bronze": (170, 118, 66), "Silver": (188, 196, 198),
    "Gold": (236, 190, 74), "Platinum": (62, 168, 184), "Diamond": (188, 126, 232),
    "Ascendant": (52, 172, 108), "Immortal": (200, 58, 92), "Radiant": (255, 236, 160),
}


class Rank(NamedTuple):
    tier: str                   # "Gold 2"
    rr: Optional[int]
    change: Optional[int]       # by the last game
    peak: Optional[str]


class Gallery(Art):
    """An ``Art`` with more than one portrait, and with guns and maps."""

    def __init__(self, map_name: Optional[str] = None, heroes: Sequence[Optional[str]] = (),
                 agents: Sequence[str] = (), guns: Sequence[str] = (),
                 maps: Sequence[str] = ()) -> None:
        super().__init__(map_name, None, agents)
        self._heroes, self._guns, self._maps = heroes, guns, maps
        self.portraits: Dict[str, object] = {}
        self.guns: Dict[str, object] = {}
        self.maps: Dict[str, object] = {}

    def fetch(self, assets) -> "Gallery":
        super().fetch(assets)
        for agent in self._heroes:
            if agent:
                self.portraits[agent] = assets.agent_portrait(agent)
        for gun in self._guns:
            self.guns[gun] = assets.weapon_icon(gun)
        for name in self._maps:
            self.maps[name] = assets.map_splash(name)
        return self


# ---------------------------------------------------------------------------
# Pieces
# ---------------------------------------------------------------------------

class Sheet:
    """A card being drawn from the top down."""

    def __init__(self, room: int = 3000) -> None:
        from PIL import Image, ImageDraw
        self.image = Image.new("RGB", (WIDTH, room), BG)    # cut to what was used
        self.d = ImageDraw.Draw(self.image)
        self.y = 0

    def text(self, x: float, y: float, words: str, size: int = SMALL, colour=INK,
             bold: bool = False, anchor: str = "lm", width: float = INNER) -> float:
        """Returns how wide it came out."""
        words, font = _fit(self.d, words, size, width, bold, min(size, SMALL - 2))
        self.d.text((x, y), words, font=font, fill=colour, anchor=anchor)
        return self.d.textlength(words, font=font)

    def box(self, x0, y0, x1, y1, colour=CHIP, radius: int = 10) -> None:
        self.d.rounded_rectangle((x0, y0, x1, y1), radius, fill=colour)

    def paste(self, picture, x: float, y: float) -> None:
        self.image.paste(picture, (round(x), round(y)), picture)

    def heading(self, words: str, note: str = "") -> None:
        self.y += 34
        wide = self.text(PAD, self.y, words, 32, bold=True)
        if note:
            self.text(PAD + wide + 18, self.y + 2, note, TINY, INK2, width=INNER - wide - 18)
        self.y += 34

    def finish(self) -> BytesIO:
        out = BytesIO()
        # A painting would make a PNG twice the size.
        self.image.crop((0, 0, WIDTH, round(self.y) + 24)).save(
            out, "JPEG", quality=90, subsampling=0)
        out.seek(0)
        return out


@lru_cache(maxsize=32)
def rank_badge(tier: str, size: int):
    """A shield in the colour of a rank, with a stripe for each division."""
    from PIL import Image, ImageDraw
    family, _, division = tier.partition(" ")
    colour = TIERS.get(family, (110, 110, 108))
    big = 4 * size
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)

    def shield(inset, fill):
        points = ((.5, .02), (.92, .2), (.92, .6), (.5, .98), (.08, .6), (.08, .2))
        d.polygon([((.5 + (x - .5) * inset) * big, (.5 + (y - .5) * inset) * big)
                   for x, y in points], fill=fill)
    shield(1, colour)
    shield(.86, tuple(round(c * .38) for c in colour))
    stripes = int(division) if division.isdigit() else 0
    for k in range(stripes):
        y = .5 + (k - (stripes - 1) / 2) * .17
        d.line([(x * big, (y + dy) * big) for x, dy in ((.27, -.07), (.5, .07), (.73, -.07))],
               fill=colour, width=round(big * .075), joint="curve")
    if not stripes:
        d.polygon([(x * big, y * big) for x, y in ((.5, .26), (.7, .5), (.5, .74), (.3, .5))],
                  fill=colour)
    return image.resize((size, size), Image.LANCZOS)


def _in_a_row(n: int) -> str:
    return f"{abs(n)} {'wins' if n > 0 else 'losses'} in a row" if abs(n) > 1 else ""


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------

class Overview(NamedTuple):
    name: str
    rank: Optional[Rank]
    main: str                           # the agent played most lately
    last: List[Tuple[dict, Optional[int]]]      # games and their Form, oldest first
    streaks: Streaks
    recent: int                         # games in the numbers
    behind: int                         # ...and behind the usual
    stats: List[Standing]


ROW = 96
VALUE, TRACK = 640, (690, WIDTH - PAD - 10)     # the right end of a number; the track


def _rank(sheet: Sheet, rank: Optional[Rank]) -> None:
    if rank is None:
        return
    sheet.image.paste(rank_badge(rank.tier, 116), (PAD - 6, 148), rank_badge(rank.tier, 116))
    x = PAD + 128
    wide = sheet.text(x, 182, rank.tier, 46, bold=True, width=400)
    if rank.rr is not None:
        sheet.text(x + wide + 22, 185, f"{rank.rr} RR", 34, width=130)
    if rank.change:
        tone = "good" if rank.change > 0 else "bad"
        _mark(sheet.d, x + 8, 236, tone)
        x += 26 + sheet.text(x + 26, 236, f"{abs(rank.change)} last game", 28) + 28
    if rank.peak:
        sheet.text(x, 236, f"Best {rank.peak}", 28, INK2, width=700 - x)


def _last_games(sheet: Sheet, art: Art, last, streak: str) -> None:
    sheet.heading(f"Last {len(last)} games" if len(last) > 1 else "Last game", streak)
    gap, forms = 8, any(form is not None for _, form in last)
    wide, tall = (INNER - 9 * gap) / 10, 164 + 34 * forms
    for k, (game, form) in enumerate(last):
        x, y = PAD + k * (wide + gap), sheet.y
        won = game.get("won")
        ground, letter = ((CHIP, "D") if won is None else (_tint(US, .55), "W") if won
                          else (_tint(THEM, .42), "L"))
        sheet.box(x, y, x + wide, y + tall, ground)
        middle = x + wide / 2
        sheet.text(middle, y + 22, letter, SMALL, bold=True, anchor="mm")
        sheet.paste(face(art, game.get("agent") or "?", 76), middle - 38, y + 40)
        sheet.text(middle, y + 140, f"{game['kills']}/{game['deaths']}", SMALL, anchor="mm",
                   width=wide - 6)
        if form is not None:
            sheet.text(middle, y + 174, str(form), SMALL, GOLD, True, "mm")
    sheet.y += tall + 8
    if forms:
        sheet.y += 16
        wide = sheet.text(PAD, sheet.y, "Form", TINY, GOLD, True)
        sheet.text(PAD + wide + 10, sheet.y, "how many of their own last 100 games it beat, in %",
                   TINY, INK2)
        sheet.y += 12


def _track(sheet: Sheet, y: float, stat: Standing) -> None:
    """Where a stat is next to the usual, which is in the middle. The band is
    what luck alone does."""
    left, right = TRACK
    middle, reach = (left + right) / 2, (right - left) / 2 - 12
    colour = {1: TONES["good"], -1: TONES["bad"], 0: INK2}[stat.notable]
    sheet.box(left, y - 4, right, y + 4, DOWN, 4)
    if stat.spreads is None:
        return
    unit = reach / (2 * NOTABLE)
    sheet.box(middle - NOTABLE * unit, y - 4, middle + NOTABLE * unit, y + 4, (74, 74, 72), 4)
    sheet.d.line((middle, y - 14, middle, y + 14), fill=INK2, width=3)
    x = middle + max(-reach, min(reach, stat.spreads * unit))
    sheet.d.ellipse((x - 13, y - 13, x + 13, y + 13), fill=colour, outline=BG, width=3)


def _stat(sheet: Sheet, stat: Standing, compared: bool) -> None:
    y, left = sheet.y, PAD + 20
    sheet.box(PAD, y, WIDTH - PAD, y + ROW - 8)
    first, second = y + 28, y + 62
    wide = sheet.text(left, first, stat.measure.label, 32, bold=True)
    tone = {1: "good", -1: "bad"}.get(stat.notable)
    if tone:
        words = "up" if tone == "good" else "to work on"
        across = sheet.d.textlength(words, font=_font(TINY, True)) + 46
        x = left + wide + 16
        sheet.box(x, first - 18, x + across, first + 18, _tint(TONES[tone], .35), 8)
        _mark(sheet.d, x + 18, first, tone)
        sheet.text(x + 34, first, words, TINY, bold=True)
    sheet.text(left, second, stat.note, TINY, INK2, width=490)
    sheet.text(VALUE, y + 44, stat.measure.text(stat.value), 44, bold=True, anchor="rm")
    middle = sum(TRACK) / 2
    if stat.usual is not None:
        _track(sheet, first + 2, stat)
        sheet.text(middle, second + 4, f"usually {stat.measure.text(stat.usual)}", TINY, INK2,
                   anchor="mm")
    else:
        words = ("not known yet" if not stat.games else
                 f"from {stat.games} game{'s' * (stat.games != 1)}" if stat.games < RECENT else
                 "no usual yet" if compared else "")
        sheet.text(middle, y + 44, words, TINY, INK2, anchor="mm")
    sheet.y += ROW


def render_overview(card: Overview, art: Gallery) -> BytesIO:
    sheet = Sheet()
    scenery(sheet.image, art.splash, HEAD)
    hero(sheet.image, art.portraits.get(card.main), WIDTH - PAD - 150, HEAD)
    sheet.text(PAD - 3, 84, card.name, 72, bold=True, width=640)
    _rank(sheet, card.rank)
    sheet.y = HEAD - 52
    _last_games(sheet, art, card.last, _in_a_row(card.streaks.now))
    sheet.heading(f"Last {card.recent} games")
    if card.behind:
        y, (left, right) = sheet.y - 32, TRACK
        sheet.text(left, y, "worse", TINY, INK2)
        sheet.text((left + right) / 2, y, "usual", TINY, INK2, True, "mm")
        sheet.text(right, y, "better", TINY, INK2, anchor="rm")
    for stat in card.stats:
        _stat(sheet, stat, bool(card.behind))
    if card.behind:
        sheet.y += 14
        sheet.text(PAD, sheet.y, f"Usual: the last {card.behind} games. Inside the lighter "
                   "band it can just be luck.", TINY, INK2)
        sheet.y += 10
    return sheet.finish()


# ---------------------------------------------------------------------------
# Agents and maps
# ---------------------------------------------------------------------------

SMALL_HEAD = 220
LINE = 80
MIDDLE, KD, ADR = 560, 850, 985         # where the bar starts, and the last columns


def _group(sheet: Sheet, group: Group, picture, wide: int) -> None:
    y = sheet.y
    sheet.box(PAD, y, WIDTH - PAD, y + LINE - 8)
    if picture is not None:
        sheet.paste(picture, PAD + 10, y + (LINE - 8 - picture.height) / 2)
    x, at = PAD + 10 + wide + 20, y + (LINE - 8) / 2
    sheet.text(x, at - 14, group.name, 30, bold=True, width=MIDDLE - x - 20)
    sheet.text(x, at + 18, f"{group.games} game{'s' * (group.games > 1)}", TINY, INK2)
    left, right, rate = MIDDLE, MIDDLE + 200, group.record.rate
    sheet.box(left, at + 10, right, at + 22, DOWN, 6)
    if rate is not None:
        if rate:
            sheet.box(left, at + 10, max(left + 12, left + (right - left) * rate / 100), at + 22,
                      US, 6)
        sheet.text(left, at - 14, f"{rate:.0f}%", 30, bold=True)
    sheet.d.line(((left + right) / 2, at + 6, (left + right) / 2, at + 26), fill=INK2, width=3)
    sheet.text(right, at - 14, str(group.record), TINY, INK2, anchor="rm")
    for x, value, digits in ((KD, group.kd, 2), (ADR, group.adr, 0)):
        sheet.text(x, at, "-" if value is None else f"{value:.{digits}f}", 30, anchor="mm")
    sheet.y += LINE


def _groups(sheet: Sheet, title: str, groups: Sequence[Group], pictures, wide: int) -> None:
    sheet.heading(title)
    for x, words, anchor in ((MIDDLE, "Won", "lm"), (KD, "K/D", "mm"), (ADR, "Damage", "mm")):
        sheet.text(x, sheet.y - 30, words, TINY, INK2, True, anchor)
    for group in groups:
        _group(sheet, group, pictures(group.name), wide)


def _view(title: str, under: str, main: Optional[str], art: Gallery) -> Sheet:
    """A sheet with a smaller head than the overview's."""
    sheet = Sheet()
    scenery(sheet.image, art.splash, SMALL_HEAD)
    hero(sheet.image, art.portraits.get(main), WIDTH - PAD - 120, SMALL_HEAD)
    sheet.text(PAD - 3, SMALL_HEAD / 2 - 22, title, 60, bold=True, width=620)
    sheet.text(PAD, SMALL_HEAD / 2 + 38, under, 28, INK2, width=620)
    sheet.y = SMALL_HEAD - 20
    return sheet


def render_places(name: str, main: str, games: int, agents: Sequence[Group],
                  maps: Sequence[Group], art: Gallery) -> BytesIO:
    from PIL import Image, ImageDraw, ImageOps
    sheet = _view(name, f"Agents and maps, last {games} games", main, art)

    def thumbnail(place):
        wide, tall, splash = 116, LINE - 20, art.maps.get(place)
        if splash is None:
            return None
        picture = ImageOps.fit(splash.convert("RGBA"), (wide, tall), Image.LANCZOS)
        mask = Image.new("L", (wide * 3, tall * 3), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, wide * 3 - 1, tall * 3 - 1), 24, fill=255)
        picture.putalpha(mask.resize((wide, tall), Image.LANCZOS))
        return picture
    _groups(sheet, "Agents", agents, lambda agent: face(art, agent, LINE - 20), LINE - 20)
    _groups(sheet, "Maps", maps, thumbnail, 116)
    return sheet.finish()


# ---------------------------------------------------------------------------
# Guns and records
# ---------------------------------------------------------------------------

def _tiles(sheet: Sheet, tiles: Sequence[Tuple[str, str, str]], tall: int = 124) -> None:
    """Boxes next to each other: a name, a big number and what it is out of."""
    gap = 10
    wide = (INNER - gap * (len(tiles) - 1)) / len(tiles)
    for k, (label, big, small) in enumerate(tiles):
        x = PAD + k * (wide + gap)
        sheet.box(x, sheet.y, x + wide, sheet.y + tall)
        sheet.text(x + wide / 2, sheet.y + 24, label, TINY, INK2, True, "mm", wide - 16)
        sheet.text(x + wide / 2, sheet.y + (66 if small else 74), big, 42, bold=True, anchor="mm",
                   width=wide - 16)
        sheet.text(x + wide / 2, sheet.y + 102, small, TINY, INK2, anchor="mm", width=wide - 16)
    sheet.y += tall + gap


GUNS = 6                                # the most to list


def _guns(sheet: Sheet, arsenal: Arsenal, art: Gallery) -> None:
    total = sum(n for _, n in arsenal.guns)
    left, right = 470, 830
    for gun, kills in arsenal.guns[:GUNS]:
        y, middle = sheet.y, sheet.y + 34
        sheet.box(PAD, y, WIDTH - PAD, y + 68)
        icon = art.guns.get(gun)
        if icon is not None:
            scale = min(150 / icon.width, 44 / icon.height)
            icon = icon.resize((round(icon.width * scale), round(icon.height * scale)))
            sheet.paste(icon, PAD + 95 - icon.width / 2, middle - icon.height / 2)
        sheet.text(PAD + 190, middle, gun, 30, bold=True, width=left - PAD - 210)
        sheet.box(left, middle - 7, right, middle + 7, DOWN, 7)
        sheet.box(left, middle - 7, left + max(14, (right - left) * kills / arsenal.guns[0][1]),
                  middle + 7, US, 7)
        sheet.text(920, middle, f"{kills:,}", 32, bold=True, anchor="rm")
        sheet.text(WIDTH - PAD - 18, middle, f"{100 * kills / total:.0f}%", SMALL, INK2,
                   anchor="rm")
        sheet.y += 76


def render_arsenal(name: str, main: str, arsenal: Arsenal, runs: Streaks, played: int,
                   sessions: int,
                   awards: Sequence[Tuple[str, int, str]], art: Gallery) -> BytesIO:
    """``played`` is how many games the ``runs`` are from. ``awards`` are the
    ones off the match cards: title, how often, and what for the last time."""
    sheet = _view(name, f"Guns and records, {arsenal.games} games", main, art)
    sheet.heading("Kills by gun")
    _guns(sheet, arsenal, art)
    sheet.heading("Rounds with", "that many kills")
    _tiles(sheet, [(label, f"{n:,}", "") for label, n in
                   zip(("2 kills", "3 kills", "4 kills", "Ace"), arsenal.multikills)], 110)
    won, tried = map(sum, zip(*arsenal.clutches))
    sheet.heading("Clutches", f"won as the last one alive: {won} of {tried}")
    _tiles(sheet, [(f"1v{n}", str(w), f"of {t}") for n, (w, t) in enumerate(arsenal.clutches, 1)])
    sheet.heading("Records and habits")
    facts = [
        ("Farthest kill", arsenal.farthest and f"{arsenal.farthest:.0f} m", ""),
        ("Earliest kill", arsenal.earliest and f"{arsenal.earliest:.1f} s", "into a round"),
        ("Priciest death", arsenal.dearest and f"{arsenal.dearest:,}", "credits of gear"),
        ("Spikes planted", str(arsenal.plants), ""),
        ("Spikes defused", str(arsenal.defuses),
         f"{arsenal.ninjas} with an enemy alive" if arsenal.ninjas else ""),
        ("Abilities", arsenal.abilities and f"{arsenal.abilities:.1f}", "used a round"),
        ("Longest win streak", str(runs.won), f"in {played:,} games"),
        ("Longest losing streak", str(runs.lost), f"in {played:,} games"),
        ("Shooty sessions", f"{sessions:,}", ""),
    ]
    facts = [(label, big or "-", small) for label, big, small in facts]
    for k in range(0, len(facts), 3):
        _tiles(sheet, facts[k:k + 3])
    if awards:
        sheet.heading("Awards on match cards")
        for title, times, text in awards:
            y, middle = sheet.y, sheet.y + 32
            sheet.box(PAD, y, WIDTH - PAD, y + 64)
            wide = sheet.text(PAD + 20, middle, f"{times} x", 30, GOLD, True)
            wide += 20 + sheet.text(PAD + 36 + wide, middle, title, 30, bold=True, width=420)
            sheet.text(PAD + 40 + wide, middle, text, SMALL, INK2, width=INNER - wide - 60)
            sheet.y += 72
    return sheet.finish()


# ---------------------------------------------------------------------------
# Two players
# ---------------------------------------------------------------------------

SIDES = (US, SPIKE_INK)                 # a colour for each of them
FACE_OFF = 400


class Fighter(NamedTuple):
    name: str
    main: str
    rank: Optional[Rank]


def verdict(names: Sequence[str], duels: Sequence[Duel]) -> str:
    won = [sum(duel.winner == side for duel in duels) for side in (0, 1)]
    close = sum(duel.winner is None and duel.lead is not None for duel in duels)
    if not any(won):
        return "Too close to call"
    if won[0] == won[1]:
        words = f"Even: {won[0]} each"
    else:
        best = int(won[1] > won[0])
        words = f"{names[best]} leads {won[best]} to {won[1 - best]}"
    return words + (f", {close} too close to call" if close else "")


def _corner(sheet: Sheet, side: int, fighter: Fighter, art: Gallery) -> None:
    edge = WIDTH - PAD if side else PAD
    anchor, away = ("rm", -1) if side else ("lm", 1)
    hero(sheet.image, art.portraits.get(fighter.main), edge + away * 170, FACE_OFF - 80,
         mirrored=not side)
    sheet.text(edge, FACE_OFF - 98, fighter.name, 44, bold=True, anchor=anchor, width=440)
    if fighter.rank:
        badge = rank_badge(fighter.rank.tier, 52)
        sheet.paste(badge, edge - 52 if side else edge, FACE_OFF - 66)
        sheet.text(edge + away * 66, FACE_OFF - 40, fighter.rank.tier, 32, anchor=anchor)
    sheet.box(PAD if not side else WIDTH / 2 + 6, FACE_OFF - 4,
              WIDTH / 2 - 6 if not side else WIDTH - PAD, FACE_OFF + 4, SIDES[side], 4)


def _duel(sheet: Sheet, duel: Duel) -> None:
    y, middle = sheet.y, WIDTH / 2
    sheet.box(PAD, y, WIDTH - PAD, y + ROW)
    sheet.text(middle, y + 26, duel.measure.label, 32, bold=True, anchor="mm")
    sheet.text(middle, y + 58, duel.measure.meaning, TINY, INK2, anchor="mm", width=560)
    for side, value in enumerate(duel.values):
        best = duel.winner == side
        sheet.text(WIDTH - PAD - 24 if side else PAD + 24, y + 44, duel.measure.text(value), 44,
                   SIDES[side] if best else INK, best, "rm" if side else "lm")
    reach = INNER / 2 - 24
    sheet.box(middle - reach, y + ROW - 14, middle + reach, y + ROW - 6, DOWN, 4)
    if duel.lead is not None:
        # The clearer the lead, the longer the bar.
        far = middle + max(-1, min(1, -duel.lead / (5 * NOTABLE))) * reach
        colour = INK2 if duel.winner is None else SIDES[duel.winner]
        sheet.box(min(middle, far), y + ROW - 14, max(middle, far), y + ROW - 6, colour, 4)
    sheet.d.line((middle, y + ROW - 18, middle, y + ROW - 2), fill=INK2, width=3)
    sheet.y += ROW + 8


def render_versus(fighters: Sequence[Fighter], duels: Sequence[Duel],
                  shared: Together, art: Gallery) -> BytesIO:
    sheet = Sheet()
    scenery(sheet.image, art.splash, FACE_OFF)
    for side, fighter in enumerate(fighters):
        _corner(sheet, side, fighter, art)
    sheet.text(WIDTH / 2, 170, "VS", 64, bold=True, anchor="mm")
    names = [fighter.name for fighter in fighters]
    sheet.y = FACE_OFF + 12
    sheet.heading(verdict(names, duels))
    for duel in duels:
        _duel(sheet, duel)
    together = sum(shared.record)
    if together:
        sheet.heading("On the same team",
                      f"{together:,} game{'s' * (together > 1)}, won {shared.record.won:,}")
        y, most = sheet.y, sum(shared.ahead)
        if most:
            split = PAD + INNER * shared.ahead[0] / most
            sheet.box(PAD, y, WIDTH - PAD, y + 26, SIDES[1], 8)
            if shared.ahead[0]:
                sheet.box(PAD, y, split, y + 26, SIDES[0], 8)
            for side, times in enumerate(shared.ahead):
                sheet.text(WIDTH - PAD if side else PAD, y + 54,
                           f"{names[side]} scored more in {times:,}", SMALL,
                           anchor="rm" if side else "lm", width=INNER / 2 - 20)
            sheet.y += 72
    sheet.y += 14
    sheet.text(PAD, sheet.y, f"From up to {coach.BASELINE_GAMES} games each. A lead only counts when it "
               "is more than luck.", TINY, INK2)
    sheet.y += 10
    return sheet.finish()


# ---------------------------------------------------------------------------
# The leaderboard
# ---------------------------------------------------------------------------

class Entry(NamedTuple):
    place: Place
    name: str
    main: str                           # their agent


MEDALS = (GOLD, (196, 202, 206), (196, 134, 76))


def render_board(measure: Measure, entries: Sequence[Entry], average: float,
                 players: int, art: Gallery) -> BytesIO:
    sheet = _view(measure.label, f"{measure.meaning}, last {RECENT} games", entries[0].main, art)
    sheet.heading("Leaderboard", f"{players} player{'s' * (players > 1)}, "
                  f"average {measure.text(average)}")
    left, right, best = 560, 840, entries[0].place.value
    for number, entry in enumerate(entries, 1):
        y, middle = sheet.y, sheet.y + 44
        sheet.box(PAD, y, WIDTH - PAD, y + 88)
        medal = MEDALS[number - 1] if number <= 3 else None
        if medal:
            sheet.d.ellipse((PAD + 16, middle - 24, PAD + 64, middle + 24), fill=medal)
        sheet.text(PAD + 40, middle, str(number), 30, BG if medal else INK2, True, "mm")
        sheet.paste(face(art, entry.main, 68), PAD + 82, middle - 34)
        x = PAD + 172
        sheet.text(x, y + 30, entry.name, 32, bold=True, width=left - x - 20)
        sheet.text(x, y + 63, entry.place.note, TINY, INK2, width=left - x - 20)
        sheet.box(left, middle - 7, right, middle + 7, DOWN, 7)
        if best > 0 and entry.place.value > 0:
            sheet.box(left, middle - 7, left + max(14, (right - left) * entry.place.value / best),
                      middle + 7, medal or US, 7)
        sheet.text(WIDTH - PAD - 24, middle, measure.text(entry.place.value), 42, bold=True,
                   anchor="rm")
        sheet.y += 96
    return sheet.finish()
