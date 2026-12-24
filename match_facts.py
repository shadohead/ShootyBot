"""What one match says about everyone in it: numbers, duels, trades and awards.

Everything comes from the saved replay (``round_replay.build``), so it is the
same for a match that just ended and for one from months ago whose full payload
is long gone. The match card and the match page both read it from here, so
their numbers can't differ.

A number that can't be known is None, never 0: a round whose kills have no
times has no events, and then nothing that needs every round is counted.

No Discord, network, database or drawing here.
"""

import math
from collections import Counter
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from round_replay import (OFF_MAP, ROUND_MS, SPIKE, SPIKE_MS, SWING_LEAD, TRADE_WINDOW_MS,
                          UNITS_PER_METRE, _alive_after_each, _trade_of)

MULTIKILL = 3                   # kills in a round, as tracker.gg counts them
RICHER = 5_000                  # credits of gear a whole team has more than the other
NEXT_TO = 8                     # metres between two players who are next to each other

Spot = Tuple[float, float]


class Kill(NamedTuple):
    """One player killing an enemy."""
    round: int                  # from 1
    t: int
    killer: int
    victim: int
    weapon: Optional[str]       # None for an ability
    helpers: Tuple[int, ...]    # official assists
    avenged: Optional[int]      # the teammate this kill traded
    metres: Optional[float]     # between the two, as a straight line
    planted: bool               # the spike was down
    opening: bool               # the round's first kill
    hits: Optional[Tuple[int, int, int]]    # to the head, body and legs, over the round
    spot: Optional[Spot]        # where the killer stood, if that is on the map
    arena: bool                 # inside Iso's ultimate
    dead: bool                  # the killer had died before
    left: int                   # of the killer's team, still standing


class Death(NamedTuple):
    round: int
    victim: int
    killer: Optional[int]       # None unless an enemy did it
    traded: bool
    tradeable: bool             # a teammate was alive to trade it, before the round was over
    spike: bool                 # in the explosion, which the scoreboard doesn't count
    spot: Optional[Spot]        # where, if that is on the map
    near: Tuple[Tuple[float, int], ...]     # metres to each living teammate, nearest first


class Handled(NamedTuple):
    """A plant or a defuse."""
    round: int
    kind: str                   # "plant" or "defuse"
    player: int
    left: int                   # ms until time was up, or until the spike went off


class Line(NamedTuple):
    """One player's scoreboard line."""
    kills: Optional[int]
    deaths: Optional[int]
    assists: Optional[int]
    acs: Optional[int]
    adr: Optional[int]
    hs: Optional[int]           # share of hits, in %
    kast: Optional[int]         # share of rounds, in %
    first_kills: Optional[int]
    first_deaths: Optional[int]
    multikills: Optional[int]


class Stand(NamedTuple):
    """Being the last one alive against ``size`` enemies."""
    round: int
    player: int
    size: int
    won: bool


def _on_map(at) -> Optional[Spot]:
    """The place, unless it is in Iso's arena, which is nowhere near the map."""
    return tuple(at) if at and max(map(abs, at)) < OFF_MAP else None


def metres(a: Spot, b: Spot) -> float:
    """In a straight line that ignores walls and height."""
    return math.dist(a, b) / UNITS_PER_METRE


def _near(death: Dict[str, Any], team: List[str]) -> Tuple[Tuple[float, int], ...]:
    at = _on_map(death.get("at"))
    return tuple(sorted(
        (metres(at, (x, y)), p) for p, x, y, *_ in death["p"]
        if p != death["v"] and team[p] == team[death["v"]] and _on_map((x, y)))) if at else ()


