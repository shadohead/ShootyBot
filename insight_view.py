"""The insights page: what goes with winning, and why.

Where the trends page shows one stat over time, this card answers questions
about how stats relate - to each other, to the result, and to the conditions
of the game. One select switches between five views:

* ``factors`` - stats ranked by how sharply they separate wins from losses
* ``levels``  - win rate in the low, middle and high games for one stat
* ``link``    - one stat against another, within a mode or across modes
* ``warmup``  - games played after deathmatch practice against cold ones
* ``split``   - one stat by map, agent, game of the session or weekday

It follows the trends card's rules: a Components V2 layout whose whole state
lives in the components' custom ids (``DynamicItem``), so it survives restarts
and never times out, and a control used by someone other than the command's
author answers with a private copy.
"""

import io
import logging
import re
from datetime import datetime, timezone
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

import discord

import chart_runtime
import insight_chart
import insights
import trends
from menu import Place
from trend_view import (_ACCENT, _MODE_ORDER, _timezone, chart_cache_key, load_player_data,
                        missing_history_text, show)
from utils import log_error
from valorant_client import valorant_client

logger = logging.getLogger(__name__)

CHART_FILENAME = "insight.png"

# View key -> (label, one-line description)
VIEWS: Dict[str, Tuple[str, str]] = {
    'factors': ('What separates wins from losses',
                'Stats ranked by how different they are in your wins and your losses'),
    'levels': ('Win rate by stat level',
               'Your win rate in your low, middle and high games for one stat'),
    'link': ('Stat vs stat',
             'Whether one stat moves with another, in one mode or across modes'),
    'warmup': ('Warm-up effect',
               'Covered games with and without recorded deathmatch or team deathmatch practice'),
    'split': ('Breakdown',
              'One stat split by map, agent, game of the session or weekday'),
}
DEFAULT_VIEW = 'factors'
DEFAULT_RANGE = '90d'           # relationships need more games than a trend line
DEFAULT_MODE = 'competitive'
DEFAULT_X_MODE = 'teamdeathmatch'
DEFAULT_DIMENSION = 'map'

# Modes a warm-up can precede: everything that isn't itself the practice.
_MATCH_MODES: Tuple[str, ...] = tuple(m for m in _MODE_ORDER
                                      if m not in insights.WARMUP_MODES)
# A group needs this many games to be named best or worst in a breakdown.
_MIN_SPLIT_GAMES = 3
# A middle level is a peak or a dip only when it stands this many points clear
# of both ends; 52% against 51.5% is the same win rate, not a turning point.
_PEAK_MARGIN = 5
# How a group of each dimension reads in a chart title.
_SPLIT_PHRASES = {'map': 'on {}', 'agent': 'as {}', 'session': 'in your {} game',
                  'weekday': 'on {}'}
_CAVEAT = ("These are patterns in your own games, not proof of cause, "
           "and small samples swing a lot")


