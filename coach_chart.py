"""The pictures on the coaching cards: one game, a goal, and the stats to pick from.

They carry most of what the cards say, on phones, so each is drawn on a canvas
as wide as a card on a phone: a unit is a point is about a pixel there, and no
text is smaller than 12. The callers pass finished words and plain numbers;
nothing is decided here. On a range the right is always better, so the numbers
of a stat where less is better come in negative.

They look like the match card, with a row for each stat (``palette``). Blue is the
player's own number, green and orange mark good and bad and always come with an
arrow, a tag or a side of a line, grey is the usual they are compared with. Blocking:
draw through ``chart_runtime``.
"""

import io
import logging
from typing import Callable, NamedTuple, Optional, Tuple

import palette
from palette import css

logger = logging.getLogger(__name__)

WIDTH = 300
MARGIN = 16
RIGHT = WIDTH - MARGIN
SIDE, GAP, BAR, CUT = 7, 3, 3, 6    # around the rows, between them, in front of them, and off them
_DPI = 216                      # three pixels per point
_GROUND, _CARD, _RULE = css(palette.GROUND), css(palette.CARD), css(palette.RULE)
_EMPTY = css(palette.EMPTY)     # the track of a range, and a game still to be played
_INK, _FAINT = css(palette.INK), css(palette.FAINT)
_US, _OTHER, _GOOD, _WORK = map(css, (palette.US, palette.OTHER, palette.GOOD, palette.WORK))
_GOOD_ZONE, _LEAN_ZONE, _BAD_ZONE = (css(palette.tint(colour, much)) for colour, much in (
    (palette.GOOD, .7), (palette.GOOD, .35), (palette.WORK, .5)))

TONES = {'good': _GOOD, 'bad': _WORK, 'plain': _US}


class Form(NamedTuple):
    """The score and the ones before it, or how far off the first score is."""
    score: Optional[str]                    # None before there can be one
    caption: str
    recent: Tuple[Tuple[int, str], ...]     # (score, W, L or D), oldest first
    current: Optional[int] = None           # which of them is the game on the card
    analysed: int = 0
    needed: int = 0


class Track(NamedTuple):
    """One stat of the game against its normal range."""
    tag: str
    tone: str                   # good, bad or plain
    label: str
    value: float
    usual: float
    low: float
    high: float
    shown: str
    note: str


class GoalStrip(NamedTuple):
    """The goal in one line of boxes, a box per game."""
    label: str
    heading: str
    tone: str
    marks: Tuple[bool, ...]     # better than the usual or not
    current: Optional[int]      # which box is the game on the card
    block: int
    note: str


class GoalChart(NamedTuple):
    label: str
    tag: str                    # above the numbers: how many games, or the verdict
    tone: str
    big: str
    side: str
    games: Tuple[float, ...]
    running: Tuple[float, ...]
    usual: float
    improved: float
    better: float
    slipped: float
    usual_text: str
    improved_text: str
    block: int
    higher_is_better: bool


class StandingRow(NamedTuple):
    label: str
    shown: str
    tone: str
    recent: Optional[float]     # None when there are too few games to say
    usual: float
    low: float
    high: float
    note: str


# ---------------------------------------------------------------------------
# Canvas
# ---------------------------------------------------------------------------