class Facts:
    """Everything counted once, for every player by their index in the replay."""

    def __init__(self, replay: Dict[str, Any]) -> None:
        self.replay = replay
        self.team = [p[2] for p in replay["players"]]
        self.agent = [p[1] or "Unknown" for p in replay["players"]]
        self.rounds = len(replay["rounds"])
        # Whether what happened in every single round is known.
        self.complete = bool(self.rounds) and all(r["timed"] for r in replay["rounds"])
        self.totals = replay.get("totals") or [None] * len(self.team)
        self.kills: List[Kill] = []
        self.deaths: List[Death] = []
        self.stands: List[Stand] = []
        self.assists: Counter = Counter()
        self.plants: Counter = Counter()
        self.defuses: Counter = Counter()
        self.ninjas: Counter = Counter()        # defuses with an enemy still alive
        self.useful: Counter = Counter()        # rounds that count for KAST
        self.survived: Counter = Counter()
        self.handled: List[Handled] = []
        self.betrayed: List[Tuple[int, int]] = []   # who killed which teammate
        # Per round, how many of each team were standing after everything that
        # happened until it was decided, and how many players up each team got.
        self.heads: Dict[int, List[Counter]] = {}
        self.ahead: Dict[int, Dict[str, int]] = {}
        for number, rnd in enumerate(replay["rounds"], 1):
            if rnd["timed"]:
                self._read(number, rnd)
        self.lines = [self._line(i) for i in range(len(self.team))]
        # Per round, the damage of each player to each enemy. None for a match
        # saved before that was kept.
        damage = [rnd.get("dmg") for rnd in replay["rounds"]]
        self.damage: Optional[List[Dict[Tuple[int, int], int]]] = None if None in damage else [
            {(i, j): much for i, j, much in rnd} for rnd in damage]

    def ranked(self, team: str, ours: bool = True) -> List[int]:
        """The players of ``team``, or of the other one, best score first."""
        return sorted((i for i, t in enumerate(self.team) if (t == team) is ours),
                      key=lambda i: (-(self.lines[i].acs or 0), -(self.lines[i].kills or 0), i))

    @property
    def kills_known(self) -> bool:
        """Whether there is anything to count duels and trades by."""
        return self.complete or bool(self.kills)

    def loadout(self, number: int, team: str) -> Optional[int]:
        """What a team's gear was worth at the start of a round, or None when
        that isn't known for everyone in it."""
        buys = self.replay["rounds"][number - 1]["buy"]
        ours = [buys[i] for i, t in enumerate(self.team) if t == team] if buys else []
        return sum(buy[0] for buy in ours) if ours and all(ours) else None

    def _read(self, number: int, rnd: Dict[str, Any]) -> None:
        events, team = rnd["e"], self.team
        planted = next((e["t"] for e in events if e["k"] == "plant"), None)
        defused = next((e["t"] for e in events if e["k"] == "defuse"), None)
        # Kills after this happened, but trade nothing (see round_replay.tell).
        end = defused if defused is not None else (
            planted + SPIKE_MS if planted is not None else float("inf"))
        standing = _alive_after_each(events, len(team))
        dead = [(e, i) for i, e in enumerate(events) if e["k"] == "kill"]
        enemy = {i for e, i in dead if e["a"] is not None and team[e["a"]] != team[e["v"]]}
        trades = {i: _trade_of(events, i, team) for i in enemy if events[i]["t"] <= end}
        traded = set(trades.values())
        first = min(enemy, default=None)
        heads = self.heads[number] = [Counter(team[p] for p in standing[i])
                                      for i, e in enumerate(events) if e["t"] <= end]
        self.ahead[number] = {side: max((2 * up[side] - sum(up.values()) for up in heads), default=0)
                              for side in set(team)}

        for e, i in dead:
            killer, victim = e["a"], e["v"]
            left = [p for p in standing[i] if team[p] == team[victim]]
            self.deaths.append(Death(number, victim, killer if i in enemy else None,
                                     i in traded, bool(left) and e["t"] <= end, e.get("w") == SPIKE,
                                     _on_map(e.get("at")), _near(e, team)))
            for helper in e.get("as", ()):
                self.assists[helper] += 1   # as the scoreboard does, whoever got the kill
            if i not in enemy:
                if killer is not None and killer != victim:
                    self.betrayed.append((killer, victim))
                continue
            avenged = trades.get(i)
            spot = next((p for p in e["p"] if p[0] == killer), None)
            self.kills.append(Kill(
                number, e["t"], killer, victim, e.get("w"), tuple(e.get("as", ())),
                events[avenged]["v"] if avenged is not None else None,
                metres(spot[1:3], e["at"]) if spot and "at" in e else None,
                planted is not None and e["t"] >= planted, i == first,
                tuple(e["h"]) if "h" in e else None, _on_map(spot and spot[1:3]),
                "at" in e and not _on_map(e["at"]),
                killer not in standing[i] and all(d["t"] < e["t"] for d, _ in dead
                                                  if d["v"] == killer),
                sum(team[p] == team[killer] for p in standing[i])))
        for i, e in enumerate(events):
            if e["k"] == "kill" or e["a"] is None:
                continue
            (self.plants if e["k"] == "plant" else self.defuses)[e["a"]] += 1
            if e["k"] == "plant" or planted is not None:
                self.handled.append(Handled(
                    number, e["k"], e["a"],
                    (ROUND_MS if e["k"] == "plant" else planted + SPIKE_MS) - e["t"]))
            if e["k"] == "defuse" and any(team[p] != team[e["a"]] for p, *_ in e["p"]):
                self.ninjas[e["a"]] += 1

        fell = {e["v"] for e, _ in dead}
        helped = {i for e, _ in dead for i in e.get("as", ())}
        scored = {events[i]["a"] for i in enemy}
        for p in range(len(team)):
            # KAST counts a trade even when the round was already decided.
            avenged = p in fell and any(
                d["v"] == p and events[j]["v"] == d["a"] and team[events[j]["a"]] == team[p]
                and 0 < events[j]["t"] - d["t"] <= TRADE_WINDOW_MS
                for d, _ in dead for j in enemy)
            self.useful[p] += p in scored or p in helped or p not in fell or avenged
            self.survived[p] += p not in fell
        self._stands(number, rnd, events, standing, end)

    def _stands(self, number, rnd, events, standing, end) -> None:
        """Who ended up alone against how many. Someone who was revived in
        between means it was nobody's stand after all."""
        for side in sorted(set(self.team)):
            alone = None
            for i, e in enumerate(events):
                if e["t"] > end:
                    break
                us = [p for p in standing[i] if self.team[p] == side]
                them = len(standing[i]) - len(us)
                if len(us) > 1:
                    alone = None
                elif len(us) == 1 and them and (alone is None or alone[0] != us[0]):
                    alone = us[0], them
            if alone and rnd["win"] in ("red", "blue"):
                self.stands.append(Stand(number, *alone, rnd["win"] == side))

    def _line(self, i: int) -> Line:
        t, n = self.totals[i] or {}, self.rounds
        shots = [t.get(k) for k in ("headshots", "bodyshots", "legshots")]
        known = self.complete
        by_round = Counter(k.round for k in self.kills if k.killer == i)

        def per_round(key):
            return round(t[key] / n) if n and t.get(key) is not None else None
        return Line(
            t.get("kills"), t.get("deaths"), t.get("assists"),
            per_round("score"), per_round("damage"),
            round(shots[0] / sum(shots) * 100) if None not in shots and sum(shots) else None,
            round(self.useful[i] / n * 100) if known else None,
            sum(k.opening for k in self.kills if k.killer == i) if known else None,
            sum(k.opening for k in self.kills if k.victim == i) if known else None,
            sum(v >= MULTIKILL for v in by_round.values()) if known else None)


