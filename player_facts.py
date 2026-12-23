"""What a player's saved games say about them: the numbers on their stats card,
next to another player, and on the server's leaderboard.

Everything is competitive, over all of a player's linked accounts, and comes
from rows already in SQLite: ``database.get_trend_rows``, and for guns and
clutches ``database.get_player_match_stats`` (``detailed`` joins the two). The
games are ``coach.ranked_games``, so oldest first and without remakes.

A stat is ``top / bottom`` summed over games and never an average of averages.
What can't be known is None and never 0. A number is only called better or
worse than another when luck rarely puts them that far apart (``NOTABLE``), by
the same measure of luck the coach uses.

No Discord, database, network or drawing here.
"""

import math
from collections import Counter
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

import coach
from coach import _sum

RECENT = 20                     # games that say how someone is playing at the moment
# Standard errors before a difference is pointed out. By luck alone a stat gets
# there on one card in twenty.
NOTABLE = 2.0
MIN_RECENT = 5                  # games behind a number before it is compared at all
MIN_BOARD_GAMES = 5             # ...or ranked against somebody else's

Row = Dict[str, Any]
Parts = Callable[[Row], Optional[Tuple[float, float]]]


class Measure(NamedTuple):
    """``parts`` gives a game's top and bottom, or None when it can't say."""
    key: str
    label: str
    meaning: str
    parts: Parts
    decimals: int = 0
    unit: str = ""

    def text(self, value: Optional[float]) -> str:
        return "-" if value is None else f"{value:.{self.decimals}f}{self.unit}"


def _over(top: Callable[[Row], float], bottom: Callable[[Row], float],
          analysed: bool = False) -> Parts:
    def parts(row: Row) -> Optional[Tuple[float, float]]:
        if analysed and not row.get("has_rich"):
            return None
        above, below = top(row), bottom(row)
        return (above, below) if above > 0 or below > 0 else None
    return parts


def _clutches(row: Row) -> Optional[Tuple[float, float]]:
    tried = sum((row.get("clutches_attempted") or {}).values())
    return (100 * sum(row["clutches_won"].values()), tried) if tried else None


# More is better in every one of them.
MEASURES: Dict[str, Measure] = {m.key: m for m in (
    Measure("win", "Win rate", "games won", lambda r: (
        None if r.get("won") is None else (100 * bool(r["won"]), 1)), 0, "%"),
    Measure("acs", "ACS", "combat score a round", _over(
        lambda r: _sum(r, "score"), lambda r: r["rounds_played"])),
    Measure("kd", "K/D", "kills for every death", lambda r: coach.parts("kd", r), 2),
    Measure("kda", "KDA", "kills and assists for every death", _over(
        lambda r: _sum(r, "kills", "assists"), lambda r: _sum(r, "deaths")), 2),
    Measure("adr", "Damage", "dealt a round", lambda r: coach.parts("adr", r)),
    Measure("hs", "Headshots", "share of hits to the head",
            lambda r: coach.parts("hs", r), 1, "%"),
    Measure("kast", "KAST", "a kill, assist, survival or trade",
            lambda r: coach.parts("kast", r), 0, "%"),
    Measure("duel", "First duels", "first kills against first deaths", _over(
        lambda r: 100 * _sum(r, "first_bloods"),
        lambda r: _sum(r, "first_bloods", "first_deaths"), analysed=True), 0, "%"),
    Measure("mk2", "Multikills", "rounds with two kills or more",
            lambda r: coach.parts("mk2", r), 1, "%"),
    Measure("surv", "Survival", "alive when the round ends",
            lambda r: coach.parts("surv", r), 0, "%"),
    Measure("clutch", "Clutches", "won as the last one alive", _clutches, 0, "%"),
)}


# ---------------------------------------------------------------------------
# One player
# ---------------------------------------------------------------------------

class Standing(NamedTuple):
    """How a stat has been lately, against the player's usual."""
    measure: Measure
    value: Optional[float]
    note: str                   # what the stat means, or the counts it comes from
    games: int                  # behind it
    usual: Optional[float]      # over the last hundred games, as everywhere else
    spreads: Optional[float]    # standard errors above the others of those games

    @property
    def notable(self) -> int:
        """1 for clearly better than usual, -1 for clearly worse, else 0."""
        return 0 if self.spreads is None or abs(self.spreads) < NOTABLE else (
            1 if self.spreads > 0 else -1)


def _found(measure: Measure, games: Iterable[Row]) -> List[Tuple[float, float]]:
    return [p for p in map(measure.parts, games) if p]


def _pooled(found: Sequence[Tuple[float, float]]) -> Tuple[Optional[float], float]:
    top, bottom = map(sum, zip(*found))
    return (top / bottom if bottom else None), bottom       # nobody died in any


