"""Interactive ``/shootystack`` message: how a stack does together.

Where ``/shootyinsights`` analyses one player, this card analyses a stack:
2 to 5 Discord members who queue together. One select switches between six
views:

* ``together`` - win rate solo, as a duo, as a trio and in bigger stacks
* ``duos``     - which pairs win together, against expectation
* ``compare``  - one stat per member, with the stack against without it
* ``impact``   - whose stat separates stack wins from stack losses
* ``maps``     - the stack's win rate on each map
* ``trend``    - one stat over time per member, in stack games only

It follows the insights card's rules: a Components V2 layout whose state
lives in the components' custom ids (``DynamicItem``), so it survives
restarts and never times out, and a control used by someone other than the
command's author answers with a private copy. Five snowflakes do not fit in
a custom id, so the ids carry the short ``insight_stacks`` id instead and
the member list is read back from the database on every build.
"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

import discord

import chart_runtime
import insights
import stack_chart
import stack_insights
import trends
from database import database_manager
from insight_view import _Finding, _pending, _plural
from trend_view import (_ACCENT, _MODE_ORDER, _timezone, chart_cache_key, load_player_data,
                        show)
from utils import log_error
from valorant_client import valorant_client

logger = logging.getLogger(__name__)

CHART_FILENAME = "stack.png"

# View key -> (label, one-line description)
VIEWS: Dict[str, Tuple[str, str]] = {
    'together': ('Win rate by stack size',
                 'How you do solo, as a duo, and in bigger stacks'),
    'duos': ('Pair synergy',
             'Which pairs win together, against what you would expect'),
    'compare': ('With vs without the stack',
                'One stat per member, in stack games and away from them'),
    'impact': ('Who swings the result',
               'Whose stat differs most between stack wins and stack losses'),
    'maps': ('Maps', 'Your stack win rate on each map'),
    'trend': ('Trend with the stack',
              'One stat over time for each member, in stack games only'),
    'setups': ('First-contact formations', 'Your team formation and round results in shared games'),
    'lurk': ('Possible lurk', 'Isolated attack observations and team round results'),
}
DEFAULT_VIEW = 'together'
DEFAULT_RANGE = '90d'           # shared games are rarer than solo ones
DEFAULT_MODE = 'competitive'
DEFAULT_STAT = 'acs'

# Stacks need teams: free-for-all deathmatch can never be a stack game, so
# it is not offered as a mode here at all.
_TEAM_MODES: Tuple[str, ...] = tuple(m for m in _MODE_ORDER if m != 'deathmatch')
_SIZE_PHRASES = {1: 'on your own', 2: 'as a duo', 3: 'as a trio',
                 4: 'as a 4-stack', 5: 'as a 5-stack'}
_CAVEAT = ("These are patterns in your games together, not proof of cause, "
           "and small samples swing a lot")
_NAME_LIMIT = 10                # characters of a name that fit on a chart


class StackState(NamedTuple):
    """Everything that determines what a stack message shows.

    ``stat`` is shared by the views that use one (compare, impact, trend),
    the same way the insights card shares its subject stat across views.
    """
    stack_id: int
    view: str = DEFAULT_VIEW
    range: str = DEFAULT_RANGE
    mode: str = DEFAULT_MODE
    stat: str = DEFAULT_STAT
    side: str = 'all'
    map_key: str = 'all'
    presence: str = 'shared'

    def encode(self) -> str:
        base = (f"{self.stack_id}:{self.view}:{self.range}:"
                f"{_MODE_ORDER.index(self.mode)}:{self.stat}")
        if self.view in ('setups', 'lurk'):
            base += f":{self.side}:{self.map_key}:{self.presence}"
        return base

    @classmethod
    def decode(cls, match: 're.Match') -> 'StackState':
        """Rebuild state from a custom id, falling back to defaults for any
        field this version no longer knows (ids outlive the code that wrote them)."""
        def known(group: str, valid, default: str) -> str:
            return match[group] if match[group] in valid else default

        index = int(match['mode'])
        return cls(
            stack_id=int(match['stack']),
            view=known('view', VIEWS, DEFAULT_VIEW),
            range=known('range', trends.RANGES, DEFAULT_RANGE),
            mode=_MODE_ORDER[index] if index < len(_MODE_ORDER) else DEFAULT_MODE,
            stat=known('stat', trends.STATS, DEFAULT_STAT),
            side=match.groupdict().get('side') or 'all',
            map_key=match.groupdict().get('map_key') or 'all',
            presence=match.groupdict().get('presence') or 'shared',
        ).normalized()

    def normalized(self) -> 'StackState':
        """Swap choices a view cannot use for ones it can, so the controls
        always show what is actually on screen."""
        state = self
        if state.mode not in _TEAM_MODES:
            state = state._replace(mode=DEFAULT_MODE)
        if state.view == 'impact' and state.stat == 'win':
            state = state._replace(stat=DEFAULT_STAT)
        if state.side not in ('all', 'attack', 'defense'):
            state = state._replace(side='all')
        if state.presence not in ('shared', 'all'):
            state = state._replace(presence='shared')
        return state


_STATE_RE = (r'(?P<stack>\d+):(?P<view>\w+):(?P<range>\w+):(?P<mode>\d+):'
             r'(?P<stat>\w+)(?::(?P<side>\w+):(?P<map_key>\w+):(?P<presence>\w+))?')


def _shorten(name: str, limit: int = _NAME_LIMIT) -> str:
    """A display name trimmed to what fits as a chart row label."""
    return name if len(name) <= limit else name[:limit].rstrip()


def _names_label(names: List[str]) -> str:
    """The stack's names for a chart subtitle, shortened until they fit."""
    limit = _NAME_LIMIT
    label = ', '.join(_shorten(n, limit) for n in names)
    while len(label) > 38 and limit > 4:
        limit -= 2
        label = ', '.join(_shorten(n, limit) for n in names)
    return label