# ---------------------------------------------------------------------------
# Players against and with each other
# ---------------------------------------------------------------------------

def duels(facts: Facts) -> Counter:
    """(killer, victim) to how often."""
    return Counter((k.killer, k.victim) for k in facts.kills)


def company(facts: Facts, i: int) -> Tuple[Counter, int]:
    """How often each teammate was next to ``i`` when something happened, and how
    many times ``i`` was alive then."""
    close: Counter = Counter()
    alive = 0
    for rnd in facts.replay["rounds"]:
        for e in rnd["e"]:
            spots = {p: _on_map((x, y)) for p, x, y, *_ in e["p"] if facts.team[p] == facts.team[i]}
            mine = spots.pop(i, None)
            if mine:
                alive += 1
                close.update(j for j, theirs in spots.items()
                             if theirs and metres(mine, theirs) <= NEXT_TO)
    return close, alive


def favourite(facts: Facts, i: int) -> Optional[Tuple[int, int, int]]:
    """Whom ``i`` killed most: (who, kills, deaths to them). Among equals, the
    one who killed them least."""
    table = duels(facts)
    foes = [(table[i, j], -table[j, i], j) for j in range(len(facts.team)) if table[i, j]]
    if not foes:
        return None
    kills, deaths, j = max(foes)
    return j, kills, -deaths


