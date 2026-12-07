"""Charts for the ``/shootystack`` views.

One renderer per view, built on ``insight_chart``'s scaffolding so a stack
chart reads exactly like an insights chart: the title states the finding,
every bar chart is the same list (name on the left, thin bar, value at the
tip, supporting numbers in aligned columns), blue is the measured thing and
gray is context or too few games to trust. Each renderer returns a PNG
``BytesIO`` or ``None``, and is blocking - run it in an executor.
"""

import io
from typing import Dict, Optional, Sequence

import insight_chart
from insight_chart import (_BAD, _BIG_EFFECT, _BLUE, _GOOD, _NEUTRAL,
                           _NO_EFFECT, _RED, _bar, _column, _legend, _render,
                           _row_axes, _row_label, _tip_label)
from insights import Group
from stack_insights import MemberCompare, MemberImpact, MemberTrend, PairResult
from trend_chart import (_AXIS, _GRID, _SURFACE, _TEXT_SECONDARY,
                         MODE_COLORS, _tick_decimals, _tick_label)
from trends import STATS, format_value

# One colour per member, in stack order. The trend chart's categorical
# sequence, validated on this dark surface; a member keeps their colour
# whichever stat or mode is chosen.
MEMBER_COLORS = tuple(MODE_COLORS.values())[:5]

_WIN = STATS['win']


def _delta_column(ax, inches: float, y: int, stat_key: str,
                  delta: Optional[float]) -> None:
    """A signed change with an arrow: green when it is good news, red when
    bad, gray when it rounds to nothing or cannot be computed."""
    stat = STATS[stat_key]
    if delta is None:
        _column(ax, inches, y, '-', color=_TEXT_SECONDARY)
    elif round(delta, stat.decimals) == 0:
        _column(ax, inches, y, 'same', color=_TEXT_SECONDARY)
    else:
        better = (delta > 0) == stat.higher_is_better
        _column(ax, inches, y,
                f"{'▲' if delta > 0 else '▼'} {format_value(stat, delta, delta=True)}",
                color=_GOOD if better else _BAD)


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
# Pair synergy: together against expected
# ---------------------------------------------------------------------------

def render_duos(pairs: Sequence[PairResult], names: Dict[int, str], title: str,
                subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """Each pair's win rate together, with what their own rates predicted."""
    shown = [p for p in pairs if p.win_rate is not None]
    if not shown:
        return None
    pitch = 0.44
    rows_height = len(shown) * pitch
    thin = [p for p in shown if p.games < min_games]

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=2.55, bottom=0.25, width=2.2)
        rates = [p.win_rate for p in shown]
        ax.set_xlim(0, max(rates + [1]) * 1.22)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        _column(ax, 1.15, None, 'expected', header=True)
        _column(ax, 2.25, None, 'vs expected', header=True)
        _column(ax, 3.05, None, 'games', header=True)
        for i, pair in enumerate(shown):
            y = len(shown) - 1 - i
            _bar(ax, 0, pair.win_rate, y,
                 _NEUTRAL if pair in thin else _BLUE, thickness=34)
            _tip_label(ax, pair.win_rate, y, format_value(_WIN, pair.win_rate))
            _row_label(ax, y, f"{names.get(pair.a, '?')} + {names.get(pair.b, '?')}")
            if pair.expected is None:
                _column(ax, 1.15, y, '-', color=_TEXT_SECONDARY)
            else:
                _column(ax, 1.15, y, format_value(_WIN, pair.expected),
                        color=_TEXT_SECONDARY)
            _delta_column(ax, 2.25, y, 'win', pair.delta)
            _column(ax, 3.05, y, str(pair.games), color=_TEXT_SECONDARY)
        if thin:
            _legend(fig, [(_BLUE, f"{min_games} or more games"),
                          (_NEUTRAL, f"under {min_games} games: too few to trust")],
                    bottom=0.25 + rows_height + 0.42)

    return _render(draw, title, subtitle,
                   body_height=0.25 + rows_height + (0.78 if thin else 0.42))


# ---------------------------------------------------------------------------
# With the stack vs without it: two bars per member on one shared scale
# ---------------------------------------------------------------------------