class InsightState(NamedTuple):
    """Everything that determines what an insights message shows.

    ``stat``/``mode`` are the subject of every view; ``x_stat``/``x_mode`` are
    the second variable of the ``link`` view (its horizontal axis).
    """
    target_id: int
    view: str = DEFAULT_VIEW
    range: str = DEFAULT_RANGE
    mode: str = DEFAULT_MODE
    stat: str = trends.DEFAULT_STAT
    x_mode: str = DEFAULT_X_MODE
    x_stat: str = trends.DEFAULT_STAT
    dimension: str = DEFAULT_DIMENSION

    def encode(self) -> str:
        return (f"{self.target_id}:{self.view}:{self.range}:"
                f"{_MODE_ORDER.index(self.mode)}:{self.stat}:"
                f"{_MODE_ORDER.index(self.x_mode)}:{self.x_stat}:{self.dimension}")

    @classmethod
    def decode(cls, match: 're.Match') -> 'InsightState':
        """Rebuild state from a custom id, falling back to defaults for any
        field this version no longer knows (ids outlive the code that wrote them)."""
        def mode(group: str, default: str) -> str:
            index = int(match[group])
            return _MODE_ORDER[index] if index < len(_MODE_ORDER) else default

        def known(group: str, valid, default: str) -> str:
            return match[group] if match[group] in valid else default

        return cls(
            target_id=int(match['target']),
            view=known('view', VIEWS, DEFAULT_VIEW),
            range=known('range', trends.RANGES, DEFAULT_RANGE),
            mode=mode('mode', DEFAULT_MODE),
            stat=known('stat', trends.STATS, trends.DEFAULT_STAT),
            x_mode=mode('xmode', DEFAULT_X_MODE),
            x_stat=known('xstat', trends.STATS, trends.DEFAULT_STAT),
            dimension=known('dim', insights.DIMENSIONS, DEFAULT_DIMENSION),
        ).normalized()

    def normalized(self) -> 'InsightState':
        """Swap choices the current view can't use for ones it can, so the
        controls always show what is actually on screen."""
        state = self
        if state.view == 'levels' and state.stat == 'win':
            state = state._replace(stat=trends.DEFAULT_STAT)
        if state.view == 'warmup' and state.mode not in _MATCH_MODES:
            state = state._replace(mode=DEFAULT_MODE)
        return state


_STATE_RE = (r'(?P<target>\d+):(?P<view>\w+):(?P<range>\w+):(?P<mode>\d+):(?P<stat>\w+):'
             r'(?P<xmode>\d+):(?P<xstat>\w+):(?P<dim>\w+)')


# ---------------------------------------------------------------------------
# The five views
# ---------------------------------------------------------------------------

class _Finding(NamedTuple):
    """One view's result: what to say, what to draw and what is still missing."""
    body: str
    render: Optional[Callable[[], Optional[io.BytesIO]]] = None
    alt: str = ''
    pending: Tuple[dict, ...] = ()      # games whose round analysis is missing


class _Scope(NamedTuple):
    state: InsightState
    name: str
    rows: List[dict]            # every mode, filtered to the range, oldest first
    range_label: str

    def of_mode(self, mode: str) -> List[dict]:
        return [r for r in self.rows if r.get('mode') == mode]


def _plural(count: int, noun: str, plural: Optional[str] = None) -> str:
    return f"{count} {noun if count == 1 else plural or noun + 's'}"


def _pending(rows: List[dict], *stat_keys: str) -> Tuple[dict, ...]:
    """Games still lacking the round analysis that ``stat_keys`` depend on."""
    if not any(key in trends.RICH_STATS for key in stat_keys):
        return ()
    if any(key in trends.SIDE_STATS for key in stat_keys):
        return tuple(r for r in rows if trends.needs_analysis(r))
    return tuple(r for r in rows if not r.get('has_rich') and r.get('rounds_played'))