class _Canvas:
    """Drawing in points from the top left corner."""

    def __init__(self, ax) -> None:
        self.ax = ax

    def text(self, x, y, words, size=13, color=_INK, bold=False, align='left', fit=None):
        """Text whose baseline is at ``y``, made smaller if it is wider than
        ``fit``. Returns how wide it came out."""
        if not words:
            return 0.0
        drawn = self.ax.text(x, y, words, fontsize=size, color=color, ha=align, va='baseline',
                             fontweight='bold' if bold else 'normal')
        if fit:
            width = drawn.get_window_extent().width / _DPI * 72
            if width > fit:
                drawn.set_fontsize(size * fit / width * 0.98)
        return drawn.get_window_extent().width / _DPI * 72

    def box(self, x0, y0, x1, y1, color, edge=None, zorder=2):
        from matplotlib.patches import Rectangle
        self.ax.add_patch(Rectangle(
            (min(x0, x1), min(y0, y1)), abs(x1 - x0), abs(y1 - y0), facecolor=color,
            edgecolor=edge or 'none', linewidth=1.5 if edge else 0, zorder=zorder))

    def row(self, y0, y1, color=None):
        """What a stat stands on, without its lower right corner, and a bar in front."""
        end = WIDTH - SIDE
        self.ax.fill([SIDE, end, end, end - CUT, SIDE], [y0, y0, y1 - CUT, y1, y1],
                     color=_CARD, linewidth=0, zorder=1)
        if color:
            self.box(SIDE, y0, SIDE + BAR, y1, color)

    def line(self, xs, ys, color, width=1.0, dashes=None, zorder=2):
        self.ax.plot(xs, ys, color=color, linewidth=width, zorder=zorder,
                     solid_capstyle='round', solid_joinstyle='round',
                     **({'dashes': dashes} if dashes else {}))

    def dot(self, x, y, color, size=5.5, zorder=5):
        self.ax.plot([x], [y], marker='o', markersize=2 * size, color=color,
                     markeredgecolor=_CARD, markeredgewidth=2, zorder=zorder)

    def arrow(self, x, y, up, color):
        """A small triangle sitting on the baseline ``y``."""
        points = [(x, y), (x + 9, y), (x + 4.5, y - 8)] if up else [
            (x, y - 8), (x + 9, y - 8), (x + 4.5, y)]
        self.ax.fill(*zip(*points), color=color, linewidth=0, zorder=3)


def _render(height: float, paint: Callable[[_Canvas], None]) -> Optional[io.BytesIO]:
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except Exception as e:  # pragma: no cover - depends on the host env
        logger.info("Coaching picture skipped (matplotlib unavailable): %s", e)
        return None
    fig = None
    try:
        fig = plt.figure(figsize=(WIDTH / 72, height / 72), dpi=_DPI)
        fig.patch.set_facecolor(_GROUND)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, WIDTH)
        ax.set_ylim(height, 0)
        ax.axis('off')
        paint(_Canvas(ax))
        buf = io.BytesIO()
        fig.savefig(buf, format='png', facecolor=_GROUND)
        buf.seek(0)
        return buf
    except Exception as e:
        logger.warning("Failed to draw a coaching picture: %s", e)
        return None
    finally:
        if fig is not None:
            plt.close(fig)


def _scale(lo: float, hi: float, x0: float, x1: float) -> Callable[[float], float]:
    span = (hi - lo) or 1.0
    return lambda v: x0 + (min(max(v, lo), hi) - lo) / span * (x1 - x0)


def _range(c: _Canvas, y: float, value, usual, low, high, color, x0=MARGIN, x1=RIGHT) -> None:
    """A line with the normal range on it, the usual as a tick and the value as a dot."""
    room = (max(high, value) - min(low, value)) * 0.12 or 1.0
    at = _scale(min(low, value) - room, max(high, value) + room, x0, x1)
    c.box(x0, y - 2, x1, y + 2, _EMPTY)
    c.box(at(low), y - 5, at(high), y + 5, _RULE, zorder=3)
    c.line([at(usual)] * 2, [y - 5, y + 5], _FAINT, 1.5, zorder=4)
    c.dot(at(value), y, color, 6.5)


# ---------------------------------------------------------------------------
# One game
# ---------------------------------------------------------------------------

_FORM_HEIGHT, _NO_FORM_HEIGHT, _TRACK_HEIGHT, _STRIP_HEIGHT = 121, 77, 86, 91


def _no_form(c: _Canvas, form: Form) -> None:
    """How far off the first score is, small enough not to be taken for one."""
    c.text(MARGIN, 26, "Form", 12, _FAINT, bold=True)
    c.text(RIGHT, 26, f"{form.analysed} of {form.needed} games", 12, _FAINT, align='right')
    c.box(MARGIN, 36, RIGHT, 44, _CARD)
    if form.analysed:
        across = MARGIN + (RIGHT - MARGIN) * min(form.analysed / form.needed, 1)
        c.box(MARGIN, 36, max(across, MARGIN + 8), 44, _US, zorder=3)
    c.text(MARGIN, 64, form.caption, 12, _FAINT, fit=RIGHT - MARGIN)


