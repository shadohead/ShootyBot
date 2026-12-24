"""What ``award_rules`` counts about a whole squad: a number and the words for it, as in
``award_player``.

No Discord, network, database or drawing here.
"""

from datetime import datetime
from collections import Counter
from functools import cached_property
from typing import Callable, List, Optional, Tuple

from award_player import Found, longest, top_fragger
from match_facts import RICHER, Facts, flow

LATE = 5                        # nobody starts a match before this hour on purpose


class Squad:
    """What the rules ask about one team. ``started`` is when the match did, on
    the clock the server goes by."""

    def __init__(self, facts: Facts, team: str, who: Callable[[int], str],
                 started: Optional[datetime] = None) -> None:
        self.facts, self.team, self.who, self.started = facts, team, who, started
        self.members = [i for i, t in enumerate(facts.team) if t == team]
        self.foes = [i for i, t in enumerate(facts.team) if t != team]
        self.foe = next((t for t in facts.team if t != team), None)
        self.rounds = facts.replay["rounds"]
        self.half = facts.replay.get("half")

    @cached_property
    def won(self) -> Optional[bool]:
        return flow(self.facts.replay, self.team).won

    def rounds_won(self) -> List[int]:
        return [number for number, rnd in enumerate(self.rounds, 1) if rnd["win"] == self.team]

    def poorer(self, winner: Optional[str]) -> int:
        """How much less gear than the other team the ``winner`` of a round had at most."""
        gaps = [0]
        for number, rnd in enumerate(self.rounds, 1):
            if self.foe and rnd["win"] == winner:
                ours, theirs = (self.facts.loadout(number, t) for t in (self.team, self.foe))
                if None not in (ours, theirs):
                    gaps.append(theirs - ours if winner == self.team else ours - theirs)
        return max(gaps)

    def outnumbered(self, winner: Optional[str]) -> Tuple[int, str]:
        """How many players down the ``winner`` of a round was at most with somebody
        left on both sides, and how many we were against how many and when."""
        loser = self.foe if winner == self.team else self.team
        return max(((up[loser] - up[winner], f"{up[self.team]}v{up[self.foe]}, round {number}")
                    for number, after in self.facts.heads.items()
                    if self.rounds[number - 1]["win"] == winner
                    for up in after if up[winner] and up[loser]), default=(0, ""))


def _all_down(s: Squad, players: List[int]) -> Optional[int]:
    """The least ms from the first to the last of a whole team being killed."""
    rounds = {}
    for k in s.facts.kills:
        if k.victim in players:
            rounds.setdefault(k.round, {})[k.victim] = k.t
    return min((max(at.values()) - min(at.values()) for at in rounds.values()
                if len(at) == len(players) > 1), default=None)


def _match_points(s: Squad, side: str) -> int:
    """How often ``side`` was one round from winning and lost that round."""
    n, score = 0, {s.team: 0, s.foe: 0}
    for rnd in s.rounds:
        other = s.foe if side == s.team else s.team
        n += score[side] >= s.half and score[side] > score[other] and rnd["win"] == other
        if rnd["win"] in score:
            score[rnd["win"]] += 1
    return n


def heist(s: Squad) -> Optional[Found]:
    gap = s.poorer(s.team)
    return (gap, f"beat {gap / 1000:.0f}k more gear") if gap >= RICHER else None


def robbed(s: Squad) -> Optional[Found]:
    gap = s.poorer(s.foe)
    return (gap, f"lost to {gap / 1000:.0f}k less gear") if gap >= RICHER else None


def run(s: Squad) -> Found:
    n = longest(rnd["win"] == s.team for rnd in s.rounds)
    return n, f"{n}-round win streak"


def untouched(s: Squad) -> Found:
    fell = {d.round for d in s.facts.deaths if d.victim in s.members}
    n = len(set(s.rounds_won()) - fell)
    return n, f"{n} flawless round{'s' * (n != 1)}"


def first_blood(s: Squad) -> Found:
    n = longest(s.rounds[k.round - 1]["win"] == s.team for k in s.facts.kills
                if k.opening and k.killer in s.members)
    return n, f"{n} in a row paid off"


def odds(s: Squad) -> Found:
    down, state = s.outnumbered(s.team)
    return down, f"won a {state}"


def traded(s: Squad) -> Found:
    rounds = Counter(k.round for k in s.facts.kills
                     if k.avenged is not None and k.killer in s.members)
    n, number = max(((n, number) for number, n in rounds.items()), default=(0, 0))
    return n, f"{n} trades in round {number}"


def _pistols(s: Squad, winner: Optional[str], words: str) -> Optional[Found]:
    if not s.half or len(s.rounds) <= s.half:
        return None
    return int(s.rounds[0]["win"] == s.rounds[s.half]["win"] == winner), words


def sweep(s: Squad) -> Optional[Found]:
    return _pistols(s, s.team, "won both pistols")


def no_pistols(s: Squad) -> Optional[Found]:
    return _pistols(s, s.foe, "lost both pistols")


def effort(s: Squad) -> Found:
    n = sum(s.facts.lines[i].kills or 0 for i in s.members)
    return n, f"{n} kill{'s' * (n != 1)} together"


def reported(s: Squad) -> Optional[Found]:
    top = top_fragger(s.facts, s.foes)
    if top is None:
        return None
    kills = s.facts.lines[top].kills
    return kills, (f"their {kills}-kill {s.facts.agent[top]}",
                   f"{kills} kill{'s' * (kills != 1)} by their best")


def polite(s: Squad) -> Found:
    up, state = s.outnumbered(s.foe)
    return up, f"lost a {state}"


def _fast(ms: Optional[int], words: str) -> Optional[Found]:
    """Seconds under 20, so that faster is more."""
    return None if ms is None else (20 - ms / 1000, words.format(f"{ms / 1000:.1f}s"))


def dominoes(s: Squad) -> Optional[Found]:
    return _fast(_all_down(s, s.members), f"all {len(s.members)} died in {{}}")


def strike(s: Squad) -> Optional[Found]:
    return _fast(_all_down(s, s.foes), f"killed all {len(s.foes)} in {{}}")


def project(s: Squad) -> Optional[Found]:
    top, kills = top_fragger(s.facts, s.members), [s.facts.lines[i].kills for i in s.members]
    if None in kills or not sum(kills):
        return None
    share = 100 * s.facts.lines[top].kills / sum(kills)
    return share, (f"{share:.0f}% of kills by {s.who(top)}", f"{share:.0f}% of kills by one")


def doubt(s: Squad) -> Optional[Found]:
    if not s.won or not s.half or not s.foe:
        return None
    n = _match_points(s, s.foe)
    return n, (f"beat {n} match point{'s' * (n != 1)}", f"{n} match points")


def nap(s: Squad) -> Found:
    n = longest(rnd["win"] == s.foe for rnd in s.rounds)
    return n, f"{n}-round loss streak"


def bedtime(s: Squad) -> Optional[Found]:
    """Hours after midnight, from 1."""
    if s.started is None or s.started.hour >= LATE:
        return None
    return s.started.hour + 1, f"began at {s.started:%I:%M %p}".replace(" 0", " ")