# ---------------------------------------------------------------------------
# The six views
# ---------------------------------------------------------------------------

class _Scope(NamedTuple):
    state: StackState
    member_ids: Tuple[int, ...]     # members with history, in stack order
    names: Dict[int, str]           # full display names, for the body text
    chart_names: Dict[int, str]     # shortened names, for the chart itself
    names_label: str                # joined chart names, for the subtitle
    data: stack_insights.StackData
    range_label: str

    @property
    def mode_label(self) -> str:
        return trends.mode_label(self.state.mode)

    @property
    def subtitle(self) -> str:
        together = len(stack_insights.games_in_mode(self.data, self.state.mode))
        return (f"{self.names_label}  ·  {self.mode_label}  ·  "
                f"{self.range_label}  ·  {_plural(together, 'game')} together")

    def pending(self, *stat_keys: str) -> Tuple[dict, ...]:
        rows = [r for member_id in self.member_ids
                for r in self.data.rows_by_member[member_id]
                if r.get('mode') == self.state.mode]
        return _pending(rows, *stat_keys)


def _overall_win_rate(games: int, wins: int) -> Optional[float]:
    return wins / games * 100 if games else None


def _together(scope: _Scope) -> _Finding:
    mode = scope.state.mode
    label = scope.mode_label
    groups = stack_insights.win_rate_by_size(scope.data, mode)
    if not groups:
        return _Finding(
            f"No decided {label} games for this stack in this range.\n"
            f"-# Play some {label} games together, or try a longer range or another mode.")

    overall = _overall_win_rate(sum(g.games for g in groups),
                                sum(g.wins for g in groups))
    solid = [g for g in groups if g.games >= stack_insights.MIN_GROUP_GAMES]
    if len(solid) >= 2:
        rates = [g.win_rate for g in solid]
        if max(rates) - min(rates) < 10:
            title = "Your win rate barely changes with stack size"
        else:
            best_rate = max(rates)
            best = [g for g in solid if round(g.win_rate) == round(best_rate)]
            if len(best) > 1:
                title = f"{len(best)} stack sizes share your best win rate"
            else:
                title = f"You win most often {_SIZE_PHRASES[best[0].size]}"
    else:
        title = "Too few games at most stack sizes to call yet"

    lines = [f"**{g.label}**: {g.win_rate:.0f}% over {_plural(g.games, 'game')}"
             for g in groups]
    lines.append("-# Solo pools each member's games with no other stack member.")
    if len(solid) < len(groups):
        lines.append(f"-# Best size skips groups with under "
                     f"{stack_insights.MIN_GROUP_GAMES} games.")
    chart_groups = [insights.Group(g.label, g.win_rate, g.games) for g in groups]
    return _Finding(
        '\n'.join(lines),
        lambda: stack_chart.render_sizes(
            chart_groups, overall, title, scope.subtitle,
            min_games=stack_insights.MIN_GROUP_GAMES),
        f"Win rate by stack size for {scope.names_label} in {label}")


