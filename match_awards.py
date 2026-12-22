"""One award per squad member, always true, and always flattering or funny, and
what else stood out that no award was left for (``more``).

Every rule counts one thing. Whoever in the squad did it most may get the
award, never anyone else, so "Door kicker" is always the one with the most
first kills. Rules are compared by how unusual the number is for a squad's
best, measured over real matches, and the set of awards that stands out most
as a whole wins (``awards``). That way they change from match to match, and a
quiet game still ends in something that player really did.

There is no rule for something only bad, and none for what the match card
already shows in its columns (kills, ACS, headshots, KAST).

No Discord, network, database or drawing here.
"""

from collections import Counter
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple

from match_facts import Facts, Kill

SIDEARMS = frozenset({"Classic", "Shorty", "Frenzy", "Ghost", "Sheriff", "Bandit"})
# Guns with a title of their own. Rifles are left out: everyone gets rifle kills.
GUNS = {
    "Operator": "Op diff", "Sheriff": "New sheriff in town", "Judge": "Judge and jury",
    "Odin": "Bullet hose", "Ares": "Bullet hose", "Marshal": "Marshal law",
    "Outlaw": "Wanted outlaw", "Guardian": "One-tap club", "Spectre": "Run and gun",
    "Stinger": "Killer bee", "Bulldog": "Bulldog believer", "Bucky": "Buckeroo",
    "Warden": "Prison warden",
}
RICHER = 1_500                  # credits of gear more than you counts as richer
PER = 20                        # counts are compared as if every match had this many rounds
LEAD_BONUS = 0.25               # for being the only one with the best number
MORE = 3                        # lines about what else stood out
STANDS_OUT = 0.5                # how far from usual to great it has to be
UPSET, GREAT_UPSET = 7_250, 14_400      # like usual and great, for a team's biggest one


class Award(NamedTuple):
    key: str
    title: str
    text: str


Found = Tuple[float, str]       # the number, and the words for it


class Rule(NamedTuple):
    """``find`` gives a player's number and the words for it, or None.

    ``totals`` rules read the final scoreboard, so they work without the times
    of the kills. ``usual`` and ``great`` are what the best of a squad typically has (the
    middle and the top tenth of 94 real squads), per ``PER`` rounds if
    ``rate``. Under ``least`` it isn't worth a mention however short the match,
    and beyond ``most`` times as far above usual as great is, it stops counting
    for more, so that one odd number can't push out everything else. A ``rare``
    one is worth telling of whoever did it, not only of who did it most.
    """
    key: str
    title: str
    find: Callable[["_Player"], Optional[Found]]
    usual: float
    great: float
    least: float
    rate: bool = True
    totals: bool = False
    most: float = 2
    rare: bool = False


class _Player:
    """What the rules ask about one player."""

    def __init__(self, facts: Facts, i: int, who: Callable[[int], str]) -> None:
        self.facts, self.i, self.who = facts, i, who
        self.kills: List[Kill] = [k for k in facts.kills if k.killer == i]
        self.by_round = Counter(k.round for k in self.kills)
        self.guns = Counter(k.weapon for k in self.kills if k.weapon)
        self.totals = facts.totals[i] or {}
        self.half = facts.replay.get("half")

    def total(self, key: str, words: str) -> Optional[Found]:
        value = self.totals.get(key)
        return None if value is None else (value, words.format(f"{value:,}"))

    def count(self, test: Callable[[Kill], bool], one: str, many: str) -> Found:
        n = sum(map(test, self.kills))
        return n, one if n == 1 else many.format(n)

    def side(self, attacking: bool) -> Found:
        rounds, team = self.facts.replay["rounds"], self.facts.team[self.i]
        sides = Counter((rounds[k.round - 1]["atk"] == team) for k in self.kills
                        if rounds[k.round - 1]["atk"])
        n = sides[attacking]
        return n, f"{n} kills on {'attack' if attacking else 'defense'}"


def _times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def _best_round(p: _Player) -> Optional[Found]:
    if not p.by_round:
        return None
    number, n = max(p.by_round.items(), key=lambda rn: (rn[1], rn[0]))
    return n, f"{n} kill{'s' * (n > 1)} in round {number}"


def _ace(p: _Player) -> Optional[Found]:
    found = _best_round(p)
    return found if found and found[0] >= 5 else None


def _clutch(p: _Player) -> Optional[Found]:
    won = [s for s in p.facts.stands if s.player == p.i and s.won]
    if not won:
        return None
    best = max(won, key=lambda s: (s.size, s.round))
    text = f"won a 1v{best.size} in round {best.round}"
    return best.size + 0.5 * (len(won) - 1), text


def _last_alive(p: _Player) -> Found:
    n = sum(s.player == p.i for s in p.facts.stands)
    return n, f"the last one alive {_times(n)}"


