"""Line chart for the trends page.

One line per game mode on a single shared axis, named where it ends. In the per-game
view each match is a faint dot and the line is the moving average over the last
``trends.ROLLING_WINDOW`` games, which is what makes a noisy stat like headshot
percentage readable. Daily and weekly views plot one marker per bucket.

matplotlib is imported lazily (see ``chart_runtime.warm_up``): if it is unavailable the
renderer returns ``None`` and the view falls back to its text summary. Rendering
is blocking, so callers run it in an executor.
"""

import io
import logging
from typing import List, Optional

import palette
from palette import css
from trends import STATS, Series, format_value

logger = logging.getLogger(__name__)

_SURFACE, _TEXT, _TEXT_SECONDARY = map(css, (palette.GROUND, palette.INK, palette.FAINT))
_GRID, _AXIS = css(palette.CARD), css(palette.RULE)
_SIDE = 0.18                    # inches: the same margin as the cards have
_NAMES = 1.9                    # inches: next to the plot, for several modes

# Colour follows the mode, never its position in the selection, so Deathmatch
# is the same orange whichever other modes are toggled on. The order is a
# colourblind-validated categorical sequence for a dark surface.
MODE_COLORS = {
    'competitive': css(palette.US),
    'deathmatch': '#e76624',      # orange
    'teamdeathmatch': '#00a888',  # aqua
    'unrated': '#d28e05',         # yellow
    'swiftplay': '#e24d8b',       # magenta
    'spikerush': '#0aac23',       # green
}


def mode_color(mode: str) -> str:
    return MODE_COLORS.get(mode, _TEXT_SECONDARY)


def render_trend_chart(series: List[Series], stat_key: str, granularity: str,
                       title: str, subtitle: str = '') -> Optional[io.BytesIO]:
    """Render the trend chart to a PNG ``BytesIO``; ``None`` when there is
    nothing to plot or matplotlib is unavailable. Blocking - run in an executor.
    """
    plotted = [s for s in series if s.points]
    if not plotted:
        return None

    try:
        import matplotlib
        matplotlib.use('Agg')  # headless: no display on the Pi
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
        from matplotlib.ticker import FuncFormatter, MaxNLocator
    except Exception as e:  # pragma: no cover - depends on the host env
        logger.info("Trend chart skipped (matplotlib unavailable): %s", e)
        return None

    stat = STATS[stat_key]
    per_game = granularity == 'game'
    fig = None
    try:
        fig, ax = plt.subplots(figsize=(8, 4.5), dpi=150)
        fig.patch.set_facecolor(_SURFACE)
        ax.set_facecolor(_SURFACE)

        for s in plotted:
            color = mode_color(s.mode)
            xs = [p.x for p in s.points]
            ys = [p.value for p in s.points]
            if per_game:
                # Individual games sit behind the line as context for its level.
                raw = [(p.x, p.raw) for p in s.points if p.raw is not None]
                ax.scatter([x for x, _ in raw], [y for _, y in raw], s=20,
                           color=color, alpha=0.32, linewidths=0, zorder=2)
                ax.plot(xs, ys, color=color, linewidth=2.6, zorder=3,
                        solid_capstyle='round', solid_joinstyle='round')
            else:
                ax.plot(xs, ys, color=color, linewidth=2.6, zorder=3,
                        marker='o', markersize=7.5, markeredgecolor=_SURFACE,
                        markeredgewidth=1.6, solid_capstyle='round')
            # Emphasise where the line currently stands.
            ax.scatter([xs[-1]], [ys[-1]], s=80, color=color, edgecolors=_SURFACE,
                       linewidths=2, zorder=5)

        if stat.signed:
            ax.axhline(0, color=_AXIS, linewidth=1.0, zorder=1)

        all_x = [p.x for s in plotted for p in s.points]
        x_min, x_max = min(all_x), max(all_x)
        if per_game:
            span = max(x_max - x_min, 1)
            ax.set_xlim(x_min - span * 0.03 - 0.5, x_max + span * 0.02 + 0.5)
            ax.xaxis.set_major_locator(MaxNLocator(integer=True, nbins=8))
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}" if v > 0 else ""))
            ax.set_xlabel("Game", color=_TEXT_SECONDARY, fontsize=10, labelpad=9)
        else:
            x0, x1 = mdates.date2num(x_min), mdates.date2num(x_max)
            span = max(x1 - x0, 1.0)
            ax.set_xlim(x0 - span * 0.04 - 0.3, x1 + span * 0.02 + 0.3)
            _date_axis(ax, 8)
            if granularity == 'week':
                ax.set_xlabel("Week starting", color=_TEXT_SECONDARY,
                              fontsize=10, labelpad=9)

        # Give the data room to breathe; never pin a ratio's floor to its minimum.
        values = [p.value for s in plotted for p in s.points]
        if per_game:
            values += [p.raw for s in plotted for p in s.points if p.raw is not None]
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
        ax.tick_params(colors=_TEXT_SECONDARY, labelsize=11, length=0, pad=7)
        for name, spine in ax.spines.items():
            spine.set_visible(name == 'bottom')
            spine.set_color(_AXIS)
        ax.grid(axis='y', color=_GRID, linewidth=0.8)
        ax.set_axisbelow(True)

        fig.text(_SIDE / 8, 0.955, title, color=_TEXT, fontsize=17,
                 fontweight='bold', ha='left', va='top')
        if subtitle:
            fig.text(_SIDE / 8, 0.875, subtitle, color=_TEXT_SECONDARY, fontsize=11,
                     ha='left', va='top')

        fig.subplots_adjust(left=0.09, right=1 - (_NAMES if len(plotted) > 1 else 0.85) / 8,
                            top=0.79, bottom=0.15)
        _label_line_ends(ax, plotted, stat)
        buf = io.BytesIO()
        fig.savefig(buf, format='png', facecolor=_SURFACE)
        buf.seek(0)
        return buf
    except Exception as e:
        logger.warning("Failed to render trend chart: %s", e)
        return None
    finally:
        if fig is not None:
            try:
                plt.close(fig)
            except Exception:
                pass


