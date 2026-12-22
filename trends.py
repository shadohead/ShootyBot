"""Stat trends: turn a player's per-match rows into chartable time series.

Pure computation - no Discord, database or API access - so every rule here is
unit-testable. The data comes from ``database.get_trend_rows`` (one dict per
match: the lightweight scoreboard line every mode has, plus the round-analysis
columns for matches whose full details were processed).

Two rules shape everything in this module:

* **Ratios are computed from summed counts, never by averaging percentages.**
  A day of three deathmatches is ``sum(headshots) / sum(shots)``, so a 4-kill
  warm-up game can't swing the day the way a mean of per-game percentages would.
* **A stat is simply absent where its inputs are.** Deathmatch is not played in
  rounds and Riot publishes no hit breakdown for it, so ADR/ACS/KAST and
  headshot % produce no points there rather than a misleading zero.
"""

from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from operator import itemgetter
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from pytz.tzinfo import BaseTzInfo

# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------

# Canonical mode key -> display name. Order is the order shown in the UI.
MODES: Dict[str, str] = {
    'competitive': 'Competitive',
    'deathmatch': 'Deathmatch',
    'teamdeathmatch': 'Team Deathmatch',
    'unrated': 'Unrated',
    'swiftplay': 'Swiftplay',
    'spikerush': 'Spike Rush',
}

# Modes played as a series of rounds. Only these have a meaningful round count:
# deathmatch has none, and team deathmatch's team "scores" are kill totals.
ROUND_MODES = frozenset({'competitive', 'unrated', 'swiftplay', 'spikerush',
                         'premier', 'replication', 'newmap', 'custom'})

# Aim-practice modes, where Riot's data is thinnest (see trend_view).
NO_ROUND_PRACTICE_MODES = frozenset({'deathmatch', 'teamdeathmatch'})

# The practice loop this feature exists for: aim training modes next to ranked.
DEFAULT_MODES: Tuple[str, ...] = ('competitive', 'deathmatch', 'teamdeathmatch')

# Henrik reports modes under several spellings depending on the endpoint:
# display names ("Team Deathmatch"), queue ids ("hurm") and filter values
# ("teamdeathmatch"). Everything is folded onto the canonical keys above.
_MODE_ALIASES: Dict[str, str] = {
    'hurm': 'teamdeathmatch',
    'tdm': 'teamdeathmatch',
    'standard': 'unrated',
    'ggteam': 'escalation',
    'onefa': 'replication',
    'snowball': 'snowballfight',
}


def normalize_mode(value: Any) -> Optional[str]:
    """Canonical lowercase mode key for any Henrik mode spelling."""
    if not value or not isinstance(value, str):
        return None
    key = ''.join(ch for ch in value.lower() if ch.isalnum())
    if not key:
        return None
    return _MODE_ALIASES.get(key, key)


def mode_label(mode: str) -> str:
    return MODES.get(mode, mode.title())


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

class Totals(dict):
    """Summed raw counts for a bucket of matches (missing keys read as 0)."""

    def __missing__(self, key: str) -> float:
        return 0


# Columns summed from every row.
_LIGHT_FIELDS = ('kills', 'deaths', 'assists', 'score', 'headshots', 'bodyshots',
                 'legshots', 'damage_made', 'damage_received')
# Round-analysis columns, present only for matches with processed full details.
_RICH_FIELDS = ('kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
                'multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k')
# Attack/defense split, present only for matches analysed with side tracking.
_SIDE_FIELDS = ('atk_rounds', 'atk_wins', 'atk_kills', 'atk_deaths',
                'def_rounds', 'def_wins', 'def_kills', 'def_deaths')


def accumulate(rows: Sequence[Dict[str, Any]]) -> Totals:
    """Sum the raw counts of ``rows`` into one :class:`Totals`.

    Denominators are tracked separately per data source so a bucket mixing
    matches with and without round analysis still divides like by like:
    ``rounds`` counts rounds of every round-based match, ``rich_rounds`` only
    those of matches that carry the round-analysis columns.
    """
    t = Totals()
    for row in rows:
        t['games'] += 1
        for field in _LIGHT_FIELDS:
            t[field] += row.get(field) or 0
        rounds = row.get('rounds_played') or 0
        if rounds > 0:
            t['rounds'] += rounds
            t['round_games'] += 1
            # Damage/score only count toward per-round stats when the match
            # has a round count to divide by.
            t['round_score'] += row.get('score') or 0
            t['round_kills'] += row.get('kills') or 0
            t['round_assists'] += row.get('assists') or 0
            t['round_damage_made'] += row.get('damage_made') or 0
            t['round_damage_received'] += row.get('damage_received') or 0
        if row.get('won') is not None:
            t['decided'] += 1
            t['wins'] += 1 if row.get('won') else 0
        if row.get('has_rich') and rounds > 0:
            t['rich_games'] += 1
            t['rich_rounds'] += rounds
            for field in _RICH_FIELDS:
                t[field] += row.get(field) or 0
            t['pistol_rounds_won'] += row.get('pistol_rounds_won') or 0
            t['pistol_rounds_played'] += row.get('pistol_rounds_played') or 0
            if row.get('has_sides'):
                for field in _SIDE_FIELDS:
                    t[field] += row.get(field) or 0
    return t