def _form(c: _Canvas, form: Form) -> None:
    c.text(MARGIN, 26, "Form", 12, _FAINT, bold=True)
    c.text(MARGIN, 82, form.score, 52, bold=True)
    floor, tall, pitch, wide = 70, 52, 21, 14
    left = RIGHT - pitch * len(form.recent) + (pitch - wide)
    if form.recent:
        c.line([left - 4, RIGHT + 2], [floor - tall / 2] * 2, _RULE, 1, (3, 3), zorder=1)
    for i, (score, result) in enumerate(form.recent):
        x, last = left + pitch * i, i == form.current
        c.box(x, floor - max(tall * score / 100, 3), x + wide, floor,
              _US if last else _OTHER)
        c.text(x + wide / 2, floor + 15, result, 12,
               _INK if last else _FAINT, bold=last, align='center')
    c.text(MARGIN, 108, form.caption, 13, _FAINT, fit=RIGHT - MARGIN)


def _track(c: _Canvas, top: float, track: Track) -> None:
    color, x = TONES[track.tone], MARGIN
    c.row(top, top + _TRACK_HEIGHT, color)
    if track.tone != 'plain':
        c.arrow(x, top + 24, track.tone == 'good', color)
        x += 15
    x += c.text(x, top + 24, track.tag, 12, bold=True) + (8 if track.tag else 0)
    width = c.text(RIGHT, top + 34, track.shown, 24, bold=True, align='right')
    c.text(MARGIN if track.tag else x, top + (45 if track.tag else 34), track.label, 16, bold=True,
           fit=RIGHT - MARGIN - width - 12)
    _range(c, top + 57, track.value, track.usual, track.low, track.high, color)
    c.text(MARGIN, top + 77, track.note, 12, _FAINT, fit=RIGHT - MARGIN)


def _strip(c: _Canvas, top: float, strip: GoalStrip) -> None:
    c.row(top, top + _STRIP_HEIGHT, TONES[strip.tone])
    c.text(MARGIN, top + 24, strip.heading, 12, bold=True)
    c.text(RIGHT, top + 24, f"{len(strip.marks)} of {strip.block} games", 12, _FAINT,
           align='right')
    c.text(MARGIN, top + 44, strip.label, 16, bold=True)
    pitch = (RIGHT - MARGIN + 3) / strip.block
    for i in range(strip.block):
        x = MARGIN + pitch * i
        played = i < len(strip.marks)
        color = (_US if strip.marks[i] else _OTHER) if played else _EMPTY
        c.box(x, top + 53, x + pitch - 3, top + 65, color,
              edge=_INK if i == strip.current else None)
    c.text(MARGIN, top + 82, strip.note, 12, _FAINT, fit=RIGHT - MARGIN)


def render_review(form: Form, tracks: Tuple[Track, ...],
                  strip: Optional[GoalStrip]) -> Optional[io.BytesIO]:
    top = _NO_FORM_HEIGHT if form.score is None else _FORM_HEIGHT
    height = (top + (_TRACK_HEIGHT + GAP) * len(tracks)
              + (_STRIP_HEIGHT + GAP) * bool(strip) - GAP + SIDE)

    def paint(c):
        (_no_form if form.score is None else _form)(c, form)
        y = top
        for track in tracks:
            _track(c, y, track)
            y += _TRACK_HEIGHT + GAP
        if strip:
            _strip(c, y, strip)
    return _render(height, paint)


# ---------------------------------------------------------------------------
# A goal
# ---------------------------------------------------------------------------

