"""Charts for the insights views.

One renderer per view, all in the look of the match card (``palette``). Each returns a
PNG ``BytesIO`` or ``None`` (nothing to plot, or matplotlib unavailable), and
is blocking - run it in an executor.

The charts are built to be read in a few seconds on a phone:

* **The title is the finding** ("You win more often after a warm-up"), not a
  description of the axes. The caller writes it; the subtitle carries who,
  which mode, which range and how many games.
* **Every bar chart is the same list**: a card for each row with a name on the
  left, a thin bar, the value at the bar's tip, supporting numbers in aligned
  columns. Nothing has to be read off an axis.
* **Nothing needs a legend.** What a bar is stands next to it, and a row that
  says little because of too few games is gray as a whole, with their number.
* **Colour means something or is absent.** Blue is the thing being measured,
  gray is context, and blue/red is reserved for the two directions of "higher
  in wins" / "higher in losses". Green and red text mark a change as good or
  bad and always come with an arrow and a signed number, never colour alone.
"""

import io
import logging
import math
import textwrap
from typing import Callable, Collection, List, NamedTuple, Optional, Sequence, Tuple

import palette
from insights import Factor, Group, Level, Relationship, Warmup, MIN_WARMUP_GAMES
from palette import css, lighter
from trend_chart import _AXIS, _GRID, _SIDE, _SURFACE, _TEXT, _TEXT_SECONDARY
from trends import STATS, Stat, format_value

logger = logging.getLogger(__name__)

_CARD, _BLUE, _RED = map(css, (palette.CARD, palette.US, palette.BAD))
_NEUTRAL = css(palette.OTHER)   # context: comparisons and low-confidence bars
_GOOD, _BAD = (css(lighter(c)) for c in (palette.GOOD, palette.BAD))    # words on a card

MAX_FACTORS = 10
MAX_GROUPS = 12

