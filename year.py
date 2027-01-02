"""A year of the people of a server: what they did together, and what to call each
of them for it.

The matches say all of it, competitive games only: the saved rows of the linked
players and the replays of their matches. Queues say nothing, because they are
opened for other games and for the gym too, and stay open for days.

Not every match has a replay and the bot may have missed some, so a player is told
apart by how often something happens in a round and never by how often it happened.
That has to be more than luck (``SURE``), measured by how much it changes from match
to match. Records are what they are, but only of matches that were really seen, and a
count that misses some of them says so with a "+" or "at least".

It is for fun and for everybody: what is told is mostly to be proud of or good to know,
and no list of facts teases more than ``TEASES`` times.

No Discord, network, database or drawing here.
"""

from collections import Counter
from datetime import date, datetime, timedelta, tzinfo
from itertools import combinations, permutations
from typing import (Any, Callable, Container, Dict, FrozenSet, Iterable, Iterator, List, NamedTuple,
                    Optional, Sequence, Tuple)

import coach
import player_facts
import sessions
from award_player import Found, Player
from award_rules import ANYBODY, PERSONAL, RULES, alike
from match_facts import COMEBACK, Facts, backing, flow
from player_facts import Group, Record, grouped, record

MIN_TOGETHER = 20               # matches of a squad before its year is worth telling
MIN_PART = 10                   # ...and of a player with the others, to be part of it
MIN_GAMES = 20                  # matches behind a number before it is compared
MIN_PAIR = 20                   # matches of two players before their record says something
MIN_HALF = 30                   # matches in each half of a year, to compare the two
SURE = 3.0                      # standard errors from the others before it isn't luck
MIN_MAP = 8                     # matches on a map before it is somebody's best or worst
GREAT_CLUTCH = 3                # enemies left before winning alone is a record
FAITHFUL = .3                   # of the kills with one gun before it is somebody's
LONG_RUN, LONG_DAY = 4, 5       # results in a row, and matches in a day, that are a lot
OUTNUMBERED = 4                 # against one enemy, when losing a round is worth remembering
HABIT = 3                       # times before something is one
MAIN = .4                       # of their matches with one agent before it is theirs
REGULATION = 24                 # rounds before overtime
TEASES = 1                      # jokes at somebody's cost in a list of facts
OWN_MOMENTS = 2                 # of a player, next to what else there is to know
VANDAL = 2_900                  # credits
RIFLES = ("Vandal", "Phantom")
MANY_AGENTS = 10                # before it is worth saying how many they played
ACE = 5                         # kills in a round
SMALL_HOURS = 6                 # until then a night belongs to the day before

Row = Dict[str, Any]
Matches = Dict[str, Dict[int, Row]]         # by match, the rows of whoever it is about
Load = Callable[[str], Optional[dict]]      # a match's replay, by its id
Parts = Dict[int, List[Tuple[float, float]]]    # per player, the top and bottom of each match


class Fact(NamedTuple):
    """Something to tell of the year, with the drawing of an accolade (``key``). In its
    ``text``, {0} and {1} stand for the names of ``users``. It is about an agent, a map or
    a gun, whichever it has."""
    key: str
    title: str
    value: str
    text: str
    users: Tuple[int, ...] = ()
    agent: str = ""
    map: str = ""
    gun: str = ""
    tease: bool = False


class Title(NamedTuple):
    """What a player gets for their year, and why."""
    key: str
    title: str
    text: str
    tease: bool = False


class Pair(NamedTuple):
    users: Tuple[int, int]
    record: Record

    @property
    def matches(self) -> int:
        return sum(self.record)


class Fun(NamedTuple):
    """What nobody asked for."""
    spent: int                          # credits
    whole: bool                         # or else some matches are missing from these numbers
    facts: Tuple[Fact, ...]             # the best first

    @property
    def vandals(self) -> int:
        """How many the credits would have bought."""
        return self.spent // VANDAL


class Squad(NamedTuple):
    """What the linked players of a server did together."""
    members: Tuple[int, ...]            # whoever was there most comes first
    nights: int
    matches: int
    rounds: int
    kills: int
    days: Dict[date, int]               # matches on each day somebody played with others
    maps: Tuple[Group, ...]             # the best record first
    closest: Pair                       # the two with the most matches
    pairs: Tuple[Fact, ...]             # what there is to say of the others
    records: Tuple[Fact, ...]
    moments: Tuple[Fact, ...]           # one for each, the most remarkable first
    fun: Optional[Fun]                  # None without a replay


class Person(NamedTuple):
    user: int
    agent: str                          # played most
    matches: int
    rounds: int
    kills: int
    record: Record
    agents: Tuple[Group, ...]           # the most played first
    maps: Tuple[Group, ...]
    titles: Tuple[Title, ...]
    facts: Tuple[Fact, ...]             # what else there is to tell, the best first
    fun: Optional[Fun]


class Year(NamedTuple):
    number: int
    squad: Optional[Squad]              # None when they hardly played together
    people: Dict[int, Person]


# ---------------------------------------------------------------------------
# Which matches
# ---------------------------------------------------------------------------

def in_year(rows: Iterable[Row], number: int, zone: tzinfo) -> List[Row]:
    """The full-length competitive games that began in a year, oldest first."""
    return [r for r in coach.ranked_games(rows)
            if coach.started(r).astimezone(zone).year == number]


def _night_of(at: datetime, zone: tzinfo) -> date:
    """The day a night began on: what goes on after midnight still belongs to it."""
    return (at.astimezone(zone) - timedelta(hours=SMALL_HOURS)).date()


def _day(day: date) -> str:
    return f"{day:%b} {day.day}"


