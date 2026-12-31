"""What ``award_rules`` counts about one player: a number, and the words for it.

The title carries the joke and the line is the proof, so it is short: the card has
room for about 20 letters (``match_awards.ROOM``). It has to be true as it stands.
Where somebody was is known only when a kill, a plant or a defuse happened, so a
line about places counts those moments. No number follows a name, because one
written from right to left would pull it to its other side.

No Discord, network, database or drawing here.
"""

from collections import Counter
from functools import cached_property
from itertools import groupby
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from match_facts import (MULTIKILL, NEXT_TO, Death, Facts, Handled, Kill, Spot, company, flow,
                         metres)
from win_chance import percent, play_of_the_match

Words = Union[str, Tuple[str, ...]]     # more than one for when a name makes the first too wide
Found = Tuple[float, Words]     # the number, and the words for it

SIDEARMS = frozenset({"Classic", "Shorty", "Frenzy", "Ghost", "Sheriff", "Bandit"})
SHOTGUNS = frozenset({"Judge", "Bucky", "Shorty"})
# Guns with more than one bullet to a shot, and those that need only one hit.
SPREAD = SHOTGUNS | {"Classic"}
ONE_HIT = SHOTGUNS | {"Operator", "Marshal", "Outlaw", "Warden"}
# What somebody picks up because it is better than what they have.
BIG_GUNS = frozenset({
    "Vandal", "Phantom", "Guardian", "Bulldog", "Spectre", "Stinger", "Judge", "Bucky", "Ares",
    "Odin", "Operator", "Marshal", "Outlaw", "Warden"})
FULL_BUY = 3_900                # credits of gear: a rifle and full armour
RICHER = 1_500                  # credits of gear more than you counts as richer
ONE_SHOT = 100                  # damage after which an enemy is nearly dead
CHEAP = 5_000                   # credits for a kill, below which it is a bargain
SAME_SPOT = 3                   # metres
SEEN = 30                       # moments a player must be alive at to tell who was with them


class Player:
    """What the rules ask about one player."""

    def __init__(self, facts: Facts, i: int, who: Callable[[int], str]) -> None:
        self.facts, self.i, self.who = facts, i, who
        self.team = facts.team[i]
        self.mates = [j for j, team in enumerate(facts.team) if team == self.team and j != i]
        self.foes = [j for j, team in enumerate(facts.team) if team != self.team]
        self.kills: List[Kill] = [k for k in facts.kills if k.killer == i]
        self.lost: List[Kill] = [k for k in facts.kills if k.victim == i]       # duels
        self.deaths: List[Death] = [d for d in facts.deaths if d.victim == i]
        self.by_round = Counter(k.round for k in self.kills)
        self.guns = Counter(k.weapon for k in self.kills if k.weapon)
        self.totals = facts.totals[i] or {}
        self.half = facts.replay.get("half")

    @cached_property
    def won(self) -> Optional[bool]:
        return flow(self.facts.replay, self.team).won

    @cached_property
    def twin(self) -> Optional[int]:
        """The enemy who plays the same agent."""
        agent = self.facts.agent[self.i]
        return next((j for j in self.foes if self.facts.agent[j] == agent != "Unknown"), None)

    def count(self, test: Callable[[Kill], bool], one: str, many: str) -> Found:
        n = sum(map(test, self.kills))
        return n, one if n == 1 else many.format(n)

    def total(self, key: str, words: str) -> Optional[Found]:
        value = self.totals.get(key)
        return None if value is None else (value, words.format(f"{value:,}"))

    def hits(self) -> Optional[List[int]]:
        """To the head, body and legs, if there are enough of them to compare."""
        hits = [self.totals.get(key) for key in ("headshots", "bodyshots", "legshots")]
        return None if None in hits or sum(hits) < 30 else hits

    def price(self) -> Optional[float]:
        """Credits they spent for each of their kills."""
        spent, kills = self.totals.get("spent"), self.totals.get("kills")
        return spent / kills if spent and kills else None

    def side(self, attacking: bool) -> Found:
        rounds = self.facts.replay["rounds"]
        n = sum(rounds[k.round - 1]["atk"] is not None
                and (rounds[k.round - 1]["atk"] == self.team) is attacking for k in self.kills)
        return n, f"{n} kills on {'attack' if attacking else 'defense'}"

    def halves(self) -> Tuple[int, int]:
        """Kills in the first half and in the second."""
        return (sum(k.round <= self.half for k in self.kills),
                sum(self.half < k.round <= 2 * self.half for k in self.kills))

    def gear(self, number: int) -> Optional[Sequence]:
        """[loadout value, credits left, weapon, armour] at the start of a round."""
        buys = self.facts.replay["rounds"][number - 1]["buy"]
        return buys[self.i] if buys else None

    def handled(self, kind: str) -> List[Handled]:
        """Their plants or defuses."""
        return [h for h in self.facts.handled if h.player == self.i and h.kind == kind]