def _duos(scope: _Scope) -> _Finding:
    mode = scope.state.mode
    label = scope.mode_label
    names, short = scope.names, scope.chart_names
    pairs = stack_insights.pair_synergy(scope.data, mode)
    played = [p for p in pairs if p.games]
    if not played:
        return _Finding(
            f"No {label} games together in this range for any pair in this stack.\n"
            f"-# Play some {label} games together, or try a longer range or another mode.")

    win = trends.STATS['win']
    solid = [p for p in played if p.games >= stack_insights.MIN_GROUP_GAMES]
    if solid:
        best = solid[0]
        tied = [p for p in solid if round(p.win_rate) == round(best.win_rate)]
        if len(tied) > 1:
            title = f"{len(tied)} pairs are tied at the top together"
        else:
            title = f"{short[best.a]} + {short[best.b]} win the most together"
    else:
        title = "No pair has enough games together to rank yet"

    # Below-threshold pairs are drawn on the chart but never ranked here.
    lines = []
    if not solid:
        lines.append(f"No pair has {stack_insights.MIN_GROUP_GAMES} games "
                     f"together yet.")
    for pair in solid[:3]:
        line = (f"**{names[pair.a]} + {names[pair.b]}**: {pair.win_rate:.0f}% together")
        if pair.baseline is not None:
            delta = pair.delta
            if round(delta, win.decimals) == 0:
                line += " (same as the average pair)"
            else:
                arrow = '▲' if delta > 0 else '▼'
                line += f" ({arrow} {trends.format_value(win, delta, delta=True)} vs the average pair)"
        lines.append(line + f" over {_plural(pair.games, 'game')}")
    if played[0].baseline is not None:
        lines.append(f"-# The average pair wins {played[0].baseline:.0f}% of its {label} "
                     f"games together; each pair is compared with that.")
    if len(solid) < len(played):
        lines.append(f"-# Top pairs skip pairs with under "
                     f"{stack_insights.MIN_GROUP_GAMES} games together.")
    return _Finding(
        '\n'.join(lines),
        lambda: stack_chart.render_duos(
            pairs, short, title, scope.subtitle,
            min_games=stack_insights.MIN_GROUP_GAMES),
        f"Pair win rates against the average pair for {scope.names_label} in {label}")


def _delta_text(stat_key: str, delta: Optional[float]) -> str:
    """A bracketed signed change for body text: "(▲ +5 pts)" or "(same)"."""
    stat = trends.STATS[stat_key]
    if delta is None or round(delta, stat.decimals) == 0:
        return "(same)"
    arrow = '▲' if delta > 0 else '▼'
    return f"({arrow} {trends.format_value(stat, delta, delta=True)})"


def _compare(scope: _Scope) -> _Finding:
    state = scope.state
    stat = trends.STATS[state.stat]
    label = scope.mode_label
    names, short = scope.names, scope.chart_names
    pending = scope.pending(state.stat)
    compares = stack_insights.compare_with_without(scope.data, state.mode, state.stat)
    shown = [c for c in compares
             if c.with_stack is not None and c.without_stack is not None]
    if not shown:
        return _Finding(
            f"Not enough to compare {stat.label} with and without the stack in "
            f"{label}: each member needs stack games and games away from the stack.\n"
            f"-# Try a longer range or another mode.", pending=pending)

    # Insufficient, unavailable, flat and changed are four different
    # answers: a member with one measured game a side has not been shown
    # to be unchanged, however large or small that one gap looks.
    need = stack_insights.MIN_GROUP_GAMES
    eligible = [c for c in shown
                if c.with_games >= need and c.without_games >= need]
    movers = [c for c in eligible if round(c.delta, stat.decimals) != 0]
    if movers:
        biggest = max(movers, key=lambda c: abs(c.delta))
        direction = 'rises' if biggest.delta > 0 else 'drops'
        title = (f"{short[biggest.member_id]}'s {stat.label} {direction} "
                 f"most with the stack")
    elif eligible:
        title = f"Nobody's {stat.label} changes much with the stack"
    else:
        title = f"Not enough games on both sides to call {stat.label} yet"

    lines = []
    for compare in compares:
        name = names[compare.member_id]
        if compare.with_stack is None or compare.without_stack is None:
            side = 'with' if compare.with_stack is None else 'without'
            lines.append(f"-# **{name}** has no {label} games {side} the stack "
                         f"with {stat.label} in this range.")
        else:
            thin = compare.with_games < need or compare.without_games < need
            change = ("(too few games to call)" if thin
                      else _delta_text(state.stat, compare.delta))
            lines.append(
                f"**{name}**: {trends.format_value(stat, compare.with_stack)} with "
                f"the stack, {trends.format_value(stat, compare.without_stack)} "
                f"without {change} "
                f"- {_plural(compare.with_games, 'game')} with, "
                f"{compare.without_games} without")
    return _Finding(
        '\n'.join(lines),
        lambda: stack_chart.render_compare(
            compares, short, state.stat, title, scope.subtitle,
            min_games=stack_insights.MIN_GROUP_GAMES),
        f"Each member's {stat.label} with the stack against without it in {label}",
        pending)