def _clock(at: datetime) -> str:
    return f"{at.hour % 12 or 12}:{at:%M} {'am' if at.hour < 12 else 'pm'}"


# ---------------------------------------------------------------------------
# What a replay adds
# ---------------------------------------------------------------------------

class Seen(NamedTuple):
    """What is kept of a replay, which is too large to have all of them at once."""
    rounds: int
    results: Tuple[Optional[bool], ...]             # per round, as the squad lived it
    counts: Dict[int, Dict[str, float]]             # per player, by the key of a rule
    guns: Dict[int, Counter]
    spent: Dict[int, Optional[int]]                 # credits
    killers: Dict[int, Counter]                     # who killed them, as (number, agent)
    victims: Dict[int, Counter]                     # and whom they killed, by agent
    aces: Dict[int, int]
    moments: Dict[int, Dict[str, Found]]            # per player, by the key of a ``Moment``
    lobby: FrozenSet[str]                           # every agent in the match
    thrown: Dict[int, Tuple[int, str]]              # how many they were against the last enemy
    #                                                 who still won, and who that was
    clutches: Tuple[Tuple[int, int, int], ...]      # (enemies, round, player), only those won
    trades: Dict[Tuple[int, int], Tuple[int, int]]  # deaths avenged of how many, by pair
    assists: Dict[Tuple[int, int], int]


def _read(replay: dict, players: Dict[int, Row], squad: Container[int]) -> Optional[Seen]:
    """What each of ``players`` did in a match, and how it went for those of them who are in
    ``squad``, or None if its rounds aren't known."""
    facts = Facts(replay)
    if not facts.complete:
        return None
    index = {p[0]: i for i, p in enumerate(replay["players"])}
    at = {user: index[row["puuid"]] for user, row in players.items() if row["puuid"] in index}
    ours = [user for user in at if user in squad]
    if not ours:
        return None
    user_at = {i: user for user, i in at.items()}
    counts, guns, spent, killers, thrown = {}, {}, {}, {}, {}
    victims, aces, moments = {}, {}, {}
    for user, i in at.items():
        player = Player(facts, i, str)
        found = ((rule.key, rule.find(player)) for rule in RULES if rule.key in _COUNTED)
        counts[user] = {key: one[0] for key, one in found if one}
        guns[user] = Counter(k.weapon for k in facts.kills if k.killer == i and k.weapon)
        spent[user] = (facts.totals[i] or {}).get("spent")
        killers[user] = Counter((k.killer, facts.agent[k.killer]) for k in player.lost)
        victims[user] = Counter(facts.agent[k.victim] for k in player.kills)
        aces[user] = sum(n >= ACE for n in player.by_round.values())
        best = ((one.key, _RULES[one.key].find(player)) for one in MOMENTS)
        moments[user] = {key: one for key, one in best if one}
        thrown[user] = max(((s.size, facts.agent[s.player]) for s in facts.stands
                            if s.won and s.player in player.foes), default=(0, ""))
    deaths = Counter(d.victim for d in facts.deaths if d.killer is not None)
    helped, trades, assists = backing(facts), {}, {}
    for one, other in permutations(ours, 2):
        assists[one, other], avenged = helped.get((at[one], at[other]), (0, 0))
        trades[one, other] = avenged, deaths[at[other]]
    clutches = tuple((s.size, s.round, user_at[s.player]) for s in facts.stands
                     if s.won and s.player in user_at)
    return Seen(facts.rounds, flow(replay, facts.team[at[ours[0]]]).results, counts, guns, spent,
                killers, victims, aces, moments, frozenset(facts.agent), thrown, clutches, trades, assists)


class _Part(NamedTuple):
    """One player in one match."""
    seen: Seen
    user: int
    row: Row

    @property
    def agent(self) -> str:
        return self.row.get("agent") or ""

    @property
    def map(self) -> str:
        return _map(self.row)

    def count(self, key: str) -> int:
        return self.seen.counts[self.user].get(key, 0)


def _parts(matches: Matches, seen: Dict[str, Seen]) -> List[_Part]:
    return [_Part(seen[key], user, row) for key, squad in matches.items() if key in seen
            for user, row in squad.items() if user in seen[key].counts]


# ---------------------------------------------------------------------------
# What changed
# ---------------------------------------------------------------------------

MOVING = {"acs": "ACS", "adr": "damage", "kd": "K/D", "hs": "headshots", "kast": "KAST",
          "surv": "survival", "mk2": "multikills"}


class Change(NamedTuple):
    """A number that is clearly different in the second half of a year."""
    sure: float                         # standard errors between the two
    label: str
    values: str
    better: bool


def _error(one: coach.Usual, other: coach.Usual) -> float:
    return (one.spread ** 2 / one.bottom + other.spread ** 2 / other.bottom) ** .5


def _changes(games: Sequence[Row], zone: tzinfo) -> List[Change]:
    """The surest first."""
    halves: Tuple[List[Row], List[Row]] = [], []
    for row in games:
        halves[coach.started(row).astimezone(zone).month > 6].append(row)
    changes = []
    for key, label in MOVING.items():
        measure = player_facts.MEASURES[key]
        found = [[p for p in map(measure.parts, half) if p] for half in halves]
        if min(map(len, found)) < MIN_HALF:
            continue
        before, after = map(coach.usual, found)
        if before and after and _error(before, after):
            sure = (after.value - before.value) / _error(before, after)
            if abs(sure) >= SURE:
                values = [[one.text(half.value) for half in (before, after)]
                          for one in (measure._replace(decimals=0), measure)]
                # Decimals only when nothing else is different.
                changes.append(Change(abs(sure), label, " to ".join(
                    next((pair for pair in values if pair[0] != pair[1]), values[1])), sure > 0))
    return sorted(changes, key=lambda change: -change.sure)