def _factors(scope: _Scope) -> _Finding:
    mode = scope.state.mode
    rows = scope.of_mode(mode)
    label = trends.mode_label(mode)
    wins = sum(1 for r in rows if r.get('won') == 1)
    losses = sum(1 for r in rows if r.get('won') == 0)
    pending = _pending(rows, *insights.FACTOR_STATS)
    factors = insights.win_factors(rows)
    if not factors:
        need = insights.MIN_GROUP_GAMES
        if wins >= need and losses >= need:
            return _Finding(
                f"{label} has {_plural(wins, 'win')} and "
                f"{_plural(losses, 'loss', 'losses')} here, but no stat was "
                f"measured in at least {need} of each, or every stat is the "
                f"same in wins and losses.\n"
                f"-# Try a longer range or another mode.", pending=pending)
        return _Finding(
            f"Not enough {label} results in this range to compare: "
            f"{_plural(wins, 'win')} and {_plural(losses, 'loss', 'losses')}, "
            f"and it takes {need} of each.\n-# Try a longer range or another mode.",
            pending=pending)

    lines = []
    for factor in factors[:3]:
        stat = trends.STATS[factor.stat]
        size = 'mixed signal' if factor.mixed else insights.effect_label(factor.effect)
        lines.append(f"**{stat.label}**: {trends.format_value(stat, factor.in_wins)} in wins, "
                     f"{trends.format_value(stat, factor.in_losses)} in losses "
                     f"({size})")
    if any(factor.mixed for factor in factors):
        lines.append("-# Mixed signal: per game the stat tends one way, but pooled "
                     "over every count it goes the other way, so no direction is "
                     "claimed for it.")
    flat = [trends.STATS[f.stat].label for f in factors if abs(f.effect) < 0.2]
    if flat and len(flat) < len(factors):
        lines.append(f"-# About the same win or lose: {', '.join(flat)}.")
    elif flat and not any(factor.mixed for factor in factors):
        lines = ["Nothing separates your wins from your losses clearly yet."]

    # A mixed factor must never headline a direction its own pooled columns
    # contradict, so the title comes from the first clean factor only.
    clear = [factor for factor in factors
             if not factor.mixed and abs(factor.effect) >= 0.2]
    if not clear:
        title = "No stat cleanly separates your wins from your losses"
    elif clear[0].separated:
        title = (f"{trends.STATS[clear[0].stat].label} completely separates "
                 f"your wins from your losses")
    else:
        title = (f"{trends.STATS[clear[0].stat].label} separates your wins from "
                 f"your losses the most")
    subtitle = (f"{scope.name}  ·  {label}  ·  {scope.range_label}  ·  "
                f"{_plural(wins, 'win')}, {_plural(losses, 'loss', 'losses')}")
    return _Finding(
        '\n'.join(lines),
        lambda: insight_chart.render_factors(factors, title, subtitle),
        f"Stats ranked by how much they differ between {scope.name}'s wins and losses "
        f"in {label}",
        pending)


def _levels(scope: _Scope) -> _Finding:
    state = scope.state
    stat = trends.STATS[state.stat]
    rows = scope.of_mode(state.mode)
    label = trends.mode_label(state.mode)
    pending = _pending(rows, state.stat)
    levels = insights.win_rate_by_level(rows, state.stat)
    if not levels:
        have = sum(1 for r in rows if r.get('won') is not None
                   and insights.game_value(stat, r) is not None)
        if have >= insights.MIN_LEVEL_GAMES:
            return _Finding(
                f"Your {stat.label} is the same in too many of these {label} games "
                f"to sort them into low, middle and high.", pending=pending)
        return _Finding(
            f"Not enough {label} games with {stat.label} in this range: "
            f"{have} of the {insights.MIN_LEVEL_GAMES} needed.\n"
            f"-# Try a longer range or another mode.", pending=pending)

    low, middle, high = levels[0], levels[1], levels[-1]
    rates = ' → '.join(f"{level.win_rate:.0f}%" for level in levels)
    sizes = ', '.join(f"{level.label} {_plural(level.games, 'game')}"
                      for level in levels)
    # Tie-safe levels are thirds only when their sizes nearly match; uneven
    # levels are described by their actual sizes, never as thirds.
    thirds = max(level.games for level in levels) \
        - min(level.games for level in levels) <= 1
    if min(level.games for level in levels) < insights.MIN_PER_LEVEL_GAMES:
        takeaway = (f"Some levels hold too few games to call this yet "
                    f"(each level needs {insights.MIN_PER_LEVEL_GAMES}).")
        title = f"Not enough games in every {stat.label} level to call yet"
    elif max(level.win_rate for level in levels) \
            - min(level.win_rate for level in levels) < 10:
        takeaway = f"Your win rate barely moves with {stat.label}."
        title = f"Your win rate barely changes with your {stat.label}"
    elif middle.win_rate - max(low.win_rate, high.win_rate) >= _PEAK_MARGIN:
        takeaway = f"Your win rate peaks in your middle {stat.label} games."
        title = f"Your win rate peaks in your middle {stat.label} games"
    elif min(low.win_rate, high.win_rate) - middle.win_rate >= _PEAK_MARGIN:
        takeaway = f"Your win rate dips in your middle {stat.label} games."
        title = f"Your win rate dips in your middle {stat.label} games"
    elif high.win_rate >= low.win_rate:
        gap = high.win_rate - low.win_rate
        takeaway = (f"You win more often in your "
                    f"high {stat.label} games ({gap:.0f} pts).")
        title = f"You win more often when your {stat.label} is high"
    else:
        gap = low.win_rate - high.win_rate
        takeaway = (f"You win less often in your "
                    f"high {stat.label} games ({gap:.0f} pts).")
        title = f"You win less often when your {stat.label} is high"
    note = ("Low, middle and high are thirds of your own games" if thirds
            else "Equal values share a level, so these levels are uneven")
    body = (f"Win rate from your low to your high {stat.label} games: **{rates}**\n"
            f"{takeaway}\n"
            f"-# {note}: {sizes}.")
    games = sum(level.games for level in levels)
    subtitle = (f"{scope.name}  ·  {label}  ·  {scope.range_label}  ·  "
                f"{_plural(games, 'game')} "
                f"{'split into thirds' if thirds else 'in 3 levels'}")
    return _Finding(
        body,
        lambda: insight_chart.render_levels(
            levels, state.stat, title, subtitle,
            min_games=insights.MIN_PER_LEVEL_GAMES),
        f"{scope.name}'s {label} win rate in low, middle and high {stat.label} games",
        pending)


