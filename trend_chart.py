"""Line chart for the ``/shootytrends`` view.

One line per game mode on a single shared axis. In the per-game view each match
is a faint dot and the line is the moving average over the last
``trends.ROLLING_WINDOW`` games, which is what makes a noisy stat like headshot
percentage readable. Daily and weekly views plot one marker per bucket.

matplotlib is imported lazily (see ``chart_runtime.warm_up``): if it is unavailable the
renderer returns ``None`` and the view falls back to its text summary. Rendering
is blocking, so callers run it in an executor.
"""

import io
import logging
from typing import List, Optional

from trends import ROLLING_WINDOW, STATS, Series, format_value

logger = logging.getLogger(__name__)

# Dark chart surface and inks (Discord renders the image inside a dark card).
_SURFACE = '#191919'
_TEXT = '#efefef'
_TEXT_SECONDARY = '#9c9c9c'
_GRID = '#303030'
_AXIS = '#474747'

# Colour follows the mode, never its position in the selection, so Deathmatch
# is the same orange whichever other modes are toggled on. The order is a
# colourblind-validated categorical sequence for a dark surface.
MODE_COLORS = {
    'competitive': '#338ced',     # blue
    'deathmatch': '#e76624',      # orange
    'teamdeathmatch': '#00a888',  # aqua
    'unrated': '#d28e05',         # yellow
    'swiftplay': '#e24d8b',       # magenta
    'spikerush': '#0aac23',       # green
}
_FALLBACK_COLOR = '#9c9c9c'


def mode_color(mode: str) -> str:
    return MODE_COLORS.get(mode, _FALLBACK_COLOR)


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

        # Headroom on the right so the end labels never clip.
        all_x = [p.x for s in plotted for p in s.points]
        x_min, x_max = min(all_x), max(all_x)
        if per_game:
            span = max(x_max - x_min, 1)
            ax.set_xlim(x_min - span * 0.03 - 0.5, x_max + span * 0.15 + 0.5)
            ax.xaxis.set_major_locator(MaxNLocator(integer=True, nbins=8))
            # The right-hand headroom is for labels, not for games that
            # don't exist: no tick past the last game played.
            ax.xaxis.set_major_formatter(FuncFormatter(
                lambda v, _: f"{int(v)}" if x_min <= v <= x_max else ""))
            ax.set_xlabel(f"Games in order played  ·  line: last-{ROLLING_WINDOW}-game "
                          f"average  ·  dots: single games",
                          color=_TEXT_SECONDARY, fontsize=10, labelpad=9)
        else:
            x0, x1 = mdates.date2num(x_min), mdates.date2num(x_max)
            span = max(x1 - x0, 1.0)
            ax.set_xlim(x0 - span * 0.04 - 0.3, x1 + span * 0.16 + 0.3)
            locator = mdates.AutoDateLocator(minticks=3, maxticks=8)
            ax.xaxis.set_major_locator(locator)
            ax.xaxis.set_major_formatter(mdates.DateFormatter('%b %-d'))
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

        # Label each line at its end with its current value. With several modes
        # ending at similar heights the labels are nudged apart vertically.
        _label_line_ends(ax, plotted, stat)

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

        fig.text(0.04, 0.955, title, color=_TEXT, fontsize=17,
                 fontweight='bold', ha='left', va='top')
        if subtitle:
            fig.text(0.04, 0.875, subtitle, color=_TEXT_SECONDARY, fontsize=11,
                     ha='left', va='top')

        if len(plotted) > 1:
            handles = [plt.Line2D([], [], color=mode_color(s.mode), linewidth=2.6,
                                  solid_capstyle='round') for s in plotted]
            legend = fig.legend(handles, [s.label for s in plotted],
                                loc='lower right', bbox_to_anchor=(0.975, 0.80),
                                ncol=len(plotted), frameon=False, fontsize=11,
                                handlelength=1.3, columnspacing=1.4,
                                handletextpad=0.5)
            for text in legend.get_texts():
                text.set_color(_TEXT)

        fig.subplots_adjust(left=0.09, right=0.975, top=0.76, bottom=0.15)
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


def _label_line_ends(ax, plotted: List[Series], stat) -> None:
    """Write each line's latest value just right of its last point.

    Labels are placed in axis-fraction space so overlapping ones can be spread
    by a fixed visual gap regardless of the stat's scale.
    """
    lo, hi = ax.get_ylim()
    height = (hi - lo) or 1.0
    min_gap = 0.085  # axis fraction between label baselines

    ends = sorted(((s.points[-1].value - lo) / height, s) for s in plotted)
    positions = []
    for frac, _ in ends:
        positions.append(frac if not positions else max(frac, positions[-1] + min_gap))
    # If spreading pushed labels past the top, shift the stack back down.
    overflow = positions[-1] - 0.97
    if overflow > 0:
        positions = [p - overflow for p in positions]

    for (_, s), pos in zip(ends, positions):
        last = s.points[-1]
        ax.annotate(
            format_value(stat, last.value),
            xy=(last.x, lo + pos * height),
            xytext=(9, 0), textcoords='offset points',
            color=_TEXT, fontsize=11.5, fontweight='bold',
            ha='left', va='center', zorder=6,
        )