# ---------------------------------------------------------------------------
# Titles
# ---------------------------------------------------------------------------

class Kind(NamedTuple):
    """Something to be known for. ``says`` can use: {value} a round, {match} in an
    average match, {every} how many rounds it takes, {percent} and {rest} of a hundred."""
    key: str
    says: str
    # A match's top and bottom, from its row and the player's main agent. Without it, the
    # accolade's own rule has counted in the replay.
    parts: Optional[Callable[[Row, str], Tuple[float, float]]] = None


def _rounds(games: Iterable[Row]) -> int:
    return sum(r["rounds_played"] for r in games)


def _hits(row: Row) -> float:
    return coach._sum(row, "headshots", "bodyshots", "legshots")


KINDS: Tuple[Kind, ...] = (
    Kind("damage", "{value} damage a round",
         lambda r, _: (coach._sum(r, "damage_made"), r["rounds_played"])),
    Kind("gun:One-tap club", "{percent}% headshots",
         lambda r, _: (coach._sum(r, "headshots"), _hits(r))),
    Kind("real_agent", "{percent}% of their matches", lambda r, main: (r.get("agent") == main, 1)),
    Kind("first_kills", "{match} first kills a match"),
    Kind("multikills", "3+ kills every {every} rounds"),
    Kind("trades", "avenges {match} a match"),
    Kind("last_alive", "last alive {match}x a match"),
    Kind("survived", "survives {percent}% of rounds"),
    Kind("plants", "{match} plants a match"),
    Kind("casts", "{match} abilities a match"),
    Kind("ability", "ability kill every {every} rounds"),
    Kind("sidearm", "{match} pistol kills a match"),
    Kind("taken", "hit for {value} a round"),
    Kind("gun:Op diff", "{match} Op kills a match"),
    Kind("gun:New sheriff in town", "{match} Sheriff kills a match"),
    Kind("gun:Judge and jury", "{match} Judge kills a match"),
    Kind("gun:Bullet hose", "{match} Odin kills a match"),
    Kind("gun:Marshal law", "{match} Marshal kills a match"),
    Kind("gun:Wanted outlaw", "{match} Outlaw kills a match"),
    Kind("gun:Run and gun", "{match} Spectre kills a match"),
    Kind("gun:Killer bee", "{match} Stinger kills a match"),
    Kind("gun:Bulldog believer", "{match} Bulldog kills a match"),
    Kind("gun:Buckeroo", "{match} Bucky kills a match"),
    Kind("gun:Prison warden", "{match} Warden kills a match"),
    # All in good fun
    Kind("allergic", "{rest}% headshots",
         lambda r, _: (_hits(r) - coach._sum(r, "headshots"), _hits(r))),
    Kind("legs", "{match} leg shots a match"),
    Kind("first_deaths", "dies first {match}x a match"),
    Kind("left_on_read", "no help {match}x a match"),
    Kind("bystander", "saw {match} die a match"),
)
_RULES = {rule.key: rule for rule in RULES}
# Accolades that are jokes, for the year of one player.
JOKES = ("refund", "vegan", "temu", "beeping")
_COUNTED = frozenset((*(kind.key for kind in KINDS if not kind.parts), *JOKES))
# What there is to say of anybody, without comparing them.
ANYBODYS = (("helper", "{match} assists a match"), ("support", "{total} rounds of vibes"))
_NAMES = {**{key: title for key, title, *_ in PERSONAL}, **{rule.key: rule.title for rule in ANYBODY}}


def _moved(change: Change) -> str:
    """The accolade for it."""
    return "second_wind" if change.better else "peaked"


class _Offer(NamedTuple):
    sure: float                         # standard errors from everybody else
    user: int
    title: Title


def _standing_out(found: Parts) -> Iterator[Tuple[int, float, float]]:
    """(player, standard errors, their value) of who has clearly more than the others."""
    enough = {user: own for user, own in found.items() if len(own) >= MIN_GAMES}
    for user, own in enough.items():
        rest = coach.usual([one for other in enough if other != user for one in enough[other]])
        mine = coach.usual(own)
        if mine and rest and _error(mine, rest):
            sure = (mine.value - rest.value) / _error(mine, rest)
            if sure >= SURE:
                yield user, sure, mine.value


def _number(value: float) -> str:
    return f"{value:.0f}" if value >= 9.95 else f"{value:.1f}".replace(".0", "")


def _said(says: str, value: float, rounds: float) -> str:
    """``rounds`` has an average match."""
    return says.format(value=f"{value:.0f}", match=_number(value * rounds),
                       every=f"{1 / value:.0f}", percent=f"{100 * value:.0f}",
                       rest=f"{100 - 100 * value:.0f}")


def _offers(games: Dict[int, List[Row]], agents: Dict[int, str], seen: Dict[str, Seen],
            changes: Dict[int, Sequence[Change]]) -> List[_Offer]:
    """Every title that somebody has clearly earned."""
    offers = []
    for kind in KINDS:
        rule, found = _RULES[kind.key], {}
        for user, own in games.items():
            if kind.parts:
                found[user] = [p for p in (kind.parts(r, agents[user]) for r in own) if p[1] > 0]
            else:
                counted = [(seen[r["match_id"]], user) for r in own if r["match_id"] in seen]
                found[user] = [(s.counts[u].get(kind.key, 0), s.rounds) for s, u in counted
                               if u in s.counts]
        for user, sure, value in _standing_out(found):
            rounds = _rounds(games[user]) / len(games[user])
            if "{match}" not in kind.says or value * rounds >= 1:
                offers.append(_Offer(sure, user, Title(
                    kind.key, rule.title.format(agent=agents[user]),
                    _said(kind.says, value, rounds), rule.tease)))
    for user, moved in changes.items():
        for change in moved[:1]:
            rule = _RULES[_moved(change)]
            offers.append(_Offer(change.sure, user, Title(
                rule.key, rule.title, f"{change.values} {change.label}", rule.tease)))
    return sorted(offers, key=lambda offer: -offer.sure)