def render_compare(compares: Sequence[MemberCompare], names: Dict[int, str],
                   stat_key: str, title: str,
                   subtitle: str = '') -> Optional[io.BytesIO]:
    """Each member's stat with the stack (blue) against without it (gray).

    Unlike the warm-up chart every row shares one scale: it is the same stat
    for everyone, so bar lengths compare members as well as sides.
    """
    shown = [c for c in compares
             if c.with_stack is not None and c.without_stack is not None]
    if not shown:
        return None
    stat = STATS[stat_key]
    pitch = 0.8
    rows_height = len(shown) * pitch

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=1.95, bottom=0.2, width=4.0)
        values = [v for c in shown for v in (c.with_stack, c.without_stack)]
        lo, hi = min(values + [0]), max(values + [0])
        span = (hi - lo) or 1
        ax.set_xlim(lo - (span * 0.2 if lo < 0 else 0), hi + span * 0.2)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        _column(ax, 1.75, None, 'with vs without', header=True)
        for i, compare in enumerate(shown):
            y = len(shown) - 1 - i
            for value, offset, color in ((compare.with_stack, 0.2, _BLUE),
                                         (compare.without_stack, -0.2, _NEUTRAL)):
                _bar(ax, 0, value, y + offset, color, thickness=30)
                _tip_label(ax, value, y + offset, format_value(stat, value),
                           bold=color == _BLUE)
            _row_label(ax, y, names.get(compare.member_id, '?'))
            _delta_column(ax, 1.75, y, stat_key, compare.delta)
        _legend(fig, [(_BLUE, 'with the stack'), (_NEUTRAL, 'without the stack')],
                bottom=0.2 + rows_height + 0.4)

    return _render(draw, title, subtitle, body_height=0.2 + rows_height + 0.75)


# ---------------------------------------------------------------------------
# Who swings the result: the win-factors chart with members for rows
# ---------------------------------------------------------------------------

def render_impact(impacts: Sequence[MemberImpact], names: Dict[int, str],
                  stat_key: str, title: str,
                  subtitle: str = '') -> Optional[io.BytesIO]:
    """Each member ranked by how far apart their stat is in wins and losses."""
    shown = list(impacts)
    if not shown:
        return None
    stat = STATS[stat_key]
    pitch = 0.44
    rows_height = len(shown) * pitch

    def color_of(impact: MemberImpact) -> str:
        if abs(impact.effect) < _NO_EFFECT:
            return _NEUTRAL
        return _BLUE if impact.effect > 0 else _RED

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=2.0, bottom=0.62, width=2.75)
        effects = [i.effect for i in shown]
        hi = max(max(effects) * 1.06, _BIG_EFFECT * 1.25)
        lo = min(min(effects) * 1.06, 0)
        ax.set_xlim(lo, hi)
        for x in (_BIG_EFFECT, -_BIG_EFFECT):
            if lo < x < hi:
                ax.axvline(x, color=_GRID, linewidth=1, zorder=1)
                ax.annotate('big gap', xy=(x, 1), xycoords=('data', 'axes fraction'),
                            xytext=(0, 6), textcoords='offset points',
                            color=_TEXT_SECONDARY, fontsize=10, ha='center', va='bottom')
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        ax.annotate("longer bar = bigger gap between stack wins and losses",
                    xy=(0.5, 0), xycoords='axes fraction', xytext=(0, -9),
                    textcoords='offset points', color=_TEXT_SECONDARY, fontsize=10,
                    ha='center', va='top')

        _column(ax, 1.15, None, 'in wins', header=True)
        _column(ax, 2.35, None, 'in losses', header=True)
        for i, impact in enumerate(shown):
            y = len(shown) - 1 - i
            _bar(ax, 0, impact.effect, y, color_of(impact), thickness=34)
            _row_label(ax, y, names.get(impact.member_id, '?'))
            _column(ax, 1.15, y, format_value(stat, impact.in_wins))
            _column(ax, 2.35, y, format_value(stat, impact.in_losses),
                    color=_TEXT_SECONDARY)

        if mixed:
            _legend(fig, [(color, label) for color, label in (
                (_BLUE, 'higher in stack wins'), (_RED, 'higher in stack losses'),
                (_NEUTRAL, 'about the same')) if color in colors],
                bottom=0.62 + rows_height + 0.42)

    colors = {color_of(i) for i in shown}
    mixed = colors != {_BLUE}
    return _render(draw, title, subtitle,
                   body_height=0.62 + rows_height + (0.78 if mixed else 0.42))


# ---------------------------------------------------------------------------
# Trend with the stack: one weekly line per member
# ---------------------------------------------------------------------------