def _tick_decimals(ticks) -> int:
    """Fewest decimals (0-2) that show every tick exactly, so one axis never
    mixes "2" with "2.4"."""
    for decimals in (0, 1):
        if all(abs(round(float(t), decimals) - float(t)) < 1e-9 for t in ticks):
            return decimals
    return 2


def _tick_label(stat, value: float, decimals: int) -> str:
    """Axis tick text, signed for differentials."""
    value = round(value, decimals) + 0.0  # also folds -0.0 into 0.0
    body = f"{value:+.{decimals}f}" if stat.signed and value else f"{value:.{decimals}f}"
    return f"{body}{stat.unit}"


def _date_axis(ax, most: int) -> None:
    """Up to ``most`` dates, with the year instead of the day over a long time."""
    import matplotlib.dates as mdates
    start, end = ax.get_xlim()
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=most))
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%b %-d' if end - start < 330 else '%b %Y'))


def _label_line_ends(ax, plotted: List[Series], stat) -> None:
    """Next to the plot, at the height each line ends at: its latest value, and whose it
    is when there are several. They are spread out where lines end close together.
    """
    lo, hi = ax.get_ylim()
    height = (hi - lo) or 1.0
    several = len(plotted) > 1
    min_gap = 0.16  # axis fraction between two labels

    ends = sorted(((s.points[-1].value - lo) / height, s) for s in plotted)
    positions = []
    for frac, _ in ends:
        positions.append(frac if not positions else max(frac, positions[-1] + min_gap))
    # If spreading pushed labels past the top, shift the stack back down.
    overflow = positions[-1] - 0.97
    if overflow > 0:
        positions = [p - overflow for p in positions]

    for (_, s), pos in zip(ends, positions):
        def words(text, x, y, **looks):
            ax.annotate(text, xy=(1, pos), xycoords='axes fraction', xytext=(x, y),
                        textcoords='offset points', ha='left', va='center',
                        annotation_clip=False, **looks)
        words(format_value(stat, s.points[-1].value), 24 if several else 8, 8 if several else 0,
              color=_TEXT, fontsize=11.5, fontweight='bold')
        if several:
            words(s.label, 24, -8, color=_TEXT_SECONDARY, fontsize=11)
            ax.plot([1.03], [pos], transform=ax.transAxes, clip_on=False, marker='s',
                    markersize=11, color=mode_color(s.mode))