def _mains(games: Dict[int, List[Row]]) -> Dict[int, Title]:
    """Who plays one agent all the time, and more than anyone else does."""
    played = {user: Counter(row["agent"] for row in own if row.get("agent")) for user, own in games.items()}
    mains = {}
    for user, own in played.items():
        agent, n = max(own.items(), key=lambda of: of[1], default=("", 0))
        share = n / len(games[user]) if n else 0
        if share >= MAIN and n >= MIN_GAMES and n > max(
                (other[agent] for them, other in played.items() if them != user), default=0):
            mains[user] = Title("real_agent", _RULES["real_agent"].title.format(agent=agent),
                                f"{100 * share:.0f}% of their matches")
    return mains


def _hand_out(offers: Sequence[_Offer], games: Dict[int, List[Row]]) -> Dict[int, Tuple[Title, ...]]:
    """Two for everyone, no two the same except for what goes for anybody. A tease is only
    for whoever there is nothing else to say of."""
    given: Dict[int, List[Title]] = {user: [] for user in games}
    taken = set()

    def give(having: int, tease: bool) -> None:
        for _, user, title in offers:
            own = given[user]
            if (len(own) == having and title.tease is tease and title.key not in taken
                    and not any(alike(title.key, t.key) for t in own)):
                own.append(title)
                taken.add(title.key)

    def fill(up_to: int) -> None:
        for user, own in given.items():
            total = _rounds(games[user])
            for key, says in ANYBODYS:
                if len(own) < up_to and key not in {t.key for t in own}:
                    assists = sum(coach._sum(r, "assists") for r in games[user])
                    own.append(Title(key, _NAMES[key], says.format(
                        match=_number(assists / len(games[user])), total=f"{total:,}")))
    give(0, tease=False)
    fill(1)
    give(1, tease=False)
    for user, title in _mains(games).items():
        # Somebody else can have earned it with fewer matches but more of theirs.
        if len(given[user]) == 1 and title.title not in {t.title for own in given.values() for t in own}:
            given[user].append(title)
    give(1, tease=True)
    fill(2)
    return {user: tuple(own) for user, own in given.items()}


# ---------------------------------------------------------------------------
# Records, of a squad or of one player
# ---------------------------------------------------------------------------


def _mild(facts: Iterable[Fact]) -> Tuple[Fact, ...]:
    """Without the teases after the first ones."""
    facts = tuple(facts)
    teases = [fact for fact in facts if fact.tease][:TEASES]
    return tuple(fact for fact in facts if not fact.tease or fact in teases)


def _any(squad: Dict[int, Row]) -> Row:
    """A row of a match, for what is the same in all of them."""
    return next(iter(squad.values()))


def _most_kills(matches: Matches, zone: tzinfo) -> List[Fact]:
    kills = [(row["kills"], row.get("score") or 0, user, row) for squad in matches.values()
             for user, row in squad.items() if row.get("kills")]
    if not kills:
        return []
    most, _, user, row = max(kills, key=lambda one: one[:3])
    day = _night_of(coach.started(row), zone)
    return [Fact("multikills", "Most kills", f"{most} kills", f"{_map(row)}, {_day(day)}", (user,),
                 row.get("agent") or "")]


def _map(row: Row) -> str:
    return row.get("map") or "Unknown map"


def _clutch(matches: Matches, seen: Dict[str, Seen]) -> List[Fact]:
    won = [(size, number, key, user) for key in matches if key in seen
           for size, number, user in seen[key].clutches if user in matches[key]]
    if not won or max(won)[0] < GREAT_CLUTCH:
        return []
    size, number, key, user = max(won)
    row = matches[key][user]
    return [Fact("clutch", "Biggest clutch", f"1v{size}", f"{_map(row)}, round {number}", (user,),
                 row.get("agent") or "")]


def _runs(games: Sequence[Row], zone: tzinfo) -> List[Fact]:
    """The most wins and the most losses in a row, if it was a lot. ``games`` are in order."""
    facts = []
    for won, key, title, words in ((True, "streak", "On fire", "wins"),
                                   (False, "groundhog", "Groundhog day", "losses")):
        now: List[Row] = []
        best: List[Row] = []
        for row in games:
            now = [*now, row] if row.get("won") is not None and bool(row["won"]) is won else []
            best = max(best, now, key=len)
        if len(best) >= LONG_RUN:
            day = _night_of(coach.started(best[-1]), zone)
            facts.append(Fact(key, title, f"{len(best)} {words}", f"in a row, {_day(day)}",
                              map=_map(best[-1]), tease=not won))
    return facts


def _share(one: Record) -> float:
    """Of the matches won, to put records in an order."""
    return 50 if one.rate is None else one.rate


def _ends(found: Sequence[Any]) -> Tuple[Any, Any]:
    """Of maps or pairs, the one that lost the most often and the one that won the most
    often. None for the first if it won more than it lost, and the other way round."""
    if not found:
        return None, None
    worst, best = (pick(found, key=lambda one: _share(one.record)) for pick in (min, max))
    return (worst if worst.record.lost > worst.record.won else None,
            best if best.record.won > best.record.lost else None)