def _openings(p: _Player) -> Found:
    n = sum(k.opening and p.i in (k.killer, k.victim) for k in p.facts.kills)
    return n, f"in {n} of {p.facts.rounds} opening duels"


def _victim(p: _Player) -> Optional[Found]:
    if not p.kills:
        return None
    victim, n = max(Counter(k.victim for k in p.kills).items(), key=lambda vn: (vn[1], -vn[0]))
    # The name goes last: one written from right to left would pull a number
    # that follows it to its other side.
    return n, f"{n} kills on {p.who(victim)}"


def _giant(p: _Player) -> Optional[Found]:
    lines = p.facts.lines
    foes = [j for j, team in enumerate(p.facts.team)
            if team != p.facts.team[p.i] and lines[j].kills is not None]
    if not foes:
        return None
    top = max(foes, key=lambda j: (lines[j].kills, lines[j].acs or 0))
    n = sum(k.victim == top for k in p.kills)
    return n, f"killed their top fragger {_times(n)}"


def _wingman(p: _Player) -> Optional[Found]:
    helped = Counter(k.killer for k in p.facts.kills if p.i in k.helpers)
    if not helped:
        return None
    mate, n = max(helped.items(), key=lambda mn: (mn[1], -mn[0]))
    return n, f"set up {n} kills for {p.who(mate)}"


def _far(p: _Player) -> Optional[Found]:
    far = max((k.metres for k in p.kills if k.metres is not None), default=None)
    return None if far is None else (far, f"a kill from {far:.0f} m away")


def _early(p: _Player) -> Optional[Found]:
    """Seconds under 10, so that earlier is more."""
    first = min((k.t for k in p.kills if k.t > 0), default=None)
    return None if first is None else (
        10 - first / 1000, f"a kill {first / 1000:.1f}s into a round")


def _streak(p: _Player) -> Found:
    best = run = 0
    for number in range(1, p.facts.rounds + 1):
        run = run + 1 if p.by_round[number] else 0
        best = max(best, run)
    return best, f"a kill in {best} rounds straight"


def _second_wind(p: _Player) -> Optional[Found]:
    if not p.half:
        return None
    before = sum(k.round <= p.half for k in p.kills)
    after = sum(p.half < k.round <= 2 * p.half for k in p.kills)
    return after - before, f"{after} kills after half-time, {before} before"


def _overtime(p: _Player) -> Optional[Found]:
    if not p.half or p.facts.rounds <= 2 * p.half:
        return None
    return p.count(lambda k: k.round > 2 * p.half, "a kill in overtime", "{} kills in overtime")


def _five_rounds(last: bool) -> Callable[[_Player], Optional[Found]]:
    """The start or the end of a match long enough to have a middle."""
    def find(p: _Player) -> Optional[Found]:
        if p.facts.rounds < 13:
            return None
        start = p.facts.rounds - 5 if last else 0
        return p.count(lambda k: start < k.round <= start + 5, "a kill",
                       "{} kills in the %s 5 rounds" % ("last" if last else "first"))
    return find


def _pistols(p: _Player) -> Optional[Found]:
    if not p.half:
        return None
    return p.count(lambda k: k.round in (1, p.half + 1), "a pistol round kill",
                   "{} kills in the pistol rounds")


def _robin_hood(p: _Player) -> Found:
    def richer(k: Kill) -> bool:
        buys = p.facts.replay["rounds"][k.round - 1]["buy"]
        return bool(buys and buys[k.killer] and buys[k.victim]
                    and buys[k.victim][0] - buys[k.killer][0] >= RICHER)
    return p.count(richer, "a kill on a richer player", "{} kills on richer players")


def _survived(p: _Player) -> Found:
    n = p.facts.survived[p.i]
    return n, f"alive at the end of {n} rounds"


def _damage(p: _Player) -> Optional[Found]:
    adr = p.facts.lines[p.i].adr
    return None if adr is None else (adr, f"{adr} damage a round")


def _spike(counter: str, one: str, many: str) -> Callable[[_Player], Found]:
    def find(p: _Player) -> Found:
        n = getattr(p.facts, counter)[p.i]
        return n, one if n == 1 else many.format(_times(n))
    return find


def _gun(names: Tuple[str, ...]) -> Callable[[_Player], Found]:
    def find(p: _Player) -> Found:
        n = sum(p.guns[name] for name in names)
        label = max(names, key=lambda name: p.guns[name])
        return n, f"{n} {label} kills"
    return find


