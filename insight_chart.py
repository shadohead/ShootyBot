"""Charts for the ``/shootyinsights`` views.

One renderer per view, all sharing the trend chart's dark style. Each returns a
PNG ``BytesIO`` or ``None`` (nothing to plot, or matplotlib unavailable), and
is blocking - run it in an executor.

The charts are built to be read in a few seconds on a phone:

* **The title is the finding** ("You win more often after a warm-up"), not a
  description of the axes. The caller writes it; the subtitle carries who,
  which mode, which range and how many games.
* **Every bar chart is the same list**: a name on the left, a thin bar, the
  value at the bar's tip, supporting numbers in aligned columns. Nothing has
  to be read off an axis.
* **Colour means something or is absent.** Blue is the thing being measured,
  gray is context (the comparison, or too few games to trust), and blue/red
  is reserved for the two directions of "higher in wins" / "higher in losses".
  Green and red text mark a change as good or bad and always come with an
  arrow and a signed number, never colour alone.
"""

import io
import logging
import math
import textwrap
from typing import Callable, List, Optional, Sequence, Tuple

from insights import Factor, Group, Level, Relationship, Warmup, MIN_WARMUP_GAMES
from trend_chart import _AXIS, _GRID, _SURFACE, _TEXT, _TEXT_SECONDARY
from trends import STATS, Stat, format_value

logger = logging.getLogger(__name__)

_BLUE = '#338ced'
_RED = '#eb6263'
_ORANGE = '#e76624'
_NEUTRAL = '#6b7380'        # context: comparisons and low-confidence bars
_GOOD = '#53c556'           # delta text only, always with an arrow
_BAD = '#eb6263'

MAX_FACTORS = 10
MAX_GROUPS = 12

_WIDTH = 8.0                # inches; 1200 px at the export dpi
_DPI = 150
_TITLE_WRAP = 52            # most characters that fit on a title line
_BAR_RADIUS = 8             # px: rounded data end, square at the baseline
# Standardised wins-vs-losses gaps (see insights.effect_label): below the
# first there is no real difference, from the second the gap is big.
_NO_EFFECT, _BIG_EFFECT = 0.2, 0.8


# ---------------------------------------------------------------------------
# Scaffolding
# ---------------------------------------------------------------------------

def _render(draw: Callable, title: str, subtitle: str,
            body_height: float) -> Optional[io.BytesIO]:
    """Shared figure scaffolding: lazy matplotlib import, header, PNG export.

    ``draw(fig, plt)`` lays the chart out in the bottom ``body_height`` inches
    of the figure; the header above it grows with the wrapped title.
    """
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except Exception as e:  # pragma: no cover - depends on the host env
        logger.info("Insight chart skipped (matplotlib unavailable): %s", e)
        return None

    lines = _wrap_title(title)
    header = 0.42 + 0.33 * len(lines) + (0.42 if subtitle else 0.12)
    height = header + body_height
    fig = None
    try:
        fig = plt.figure(figsize=(_WIDTH, height), dpi=_DPI)
        fig.patch.set_facecolor(_SURFACE)
        draw(fig, plt)
        fig.text(0.04, 1 - 0.22 / height, '\n'.join(lines), color=_TEXT, fontsize=17,
                 fontweight='bold', ha='left', va='top', linespacing=1.25)
        if subtitle:
            fig.text(0.04, 1 - (0.3 + 0.33 * len(lines)) / height, subtitle,
                     color=_TEXT_SECONDARY, fontsize=11, ha='left', va='top')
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


def _wrap_title(title: str) -> List[str]:
    """Wrap onto as few lines as fit, then even them out so the last line is
    never a lone word."""
    lines = textwrap.wrap(title, _TITLE_WRAP) or ['']
    for width in range(max(map(len, lines)), 0, -1):
        tighter = textwrap.wrap(title, width)
        if len(tighter) > len(lines):
            break
        lines = tighter
    return lines


def _axes(fig, left: float, bottom: float, width: float, height: float):
    """Add axes positioned in inches from the figure's bottom-left corner."""
    fig_width, fig_height = fig.get_size_inches()
    ax = fig.add_axes([left / fig_width, bottom / fig_height,
                       width / fig_width, height / fig_height])
    ax.set_facecolor(_SURFACE)
    ax.tick_params(colors=_TEXT_SECONDARY, labelsize=11, length=0, pad=7)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_axisbelow(True)
    return ax


