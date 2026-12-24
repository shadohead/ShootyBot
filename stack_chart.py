"""Charts for the stack views.

One renderer per view, built on ``insight_chart``'s scaffolding so a stack
chart reads exactly like an insights chart: the title states the finding,
every bar chart is the same list (name on the left, thin bar, value at the
tip, supporting numbers in aligned columns), blue is the measured thing,
gray is context, and a row that is gray as a whole has too few games to trust.
Each renderer returns a PNG ``BytesIO`` or ``None``, and is blocking - run it
in an executor.
"""

import io
from typing import Dict, Optional, Sequence

import insight_chart
import insights
import palette
from insight_chart import (_BLUE, _CARD, _NEUTRAL, GapRow, _bar, _card, _column, _games,
                           _reference_line, _render, _row_axes, _row_label, _tip_label)
from insights import Group
from stack_insights import MemberCompare, MemberImpact, MemberTrend, PairResult
from trend_chart import _AXIS, _TEXT, _TEXT_SECONDARY, _date_axis, _tick_decimals, _tick_label
from trends import STATS, format_value

# Other members' lines behind each strip: visible, but never competing.
_CONTEXT_LINE = palette.css(palette.tint(palette.FAINT, .3, palette.CARD))
_MARKED = 30                    # points of a line that still get a dot each

_WIN = STATS['win']


def _delta_column(ax, inches: float, y: int, stat_key: str,
                  delta: Optional[float], reference: Optional[float]) -> None:
    """A signed change, coloured only when notable (``insight_chart.delta_cell``)."""
    text, color = insight_chart.delta_cell(STATS[stat_key], delta, reference)
    _column(ax, inches, y, text, color=color)


def _muted_delta_column(ax, inches: float, y: int, stat_key: str,
                        delta: Optional[float]) -> None:
    """A below-threshold change kept visible but verdict-free: gray, signed,
    and without the arrow or colour that would read as a finding."""
    text, _color = insight_chart.delta_cell(STATS[stat_key], delta, None)
    _column(ax, inches, y, text.lstrip('▲▼ '), color=_TEXT_SECONDARY)


# ---------------------------------------------------------------------------
# Win rate by stack size, and by map: the breakdown list, unchanged
# ---------------------------------------------------------------------------