_WIDTH = 8.0                # inches; 1200 px at the export dpi
_DPI = 150
_TITLE_WRAP = 52            # most characters that fit on a title line
_GAP, _CUT = 0.055, 0.12    # inches: between two cards, and off their lower right corner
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
        fig.text(_SIDE / _WIDTH, 1 - 0.22 / height, '\n'.join(lines), color=_TEXT, fontsize=17,
                 fontweight='bold', ha='left', va='top', linespacing=1.25)
        if subtitle:
            fig.text(_SIDE / _WIDTH, 1 - (0.3 + 0.33 * len(lines)) / height, subtitle,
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
    ax.set_facecolor('none')
    ax.tick_params(colors=_TEXT_SECONDARY, labelsize=11, length=0, pad=7)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_axisbelow(True)
    return ax


def _card(ax, bottom: float, top: float) -> None:
    """What a row stands on, from ``bottom`` to ``top`` inches above the figure's edge."""
    from matplotlib.patches import Polygon
    end = _WIDTH - _SIDE
    ax.add_patch(Polygon(
        [(_SIDE, top), (end, top), (end, bottom + _CUT), (end - _CUT, bottom), (_SIDE, bottom)],
        facecolor=_CARD, transform=ax.figure.dpi_scale_trans, clip_on=False, zorder=0))


def _row_axes(fig, rows: int, pitch: float, left: float, bottom: float, width: float,
              headings: Collection[int] = ()):
    """Axes for a list of horizontal bars: row ``i`` (from the top) sits at
    y = rows - 1 - i on a card of its own, unless it is one of the ``headings``."""
    ax = _axes(fig, left, bottom, width, rows * pitch)
    ax.set_ylim(-0.5, rows - 0.5)
    ax.set_xticks([])
    ax.set_yticks([])
    for i in set(range(rows)) - set(headings):
        low = bottom + (rows - 1 - i) * pitch
        _card(ax, low + _GAP / 2, low + pitch - _GAP / 2)
    return ax


def _bar(ax, base: float, value: float, center: float, color: str,
         thickness: float, zorder: float = 3) -> None:
    """A horizontal bar from ``base`` to ``value`` at y = ``center``, ``thickness`` px thick."""
    (_, low), (_, high) = ax.transData.transform([(0, 0), (0, 1)])
    ax.barh(center, value - base, left=base, height=thickness / (high - low), color=color,
            zorder=zorder)


def _row_label(ax, y: float, text: str, detail: str = '', color: str = _TEXT) -> None:
    """Name of a row at the start of its card, smaller when there is no room for
    it; ``detail`` goes under it."""
    start = ax.get_position().x0 * _WIDTH * 72
    x = (_SIDE + 0.13) * 72 - start
    for words, size, ink, up in ((text, 11.5, color, 9 if detail else 0),
                                 (detail, 10, _TEXT_SECONDARY, -9)):
        if words:
            drawn = ax.annotate(words, xy=(0, y), xycoords=('axes fraction', 'data'),
                                xytext=(x, up), textcoords='offset points', color=ink,
                                fontsize=size, ha='left', va='center')
            wide = drawn.get_window_extent().width / _DPI * 72
            if wide > -x - 6:
                drawn.set_fontsize(size * (-x - 6) / wide)


def _tip_label(ax, value: float, y: float, text: str, what: str = '',
               color: str = _TEXT) -> None:
    """The value at the end of a bar, on the far side from the baseline, and
    ``what`` the bar is."""
    left = value < 0
    drawn = ax.annotate(text, xy=(value, y), xytext=(-7 if left else 7, 0),
                        textcoords='offset points', color=color, fontsize=11.5,
                        fontweight='bold' if color == _TEXT else 'normal',
                        ha='right' if left else 'left', va='center', zorder=6,
                        # Keeps a reference line from striking through the number.
                        bbox=dict(facecolor=_CARD, edgecolor='none', pad=1.5))
    if what:
        ax.annotate(what, xy=(0 if left else 1, 0), xycoords=drawn, xytext=(-4 if left else 4, 0),
                    textcoords='offset points', color=_TEXT_SECONDARY, fontsize=10.5,
                    ha='right' if left else 'left', va='bottom', zorder=6)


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


def _games(ax, inches: float, y: float, games: int, thin: bool) -> None:
    """The column with a row's games, which says so when they are too few to trust."""
    _column(ax, inches, y, f"only {games}" if thin else str(games), color=_TEXT_SECONDARY)


def _reference_line(ax, x: float, text: str, zorder: float = 4) -> None:
    """A vertical line like the overall level, named above the rows."""
    ax.axvline(x, color=_TEXT_SECONDARY, linewidth=1, zorder=zorder)
    ax.annotate(text, xy=(x, 1), xycoords=('data', 'axes fraction'),
                xytext=(0, 6), textcoords='offset points',
                color=_TEXT_SECONDARY, fontsize=10, ha='center', va='bottom')


# ---------------------------------------------------------------------------
# Win factors: ranked bars of how far apart wins and losses are
# ---------------------------------------------------------------------------

class GapRow(NamedTuple):
    """One bar of ``render_gaps``: a stat, or a member of a stack."""
    label: str
    effect: float               # the standardised gap, infinite when wins and losses separate
    mixed: bool                 # the numbers say the opposite of it
    in_wins: str
    in_losses: str


def render_factors(factors: Sequence[Factor], title: str,
                   subtitle: str = '') -> Optional[io.BytesIO]:
    return render_gaps([GapRow(
        STATS[f.stat].label, f.effect, f.mixed, format_value(STATS[f.stat], f.in_wins),
        format_value(STATS[f.stat], f.in_losses)) for f in factors[:MAX_FACTORS]], title, subtitle)


def render_gaps(rows: Sequence[GapRow], title: str, subtitle: str = '') -> Optional[io.BytesIO]:
    """How far apart wins and losses are: to the right what is higher in wins."""
    if not rows:
        return None
    pitch = 0.44
    # Complete separation has no finite effect, so it stays out of the scale
    # maths and is labelled in words instead of drawn as a bar.
    effects = [row.effect for row in rows if not math.isinf(row.effect)] or [0.0]
    both = any(row.effect < 0 for row in rows)
    bottom, width = 0.45 if both else 0.18, 3.0

    def draw(fig, plt):
        ax = _row_axes(fig, len(rows), pitch, left=2.25, bottom=bottom, width=width)
        # Always reach the "big gap" mark, so a bar can be read against it.
        hi = max(max(effects) * 1.06, _BIG_EFFECT * 1.25)
        lo = min(min(effects) * 1.06, 0)
        ax.set_xlim(lo, hi)
        for x in (_BIG_EFFECT, -_BIG_EFFECT):
            if lo < x < hi:
                # Very large gaps push the two so close together that one name has to do.
                named = x > 0 or 2 * _BIG_EFFECT * width / (hi - lo) > 0.7
                _reference_line(ax, x, 'big gap' if named else '', zorder=2)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        if both:
            for words, side, align in (('higher in losses', -9, 'right'), ('higher in wins', 9, 'left')):
                ax.annotate(words, xy=(0, 0), xycoords=('data', 'axes fraction'),
                            xytext=(side, -6), textcoords='offset points', ha=align, va='top',
                            color=_TEXT_SECONDARY, fontsize=10)

        _column(ax, 1.15, None, 'in wins', header=True)
        _column(ax, 2.35, None, 'in losses', header=True)
        for i, row in enumerate(rows):
            y = len(rows) - 1 - i
            higher = row.effect > 0
            if math.isinf(row.effect):
                ax.annotate('completely separates', xy=(0, y), xytext=(7 if higher else -7, 0),
                            textcoords='offset points', color=_TEXT, fontsize=10.5,
                            fontweight='bold', ha='left' if higher else 'right', va='center',
                            zorder=6, bbox=dict(facecolor=_CARD, edgecolor='none', pad=1.5))
            else:
                # A mixed row's numbers point the other way, so it gets no colour
                # of a direction: gray, and the name says it.
                _bar(ax, 0, row.effect, y, _NEUTRAL if row.mixed or abs(row.effect) < _NO_EFFECT
                     else _BLUE if higher else _RED, thickness=34)
            _row_label(ax, y, f"{row.label} (mixed)" if row.mixed else row.label)
            _column(ax, 1.15, y, row.in_wins)
            _column(ax, 2.35, y, row.in_losses, color=_TEXT_SECONDARY)

    return _render(draw, title, subtitle, body_height=bottom + len(rows) * pitch + 0.42)


# ---------------------------------------------------------------------------
# Win rate by level: three rows against the overall rate
# ---------------------------------------------------------------------------

def render_levels(levels: Sequence[Level], stat_key: str, title: str,
                  subtitle: str = '', min_games: int = 1) -> Optional[io.BytesIO]:
    """``min_games``: levels with fewer games are gray, as too few to trust."""
    if not levels:
        return None
    stat = STATS[stat_key]
    games = sum(level.games for level in levels)
    overall = sum(level.wins for level in levels) / games * 100
    pitch = 0.68

    def draw(fig, plt):
        ax = _row_axes(fig, len(levels), pitch, left=2.5, bottom=0.18, width=5.1)
        ax.set_xlim(0, max([level.win_rate for level in levels] + [overall, 1]) * 1.22)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        _reference_line(ax, overall, f"overall {overall:.0f}%")
        for i, level in enumerate(levels):
            y, thin = len(levels) - 1 - i, level.games < min_games
            ink = _TEXT_SECONDARY if thin else _TEXT
            _bar(ax, 0, level.win_rate, y, _NEUTRAL if thin else _BLUE, thickness=40)
            _tip_label(ax, level.win_rate, y, f"{level.win_rate:.0f}% won", color=ink)
            _row_label(ax, y, f"{level.label} {stat.label}",
                       f"{format_value(stat, level.low)} to {format_value(stat, level.high)}  ·  "
                       f"{'only ' * thin}{level.games} game{'s' if level.games != 1 else ''}", ink)

    return _render(draw, title, subtitle, body_height=0.18 + len(levels) * pitch + 0.42)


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
            # A flat-ish cloud gets a gray line: a bright one would promise a trend.
            real = rel.r is not None and abs(rel.r) >= 0.2
            x0, x1 = min(xs), max(xs)
            y0, y1 = rel.slope * x0 + rel.intercept, rel.slope * x1 + rel.intercept
            ax.plot([x0, x1], [y0, y1], color=_TEXT if real else _NEUTRAL,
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
        ax = _row_axes(fig, len(metrics), pitch, left=1.6, bottom=0.18, width=3.75)
        # Each stat has its own unit, so each row is scaled to its own larger
        # bar: lengths compare warm with cold, never one stat with another.
        ax.set_xlim(0, 1.3)
        ax.axvline(0, color=_AXIS, linewidth=1.2, zorder=4)
        _column(ax, 0.95, None, 'games', header=True)
        _column(ax, 2.25, None, 'difference', header=True)
        for i, metric in enumerate(metrics):
            y = len(metrics) - 1 - i
            stat = STATS[metric.stat]
            scale = max(metric.warm, metric.cold) or 1
            for value, games, offset, color, what in (
                    (metric.warm, metric.warm_games, 0.2, _BLUE, 'warm'),
                    (metric.cold, metric.cold_games, -0.2, _NEUTRAL, 'cold')):
                _bar(ax, 0, max(value, 0) / scale, y + offset, color, thickness=30)
                _tip_label(ax, max(value, 0) / scale, y + offset, format_value(stat, value), what)
                _column(ax, 0.95, y + offset, str(games), color=_TEXT_SECONDARY)
            _row_label(ax, y, stat.label)
            text, color = delta_cell(stat, metric.warm - metric.cold, metric.cold)
            _column(ax, 2.25, y, text, color=color)

    return _render(draw, title, subtitle, body_height=0.18 + rows_height + 0.42)


# ---------------------------------------------------------------------------
# Breakdown: one row per group against the overall level
# ---------------------------------------------------------------------------

def render_breakdown(groups: Sequence[Group], stat_key: str, overall: Optional[float],
                     title: str, subtitle: str = '',
                     min_games: int = 1) -> Optional[io.BytesIO]:
    """``min_games``: groups with fewer games are gray, as too few to trust."""
    shown: List[Group] = [g for g in groups if g.value is not None][:MAX_GROUPS]
    if not shown:
        return None
    stat = STATS[stat_key]
    pitch = 0.44

    def draw(fig, plt):
        ax = _row_axes(fig, len(shown), pitch, left=1.9, bottom=0.18, width=4.2)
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
            y, thin = len(shown) - 1 - i, group.games < min_games
            ink = _TEXT_SECONDARY if thin else _TEXT
            _bar(ax, 0, group.value, y, _NEUTRAL if thin else _BLUE, thickness=34)
            _tip_label(ax, group.value, y, format_value(stat, group.value), color=ink)
            _row_label(ax, y, group.label, color=ink)
            _games(ax, 1.55, y, group.games, thin)

    return _render(draw, title, subtitle, body_height=0.18 + len(shown) * pitch + 0.42)