def _impact(scope: _Scope) -> _Finding:
    state = scope.state
    stat = trends.STATS[state.stat]
    label = scope.mode_label
    names, short = scope.names, scope.chart_names
    pending = scope.pending(state.stat)
    impacts = stack_insights.member_impact(scope.data, state.mode, state.stat)
    need = insights.MIN_GROUP_GAMES
    if not impacts:
        # Global stack wins say nothing about per-member measured samples:
        # one analysed win and loss each is insufficient data, not a
        # constant stat.
        samples = stack_insights.impact_samples(scope.data, state.mode, state.stat)
        if any(wins_ >= need and losses_ >= need
               for wins_, losses_ in samples.values()):
            return _Finding(
                f"Each member's {stat.label} is the same in stack wins and "
                f"losses in these {label} games, so there is nothing to "
                f"separate.", pending=pending)
        best_wins = max((wins_ for wins_, _ in samples.values()), default=0)
        best_losses = max((losses_ for _, losses_ in samples.values()), default=0)
        return _Finding(
            f"Not enough measured {label} stack games to compare: the most "
            f"any member has is {_plural(best_wins, 'measured stack win')} and "
            f"{_plural(best_losses, 'measured stack loss', 'measured stack losses')}, "
            f"and each member needs {need} of each with {stat.label}.\n"
            f"-# Try a longer range or another mode.", pending=pending)

    def _mixed(impact) -> bool:
        return insights.directions_disagree(impact.effect, impact.gap, stat)

    # As in win factors, a mixed member never headlines a direction the
    # pooled columns next to their bar contradict.
    clear = [i for i in impacts if not _mixed(i) and abs(i.effect) >= 0.2]
    if not clear:
        title = f"No one's {stat.label} cleanly separates stack wins from losses"
    elif clear[0].separated:
        title = (f"{short[clear[0].member_id]}'s {stat.label} completely "
                 f"separates stack wins from losses")
    elif clear[0].effect > 0:
        title = f"The stack wins most when {short[clear[0].member_id]}'s {stat.label} is high"
    else:
        title = f"The stack wins most when {short[clear[0].member_id]}'s {stat.label} is low"

    lines = [f"**{names[i.member_id]}**: {trends.format_value(stat, i.in_wins)} in "
             f"stack wins, {trends.format_value(stat, i.in_losses)} in losses "
             f"({'mixed signal' if _mixed(i) else insights.effect_label(i.effect)})"
             for i in impacts]
    if any(_mixed(i) for i in impacts):
        lines.append("-# Mixed signal: per game the stat tends one way, but pooled "
                     "over every count it goes the other way, so no direction is "
                     "claimed for it.")
    flat = [names[i.member_id] for i in impacts if abs(i.effect) < 0.2]
    if flat and len(flat) == len(impacts) and not any(_mixed(i) for i in impacts):
        lines = [f"No one's {stat.label} separates stack wins from losses clearly yet."]
    missing = [names[m] for m in scope.member_ids
               if m not in {i.member_id for i in impacts}]
    if missing:
        lines.append(f"-# Not enough stack wins and losses yet for: {', '.join(missing)}.")
    return _Finding(
        '\n'.join(lines),
        lambda: stack_chart.render_impact(impacts, short, state.stat, title,
                                          scope.subtitle),
        f"Each member's {stat.label} in stack wins against losses in {label}",
        pending)


def _maps(scope: _Scope) -> _Finding:
    state = scope.state
    label = scope.mode_label
    groups = stack_insights.stack_win_rate_by_map(scope.data, state.mode)
    if not groups:
        return _Finding(
            f"No decided {label} stack games in this range.\n"
            f"-# Play some {label} games together, or try a longer range or another mode.")

    total = sum(g.games for g in groups)
    overall = _overall_win_rate(total, sum((g.value or 0) / 100 * g.games
                                           for g in groups))
    solid = [g for g in groups if g.games >= stack_insights.MIN_MAP_GAMES]
    lines = [f"Overall: **{overall:.0f}%** across {_plural(total, 'stack game')}"]
    if len(solid) >= 2:
        best, worst = solid[0], solid[-1]
        bests = [g for g in solid if g.value == best.value]
        worsts = [g for g in solid if g.value == worst.value]

        def _named(tied):
            return ', '.join(f"**{g.label}** {g.value:.0f}% "
                             f"({_plural(g.games, 'game')})" for g in tied)

        lines.append(f"Best: {_named(bests)}  ·  Worst: {_named(worsts)}")
        if best.value == worst.value:
            title = "Your stack wins at the same rate on every map"
        elif len(bests) > 1 or len(worsts) > 1:
            title = "Your stack's best or worst maps are tied"
        else:
            title = f"Your stack's best map is {best.label}, worst {worst.label}"
        if len(solid) < len(groups):
            lines.append(f"-# Best and worst skip maps with under "
                         f"{stack_insights.MIN_MAP_GAMES} stack games.")
    else:
        title = "Not enough stack games per map to rank them yet"
    return _Finding(
        '\n'.join(lines),
        lambda: stack_chart.render_maps(
            groups, overall, title, scope.subtitle,
            min_games=stack_insights.MIN_MAP_GAMES),
        f"Stack win rate by map for {scope.names_label} in {label}")