RULES: Tuple[Rule, ...] = (
    # Rare enough to be told whenever they happen
    Rule("ace", "Ace", _ace, 2, 3, 5, rate=False, most=3, rare=True),
    Rule("knife", "Up close and personal", lambda p: p.count(
        lambda k: k.weapon == "Melee", "a knife kill", "{} knife kills"), 0, .6, 1, rate=False,
        rare=True),
    Rule("ninja", "Ninja", _spike("ninjas", "defused with an enemy still alive",
                                  "defused {} with an enemy alive"), .4, 1.2, 1, rate=False,
         rare=True),
    Rule("clutch", "Clutch gene", _clutch, 1.5, 3, 2, rate=False, rare=True),
    Rule("army", "One-person army", _best_round, 3.6, 5, 4, rate=False, rare=True),
    # Fights
    Rule("first_kills", "Door kicker", lambda p: p.count(
        lambda k: k.opening, "a first kill", "{} first kills"), 4, 6.3, 3),
    Rule("openings", "First on the scene", _openings, 7.3, 9.5, 5),
    Rule("trades", "Bodyguard", lambda p: p.count(
        lambda k: k.avenged is not None, "traded a teammate", "traded {} teammates"), 3.6, 5.6, 3),
    Rule("last_alive", "Final boss", _last_alive, 4.3, 6.7, 4),
    Rule("doubles", "Double trouble", lambda p: (
        sum(n >= 2 for n in p.by_round.values()),
        f"2+ kills in {sum(n >= 2 for n in p.by_round.values())} rounds"), 6.4, 8.3, 4),
    Rule("streak", "On fire", _streak, 6, 8, 5, rate=False),
    Rule("victim", "Rent free", _victim, 6, 8, 5),
    Rule("giant", "Giant slayer", _giant, 5, 6.7, 4),
    Rule("damage", "Wrecking ball", _damage, 194, 240, 150, rate=False, totals=True),
    Rule("robin_hood", "Robin Hood", _robin_hood, 3.6, 5.6, 3),
    Rule("far", "Eagle eye", _far, 45, 53.5, 40, rate=False),
    Rule("early", "Early bird", _early, 6.4, 7.6, 5, rate=False),
    # When it mattered
    Rule("overtime", "Overtime hero", _overtime, 5, 9, 4, rate=False),
    Rule("closer", "Closer", _five_rounds(last=True), 6, 9, 5, rate=False),
    Rule("starter", "Fast starter", _five_rounds(last=False), 6, 9, 5, rate=False),
    Rule("second_wind", "Second wind", _second_wind, 3, 9, 4, rate=False),
    Rule("pistols", "Pistol pro", _pistols, 3, 5, 3, rate=False),
    Rule("post_plant", "Post-plant pro", lambda p: p.count(
        lambda k: k.planted, "a kill", "{} kills with the spike down"), 8, 10.6, 5),
    Rule("attack", "Siege engine", lambda p: p.side(True), 10.7, 16.7, 8),
    Rule("defense", "Brick wall", lambda p: p.side(False), 12, 17.4, 8),
    # For the team
    Rule("wingman", "Wingman", _wingman, 4.3, 7, 3),
    Rule("plants", "Delivery driver", _spike("plants", "planted the spike once",
                                             "planted the spike {}"), 3.5, 6, 3),
    Rule("defuses", "Bomb squad", _spike("defuses", "defused the spike once",
                                         "defused the spike {}"), 1, 2.2, 2),
    Rule("casts", "Utility belt", lambda p: p.total("casts", "used {} abilities"), 62, 82, 30,
         totals=True),
    Rule("taken", "Human shield", lambda p: p.total("taken", "soaked up {} damage"),
         3300, 3950, 1500, totals=True),
    Rule("spent", "Big spender", lambda p: p.total("spent", "spent {} credits"),
         57000, 66000, 20000, totals=True),
    Rule("survived", "Nine lives", _survived, 7.5, 11.5, 4),
    # How they did it
    Rule("sidearm", "Pocket rocket", lambda p: p.count(
        lambda k: k.weapon in SIDEARMS, "a kill", "{} kills with a sidearm"), 4.3, 6.7, 3),
    Rule("ability", "Power user", lambda p: p.count(
        lambda k: k.weapon is None, "a kill", "{} kills with abilities"), 2.2, 5, 2),
) + tuple(
    Rule(f"gun:{title}", title, _gun(tuple(g for g, t in GUNS.items() if t == title)), 2, 4.5, 3)
    for title in dict.fromkeys(GUNS.values())
)

# True of the player by themselves, for whoever led nothing worth telling.
# They only win against each other, in this order.
PERSONAL: Tuple[Tuple[str, str, Callable[[_Player], Optional[Found]], float], ...] = (
    ("hat_trick", "Hat-trick", _best_round, 3),
    ("rival", "Personal rival", _victim, 4),
    ("trusty", "Trusty tools", lambda p: (
        (max(p.guns.values()), "{1} {0} kills".format(*max(
            p.guns.items(), key=lambda gn: (gn[1], gn[0])))) if p.guns else None), 5),
    ("helper", "Team player", lambda p: (
        p.facts.assists[p.i], f"{p.facts.assists[p.i]} assists"), 3),
    ("double", "Two for one", _best_round, 2),
    ("steady", "Still standing", _survived, 3),
)


