"""Insights: what goes with winning, and how stats relate across game modes.

Pure computation over the same per-match rows as ``trends`` (see
``database.get_trend_rows``). Each function answers one question:

* :func:`win_factors` - which stats differ most between your wins and losses?
* :func:`win_rate_by_level` - do you win more when a given stat is high?
* :func:`relationship` - does stat X (in one mode) move with stat Y (in another)?
* :func:`warmup_effect` - do you play better after deathmatch warm-up?
* :func:`breakdown` - how does a stat split by map, agent, weekday or fatigue?

Everything here describes association in one player's own history. None of it
proves cause, and small samples are noisy, so every result carries its sample
size and the callers refuse to draw conclusions below ``MIN_*`` thresholds.
"""

import math
from bisect import bisect_left
from datetime import timedelta
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from trends import STATS, Stat, accumulate, mode_label, row_contributes, totals_contribute

# Stats that can explain a result. Win rate is the outcome itself.
FACTOR_STATS: Tuple[str, ...] = tuple(k for k in STATS if k != 'win')

# Smallest group sizes worth reporting.
MIN_GROUP_GAMES = 5         # wins and losses each, per factor
MIN_LEVEL_GAMES = 12        # decided games to split into three levels
MIN_PER_LEVEL_GAMES = 4     # games in every level before it gets a verdict
MIN_POINTS = 6              # points for a correlation
MIN_WARMUP_GAMES = 4        # warmed-up and cold games each

# A practice game counts as a warm-up for a match starting within this window.
WARMUP_WINDOW = timedelta(hours=2)
WARMUP_MODES = frozenset({'deathmatch', 'teamdeathmatch'})
# A break this long starts a new play session (for "game N of the session").
SESSION_GAP = timedelta(hours=3)


def game_value(stat: Stat, row: Dict[str, Any]) -> Optional[float]:
    """A stat's value in one match; None when the match lacks its inputs."""
    return stat.compute(accumulate([row]))