def nemesis(facts: Facts, i: int) -> Optional[Tuple[int, int, int]]:
    """Who killed ``i`` most: (who, deaths to them, kills). Among equals, the
    one they killed least."""
    table = duels(facts)
    foes = [(table[j, i], -table[i, j], j) for j in range(len(facts.team)) if table[j, i]]
    if not foes:
        return None
    deaths, kills, j = max(foes)
    return j, deaths, -kills


class Support(NamedTuple):
    """What a player did with their team."""
    openings_won: int
    openings_lost: int
    trades: int                 # teammates they traded
    deaths_traded: int
    deaths_left: int            # not traded, though a teammate was alive to do it


def support(facts: Facts, i: int) -> Support:
    fell = [d for d in facts.deaths if d.victim == i and d.killer is not None]
    return Support(
        sum(k.opening for k in facts.kills if k.killer == i),
        sum(k.opening for k in facts.kills if k.victim == i),
        sum(k.avenged is not None for k in facts.kills if k.killer == i),
        sum(d.traded for d in fell), sum(d.tradeable and not d.traded for d in fell))


def backing(facts: Facts) -> Dict[Tuple[int, int], Tuple[int, int]]:
    """(helper, helped) to (kills assisted, deaths traded), teammates only."""
    assists = Counter((h, k.killer) for k in facts.kills for h in k.helpers if h != k.killer
                      and facts.team[h] == facts.team[k.killer])
    trades = Counter((k.killer, k.avenged) for k in facts.kills if k.avenged is not None)
    return {pair: (assists[pair], trades[pair]) for pair in {**assists, **trades}}


class Chance(NamedTuple):
    """How many of a kind went well, like the rounds with better gear."""
    won: int
    of: int


def chances(facts: Facts, team: Optional[str]) -> Dict[str, Chance]:
    """What ``team`` made of its rounds: after the first kill was theirs
    (``first``) or not (``second``), with clearly better gear (``richer``) and
    once ``SWING_LEAD`` players up (``ahead``)."""
    won: Counter = Counter()
    of: Counter = Counter()
    first = {k.round: facts.team[k.killer] == team for k in facts.kills if k.opening}
    foe = next((t for t in facts.team if t != team), None)
    for number, rnd in enumerate(facts.replay["rounds"], 1):
        if rnd["win"] not in ("red", "blue"):
            continue
        kinds = []
        if number in first:
            kinds.append("first" if first[number] else "second")
        ours = facts.loadout(number, team)
        theirs = facts.loadout(number, foe) if foe else None
        if ours is not None and theirs is not None and ours - theirs >= RICHER:
            kinds.append("richer")
        if facts.ahead.get(number, {}).get(team, 0) >= SWING_LEAD:
            kinds.append("ahead")
        for kind in kinds:
            of[kind] += 1
            won[kind] += rnd["win"] == team
    return {kind: Chance(won[kind], of[kind]) for kind in ("first", "second", "richer", "ahead")}


class Together(NamedTuple):
    """A whole team in the numbers it is compared by. None is unknown."""
    openings: Optional[int]         # opening duels won
    traded: Optional[Chance]        # deaths a teammate traded, of those one could have
    assists: Optional[int]
    after_first: Optional[Chance]   # rounds won after the first kill was theirs