def _pairs(matches: Matches) -> List[Pair]:
    """Everyone with everyone they were on a team with, the most matches first."""
    games: Dict[Tuple[int, int], List[Row]] = {}
    for squad in matches.values():
        for pair in combinations(sorted(squad), 2):
            games.setdefault(pair, []).append(squad[pair[0]])
    return sorted((Pair(pair, record(own)) for pair, own in games.items()),
                  key=lambda pair: (-pair.matches, pair.users))


# ---------------------------------------------------------------------------
# Moments
# ---------------------------------------------------------------------------

class Moment(NamedTuple):
    """Something to be proud of, found by the accolade with this key. ``says`` gets what that
    found, the number and the words, and gives what to write large and what below it."""
    key: str
    title: str
    says: Callable[[float, str], Tuple[str, str]]
    all_year: bool = False              # counted over every match, or else it is the best one


def _odds(_: float, words: str) -> Tuple[str, str]:
    deed, _, odds = words.rpartition(" at ")
    return odds, deed


# The best stories first, as whoever has the most of one gets it if they have none yet.
MOMENTS: Tuple[Moment, ...] = (
    Moment("last_second", "Cutting it close", lambda n, _: (f"{10 - n:.2f} s left", "on a defuse")),
    Moment("haunting", "Haunting", lambda n, _: (f"{n} kills", "while already dead"), all_year=True),
    Moment("far", "Eagle eye", lambda n, _: (f"{n:.0f} meters", "a kill from afar")),
    Moment("blink", "Blink & you miss it", lambda n, _: ("3 kills", f"in {10 - n:.1f} s")),
    Moment("play", "Miracle", _odds),
    Moment("robin_hood", "Robin Hood", lambda n, _: (f"{n} kills", "on the rich")),
    Moment("damage", "Demolition day", lambda n, _: (f"{n:.0f} damage", "a round")),
    Moment("denied", "Not today", lambda n, _: (f"{n} aces", "stopped") if n > 1 else ("An ace", "stopped")),
    Moment("plants", "Express delivery", lambda n, _: (f"{n} plants", "in a match")),
    Moment("commitment", "Gun collector", lambda n, _: (f"{n} guns", "with a kill")),
    Moment("casts", "Button masher", lambda n, _: (f"{n} abilities", "used")),
    Moment("ninja", "Ninja", lambda n, _: (f"{n} defuses", "under their noses"), all_year=True),
    Moment("streak", "Unstoppable", lambda n, _: (f"{n} rounds", "in a row with a kill")),
    Moment("unarmoured", "Naked & unafraid", lambda n, _: (f"{n} kills", "without a shield")),
    Moment("headhunter", "Headhunter", lambda n, _: (f"{n:.0f}%", "headshots")),
    Moment("wingman", "Best friends", lambda n, _: (f"{n} assists", "for one friend")),
)


class _Told(NamedTuple):
    number: float
    strength: float                     # next to what is usual in a match
    fact: Fact


def _moments(parts: Sequence[_Part], matches: Matches) -> List[Dict[int, _Told]]:
    """For each of ``MOMENTS``, what every player has to show for it."""
    found = []
    missed = Counter(user for squad in matches.values() for user in squad)
    missed.subtract(part.user for part in parts)
    for one in MOMENTS:
        rule, told = _RULES[one.key], {}
        for user in {part.user for part in parts}:
            own = [(part.seen.moments[user][one.key], part) for part in parts
                   if part.user == user and one.key in part.seen.moments[user]]
            if not own:
                continue
            (number, words), part = max(own, key=lambda of: of[0][0])
            if one.all_year:
                number = sum(n for (n, _), _ in own)
                value, text = one.says(f"{number:,}{'+' * (missed[user] > 0)}", "")
                strength, enough = rule.most, number >= HABIT
            else:
                value, text = one.says(number, words if isinstance(words, str) else words[0])
                text = f"{text}, {part.map}"
                strength, enough = rule.strength(number, part.seen.rounds), number >= rule.least
            if enough:
                told[user] = _Told(number, strength, Fact(one.key, one.title, value, text, (user,), part.agent))
        found.append(told)
    return found


def _one_each(found: Sequence[Dict[int, _Told]]) -> Tuple[Fact, ...]:
    """A moment for everyone and no two the same: what they have the most of, or else
    something that nobody else was told for."""
    given: Dict[int, Tuple[int, Fact]] = {}
    for among_all in (True, False):
        for place, told in enumerate(found):
            if place in {taken for taken, _ in given.values()}:
                continue
            of = [user for user in told if among_all or user not in given]
            user = max(of, key=lambda user: told[user].number, default=None)
            if user is not None and user not in given:
                given[user] = place, told[user].fact
    return tuple(fact for _, fact in sorted(given.values(), key=lambda one: one[0]))


# ---------------------------------------------------------------------------
# What is good to know, of a squad or of one player
# ---------------------------------------------------------------------------

Many = Callable[[int], str]                 # a count, with a sign if some matches are missing


def _rivals(parts: Sequence[_Part], some: str) -> List[Fact]:
    """The enemy agent they had the most to do with."""
    won: Counter = Counter()
    lost: Counter = Counter()
    for part in parts:
        won.update(part.seen.victims[part.user])
        for (_, agent), n in part.seen.killers[part.user].items():
            lost[agent] += n
    return [Fact("complicated", "It's complicated", f"{won[agent]:,}-{lost[agent]:,}",
                 f"against {agent}{some}", agent=agent) for agent, _ in (won + lost).most_common(1)]


