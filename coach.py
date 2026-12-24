"""Coaching maths: how a game compared with a player's own usual, and whether a
stat they are working on has really changed.

Pure computation, no Discord, database, drawing or numpy. Everything compares a
player with themselves, in full-length competitive games. The numbers behind
the rules are in ``docs/coaching-design.md``; ``tests/unit/test_coach.py``
holds the luck rates to what the players are told.

Every stat here is ``top / bottom`` summed over games (headshots / hits, first
deaths / rounds). Luck is measured by one number per player and stat, the
**spread**: how far games stray from the usual, for a game with a bottom of 1.
A sample of ``n`` hits or rounds then strays by ``spread / sqrt(n)``, whether
it is one short game or a block of forty.
"""

import math
import random
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

import trends

MODE = 'competitive'
MIN_ROUNDS = 13                 # a finished game has 13; less is a remake or a forfeit
BASELINE_GAMES = 100            # "your usual" is the last hundred games
MIN_USUAL_GAMES = 20            # fewer say too little about anyone's usual

# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

GOALS = ('hs', 'fdr', 'mk2', 'adr', 'apr')
# Mostly the scoreline, so they are compared after allowing for it and can't be goals.
SCORELINE = ('kd', 'dd', 'kast', 'surv')
REVIEW = GOALS + SCORELINE
# Need a match's rounds to be analysed. The others exist for every game.
ANALYSED = frozenset({'fdr', 'mk2', 'kast', 'surv'})

_MULTIKILLS = ('multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k')


def stat(key: str) -> trends.Stat:
    return trends.STATS[key]


def _sum(row, *fields) -> float:
    return sum(row.get(f) or 0 for f in fields)


# key -> (top, bottom) of one game. A percentage's top is times 100.
_PARTS: Dict[str, Callable[[Dict[str, Any]], Tuple[float, float]]] = {
    'hs': lambda r: (100 * _sum(r, 'headshots'), _sum(r, 'headshots', 'bodyshots', 'legshots')),
    'fdr': lambda r: (100 * _sum(r, 'first_deaths'), r['rounds_played']),
    'mk2': lambda r: (100 * _sum(r, *_MULTIKILLS), r['rounds_played']),
    'adr': lambda r: (_sum(r, 'damage_made'), r['rounds_played']),
    'apr': lambda r: (_sum(r, 'assists'), r['rounds_played']),
    'acs': lambda r: (_sum(r, 'score'), r['rounds_played']),
    'kd': lambda r: (_sum(r, 'kills'), _sum(r, 'deaths')),
    'dd': lambda r: (_sum(r, 'damage_made') - _sum(r, 'damage_received'), r['rounds_played']),
    'kast': lambda r: (100 * _sum(r, 'kast_rounds'), r['rounds_played']),
    'surv': lambda r: (100 * _sum(r, 'rounds_survived'), r['rounds_played']),
}