def _ratio(num: float, den: float, scale: float = 1.0) -> Optional[float]:
    return (num / den) * scale if den else None


def _shots(t: Totals) -> float:
    return t['headshots'] + t['bodyshots'] + t['legshots']


class Stat(NamedTuple):
    key: str
    label: str
    description: str
    compute: Callable[[Totals], Optional[float]]
    unit: str = ''              # suffix when formatting ('%' or '')
    decimals: int = 1
    higher_is_better: bool = True
    signed: bool = False        # value itself is a +/- differential


STATS: Dict[str, Stat] = {s.key: s for s in (
    Stat('hs', 'Headshot %', 'Share of your hits that were headshots',
         lambda t: _ratio(t['headshots'], _shots(t), 100), unit='%'),
    Stat('kd', 'K/D', 'Kills per death',
         lambda t: _ratio(t['kills'], t['deaths']), decimals=2),
    Stat('kda', 'KDA', 'Kills + assists per death',
         lambda t: _ratio(t['kills'] + t['assists'], t['deaths']), decimals=2),
    Stat('kills', 'Kills per game', 'Average kills per match',
         lambda t: _ratio(t['kills'], t['games'])),
    Stat('acs', 'ACS', 'Average combat score per round',
         lambda t: _ratio(t['round_score'], t['rounds']), decimals=0),
    Stat('adr', 'ADR', 'Average damage per round',
         lambda t: _ratio(t['round_damage_made'], t['rounds']), decimals=0),
    Stat('dd', 'Damage delta', 'Damage dealt minus damage taken, per round',
         lambda t: _ratio(t['round_damage_made'] - t['round_damage_received'], t['rounds']),
         decimals=0, signed=True),
    Stat('kpr', 'Kills per round', 'Kills per round played',
         lambda t: _ratio(t['round_kills'], t['rounds']), decimals=2),
    Stat('apr', 'Assists per round', 'Assists per round played',
         lambda t: _ratio(t['round_assists'], t['rounds']), decimals=2),
    Stat('win', 'Win rate', 'Share of matches won',
         lambda t: _ratio(t['wins'], t['decided'], 100), unit='%', decimals=0),
    Stat('kast', 'KAST', 'Rounds with a kill, assist, survival or trade',
         lambda t: _ratio(t['kast_rounds'], t['rich_rounds'], 100), unit='%', decimals=0),
    Stat('fbd', 'First blood diff', 'First kills minus first deaths, per game',
         lambda t: _ratio(t['first_bloods'] - t['first_deaths'], t['rich_games']),
         decimals=2, signed=True),
    Stat('fdr', 'First death %', 'Share of rounds you were the first to die in (lower is better)',
         lambda t: _ratio(t['first_deaths'], t['rich_rounds'], 100), unit='%',
         higher_is_better=False),
    Stat('surv', 'Survival %', 'Share of rounds you were alive at the end',
         lambda t: _ratio(t['rounds_survived'], t['rich_rounds'], 100), unit='%', decimals=0),
    Stat('atk', 'Attack round win %', 'Share of attacking rounds your team won',
         lambda t: _ratio(t['atk_wins'], t['atk_rounds'], 100), unit='%', decimals=0),
    Stat('def', 'Defense round win %', 'Share of defending rounds your team won',
         lambda t: _ratio(t['def_wins'], t['def_rounds'], 100), unit='%', decimals=0),
    Stat('atkkd', 'Attack K/D', 'Kills per death on attacking rounds',
         lambda t: _ratio(t['atk_kills'], t['atk_deaths']), decimals=2),
    Stat('defkd', 'Defense K/D', 'Kills per death on defending rounds',
         lambda t: _ratio(t['def_kills'], t['def_deaths']), decimals=2),
    Stat('pistol', 'Pistol round win %', 'Share of pistol rounds your team won',
         lambda t: _ratio(t['pistol_rounds_won'], t['pistol_rounds_played'], 100),
         unit='%', decimals=0),
    # Each multikills_* column counts rounds with exactly that many kills
    # (5k: five or more), so the four never overlap.
    Stat('mk2', '2+ kill rounds %', 'Share of rounds with two or more kills',
         lambda t: _ratio(t['multikills_2k'] + t['multikills_3k'] + t['multikills_4k']
                          + t['multikills_5k'], t['rich_rounds'], 100), unit='%'),
    Stat('mk', 'Multikills per game', 'Rounds with 3+ kills, per game',
         lambda t: _ratio(t['multikills_3k'] + t['multikills_4k'] + t['multikills_5k'],
                          t['rich_games']), decimals=2),
)}