def times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def longest(same: Iterable[bool]) -> int:
    """How many in a row, at best."""
    return max((sum(1 for _ in run) for yes, run in groupby(same) if yes), default=0)


def top_fragger(facts: Facts, players: Iterable[int]) -> Optional[int]:
    known = [i for i in players if facts.lines[i].kills is not None]
    return max(known, key=lambda i: (facts.lines[i].kills, facts.lines[i].acs or 0, -i), default=None)


def _some(n: int, one: str, many: str) -> Found:
    return n, one if n == 1 else many.format(n)


def _most(counts: Counter) -> Tuple[int, int]:
    """(who, how often) of whoever has the most, the first of them among equals."""
    return max(counts.items(), key=lambda of: (of[1], -of[0]), default=(0, 0))


def _crowd(spots: List[Optional[Spot]]) -> int:
    """How many of them are at the same spot, at most."""
    known = [spot for spot in spots if spot]
    return max((sum(metres(a, b) <= SAME_SPOT for b in known) for a in known), default=0)


def _by_round(kills: Sequence[Kill]) -> Dict[int, List[Kill]]:
    rounds: Dict[int, List[Kill]] = {}
    for k in kills:
        rounds.setdefault(k.round, []).append(k)
    return rounds


# --- fights -----------------------------------------------------------------

def best_round(p: Player) -> Found:
    number, n = max(p.by_round.items(), key=lambda rn: (rn[1], rn[0]), default=(0, 0))
    return n, f"{n} kill{'s' * (n > 1)} in round {number}"


def knife(p: Player) -> Found:
    return p.count(lambda k: k.weapon == "Melee", "a knife kill", "{} knife kills")


def ninja(p: Player) -> Found:
    return _some(p.facts.ninjas[p.i], "a sneaky defuse", "{} sneaky defuses")


def clutch(p: Player) -> Optional[Found]:
    won = [s for s in p.facts.stands if s.player == p.i and s.won]
    if not won:
        return None
    best = max(won, key=lambda s: (s.size, s.round))
    return best.size + 0.5 * (len(won) - 1), f"won a 1v{best.size}, round {best.round}"


def play(p: Player) -> Optional[Found]:
    """What turned the match the most of all that their team did, so only one of them has
    it, and how likely the round was to be won when it began."""
    best = play_of_the_match(p.facts, p.team)
    if best is None or best.player != p.i:
        return None
    deed = f"won {best.short}" if best.alone and not best.early else best.short
    chance = percent(best.chance)
    return 100 * best.worth, (f"{deed} at {chance} odds", f"{deed} from {chance}", deed)


def first_kills(p: Player) -> Found:
    return p.count(lambda k: k.opening, "a first kill", "{} first kills")


def trades(p: Player) -> Found:
    return p.count(lambda k: k.avenged is not None, "avenged an ally", "avenged {} allies")


def last_alive(p: Player) -> Found:
    n = sum(s.player == p.i for s in p.facts.stands)
    return n, f"last alive {times(n)}"