def _link(scope: _Scope) -> _Finding:
    state = scope.state
    sx, sy = trends.STATS[state.x_stat], trends.STATS[state.stat]
    same_mode = state.x_mode == state.mode
    if same_mode and state.x_stat == state.stat:
        return _Finding("Both sides are the same stat in the same mode.\n"
                        "-# Change one of the four selects to compare two different things.")
    x_label = f"{trends.mode_label(state.x_mode)} {sx.label}"
    y_label = f"{trends.mode_label(state.mode)} {sy.label}"
    pending = (_pending(scope.of_mode(state.x_mode), state.x_stat)
               + _pending(scope.of_mode(state.mode), state.stat))
    rel = insights.relationship(scope.rows, state.x_stat, state.x_mode,
                                state.stat, state.mode)
    count = _plural(len(rel.points), rel.unit)
    if rel.unit == 'day':
        what = ("each point is a day you played both modes" if not same_mode
                else "each point is one day's games")
    else:
        what = "each point is a game"

    title = f"{x_label} against {y_label}"
    verdict = f"needs {insights.MIN_POINTS} for a verdict"
    if rel.r is None:
        if len(rel.points) < insights.MIN_POINTS:
            body = (f"Only {count} with both **{x_label}** and **{y_label}** in this "
                    f"range, and a link needs {insights.MIN_POINTS}.\n"
                    f"-# Here {what}. Try a longer range.")
        else:
            body = (f"One of the two stats never changed across these {count}, "
                    f"so there is nothing to relate.")
    else:
        strength = insights.correlation_label(rel.r)
        verdict = f"{strength} (r = {rel.r:+.2f})"
        if abs(rel.r) < 0.2:
            meaning = f"{x_label} says little about {y_label}."
            title = f"{x_label} says little about {y_label}"
        else:
            title = (f"When {x_label} is higher, {y_label} tends to be "
                     f"{'higher' if rel.r > 0 else 'lower'}")
            meaning = (f"{rel.unit.title()}s with higher {x_label} tend to have "
                       f"{'higher' if rel.r > 0 else 'lower'} {y_label}.")
        body = (f"**{strength[0].upper()}{strength[1:]}** (r = {rel.r:+.2f}) across {count}\n"
                f"{meaning}\n-# Here {what}. r runs from -1 to +1, and 0 means no link.")

    if not rel.points:
        return _Finding(body, pending=pending)
    subtitle = (f"{scope.name}  ·  {scope.range_label}  ·  "
                f"each dot is one {rel.unit} ({len(rel.points)})  ·  {verdict}")
    return _Finding(
        body,
        lambda: insight_chart.render_relationship(
            rel, state.x_stat, state.stat, x_label, y_label, title, subtitle),
        f"Scatter of {scope.name}'s {x_label} against {y_label}",
        pending)