DEFAULT_STAT = 'hs'

# Totals keys whose presence shows a game actually carries a stat's inputs.
# A game can carry inputs without having a defined single-game value: a
# deathless game's K/D is undefined, but its kills still belong in every
# pooled ratio. Series, windows and eligible-game counts use this test,
# while a per-game value stays ``None`` where the quotient is undefined.
_STAT_PRESENCE: Dict[str, Tuple[str, ...]] = {
    'hs': ('headshots', 'bodyshots', 'legshots'),
    'kd': ('kills', 'deaths'),
    'kda': ('kills', 'assists', 'deaths'),
    'kills': ('games',),
    'acs': ('rounds',),
    'adr': ('rounds',),
    'dd': ('rounds',),
    'kpr': ('rounds',),
    'apr': ('rounds',),
    'win': ('decided',),
    'kast': ('rich_rounds',),
    'fbd': ('rich_games',),
    'fdr': ('rich_rounds',),
    'surv': ('rich_rounds',),
    'atk': ('atk_rounds',),
    'def': ('def_rounds',),
    'atkkd': ('atk_kills', 'atk_deaths'),
    'defkd': ('def_kills', 'def_deaths'),
    'pistol': ('pistol_rounds_played',),
    'mk2': ('rich_rounds',),
    'mk': ('rich_games',),
}


def totals_contribute(stat_key: str, totals: Totals) -> bool:
    """Whether ``totals`` (usually one game's) carry ``stat_key``'s inputs."""
    return sum(totals[key] for key in _STAT_PRESENCE[stat_key]) > 0


def row_contributes(stat_key: str, row: Dict[str, Any]) -> bool:
    """Whether one match row's counts belong in ``stat_key`` pools and counts."""
    return totals_contribute(stat_key, accumulate([row]))

# Stats computed from round-by-round analysis of the full match payload. They
# only exist for matches the bot has fetched and processed in full.
RICH_STATS = frozenset({'kast', 'fbd', 'fdr', 'surv', 'mk2', 'mk', 'atk', 'def',
                        'atkkd', 'defkd', 'pistol'})
# ...of which these also need the attack/defense split.
SIDE_STATS = frozenset({'atk', 'def', 'atkkd', 'defkd'})


ANALYSIS_VERSION = 3
# How many of a player's newest competitive games the bot keeps analysed in
# full, however long ago they were played (see match_backfill). Coaching needs
# about 100 to tell a real change from luck.
ANALYSED_GAMES = 120


def needs_analysis(row: Dict[str, Any]) -> bool:
    """Whether a round-based match still lacks (some of) its round analysis."""
    if not row.get('rounds_played'):
        return False
    return (row.get('analysis_version', 0) != ANALYSIS_VERSION
            or not row.get('analysis_valid'))


def format_value(stat: Stat, value: Optional[float], delta: bool = False) -> str:
    """Human formatting of a stat value, or of a change in it (``delta``).

    A change in a percentage is given in points ("+1.7 pts"): "+1.7%" would
    read as a relative change.
    """
    if value is None:
        return '-'
    signed = stat.signed or delta
    unit = (' pts' if stat.unit == '%' else '') if delta else stat.unit
    # Avoid "-0.0" / "+0.0" style noise from rounding
    rounded = round(value, stat.decimals)
    if rounded == 0:
        rounded = 0.0
    body = f"{rounded:+.{stat.decimals}f}" if signed else f"{rounded:.{stat.decimals}f}"
    return f"{body}{unit}"


# ---------------------------------------------------------------------------
# Ranges and granularity
# ---------------------------------------------------------------------------