def _row_axes(fig, rows: int, pitch: float, left: float, bottom: float, width: float):
    """Axes for a list of horizontal bars: row ``i`` (from the top) sits at
    y = rows - 1 - i, with no ticks of its own."""
    ax = _axes(fig, left, bottom, width, rows * pitch)
    ax.set_ylim(-0.5, rows - 0.5)
    ax.set_xticks([])
    ax.set_yticks([])
    return ax


def _bar(ax, base: float, value: float, center: float, color: str,
         thickness: float, zorder: float = 3) -> None:
    """A horizontal bar from ``base`` to ``value`` at y = ``center``, ``thickness``
    px thick, rounded at the data end and square at the baseline.

    Drawn in pixels so the corner radius is the same on every bar whatever the
    axis scale; call it after the axis limits are final.
    """
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path
    from matplotlib.transforms import IdentityTransform

    (x0, y), (x1, _) = ax.transData.transform([(base, center), (value, center)])
    if x0 == x1:
        return
    half = thickness / 2
    direction = 1 if x1 > x0 else -1
    radius = min(_BAR_RADIUS, abs(x1 - x0), half)
    inner = x1 - direction * radius
    path = Path(
        [(x0, y - half), (inner, y - half), (x1, y - half), (x1, y - half + radius),
         (x1, y + half - radius), (x1, y + half), (inner, y + half), (x0, y + half),
         (x0, y - half)],
        [Path.MOVETO, Path.LINETO, Path.CURVE3, Path.CURVE3,
         Path.LINETO, Path.CURVE3, Path.CURVE3, Path.LINETO, Path.CLOSEPOLY])
    ax.add_patch(PathPatch(path, facecolor=color, edgecolor='none',
                           transform=IdentityTransform(), clip_on=False, zorder=zorder))


def _row_label(ax, y: float, text: str, detail: str = '') -> None:
    """Name of a row, right-aligned against the bars; ``detail`` goes under it."""
    ax.annotate(text, xy=(0, y), xycoords=('axes fraction', 'data'),
                xytext=(-12, 9 if detail else 0), textcoords='offset points',
                color=_TEXT, fontsize=11.5, ha='right', va='center')
    if detail:
        ax.annotate(detail, xy=(0, y), xycoords=('axes fraction', 'data'),
                    xytext=(-12, -9), textcoords='offset points',
                    color=_TEXT_SECONDARY, fontsize=10, ha='right', va='center')


def _tip_label(ax, value: float, y: float, text: str, bold: bool = True) -> None:
    """The value at the end of a bar, on the far side from the baseline."""
    left = value < 0
    ax.annotate(text, xy=(value, y), xytext=(-7 if left else 7, 0),
                textcoords='offset points', color=_TEXT, fontsize=11.5,
                fontweight='bold' if bold else 'normal',
                ha='right' if left else 'left', va='center', zorder=6,
                # Keeps a reference line from striking through the number.
                bbox=dict(facecolor=_SURFACE, edgecolor='none', pad=1.5))



# A change smaller than this share of the value it is compared against is
# drawn gray with no arrow: within a few percent is noise, and an arrow in
# red or green would read as a verdict.
NOTABLE_CHANGE = 0.05


def delta_cell(stat: Stat, delta: Optional[float],
               reference: Optional[float]) -> Tuple[str, str]:
    """Text and colour for a signed change against ``reference``.

    Green or red, always with an arrow and a sign, only when the change is
    notable (see ``NOTABLE_CHANGE``); a smaller change keeps its signed
    number in gray, and one that rounds to nothing reads "same".
    """
    if delta is None:
        return '-', _TEXT_SECONDARY
    if round(delta, stat.decimals) == 0:
        return 'same', _TEXT_SECONDARY
    text = format_value(stat, delta, delta=True)
    scale = abs(reference) if reference else 0.0
    if scale and abs(delta) < scale * NOTABLE_CHANGE:
        return text, _TEXT_SECONDARY
    better = (delta > 0) == stat.higher_is_better
    return f"{'▲' if delta > 0 else '▼'} {text}", _GOOD if better else _BAD


