"""How likely a team is to win a round at every moment of it, and the plays that
changed that the most.

The chance depends on how many are alive on each side, whether the spike is down,
how much time is left and what everybody bought. Every kill, plant and defuse moves
it, so the difference is what that was worth. ``docs/win-chance.md`` has how the
numbers were made and how well they hold.

It knows nothing about places, aim or ultimates, so it says what teams usually make
of such a moment, never what this one should have done.

No Discord, network, database or drawing here.
"""

import math
from collections import Counter
from functools import lru_cache
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from match_facts import Facts
from round_replay import ROUND_MS, SPIKE_MS, _alive_after_each

# The log-odds that the attackers win while both sides have somebody left, fitted to
# 8,479 rounds of 405 matches. What each number is for: always, attackers alive,
# defenders alive, the logarithm of each, the share of the time that is gone to the
# third power, and the logarithm of how much better the attackers' gear is.
_OPEN = (0.14, 0.46, -0.55, 1.94, -1.72, -0.91, 1.65)
_PLANTED = (0.25, 0.55, -0.67, 2.02, -1.57, 3.04, 1.50)
# Whoever just got a kill can still be traded, the more so the fewer are left.
_FRESH, _FRESH_MS = 0.42, 5_000
# With the attackers gone and the spike down, how many seconds the defenders need to
# win half of the rounds, and how fast that changes.
_DEFUSE_S, _DEFUSE_STEP = 6.9, 0.6
# Without the spike down the attackers run out of time: this many seconds into the round
# they still make half of what they would have, and how fast that changes.
_PLANT_S, _PLANT_STEP = 99.5, 2
_GEAR = 500                     # so that a pistol without armour isn't next to nothing
_LATE_MS = 2_000                # how far a plant can be recorded after time was up
_DEFUSING_MS = 7_000            # a defuse is worth what it was when it was started
LEAST = .5                      # worth of a play that is still worth telling of
TURNED = .6                     # how far a round has to turn for that to be news
ACE = 5                         # kills in a round
BY_TWO = 12                     # rounds of a half in the modes with overtime
SPIKE_RUSH = 3                  # and in the one mode without halves, which goes to four


def attack_chance(attackers: int, defenders: int, t: float, planted: Optional[float] = None,
                  gear: float = 1, lead: float = 0) -> float:
    """How often the attackers win from here. ``t`` and ``planted`` are ms into the
    round. ``gear`` is what an attacker who is alive brought, over what a defender did.
    ``lead`` is 1 right after a defender died and -1 after an attacker did, and nears 0
    as the time for a trade runs out."""
    if not defenders:
        return 1.0
    if attackers:
        gone = t / ROUND_MS if planted is None else (t - planted) / SPIKE_MS
        odds = sum(n * x for n, x in zip(_OPEN if planted is None else _PLANTED, (
            1, attackers, defenders, math.log(attackers), math.log(defenders),
            min(gone, 1) ** 3, math.log(gear) * (attackers + defenders) / 10)))
        odds -= _FRESH * lead / min(attackers, defenders)
        late = 0 if planted is not None else math.exp((t / 1000 - _PLANT_S) / _PLANT_STEP)
        return 1 / (1 + math.exp(-odds)) / (1 + late)
    if planted is None:
        return 0.0
    return 1 / (1 + math.exp(_DEFUSE_STEP * ((planted + SPIKE_MS - t) / 1000 - _DEFUSE_S)))


# ---------------------------------------------------------------------------
# The whole match
# ---------------------------------------------------------------------------

@lru_cache(maxsize=None)
def match_chance(us: int, them: int, half: int) -> float:
    """How often a team wins the match from this score, with every round a coin toss.
    Nothing predicts it better: who won the rounds so far says nothing about the next.
    ``half`` is how many rounds one has."""
    if half == BY_TWO and min(us, them) >= half:
        return .5 + max(-2, min(us - them, 2)) / 4
    if max(us, them) > half:
        return float(us > them)
    return (match_chance(us + 1, them, half) + match_chance(us, them + 1, half)) / 2


class Turn(NamedTuple):
    """What a round did to the match: the chance of winning it with the round lost
    and with the round won."""
    lost: float
    won: float


def turns(facts: Facts, team: str) -> List[Turn]:
    """For every round, from the first."""
    result, us, them = [], 0, 0
    half = facts.replay["half"] or SPIKE_RUSH
    for rnd in facts.replay["rounds"]:
        result.append(Turn(match_chance(us, them + 1, half), match_chance(us + 1, them, half)))
        us += rnd["win"] == team
        them += rnd["win"] not in (team, None)
    return result


# ---------------------------------------------------------------------------
# A round
# ---------------------------------------------------------------------------