def _warmup(scope: _Scope) -> _Finding:
    mode = scope.state.mode
    label = trends.mode_label(mode)
    hours = int(insights.WARMUP_WINDOW.total_seconds() // 3600)
    definition = (f"-# Warm-up uses start-to-start timing: a deathmatch or team deathmatch "
                  f"started within {hours} hours before the game. "
                  "No recorded warm-up means neither is recorded in that window.")
    warmup = insights.warmup_effect(scope.rows, mode)
    need = insights.MIN_WARMUP_GAMES
    coverage = ([f"-# {_plural(warmup.unknown_games, 'game')} excluded: practice history "
                 "does not cover the game and its full 2-hour lookback (before tracking began "
                 "or in a sync gap)."] if warmup.unknown_games else [])
    lines = [f"{warmup.warm_games} after a warm-up and {warmup.cold_games} with no recorded warm-up."]
    solid = []
    for metric in warmup.metrics:
        stat = trends.STATS[metric.stat]
        counts = f"{metric.warm_games} warm / {metric.cold_games} no warm-up eligible games"
        if (metric.warm_games < need or metric.cold_games < need
                or metric.warm is None or metric.cold is None):
            lines.append(f"**{stat.label}**: {counts}; need {need} measured games in each group.")
            continue
        solid.append(metric)
        # Counts only where this stat's eligible games differ from the headline.
        same = (metric.warm_games, metric.cold_games) == (warmup.warm_games, warmup.cold_games)
        lines.append(f"**{stat.label}**: {trends.format_value(stat, metric.warm)} warm, "
                     f"{trends.format_value(stat, metric.cold)} no warm-up "
                     f"({trends.format_value(stat, metric.warm - metric.cold, delta=True)})"
                     + ('' if same else f"; {counts}"))
    lines += coverage + [definition,
              "-# Bars are scaled per stat; compare lengths only within the same stat."]
    title = "Observed stats with and without a recorded warm-up"
    win = next((m for m in solid if m.stat == 'win'), None)
    if win:
        title = (f"Observed win rate: {win.warm:.0f}% after warm-up, "
                 f"{win.cold:.0f}% without")
    if not solid:
        lines.insert(0, f"Not enough measured {label} games to compare in this range.")
    subtitle = f"{scope.name}  ·  {label}  ·  {scope.range_label}"
    if warmup.unknown_games:
        subtitle += f"  ·  {warmup.unknown_games} excluded for unknown practice history"
    return _Finding(
        '\n'.join(lines),
        (lambda: insight_chart.render_warmup(warmup, title, subtitle)) if solid else None,
        f"{scope.name}'s {label} stats with and without a recorded warm-up")


def _split(scope: _Scope) -> _Finding:
    state = scope.state
    stat = trends.STATS[state.stat]
    rows = scope.of_mode(state.mode)
    label = trends.mode_label(state.mode)
    dimension = insights.DIMENSIONS[state.dimension]
    pending = _pending(rows, state.stat)
    groups = [g for g in insights.breakdown(rows, state.dimension, state.stat)
              if g.value is not None]
    if not groups:
        return _Finding(
            f"No {label} games with {stat.label} in this range.\n"
            f"-# Try a longer range or another mode.", pending=pending)

    overall = insights.pooled(stat, rows)
    # The sample behind every number here is the measured (eligible) games,
    # so that is the count the card states and thresholds on.
    eligible = sum(1 for r in rows if trends.row_contributes(state.stat, r))
    if eligible < len(rows):
        lines = [f"Overall: **{trends.format_value(stat, overall)}** across "
                 f"{_plural(eligible, 'game')} with {stat.label} "
                 f"({_plural(len(rows), 'game')} in range)"]
    else:
        lines = [f"Overall: **{trends.format_value(stat, overall)}** across "
                 f"{_plural(len(rows), 'game')}"]
    title = f"{stat.label} by {dimension.lower()}"
    solid = [g for g in groups if g.games >= _MIN_SPLIT_GAMES]
    if len(solid) >= 2:
        sign = 1 if stat.higher_is_better else -1
        best = max(solid, key=lambda g: sign * g.value)
        worst = min(solid, key=lambda g: sign * g.value)
        lines.append(f"Best: **{best.label}** {trends.format_value(stat, best.value)} "
                     f"({_plural(best.games, 'game')})  ·  "
                     f"Worst: **{worst.label}** {trends.format_value(stat, worst.value)} "
                     f"({_plural(worst.games, 'game')})")
        if best.value != worst.value:
            where = _SPLIT_PHRASES[state.dimension]
            title = (f"{stat.label} is best {where.format(best.label)}, "
                     f"worst {where.format(worst.label)}")
    if len(solid) < len(groups):
        lines.append(f"-# Best and worst skip groups with under "
                     f"{_MIN_SPLIT_GAMES} measured games.")
    if state.dimension == 'session':
        hours = int(insights.SESSION_GAP.total_seconds() // 3600)
        lines.append(f"-# A gap of {hours} hours or more between game starts "
                     f"starts a new session. Sessions count games in every "
                     f"mode; this split shows {label} games only.")

    count = (_plural(eligible, 'game') + ' with data' if eligible < len(rows)
             else _plural(len(rows), 'game'))
    subtitle = (f"{scope.name}  ·  {label}  ·  {scope.range_label}  ·  {count}")
    return _Finding(
        '\n'.join(lines),
        lambda: insight_chart.render_breakdown(groups, state.stat, overall, title,
                                               subtitle, min_games=_MIN_SPLIT_GAMES),
        f"{scope.name}'s {label} {stat.label} by {dimension.lower()}",
        pending)


_VIEW_BUILDERS: Dict[str, Callable[[_Scope], _Finding]] = {
    'factors': _factors, 'levels': _levels, 'link': _link,
    'warmup': _warmup, 'split': _split,
}


# ---------------------------------------------------------------------------
# Building the message
# ---------------------------------------------------------------------------

async def build_insight_message(state: InsightState, guild: Optional[discord.Guild],
                                client: discord.Client, sync: bool = True,
                                force_sync: bool = False
                                ) -> Tuple[discord.ui.LayoutView, List[discord.File]]:
    """Build the layout and its chart attachment for ``state``.

    Always returns a usable view: when a view has too little data to say
    anything the card explains what it needs and keeps its controls.
    """
    state = state.normalized()
    data = await load_player_data(state.target_id, guild, client, sync, force_sync)
    view_label, view_description = VIEWS[state.view]
    range_label = trends.RANGES[state.range][0]

    header = f"## 🔎 {view_label} - {data.name}\n-# {view_description}"
    if len(data.puuids) > 1:
        header += f"  ·  {len(data.puuids)} accounts combined"

    chart = None
    finding = None
    body = missing_history_text(data)
    if body is None:
        now, tz = datetime.now(timezone.utc), _timezone()
        rows = trends.filter_rows(data.rows, _MODE_ORDER, state.range, now, tz)
        if state.view == 'warmup':
            # Keep the practice lookback while target games stay in the range.
            practice = trends.filter_rows(data.rows, insights.WARMUP_MODES, state.range,
                                           now - insights.WARMUP_WINDOW, tz)
            rows = [r for r in rows if r.get('mode') not in insights.WARMUP_MODES] + practice
        if state.view == 'split' and state.dimension == 'session':
            # Session positions come from the full history in every mode, so
            # a session that began before the range keeps its positions.
            full = trends.filter_rows(data.rows, _MODE_ORDER, 'all', now, tz)
            insights.annotate_session_positions(full)
            by_key = {(r.get('match_id'), r.get('puuid'), r['_dt']):
                      r['_session_pos'] for r in full}
            for r in rows:
                position = by_key.get((r.get('match_id'), r.get('puuid'), r['_dt']))
                if position is not None:
                    r['_session_pos'] = position
        finding = _VIEW_BUILDERS[state.view](_Scope(state, data.name, rows, range_label))
        body = finding.body
        if finding.render is not None:
            try:
                key = chart_cache_key('insight', state, data, now, tz, rows)
                chart = await chart_runtime.render_cached(key, finding.render)
            except Exception as e:
                log_error("rendering insight chart", e)

    footer_bits = []
    if finding is not None:
        if finding.pending:
            valorant_client.schedule_rich_backfill(list(finding.pending))
            footer_bits.append(
                f"⏳ Attack/defense, KAST and other round stats need full match analysis: "
                f"{len(finding.pending)} of these games aren't analysed yet. The newest "
                f"are being done now - press 🔄 in a minute")
        if data.sync_failed:
            footer_bits.append("⚠️ Couldn't refresh from the Valorant API - showing saved games")
        if chart is not None:
            footer_bits.append(_CAVEAT)
    footer = '\n'.join(f"-# {bit}" for bit in footer_bits)

    view = discord.ui.LayoutView(timeout=None)
    card = discord.ui.Container(accent_colour=_ACCENT)
    card.add_item(discord.ui.TextDisplay(header))
    files: List[discord.File] = []
    if chart is not None:
        files.append(discord.File(chart, filename=CHART_FILENAME))
        card.add_item(discord.ui.MediaGallery(
            discord.MediaGalleryItem(f"attachment://{CHART_FILENAME}",
                                     description=finding.alt[:256])))
    card.add_item(discord.ui.TextDisplay(body))
    card.add_item(discord.ui.Separator())
    for row in _control_rows(state):
        card.add_item(row)
    if footer:
        card.add_item(discord.ui.TextDisplay(footer))
    view.add_item(card)
    view.place = Place('insights', state.target_id, state.encode() if files else None)
    return view, files


def _row(item: discord.ui.Item) -> discord.ui.ActionRow:
    row = discord.ui.ActionRow()
    row.add_item(item)
    return row


def _control_rows(state: InsightState) -> List[discord.ui.ActionRow]:
    rows = [_row(InsightSelect(state, 'v'))]
    if state.view == 'link':
        # Horizontal axis first, then vertical, each as "stat in mode".
        rows += [_row(InsightSelect(state, kind)) for kind in ('xs', 'xm', 's', 'm')]
    else:
        rows.append(_row(InsightSelect(state, 'm')))
        if state.view in ('levels', 'split'):
            rows.append(_row(InsightSelect(state, 's')))
        if state.view == 'split':
            rows.append(_row(InsightSelect(state, 'd')))
    range_row = discord.ui.ActionRow()
    for key in trends.RANGES:
        range_row.add_item(InsightButton(state, 'r', key))
    range_row.add_item(InsightButton(state, 'f', 'now'))
    rows.append(range_row)
    rows.append(_row(InsightPlayerSelect(state)))
    return rows


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

async def apply_state(interaction: discord.Interaction, state: InsightState,
                      force_sync: bool = False) -> None:
    """Show ``state`` in response to an insights control."""
    await show(interaction, lambda: build_insight_message(
        state, interaction.guild, interaction.client, sync=True, force_sync=force_sync))


def _stat_options(current: str, prefix: str, keys) -> List[discord.SelectOption]:
    return [discord.SelectOption(label=f"{prefix}: {trends.STATS[key].label}", value=key,
                                 description=trends.STATS[key].description,
                                 default=(key == current))
            for key in keys]


def _mode_options(current: str, prefix: str, modes) -> List[discord.SelectOption]:
    return [discord.SelectOption(label=f"{prefix}: {trends.MODES[mode]}", value=mode,
                                 default=(mode == current))
            for mode in modes]


def _select_options(state: InsightState, kind: str) -> List[discord.SelectOption]:
    """Options for one select. Every label names what it sets, because a
    select with a chosen value shows that label and not its placeholder."""
    link = state.view == 'link'
    if kind == 'v':
        return [discord.SelectOption(label=label, value=key, description=description,
                                     default=(key == state.view))
                for key, (label, description) in VIEWS.items()]
    if kind == 'm':
        modes = _MATCH_MODES if state.view == 'warmup' else _MODE_ORDER
        return _mode_options(state.mode, 'In' if link else 'Mode', modes)
    if kind == 'xm':
        return _mode_options(state.x_mode, 'In', _MODE_ORDER)
    if kind == 's':
        keys = insights.FACTOR_STATS if state.view == 'levels' else tuple(trends.STATS)
        return _stat_options(state.stat, 'Vertical' if link else 'Stat', keys)
    if kind == 'xs':
        return _stat_options(state.x_stat, 'Horizontal', tuple(trends.STATS))
    return [discord.SelectOption(label=f"Split by: {label.lower()}", value=key,
                                 default=(key == state.dimension))
            for key, label in insights.DIMENSIONS.items()]


# Select kind -> (state field, placeholder)
_SELECTS: Dict[str, Tuple[str, str]] = {
    'v': ('view', 'View'),
    'm': ('mode', 'Game mode'),
    's': ('stat', 'Stat'),
    'xm': ('x_mode', 'Game mode of the horizontal stat'),
    'xs': ('x_stat', 'Horizontal stat'),
    'd': ('dimension', 'Split by'),
}


class InsightSelect(discord.ui.DynamicItem[discord.ui.Select],
                    template=r'shooty:ins:(?P<kind>v|m|s|xm|xs|d):' + _STATE_RE):
    def __init__(self, state: InsightState, kind: str) -> None:
        self.state = state
        self.kind = kind
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:ins:{kind}:{state.encode()}",
            placeholder=_SELECTS[kind][1],
            options=_select_options(state, kind),
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(InsightState.decode(match), match['kind'])

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        # Offered values depend on the view, so accept only what this select
        # would offer now; anything else leaves the state as it was.
        offered = {option.value for option in _select_options(self.state, self.kind)}
        state = self.state
        if values and values[0] in offered:
            state = state._replace(**{_SELECTS[self.kind][0]: values[0]})
        await apply_state(interaction, state.normalized())


class InsightPlayerSelect(discord.ui.DynamicItem[discord.ui.UserSelect],
                          template=r'shooty:ins:u:' + _STATE_RE):
    def __init__(self, state: InsightState) -> None:
        self.state = state
        super().__init__(discord.ui.UserSelect(
            custom_id=f"shooty:ins:u:{state.encode()}",
            placeholder="Player",
            default_values=[discord.Object(id=state.target_id)],
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(InsightState.decode(match))

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        try:
            target = int(values[0]) if values else self.state.target_id
        except (TypeError, ValueError):
            target = self.state.target_id
        await apply_state(interaction, self.state._replace(target_id=target))


# Button kinds: r = range, f = refresh from the API.
class InsightButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r'shooty:ins:(?P<kind>[rf])-(?P<value>\w+):' + _STATE_RE):
    def __init__(self, state: InsightState, kind: str, value: str) -> None:
        self.state = state
        self.kind = kind
        self.value = value
        if kind == 'f':
            button = discord.ui.Button(label="Refresh", emoji="🔄",
                                       style=discord.ButtonStyle.secondary)
        else:
            selected = value == state.range
            button = discord.ui.Button(
                label=trends.RANGES.get(value, (value, None))[0],
                style=(discord.ButtonStyle.primary if selected
                       else discord.ButtonStyle.secondary),
                # The active choice is shown, not clickable.
                disabled=selected)
        button.custom_id = f"shooty:ins:{kind}-{value}:{state.encode()}"
        super().__init__(button)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(InsightState.decode(match), match['kind'], match['value'])

    async def callback(self, interaction: discord.Interaction) -> None:
        state = self.state
        if self.kind == 'r' and self.value in trends.RANGES:
            state = state._replace(range=self.value)
        await apply_state(interaction, state, force_sync=(self.kind == 'f'))


DYNAMIC_ITEMS = (InsightSelect, InsightPlayerSelect, InsightButton)