def _column(ax, inches: float, y: Optional[float], text: str, header: bool = False,
            color: str = _TEXT) -> None:
    """Right-aligned text in a column ``inches`` to the right of the bars; a
    ``header`` sits above the top row."""
    if header:
        ax.annotate(text, xy=(1, 1), xycoords='axes fraction',
                    xytext=(inches * 72, 6), textcoords='offset points',
                    color=_TEXT_SECONDARY, fontsize=10, ha='right', va='bottom')
    else:
        ax.annotate(text, xy=(1, y), xycoords=('axes fraction', 'data'),
                    xytext=(inches * 72, 0), textcoords='offset points',
                    color=color, fontsize=11.5, ha='right', va='center')


def _legend(fig, entries: Sequence[Tuple[str, str]], bottom: float,
            left: float = 0.32) -> None:
    """A one-line colour key, ``bottom`` inches above the figure's bottom edge."""
    from matplotlib.patches import Patch
    fig_width, fig_height = fig.get_size_inches()
    fig.legend(handles=[Patch(facecolor=color, edgecolor='none', label=label)
                        for color, label in entries],
               loc='lower left', bbox_to_anchor=(left / fig_width, bottom / fig_height),
               ncol=len(entries), frameon=False, fontsize=10.5,
               labelcolor=_TEXT_SECONDARY, handlelength=0.9, handleheight=0.9,
               handletextpad=0.5, columnspacing=1.8, borderaxespad=0)


def _reference_line(ax, x: float, text: str) -> None:
    """A vertical "this is your overall level" line, named above the rows."""
    ax.axvline(x, color=_TEXT_SECONDARY, linewidth=1, zorder=4)
    ax.annotate(text, xy=(x, 1), xycoords=('data', 'axes fraction'),
                xytext=(0, 6), textcoords='offset points',
                color=_TEXT_SECONDARY, fontsize=10, ha='center', va='bottom')


# ---------------------------------------------------------------------------
# Win factors: ranked bars of how far apart wins and losses are
# ---------------------------------------------------------------------------

def render_factors(factors: Sequence[Factor], title: str,
                   subtitle: str = '') -> Optional[io.BytesIO]:
    shown = list(factors[:MAX_FACTORS])
    if not shown:
        return None
    pitch = 0.44
    rows_height = len(shown) * pitch

    def color_of(factor: Factor) -> str:
        # A mixed factor's pooled columns point the other way, so it gets no
        # directional colour: gray, with the row labelled "(mixed)".
        if factor.mixed or abs(factor.effect) < _NO_EFFECT:
            return _NEUTRAL
        return _BLUE if factor.effect > 0 else _RED

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=2.25, bottom=0.62, width=2.75)
        # Complete separation has no finite effect, so it stays out of the
        # scale maths and is labelled in words instead of drawn as a bar.
        effects = [f.effect for f in shown if not math.isinf(f.effect)] or [0.0]
        # Always reach the "big gap" mark, so a bar can be read against it.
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
        ax.annotate("longer bar = bigger gap between wins and losses",
                    xy=(0.5, 0), xycoords='axes fraction', xytext=(0, -9),
                    textcoords='offset points', color=_TEXT_SECONDARY, fontsize=10,
                    ha='center', va='top')

        _column(ax, 1.15, None, 'in wins', header=True)
        _column(ax, 2.35, None, 'in losses', header=True)
        for i, factor in enumerate(shown):
            y = len(shown) - 1 - i
            stat = STATS[factor.stat]
            if factor.separated:
                ax.annotate('completely separates', xy=(0, y),
                            xytext=(7 if factor.effect > 0 else -7, 0),
                            textcoords='offset points',
                            color=_BLUE if factor.effect > 0 else _RED,
                            fontsize=10.5, fontweight='bold',
                            ha='left' if factor.effect > 0 else 'right',
                            va='center', zorder=6)
            else:
                _bar(ax, 0, factor.effect, y, color_of(factor), thickness=34)
            _row_label(ax, y, f"{stat.label} (mixed)" if factor.mixed
                       else stat.label)
            _column(ax, 1.15, y, format_value(stat, factor.in_wins))
            _column(ax, 2.35, y, format_value(stat, factor.in_losses),
                    color=_TEXT_SECONDARY)

        if mixed:
            neutral = ('mixed / about the same'
                       if any(f.mixed for f in shown) else 'about the same')
            _legend(fig, [(color, label) for color, label in (
                (_BLUE, 'higher when you win'), (_RED, 'higher when you lose'),
                (_NEUTRAL, neutral)) if color in colors],
                bottom=0.62 + rows_height + 0.42)

    # One colour needs no key when it is the expected one: the title says it.
    colors = {color_of(f) for f in shown}
    mixed = colors != {_BLUE}
    return _render(draw, title, subtitle,
                   body_height=0.62 + rows_height + (0.78 if mixed else 0.42))