def pooled(stat: Stat, rows: Sequence[Dict[str, Any]]) -> Optional[float]:
    """A stat over several matches, from summed counts."""
    return stat.compute(accumulate(rows)) if rows else None


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _variance(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    m = _mean(values)
    return sum((v - m) ** 2 for v in values) / (len(values) - 1)


# ---------------------------------------------------------------------------
# Win factors
# ---------------------------------------------------------------------------

def directions_disagree(effect: float, gap: float, stat: Stat) -> bool:
    """Whether a per-game effect and the pooled levels point opposite ways.

    The effect compares the average game in wins with the average game in
    losses, while the pooled levels weigh every count, so one huge game can
    flip the pooled direction. A gap that rounds to nothing on the card
    cannot visibly contradict anything, so it never disagrees.
    """
    if not effect or round(gap, stat.decimals) == 0:
        return False
    return (effect > 0) != (gap > 0)


class Factor(NamedTuple):
    stat: str
    in_wins: float          # stat pooled over wins
    in_losses: float        # stat pooled over losses
    wins: int               # wins carrying the stat's inputs (the pool's games)
    losses: int
    effect: float           # standardised gap between wins and losses;
                            # +/-inf for complete separation (see win_factors)

    @property
    def gap(self) -> float:
        return self.in_wins - self.in_losses

    @property
    def separated(self) -> bool:
        """Every win shares one value and every loss another: no finite d."""
        return math.isinf(self.effect)

    @property
    def mixed(self) -> bool:
        """The per-game gap and the pooled levels point opposite ways."""
        return directions_disagree(self.effect, self.gap, STATS[self.stat])


def win_factors(rows: Sequence[Dict[str, Any]],
                stat_keys: Sequence[str] = FACTOR_STATS) -> List[Factor]:
    """Stats ranked by how sharply they separate wins from losses.

    The ranking uses a standardised effect size (Cohen's d over per-game
    values): the gap between the average win and the average loss, in units of
    the stat's own game-to-game spread. That makes a 3-point headshot gap and a
    0.3 K/D gap comparable. Levels shown to the reader are pooled from counts
    over every game carrying the stat's inputs, including games whose own
    value is undefined (a deathless game's kills still pool).

    When every win shares one value and every loss another, the spread is
    zero and no finite d exists: that is complete separation, reported with
    an infinite effect of the right sign rather than silently dropped. The
    same constant on both sides still separates nothing and is left out.
    """
    wins = [r for r in rows if r.get('won') == 1]
    losses = [r for r in rows if r.get('won') == 0]
    if min(len(wins), len(losses)) < MIN_GROUP_GAMES:
        return []

    win_totals = [accumulate([r]) for r in wins]
    loss_totals = [accumulate([r]) for r in losses]
    win_groups, loss_groups = {}, {}
    factors = []
    for key in stat_keys:
        stat = STATS[key]
        won = [(i, value) for i, t in enumerate(win_totals)
               if (value := stat.compute(t)) is not None]
        lost = [(i, value) for i, t in enumerate(loss_totals)
                if (value := stat.compute(t)) is not None]
        if len(won) < MIN_GROUP_GAMES or len(lost) < MIN_GROUP_GAMES:
            continue
        w_vals, l_vals = [v for _, v in won], [v for _, v in lost]
        spread = math.sqrt(((len(w_vals) - 1) * _variance(w_vals)
                            + (len(l_vals) - 1) * _variance(l_vals))
                           / (len(w_vals) + len(l_vals) - 2))
        w_mean, l_mean = _mean(w_vals), _mean(l_vals)
        if spread == 0:
            if w_mean == l_mean:
                continue
            effect = math.inf if w_mean > l_mean else -math.inf
        else:
            effect = (w_mean - l_mean) / spread
        # The pooled levels take every game carrying the stat's inputs, not
        # only those with a defined single-game value.
        won_pool = tuple(i for i, t in enumerate(win_totals)
                         if totals_contribute(key, t))
        lost_pool = tuple(i for i, t in enumerate(loss_totals)
                          if totals_contribute(key, t))
        in_wins = stat.compute(_factor_group_totals(wins, won_pool, win_groups))
        in_losses = stat.compute(_factor_group_totals(losses, lost_pool, loss_groups))
        if in_wins is None or in_losses is None:
            continue
        factors.append(Factor(key, in_wins, in_losses, len(won_pool),
                              len(lost_pool), effect))
    factors.sort(key=lambda f: abs(f.effect), reverse=True)
    return factors


def _factor_group_totals(rows, indices, groups):
    # Several stats can use exactly the same matches. Reuse the pooled counts
    # while keeping matches without the stat's inputs out of its denominator.
    if indices not in groups:
        groups[indices] = accumulate([rows[i] for i in indices])
    return groups[indices]


def effect_label(effect: float) -> str:
    """Plain-language size of a standardised wins-vs-losses gap."""
    if math.isinf(effect):
        return 'complete separation'
    size = abs(effect)
    if size < 0.2:
        return 'no real difference'
    if size < 0.5:
        return 'small difference'
    if size < 0.8:
        return 'clear difference'
    return 'big difference'


# ---------------------------------------------------------------------------
# Win rate by level of a stat
# ---------------------------------------------------------------------------

class Level(NamedTuple):
    label: str              # 'Low' / 'Middle' / 'High'
    low: float              # stat range of the games in this level
    high: float
    games: int
    wins: int

    @property
    def win_rate(self) -> float:
        return self.wins / self.games * 100


def win_rate_by_level(rows: Sequence[Dict[str, Any]], stat_key: str) -> List[Level]:
    """Win rate in your low, middle and high games for a stat.

    The three tie-safe levels aim at thirds of *your own* games, so "High"
    means high for you; equal values always share a level, so the levels can
    be very uneven and are only called thirds when their sizes nearly match.
    Returns [] below ``MIN_LEVEL_GAMES`` decided games with the stat, or when
    the stat varies too little to form three levels. Callers must not draw a
    verdict while any level holds under ``MIN_PER_LEVEL_GAMES`` games.
    """
    stat = STATS[stat_key]
    games = [(game_value(stat, r), r['won']) for r in rows if r.get('won') is not None]
    games = sorted(((v, won) for v, won in games if v is not None), key=lambda g: g[0])
    if len(games) < MIN_LEVEL_GAMES:
        return []
    n = len(games)
    values = [v for v, _ in games]
    # Games with the same value must share a level: splitting a tie would put
    # them in "Low" or "High" arbitrarily and invent a pattern. Each cut moves
    # to the nearest boundary between two different values.
    cuts = [0, _tie_safe_cut(values, n // 3), _tie_safe_cut(values, n - n // 3), n]
    if not cuts[0] < cuts[1] < cuts[2] < cuts[3]:
        return []
    levels = []
    for label, start, end in zip(('Low', 'Middle', 'High'), cuts, cuts[1:]):
        chunk = games[start:end]
        levels.append(Level(label, chunk[0][0], chunk[-1][0], len(chunk),
                            sum(1 for _, won in chunk if won)))
    return levels


def _tie_safe_cut(values: Sequence[float], index: int) -> int:
    """The position nearest ``index`` in sorted ``values`` that does not
    separate two equal values."""
    down = index
    while 0 < down < len(values) and values[down - 1] == values[down]:
        down -= 1
    up = index
    while 0 < up < len(values) and values[up - 1] == values[up]:
        up += 1
    return down if index - down <= up - index else up


# ---------------------------------------------------------------------------
# Relationship between two stats
# ---------------------------------------------------------------------------

class Relationship(NamedTuple):
    points: List[Tuple[float, float]]
    unit: str                       # what one point is: 'game' or 'day'
    r: Optional[float]              # Pearson correlation, None below MIN_POINTS
    slope: Optional[float]          # least-squares line y = slope * x + intercept
    intercept: Optional[float]


def pearson(points: Sequence[Tuple[float, float]]) -> Optional[float]:
    if len(points) < 2:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    mx, my = _mean(xs), _mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in points) / math.sqrt(sxx * syy)


def relationship(rows: Sequence[Dict[str, Any]], x_stat: str, x_mode: str,
                 y_stat: str, y_mode: str) -> Relationship:
    """Pair stat X in ``x_mode`` with stat Y in ``y_mode``.

    Within one mode each point is a game. Across modes a single game can't
    carry both, so each point is a calendar day on which both modes were
    played: that day's X against that day's Y. Win rate is all-or-nothing in
    a single game, so it is always paired per day too. ``rows`` must come
    from ``trends.filter_rows`` (they need ``_dt``).
    """
    sx, sy = STATS[x_stat], STATS[y_stat]
    points: List[Tuple[float, float]] = []
    if x_mode == y_mode and 'win' not in (x_stat, y_stat):
        unit = 'game'
        for row in rows:
            if row.get('mode') != x_mode:
                continue
            totals = accumulate([row])
            x, y = sx.compute(totals), sy.compute(totals)
            if x is not None and y is not None:
                points.append((x, y))
    else:
        unit = 'day'
        days: Dict[Any, Dict[str, List[Dict[str, Any]]]] = {}
        for row in rows:
            if row.get('mode') in (x_mode, y_mode):
                days.setdefault(row['_dt'].date(), {}).setdefault(row['mode'], []).append(row)
        for day in sorted(days):
            x_rows = days[day].get(x_mode, [])
            y_rows = days[day].get(y_mode, [])
            if not x_rows or not y_rows:
                continue
            x_totals = accumulate(x_rows)
            y_totals = x_totals if x_mode == y_mode else accumulate(y_rows)
            x, y = sx.compute(x_totals), sy.compute(y_totals)
            if x is not None and y is not None:
                points.append((x, y))

    r = slope = intercept = None
    if len(points) >= MIN_POINTS:
        r = pearson(points)
        if r is not None:
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            mx, my = _mean(xs), _mean(ys)
            slope = sum((x - mx) * (y - my) for x, y in points) / sum((x - mx) ** 2 for x in xs)
            intercept = my - slope * mx
    return Relationship(points, unit, r, slope, intercept)


def correlation_label(r: Optional[float]) -> str:
    """Plain-language strength and direction of a correlation."""
    if r is None:
        return 'not enough data'
    size = abs(r)
    if size < 0.2:
        return 'no clear link'
    strength = 'weak' if size < 0.4 else 'moderate' if size < 0.6 else 'strong'
    return f"{strength} {'positive' if r > 0 else 'negative'} link"


# ---------------------------------------------------------------------------
# Warm-up effect
# ---------------------------------------------------------------------------

WARMUP_STATS: Tuple[str, ...] = ('win', 'hs', 'kd', 'acs', 'adr')


class WarmupMetric(NamedTuple):
    stat: str
    warm: Optional[float]
    cold: Optional[float]
    warm_games: int = 0
    cold_games: int = 0


class Warmup(NamedTuple):
    warm_games: int
    cold_games: int
    metrics: List[WarmupMetric]
    unknown_games: int = 0


def warmup_effect(rows: Sequence[Dict[str, Any]], mode: str) -> Warmup:
    """Compare ``mode`` games played after a practice warm-up with cold ones.

    A game is "warmed up" when a deathmatch or team deathmatch started within
    ``WARMUP_WINDOW`` before it. ``rows`` must hold every mode (the practice
    games are the evidence) and come from ``trends.filter_rows``.
    Targets need ``practice_covered`` for the full lookback; other targets
    are unknown, excluded from both cohorts and counted separately.
    """
    practice = sorted(r['_dt'] for r in rows if r.get('mode') in WARMUP_MODES)
    warm, cold = [], []
    unknown = 0
    for row in rows:
        if row.get('mode') != mode:
            continue
        if not row.get('practice_covered'):
            unknown += 1
            continue
        start = row['_dt']
        previous = bisect_left(practice, start) - 1
        warmed = previous >= 0 and practice[previous] >= start - WARMUP_WINDOW
        (warm if warmed else cold).append(row)

    def eligible(key, cohort):
        # Deathless games contribute real counts to pooled K/D even though
        # their individual quotient is undefined.
        if key in ('kd', 'kda'):
            fields = ('kills', 'deaths', 'assists') if key == 'kda' else ('kills', 'deaths')
            return [r for r in cohort if all(r.get(f) is not None for f in fields)]
        return [r for r in cohort if game_value(STATS[key], r) is not None]

    metrics = []
    for key in WARMUP_STATS:
        measured_warm, measured_cold = eligible(key, warm), eligible(key, cold)
        metrics.append(WarmupMetric(
            key, STATS[key].compute(accumulate(measured_warm)),
            STATS[key].compute(accumulate(measured_cold)),
            len(measured_warm), len(measured_cold)))
    return Warmup(len(warm), len(cold), metrics, unknown)


# ---------------------------------------------------------------------------
# Breakdown by a dimension
# ---------------------------------------------------------------------------

DIMENSIONS: Dict[str, str] = {
    'map': 'Map',
    'agent': 'Agent',
    'session': 'Game of the session',
    'weekday': 'Day of the week',
}
_WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
_SESSION_LABELS = ('1st', '2nd', '3rd', '4th', '5th+')


class Group(NamedTuple):
    label: str
    value: Optional[float]
    games: int              # games carrying the stat's inputs (eligible games)


def _session_positions(rows: Sequence[Dict[str, Any]]) -> List[int]:
    """Zero-based position of each (time-ordered) row within its play session.

    A new session starts when the gap between two game *starts* reaches
    ``SESSION_GAP`` (game durations are not stored, so this is start-to-start,
    not the break between games). Positions follow the rows handed in, so
    callers that want sessions spanning modes pass every mode's rows; see
    :func:`annotate_session_positions`.
    """
    positions, previous, position = [], None, 0
    for row in rows:
        position = 0 if previous is None or row['_dt'] - previous >= SESSION_GAP else position + 1
        positions.append(position)
        previous = row['_dt']
    return positions


def annotate_session_positions(rows: Sequence[Dict[str, Any]]) -> None:
    """Stamp each row with its ``_session_pos`` within its play session.

    Sessions span modes and ranges: pass the player's full time-ordered
    history in every mode, then trim. The stamped rows keep the position
    their full history gives them, so the first game inside a range is not
    relabelled the first game of a session that began before it.
    """
    for row, position in zip(rows, _session_positions(rows)):
        row['_session_pos'] = position


def breakdown(rows: Sequence[Dict[str, Any]], dimension: str, stat_key: str) -> List[Group]:
    """A stat split by map, agent, position in the play session or weekday.

    Maps and agents are ordered best first; the ordered dimensions keep their
    natural order. ``rows`` must be one mode's rows from ``trends.filter_rows``.
    A group's ``games`` counts only games carrying the stat's inputs, so
    thresholds and the displayed sample never credit unmeasured games. The
    session dimension uses ``_session_pos`` stamps when every row carries
    one (see :func:`annotate_session_positions`), and otherwise derives
    positions from ``rows`` alone.
    """
    stat = STATS[stat_key]
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    if dimension == 'session':
        stamped = [row.get('_session_pos') for row in rows]
        positions = stamped if all(p is not None for p in stamped) \
            else _session_positions(rows)
        for row, position in zip(rows, positions):
            label = _SESSION_LABELS[min(position, len(_SESSION_LABELS) - 1)]
            buckets.setdefault(label, []).append(row)
        order = [label for label in _SESSION_LABELS if label in buckets]
    elif dimension == 'weekday':
        for row in rows:
            buckets.setdefault(_WEEKDAYS[row['_dt'].weekday()], []).append(row)
        order = [label for label in _WEEKDAYS if label in buckets]
    else:
        for row in rows:
            buckets.setdefault(row.get(dimension) or 'Unknown', []).append(row)
        order = None

    groups = [Group(label, pooled(stat, members),
                    sum(1 for r in members if row_contributes(stat_key, r)))
              for label, members in buckets.items()]
    if order is not None:
        by_label = {g.label: g for g in groups}
        return [by_label[label] for label in order]
    sign = -1 if stat.higher_is_better else 1
    groups.sort(key=lambda g: (g.value is None, sign * (g.value or 0), g.label))
    return groups


def describe_modes(x_mode: str, y_mode: str) -> str:
    if x_mode == y_mode:
        return mode_label(x_mode)
    return f"{mode_label(x_mode)} vs {mode_label(y_mode)}"