def parts(key: str, row: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """One game's top and bottom, or None when the game can't say. Only a K/D
    can have a bottom of 0: such a game has none itself but counts in several."""
    if key in ANALYSED and not row.get('has_rich'):
        return None
    top, bottom = _PARTS[key](row)
    return (top, bottom) if bottom > 0 or (key == 'kd' and top > 0) else None


def value(key: str, rows: Sequence[Dict[str, Any]]) -> Optional[float]:
    """The stat pooled over ``rows``."""
    found = [p for p in (parts(key, r) for r in rows) if p]
    bottom = sum(b for _, b in found)
    return sum(t for t, _ in found) / bottom if bottom else None


def shown(key: str, number: float) -> float:
    """A number as people see it. Verdicts compare these, so that nobody reads
    "11.2%, needs 11.2%" next to a no."""
    return round(number, stat(key).decimals) + 0.0


def text(key: str, number: float) -> str:
    return trends.format_value(stat(key), number)


def brief(key: str, number: float) -> str:
    """A number where decimals would only be noise, as in a range or one game."""
    known = stat(key)
    return trends.format_value(known._replace(decimals=0) if known.unit == '%' else known, number)


def better(key: str) -> int:
    return 1 if stat(key).higher_is_better else -1


# ---------------------------------------------------------------------------
# Games
# ---------------------------------------------------------------------------

def started(row: Dict[str, Any]) -> Optional[datetime]:
    at = row.get('_started_at_utc')
    return at if at is not None else trends.parse_started_at(row.get('started_at'))


def ranked_games(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The full-length competitive games of a player's rows, oldest first."""
    dated = [(started(r), r) for r in rows if trends.normalize_mode(r.get('mode')) == MODE
             and (r.get('rounds_played') or 0) >= MIN_ROUNDS]
    return [r for _, r in sorted((d for d in dated if d[0]), key=lambda d: d[0])]


def rounds_won(row: Dict[str, Any]) -> float:
    """Share of a full-length game's rounds that were won. The rows only have
    the result and the number of rounds, which is enough: first to 13, then by two."""
    rounds = row['rounds_played']
    if row.get('won') is None:
        return 0.5
    most = 13 if rounds <= 24 else (rounds + 2) / 2
    return (most if row['won'] else rounds - most) / rounds


# ---------------------------------------------------------------------------
# A player's usual
# ---------------------------------------------------------------------------

class Usual(NamedTuple):
    value: float
    spread: float               # how far a sample with a bottom of 1 strays by luck
    bottom: float               # hits or rounds behind it
    games: int

    def error(self, bottom: float) -> float:
        """How far a new sample strays from this usual through luck alone, the
        usual's own uncertainty included (one standard error)."""
        return self.spread * math.sqrt(1 / bottom + 1 / self.bottom)


def usual(found: Sequence[Tuple[float, float]]) -> Optional[Usual]:
    bottom = sum(b for _, b in found)
    if len(found) < 2 or not bottom:
        return None
    level = sum(t for t, _ in found) / bottom
    strays = [(t - level * b) ** 2 / b for t, b in found if b]
    spread = math.sqrt(sum(strays) / max(len(strays) - 1, 1))
    return Usual(level, spread, bottom, len(found))


def baseline(key: str, games: Sequence[Dict[str, Any]]) -> Optional[Usual]:
    """The usual over the last hundred of ``games`` that have the stat."""
    return usual([p for p in (parts(key, r) for r in games) if p][-BASELINE_GAMES:])


# ---------------------------------------------------------------------------
# One game, or a session's together, against the usual
# ---------------------------------------------------------------------------

NOTABLE = 1.28                  # spreads from usual before a game's stat is worth a word
STANDOUT = 1.64                 # ...and before the recap says it, for two or three players of five
MIN_ROLE_GAMES = 20
RoleOf = Callable[[Optional[str]], Optional[str]]


class Comparison(NamedTuple):
    stat: str
    value: float
    usual: float                # what this player normally does in games like these
    low: float                  # the normal range for so many rounds
    high: float
    spreads: float              # distance from usual; positive is better
    games: int                  # behind the usual
    role: Optional[str]         # when compared with games in one role only
    plain: float                # the usual whatever the scoreline
    plain_spreads: float


def _slope(found: Sequence[Tuple[float, float, float]]) -> Tuple[float, float]:
    """How much a stat moves with the share of rounds won, and the mean share."""
    bottom = sum(b for _, b, _ in found)
    mean = sum(b * won for _, b, won in found) / bottom
    level = sum(t for t, _, _ in found) / bottom
    across = sum(b * (won - mean) ** 2 for _, b, won in found)
    along = sum((won - mean) * (t - level * b) for t, b, won in found)
    return (along / across if across else 0.0), mean


def compare(key: str, games: Sequence[Dict[str, Any]], before: Sequence[Dict[str, Any]],
            role_of: RoleOf = lambda agent: None,
            level: Sequence[str] = SCORELINE) -> Optional[Comparison]:
    """How ``games`` together compare with the ones ``before`` them, or None
    when they or the player's history can't say.

    Each is compared with games in the same role once there are enough, because
    what an agent does decides most openings and assists. The stats in ``level``
    are compared with what the player usually does when their team wins that
    share of the rounds.
    """
    mine = [(p, r) for p, r in ((parts(key, r), r) for r in games) if p]
    history = [(p, r) for p, r in ((parts(key, r), r) for r in before) if p][-BASELINE_GAMES:]
    if not any(b for (_, b), _ in mine) or len(history) < MIN_USUAL_GAMES:
        return None
    slope = mean = 0.0
    if key in level:
        slope, mean = _slope([(t, b, rounds_won(r)) for (t, b), r in history])

    def level_out(p, row):
        return p[0] - slope * (rounds_won(row) - mean) * p[1] if slope else p[0], p[1]

    in_role: Dict[Optional[str], List[Tuple[Tuple[float, float], Dict[str, Any]]]] = {}
    for p, row in history:
        in_role.setdefault(role_of(row.get('agent')), []).append((p, row))
    played: Dict[Optional[str], float] = {}     # role to rounds or hits; None is any role
    for (_, b), row in mine:
        role = role_of(row.get('agent'))
        enough = role and MIN_ROLE_GAMES <= len(in_role.get(role, ())) < len(history)
        if b:
            played[role if enough else None] = played.get(role if enough else None, 0) + b
    normals = {role: usual([level_out(p, r) for p, r in (in_role[role] if role else history)])
               for role in played}
    if any(normal is None or not normal.spread for normal in normals.values()):
        return None
    top, bottom = (sum(p[k] for p, _ in mine) for k in (0, 1))
    plain = sum(normals[role].value * b for role, b in played.items()) / bottom
    shift = slope * (sum(rounds_won(r) * p[1] for p, r in mine) / bottom - mean) if slope else 0.0
    number, expected = top / bottom, plain + shift
    error = math.sqrt(sum((normals[role].error(b) * b) ** 2 for role, b in played.items())) / bottom
    low = expected - NOTABLE * error
    return Comparison(key, number, expected, low if stat(key).signed else max(low, 0.0),
                      expected + NOTABLE * error, better(key) * (number - expected) / error,
                      sum(normal.games for normal in normals.values()),
                      next(iter(played)) if len(played) == 1 else None, plain,
                      better(key) * (number - plain) / error)


class Review(NamedTuple):
    strength: Optional[Comparison]
    focus: Optional[Comparison]
    all: Tuple[Comparison, ...]


def _compare_all(games, before, role_of, **how) -> Tuple[Comparison, ...]:
    return tuple(c for c in (compare(key, games, before, role_of, **how) for key in REVIEW) if c)


def review(game: Dict[str, Any], before: Sequence[Dict[str, Any]],
           role_of: RoleOf = lambda agent: None) -> Review:
    """The one thing that went best and the one that went worst, when far enough
    from usual to mean something."""
    found = _compare_all([game], before, role_of)
    best = max(found, key=lambda c: c.spreads, default=None)
    worst = min(found, key=lambda c: c.spreads, default=None)
    return Review(best if best and best.spreads >= NOTABLE else None,
                  worst if worst and worst.spreads <= -NOTABLE else None, found)


def standouts(games: Sequence[Dict[str, Any]], before: Sequence[Dict[str, Any]],
              role_of: RoleOf = lambda agent: None
              ) -> Tuple[Optional[Comparison], Optional[Comparison]]:
    """What a recap says about a game, or about a session's games together: the
    stat furthest above usual and the one furthest below, each only when it is
    ``STANDOUT`` away.

    It has to be that far both from the plain usual, which is what gets printed,
    and from what the player usually does at that scoreline, whichever stat it
    is. Otherwise a whole team would get a line for losing badly together."""
    found = _compare_all(games, before, role_of, level=REVIEW)
    best = max(found, key=lambda c: min(c.spreads, c.plain_spreads), default=None)
    worst = min(found, key=lambda c: max(c.spreads, c.plain_spreads), default=None)
    return (best if best and min(best.spreads, best.plain_spreads) >= STANDOUT else None,
            worst if worst and max(worst.spreads, worst.plain_spreads) <= -STANDOUT else None)


def moved(key: str, games: Sequence[Dict[str, Any]], before: Sequence[Dict[str, Any]],
          role_of: RoleOf = lambda agent: None) -> int:
    """1 when ``games`` were better than usual by as much as ``standouts`` asks for,
    -1 when they were as much worse, and otherwise 0."""
    c = compare(key, games, before, role_of, level=(key,))
    if c is None:
        return 0
    return ((min(c.spreads, c.plain_spreads) >= STANDOUT)
            - (max(c.spreads, c.plain_spreads) <= -STANDOUT))


# ---------------------------------------------------------------------------
# Form
# ---------------------------------------------------------------------------

MIN_FORM_GAMES = 60
FORM_CAP = 3.0
# Judged by hand on purpose: weights tuned to predict wins put most of it on
# not dying, which would teach people to hide.
FORM_PARTS: Tuple[Tuple[float, Callable[[Dict[str, Any]], float]], ...] = (
    (0.35, lambda r: _sum(r, 'damage_made') - _sum(r, 'damage_received')),
    (0.25, lambda r: _sum(r, 'kast_rounds')),
    (0.20, lambda r: _sum(r, 'first_bloods') - _sum(r, 'first_deaths')),
    (0.10, lambda r: _sum(r, 'multikills_3k', 'multikills_4k', 'multikills_5k')),
    (0.10, lambda r: _sum(r, 'assists')),
)


def analysed(games: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [r for r in games if r.get('has_rich')]


def form(game: Dict[str, Any], before: Sequence[Dict[str, Any]]) -> Optional[int]:
    """0 to 100: the share of the player's last hundred analysed games this one
    beat. None before there are ``MIN_FORM_GAMES`` of them."""
    history = analysed(before)[-BASELINE_GAMES:]
    if not game.get('has_rich') or len(history) < MIN_FORM_GAMES:
        return None
    totals = [0.0] * len(history)
    mine = 0.0
    for weight, count in FORM_PARTS:
        rates = [count(r) / r['rounds_played'] for r in history]
        mean = sum(rates) / len(rates)
        spread = math.sqrt(sum((x - mean) ** 2 for x in rates) / (len(rates) - 1))
        if not spread:
            continue

        def gap(rate):
            return weight * max(-FORM_CAP, min(FORM_CAP, (rate - mean) / spread))
        totals = [total + gap(rate) for total, rate in zip(totals, rates)]
        mine += gap(count(game) / game['rounds_played'])
    beaten = sum(1.0 if t < mine else 0.5 if t == mine else 0.0 for t in totals)
    return round(100 * beaten / len(totals))


def recent_form(games: Sequence[Dict[str, Any]], last: int
                ) -> List[Tuple[Dict[str, Any], int]]:
    """The newest analysed games that have a Form, oldest first."""
    scored = []
    for i in range(len(games) - 1, -1, -1):
        if len(scored) == last:
            break
        if games[i].get('has_rich'):
            score = form(games[i], games[:i])
            if score is None:
                break
            scored.append((games[i], score))
    return scored[::-1]


# ---------------------------------------------------------------------------
# Goals
# ---------------------------------------------------------------------------

BLOCK_GAMES = 20
EXTENDED_GAMES = 40
MIN_GOAL_GAMES = 40             # behind a baseline, or its spread is a guess itself
IMPROVED = 1.64                 # standard errors better than the baseline
LOOKING_BETTER = 1.0
# A game nobody could analyse by then never will be, and is left out.
GIVE_UP = timedelta(days=7)


class Goal(NamedTuple):
    """A stat to work on and the usual it started from, frozen."""
    stat: str
    started_at: datetime        # only games after this count
    baseline: Usual
    block_games: int = BLOCK_GAMES


class Bars(NamedTuple):
    improved: float
    better: float
    slipped: float


def bars(goal: Goal) -> Bars:
    """Where the block has to land. Fixed from the start, for a block of
    typical games, so the target never moves."""
    base = goal.baseline
    error = base.error(goal.block_games * base.bottom / base.games)
    up = better(goal.stat)
    return Bars(base.value + up * IMPROVED * error, base.value + up * LOOKING_BETTER * error,
                base.value - up * IMPROVED * error)


def verdict(goal: Goal, result: float) -> str:
    """``improved``, ``better``, ``flat`` or ``slipped`` for a finished block."""
    up, bar = better(goal.stat), bars(goal)
    result = shown(goal.stat, result) * up
    if result >= shown(goal.stat, bar.improved) * up:
        return 'improved'
    if result >= shown(goal.stat, bar.better) * up:
        return 'better'
    if result <= shown(goal.stat, bar.slipped) * up:
        return 'slipped'
    return 'flat'


class Progress(NamedTuple):
    games: Tuple[Dict[str, Any], ...]       # counted so far, oldest first
    value: Optional[float]                  # pooled over them
    waiting: Tuple[Dict[str, Any], ...]     # played in the block, not analysed yet
    verdict: Optional[str]                  # only once the block is complete
    saved: float                            # events better than the old rate would have given


def progress(goal: Goal, games: Sequence[Dict[str, Any]], now: datetime) -> Progress:
    """The goal's block as it stands.

    The block is the first games played after the start, in playing order and
    whichever account they were on. A game still waiting for its analysis keeps
    its place, so a verdict never comes from skipping it. One that can't be
    measured (nobody was hit, or nobody could analyse it) gives its place up.
    """
    counted, waiting = [], []
    for row in games:
        if started(row) <= goal.started_at:
            continue
        if parts(goal.stat, row):
            counted.append(row)
        elif (goal.stat in ANALYSED and trends.needs_analysis(row)
              and now - started(row) < GIVE_UP):
            waiting.append(row)
        if len(counted) + len(waiting) == goal.block_games:
            break
    total = value(goal.stat, counted)
    done = len(counted) == goal.block_games
    saved = 0.0
    if counted:
        found = [parts(goal.stat, r) for r in counted]
        extra = sum(t for t, _ in found) - goal.baseline.value * sum(b for _, b in found)
        saved = better(goal.stat) * extra / (100 if stat(goal.stat).unit == '%' else 1)
    return Progress(tuple(counted), total, tuple(waiting),
                    verdict(goal, total) if done else None, saved)


def role_shift(goal: Goal, block: Sequence[Dict[str, Any]], before: Sequence[Dict[str, Any]],
               role_of: RoleOf) -> Optional[str]:
    """The role a block had more of, when playing it more often explains at
    least half of how far the stat moved: that is a different agent, not a
    different player. None when it doesn't."""
    history = [(r, parts(goal.stat, r)) for r in before if parts(goal.stat, r)][-BASELINE_GAMES:]
    now = [(r, parts(goal.stat, r)) for r in block if parts(goal.stat, r)]

    def by_role(found):
        result: Dict[Optional[str], List[Tuple[float, float]]] = {}
        for row, part in found:
            result.setdefault(role_of(row.get('agent')), []).append(part)
        return result

    def share(roles, role):
        return (sum(b for _, b in roles.get(role, ())) / sum(b for p in roles.values() for _, b in p)
                if roles else 0.0)
    was, played = by_role(history), by_role(now)
    if not was or not played:
        return None
    level = {role: sum(t for t, _ in p) / sum(b for _, b in p)
             for role, p in was.items() if role and len(p) >= MIN_SIDE_GAMES}
    usual_level = sum(t for _, (t, _) in history) / sum(b for _, (_, b) in history)
    expected = sum(share(played, role) * level.get(role, usual_level) for role in played)
    moved = (sum(t for _, (t, _) in now) / sum(b for _, (_, b) in now)) - usual_level
    if not moved or (expected - usual_level) / moved < 0.5:
        return None
    return max((r for r in played if r in level), default=None,
               key=lambda r: share(played, r) - share(was, r))


class Standing(NamedTuple):
    """Where a stat that could be a goal is at the moment."""
    stat: str
    recent: float               # over the last block of games
    usual: Usual
    spreads: float              # of a block, positive is better

    @property
    def low(self) -> bool:
        """Far enough down to be worth a mention, though it may still be luck."""
        return self.spreads <= -0.5


def standings(games: Sequence[Dict[str, Any]]) -> List[Standing]:
    """Every stat with enough games to be a goal, the furthest below the
    player's usual first."""
    found = []
    for key in GOALS:
        history = [p for p in (parts(key, r) for r in games) if p]
        normal = usual(history[-BASELINE_GAMES:])
        if len(history) < MIN_GOAL_GAMES or normal is None or not normal.spread:
            continue
        top, bottom = (sum(x) for x in zip(*history[-BLOCK_GAMES:]))
        gap = better(key) * (top / bottom - normal.value)
        found.append(Standing(key, top / bottom, normal, gap / normal.error(bottom)))
    return sorted(found, key=lambda s: s.spreads)


# ---------------------------------------------------------------------------
# What goes with the goal's stat
# ---------------------------------------------------------------------------

CONDITION_GAMES = 200
MIN_SIDE_GAMES = 8
STRETCH = 50                    # shuffled within these, so slow change isn't a finding
SHUFFLES = 500
CONFIDENCE = 0.95


class Finding(NamedTuple):
    kind: str                   # which condition, as named by the caller
    name: str
    inside: float
    outside: float
    inside_games: int
    outside_games: int


def finding(key: str, games: Sequence[Dict[str, Any]],
            conditions: Callable[[Dict[str, Any]], Dict[str, Optional[str]]]
            ) -> Optional[Finding]:
    """The one condition that goes with ``key`` most clearly, or None when
    nothing does better than chance.

    ``conditions`` names what a game was played under, such as its agent. Look
    at enough of them and something always stands out, so the best is kept only
    if it beats the best of 95% of shuffles of the same games.
    """
    usable = [(p, r) for p, r in ((parts(key, r), r) for r in games) if p][-CONDITION_GAMES:]
    normal = usual([p for p, _ in usable])
    if normal is None or not normal.spread:
        return None
    members: Dict[Tuple[str, str], List[int]] = {}
    for i, (_, row) in enumerate(usable):
        for kind, name in conditions(row).items():
            if name:
                members.setdefault((kind, name), []).append(i)
    # One agent can be all there is of a role: the same games are one condition.
    seen, sides = set(), []
    for label, inside in members.items():
        if (min(len(inside), len(usable) - len(inside)) >= MIN_SIDE_GAMES
                and tuple(inside) not in seen):
            seen.add(tuple(inside))
            sides.append((label, inside))
    if not sides:
        return None

    def distances(sample) -> List[float]:
        off = [t - normal.value * b for t, b in sample]
        result = []
        for _, inside in sides:
            bottom = sum(sample[i][1] for i in inside)
            luck = normal.spread * math.sqrt(bottom * (1 - bottom / normal.bottom))
            result.append(abs(sum(off[i] for i in inside)) / luck if luck else 0.0)
        return result

    found = [p for p, _ in usable]
    actual = distances(found)
    best = max(range(len(sides)), key=actual.__getitem__)
    order = random.Random(len(usable))      # the same games always say the same
    allowed = int(SHUFFLES * (1 - CONFIDENCE))
    for _ in range(SHUFFLES):
        mixed = []
        for at in range(0, len(found), STRETCH):
            stretch = found[at:at + STRETCH]
            order.shuffle(stretch)
            mixed += stretch
        if max(distances(mixed)) >= actual[best]:
            allowed -= 1
            if allowed < 0:
                return None
    (kind, name), inside = sides[best]
    outside = sorted(set(range(len(usable))) - set(inside))

    def level(which):
        return sum(found[i][0] for i in which) / sum(found[i][1] for i in which)
    return Finding(kind, name, level(inside), level(outside), len(inside), len(outside))