def _strength(rule: Rule, value: float, rounds: int) -> float:
    x = value * PER / rounds if rule.rate else value
    return (x - rule.usual) / (rule.great - rule.usual)


def _counted(facts: Facts, players: Dict[int, _Player]
             ) -> Iterator[Tuple[Rule, Dict[int, Found]]]:
    """Each rule with everyone whose number is worth a mention. When not every
    kill is known, only the rules that read the scoreboard."""
    for rule in RULES if facts.rounds else ():
        if facts.complete or rule.totals:
            found = {i: rule.find(p) for i, p in players.items()}
            yield rule, {i: f for i, f in found.items()
                         if f and f[0] >= rule.least and f[0] > 0}


def awards(facts: Facts, squad: List[int], who: Callable[[int], str]) -> Dict[int, Award]:
    """One award for each of ``squad``, no two the same. ``who`` names a player.
    When not every kill is known, only for whom the scoreboard has one."""
    squad = squad[:8]
    if not facts.rounds:
        return {}
    players = {i: _Player(facts, i, who) for i in squad}
    offers: List[List[Tuple[float, int, Award]]] = []       # per award: score, player, award
    for rule, found in _counted(facts, players):
        if not found:
            continue
        best = max(value for value, _ in found.values())
        leaders = [i for i, (value, _) in found.items() if value == best]
        # Within reach of a squad's usual best is worth something, more is worth more.
        score = 1.5 + min(max(_strength(rule, best, facts.rounds), -1), rule.most)
        score += LEAD_BONUS * (len(leaders) == 1)
        offers.append([(score, i, Award(rule.key, rule.title, found[i][1])) for i in leaders])
    for rank, (key, title, find, least) in enumerate(PERSONAL if facts.complete else ()):
        found = {i: find(p) for i, p in players.items()}
        offers.append([(.4 - .05 * rank, i, Award(key, title, f[1]))
                       for i, f in found.items() if f and f[0] >= least])
    for i in squad:     # nobody goes home empty-handed
        offers.append([(0, i, Award("support", "Moral support",
                                    f"{facts.rounds} rounds of good vibes"))])

    # The best way to hand them out: after each award, the best total for every
    # set of players who have one.
    best_for: Dict[frozenset, Tuple[float, Dict[int, Award]]] = {frozenset(): (0, {})}
    for offer in offers:
        for have, (total, given) in list(best_for.items()):
            for score, i, award in offer:
                now = have | {i}
                if i not in have and total + score > best_for.get(now, (-1, None))[0]:
                    best_for[now] = total + score, {**given, i: award}
    given = best_for[frozenset(squad)][1]
    return given if facts.complete else {
        i: award for i, award in given.items() if award.key != "support"}


def more(facts: Facts, squad: List[int], who: Callable[[int], str],
         given: Dict[int, Award]) -> List[Tuple[int, Award]]:
    """What stood out as well, most of all first: the best number of the squad
    that got no award, and any rare feat. One line a player and one a rule."""
    told = {(i, award.text) for i, award in given.items()}
    taken = {award.key for award in given.values()}
    feats = []
    for rule, found in _counted(facts, {i: _Player(facts, i, who) for i in squad[:8]}):
        best = max((value for value, _ in found.values()), default=0)
        for i, (value, text) in found.items():
            strength = _strength(rule, value, facts.rounds)
            if (strength >= STANDS_OUT and (i, text) not in told
                    and (rule.rare or (value == best and rule.key not in taken))):
                feats.append((min(strength, rule.most), i, Award(rule.key, rule.title, text)))
    feats.sort(key=lambda feat: -feat[0])
    lines: List[Tuple[int, Award]] = []
    for _, i, award in feats:
        if all(i != j and award.key != other.key for j, other in lines):
            lines.append((i, award))
    return lines[:MORE]


def upset(facts: Facts, team: str) -> Optional[str]:
    """The round ``team`` won against the most gear, if it was a lot more."""
    foe = next((t for t in facts.team if t != team), None)
    best = None
    for number, rnd in enumerate(facts.replay["rounds"], 1):
        ours, theirs = facts.loadout(number, team), facts.loadout(number, foe) if foe else None
        if rnd["win"] == team and ours is not None and theirs is not None:
            best = max(best or (0, 0), (theirs - ours, number))
    if not best or best[0] < UPSET + STANDS_OUT * (GREAT_UPSET - UPSET):
        return None
    return f"won round {best[1]} with {best[0]:,} credits less gear"