GRANULARITIES: Dict[str, str] = {'game': 'Per game', 'day': 'Daily', 'week': 'Weekly'}
DEFAULT_GRANULARITY = 'game'

# Range key -> (button label, days or None for everything)
RANGES: Dict[str, Tuple[str, Optional[int]]] = {
    '14d': ('2 weeks', 14),
    '30d': ('30 days', 30),
    '90d': ('90 days', 90),
    'all': ('All time', None),
}
DEFAULT_RANGE = '30d'

# Games in the moving average drawn over the per-game view.
ROLLING_WINDOW = 10
# Games on each side of the "recent vs before" comparison.
COMPARE_WINDOW = 20
# Below this many games per side the comparison is noise, so it's omitted.
MIN_COMPARE_GAMES = 5


def parse_started_at(value: Any, tz: timezone = timezone.utc) -> Optional[datetime]:
    """Parse a stored ISO timestamp into an aware datetime in ``tz``."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz)


class TrendRows(list):
    """A list snapshot with the UTC index and generations of its cached rows."""

    def __init__(self, rows, generations, dated):
        super().__init__(rows)
        self._source = rows
        self._dated = dated
        self.generations = generations

    def is_snapshot(self) -> bool:
        # List comparison is fast when both lists share the same row objects.
        return self == self._source

    @staticmethod
    def date_index(rows):
        # SQLite orders the stored strings. Offsets and older timestamp
        # formats can place a match differently on the UTC timeline.
        return sorted(((r['_started_at_utc'], r) for r in rows
                       if r['_started_at_utc'] is not None), key=itemgetter(0))


def filter_rows(rows: Sequence[Dict[str, Any]], modes: Sequence[str],
                range_key: str, now: datetime, tz: Any = timezone.utc) -> List[Dict[str, Any]]:
    """Rows in the selected modes and time range, oldest first.

    Each returned row gains a ``_dt`` key: its start time localised to ``tz``
    (day and week buckets follow the player's calendar, not UTC's).
    """
    days = RANGES.get(range_key, RANGES[DEFAULT_RANGE])[1]
    cutoff = now.astimezone(tz) - timedelta(days=days) if days else None
    wanted = set(modes)
    # With pytz and fixed offsets, ordering in local time matches UTC order.
    # Other tzinfo implementations can compare wall times within a DST fold.
    utc_order = isinstance(tz, (BaseTzInfo, timezone))
    start = 0
    indexed = utc_order and isinstance(rows, TrendRows) and rows.is_snapshot()
    if indexed:
        dated = rows._dated
        if cutoff is not None:
            start = bisect_left(dated, (cutoff.astimezone(timezone.utc),))
    else:
        dated = []
        for row in rows:
            if row.get('mode') not in wanted:
                continue
            dt = (row['_started_at_utc'] if '_started_at_utc' in row
                  else parse_started_at(row.get('started_at')))
            if dt is not None:
                dated.append((dt, row))
    kept = []
    for i in range(start, len(dated)):
        dt, row = dated[i]
        if indexed and row.get('mode') not in wanted:
            continue
        dt = dt.astimezone(tz)
        if indexed or cutoff is None or dt >= cutoff:
            result = row.copy() if indexed else dict(row)
            result.pop('_started_at_utc', None)
            result['_dt'] = dt
            kept.append(result)
    if not indexed:
        kept.sort(key=itemgetter('_dt'))
    return kept


def _bucket_start(dt: datetime, granularity: str) -> datetime:
    """The local calendar day (or Monday) ``dt`` falls in, as a naive midnight.

    Keyed on the local date, never on ``dt`` with its time zeroed: that keeps
    ``dt``'s own UTC offset, so a week spanning a daylight saving change
    would split into two buckets an hour apart. Naive midnights also plot on
    their own date, where an aware one is drawn at its UTC instant.
    """
    day = datetime.combine(dt.date(), datetime.min.time())
    if granularity == 'week':
        return day - timedelta(days=day.weekday())  # Monday
    return day


class Point(NamedTuple):
    x: Any                  # game index (int) or bucket start (datetime)
    value: float            # the plotted value
    games: int              # matches behind this point
    raw: Optional[float]    # per-game view: that single game's own value


class Series(NamedTuple):
    mode: str
    label: str
    points: List[Point]
    games: int                      # matches in range for this mode
    games_with_data: int            # ...of which had the inputs for the stat
    overall: Optional[float]        # stat over the whole range
    recent: Optional[float]         # stat over the latest window
    previous: Optional[float]       # stat over the window before that
    window: int                     # games per comparison window (0 = none)

    @property
    def delta(self) -> Optional[float]:
        if self.recent is None or self.previous is None:
            return None
        return self.recent - self.previous


def build_series(rows: Sequence[Dict[str, Any]], stat_key: str, modes: Sequence[str],
                 granularity: str) -> List[Series]:
    """One :class:`Series` per selected mode from already-filtered rows.

    ``rows`` must come from :func:`filter_rows` (oldest first, with ``_dt``).
    Modes with no matches in range are omitted; a mode whose matches lack the
    stat's inputs is returned with no points so the caller can say why.

    In the per-game view the x position is the match's index among *all*
    selected-mode matches in range, so the modes interleave in true play order
    while staying evenly spaced (no dead air between sessions).
    """
    stat = STATS[stat_key]
    game_index = {id(row): i + 1 for i, row in enumerate(rows)}

    result = []
    for mode in modes:
        mode_rows = [r for r in rows if r.get('mode') == mode]
        if not mode_rows:
            continue
        # Contributing games feed every pool below even when their own
        # single-game value is undefined (a deathless game's K/D), so their
        # kills are never dropped from buckets, windows or the overall value.
        # The per-game ``raw`` for such a game stays None.
        usable_values = [(r, stat.compute(totals))
                         for r in mode_rows
                         for totals in (accumulate([r]),)
                         if totals_contribute(stat_key, totals)]
        usable = [r for r, _ in usable_values]

        points: List[Point] = []
        if granularity == 'game':
            for i, (row, raw) in enumerate(usable_values):
                window = usable[max(0, i - ROLLING_WINDOW + 1):i + 1]
                smooth = stat.compute(accumulate(window))
                if smooth is not None:
                    points.append(Point(game_index[id(row)], smooth, len(window), raw))
        else:
            buckets: Dict[datetime, List[Dict[str, Any]]] = {}
            for row in usable:
                buckets.setdefault(_bucket_start(row['_dt'], granularity), []).append(row)
            for start in sorted(buckets):
                value = stat.compute(accumulate(buckets[start]))
                if value is not None:
                    points.append(Point(start, value, len(buckets[start]), None))

        window = min(COMPARE_WINDOW, len(usable) // 2)
        recent = previous = None
        if window >= MIN_COMPARE_GAMES:
            recent = stat.compute(accumulate(usable[-window:]))
            previous = stat.compute(accumulate(usable[-2 * window:-window]))
            if recent is None or previous is None:
                # A window can still pool to no finite ratio (every game in
                # it deathless); that is no comparison, not a flat one.
                recent = previous = None
                window = 0
        else:
            window = 0

        result.append(Series(
            mode=mode,
            label=mode_label(mode),
            points=points,
            games=len(mode_rows),
            games_with_data=len(usable),
            overall=stat.compute(accumulate(usable)) if usable else None,
            recent=recent,
            previous=previous,
            window=window,
        ))
    return result


def trend_arrow(stat: Stat, delta: Optional[float]) -> str:
    """Arrow for a change, or '' when it rounds to nothing at display precision."""
    if delta is None or round(delta, stat.decimals) == 0:
        return ''
    return '▲' if delta > 0 else '▼'


def is_improvement(stat: Stat, delta: Optional[float]) -> Optional[bool]:
    """Whether a change is good news; None when there is no visible change."""
    if not trend_arrow(stat, delta):
        return None
    return (delta > 0) == stat.higher_is_better


def summarize(series: Series, stat_key: str) -> str:
    """One markdown line describing a series: level, direction and sample size."""
    stat = STATS[stat_key]
    games = f"{series.games} game{'s' if series.games != 1 else ''}"
    if series.overall is None:
        return f"**{series.label}** - no {stat.label} data in {games}"

    line = f"**{series.label}** - **{format_value(stat, series.overall)}** over {games}"
    if series.games_with_data < series.games:
        line += f" ({series.games_with_data} with data)"
    if series.delta is not None:
        arrow = trend_arrow(stat, series.delta)
        if arrow:
            line += (f"\n-# {arrow} {format_value(stat, series.delta, delta=True)} "
                     f"- last {series.window} games {format_value(stat, series.recent)} "
                     f"vs {format_value(stat, series.previous)} in the {series.window} before")
        else:
            line += (f"\n-# Flat - last {series.window} games match the "
                     f"{series.window} before ({format_value(stat, series.recent)})")
    return line
