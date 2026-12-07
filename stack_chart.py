"""Charts for the ``/shootystack`` views.

One renderer per view, built on ``insight_chart``'s scaffolding so a stack
chart reads exactly like an insights chart: the title states the finding,
every bar chart is the same list (name on the left, thin bar, value at the
tip, supporting numbers in aligned columns), blue is the measured thing and
gray is context or too few games to trust. Each renderer returns a PNG
``BytesIO`` or ``None``, and is blocking - run it in an executor.
"""

import io
import math
from typing import Dict, Optional, Sequence

import insight_chart
import insights
from insight_chart import (_BIG_EFFECT, _BLUE, _NEUTRAL, _NO_EFFECT, _RED, _bar, _column, _legend,
                           _reference_line, _render,
                           _row_axes, _row_label, _tip_label)
from insights import Group
from stack_insights import MemberCompare, MemberImpact, MemberTrend, PairResult
from trend_chart import (_AXIS, _GRID, _SURFACE, _TEXT, _TEXT_SECONDARY,
                         _tick_decimals, _tick_label)
from trends import STATS, format_value

# Other members' lines behind each strip: visible, but never competing.
_CONTEXT_LINE = '#3d4148'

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
    rows_height = len(shown) * pitch
    thin = [p for p in shown if p.games < min_games]

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=2.55, bottom=0.25, width=3.0)
        rates = [p.win_rate for p in shown]
        ax.set_xlim(0, max(rates + [1]) * 1.22)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        baseline = shown[0].baseline
        if baseline is not None:
            _reference_line(ax, baseline, f"average pair {baseline:.0f}%")
        _column(ax, 1.25, None, 'vs average', header=True)
        _column(ax, 2.05, None, 'games', header=True)
        for i, pair in enumerate(shown):
            y = len(shown) - 1 - i
            _bar(ax, 0, pair.win_rate, y,
                 _NEUTRAL if pair in thin else _BLUE, thickness=34)
            _tip_label(ax, pair.win_rate, y, format_value(_WIN, pair.win_rate))
            _row_label(ax, y, f"{names.get(pair.a, '?')} + {names.get(pair.b, '?')}")
            if pair in thin:
                _muted_delta_column(ax, 1.25, y, 'win', pair.delta)
            else:
                _delta_column(ax, 1.25, y, 'win', pair.delta, pair.baseline)
            _column(ax, 2.05, y, str(pair.games), color=_TEXT_SECONDARY)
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
                   subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """Each member's stat with the stack (blue) against without it (gray).

    Unlike the warm-up chart every row shares one scale: it is the same stat
    for everyone, so bar lengths compare members as well as sides. A member
    with under ``min_games`` eligible games on either side is muted: both
    bars gray and the change uncoloured, so one game cannot read as a rise.
    """
    shown = [c for c in compares
             if c.with_stack is not None and c.without_stack is not None]
    if not shown:
        return None
    stat = STATS[stat_key]
    pitch = 0.8
    rows_height = len(shown) * pitch
    thin = [c for c in shown
            if c.with_games < min_games or c.without_games < min_games]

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
            with_color = _NEUTRAL if compare in thin else _BLUE
            for value, offset, color in ((compare.with_stack, 0.2, with_color),
                                         (compare.without_stack, -0.2, _NEUTRAL)):
                _bar(ax, 0, value, y + offset, color, thickness=30)
                _tip_label(ax, value, y + offset, format_value(stat, value),
                           bold=color == _BLUE)
            _row_label(ax, y, names.get(compare.member_id, '?'))
            if compare in thin:
                _muted_delta_column(ax, 1.75, y, stat_key, compare.delta)
            else:
                _delta_column(ax, 1.75, y, stat_key, compare.delta,
                              compare.without_stack)
        entries = [(_BLUE, 'with the stack'), (_NEUTRAL, 'without the stack')]
        if thin:
            entries.append((_NEUTRAL, f"under {min_games} games a side: too few"))
        _legend(fig, entries, bottom=0.2 + rows_height + 0.4)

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

    def mixed_of(impact: MemberImpact) -> bool:
        return insights.directions_disagree(impact.effect, impact.gap, stat)

    def color_of(impact: MemberImpact) -> str:
        # A mixed member's pooled columns point the other way, so they get
        # no directional colour: gray, with the row labelled "(mixed)".
        if mixed_of(impact) or abs(impact.effect) < _NO_EFFECT:
            return _NEUTRAL
        return _BLUE if impact.effect > 0 else _RED

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=2.0, bottom=0.62, width=2.75)
        # Complete separation has no finite effect, so it stays out of the
        # scale maths and is labelled in words instead of drawn as a bar.
        effects = [i.effect for i in shown if not math.isinf(i.effect)] or [0.0]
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
            if impact.separated:
                ax.annotate('completely separates', xy=(0, y),
                            xytext=(7 if impact.effect > 0 else -7, 0),
                            textcoords='offset points',
                            color=_BLUE if impact.effect > 0 else _RED,
                            fontsize=10.5, fontweight='bold',
                            ha='left' if impact.effect > 0 else 'right',
                            va='center', zorder=6)
            else:
                _bar(ax, 0, impact.effect, y, color_of(impact), thickness=34)
            name = names.get(impact.member_id, '?')
            _row_label(ax, y, f"{name} (mixed)" if mixed_of(impact) else name)
            _column(ax, 1.15, y, format_value(stat, impact.in_wins))
            _column(ax, 2.35, y, format_value(stat, impact.in_losses),
                    color=_TEXT_SECONDARY)

        if mixed:
            neutral = ('mixed / about the same'
                       if any(mixed_of(i) for i in shown) else 'about the same')
            _legend(fig, [(color, label) for color, label in (
                (_BLUE, 'higher in stack wins'), (_RED, 'higher in stack losses'),
                (_NEUTRAL, neutral)) if color in colors],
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
    panel, gap = 0.62, 0.36           # inches: strip height, room for the name
    pitch = panel + gap
    bottom = 0.5                      # date labels under the last strip
    body = bottom + pitch * len(shown) + 0.1
    left, width = 1.0, 4.85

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
            ax.set_xlim(x0 - margin, x1 + margin)
            ax.set_ylim(y_lo, y_hi)
            ax.grid(axis='y', color=_GRID, linewidth=0.8)
            ax.yaxis.set_major_locator(MaxNLocator(nbins=2, min_n_ticks=2))
            decimals = _tick_decimals(ax.get_yticks())
            ax.yaxis.set_major_formatter(
                FuncFormatter(lambda v, _: _tick_label(stat, v, decimals)))
            ax.tick_params(axis='y', labelsize=9)
            ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=6))
            ax.xaxis.set_major_formatter(mdates.DateFormatter('%b %-d'))
            if index == len(shown) - 1:
                ax.spines['bottom'].set_visible(True)
                ax.spines['bottom'].set_color(_AXIS)
            else:
                ax.tick_params(axis='x', labelbottom=False)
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
                    marker='o', markersize=4.5, markeredgecolor=_SURFACE,
                    markeredgewidth=1.0, solid_capstyle='round')
            ax.scatter([xs[-1]], [ys[-1]], s=46, color=line_color,
                       edgecolors=_SURFACE, linewidths=1.6, zorder=5)

            ax.annotate(names.get(trend.member_id, '?'), xy=(0, 1),
                        xycoords='axes fraction', xytext=(0, 5),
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

    return _render(draw, title, subtitle, body_height=body)

# ---------------------------------------------------------------------------
# First-contact formations: counts always visible, gray below evidence gates
# ---------------------------------------------------------------------------

def _render_formations(rows, names, title, subtitle, lurk=False):
    if not rows:
        return None
    shown = rows[:12]
    pitch = 0.74
    bottom = 0.55
    height = len(shown) * pitch

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=2.75, bottom=bottom, width=2.0)
        ax.set_xlim(0, 125)
        ax.axvline(0, color=_AXIS, linewidth=1, zorder=4)
        _column(ax, .80, None, 'wins/rounds', header=True)
        _column(ax, 1.65, None, 'games', header=True)
        _column(ax, 2.55, None, 'other' if lurk else 'coverage', header=True)
        for i, row in enumerate(shown):
            y = len(shown) - 1 - i
            color = _BLUE if row['sufficient'] else _NEUTRAL
            rate = row['rate']
            if rate is not None:
                _bar(ax, 0, rate, y, color, thickness=25)
                _tip_label(ax, rate, y, f"{rate:.0f}%")
            if row['interval']:
                ax.plot(row['interval'], [y, y], color=_TEXT_SECONDARY, linewidth=1, zorder=5)
            label = names.get(row.get('member'), '?') if lurk else row['label']
            # Wrap long occupancy strings; never silently truncate site counts.
            import textwrap
            label = '\n'.join(textwrap.wrap(label, 27))
            detail = f"{row['map']} | {'attack' if lurk else row['side']} | {row['band']}"
            _row_label(ax, y + .12, label, detail)
            _column(ax, .80, y, f"{row['wins']}/{row['rounds']}")
            _column(ax, 1.65, y, str(row['games']), color=_TEXT_SECONDARY)
            if lurk:
                o = row['other']
                comparison = f"{o['rate']:.0f}%" if row['sufficient'] else 'limited'
                _column(ax, 2.55, y, comparison, color=_TEXT_SECONDARY)
                _column(ax, 2.55, y - .25, f"{o['wins']}/{o['rounds']} · {o['games']}g",
                        color=_TEXT_SECONDARY)
            else:
                _column(ax, 2.55, y, f"{row['coverage']:.0%}", color=_TEXT_SECONDARY)
            detail_time = (f"median {row['median_seconds']:.1f}s"
                           if row['median_seconds'] is not None else 'no candidates')
            _column(ax, .85, y - .28,
                    detail_time + ('' if row['sufficient'] else ' · limited data'),
                    color=_TEXT_SECONDARY)
        _legend(fig, [(_BLUE, 'meets evidence gates'), (_NEUTRAL, 'limited data / comparison')],
                bottom=bottom + height + .35)
        fig.text(.04, .025, 'Association only; possible lurk describes separation, not intent.',
                 color=_TEXT_SECONDARY, fontsize=9)

    return _render(draw, title, subtitle, body_height=bottom + height + .75)


def render_setups(rows, title='First-contact formations observed', subtitle=''):
    return _render_formations(rows, {}, title, subtitle)


def render_lurk(rows, names, title='Possible lurk observations', subtitle=''):
    return _render_formations(rows, names, title, subtitle, lurk=True)
