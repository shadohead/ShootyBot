"""Where a player keeps dying on a map, and where they get their kills. Pure.

Everybody dies most where most fights are, so a pile of deaths alone says
nothing. A habit is a place where a player dies clearly more often than everybody
else does on the same map and side, and clearly more often than they win a fight
there. Their own spot is the same the other way round. Everybody else means every
saved game on the map, also those without this player: what is found that way comes
back more often than next to the few people they met (``docs/coaching-design.md``).

Hundreds of places are looked at, so the most striking one always looks like
something. What luck does is known, though: a made-up player, put together from
single games of the others at random, has no habits. A place only counts when
hardly any of those has one as striking, which also raises the bar by itself while
there are few games.

Checked on saved matches: what is found in some of a player's games is there in
their other ones too, at about one and a half times what others have. How many of
the fights in a place they win is not. That is luck, so nothing here says that
somebody is good or bad in a place, only how often it happens there.
"""

import heapq
import math
from collections import Counter
from typing import (Any, Collection, Dict, FrozenSet, Iterable, List, NamedTuple, Optional,
                    Sequence, Tuple)

from coach_moments import NEAR
from replay_ground import CELL, Ground
from round_replay import SPIKE_MS, _trade_of, nearest_teammate

GAMES = 30                      # the newest ones count; people change
ENOUGH = 10                     # with fewer, too much of what is found is gone again later
REACH = 8.0                     # metres on foot from the middle of a place to its edge
LEAST = 5                       # deaths in a place, or kills from it
SPREAD = 1 / 3                  # of the games have one, so that a bad day is no habit
CLEARLY = 1.5                   # times as many deaths as kills, or the other way round
LATELY = 5                      # games; a habit that isn't in them has ended
MADE_UP = 400                   # players made up of other people's games
LUCK = .025                     # of those may have a place as striking
_DOUBT = 5.0                    # fights: how far a few of them move a rate
_APART = 3                      # cells between the places that are looked at

Point = Tuple[float, float]
Cell = Tuple[int, int]
SIDES = ("atk", "def")


class Fight(NamedTuple):
    """Somebody killed an enemy. Places are in the pixels of the map's art."""
    match: str
    round: int
    t: int
    victim: str
    killer: str
    side: str                   # of the victim
    at: Point
    shot_from: Point
    weapon: Optional[str]
    alone: bool                 # no teammate of the victim was close by
    traded: bool
    won: bool                   # the round, by the victim's team


class Spot(NamedTuple):
    """A place where something happens to a player more than to others."""
    name: str                   # as players call it
    side: str                   # what the player was on
    middle: Point
    cells: FrozenSet[Cell]
    deaths: Tuple[Fight, ...]
    kills: Tuple[Fight, ...]
    usual: float                # deaths, or kills in one's own spot, of somebody else in as many rounds


class Found(NamedTuple):
    matches: Tuple[str, ...]    # that were looked at, oldest first
    agent: str = ""             # whom they mostly played
    habit: Optional[Spot] = None
    own: Optional[Spot] = None


class _Row(NamedTuple):
    """One player in one game."""
    puuid: str
    agent: str
    match: str
    rounds: Dict[str, int]      # by side


def _around(ground: Ground, middle: Cell) -> FrozenSet[Cell]:
    """What can be reached on foot from there within ``REACH``: a place never goes
    through a wall."""
    step = CELL / ground.metre
    best, queue = {middle: 0.0}, [(0.0, middle)]
    while queue:
        gone, (x, y) = heapq.heappop(queue)
        if gone > best[x, y]:
            continue
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                there = (x + i, y + j)
                if there not in ground.walk or (x + i, y) not in ground.walk \
                        or (x, y + j) not in ground.walk:
                    continue
                far = gone + math.hypot(i, j) * step
                if far <= REACH and far < best.get(there, math.inf):
                    best[there] = far
                    heapq.heappush(queue, (far, there))
    return frozenset(best)