def render_goal(goal: GoalChart) -> Optional[io.BytesIO]:
    """The block so far on its way to where it has to land, and every game in
    it as a bar above or below the usual."""
    height = 314
    top, bottom, right = 104, 232, 194

    def paint(c):
        plain = goal.tone == 'plain'
        width = c.text(RIGHT, 28, goal.tag, 14, _FAINT if plain else TONES[goal.tone], bold=not plain,
                       align='right')
        c.text(MARGIN, 28, goal.label, 16, bold=True, fit=RIGHT - MARGIN - width - 12)
        width = c.text(MARGIN, 76, goal.big, 38, bold=True, fit=RIGHT - MARGIN)
        c.text(MARGIN + width + 10, 76, goal.side, 13, _FAINT,
               fit=RIGHT - MARGIN - width - 10)

        # The early games swing wildly, so they don't get to set the scale.
        gap = abs(goal.improved - goal.usual)
        reach = min(max([gap * 2.1] + [abs(v - goal.usual) * 1.1 for v in goal.running[4:]]),
                    gap * 4)
        y = _scale(goal.usual - reach, goal.usual + reach, bottom, top)
        pitch = (right - MARGIN) / goal.block

        def x(i):
            return MARGIN + pitch * (i + 0.5)

        end = top if goal.higher_is_better else bottom
        far = bottom if goal.higher_is_better else top
        for a, b, color in ((end, y(goal.improved), _GOOD_ZONE),
                            (y(goal.improved), y(goal.better), _LEAN_ZONE),
                            (y(goal.better), y(goal.slipped), _CARD),
                            (y(goal.slipped), far, _BAD_ZONE)):
            c.box(right + 4, a, right + 14, b, color)
        c.line([MARGIN, right + 4], [y(goal.improved)] * 2, _GOOD, 1.2, (4, 3), zorder=1)
        c.line([MARGIN, right + 4], [y(goal.usual)] * 2, _RULE, 1.2, zorder=1)
        up = -1 if goal.higher_is_better else 1
        c.text(right + 20, y(goal.improved) + (0 if up < 0 else 9), "Goal", 12, _GOOD, bold=True)
        c.text(right + 20, y(goal.improved) + up * 15 + (0 if up < 0 else 9), goal.improved_text,
               12, _INK)
        c.text(right + 20, y(goal.usual) + 4, goal.usual_text, 12, _FAINT,
               fit=RIGHT - right - 20)

        if goal.running:
            c.line([x(i) for i in range(len(goal.running))], [y(v) for v in goal.running],
                   _US, 2.6, zorder=4)
            c.dot(x(len(goal.running) - 1), y(goal.running[-1]), _US)

        middle, tall = 278, 26
        most = max([abs(v - goal.usual) for v in goal.games] or [1]) or 1
        c.line([MARGIN, right], [middle, middle], _RULE, 1, zorder=1)
        for i in range(goal.block):
            wide = min(pitch - 3, 10)
            if i < len(goal.games):
                off = goal.games[i] - goal.usual
                good = (off > 0) == goal.higher_is_better and off != 0
                size = tall * off / most
                c.box(x(i) - wide / 2, middle, x(i) + wide / 2,
                      middle - (size if abs(size) >= 2 else 2), _US if good else _OTHER)
            else:
                c.box(x(i) - wide / 2, middle - 3, x(i) + wide / 2, middle + 3, _CARD)
        c.text(right + 20, middle - 3, "each", 12, _FAINT)
        c.text(right + 20, middle + 11, "game", 12, _FAINT)
    return _render(height, paint)


# ---------------------------------------------------------------------------
# The stats to pick from
# ---------------------------------------------------------------------------

def render_standings(title: str, rows: Tuple[StandingRow, ...]) -> Optional[io.BytesIO]:
    pitch = 62

    def paint(c):
        c.text(MARGIN, 28, title, 16, bold=True, fit=RIGHT - MARGIN)
        for i, row in enumerate(rows):
            y = 42 + pitch * i
            c.row(y, y + pitch - GAP, row.recent is not None and TONES[row.tone])
            if row.recent is None:
                c.text(MARGIN, y + 27, row.label, 15, _FAINT, bold=True)
                c.text(MARGIN, y + 47, row.note, 12, _FAINT, fit=RIGHT - MARGIN)
                continue
            width = c.text(RIGHT, y + 25, row.shown, 18, bold=True, align='right')
            if row.tone != 'plain':
                c.arrow(RIGHT - width - 16, y + 23, row.tone == 'good', TONES[row.tone])
            c.text(MARGIN, y + 24, row.label, 15, bold=True, fit=RIGHT - MARGIN - width - 28)
            c.text(RIGHT, y + 48, row.note, 12, _FAINT, align='right', fit=80)
            _range(c, y + 44, row.recent, row.usual, row.low, row.high,
                   TONES[row.tone], x1=RIGHT - 92)
    return _render(42 + pitch * len(rows) - GAP + SIDE, paint)
