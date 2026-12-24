"""How a squad plays a map, set against how everybody does: where to plant, where to
fight and where to be careful, on each side.

Everybody's numbers rest on millions of rounds (``vstats``) and ours on a few
hundred. So a sentence that says we are different needs a difference that luck rarely
makes (``APART``), counted with the extra luck of whole games that go well or badly.
Most of the time nothing is that far off. The other lines claim nothing about us:
they are what everybody's games say, and where ours took place.

Early means the first ten seconds, as in the heat maps of ``vstats``. On those one
can see from where a side wins its early fights, and in our own games these spots
held up as well. Winning the first fight is worth the same wherever it is, as far as
400 games can tell. So the place to fight is where fights are won, and nothing is said
about places that win rounds.

No I/O here. Places are in the pixels of a map's art, as in ``map_scene``.
"""

import math
from collections import Counter
from typing import (AbstractSet, Any, Callable, Dict, FrozenSet, Iterable, List, NamedTuple,
                    Optional, Sequence, Set, Tuple)

from round_replay import on_map

EARLY_MS = 10_000
APART = 2.8                     # standard errors from everybody's number to call it different
# Rounds of one game go together. Measured on our games: how much more a number
# varies than if every round were tossed on its own.
ROUNDS_VARY, PLANTS_VARY = 1.5, 1.2
MIN_PLANTS = 30                 # of ours, before they are compared
MIN_OWN = 10                    # before our number is worth a mention
BETTER = .03                    # more wins, from which on it matters where the spike goes down
MIN_SPOT = .05                  # of a site's plants are on a spot, for it to be an option
AROUND = 250                    # units of the game from the middle of a spot, a few steps
MIN_FALLS, HERE = 5, .15        # early deaths in one place, and their share, to point it out
FROM = 1 / 3                    # of them shot from the same place
LINES = 3
MIN_PICKED = .05                # of the teams have an agent, before their wins are worth a mention

ATTACK, DEFENSE = "attack", "defense"
PLANT, FIGHT, CAREFUL = "plant", "fight", "careful"
Spot = Tuple[float, float]
Cell = Tuple[int, int]


# ---------------------------------------------------------------------------
# Places
# ---------------------------------------------------------------------------