def _debate(parts: Sequence[_Part], some: str) -> List[Fact]:
    """Which rifle it is."""
    guns: Counter = sum((part.seen.guns[part.user] for part in parts), Counter())
    one, other = sorted(RIFLES, key=lambda gun: -guns[gun])
    return [Fact("balanced", "The great debate", f"{guns[one]:,}-{guns[other]:,}", f"{one} vs {other}{some}",
                 gun=one)] if guns[other] else []


def _all_of_them(matches: Matches, seen: Dict[str, Seen]) -> List[Fact]:
    """How many agents they played, and the one that was left out the most."""
    played = Counter(row["agent"] for squad in matches.values() for row in squad.values() if row.get("agent"))
    met = Counter(agent for key in matches if key in seen for agent in seen[key].lobby if agent)
    missing = [agent for agent, _ in met.most_common() if agent not in played]
    if len(played) < MANY_AGENTS:
        return []
    if missing:
        return [Fact("commitment", "Variety pack", f"{len(played)} agents",
                     f"but never {missing[0]}", agent=missing[0])]
    least, n = played.most_common()[-1]
    return [Fact("commitment", "Gotta play 'em all", f"All {len(played)} agents",
                 f"even {least}, {n} time{'s' * (n != 1)}", agent=least)]


def _aces(parts: Sequence[_Part], many: Many, alone: bool) -> List[Fact]:
    aces: Counter = Counter()
    maps: Counter = Counter()
    for part in parts:
        aces[part.user] += part.seen.aces[part.user]
        maps[part.map] += part.seen.aces[part.user]
    n, who = sum(aces.values()), sum(own > 0 for own in aces.values())
    if n < HABIT:
        return []
    shared = "and everybody has one" if who == len(aces) else f"by {who} of us"
    return [Fact("ace", "Ace!", f"{many(n)} aces", "five kills in a round" if alone else shared,
                 map=maps.most_common(1)[0][0])]


def _habits(games: Sequence[Row], zone: tzinfo) -> List[Fact]:
    """What the rows alone say of when they play, how close it gets and where they hit."""
    days = Counter(_night_of(coach.started(row), zone) for row in games)
    weekdays: Counter = Counter()
    for day, n in days.items():
        weekdays[f"{day:%A}"] += n
    (day, n), = weekdays.most_common(1)
    maps = Counter(_map(row) for row in games if f"{_night_of(coach.started(row), zone):%A}" == day)
    facts = [Fact("reliable", "Favorite night", day, f"{n} of {len(games)} matches",
                  map=maps.most_common(1)[0][0])]
    close = [row for row in games if row["rounds_played"] > REGULATION]
    if len(close) >= HABIT:
        one = record(close)
        facts.append(Fact("overtime", "Never enough", f"{len(close)} overtimes", f"{one.won} won, {one.lost} lost",
                          map=_map(close[-1])))
    return facts


def _heads(matches: Matches) -> List[Fact]:
    rows = [row for squad in matches.values() for row in squad.values()]
    heads, hits = sum(coach._sum(row, "headshots") for row in rows), sum(map(_hits, rows))
    return [Fact("headhunter", "Heads up", f"{heads:,}", f"headshots, {100 * heads / hits:.0f}% of hits",
                 gun="Sheriff")] if heads else []


def _thrown(parts: Sequence[_Part]) -> List[Fact]:
    """The round they lost to the only enemy left."""
    part = max(parts, key=lambda part: part.seen.thrown[part.user])
    size, agent = part.seen.thrown[part.user]
    return [Fact("team:robbed", "Somehow lost", f"{size}v1", f"to one {agent}, {part.map}", agent=agent,
                 tease=True)] if size >= OUTNUMBERED else []


def _jokes(parts: Sequence[_Part], many: Many, main: str, zone: tzinfo) -> List[Fact]:
    """What to tease one player with, the most unusual match first."""
    jokes = []

    def tell(key: str, n: int, value: str, text: str, agent: str, rounds: int = 0) -> None:
        rule = _RULES[key]
        if n >= max(rule.least, HABIT):
            jokes.append((rule.strength(n, rounds) if rounds else 0, Fact(
                key, rule.title.format(agent=agent), value, text, agent=agent, tease=True)))

    part = max(parts, key=lambda part: part.count("temu"))
    n, kills = part.count("temu"), part.row.get("kills") or 0
    tell("temu", n, f"{kills} kill{'s' * (kills != 1)}", f"the real one had {kills + n}", part.agent,
         part.seen.rounds)
    part = max(parts, key=lambda part: part.count("vegan"))
    n, day = part.count("vegan"), _day(_night_of(coach.started(part.row), zone))
    tell("vegan", n, f"{n} rounds", f"without a kill, {day}", part.agent, part.seen.rounds)
    part, foe, n = max(((part, foe, n) for part in parts
                        for (_, foe), n in part.seen.killers[part.user].items()),
                       key=lambda one: one[2], default=(parts[0], "", 0))
    tell("chef", n, f"{n} deaths", f"to one {foe}, {part.map}", part.agent, part.seen.rounds)
    n = sum(part.count("beeping") for part in parts)
    tell("beeping", n, f"{many(n)} times", "blown up by the spike", main)
    n = sum(part.count("refund") for part in parts)
    tell("refund", n, many(n), "full buys without a kill", main)
    return [joke for _, joke in sorted(jokes, key=lambda one: -one[0])]


def _counting(matches: Matches, parts: Sequence[_Part]) -> Tuple[bool, Many]:
    """Whether every match is in ``parts``, and how to write a count of them."""
    whole = None not in (part.seen.spent[part.user] for part in parts) and len(parts) == sum(
        map(len, matches.values()))
    return whole, lambda n: f"{n:,}" if whole else f"{n:,}+"