def multikills(p: Player) -> Found:
    n = sum(kills >= MULTIKILL for kills in p.by_round.values())
    return _some(n, f"a round of {MULTIKILL}+ kills", f"{{}} rounds of {MULTIKILL}+ kills")


def streak(p: Player) -> Found:
    best = longest(p.by_round[number] > 0 for number in range(1, p.facts.rounds + 1))
    return best, f"{best}-round kill streak"


def victim(p: Player) -> Optional[Found]:
    foe, n = _most(Counter(k.victim for k in p.kills))
    return (n, (f"{n} kill{'s' * (n != 1)} on {p.who(foe)}", f"{n} kills on one foe")) if n else None


def giant(p: Player) -> Optional[Found]:
    top = top_fragger(p.facts, p.foes)
    return None if top is None else p.count(
        lambda k: k.victim == top, "a kill on their star", "{} kills on their star")


def damage(p: Player) -> Optional[Found]:
    adr = p.facts.lines[p.i].adr
    return None if adr is None else (adr, f"{adr} damage/round")


def _kills_and_deaths(p: Player) -> Optional[Tuple[int, int, str]]:
    kills, deaths = p.facts.lines[p.i].kills, p.facts.lines[p.i].deaths
    return None if None in (kills, deaths) else (
        kills, deaths, f"{kills} kill{'s' * (kills != 1)}, {deaths} death{'s' * (deaths != 1)}")


def cheat_code(p: Player) -> Optional[Found]:
    """How many more kills than deaths."""
    line = _kills_and_deaths(p)
    return line and (line[0] - line[1], line[2])


def chaos(p: Player) -> Optional[Found]:
    """In the most fights that somebody died of."""
    line = _kills_and_deaths(p)
    return line and (line[0] + line[1], line[2])


def balanced(p: Player) -> Optional[Found]:
    line = _kills_and_deaths(p)
    return (line[0], line[2]) if line and line[0] == line[1] else None


def headhunter(p: Player) -> Optional[Found]:
    hits = p.hits()
    return None if hits is None else (100 * hits[0] / sum(hits), f"{p.facts.lines[p.i].hs}% headshots")


def tenderizer(p: Player) -> Optional[Found]:
    """Damage for each kill, which is a lot when others finish what they began."""
    kills, much = p.facts.lines[p.i].kills, p.totals.get("damage")
    return None if much is None or not kills or kills < 5 else (
        much / kills, f"{much / kills:.0f} damage a kill")


def one_v_one(p: Player) -> Found:
    n = sum(s.player == p.i and s.won and s.size == 1 for s in p.facts.stands)
    return n, f"won the 1v1 {times(n)}"


def robin_hood(p: Player) -> Found:
    def richer(k: Kill) -> bool:
        buys = p.facts.replay["rounds"][k.round - 1]["buy"]
        return bool(buys and buys[k.killer] and buys[k.victim]
                    and buys[k.victim][0] - buys[k.killer][0] >= RICHER)
    return p.count(richer, "a kill on the rich", "{} kills on the rich")


def far(p: Player) -> Optional[Found]:
    most = max((k.metres for k in p.kills if k.metres is not None), default=None)
    return None if most is None else (most, f"a kill from {most:.0f} m")


def early(p: Player) -> Optional[Found]:
    """Seconds under 10, so that earlier is more."""
    first = min((k.t for k in p.kills if k.t > 0), default=None)
    return None if first is None else (
        10 - first / 1000, f"a kill after {first / 1000:.1f}s")


# --- when it mattered -------------------------------------------------------

def overtime(p: Player) -> Optional[Found]:
    if not p.half or p.facts.rounds <= 2 * p.half:
        return None
    return p.count(lambda k: k.round > 2 * p.half, "a kill in overtime", "{} kills in overtime")