def _counts(key: str, games: Sequence[Row]) -> str:
    """The numbers behind a stat, where they say more than its definition."""
    def total(*fields):
        return sum(_sum(r, *fields) for r in games)
    if key == "win":
        won, lost, drawn = record(games)
        return f"{won} won, {lost} lost" + (f", {drawn} drawn" if drawn else "")
    if key in ("kd", "kda"):
        return " / ".join(f"{total(f) / len(games):.1f}"
                          for f in ("kills", "deaths", "assists")) + " a game"
    if key == "adr":
        return f"{total('damage_received') / total('rounds_played'):.0f} taken a round"
    if key == "duel":
        return f"{total('first_bloods')} first kills, {total('first_deaths')} first deaths"
    if key == "clutch":
        won, tried = (sum(sum(r[f].values()) for r in games)
                      for f in ("clutches_won", "clutches_attempted"))
        return f"{won} of {tried}"
    return ""


def standing(key: str, games: Sequence[Row]) -> Standing:
    """The last ``RECENT`` games against the last hundred they are part of."""
    measure = MEASURES[key]
    recent = [r for r in games[-RECENT:] if measure.parts(r)]
    now = _found(measure, recent)
    value, bottom = _pooled(now) if now else (None, 0)
    if value is None:
        return Standing(measure, None, measure.meaning, 0, None, None)
    note = _counts(key, recent) or measure.meaning
    window = games[-coach.BASELINE_GAMES:]
    others = coach.usual(_found(measure, window[:-RECENT]))
    if others is None or others.games < coach.MIN_USUAL_GAMES:
        return Standing(measure, value, note, len(now), None, None)
    spreads = ((value - others.value) / others.error(bottom)
               if others.spread and len(now) >= MIN_RECENT else None)
    return Standing(measure, value, note, len(now), _pooled(_found(measure, window))[0], spreads)


OVERVIEW = ("win", "acs", "kd", "adr", "hs", "kast", "duel", "mk2", "surv")


def overview(games: Sequence[Row]) -> List[Standing]:
    return [standing(key, games) for key in OVERVIEW]


class Record(NamedTuple):
    won: int
    lost: int
    drawn: int

    @property
    def rate(self) -> Optional[float]:
        decided = self.won + self.lost
        return 100 * self.won / decided if decided else None

    def __str__(self) -> str:
        return f"{self.won}-{self.lost}" + (f"-{self.drawn}" if self.drawn else "")


def record(games: Iterable[Row]) -> Record:
    results = Counter(None if r.get("won") is None else bool(r["won"]) for r in games)
    return Record(results[True], results[False], results[None])


class Streaks(NamedTuple):
    now: int                    # wins in a row at the moment, below 0 for losses
    won: int                    # the longest ones
    lost: int


def streaks(games: Iterable[Row]) -> Streaks:
    """A draw ends a streak."""
    now = won = lost = 0
    for row in games:
        if row.get("won") is None:
            now = 0
        elif row["won"]:
            now = max(now, 0) + 1
        else:
            now = min(now, 0) - 1
        won, lost = max(won, now), max(lost, -now)
    return Streaks(now, won, lost)


class Group(NamedTuple):
    """The games on one map, or with one agent."""
    name: str
    games: int
    record: Record
    kd: Optional[float]
    adr: Optional[float]


def grouped(field: str, games: Sequence[Row]) -> List[Group]:
    """By ``map`` or ``agent``, the most played first."""
    split: Dict[str, List[Row]] = {}
    for row in games:
        if row.get(field):
            split.setdefault(row[field], []).append(row)

    def pooled(key, rows):
        found = _found(MEASURES[key], rows)
        return _pooled(found)[0] if found else None
    return sorted((Group(name, len(rows), record(rows), pooled("kd", rows), pooled("adr", rows))
                   for name, rows in split.items()), key=lambda g: (-g.games, g.name))


# ---------------------------------------------------------------------------
# Guns, clutches and records, from the round analysis
# ---------------------------------------------------------------------------

_DETAILS = ("clutches_attempted", "clutches_won", "weapon_kills", "extra")


def detailed(games: Sequence[Row], details: Iterable[Row]) -> List[Row]:
    """The analysed ones of ``games`` with their guns, clutches and extras."""
    found = {(d["puuid"], d["match_id"]): d for d in details}
    return [{**row, **{k: found[at].get(k) or {} for k in _DETAILS}}
            for row, at in ((r, (r["puuid"], r["match_id"])) for r in games)
            if row.get("has_rich") and at in found]


class Arsenal(NamedTuple):
    """What a player did over ``games`` analysed games, added up."""
    games: int
    rounds: int
    guns: List[Tuple[str, int]]                 # the most kills first
    multikills: Tuple[int, int, int, int]       # rounds with 2, 3, 4 and 5 kills
    clutches: Tuple[Tuple[int, int], ...]       # won and tried, against 1 to 5
    first_kills: int
    first_deaths: int
    plants: int
    defuses: int
    ninjas: int                                 # defused with an enemy alive
    farthest: Optional[float]                   # metres
    earliest: Optional[float]                   # seconds into a round
    dearest: Optional[int]                      # credits of gear lost in one death
    abilities: Optional[float]                  # used a round


