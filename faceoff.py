"""A face-off: two to five players next to each other, and who won which stat.

Over the games they all played (``shared``), everyone had the same rounds, so what can be
counted is counted: clutches, multikills and assists. Over games of their own it is a rate,
as on the leaderboard. A stat is won by whoever has the best number as people see it, so two
that look the same are a tie. Nobody can win one that fewer than two players have enough of,
and whoever wins the most stats wins the face-off.

This says who won, not who is better: there is no measure of luck here.

No Discord, database, network or drawing here.
"""

from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from coach import _sum
from player_facts import MEASURES, Measure, Row

MOST = 5                        # players in one
# Which games it is about: those of a night or the one match that they all played, or each
# one's last ones or all of them.
NIGHT, MATCH, LAST, ALWAYS = "n", "m", "20", "all"


def _number(n: float) -> str:
    return f"{n:,.0f}"


def many(n: float, one: str) -> str:
    return f"{_number(n)} {one}{'s' * (n != 1)}"


def _total(rows: Sequence[Row], *fields: str) -> float:
    return sum(_sum(row, *fields) for row in rows)


class Stat(NamedTuple):
    """``behind`` gives the counts a number comes from, with a "|" where they can be broken
    into two lines. ``count`` is what is compared over the same games, and then in front of
    those counts over different ones."""
    key: str
    label: str
    rate: Measure
    behind: Callable[[Sequence[Row]], str]
    enough: float = 0           # of what the rate is a share of, to be compared at all
    known: Callable[[Row], bool] = lambda row: True     # whether a game can say
    count: Optional[Callable[[Row], float]] = None


def _analysed(row: Row) -> bool:
    return bool(row.get("has_rich"))


def _rounds(rows: Sequence[Row]) -> str:
    return many(_total(rows, "rounds_played"), "round")


def _tries(row: Row) -> float:
    return sum((row.get("clutches_attempted") or {}).values())


# In the order of the picture. More is better in every one of them.
STATS: Dict[str, Stat] = {stat.key: stat for stat in (
    Stat("acs", "ACS", MEASURES["acs"],
         lambda rows: f"in {_rounds(rows)}"),
    Stat("kd", "K/D", MEASURES["kd"],
         lambda rows: f"{many(_total(rows, 'kills'), 'kill')},| "
                      f"{many(_total(rows, 'deaths'), 'death')}"),
    Stat("adr", "Damage", MEASURES["adr"],
         lambda rows: f"{_number(_total(rows, 'damage_made'))} in| {_rounds(rows)}"),
    Stat("hs", "Headshots", MEASURES["hs"],
         lambda rows: f"{_number(_total(rows, 'headshots'))} of "
                      f"{_number(_total(rows, 'headshots', 'bodyshots', 'legshots'))}| hits",
         enough=10),
    Stat("kast", "KAST", MEASURES["kast"],
         lambda rows: f"{_number(_total(rows, 'kast_rounds'))} of "
                      f"{_number(_total(rows, 'rounds_played'))}| useful rounds",
         known=_analysed),
    Stat("duel", "First duels", MEASURES["duel"],
         lambda rows: f"{many(_total(rows, 'first_bloods'), 'first kill')},| "
                      f"{many(_total(rows, 'first_deaths'), 'first death')}",
         enough=3, known=_analysed),
    Stat("multi", "Multikills", MEASURES["mk2"], lambda rows: f"in| {_rounds(rows)}",
         known=_analysed, count=lambda row: _sum(row, *(f"multikills_{n}k" for n in range(2, 6)))),
    Stat("clutch", "Clutches", MEASURES["clutch"],
         lambda rows: f"of| {many(sum(map(_tries, rows)), 'chance')}", enough=10,
         known=lambda row: "clutches_won" in row,
         count=lambda row: sum((row.get("clutches_won") or {}).values())),
    Stat("assists", "Assists", Measure("assists", "Assists", "kills they helped with",
                                       lambda row: (_sum(row, "assists"), 1), 1),
         lambda rows: f"in| {many(len(rows), 'game')}", count=lambda row: _sum(row, "assists")),
)}


class Side(NamedTuple):
    """One player's in a stat."""
    value: Optional[float]      # the way it is shown, or None without enough to go by
    text: str
    behind: str


class Bout(NamedTuple):
    """One stat of all the players, in their order."""
    stat: Stat
    sides: Tuple[Side, ...]

    @property
    def values(self) -> Tuple[Optional[float], ...]:
        return tuple(side.value for side in self.sides)


NOTHING = Side(None, "-", "too few to tell")


def _rated(stat: Stat, rows: Sequence[Row]) -> Side:
    found = [parts for parts in map(stat.rate.parts, rows) if parts]
    top, bottom = (sum(part) for part in zip(*found)) if found else (0, 0)
    if not found or bottom < stat.enough:
        return NOTHING
    value = round(top / (bottom or 1), stat.rate.decimals)      # nobody died in any
    behind = stat.behind(rows)
    if stat.count:
        behind = f"{_number(sum(map(stat.count, rows)))} {behind}"
    return Side(value, stat.rate.text(value), behind)


def _counted(stat: Stat, rows: Sequence[Row]) -> Side:
    value = sum(map(stat.count, rows))
    return Side(value, _number(value), stat.behind(rows))


def bout(key: str, games: Sequence[Sequence[Row]], shared: bool) -> Optional[Bout]:
    """One stat over each player's games, or None when there is nothing to compare. If the
    games are ``shared``, everyone's are the same matches in the same order."""
    stat = STATS[key]
    if shared:
        # A match that can't say it about everyone would only count for some.
        kept = [match for match in zip(*games) if all(map(stat.known, match))]
        games = list(zip(*kept)) or [()] * len(games)
    else:
        games = [[row for row in own if stat.known(row)] for own in games]
    counted = shared and stat.count
    sides = tuple((_counted if counted else _rated)(stat, rows) for rows in games)
    if counted and not any(side.value for side in sides):
        return None             # nobody did it
    return Bout(stat, sides) if sum(side.value is not None for side in sides) > 1 else None


def bouts(games: Sequence[Sequence[Row]], shared: bool) -> List[Bout]:
    """Every stat that can be compared."""
    return [found for found in (bout(key, games, shared) for key in STATS) if found]


def places(values: Sequence[Optional[float]]) -> List[int]:
    """1 for the best. Equals share a place, and whoever has no number comes last."""
    known = [-1 if value is None else value for value in values]
    return [1 + sum(other > own for other in known) for own in known]


def winner(values: Sequence[Optional[float]]) -> Optional[int]:
    """Which one is the best, or None for a tie."""
    first = [k for k, place in enumerate(places(values)) if place == 1]
    return first[0] if len(first) == 1 else None


def wins(found: Sequence[Bout], players: int) -> List[int]:
    """How many of the stats each player won."""
    won = [winner(one.values) for one in found]
    return [won.count(k) for k in range(players)]