def _trend(scope: _Scope) -> _Finding:
    state = scope.state
    stat = trends.STATS[state.stat]
    label = scope.mode_label
    names, short = scope.names, scope.chart_names
    pending = scope.pending(state.stat)
    member_trends = stack_insights.member_trends(scope.data, state.mode, state.stat)
    if not member_trends:
        return _Finding(
            f"No {label} stack games with {stat.label} in this range.\n"
            f"-# Play some {label} games together, or try a longer range or another mode.",
            pending=pending)

    # Only the recent-vs-previous window (which itself needs enough games
    # a side) may call a rise or fall: two sparse weekly points may not
    # bypass that minimum, and a leader needs enough stack games too.
    changes = [(trend, trend.delta) for trend in member_trends
               if trend.delta is not None
               and round(trend.delta, stat.decimals) != 0]
    solid = [t for t in member_trends
             if t.games >= stack_insights.MIN_GROUP_GAMES and t.overall is not None]
    if changes:
        biggest = max(abs(change) for _, change in changes)
        leaders = [(t, c) for t, c in changes
                   if round(abs(c), stat.decimals) == round(biggest, stat.decimals)]
        if len(leaders) > 1:
            title = f"Several members' {stat.label} moved the same with the stack"
        else:
            trend, change = leaders[0]
            direction = 'rising' if change > 0 else 'falling'
            title = (f"{short[trend.member_id]}'s {stat.label} is {direction} "
                     f"most with the stack")
    elif any(t.window for t in member_trends):
        title = f"Nobody's {stat.label} has moved much with the stack"
    elif solid:
        sign = 1 if stat.higher_is_better else -1
        best = max(sign * t.overall for t in solid)
        leaders = [t for t in solid
                   if round(sign * t.overall, stat.decimals)
                   == round(best, stat.decimals)]
        if len(leaders) > 1:
            title = f"Members are level at the top on {stat.label} with the stack"
        else:
            title = f"{short[leaders[0].member_id]} leads the stack on {stat.label}"
    else:
        title = f"Not enough stack games to rank {stat.label} yet"

    lines = []
    for trend in member_trends:
        line = (f"**{names[trend.member_id]}** - "
                f"**{trends.format_value(stat, trend.overall)}** over "
                f"{_plural(trend.games, 'stack game')}")
        if trend.delta is not None:
            arrow = trends.trend_arrow(stat, trend.delta)
            if arrow:
                line += (f"\n-# {arrow} "
                         f"{trends.format_value(stat, trend.delta, delta=True)} "
                         f"- last {trend.window} stack games "
                         f"{trends.format_value(stat, trend.recent)} vs "
                         f"{trends.format_value(stat, trend.previous)} in the "
                         f"{trend.window} before")
            else:
                line += (f"\n-# Flat - last {trend.window} stack games match the "
                         f"{trend.window} before "
                         f"({trends.format_value(stat, trend.recent)})")
        lines.append(line)
    missing = [names[m] for m in scope.member_ids
               if m not in {t.member_id for t in member_trends}]
    if missing:
        lines.append(f"-# No stack games with {stat.label} yet for: {', '.join(missing)}.")
    return _Finding(
        '\n'.join(lines),
        lambda: stack_chart.render_trend(
            member_trends, short, state.stat, title, scope.subtitle,
            min_games=stack_insights.MIN_GROUP_GAMES),
        f"Each member's weekly {stat.label} in {label} stack games",
        pending)