# ---------------------------------------------------------------------------
# Win rate by level: three rows against the overall rate
# ---------------------------------------------------------------------------

def render_levels(levels: Sequence[Level], stat_key: str, title: str,
                  subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """``min_games``: levels with fewer games are drawn gray, as too few to trust."""
    if not levels:
        return None
    stat = STATS[stat_key]
    games = sum(level.games for level in levels)
    overall = sum(level.wins for level in levels) / games * 100
    pitch = 0.68
    rows_height = len(levels) * pitch
    thin = [level for level in levels if level.games < min_games]

    def draw(fig, plt):
        ax = _row_axes(fig, len(levels), pitch, left=3.0, bottom=0.3, width=4.0)
        ax.set_xlim(0, max([level.win_rate for level in levels] + [overall, 1]) * 1.16)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        _reference_line(ax, overall, f"overall {overall:.0f}%")
        for i, level in enumerate(levels):
            y = len(levels) - 1 - i
            _bar(ax, 0, level.win_rate, y,
                 _NEUTRAL if level in thin else _BLUE, thickness=40)
            _tip_label(ax, level.win_rate, y, f"{level.win_rate:.0f}% won")
            _row_label(ax, y, f"{level.label} {stat.label}",
                       f"{format_value(stat, level.low)} to {format_value(stat, level.high)}"
                       f"  ·  {level.games} game{'s' if level.games != 1 else ''}")
        if thin:
            _legend(fig, [(_BLUE, f"{min_games} or more games"),
                          (_NEUTRAL, f"under {min_games} games: too few to trust")],
                    bottom=0.3 + rows_height + 0.42)

    return _render(draw, title, subtitle,
                   body_height=0.3 + rows_height + (0.78 if thin else 0.4))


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
        ax = _axes(fig, 1.0, 0.78, 6.7, 3.0)
        ax.grid(color=_GRID, linewidth=1)
        ax.spines['bottom'].set_visible(True)
        ax.spines['bottom'].set_color(_AXIS)
        xs = [p[0] for p in rel.points]
        ys = [p[1] for p in rel.points]
        # Many points overlap: shrink and fade them so density stays readable.
        dense = len(xs) > 60
        ax.scatter(xs, ys, s=44 if dense else 84, color=_BLUE,
                   alpha=0.6 if dense else 0.9, edgecolors=_SURFACE,
                   linewidths=1.2 if dense else 2, zorder=3)
        x_pad = (max(xs) - min(xs)) * 0.08 or max(abs(max(xs)) * 0.1, 1.0)
        y_pad = (max(ys) - min(ys)) * 0.14 or max(abs(max(ys)) * 0.1, 1.0)
        ax.set_xlim(min(xs) - x_pad, max(xs) + x_pad)
        ax.set_ylim(min(ys) - y_pad, max(ys) + y_pad)
        if rel.slope is not None:
            # A flat-ish cloud gets a gray line: orange would promise a trend.
            real = rel.r is not None and abs(rel.r) >= 0.2
            x0, x1 = min(xs), max(xs)
            y0, y1 = rel.slope * x0 + rel.intercept, rel.slope * x1 + rel.intercept
            ax.plot([x0, x1], [y0, y1], color=_ORANGE if real else _NEUTRAL,
                    linewidth=2.6, solid_capstyle='round', zorder=4)
            ax.annotate('trend' if real else 'no clear trend', xy=(x1, y1),
                        xytext=(0, 9), textcoords='offset points', color=_TEXT,
                        fontsize=10.5, ha='right', va='bottom', zorder=5,
                        bbox=dict(facecolor=_SURFACE, edgecolor='none', pad=1.5, alpha=0.85))
        ax.xaxis.set_major_formatter(_axis_formatter(plt, sx))
        ax.yaxis.set_major_formatter(_axis_formatter(plt, sy))
        ax.xaxis.set_major_locator(plt.MaxNLocator(nbins=6))
        ax.yaxis.set_major_locator(plt.MaxNLocator(nbins=5))
        ax.set_xlabel(f"{x_label}  →", color=_TEXT, fontsize=11.5, labelpad=9)
        ax.set_ylabel(f"{y_label}  →", color=_TEXT, fontsize=11.5, labelpad=9)

    return _render(draw, title, subtitle, body_height=3.95)


# ---------------------------------------------------------------------------
# Warm-up effect: a warm and a cold bar per stat, and the difference
# ---------------------------------------------------------------------------

def render_warmup(warmup: Warmup, title: str, subtitle: str = '') -> Optional[io.BytesIO]:
    metrics = [m for m in warmup.metrics if m.warm is not None and m.cold is not None
               and min(m.warm_games, m.cold_games) >= MIN_WARMUP_GAMES]
    if not metrics:
        return None
    pitch = 0.8
    rows_height = len(metrics) * pitch

    def draw(fig, plt):
        ax = _row_axes(fig, len(metrics), pitch, left=1.75, bottom=0.65, width=3.6)
        # Each stat has its own unit, so each row is scaled to its own larger
        # bar: lengths compare warm with cold, never one stat with another.
        ax.set_xlim(0, 1.2)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        _column(ax, 0.95, None, 'eligible games', header=True)
        _column(ax, 2.25, None, 'difference', header=True)
        for i, metric in enumerate(metrics):
            y = len(metrics) - 1 - i
            stat = STATS[metric.stat]
            scale = max(metric.warm, metric.cold) or 1
            for value, offset, color in ((metric.warm, 0.2, _BLUE),
                                         (metric.cold, -0.2, _NEUTRAL)):
                _bar(ax, 0, max(value, 0) / scale, y + offset, color, thickness=30)
                _tip_label(ax, max(value, 0) / scale, y + offset,
                           format_value(stat, value), bold=color == _BLUE)
            _row_label(ax, y, stat.label)
            text, color = delta_cell(stat, metric.warm - metric.cold, metric.cold)
            _column(ax, 0.95, y, f'{metric.warm_games} / {metric.cold_games}')
            _column(ax, 2.25, y, text, color=color)
        _legend(fig, [(_BLUE, 'warm-up'), (_NEUTRAL, 'no recorded warm-up')],
                bottom=0.65 + rows_height + 0.4)

        fig.text(0.04, 0.13 / fig.get_figheight(),
                 'Start-to-start within 2 hours. Bars scaled per stat: compare within each row.\n'
                 f'Eligible games shown as warm-up / no warm-up; minimum {MIN_WARMUP_GAMES} each.',
                 color=_TEXT_SECONDARY, fontsize=9.5, ha='left', va='bottom')
    return _render(draw, title, subtitle, body_height=0.65 + rows_height + 0.75)


# ---------------------------------------------------------------------------
# Breakdown: one row per group against the overall level
# ---------------------------------------------------------------------------

def render_breakdown(groups: Sequence[Group], stat_key: str, overall: Optional[float],
                     title: str, subtitle: str = '',
                     min_games: int = 1) -> Optional[io.BytesIO]:
    """``min_games``: groups with fewer games are drawn gray, as too few to trust."""
    shown: List[Group] = [g for g in groups if g.value is not None][:MAX_GROUPS]
    if not shown:
        return None
    stat = STATS[stat_key]
    pitch = 0.44
    rows_height = len(shown) * pitch
    thin = [g for g in shown if g.games < min_games]

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=1.9, bottom=0.25, width=4.2)
        values = [g.value for g in shown]
        lo = min(values + [0, overall or 0])
        hi = max(values + [0, overall or 0])
        span = (hi - lo) or 1
        # Room for the value printed past each bar's tip.
        ax.set_xlim(lo - (span * 0.2 if lo < 0 else 0), hi + span * 0.2)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        if overall is not None:
            _reference_line(ax, overall, f"overall {format_value(stat, overall)}")
        _column(ax, 1.55, None, 'games', header=True)
        for i, group in enumerate(shown):
            y = len(shown) - 1 - i
            _bar(ax, 0, group.value, y, _NEUTRAL if group in thin else _BLUE, thickness=34)
            _tip_label(ax, group.value, y, format_value(stat, group.value))
            _row_label(ax, y, group.label)
            _column(ax, 1.55, y, str(group.games), color=_TEXT_SECONDARY)
        if thin:
            _legend(fig, [(_BLUE, f"{min_games} or more games"),
                          (_NEUTRAL, f"under {min_games} games: too few to trust")],
                    bottom=0.25 + rows_height + 0.42)

    return _render(draw, title, subtitle,
                   body_height=0.25 + rows_height + (0.78 if thin else 0.42))
