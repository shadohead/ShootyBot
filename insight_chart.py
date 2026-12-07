"""Charts for the ``/shootyinsights`` views.

One renderer per view, all sharing the trend chart's dark style. Each returns a
PNG ``BytesIO`` or ``None`` (nothing to plot, or matplotlib unavailable), and
is blocking - run it in an executor.

Colour carries meaning, not decoration: blue/red is the diverging pair for
"higher in wins" / "higher in losses", and a single blue is used wherever bars
only show magnitude.
"""

import io
import logging
from typing import Callable, List, Optional, Sequence

from insights import Factor, Group, Level, Relationship, Warmup
from trend_chart import _AXIS, _GRID, _SURFACE, _TEXT, _TEXT_SECONDARY
from trends import STATS, Stat, format_value

logger = logging.getLogger(__name__)

_BLUE = '#338ced'
_RED = '#eb6263'
_ORANGE = '#e76624'
_MUTED = '#5c6470'

MAX_FACTORS = 12
MAX_GROUPS = 12


def _render(draw: Callable, title: str, subtitle: str, figsize=(8, 4.5),
            top: float = 0.80) -> Optional[io.BytesIO]:
    """Shared figure scaffolding: lazy matplotlib import, header, PNG export."""
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except Exception as e:  # pragma: no cover - depends on the host env
        logger.info("Insight chart skipped (matplotlib unavailable): %s", e)
        return None

    fig = None
    try:
        fig = plt.figure(figsize=figsize, dpi=150)
        fig.patch.set_facecolor(_SURFACE)
        draw(fig, plt)
        height = figsize[1]
        fig.text(0.04, 1 - 0.2 / height, title, color=_TEXT, fontsize=17,
                 fontweight='bold', ha='left', va='top')
        if subtitle:
            fig.text(0.04, 1 - 0.56 / height, subtitle, color=_TEXT_SECONDARY,
                     fontsize=11, ha='left', va='top')
        buf = io.BytesIO()
        fig.savefig(buf, format='png', facecolor=_SURFACE)
        buf.seek(0)
        return buf
    except Exception as e:
        logger.warning("Failed to render insight chart: %s", e)
        return None
    finally:
        if fig is not None:
            try:
                plt.close(fig)
            except Exception:
                pass