class Step(NamedTuple):
    """Something that happened in a round, and a team's chance of winning the round
    right before and right after it."""
    t: int
    kind: str                   # kill, plant, defuse, or "end" when time decided it
    player: Optional[int]       # who did it
    victim: Optional[int]       # and to whom, if it is a kill
    before: float
    after: float
    us: int                     # of the team, still standing
    them: int


class Course(NamedTuple):
    """A round as one team's chance of winning it."""
    round: int
    won: bool
    stakes: float               # what winning it instead of losing it did to the
                                # chance of winning the match
    start: float
    steps: Tuple[Step, ...]     # until it was decided, so the last one ends at 0 or 1

    @property
    def turned(self) -> float:
        """What it turned from: the lowest chance in a round that was won, or the
        highest in one that was lost."""
        chances = [self.start, *(chance for step in self.steps for chance in (step.before, step.after))]
        return min(chances) if self.won else max(chances)

    @property
    def weight(self) -> float:
        """How much it stands out: how far it turned, and what that did to the match."""
        return abs(self.won - self.turned) * (1 + self.stakes)


class _Clock:
    """The state of a round as it goes on, from the side of ``team``."""

    def __init__(self, facts: Facts, number: int, team: str) -> None:
        rnd = facts.replay["rounds"][number - 1]
        self.ours = [side == team for side in facts.team]
        self.attacking = None if rnd["atk"] is None else rnd["atk"] == team
        self.buys = rnd["buy"]
        self.planted: Optional[int] = None
        self.fell: Optional[Tuple[int, bool]] = None    # the latest death, and if it was ours

    @property
    def end(self) -> int:
        return ROUND_MS if self.planted is None else self.planted + SPIKE_MS

    def _gear(self, players: Sequence[int]) -> float:
        return _GEAR + sum(self.buys[p][0] for p in players) / len(players)

    def chance(self, alive: Sequence[int], t: int) -> float:
        us = [p for p in alive if self.ours[p]]
        them = [p for p in alive if not self.ours[p]]
        gear, lead = 1.0, 0.0
        if us and them and self.buys and all(self.buys[p] for p in alive):
            gear = self._gear(us) / self._gear(them)
        if self.fell:
            lead = math.exp((self.fell[0] - t) / _FRESH_MS) * (-1 if self.fell[1] else 1)
        # Halfway between both while nobody knows who attacks.
        sides = (True, False) if self.attacking is None else (self.attacking,)
        return sum(
            attack_chance(len(us), len(them), t, self.planted, gear, lead) if attacking else
            1 - attack_chance(len(them), len(us), t, self.planted, 1 / gear, -lead)
            for attacking in sides) / len(sides)


def _course(facts: Facts, number: int, team: str, stakes: float) -> Optional[Course]:
    """Round ``number`` from the side of ``team``, or None when nobody won it or when
    its kills have no times."""
    rnd = facts.replay["rounds"][number - 1]
    if not rnd["timed"] or rnd["win"] not in ("red", "blue"):
        return None
    now, won = _Clock(facts, number, team), float(rnd["win"] == team)
    alive: List[int] = list(range(len(facts.team)))
    start, steps, over = now.chance(alive, 0), [], False
    for e, after in zip(rnd["e"], _alive_after_each(rnd["e"], len(facts.team))):
        t, killed = e["t"], e["k"] == "kill"
        if over or t > now.end + (_LATE_MS if now.planted is None else 0):
            break
        alive, begun = after, t
        if e["k"] == "defuse":
            begun = max(t - _DEFUSING_MS, steps[-1].t if steps else 0)
        before = now.chance(alive + [e["v"]] if killed else alive, begun)
        if killed:
            now.fell = t, now.ours[e["v"]]
        elif e["k"] == "plant":
            now.planted = t
            if e["a"] is not None:
                now.attacking = now.ours[e["a"]]
        chance = now.chance(alive, t)
        over = e["k"] == "defuse" or chance in (0, 1)
        us = sum(now.ours[p] for p in alive)
        steps.append(Step(t, e["k"], e["a"], e.get("v"), before, won if over else chance,
                          us, len(alive) - us))
    if not over:
        us = sum(now.ours[p] for p in alive)
        end = max(now.end, steps[-1].t if steps else 0)
        steps.append(Step(end, "end", None, None, now.chance(alive, end), won,
                          us, len(alive) - us))
    return Course(number, bool(won), stakes, start, tuple(steps))


def courses(facts: Facts, team: str) -> Dict[int, Course]:
    """Every round of a match that can be told, by its number."""
    found = (_course(facts, number, team, turn.won - turn.lost)
             for number, turn in enumerate(turns(facts, team), 1))
    return {told.round: told for told in found if told}


# ---------------------------------------------------------------------------
# Plays
# ---------------------------------------------------------------------------