def _formation_finding(scope, lurk=False):
    from position_geometry import geometry_cache
    from position_store import load, schedule_cached_backfill
    ids = [r['match_id'] for rows in scope.data.rows_by_member.values() for r in rows
           if r.get('mode') == scope.state.mode]
    schedule_cached_backfill(database_manager, ids, valorant_client._attacking_team_by_round)
    facts = load(database_manager, ids)
    aggregate = stack_insights.lurk_formations if lurk else stack_insights.setup_formations
    result = aggregate(scope.data.rows_by_member, facts, scope.state.mode,
                       geometry_cache.snapshot()['hash'], scope.state.presence == 'all')
    rows = [r for r in result['rows']
            if (scope.state.map_key == 'all' or _map_key(r['map']) == scope.state.map_key)
            and (lurk or scope.state.side == 'all' or r['side'] == scope.state.side)]
    scope_text = "Your team's formation in shared games"
    lines = [f"**{scope_text}** - all five teammates; "
             f"selected members present: {', '.join(map(str, result['presence'])) or 'none'}.",
             f"Classified {result['classified']}/{result['total']} team-rounds in this mode/range. "
             "Pre-plant first contact within 30s; map callouts are heuristic."]
    if not rows:
        lines.append("Limited data: no eligible observations for these filters yet. "
                     "Retained full matches are analysed in small batches; refresh in a minute. "
                     "Evicted raw matches cannot be rebuilt here.")
    for r in rows[:12]:
        label = scope.names.get(r.get('member'), '?') if lurk else r['label']
        rate = f"{r['rate']:.0f}%" if r['rate'] is not None else 'no decided rounds'
        line = (f"**{label}** ({r['map']}, {'attack' if lurk else r['side']}, {r['band']}): "
                f"{rate}, {r['wins']}/{r['rounds']} wins/rounds in {r['games']} games")
        if lurk:
            o = r['other']
            line += (f"; isolated in {r['observed']}/{r['attack_rounds']} eligible attack rounds; "
                     f"other attack: {o['wins']}/{o['rounds']} in {o['games']} games")
            if r['sufficient']:
                line += f" ({o['rate']:.0f}%)"
        if r['median_seconds'] is not None:
            line += f"; median {r['median_seconds']:.1f}s"
        line += f"; map coverage {r['coverage']:.0%}"
        if not r['sufficient']:
            line += " - limited data"
        lines.append(line + '.')
    if len(rows) > 12:
        lines.append(f"Showing 12 of {len(rows)} groups; select a map/side to narrow the list.")
    if result['exclusions']:
        lines.append("-# Exclusions (may overlap): " + ', '.join(
            f"{k}: {v}" for k, v in sorted(result['exclusions'].items()) if v))
    lines.append("-# Association only. Possible lurk means separation, not intent. "
                 "Snapshots occur at kills/plant; needs validation against real full matches.")
    title = ('Possible lurk observations' if lurk else 'First-contact formations observed')
    if not any(r['sufficient'] for r in rows):
        title += ' - limited data'
    subtitle = f"{scope.names_label} | {scope.mode_label} | {scope.range_label} | pre-plant"
    render = (lambda: stack_chart.render_lurk(rows, scope.chart_names, title, subtitle)) if lurk else (
        lambda: stack_chart.render_setups(rows, title, subtitle))
    import hashlib
    import json
    render.cache_token = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return _Finding('\n'.join(lines), render if rows else None, scope_text)


def _map_key(name):
    return re.sub(r'[^a-z0-9]', '', name.lower())


def _setups(scope):
    return _formation_finding(scope)


def _lurk(scope):
    return _formation_finding(scope, lurk=True)


_VIEW_BUILDERS: Dict[str, Callable[[_Scope], _Finding]] = {
    'together': _together, 'duos': _duos, 'compare': _compare,
    'impact': _impact, 'maps': _maps, 'trend': _trend,
    'setups': _setups, 'lurk': _lurk,
}


# ---------------------------------------------------------------------------
# Building the message
# ---------------------------------------------------------------------------

def _overlap_notes(usable) -> List[str]:
    """Warnings for Riot accounts linked to more than one usable member.

    ``build_stack_data`` leaves such an account's games out entirely, so the
    card must say why a member who clearly played contributes nothing.
    """
    owners: Dict[str, List[str]] = {}
    for _member_id, data in usable:
        for puuid in set(data.puuids):
            owners.setdefault(puuid, []).append(data.name)
    notes = []
    for names in owners.values():
        if len(names) > 1:
            joined = ', '.join(names[:-1]) + f" and {names[-1]}"
            notes.append(f"⚠️ {joined} have the same Riot account linked, so its "
                         f"games are left out rather than counted for two members")
    return notes


def _excluded_reason(data) -> Optional[str]:
    """Why a member contributes nothing yet; None when they have history."""
    if not data.accounts or not data.puuids:
        return f"{data.name} has no linked account"
    if not data.rows:
        return f"{data.name} has no saved games yet"
    return None