def _style_axes(ax, grid_axis: Optional[str] = 'y', bottom_spine: bool = True) -> None:
    ax.set_facecolor(_SURFACE)
    ax.tick_params(colors=_TEXT_SECONDARY, labelsize=11, length=0, pad=7)
    for name, spine in ax.spines.items():
        spine.set_visible(bottom_spine and name == 'bottom')
        spine.set_color(_AXIS)
    if grid_axis:
        ax.grid(axis=grid_axis, color=_GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def _top(height: float, header_inches: float = 1.05) -> float:
    return 1 - header_inches / height


# ---------------------------------------------------------------------------
# Win factors: diverging bars
# ---------------------------------------------------------------------------

def render_factors(factors: Sequence[Factor], title: str,
                   subtitle: str = '') -> Optional[io.BytesIO]:
    shown = list(factors[:MAX_FACTORS])
    if not shown:
        return None
    height = 1.75 + 0.42 * len(shown)

    def draw(fig, plt):
        ax = fig.add_axes([0.27, 0.62 / height, 0.36, 1 - (1.2 + 0.62) / height])
        _style_axes(ax, grid_axis='x', bottom_spine=False)
        ys = list(range(len(shown)))[::-1]  # strongest at the top
        limit = max(abs(f.effect) for f in shown) * 1.12 or 1
        for y, f in zip(ys, shown):
            ax.barh(y, f.effect, height=0.62, color=_BLUE if f.effect >= 0 else _RED,
                    zorder=3)
            stat = STATS[f.stat]
            # The actual levels sit in their own column so they stay readable
            # whichever way the bar points.
            ax.annotate(
                f"{format_value(stat, f.in_wins)} in wins  ·  "
                f"{format_value(stat, f.in_losses)} in losses",
                xy=(1.06, y), xycoords=('axes fraction', 'data'),
                color=_TEXT, fontsize=10.5, ha='left', va='center')
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        ax.set_xlim(-limit, limit)
        ax.set_ylim(-0.6, len(shown) - 0.4)
        ax.set_yticks(ys)
        ax.set_yticklabels([STATS[f.stat].label for f in shown], color=_TEXT, fontsize=11)
        ax.set_xticks([-limit * 0.62, limit * 0.62])
        ax.set_xticklabels(['higher in losses', 'higher in wins'],
                           color=_TEXT_SECONDARY, fontsize=10)

    return _render(draw, title, subtitle, figsize=(8, height))


# ---------------------------------------------------------------------------
# Win rate by level: three bars against the overall rate
# ---------------------------------------------------------------------------

def render_levels(levels: Sequence[Level], stat_key: str, title: str,
                  subtitle: str = '') -> Optional[io.BytesIO]:
    if not levels:
        return None
    stat = STATS[stat_key]
    games = sum(level.games for level in levels)
    overall = sum(level.wins for level in levels) / games * 100

    def draw(fig, plt):
        ax = fig.add_axes([0.09, 0.2, 0.8, _top(4.5) - 0.2])
        _style_axes(ax)
        xs = range(len(levels))
        ax.bar(xs, [level.win_rate for level in levels], width=0.56, color=_BLUE, zorder=3)
        for x, level in zip(xs, levels):
            ax.annotate(f"{level.win_rate:.0f}%", xy=(x, level.win_rate), xytext=(0, 6),
                        textcoords='offset points', color=_TEXT, fontsize=13,
                        fontweight='bold', ha='center', va='bottom')
        ax.axhline(overall, color=_TEXT_SECONDARY, linewidth=1.2, linestyle=(0, (4, 4)),
                   zorder=4)
        # Outside the plot, so it can never sit on top of a bar or its label.
        ax.annotate(f"overall\n{overall:.0f}%", xy=(1.0, overall),
                    xycoords=('axes fraction', 'data'), xytext=(7, 0),
                    textcoords='offset points', color=_TEXT_SECONDARY,
                    fontsize=10, ha='left', va='center', linespacing=1.3)
        ax.set_xticks(list(xs))
        ax.set_xticklabels(
            [f"{level.label}\n{format_value(stat, level.low)} to "
             f"{format_value(stat, level.high)}\n{level.games} games" for level in levels],
            color=_TEXT, fontsize=10.5, linespacing=1.5)
        ax.set_xlim(-0.6, len(levels) - 0.4)
        ax.set_ylim(0, max(100.0 if max(level.win_rate for level in levels) > 82 else 0,
                           max(level.win_rate for level in levels) * 1.22, overall * 1.22))
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:.0f}%"))
        ax.set_ylabel("Win rate", color=_TEXT_SECONDARY, fontsize=10, labelpad=8)

    return _render(draw, title, subtitle)


# ---------------------------------------------------------------------------
# Relationship: scatter with a fitted line
# ---------------------------------------------------------------------------

def _axis_formatter(plt, stat: Stat):
    def fmt(value, _):
        body = f"{value:+g}" if stat.signed and value else f"{value:g}"
        return f"{body}{stat.unit}"
    return plt.FuncFormatter(fmt)


def render_relationship(rel: Relationship, x_stat: str, y_stat: str, x_label: str,
                        y_label: str, title: str, subtitle: str = '') -> Optional[io.BytesIO]:
    if not rel.points:
        return None
    sx, sy = STATS[x_stat], STATS[y_stat]

    def draw(fig, plt):
        ax = fig.add_axes([0.105, 0.155, 0.87, _top(4.8) - 0.155])
        _style_axes(ax, grid_axis='both')
        xs = [p[0] for p in rel.points]
        ys = [p[1] for p in rel.points]
        # Many points overlap: shrink and fade them so density stays readable.
        dense = len(xs) > 60
        ax.scatter(xs, ys, s=34 if dense else 58, color=_BLUE,
                   alpha=0.55 if dense else 0.8, edgecolors=_SURFACE,
                   linewidths=1.0 if dense else 1.4, zorder=3)
        x_pad = (max(xs) - min(xs)) * 0.08 or max(abs(max(xs)) * 0.1, 1.0)
        y_pad = (max(ys) - min(ys)) * 0.12 or max(abs(max(ys)) * 0.1, 1.0)
        ax.set_xlim(min(xs) - x_pad, max(xs) + x_pad)
        ax.set_ylim(min(ys) - y_pad, max(ys) + y_pad)
        if rel.slope is not None:
            x0, x1 = min(xs), max(xs)
            ax.plot([x0, x1], [rel.slope * x0 + rel.intercept, rel.slope * x1 + rel.intercept],
                    color=_ORANGE, linewidth=2.4, solid_capstyle='round', zorder=4)
        ax.xaxis.set_major_formatter(_axis_formatter(plt, sx))
        ax.yaxis.set_major_formatter(_axis_formatter(plt, sy))
        ax.xaxis.set_major_locator(plt.MaxNLocator(nbins=7))
        ax.yaxis.set_major_locator(plt.MaxNLocator(nbins=6))
        ax.set_xlabel(x_label, color=_TEXT, fontsize=11, labelpad=9)
        ax.set_ylabel(y_label, color=_TEXT, fontsize=11, labelpad=9)

    return _render(draw, title, subtitle, figsize=(8, 4.8))