def _early_and_late(before: int, after: int) -> Words:
    """Kills before half-time and after it."""
    kills = f"{before} kill{'s' * (before != 1)}"
    return f"{kills} early, {after} late", f"{kills}, then {after}"


def second_wind(p: Player) -> Optional[Found]:
    if not p.half:
        return None
    before, after = p.halves()
    return after - before, _early_and_late(before, after)


def pistols(p: Player) -> Optional[Found]:
    if not p.half:
        return None
    return p.count(lambda k: k.round in (1, p.half + 1), "a pistol-round kill", "{} pistol-round kills")


def post_plant(p: Player) -> Found:
    return p.count(lambda k: k.planted, "a post-plant kill", "{} post-plant kills")


# --- for the team -----------------------------------------------------------

def wingman(p: Player) -> Optional[Found]:
    mate, n = _most(Counter(k.killer for k in p.facts.kills if p.i in k.helpers))
    helped = "an assist" if n == 1 else f"{n} assists"
    return (n, (f"{helped} for {p.who(mate)}", f"{helped} for 1 ally")) if n else None


def _kills_and_assists(p: Player) -> Optional[Tuple[int, int, str]]:
    kills, helped = p.facts.lines[p.i].kills, p.facts.lines[p.i].assists
    return None if None in (kills, helped) else (
        kills, helped, f"{kills} kill{'s' * (kills != 1)}, {helped} assist{'s' * (helped != 1)}")


def double_double(p: Player) -> Optional[Found]:
    """Ten or more of both, in basketball."""
    line = _kills_and_assists(p)
    return line and (min(line[:2]), line[2])


def point_guard(p: Player) -> Optional[Found]:
    """How many more assists than kills, for somebody who has a lot of them."""
    line = _kills_and_assists(p)
    return (line[1] - line[0], line[2]) if line and line[1] >= 8 else None


def reliable(p: Player) -> Optional[Found]:
    """Percent of the rounds with a kill, an assist, a trade or their life, which is KAST."""
    n = p.facts.useful[p.i]
    if p.facts.rounds < 13:
        return None
    return 100 * n / p.facts.rounds, (f"useful in {n}/{p.facts.rounds} rounds",
                                      f"useful {n}/{p.facts.rounds} rounds")


def full_service(p: Player) -> Found:
    """Both plants and defuses."""
    n, m = p.facts.plants[p.i], p.facts.defuses[p.i]
    return min(n, m), f"{n} plant{'s' * (n != 1)}, {m} defuse{'s' * (m != 1)}"


def assists(p: Player) -> Found:
    return _some(p.facts.assists[p.i], "an assist", "{} assists")


def plants(p: Player) -> Found:
    n = p.facts.plants[p.i]
    return n, f"planted {times(n)}"


def defuses(p: Player) -> Found:
    n = p.facts.defuses[p.i]
    return n, f"defused {times(n)}"


def survived(p: Player) -> Found:
    return _some(p.facts.survived[p.i], "survived a round", "survived {} rounds")


def taken(p: Player) -> Optional[Found]:
    return p.total("taken", "took {} damage")


def vibes(p: Player) -> Found:
    return _some(p.facts.rounds, "a round of vibes", "{} rounds of vibes")


# --- how they did it --------------------------------------------------------

def sidearm(p: Player) -> Found:
    return p.count(lambda k: k.weapon in SIDEARMS, "a sidearm kill", "{} sidearm kills")


def ability(p: Player) -> Found:
    return p.count(lambda k: k.weapon is None, "an ability kill", "{} ability kills")


def with_gun(*names: str) -> Callable[[Player], Found]:
    def find(p: Player) -> Found:
        n = sum(p.guns[name] for name in names)
        label = max(names, key=lambda name: p.guns[name])
        return _some(n, f"a {label} kill", f"{{}} {label} kills")
    return find


def one_bullet(p: Player) -> Optional[Found]:
    """Two enemies in one line: killed by the same gun in the same millisecond."""
    shots = [n for n in Counter((k.round, k.t, k.weapon) for k in p.kills
                                if k.weapon and k.weapon not in SPREAD).values() if n > 1]
    if not shots:
        return None
    return len(shots), f"{max(shots)} kills, 1 bullet"