def arsenal(games: Sequence[Row]) -> Optional[Arsenal]:
    """``games`` as ``detailed`` gives them."""
    if not games:
        return None
    guns: Counter = Counter()
    for row in games:
        guns.update(row["weapon_kills"])

    def total(*fields):
        return sum(_sum(r, *fields) for r in games)

    def extra(field):
        return [r["extra"][field] for r in games if r["extra"].get(field)]
    rounds = total("rounds_played")
    casts = extra("ability_casts")
    return Arsenal(
        len(games), rounds, sorted(guns.items(), key=lambda gk: (-gk[1], gk[0])),
        tuple(total(f"multikills_{n}k") for n in range(2, 6)),
        tuple((sum(r["clutches_won"].get(f"1v{n}", 0) for r in games),
               sum(r["clutches_attempted"].get(f"1v{n}", 0) for r in games))
              for n in range(1, 6)),
        total("first_bloods"), total("first_deaths"), sum(extra("plants")),
        sum(extra("defuses")), sum(extra("ninja_defuses")),
        max(extra("longest_kill_distance"), default=0) / 100 or None,
        min(extra("fastest_kill_ms"), default=0) / 1000 or None,
        max(extra("most_expensive_death"), default=None),
        sum(casts) / rounds if casts else None)


# ---------------------------------------------------------------------------
# Two players
# ---------------------------------------------------------------------------

class Duel(NamedTuple):
    """One stat of two players."""
    measure: Measure
    values: Tuple[Optional[float], Optional[float]]
    lead: Optional[float]       # standard errors the first is ahead

    @property
    def winner(self) -> Optional[int]:
        """0 or 1, or None when it is too close to call."""
        return None if self.lead is None or abs(self.lead) < NOTABLE else int(self.lead < 0)


VERSUS = ("win", "acs", "kd", "kda", "adr", "hs", "kast", "duel", "mk2", "clutch")


def versus(key: str, games: Sequence[Sequence[Row]]) -> Duel:
    """Over each one's last hundred games that have the stat."""
    measure = MEASURES[key]
    usuals = [coach.usual(_found(measure, own)[-coach.BASELINE_GAMES:]) for own in games]
    values = tuple(u and u.value for u in usuals)
    if any(u is None or u.games < MIN_RECENT for u in usuals):
        return Duel(measure, values, None)
    error = math.sqrt(sum(u.spread ** 2 / u.bottom for u in usuals))
    return Duel(measure, values, (values[0] - values[1]) / error if error else None)


class Together(NamedTuple):
    """The games two players were on the same team."""
    record: Record
    ahead: Tuple[int, int]      # in how many each had the higher score


def together(first: Sequence[Row], second: Sequence[Row]) -> Together:
    others = {r["match_id"]: r for r in second if r.get("team")}
    pairs = [(r, others[r["match_id"]]) for r in first if r["match_id"] in others
             and r.get("team") == others[r["match_id"]]["team"]]
    return Together(record(a for a, _ in pairs), (
        sum(_sum(a, "score") > _sum(b, "score") for a, b in pairs),
        sum(_sum(b, "score") > _sum(a, "score") for a, b in pairs)))


# ---------------------------------------------------------------------------
# Everybody
# ---------------------------------------------------------------------------

BOARD = ("acs", "kd", "kda", "adr", "hs", "win", "kast", "duel", "mk2", "surv", "clutch")


class Place(NamedTuple):
    who: Any
    value: float
    games: int
    note: str                   # the counts behind it


def ranking(measure: Measure, players: Dict[Any, Sequence[Row]]) -> List[Place]:
    """Everyone with enough games, over their last ``RECENT`` that have the
    stat, best first."""
    places = []
    for who, games in players.items():
        recent = [r for r in games if measure.parts(r)][-RECENT:]
        if len(recent) >= MIN_BOARD_GAMES:
            value, _ = _pooled(_found(measure, recent))
            if value is not None:
                places.append(Place(who, value, len(recent), _behind(measure, recent)))
    return sorted(places, key=lambda p: -p.value)


def _behind(measure: Measure, games: Sequence[Row]) -> str:
    counts = _counts(measure.key, games)
    if measure.key not in MEASURES:
        kills = sum(r["weapon_kills"].get(measure.key, 0) for r in games)
        counts = f"{kills:,} kill{'s' * (kills != 1)}"
    if counts and len(games) == RECENT:
        return counts
    return f"{counts} in {len(games)} games" if counts else f"{len(games)} games"


def gun_measure(gun: str) -> Measure:
    """Kills a game with one gun, for ``detailed`` games."""
    return Measure(gun, gun, "kills a game", lambda r: (
        (r["weapon_kills"].get(gun, 0), 1) if "weapon_kills" in r else None), 1)