def _fun(matches: Matches, seen: Dict[str, Seen], zone: tzinfo, alone: str = "") -> Optional[Fun]:
    """What is good to know and compares nobody. A player ``alone``, called by their main
    agent, also gets their own moments."""
    parts = _parts(matches, seen)
    spent = sum(part.seen.spent[part.user] or 0 for part in parts)
    if not spent:
        return None
    whole, many = _counting(matches, parts)
    some = "" if whole else ", at least"
    games = sorted(map(_any, matches.values()), key=coach.started)
    rivals, debate, aces = _rivals(parts, some), _debate(parts, some), _aces(parts, many, bool(alone))
    if alone:
        own = sorted((told for one in _moments(parts, matches) for told in one.values()),
                     key=lambda told: -told.strength)
        facts = [*rivals, *(told.fact._replace(users=()) for told in own[:OWN_MOMENTS]), *debate, *aces,
                 *_jokes(parts, many, alone, zone), *_thrown(parts)]
    else:
        night, *overtime = _habits(games, zone)
        facts = [*rivals, *debate, *_all_of_them(matches, seen), *aces, night, *_thrown(parts), *overtime]
    return Fun(spent, whole, _mild((*facts, *_heads(matches))))


# ---------------------------------------------------------------------------
# One player
# ---------------------------------------------------------------------------

def _person(user: int, games: Sequence[Row], agent: str, titles: Sequence[Title],
            changes: Sequence[Change], together: Sequence[Pair], agents: Dict[int, str],
            seen: Dict[str, Seen], zone: tzinfo) -> Person:
    own = {row["match_id"]: {user: row} for row in games}
    maps = tuple(grouped("map", games))
    facts = [fact._replace(users=()) for fact in (*_most_kills(own, zone), *_clutch(own, seen))]
    told = {title.key for title in titles}
    facts += [Fact(_moved(change), change.label[0].upper() + change.label[1:], change.values, "since July",
                   agent=agent)
              for change in changes[:2] if change.better and _moved(change) not in told]
    mates = [pair for pair in together if user in pair.users]
    if mates:
        mate = next(u for u in mates[0].users if u != user)
        facts.append(Fact("team:traded", "Partner in crime", f"{mates[0].matches} matches",
                          f"{mates[0].record} together", (mate,), agents[mate]))
    guns: Counter = sum((s.guns[user] for s in map(seen.get, own) if s and user in s.guns), Counter())
    (gun, n), = guns.most_common(1) or [("", 0)]
    if n > FAITHFUL * sum(guns.values()):
        facts.append(Fact("soulmates", "Soulmates", gun, f"{100 * n / sum(guns.values()):.0f}% of kills",
                          gun=gun))
    days = Counter(_night_of(coach.started(row), zone) for row in games)
    day, most = max(days.items(), key=lambda of: (of[1], of[0]))
    if most >= LONG_DAY:
        last = [row for row in games if _night_of(coach.started(row), zone) == day][-1]
        facts.append(Fact("back_pain", "Touch grass", f"{most} matches", f"in one day, {_day(day)}",
                          map=_map(last), tease=True))
    wins, losses = ([fact for fact in _runs(games, zone) if fact.tease is tease]
                    for tease in (False, True))
    facts += wins
    worst, best = _ends([one for one in maps if one.games >= MIN_MAP])
    if best:
        facts.append(Fact("lease", "Home turf", str(best.record), f"on {best.name}", map=best.name))
    if worst:
        facts.append(Fact("haunting", "Cursed map", str(worst.record), f"on {worst.name}", map=worst.name,
                          tease=True))
    return Person(user, agent, len(games), _rounds(games), sum(r.get("kills") or 0 for r in games),
                  record(games), tuple(grouped("agent", games)), maps, tuple(titles),
                  _mild(facts + losses), _fun(own, seen, zone, alone=agent))


# ---------------------------------------------------------------------------
# The squad
# ---------------------------------------------------------------------------

def _ties(pairs: Sequence[Pair], matches: Matches, seen: Sequence[Seen]) -> Tuple[Fact, ...]:
    """What else there is to say of two players, besides who was together most."""
    facts = []
    for key, title, says, counted in (
            ("trades", "Bodyguard", "{} avenged", lambda s: s.trades),
            ("wingman", "Personal assistant", "{} assists",
             lambda s: {pair: (n, s.rounds) for pair, n in s.assists.items()})):
        found: Dict[Any, List[Tuple[float, float]]] = {}
        for one in seen:
            for pair, parts in counted(one).items():
                if parts[1]:
                    found.setdefault(pair, []).append(parts)
        surest = max(_standing_out(found), key=lambda out: out[1], default=None)
        if surest:
            total = sum(top for top, _ in found[surest[0]])
            facts.append(Fact(key, title, says.format(f"{total:,}"), "{0} for {1}", surest[0]))
    _, best = _ends([pair for pair in pairs[1:] if pair.matches >= MIN_PAIR])
    if best:
        facts.append(Fact("soulmates", "Good together", str(best.record), "{0} and {1}", best.users))
    kills, duo = max(((sum(squad[user].get("kills") or 0 for user in two), two)
                      for squad in matches.values() for two in combinations(sorted(squad), 2)),
                     default=(0, ()))
    if kills:
        facts.append(Fact("army", "Dynamic duo", f"{kills} kills", "{0} and {1}", duo))
    return tuple(facts)


def _swing(results: Iterable[Optional[bool]]) -> Tuple[Tuple[int, int, int], Tuple[int, int, int]]:
    """How far a squad was behind and ahead at most, each with the score then."""
    us = them = 0
    behind = ahead = 0, 0, 0
    for won in results:
        us, them = us + (won is True), them + (won is False)
        behind = max(behind, (them - us, us, them), key=lambda gap: gap[0])
        ahead = max(ahead, (us - them, us, them), key=lambda gap: gap[0])
    return behind, ahead