def bargain(p: Player) -> Optional[Found]:
    """Credits under ``CHEAP`` for a kill, so that less is more."""
    price = p.price()
    return None if price is None or p.totals["kills"] < 12 else (
        CHEAP - price, f"{price:,.0f} credits a kill")


def evil_twin(p: Player) -> Optional[Found]:
    """As many kills as the enemy on the same agent, if it is more than a few."""
    behind = temu(p)
    return (1, behind[1]) if behind and behind[0] == 0 and p.totals["kills"] >= 10 else None


def real_agent(p: Player) -> Optional[Found]:
    behind = temu(p)
    return behind and (-behind[0], behind[1])


def denied(p: Player) -> Found:
    """Killed an enemy who had four kills and somebody left to kill."""
    return p.count(lambda k: k.left > 0 and [
        other.t < k.t for other in p.facts.kills
        if other.round == k.round and other.killer == k.victim] == [True] * 4,
        "stopped an ace", "stopped {} aces")


def _in_time(p: Player, kind: str, words: str) -> Optional[Found]:
    """Seconds under 10 that were left, so that less is more."""
    left = min((h.left for h in p.handled(kind) if h.left >= 0), default=None)
    return None if left is None else (
        10 - left / 1000, f"{words}, {left / 1000:.1f}s left")


def last_second(p: Player) -> Optional[Found]:
    return _in_time(p, "defuse", "defused")


def kobe(p: Player) -> Optional[Found]:
    far = max((k.metres for k in p.kills if k.weapon is None and k.metres is not None), default=None)
    return None if far is None else (far, f"{far:.0f} m ability kill")


def blink(p: Player) -> Optional[Found]:
    """Seconds under 10 for three kills."""
    fast = min((c.t - a.t for kills in _by_round(p.kills).values()
                for a, c in zip(kills, kills[2:])), default=None)
    return None if fast is None else (10 - fast / 1000, (
        "3 kills at once" if fast < 50 else f"3 kills in {fast / 1000:.1f}s"))


def unarmoured(p: Player) -> Optional[Found]:
    if not p.half:
        return None

    def bare(k: Kill) -> bool:
        gear = p.gear(k.round)
        return k.round not in (1, p.half + 1) and gear is not None and gear[3] is None
    return p.count(bare, "a kill, no shield", "{} kills, no shield")


def arena(p: Player) -> Found:
    return p.count(lambda k: k.arena, "won an Iso duel", "won {} Iso duels")


def ace_thief(p: Player) -> Optional[Found]:
    robbed = []
    for kills in _by_round([k for k in p.facts.kills if p.facts.team[k.killer] == p.team]).values():
        owner = kills[0].killer
        if (len(kills) == 5 == len({k.victim for k in kills}) and kills[-1].killer == p.i != owner
                and all(k.killer == owner for k in kills[:4])):
            robbed.append(owner)
    return (len(robbed), (f"stole {p.who(robbed[-1])}'s ace", "stole a friend's ace")) if robbed else None


def yoink(p: Player) -> Found:
    """One bullet that wasn't to the head was enough, because others had done the rest."""
    return p.count(lambda k: k.weapon is not None and k.weapon not in ONE_HIT and bool(k.helpers)
                   and k.hits is not None and sum(k.hits) == 1 and not k.hits[0],
                   "a stolen kill", "{} stolen kills")


def commitment(p: Player) -> Found:
    """Different guns they got a kill with."""
    n = len(p.guns) - ("Melee" in p.guns)
    return n, f"kills with {n} guns"


def soulmates(p: Player) -> Optional[Found]:
    if len(p.kills) < 12 or not p.guns:
        return None
    gun, n = max(p.guns.items(), key=lambda gn: (gn[1], gn[0]))
    return 100 * n / len(p.kills), (f"{n}/{len(p.kills)} {gun} kills", f"{n} {gun} kills")