class Places:
    """The callouts of a map, and what is closest to which. ``place`` turns the game's
    units into the pixels of the art. ``spots`` are the usual ones to plant on, such as
    "A0", in the game's units."""

    def __init__(self, callouts: Iterable[Dict[str, Any]], place: Callable[[float, float], Spot],
                 spots: Dict[str, Sequence[float]] = {}) -> None:
        self.place = place
        self._names = []
        self.sites: Dict[str, Spot] = {}
        for c in callouts:
            area, name = c["superRegionName"], c["regionName"]
            at = place(c["location"]["x"], c["location"]["y"])
            self._names.append((area if name in (area, "") else
                                f"{area} {name}".replace(" Side ", " "), at))
            if name == "Site":
                self.sites[area] = at
        self.around = math.dist(place(0, 0), place(AROUND, 0))
        self.spots = {name: place(*at) for name, at in spots.items()}
        if any(self.site(at) != name[0] for name, at in self.spots.items()):
            self.spots = {}             # they are of another map, or of an old one

    def name(self, at: Spot) -> str:
        """What a spot is called, such as "B Main"."""
        return min(self._names, key=lambda known: math.dist(known[1], at))[0]

    def site(self, at: Spot) -> str:
        """The site a spike went down on."""
        return min(self.sites, key=lambda site: math.dist(self.sites[site], at), default="")

    def spot(self, at: Spot) -> Optional[str]:
        """The usual spot it went down on, if it was one."""
        near = min(self.spots, key=lambda spot: math.dist(self.spots[spot], at), default=None)
        return near if near and math.dist(self.spots[near], at) <= self.around else None

    def cells(self, name: str, walk: AbstractSet[Cell], size: int,
              inside: Iterable[Spot] = ()) -> FrozenSet[Cell]:
        """The floor of a place, from the cells one can ``walk`` on, ``size`` pixels
        large. What is on the other side of a wall isn't part of it, unless one of the
        spots that are ``inside`` is there."""
        def cell(at):
            return int(at[0] // size), int(at[1] // size)
        found: Set[Cell] = set()
        to_do = [cell(at) for at in (*inside, *(at for known, at in self._names if known == name))]
        while to_do:
            x, y = here = to_do.pop()
            if (here in walk and here not in found
                    and self.name(((x + .5) * size, (y + .5) * size)) == name):
                found.add(here)
                to_do += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
        return frozenset(found)


# ---------------------------------------------------------------------------
# What we did
# ---------------------------------------------------------------------------

class Fall(NamedTuple):
    """One of us who died early in a round."""
    place: str
    at: Spot
    shot: Optional[Spot]        # where the shot came from
    source: Optional[str]       # and what that is called


class Fight(NamedTuple):
    """An early one, seen from one side."""
    place: str                  # where they stood
    at: Spot
    won: bool


class Plant(NamedTuple):
    site: str
    at: Spot
    spot: Optional[str]
    won: bool                   # by us, whoever planted
    round: int


class Half(NamedTuple):
    """One side of the map, over all the games."""
    rounds: int = 0
    won: int = 0
    plants: Tuple[Plant, ...] = ()      # ours on attack, theirs on defense
    falls: Tuple[Fall, ...] = ()

    def planted(self, site: str) -> Tuple[int, int]:
        """How often the spike went down there, and how many of those rounds we won."""
        here = [plant.won for plant in self.plants if plant.site == site]
        return len(here), sum(here)


class Ours(NamedTuple):
    games: int
    won: int
    halves: Dict[str, Half]
    fights: Dict[str, Tuple[Fight, ...]]    # by side, of whoever played it in our games
    agents: Tuple[Tuple[str, int], ...]     # and in how many of the games, most first


def _teams(replay: Dict[str, Any], squad: FrozenSet[str]) -> Tuple[List[str], str]:
    teams = [p[2] for p in replay["players"]]
    return teams, Counter(p[2] for p in replay["players"] if p[0] in squad).most_common(1)[0][0]


def games(replays: Iterable[Dict[str, Any]], squad: Iterable[str], places: Places) -> Ours:
    """What ``squad``, by PUUID, did in these games on one map. They were in all of them."""
    squad = frozenset(squad)
    played = won = 0
    rounds, wins, agents = Counter(), Counter(), Counter()
    plants: Dict[str, List[Plant]] = {ATTACK: [], DEFENSE: []}
    falls: Dict[str, List[Fall]] = {ATTACK: [], DEFENSE: []}
    fights: Dict[str, List[Fight]] = {ATTACK: [], DEFENSE: []}
    for replay in replays:
        teams, team = _teams(replay, squad)
        score = replay["score"]
        played += 1
        won += all(score[team] > theirs for other, theirs in score.items() if other != team)
        us = {i for i, p in enumerate(replay["players"]) if p[0] in squad and p[2] == team}
        agents.update({replay["players"][i][1] for i in us})
        for number, rnd in enumerate(replay["rounds"], 1):
            if rnd["atk"] not in teams or rnd["win"] not in teams:
                continue
            side, ours = ATTACK if rnd["atk"] == team else DEFENSE, rnd["win"] == team
            rounds[side] += 1
            wins[side] += ours
            for event in rnd["e"]:
                if not event.get("at") or not on_map(*event["at"]):
                    continue
                at = places.place(*event["at"])
                if event["k"] == "plant" and places.sites:
                    plants[side].append(Plant(places.site(at), at, places.spot(at), ours, number))
                if (event["k"] != "kill" or event["a"] is None or not rnd["timed"]
                        or event["t"] > EARLY_MS or teams[event["a"]] == teams[event["v"]]):
                    continue
                shot = next((places.place(*p[1:3]) for p in event["p"]
                             if p[0] == event["a"] and on_map(*p[1:3])), None)
                attacked = teams[event["v"]] == rnd["atk"]
                fell, killed = (ATTACK, DEFENSE) if attacked else (DEFENSE, ATTACK)
                fights[fell].append(Fight(places.name(at), at, False))
                if shot:
                    fights[killed].append(Fight(places.name(shot), shot, True))
                if event["v"] in us:
                    falls[side].append(Fall(places.name(at), at, shot, shot and places.name(shot)))
    return Ours(played, won, {side: Half(rounds[side], wins[side], tuple(plants[side]),
                                         tuple(falls[side])) for side in (ATTACK, DEFENSE)},
                {side: tuple(found) for side, found in fights.items()},
                tuple(sorted(agents.items(), key=lambda a: (-a[1], a[0]))))


# ---------------------------------------------------------------------------
# What to say
# ---------------------------------------------------------------------------

class Hold(NamedTuple):
    """A spot from which everybody wins more early fights than they lose."""
    place: str
    at: Spot                            # its middle
    spots: Tuple[Spot, ...]             # all of it, in squares of this ``size``
    size: float

    def has(self, at: Spot) -> bool:
        return any(max(abs(at[0] - x), abs(at[1] - y)) <= self.size / 2 for x, y in self.spots)


class Everybody(NamedTuple):
    """The same map in everybody's games at our rank. Empty where nothing is known."""
    attack: Optional[float] = None                  # rounds attackers win
    # By site: share, rounds won after it, and the same for each of its usual spots
    plants: Dict[str, Sequence[Any]] = {}
    holds: Dict[str, Sequence[Hold]] = {}           # by side, the best first
    hottest: Dict[str, str] = {}                    # by side: where the most die early
    agents: Dict[str, Sequence[float]] = {}         # by name: games won, and teams they are in


class Line(NamedTuple):
    """One thing to do, and one or two short facts behind it."""
    kind: str
    side: str
    title: str
    words: Tuple[str, ...]
    place: Optional[str] = None         # the area it is about
    at: Optional[Spot] = None           # or the very spot
    everybody: bool = True              # their numbers are in it


def percent(share: float) -> str:
    return f"{100 * share:.0f}%"


def _plant(ours: Ours, everybody: Everybody, places: Places) -> Optional[Line]:
    """The spot where a plant is won the most, if one is better than the rest of its
    site. Otherwise the better site, and the spot everybody uses there."""
    planted, better = ours.halves[ATTACK].plants, []
    for site, (_, after, spots) in everybody.plants.items():
        for number, (share, won) in spots.items():
            rest = (after - share * won) / (1 - share) if share < 1 else won
            if share >= MIN_SPOT and won - rest >= BETTER and site + number in places.spots:
                better.append((won, rest, site, site + number))
    if better:
        won, rest, site, spot = max(better)
        there = [plant.spot == spot for plant in planted if plant.site == site]
        words = (f"{percent(won)} won, rest of {site} {percent(rest)}",)
        if len(there) >= MIN_OWN:
            words += (f"{sum(there)} of your {len(there)} {site} plants",)
        return Line(PLANT, ATTACK, f"Plant {site} here", words, at=places.spots[spot])

    if len(everybody.plants) > 1:
        ranked = sorted(everybody.plants, key=lambda site: -everybody.plants[site][1])
        (site, second), (_, after, spots) = ranked[:2], everybody.plants[ranked[0]]
        other = everybody.plants[second][1]
        number = max(spots, key=lambda number: spots[number][0], default="")
        if after - other >= BETTER and site + number in places.spots:
            return Line(PLANT, ATTACK, f"Plant {site} if you can",
                        (f"{percent(after)} won, {second} {percent(other)}",
                         f"{percent(spots[number][0])} of {site} plants are here"),
                        at=places.spots[site + number])

    around = [[other.won for other in planted if math.dist(plant.at, other.at) <= places.around]
              for plant in planted]
    if around:
        most = max(range(len(around)), key=lambda k: len(around[k]))
        if len(around[most]) >= MIN_OWN:
            return Line(PLANT, ATTACK, "You plant here the most",
                        (f"{len(around[most])} of your {len(planted)} plants",
                         f"{sum(around[most])} of them won"), at=planted[most].at, everybody=False)
    return None


def _careful(ours: Ours, everybody: Everybody, side: str) -> Optional[Line]:
    """Where we die early, or where everybody does as long as we hardly played."""
    falls, hottest = ours.halves[side].falls, everybody.hottest.get(side)
    if falls:
        place, count = Counter(fall.place for fall in falls).most_common(1)[0]
        if count >= MIN_FALLS and count >= HERE * len(falls):
            words, usual = (f"{count} of {len(falls)} early deaths",), False
            source, shots = Counter(fall.source for fall in falls
                                    if fall.place == place).most_common(1)[0]
            if source and source != place and shots >= FROM * count:
                words += (f"{shots} shot from {source}",)
            elif place == hottest:
                words, usual = words + ("Most people die there too",), True
            return Line(CAREFUL, side, f"Careful in {place}", words, place, everybody=usual)
    if hottest and len(falls) < MIN_FALLS / HERE:
        return Line(CAREFUL, side, f"Careful in {hottest}", ("Most early deaths are there",), hottest)
    return None


def _fight(ours: Ours, everybody: Everybody, side: str, avoid: Optional[str]) -> Optional[Line]:
    """The best spot to take an early fight from, unless our own games speak against
    it. Without one, where most of the early fights are."""
    fights = ours.fights[side]
    for hold in everybody.holds.get(side, ()):
        there = [fight.won for fight in fights if hold.has(fight.at)]
        if hold.place != avoid and not (len(there) >= MIN_OWN and 2 * sum(there) < len(there)):
            words = ("Most fights there are won",)
            if len(there) >= MIN_OWN:
                words += (f"{sum(there)} of {len(there)} in your games",)
            title = f"{'Fight from' if side == ATTACK else 'Hold'} {hold.place}"
            return Line(FIGHT, side, title, words, hold.place, hold.at)
    if fights and side not in everybody.holds:
        place, count = Counter(fight.place for fight in fights).most_common(1)[0]
        if count >= MIN_OWN and place != avoid:
            return Line(FIGHT, side, f"Early fights in {place}",
                        (f"{count} of {len(fights)} in your games",), place, everybody=False)
    return None


def plan(ours: Ours, everybody: Everybody, places: Places, side: str) -> List[Line]:
    """What to do on one side: where to plant, where to fight, and where to be careful."""
    careful = _careful(ours, everybody, side)
    return list(filter(None, (
        _plant(ours, everybody, places) if side == ATTACK else None,
        _fight(ours, everybody, side, careful and careful.place), careful)))


def brief(ours: Ours, everybody: Everybody, places: Places) -> List[Line]:
    """The three things to know while a game loads: where to plant and what to watch out
    for on the way there, and from where to defend. Others stand in for a missing one."""
    first = (PLANT, ATTACK), (CAREFUL, ATTACK), (FIGHT, DEFENSE), (FIGHT, ATTACK), (CAREFUL, DEFENSE)
    found = {(line.kind, line.side): line for side in (ATTACK, DEFENSE)
             for line in plan(ours, everybody, places, side)}
    chosen = [key for key in first if key in found][:LINES]
    return [line for key, line in found.items() if key in chosen]


def apart(k: int, n: int, usual: float, vary: float = 1) -> float:
    """How far ``k`` of ``n`` is from everybody's share, in standard errors."""
    return (k / n - usual) / math.sqrt(vary * usual * (1 - usual) / n)


def different(ours: Ours, everybody: Everybody) -> List[str]:
    """What we really do differently or better or worse, the clearest first."""
    found: List[Tuple[float, str]] = []

    def compare(k: int, n: int, least: int, usual: float, vary: float, words: str) -> None:
        if n >= least and abs(apart(k, n, usual, vary)) >= APART:
            found.append((abs(apart(k, n, usual, vary)),
                          words.format(percent(k / n), n) + f", everyone {percent(usual)}"))

    if everybody.attack:
        for side, usual in ((ATTACK, everybody.attack), (DEFENSE, 1 - everybody.attack)):
            half = ours.halves[side]
            compare(half.won, half.rounds, MIN_PLANTS, usual, ROUNDS_VARY,
                    f"You win {{}} of {{}} rounds on {side}")
    attack, defense = ours.halves[ATTACK], ours.halves[DEFENSE]
    for site, (share, after, _) in everybody.plants.items():
        n, won = attack.planted(site)
        if n > share * len(attack.plants):      # fewer on a site are more on another
            compare(n, len(attack.plants), MIN_PLANTS, share, 1,
                    f"{{}} of your {{}} plants are on {site}")
        compare(won, n, MIN_PLANTS, after, PLANTS_VARY, f"You win {{}} of your {{}} {site} plants")
        n, won = defense.planted(site)
        if n > share * len(defense.plants):
            compare(n, len(defense.plants), MIN_PLANTS, share, 1,
                    f"{{}} of the {{}} plants against you are on {site}")
        compare(won, n, MIN_PLANTS, 1 - after, PLANTS_VARY, f"You win back {{}} of {{}} {site} plants")
    return [words for _, words in sorted(found, key=lambda f: -f[0])]


def picks(everybody: Everybody, count: int = 3) -> List[str]:
    """The agents who win the most there, of those who are played."""
    known = {name: wins for name, (wins, teams) in everybody.agents.items() if teams >= MIN_PICKED}
    return sorted(known, key=lambda name: (-known[name], name))[:count]