class Play(NamedTuple):
    """What one player did in a round their team won, as one thing."""
    round: int
    t: int                      # ms into the round when it began
    player: int
    kills: int                  # in it
    total: int                  # and in the whole round, which is what people remember
    alone: int                  # how many were left when they were the last one, else 0
    early: bool                 # kills from before that are part of it
    defused: bool               # it ended with their defuse
    left: int                   # enemies still standing at the end of it
    chance: float               # their team had of winning the round when it began
    after: float                # and at the end of it, 1 if that won the round
    worth: float                # what they added to the chance of winning the round
                                # and, on top of that, the match

    @property
    def _killed(self) -> str:
        return "an ace" if self.total >= ACE else "a kill" if self.total == 1 else f"{self.total} kills"

    @property
    def deed(self) -> str:
        """Goes after a name."""
        if self.alone:
            clutch = f"won a 1v{self.alone}"
            return f"got {self._killed} and {clutch}" if self.early else clutch
        if self.defused and self.kills:
            return f"got {self._killed} and defused"
        if self.defused and self.left:
            return f"defused with {'an enemy' if self.left == 1 else f'{self.left} enemies'} alive"
        return "defused just in time" if self.defused else f"got {self._killed}"

    @property
    def short(self) -> str:
        """The same in a few words, which stand by themselves."""
        if self.alone:
            clutch = f"a 1v{self.alone}"
            return f"{self._killed} and {clutch}" if self.early else clutch
        if self.defused and self.kills:
            return f"{self._killed} and a defuse"
        if self.defused:
            return "a sneaky defuse" if self.left else "a last-second defuse"
        return self._killed

    @property
    def words(self) -> str:
        end = "a win" if self.after == 1 else percent(self.after)
        return f"{self.deed} in round {self.round}, from {percent(self.chance)} to {end}"


def percent(chance: float) -> str:
    """Never 0% or 100%, because nothing is certain before it has happened."""
    return f"{max(1, min(round(100 * chance), 99))}%"


def _best(told: Course, player: int, mates: Sequence[int], size: int, total: int
          ) -> Optional[Play]:
    """The stretch of a round that ``player`` added most to the chance in, without what
    the others added meanwhile. ``size`` is how many they were alone against, if they
    were: from then on everything is theirs, waiting for the spike included. ``total``
    is how many they killed in the round."""
    steps, best = told.steps, None
    alone = len(steps)
    if size:
        alone = max((k for k, step in enumerate(steps) if step.us > 1), default=-1) + 1
    for first, start in enumerate(steps[:alone + 1]):
        if first == alone:
            chance = start.after
        elif start.player == player and start.after > start.before:
            chance = start.before
        else:
            continue
        kills, others = 0, 0.0
        for k, step in enumerate(steps[first:], first):
            gain = max(step.after - step.before, 0)
            others += gain if step.player in mates else 0
            mine = step.player == player and gain > 0
            kills += mine and step.kind == "kill"
            worth = (step.after - chance - others) * (1 + told.stakes)
            if (k > alone or mine and step.kind != "plant") and (best is None or worth > best.worth):
                clutch = size if k > alone else 0
                best = Play(told.round, start.t, player, kills, total, clutch,
                            first < alone < k or total >= ACE > clutch > 0,
                            mine and step.kind == "defuse", step.them, chance, step.after, worth)
    return best


def plays(facts: Facts, team: str) -> List[Play]:
    """The best play of everyone on ``team`` in each round it won, the best one first."""
    squad = [i for i, side in enumerate(facts.team) if side == team]
    stands = {(s.round, s.player): s.size for s in facts.stands}
    kills = Counter((kill.round, kill.killer) for kill in facts.kills)
    found = (_best(told, i, [mate for mate in squad if mate != i], stands.get((told.round, i), 0),
                   kills[told.round, i])
             for told in courses(facts, team).values() if told.won for i in squad)
    return sorted(filter(None, found), key=lambda play: -play.worth)


@lru_cache(maxsize=4)            # everyone's accolades and the match page ask for the same
def play_of_the_match(facts: Facts, team: str) -> Optional[Play]:
    """The best one of ``team``, or None when nobody of theirs turned much."""
    return next((play for play in plays(facts, team)[:1] if play.worth >= LEAST), None)


def deeds(facts: Facts, team: str) -> Dict[int, Play]:
    """The play that says best how a round was won, by its number: the play of the match,
    else an ace, else the one worth most. Two kills are only news when somebody on
    ``team`` got them, so rounds without anything better are left out."""
    best = play_of_the_match(facts, team)
    found = [play for side in sorted(set(facts.team)) for play in plays(facts, side)
             if play.total > (1 if side == team else 2) or play.alone or play.defused]
    return {play.round: play for play in sorted(
        found, key=lambda play: (play == best, play.total >= ACE, play.worth))}