async def build_stack_message(state: StackState, guild: Optional[discord.Guild],
                              client: discord.Client, sync: bool = True,
                              force_sync: bool = False
                              ) -> Tuple[discord.ui.LayoutView, List[discord.File]]:
    """Build the layout and its chart attachment for ``state``.

    Always returns a usable view: members without history are named in the
    footer and left out, and with fewer than 2 usable members the card
    explains that and keeps the member picker so the stack can be fixed.
    """
    state = state.normalized()
    member_ids = database_manager.get_stack_members(state.stack_id)
    datas = await asyncio.gather(
        *(load_player_data(m, guild, client, sync, force_sync) for m in member_ids))
    view_label, view_description = VIEWS[state.view]
    range_label = trends.RANGES[state.range][0]

    header_names = ', '.join(d.name for d in datas) if datas else "your stack"
    header = f"## 👥 {view_label} - {header_names}\n-# {view_description}"

    excluded, usable = [], []
    for member_id, data in zip(member_ids, datas):
        reason = _excluded_reason(data)
        if reason is None:
            usable.append((member_id, data))
        else:
            excluded.append(reason)

    chart = None
    finding = None
    if not member_ids:
        body = ("This stack could not be found, so its members are unknown.\n"
                "-# Pick 2 to 5 members below to start again.")
    elif len(usable) < 2:
        body = ("Stack insights need at least 2 members with saved match history.\n"
                "-# Pick 2 to 5 members below, or link an account with `/shootylink`.")
    else:
        now = datetime.now(timezone.utc)
        tz = _timezone()
        rows_by_member = {
            member_id: trends.filter_rows(data.rows, _MODE_ORDER, state.range, now, tz)
            for member_id, data in usable}
        if state.view in ('setups', 'lurk'):
            for member_id in member_ids:
                rows_by_member.setdefault(member_id, [])
        names = {member_id: data.name for member_id, data in usable}
        scope = _Scope(
            state=state,
            member_ids=tuple(member_id for member_id, _ in usable),
            names=names,
            chart_names={m: _shorten(n) for m, n in names.items()},
            names_label=_names_label([data.name for _, data in usable]),
            data=stack_insights.build_stack_data(rows_by_member),
            range_label=range_label)
        finding = _VIEW_BUILDERS[state.view](scope)
        body = finding.body
        if finding.render is not None:
            # One key per member: new games for any of them re-render.
            member_keys = tuple(
                chart_cache_key('stack', state, data, now, tz, rows_by_member[member_id])
                for member_id, data in usable)
            key = None if None in member_keys else ('stack', state, member_keys)
            if state.view in ('setups', 'lurk') and key is not None:
                # Includes facts, exclusions and versions via the current finding.
                from position_geometry import geometry_cache
                from positions import RULES_VERSION
                key += (RULES_VERSION, geometry_cache.snapshot()['hash'], finding.body,
                        getattr(finding.render, 'cache_token', None))
            try:
                chart = await chart_runtime.render_cached(key, finding.render)
            except Exception as e:
                log_error("rendering stack chart", e)

    footer_bits = []
    if finding is not None and finding.pending:
        valorant_client.schedule_rich_backfill(list(finding.pending))
        footer_bits.append(
            f"⏳ Attack/defense, KAST and other round stats need full match analysis: "
            f"{len(finding.pending)} of these games aren't analysed yet. A few are "
            f"processed each time - press 🔄 in a minute")
    if any(d.sync_failed for d in datas) and finding is not None:
        footer_bits.append("⚠️ Couldn't refresh from the Valorant API - showing saved games")
    footer_bits.extend(_overlap_notes(usable))
    footer_bits.extend(excluded)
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
    for row in _control_rows(state, member_ids):
        card.add_item(row)
    if footer:
        card.add_item(discord.ui.TextDisplay(footer))
    view.add_item(card)
    return view, files


def _row(item: discord.ui.Item) -> discord.ui.ActionRow:
    row = discord.ui.ActionRow()
    row.add_item(item)
    return row


def _control_rows(state: StackState,
                  member_ids: List[int]) -> List[discord.ui.ActionRow]:
    rows = [_row(StackSelect(state, 'v')), _row(StackSelect(state, 'm'))]
    if state.view in ('compare', 'impact', 'trend'):
        rows.append(_row(StackSelect(state, 's')))
    if state.view in ('setups', 'lurk'):
        if state.view == 'setups':
            rows.append(_row(StackSelect(state, 'a')))
        rows.append(_row(StackSelect(state, 'p')))
        rows.append(_row(StackSelect(state, 'g')))
    range_row = discord.ui.ActionRow()
    for key in trends.RANGES:
        range_row.add_item(StackButton(state, 'r', key))
    range_row.add_item(StackButton(state, 'f', 'now'))
    rows.append(range_row)
    rows.append(_row(StackMemberSelect(state, member_ids)))
    return rows


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

async def apply_state(interaction: discord.Interaction, state: StackState,
                      force_sync: bool = False) -> None:
    """Show ``state`` in response to a stack control."""
    await show(interaction, lambda: build_stack_message(
        state, interaction.guild, interaction.client, sync=True, force_sync=force_sync))