def _turned(matches: Matches, seen: Dict[str, Seen]) -> List[Fact]:
    """The matches that were won from the furthest behind, and lost from the furthest ahead."""
    facts = []
    for won, key, title, word in ((True, "second_wind", "Biggest comeback", "won"),
                                  (False, "kobe", "Biggest throw", "lost")):
        swings = [(_swing(seen[m].results)[not won], len(seen[m].results), m) for m, squad in matches.items()
                  if m in seen and _any(squad).get("won") is not None and bool(_any(squad)["won"]) is won]
        (gap, us, them), _, match = max(swings, key=lambda one: (one[0][0], one[1]),
                                        default=((0, 0, 0), 0, ""))
        if gap >= COMEBACK:
            results, name = seen[match].results, _map(_any(matches[match]))
            facts.append(Fact(key, title, f"{us}-{them}",
                              f"{word} {results.count(True)}-{results.count(False)} on {name}",
                              map=name, tease=not won))
    return facts


def _longest(matches: Matches, seen: Dict[str, Seen]) -> List[Fact]:
    """The match that didn't want to end."""
    results, key = max(((seen[key].results, key) for key in matches if key in seen),
                       key=lambda one: len(one[0]), default=((), ""))
    if len(results) <= REGULATION:
        return []
    us, them, name = results.count(True), results.count(False), _map(_any(matches[key]))
    word = "won" if us > them else "lost" if us < them else "drew"
    return [Fact("procrastinator", "Longest match", f"{len(results)} rounds", f"{word} {us}-{them} on {name}",
                 map=name)]


def _nights(nights: Sequence[sessions.Played], zone: tzinfo) -> List[Fact]:
    """The best one, and the one that went on until the latest hour."""
    def when(night: sessions.Played) -> str:
        day = _night_of(night.start, zone)
        return f"{day:%a}, {_day(day)}"

    def last_map(night: sessions.Played) -> str:
        return _map(_any(night.matches[night.last]))

    def late(night: sessions.Played) -> timedelta:
        at = night.last_start.astimezone(zone) - timedelta(hours=SMALL_HOURS)
        return timedelta(hours=at.hour, minutes=at.minute)
    facts = []
    one, night = max(((record(map(_any, night.matches.values())), night) for night in nights),
                     key=lambda of: (of[0].won - of[0].lost, sum(of[0])))
    if one.won - one.lost > 1:
        facts.append(Fact("team:strike", "Best night", str(one), when(night), map=last_map(night)))
    latest = max(nights, key=late)
    if late(latest) >= timedelta(hours=24 - SMALL_HOURS):
        facts.append(Fact("team:bedtime", "Past our bedtime", _clock(latest.last_start.astimezone(zone)),
                          f"one more, {_day(_night_of(latest.start, zone))}", map=last_map(latest)))
    return facts


def _squad(nights: Sequence[sessions.Played], pairs: Sequence[Pair], seen: Dict[str, Seen],
           zone: tzinfo) -> Optional[Squad]:
    matches = {key: squad for night in nights for key, squad in night.matches.items()}
    there = Counter(user for squad in matches.values() for user in squad)
    members = tuple(user for user, n in there.most_common() if n >= MIN_PART)
    if len(matches) < MIN_TOGETHER or len(members) < 2:
        return None
    games = sorted(map(_any, matches.values()), key=coach.started)
    parts = _parts(matches, seen)
    found = _moments([part for part in parts if part.user in members], matches)
    maps = sorted(grouped("map", games), key=lambda one: (-_share(one.record), -one.games, one.name))
    return Squad(
        members, len(nights), len(matches), _rounds(games),
        sum(row.get("kills") or 0 for squad in matches.values() for row in squad.values()),
        Counter(_night_of(coach.started(row), zone) for row in games), tuple(maps), pairs[0],
        _ties(pairs, matches, [seen[key] for key in matches if key in seen]),
        _mild((*_most_kills(matches, zone), *_clutch(matches, seen), *_turned(matches, seen),
               *_longest(matches, seen), *_nights(nights, zone), *_runs(games, zone))),
        _one_each(found), _fun(matches, seen, zone))


# ---------------------------------------------------------------------------
# All of it
# ---------------------------------------------------------------------------

def look_back(number: int, rows: Dict[int, Iterable[Row]], load: Load, zone: tzinfo) -> Year:
    """The year of the players in ``rows``. It reads every replay there is of it, one
    after the other, which takes a few seconds."""
    every = ((user, in_year(own, number, zone)) for user, own in rows.items())
    games = {user: own for user, own in every if own}
    matches: Matches = {}
    for user, own in games.items():
        for row in own:
            matches.setdefault(row["match_id"], {})[user] = row
    nights = sessions.nights(games)
    # Linked players can meet on opposite teams, and only one of those is the squad. What
    # the others did is still part of their own year.
    together = {key: squad for night in nights for key, squad in night.matches.items()}
    seen = {}
    for key, squad in matches.items():
        replay = load(key)
        found = _read(replay, squad, together.get(key, squad)) if replay else None
        if found:
            seen[key] = found

    agents = {user: next((one.name for one in grouped("agent", own)), "") for user, own in games.items()}
    changes = {user: _changes(own, zone) for user, own in games.items()}
    titles = _hand_out(_offers(games, agents, seen, changes), games)
    pairs = _pairs(together)
    return Year(number, _squad(nights, pairs, seen, zone) if pairs else None, {
        user: _person(user, own, agents[user], titles[user], changes[user], pairs, agents, seen, zone)
        for user, own in games.items()})