def complicated(p: Player) -> Optional[Found]:
    ours, theirs = Counter(k.victim for k in p.kills), Counter(k.killer for k in p.lost)
    foe, n = _most(Counter({j: n for j, n in ours.items() if theirs[j] == n}))
    return (n, (f"{n}-{n} in duels vs {p.who(foe)}", f"{n}-{n} duels vs 1 foe")) if n else None


def clingy(p: Player) -> Optional[Found]:
    """Percent of the kills, plants and defuses during which they were together."""
    close, alive = company(p.facts, p.i)
    mate, n = _most(close)
    if not n or alive < SEEN:
        return None
    return 100 * n / alive, (
        f"{times(n)} near {p.who(mate)}", f"{times(n)} near 1 ally", f"{times(n)} together")


def lease(p: Player) -> Found:
    n = _crowd([k.spot for k in p.kills if k.weapon])
    return n, f"1 spot, {n} kills"


def haunting(p: Player) -> Found:
    return p.count(lambda k: k.dead, "a kill while dead", "{} kills while dead")


def retirement(p: Player) -> Optional[Found]:
    saved = max((gear[1] for gear in map(p.gear, range(1, p.facts.rounds + 1)) if gear), default=None)
    return None if saved is None else (saved, f"sat on {saved:,} credits")


def thrift(p: Player) -> Found:
    """Kills with another gun than the one they had when the round began."""
    def found(k: Kill) -> bool:
        gear = p.gear(k.round)
        return k.weapon in BIG_GUNS and bool(gear) and gear[2] not in (None, k.weapon)
    return p.count(found, "a looted-gun kill", "{} looted-gun kills")


def kneecaps(p: Player) -> Found:
    return p.count(lambda k: k.weapon is not None and k.weapon not in SHOTGUNS and not k.helpers
                   and k.hits is not None and not any(k.hits[:2]) and k.hits[2] > 0,
                   "a kill, all leg shots", "{} kills, all leg shots")


def procrastinator(p: Player) -> Optional[Found]:
    return _in_time(p, "plant", "planted")


# --- teasing, about the match and never about the person --------------------

def first_deaths(p: Player) -> Found:
    n = sum(k.opening for k in p.lost)
    return n, f"died first {times(n)}"


def priciest(p: Player) -> Optional[Found]:
    value = max((gear[0] for gear in (p.gear(d.round) for d in p.deaths) if gear), default=None)
    return None if value is None else (value, f"lost {value:,} in gear")


def temu(p: Player) -> Optional[Found]:
    """How many more kills the enemy on the same agent has."""
    if p.twin is None:
        return None
    mine, theirs = (p.facts.lines[i].kills for i in (p.i, p.twin))
    return None if None in (mine, theirs) else (
        theirs - mine, f"{mine} kill{'s' * (mine != 1)}, theirs {theirs}")


def trust_fund(p: Player) -> Optional[Found]:
    price = p.price()
    return None if price is None else (price, (
        f"{price:,.0f} credits a kill", f"{price / 1000:.0f}k credits a kill"))


def chef(p: Player) -> Optional[Found]:
    foe, n = _most(Counter(k.killer for k in p.lost))
    return (n, (f"{n} death{'s' * (n != 1)} to {p.who(foe)}", f"{n} deaths to 1 foe")) if n else None


def left_on_read(p: Player) -> Found:
    """Deaths next to a teammate that nobody traded."""
    n = sum(d.killer is not None and d.tradeable and not d.traded and bool(d.near)
            and d.near[0][0] <= NEXT_TO for d in p.deaths)
    return _some(n, "a death, no help", "{} deaths, no help")


def bystander(p: Player) -> Found:
    """Teammates who died next to them, to an enemy they didn't get that round."""
    got = {(k.round, k.victim) for k in p.kills}
    n = sum(d.victim in p.mates and d.killer is not None and (d.round, d.killer) not in got
            and any(j == p.i and far <= NEXT_TO for far, j in d.near) for d in p.facts.deaths)
    return _some(n, "stood by a death", "stood by {} deaths")