# ---------------------------------------------------------------------------
# Warm-up effect: one small panel per stat (each has its own scale)
# ---------------------------------------------------------------------------

def render_warmup(warmup: Warmup, title: str, subtitle: str = '') -> Optional[io.BytesIO]:
    metrics = [m for m in warmup.metrics if m.warm is not None and m.cold is not None]
    if not metrics:
        return None

    def draw(fig, plt):
        n = len(metrics)
        left, right, gap = 0.045, 0.975, 0.03
        width = (right - left - gap * (n - 1)) / n
        for i, metric in enumerate(metrics):
            stat = STATS[metric.stat]
            ax = fig.add_axes([left + i * (width + gap), 0.2, width, _top(4.5, 1.45) - 0.2])
            _style_axes(ax, grid_axis=None)
            values = [metric.warm, metric.cold]
            ax.bar([0, 1], values, width=0.66, color=[_ORANGE, _MUTED], zorder=3)
            top = max(values) or 1
            for x, value in enumerate(values):
                ax.annotate(format_value(stat, value), xy=(x, max(value, 0)), xytext=(0, 5),
                            textcoords='offset points', color=_TEXT, fontsize=10.5,
                            fontweight='bold', ha='center', va='bottom')
            ax.set_ylim(min(0, min(values) * 1.25), top * 1.22)
            ax.set_xlim(-0.62, 1.62)
            ax.set_xticks([0, 1])
            ax.set_xticklabels(['Warm', 'Cold'], color=_TEXT_SECONDARY, fontsize=10.5)
            ax.set_yticks([])
            ax.set_title(stat.label, color=_TEXT, fontsize=11.5, pad=12)

    return _render(draw, title, subtitle)


# ---------------------------------------------------------------------------
# Breakdown: horizontal bars against the overall level
# ---------------------------------------------------------------------------

def render_breakdown(groups: Sequence[Group], stat_key: str, overall: Optional[float],
                     title: str, subtitle: str = '',
                     ordered: bool = False) -> Optional[io.BytesIO]:
    shown: List[Group] = [g for g in groups if g.value is not None][:MAX_GROUPS]
    if not shown:
        return None
    stat = STATS[stat_key]
    height = 1.8 + 0.44 * len(shown)

    def draw(fig, plt):
        ax = fig.add_axes([0.2, 0.3 / height, 0.5, 1 - (1.45 + 0.3) / height])
        _style_axes(ax, grid_axis='x', bottom_spine=False)
        ys = list(range(len(shown)))[::-1]
        values = [g.value for g in shown]
        lo = min(values + [0, overall or 0])
        hi = max(values + [0, overall or 0])
        span = (hi - lo) or 1
        ax.barh(ys, values, height=0.62, color=_BLUE, zorder=3)
        for y, group in zip(ys, shown):
            ax.annotate(
                f"{format_value(stat, group.value)}  ·  {group.games} "
                f"game{'s' if group.games != 1 else ''}",
                xy=(1.04, y), xycoords=('axes fraction', 'data'),
                color=_TEXT, fontsize=10.5, ha='left', va='center')
        if overall is not None:
            ax.axvline(overall, color=_TEXT_SECONDARY, linewidth=1.2,
                       linestyle=(0, (4, 4)), zorder=4)
            ax.annotate(f"overall {format_value(stat, overall)}",
                        xy=(overall, 1.0), xycoords=('data', 'axes fraction'),
                        xytext=(0, 4), textcoords='offset points',
                        color=_TEXT_SECONDARY, fontsize=10, ha='center', va='bottom')
        if lo < 0:
            ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        ax.set_xlim(lo - (span * 0.04 if lo < 0 else 0), hi + span * 0.04)
        ax.set_ylim(-0.6, len(shown) - 0.4)
        ax.set_yticks(ys)
        ax.set_yticklabels([g.label for g in shown], color=_TEXT, fontsize=11)
        ax.set_xticks([])

    return _render(draw, title, subtitle, figsize=(8, height))