def together(facts: Facts, team: Optional[str]) -> Together:
    players = [i for i, side in enumerate(facts.team) if side == team]
    helped = [support(facts, i) for i in players]
    assists = [facts.lines[i].assists for i in players]
    traded = sum(s.deaths_traded for s in helped)
    return Together(
        sum(s.openings_won for s in helped) if facts.kills_known else None,
        Chance(traded, traded + sum(s.deaths_left for s in helped)) if facts.kills_known else None,
        None if None in assists else sum(assists),
        chances(facts, team)["first"] if facts.kills_known else None)


# ---------------------------------------------------------------------------
# How the match went
# ---------------------------------------------------------------------------

COMEBACK = 4                    # rounds behind before winning counts as one
RUN = 5                         # rounds in a row worth a mention


class Part(NamedTuple):
    """A half, or everything after the second."""
    name: str                   # "Attack", "Defense", "Overtime", or "" when unknown
    first: int                  # rounds, from 1
    last: int
    us: int
    them: int


class Flow(NamedTuple):
    won: Optional[bool]         # None for a draw
    us: int
    them: int
    results: Tuple[Optional[bool], ...]     # per round, whether we won it
    parts: Tuple[Part, ...]
    story: str                  # one line on how it went


def flow(replay: Dict[str, Any], team: str) -> Flow:
    """The match round by round, as ``team`` lived it."""
    rounds, half = replay["rounds"], replay["half"]
    results = tuple(r["win"] == team if r["win"] in ("red", "blue") else None for r in rounds)
    us, them = results.count(True), results.count(False)

    cuts = [0, half, 2 * half, len(rounds)] if half else [0, len(rounds)]
    parts = []
    for k, (start, stop) in enumerate(zip(cuts, cuts[1:])):
        stop = min(stop, len(rounds))
        if start >= stop:
            break
        side = next((r["atk"] for r in rounds[start:stop] if r["atk"]), None)
        name = "Overtime" if k == 2 else (
            "" if side is None or not half else "Attack" if side == team else "Defense")
        won = results[start:stop]
        parts.append(Part(name, start + 1, stop, won.count(True), won.count(False)))
    gave_up = replay.get("surrendered")
    won = gave_up != team if gave_up else None if us == them else us > them
    return Flow(won, us, them, results, tuple(parts),
                _story(won, us, them, results, parts, bool(gave_up)))


def _story(won, us, them, results, parts, surrendered) -> str:
    score, run = [0, 0], 0
    behind = ahead = (0, 0, 0)      # the largest gap, and the score then
    ours = theirs = 0               # the longest runs of rounds
    for r in results:
        if r is None:
            run = 0
            continue
        score[0 if r else 1] += 1
        run = run + 1 if r and run > 0 else run - 1 if not r and run < 0 else 1 if r else -1
        ours, theirs = max(ours, run), max(theirs, -run)
        ahead = max(ahead, (score[0] - score[1], *score), key=lambda g: g[0])
        behind = max(behind, (score[1] - score[0], *score), key=lambda g: g[0])
    if won and behind[0] >= COMEBACK:
        return f"Came back from {behind[1]}-{behind[2]}"
    if won is False and ahead[0] >= COMEBACK:
        article = "an" if ahead[1] in (8, 11, 18) else "a"
        return f"Threw away {article} {ahead[1]}-{ahead[2]} lead"
    if surrendered:
        return "They gave up" if won else "We called it early"
    if any(p.name == "Overtime" for p in parts):
        return f"Needed {len(results)} rounds to settle it"
    if won and not behind[0]:
        return "Never behind" + (f", won {ours} in a row" if ours >= RUN else "")
    if won and ours >= RUN:
        return f"Won {ours} rounds in a row"
    if won is False and behind[0] > them - us + 1 and them - us <= 3:
        return f"Nearly came back from {behind[1]}-{behind[2]}"
    if max(ahead[0], behind[0]) <= 3:
        return "Close all the way"
    if won is False and theirs >= RUN:
        return f"Lost {theirs} rounds in a row"
    if len(parts) > 1:
        better = max(parts[:2], key=lambda p: p.us - p.them)
        if better.us > better.them:
            return (f"Won the {'first' if better is parts[0] else 'second'} half "
                    f"{better.us}-{better.them}")
        return f"{parts[0].us}-{parts[0].them} at half-time"
    return ""