def beeping(p: Player) -> Found:
    n = sum(d.spike for d in p.deaths)
    return n, f"blown up {times(n)}"


def left_chat(p: Player) -> Optional[Found]:
    far = max((d.near[0][0] for d in p.deaths
               if d.killer is not None and len(d.near) >= 3), default=None)
    return None if far is None else (far, f"died {far:.0f} m from us")


def passenger(p: Player) -> Optional[Found]:
    """How many percent of the team's kills are missing to an even share."""
    kills = [p.facts.lines[i].kills for i in (p.i, *p.mates)]
    if not p.won or None in kills or not sum(kills):
        return None
    return 100 / len(kills) - 100 * kills[0] / sum(kills), (
        f"won with {kills[0]} kill{'s' * (kills[0] != 1)}")


def refund(p: Player) -> Found:
    gears = {n: p.gear(n) for n in range(1, p.facts.rounds + 1)}
    n = sum(bool(gear) and gear[0] >= FULL_BUY and gear[3] is not None and not p.by_round[number]
            for number, gear in gears.items())
    return _some(n, "a full buy, 0 kills", "{} full buys, 0 kills")


def allergic(p: Player) -> Optional[Found]:
    """Percent of the hits that weren't to the head."""
    hits = p.hits()
    return None if hits is None else (100 - 100 * hits[0] / sum(hits),
                                     f"{hits[0]} head{'s' * (hits[0] != 1)} in {sum(hits)} hits")


def empty_calories(p: Player) -> Optional[Found]:
    rounds = p.facts.replay["rounds"]
    n = sum(rounds[k.round - 1]["win"] not in (p.team, None) for k in p.kills)
    if len(p.kills) < 10:
        return None
    return 100 * n / len(p.kills), f"{n}/{len(p.kills)} kills in vain"


def vegan(p: Player) -> Found:
    best = longest(not p.by_round[number] for number in range(1, p.facts.rounds + 1))
    return best, f"no kill for {best} rounds"


def peaked(p: Player) -> Optional[Found]:
    if not p.half or p.facts.rounds < 2 * p.half - 4:
        return None                     # too little of a second half to compare
    before, after = p.halves()
    return before - after, _early_and_late(before, after)


def groundhog(p: Player) -> Found:
    n = _crowd([d.spot for d in p.deaths if d.killer is not None])
    return n, f"1 spot, {n} deaths"


def back_pain(p: Player) -> Optional[Found]:
    kills = p.facts.lines[p.i].kills
    return None if p.won is not False or kills is None else (kills, f"{kills} kills, still lost")


def peek(p: Player) -> Found:
    n = sum(k.weapon == "Operator" for k in p.lost)
    return n, f"{n} death{'s' * (n != 1)} to an Op"


def hr(p: Player) -> Optional[Found]:
    killed = [victim for killer, victim in p.facts.betrayed if killer == p.i]
    return (len(killed), (f"killed their own {p.who(killed[-1])}", "killed a teammate")
            ) if killed else None


def one_shot(p: Player) -> Optional[Found]:
    """Enemies they nearly killed, and nobody finished that round."""
    if p.facts.damage is None:
        return None
    fell = {(d.round, d.victim) for d in p.facts.deaths}
    n = sum(who == p.i and much >= ONE_SHOT and (number, foe) not in fell
            for number, hurt in enumerate(p.facts.damage, 1) for (who, foe), much in hurt.items())
    return n, f"left {n} nearly dead"


def pacifist(p: Player) -> Optional[Found]:
    """Rounds in which they hurt no enemy."""
    if p.facts.damage is None:
        return None
    n = sum(all(who != p.i for who, _ in hurt) for hurt in p.facts.damage)
    return n, f"{n} harmless rounds"