def _fights(match: str, replay: Dict[str, Any], ground: Ground) -> Iterable[Fight]:
    """The kills of a match that were still about the round."""
    puuids = [p[0] for p in replay["players"]]
    team = [p[2] for p in replay["players"]]
    for number, played in enumerate(replay["rounds"], 1):
        if not played["timed"] or not played["atk"]:
            continue
        events = played["e"]
        at = {kind: next((e["t"] for e in events if e["k"] == kind), None)
              for kind in ("plant", "defuse")}
        end = (at["defuse"] if at["defuse"] is not None else
               at["plant"] + SPIKE_MS if at["plant"] is not None else math.inf)
        real = [e["k"] == "kill" and e["a"] is not None and team[e["a"]] != team[e["v"]]
                for e in events]
        traded = {_trade_of(events, i, team) for i, e in enumerate(events) if real[i]}
        for i, e in enumerate(events):
            shooter = next((p for p in e["p"] if real[i] and p[0] == e["a"]), None)
            if shooter is None or "at" not in e or e["t"] > end:
                continue
            closest = nearest_teammate(e, e["v"], team)
            yield Fight(match, number, e["t"], puuids[e["v"]], puuids[e["a"]],
                        "atk" if team[e["v"]] == played["atk"] else "def",
                        ground.place(*e["at"]), ground.place(*shooter[1:3]), e.get("w"),
                        closest is None or closest[1] > NEAR, i in traded,
                        played["win"] == team[e["v"]])


def _rounds(replay: Dict[str, Any], team: str) -> Dict[str, int]:
    attacked = [r["atk"] == team for r in replay["rounds"] if r["timed"] and r["atk"]]
    return {"atk": sum(attacked), "def": len(attacked) - sum(attacked)}


def _other(side: str) -> str:
    return SIDES[side == "atk"]