def _select_options(state: StackState, kind: str) -> List[discord.SelectOption]:
    """Options for one select. Every label names what it sets, because a
    select with a chosen value shows that label and not its placeholder."""
    if kind == 'v':
        return [discord.SelectOption(label=label, value=key, description=description,
                                     default=(key == state.view))
                for key, (label, description) in VIEWS.items()]
    if kind == 'm':
        return [discord.SelectOption(label=f"Mode: {trends.MODES[mode]}", value=mode,
                                     default=(mode == state.mode))
                for mode in _TEAM_MODES]
    if kind == 'a':
        return [discord.SelectOption(label=f'Side: {key}', value=key, default=state.side == key)
                for key in ('all', 'attack', 'defense')]
    if kind == 'g':
        return [discord.SelectOption(label=label, value=key, default=state.presence == key)
                for key, label in (('shared', 'Presence: at least two selected'),
                                   ('all', 'Presence: all selected'))]
    if kind == 'p':
        from position_geometry import geometry_cache
        maps = sorted({m['displayName'] for m in geometry_cache.snapshot()['maps']})
        return [discord.SelectOption(label='Map: ' + name, value=key,
                                     default=state.map_key == key)
                for key, name in [('all', 'all')] + [(_map_key(m), m) for m in maps]][:25]
    keys = insights.FACTOR_STATS if state.view == 'impact' else tuple(trends.STATS)
    return [discord.SelectOption(label=f"Stat: {trends.STATS[key].label}", value=key,
                                 description=trends.STATS[key].description,
                                 default=(key == state.stat))
            for key in keys]


# Select kind -> (state field, placeholder)
_SELECTS: Dict[str, Tuple[str, str]] = {
    'v': ('view', 'View'),
    'm': ('mode', 'Game mode'),
    's': ('stat', 'Stat'),
    'a': ('side', 'Side'),
    'p': ('map_key', 'Map'),
    'g': ('presence', 'Selected members present'),
}


class StackSelect(discord.ui.DynamicItem[discord.ui.Select],
                  template=r'shooty:stk:(?P<kind>v|m|s|a|p|g):' + _STATE_RE):
    def __init__(self, state: StackState, kind: str) -> None:
        self.state = state
        self.kind = kind
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:stk:{kind}:{state.encode()}",
            placeholder=_SELECTS[kind][1],
            options=_select_options(state, kind),
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(StackState.decode(match), match['kind'])

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        offered = {option.value for option in _select_options(self.state, self.kind)}
        state = self.state
        if values and values[0] in offered:
            state = state._replace(**{_SELECTS[self.kind][0]: values[0]})
        await apply_state(interaction, state.normalized())


class StackMemberSelect(discord.ui.DynamicItem[discord.ui.UserSelect],
                        template=r'shooty:stk:u:' + _STATE_RE):
    def __init__(self, state: StackState,
                 member_ids: Optional[List[int]] = None) -> None:
        self.state = state
        if member_ids is None:
            member_ids = database_manager.get_stack_members(state.stack_id)
        defaults = ([discord.Object(id=m) for m in member_ids]
                    if 2 <= len(member_ids) <= 5 else [])
        super().__init__(discord.ui.UserSelect(
            custom_id=f"shooty:stk:u:{state.encode()}",
            placeholder="Stack members",
            min_values=2,
            max_values=5,
            default_values=defaults,
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(StackState.decode(match))

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        member_ids: List[int] = []
        for value in values:
            try:
                member_id = int(value)
            except (TypeError, ValueError):
                continue
            if member_id not in member_ids:
                member_ids.append(member_id)
        state = self.state
        if 2 <= len(member_ids) <= 5:
            stack_id = database_manager.get_or_create_stack_id(member_ids)
            state = state._replace(stack_id=stack_id)
        await apply_state(interaction, state)


# Button kinds: r = range, f = refresh from the API.
class StackButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:stk:(?P<kind>[rf])-(?P<value>\w+):' + _STATE_RE):
    def __init__(self, state: StackState, kind: str, value: str) -> None:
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
                disabled=selected)
        button.custom_id = f"shooty:stk:{kind}-{value}:{state.encode()}"
        super().__init__(button)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(StackState.decode(match), match['kind'], match['value'])

    async def callback(self, interaction: discord.Interaction) -> None:
        state = self.state
        if self.kind == 'r' and self.value in trends.RANGES:
            state = state._replace(range=self.value)
        await apply_state(interaction, state, force_sync=(self.kind == 'f'))


DYNAMIC_ITEMS = (StackSelect, StackMemberSelect, StackButton)