def render_sizes(groups: Sequence[Group], overall: Optional[float], title: str,
                 subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """Win rate per stack size against the overall rate, sizes in order."""
    return insight_chart.render_breakdown(groups, 'win', overall, title,
                                          subtitle, min_games=min_games)


def render_maps(groups: Sequence[Group], overall: Optional[float], title: str,
                subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """Stack win rate per map against the stack's overall win rate."""
    return insight_chart.render_breakdown(groups, 'win', overall, title,
                                          subtitle, min_games=min_games)


# ---------------------------------------------------------------------------
# Pair synergy: together against the average pair
# ---------------------------------------------------------------------------

def render_duos(pairs: Sequence[PairResult], names: Dict[int, str], title: str,
                subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """Each pair's win rate together, against the average pair's."""
    shown = [p for p in pairs if p.win_rate is not None]
    if not shown:
        return None
    pitch = 0.44

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=2.75, bottom=0.18, width=2.8)
        rates = [p.win_rate for p in shown]
        ax.set_xlim(0, max(rates + [1]) * 1.28)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        baseline = shown[0].baseline
        if baseline is not None:
            _reference_line(ax, baseline, f"average pair {baseline:.0f}%")
        _column(ax, 1.25, None, 'vs average', header=True)
        _column(ax, 2.05, None, 'games', header=True)
        for i, pair in enumerate(shown):
            y, thin = len(shown) - 1 - i, pair.games < min_games
            ink = _TEXT_SECONDARY if thin else _TEXT
            _bar(ax, 0, pair.win_rate, y, _NEUTRAL if thin else _BLUE, thickness=34)
            _tip_label(ax, pair.win_rate, y, format_value(_WIN, pair.win_rate), color=ink)
            _row_label(ax, y, f"{names.get(pair.a, '?')} + {names.get(pair.b, '?')}", color=ink)
            if thin:
                _muted_delta_column(ax, 1.25, y, 'win', pair.delta)
            else:
                _delta_column(ax, 1.25, y, 'win', pair.delta, pair.baseline)
            _games(ax, 2.05, y, pair.games, thin)

    return _render(draw, title, subtitle, body_height=0.18 + len(shown) * pitch + 0.42)


# ---------------------------------------------------------------------------
# With the stack vs without it: two bars per member on one shared scale
# ---------------------------------------------------------------------------

def render_compare(compares: Sequence[MemberCompare], names: Dict[int, str],
                   stat_key: str, title: str,
                   subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """Each member's stat with the stack (blue) against without it (gray).

    Unlike the warm-up chart every row shares one scale: it is the same stat
    for everyone, so bar lengths compare members as well as sides. A member
    with under ``min_games`` eligible games on either side is muted: both
    bars gray and no change, so one game cannot read as a rise.
    """
    shown = [c for c in compares
             if c.with_stack is not None and c.without_stack is not None]
    if not shown:
        return None
    stat = STATS[stat_key]
    pitch = 0.8

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=1.95, bottom=0.18, width=4.0)
        values = [v for c in shown for v in (c.with_stack, c.without_stack)]
        lo, hi = min(values + [0]), max(values + [0])
        span = (hi - lo) or 1
        room = span * 0.36          # for the value and what its bar is
        ax.set_xlim(lo - (room if lo < 0 else 0), hi + room)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        _column(ax, 1.65, None, 'difference', header=True)
        for i, compare in enumerate(shown):
            y = len(shown) - 1 - i
            thin = min(compare.with_games, compare.without_games) < min_games
            ink = _TEXT_SECONDARY if thin else _TEXT
            for value, offset, color, what in (
                    (compare.with_stack, 0.2, _NEUTRAL if thin else _BLUE, 'with'),
                    (compare.without_stack, -0.2, _NEUTRAL, 'without')):
                _bar(ax, 0, value, y + offset, color, thickness=30)
                _tip_label(ax, value, y + offset, format_value(stat, value), what, ink)
            _row_label(ax, y, names.get(compare.member_id, '?'), color=ink)
            if thin:
                _column(ax, 1.65, y, 'too few games', color=_TEXT_SECONDARY)
            else:
                _delta_column(ax, 1.65, y, stat_key, compare.delta, compare.without_stack)

    return _render(draw, title, subtitle, body_height=0.18 + len(shown) * pitch + 0.42)


# ---------------------------------------------------------------------------
# Who swings the result: the win-factors chart with members for rows
# ---------------------------------------------------------------------------

def render_impact(impacts: Sequence[MemberImpact], names: Dict[int, str],
                  stat_key: str, title: str,
                  subtitle: str = '') -> Optional[io.BytesIO]:
    """Each member ranked by how far apart their stat is in wins and losses."""
    stat = STATS[stat_key]
    return insight_chart.render_gaps([GapRow(
        names.get(i.member_id, '?'), i.effect, insights.directions_disagree(i.effect, i.gap, stat),
        format_value(stat, i.in_wins), format_value(stat, i.in_losses)) for i in impacts],
        title, subtitle)


# ---------------------------------------------------------------------------
# Trend with the stack: one weekly line per member
# ---------------------------------------------------------------------------

def render_trend(member_trends: Sequence[MemberTrend], names: Dict[int, str],
                 stat_key: str, title: str,
                 subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """Small multiples: one strip per member, all on the same scale.

    Five crossing lines in one plot cannot be followed, so each member gets
    their own strip with their line in blue and everyone else's in faint
    gray behind it for context. The columns on the right give the last N
    stack games and the change against the N before, coloured only when
    notable; a member with too few games for a comparison shows their
    overall value in gray.
    """
    shown = [t for t in member_trends if t.points]
    if not shown:
        return None
    stat = STATS[stat_key]
    panel, gap = 0.62, 0.42           # inches: strip height, room for the name
    pitch = panel + gap
    bottom = 0.5                      # date labels under the last strip
    left, width = 0.95, 4.7

    all_x = [p[0] for t in shown for p in t.points]
    values = [p[1] for t in shown for p in t.points]
    lo, hi = min(values), max(values)
    pad = (hi - lo) * 0.15 or max(abs(hi) * 0.1, 1.0)
    y_lo, y_hi = lo - pad, hi + pad
    if not stat.signed and lo >= 0:
        y_lo = max(0.0, y_lo)
    # The columns compare each member's last N stack games with the N before.
    # N is shared in the header, so it is only named when it is the same for
    # every member (a member with few games compares a shorter window).
    windows = {t.window for t in shown if t.window}
    window = windows.pop() if len(windows) == 1 and all(t.window for t in shown) else 0

    def draw(fig, plt):
        import matplotlib.dates as mdates
        from matplotlib.ticker import FuncFormatter, MaxNLocator

        x0, x1 = mdates.date2num(min(all_x)), mdates.date2num(max(all_x))
        margin = max(x1 - x0, 7.0) * 0.03 + 1
        for index, trend in enumerate(shown):
            y_inches = bottom + pitch * (len(shown) - 1 - index)
            ax = insight_chart._axes(fig, left, y_inches, width, panel)
            _card(ax, y_inches - 0.06, y_inches + pitch - 0.115)
            ax.set_xlim(x0 - margin, x1 + margin)
            ax.set_ylim(y_lo, y_hi)
            ax.grid(axis='y', color=_AXIS, linewidth=0.8)
            ax.yaxis.set_major_locator(MaxNLocator(nbins=2, min_n_ticks=2))
            decimals = _tick_decimals(ax.get_yticks())
            ax.yaxis.set_major_formatter(
                FuncFormatter(lambda v, _: _tick_label(stat, v, decimals)))
            ax.tick_params(axis='y', labelsize=9)
            _date_axis(ax, 6)
            ax.tick_params(axis='x', labelbottom=index == len(shown) - 1, pad=11)
            if stat.signed:
                ax.axhline(0, color=_AXIS, linewidth=1.0, zorder=1)

            for other in shown:
                if other is not trend:
                    ax.plot([p[0] for p in other.points], [p[1] for p in other.points],
                            color=_CONTEXT_LINE, linewidth=1.3, zorder=2,
                            solid_capstyle='round')
            xs = [p[0] for p in trend.points]
            ys = [p[1] for p in trend.points]
            # A member under the game minimum keeps their line for context,
            # drawn gray so a game or two cannot read as a standing.
            line_color = _NEUTRAL if trend.games < min_games else _BLUE
            ax.plot(xs, ys, color=line_color, linewidth=2.4, zorder=4,
                    marker='o' if len(xs) <= _MARKED else None, markersize=4.5,
                    markeredgecolor=_CARD, markeredgewidth=1.0, solid_capstyle='round')
            ax.scatter([xs[-1]], [ys[-1]], s=46, color=line_color,
                       edgecolors=_CARD, linewidths=1.6, zorder=5)

            ax.annotate(names.get(trend.member_id, '?'), xy=(0, 1),
                        xycoords='axes fraction', xytext=((0.31 - left) * 72, 5),
                        textcoords='offset points', color=_TEXT, fontsize=11.5,
                        fontweight='bold', ha='left', va='bottom')
            y_mid = (y_lo + y_hi) / 2
            if trend.recent is not None:
                _column(ax, 0.9, y_mid, format_value(stat, trend.recent))
            else:
                _column(ax, 0.9, y_mid, format_value(stat, trend.overall),
                        color=_TEXT_SECONDARY)
            text, color = insight_chart.delta_cell(stat, trend.delta, trend.previous)
            _column(ax, 1.9, y_mid, text, color=color)
            if index == 0:
                _column(ax, 0.9, None, f"last {window} games" if window else 'recent',
                        header=True)
                _column(ax, 1.9, None, f"vs {window} before" if window else 'vs before',
                        header=True)

    return _render(draw, title, subtitle, body_height=bottom + pitch * len(shown) + 0.24)


# ---------------------------------------------------------------------------
# Team shapes and possible lurks: the same list, gray below the evidence gates
# ---------------------------------------------------------------------------

def render_setups(rows, title: str = 'Team shape at first contact',
                  subtitle: str = '') -> Optional[io.BytesIO]:
    """Round win rate per shape, attack above defense, one 0-100% scale.

    A side's heading takes a row of its own so both sections share the bars'
    alignment and columns.
    """
    if not rows:
        return None
    layout = []
    for side in ('attack', 'defense'):
        side_rows = [r for r in rows if r['side'] == side]
        if side_rows:
            layout.append(side.capitalize())
            layout.extend(side_rows)
    pitch = 0.62

    def draw(fig, plt):
        ax = _row_axes(fig, len(layout), pitch, left=2.9, bottom=0.18, width=2.4,
                       headings=[i for i, item in enumerate(layout) if isinstance(item, str)])
        ax.set_xlim(0, 118)
        _column(ax, 0.85, None, 'rounds won', header=True)
        _column(ax, 1.55, None, 'games', header=True)
        _column(ax, 2.35, None, 'of rounds', header=True)
        for i, item in enumerate(layout):
            y = len(layout) - 1 - i
            if isinstance(item, str):
                ax.annotate(item, xy=(0, y), xycoords=('axes fraction', 'data'),
                            xytext=((insight_chart._SIDE - 2.9) * 72, -4),
                            textcoords='offset points', color=_TEXT, fontsize=13,
                            fontweight='bold', ha='left', va='center')
                continue
            color, ink = (_BLUE, _TEXT) if item['sufficient'] else (_NEUTRAL, _TEXT_SECONDARY)
            if item['rate'] is not None:
                _bar(ax, 0, item['rate'], y, color, thickness=26)
                _tip_label(ax, item['rate'], y, f"{item['rate']:.0f}%", color=ink)
            _row_label(ax, y, item['label'],
                       f"most often {item['common_split']}" if item['common_split'] else '', ink)
            _column(ax, 0.85, y, f"{item['wins']}/{item['rounds']}", color=ink)
            _column(ax, 1.55, y, str(item['games']), color=_TEXT_SECONDARY)
            _column(ax, 2.35, y, f"{item['share']:.0%}", color=_TEXT_SECONDARY)

    return _render(draw, title, subtitle, body_height=0.18 + len(layout) * pitch + 0.42)


def render_lurk(rows, names: Dict[int, str], title: str = 'Possible lurks on attack',
                subtitle: str = '') -> Optional[io.BytesIO]:
    """Per member: the team's attack round win rate when they were the possible
    lurk against their other attack rounds, on one 0-100% scale."""
    shown = [r for r in rows if r['rate'] is not None or r['other']['rate'] is not None]
    if not shown:
        return None
    pitch = 0.86

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=1.95, bottom=0.18, width=3.4)
        ax.set_xlim(0, 142)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        _column(ax, 1.05, None, 'difference', header=True)
        _column(ax, 2.25, None, 'rounds', header=True)
        for i, row in enumerate(shown):
            y, enough = len(shown) - 1 - i, row['sufficient']
            ink = _TEXT if enough else _TEXT_SECONDARY
            for value, rounds, offset, color, what in (
                    (row['rate'], row['rounds'], 0.2, _BLUE if enough else _NEUTRAL, 'as the lurk'),
                    (row['other']['rate'], row['other']['rounds'], -0.2, _NEUTRAL, 'otherwise')):
                if value is not None:
                    _bar(ax, 0, value, y + offset, color, thickness=26)
                    _tip_label(ax, value, y + offset, f"{value:.0f}%", what, ink)
                _column(ax, 2.25, y + offset, f"{rounds:,}", color=_TEXT_SECONDARY)
            _row_label(ax, y, names.get(row['member'], '?'), f"lurks {row['share']:.0%} of rounds", ink)
            if enough:
                _delta_column(ax, 1.05, y, 'win', row['delta'], row['other']['rate'])
            else:
                _muted_delta_column(ax, 1.05, y, 'win', row['delta'])

    return _render(draw, title, subtitle, body_height=0.18 + len(shown) * pitch + 0.42)