class Battles:
    """All saved games on one map, oldest first, as who fought where. ``callouts``
    are the names of its places."""

    def __init__(self, replays: Sequence[Tuple[str, Dict[str, Any]]], ground: Ground,
                 callouts: Sequence[Dict[str, Any]]) -> None:
        import numpy as np
        self.ground = ground
        self.names = [(f"{c['superRegionName']} {c['regionName']}".replace(" Side", ""),
                       ground.place(c["location"]["x"], c["location"]["y"])) for c in callouts]
        middles = sorted(c for c in ground.walk if c[0] % _APART == 0 and c[1] % _APART == 0)
        self.places = [_around(ground, c) for c in middles]
        within: Dict[Cell, List[int]] = {}
        for i, cells in enumerate(self.places):
            for cell in cells:
                within.setdefault(cell, []).append(i)

        self.rows: List[_Row] = []
        self.fights: List[Fight] = []
        for match, replay in replays:
            self.rows += [_Row(p[0], p[1] or "", match, _rounds(replay, p[2])) for p in replay["players"]]
            self.fights += _fights(match, replay, ground)
        index = {(row.puuid, row.match): i for i, row in enumerate(self.rows)}
        size = len(self.rows), len(self.places)
        self._deaths = {side: np.zeros(size, np.int16) for side in SIDES}
        self._kills = {side: np.zeros(size, np.int16) for side in SIDES}
        self._played = {side: np.array([row.rounds[side] for row in self.rows])
                        for side in SIDES}
        for f in self.fights:
            self._deaths[f.side][index[f.victim, f.match], within.get(self._cell(f.at), [])] += 1
            self._kills[_other(f.side)][index[f.killer, f.match],
                                        within.get(self._cell(f.shot_from), [])] += 1

    @staticmethod
    def _cell(at: Point) -> Cell:
        return int(at[0] // CELL), int(at[1] // CELL)

    def named(self, places: Iterable[Point]) -> Tuple[str, int]:
        """What players call where most of these are, and how many are there."""
        return Counter(min(self.names, key=lambda name: math.dist(name[1], at))[0]
                       for at in places).most_common(1)[0]

    def _most_striking(self, rows, others, good: bool, sides: Sequence[str], apart=None,
                       made_up: bool = False):
        """(how striking, side, place) of the place with the most fights over what
        others have there, among those where this player mostly dies, or with
        ``good`` mostly kills. A ``made_up`` player's games are some of the others'."""
        import numpy as np
        best = (0.0, "", -1)
        for side in sides:
            deaths, kills = self._deaths[side], self._kills[side]
            died, killed = deaths[rows].sum(0), kills[rows].sum(0)
            many, few, per_game = ((killed, died, kills) if good else (died, killed, deaths))
            fights, rounds = died + killed, self._played[side][rows].sum()
            inside = (fights, rounds) if made_up else (0, 0)
            usual = (others.fights[side] - inside[0]) * rounds / max(others.rounds[side] - inside[1], 1)
            fits = ((many >= LEAST) & (many >= CLEARLY * few)
                    & ((per_game[rows] > 0).sum(0) >= SPREAD * len(rows)) & (fights > usual))
            if apart is not None:
                fits &= apart
            # How much better the fights go with a rate of this player's own than with
            # the usual one, held back by what a handful of them can say.
            gain = np.where(fits, (fights + _DOUBT) * np.log((fights + _DOUBT) / (usual + _DOUBT))
                            - (fights - usual), 0)
            i = int(gain.argmax())
            if gain[i] > best[0]:
                best = float(gain[i]), side, i
        return best

    def _spot(self, mine, puuids, others, good: bool, sides: Sequence[str] = SIDES,
              away_from: Optional[Spot] = None) -> Optional[Spot]:
        import numpy as np
        apart = (None if away_from is None else
                 np.array([away_from.cells.isdisjoint(cells) for cells in self.places]))
        striking, side, i = self._most_striking(mine, others, good, sides, apart)
        if not striking:
            return None
        # The same people make the same made-up players, so an answer stays the same.
        draw = np.random.default_rng(len(others.rows))
        lucky = sum(self._most_striking(draw.choice(others.rows, len(mine), replace=False),
                                        others, good, sides, made_up=True)[0] >= striking
                    for _ in range(MADE_UP))
        if lucky > LUCK * MADE_UP:
            return None
        played = {self.rows[n].match for n in mine}
        cells = self.places[i]
        deaths = tuple(f for f in self.fights if f.match in played and f.victim in puuids
                       and f.side == side and self._cell(f.at) in cells)
        kills = tuple(f for f in self.fights if f.match in played and f.killer in puuids
                      and f.side != side and self._cell(f.shot_from) in cells)
        lately = {self.rows[n].match for n in mine[-LATELY:]}
        if not any(f.match in lately for f in (kills if good else deaths)):
            return None
        usual = (others.kills if good else others.deaths)[side][i]
        share = self._played[side][mine].sum() / others.rounds[side]
        name, _ = self.named([f.shot_from for f in kills] if good else [f.at for f in deaths])
        x, y = (sum(axis) / len(cells) + .5 for axis in zip(*cells))
        return Spot(name, side, (x * CELL, y * CELL), cells, deaths, kills, float(usual * share))

    def of(self, puuids: Collection[str]) -> Found:
        """What stands out about whoever has these accounts."""
        import numpy as np
        mine = [i for i, row in enumerate(self.rows) if row.puuid in puuids][-GAMES:]
        rest = [i for i, row in enumerate(self.rows) if row.puuid not in puuids]
        matches = tuple(self.rows[i].match for i in mine)
        agent = Counter(self.rows[i].agent for i in mine).most_common(1)[0][0] if mine else ""
        if len(mine) < ENOUGH or len(rest) <= len(mine):
            return Found(matches, agent)
        others = _Others(np.array(rest), self._deaths, self._kills, self._played)
        habit = self._spot(mine, puuids, others, good=False)
        # Attack and defense are never mixed, so both are about the same one.
        own = self._spot(mine, puuids, others, True, (habit.side,) if habit else SIDES, habit)
        return Found(matches, agent, habit, own)


class _Others:
    """What everybody else did on the map, in every saved game."""

    def __init__(self, rows, deaths, kills, played) -> None:
        self.rows = rows
        self.deaths = {side: deaths[side][rows].sum(0) for side in SIDES}
        self.kills = {side: kills[side][rows].sum(0) for side in SIDES}
        self.fights = {side: self.deaths[side] + self.kills[side] for side in SIDES}
        self.rounds = {side: int(played[side][rows].sum()) for side in SIDES}