def render_trend(member_trends: Sequence[MemberTrend], names: Dict[int, str],
                 stat_key: str, title: str,
                 subtitle: str = '') -> Optional[io.BytesIO]:
    """Each member's weekly stat in stack games, labelled at the line's end."""
    shown = [t for t in member_trends if t.points]
    if not shown:
        return None
    stat = STATS[stat_key]

    def draw(fig, plt):
        import matplotlib.dates as mdates
        from matplotlib.ticker import FuncFormatter, MaxNLocator

        ax = insight_chart._axes(fig, 0.85, 0.62, 5.55, 2.75)
        ax.grid(axis='y', color=_GRID, linewidth=0.8)
        ax.spines['bottom'].set_visible(True)
        ax.spines['bottom'].set_color(_AXIS)

        for index, trend in enumerate(shown):
            color = MEMBER_COLORS[index % len(MEMBER_COLORS)]
            xs = [p[0] for p in trend.points]
            ys = [p[1] for p in trend.points]
            ax.plot(xs, ys, color=color, linewidth=2.6, zorder=3,
                    marker='o', markersize=7.5, markeredgecolor=_SURFACE,
                    markeredgewidth=1.6, solid_capstyle='round')
            ax.scatter([xs[-1]], [ys[-1]], s=80, color=color,
                       edgecolors=_SURFACE, linewidths=2, zorder=5)

        if stat.signed:
            ax.axhline(0, color=_AXIS, linewidth=1.0, zorder=1)

        all_x = [p[0] for t in shown for p in t.points]
        x0, x1 = mdates.date2num(min(all_x)), mdates.date2num(max(all_x))
        span = max(x1 - x0, 7.0)
        # Room on the right is for the end labels, drawn beside the axes.
        ax.set_xlim(x0 - span * 0.03 - 1, x1 + span * 0.05 + 1)
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=7))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%b %-d'))
        ax.set_xlabel("Week starting", color=_TEXT_SECONDARY, fontsize=10, labelpad=9)

        values = [p[1] for t in shown for p in t.points]
        lo, hi = min(values), max(values)
        pad = (hi - lo) * 0.12 or max(abs(hi) * 0.1, 1.0)
        lo_lim = lo - pad
        if not stat.signed and lo >= 0:
            lo_lim = max(0.0, lo_lim)
        ax.set_ylim(lo_lim, hi + pad)

        ax.yaxis.set_major_locator(MaxNLocator(nbins=6))
        decimals = _tick_decimals(ax.get_yticks())
        ax.yaxis.set_major_formatter(
            FuncFormatter(lambda v, _: _tick_label(stat, v, decimals)))

        _label_line_ends(ax, shown, names, stat_key)

    return _render(draw, title, subtitle, body_height=3.6)


def _label_line_ends(ax, shown: Sequence[MemberTrend], names: Dict[int, str],
                     stat_key: str) -> None:
    """Write each member's name and latest value right of their last point.

    There is no legend box, so each label carries its line's colour. Labels
    are spread by a fixed visual gap when lines end at similar heights,
    centred on the cluster so they stay next to their own line's end.
    """
    stat = STATS[stat_key]
    lo, hi = ax.get_ylim()
    height = (hi - lo) or 1.0
    min_gap = 0.095

    color_of = {t.member_id: MEMBER_COLORS[i % len(MEMBER_COLORS)]
                for i, t in enumerate(shown)}
    ends = sorted(((t.points[-1][1] - lo) / height, t) for t in shown)
    positions = [frac for frac, _ in ends]
    for _ in range(20):
        for i in range(1, len(positions)):
            if positions[i] < positions[i - 1] + min_gap:
                positions[i] = positions[i - 1] + min_gap
        if positions[-1] > 0.98:
            positions[-1] = 0.98
        for i in range(len(positions) - 2, -1, -1):
            if positions[i] > positions[i + 1] - min_gap:
                positions[i] = positions[i + 1] - min_gap
        if positions[0] < 0.02:
            positions[0] = 0.02

    for (_, trend), pos in zip(ends, positions):
        last = trend.points[-1]
        ax.annotate(
            f"{names.get(trend.member_id, '?')}  {format_value(stat, last[1])}",
            xy=(last[0], lo + pos * height),
            xytext=(10, 0), textcoords='offset points',
            color=color_of[trend.member_id], fontsize=11.5, fontweight='bold',
            ha='left', va='center', zorder=6, clip_on=False,
        )
