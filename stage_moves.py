"""How people move and look around in Valorant, for the 3D replays of matches nobody
recorded.

The numbers were measured on a real match, tick by tick: how fast people run, how long
they take to stop, how they step out from behind a corner, and how they turn. Where a
number is five of them, those are what 10, 25, 50, 75 and 90 in 100 stay under, and
``draw`` picks one as often as it happens.

Nothing here knows about a round. Lengths are centimetres, times ms and angles radians.
"""

import math
from bisect import bisect_right
from random import Random
from typing import Callable, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np

from replay_ground import Walk

TICK = 20                       # ms between two samples
KNIFE, RUN, SWING, QUIET = .66, .54, .42, .31       # cm a ms: with a knife, a rifle, slowing down, and unheard
RISE, FALL = 300, 170           # ms to get to a run, and to stop from one
ROUND = 160                     # ms to either side over which a corner, a start and a stop are rounded off
JUMP_MS, JUMP_CM = 690, 115
DOWN_MS = 160                   # to crouch, or get up again
ENOUGH = 15                     # cm; less than this is standing still

STEP_SIDE = (35, 60, 95, 150, 210)              # cm of a step to the side while holding a place
STEP_REST = (20, 60, 130, 300, 700)             # ms between two of them
GLANCE = (90, 150, 260, 520, 1100)              # ms before the view moves again
JITTER = (.4, 1.1, 2.6, 5.5, 10)                # degrees it moves by when there is nothing new
NEAR = math.radians(12)         # moving the view by less than that is no turn but a drift,
DRIFT_MS = (300, 420, 600, 850, 1300)           # and takes this long
EASY = (1.2, 2.1)               # how much longer than it has to a turn takes that nobody hurries
COASTS = .72                    # of its speed that a view keeps after 20 ms when it is let go
TURN_MS = ((5, 90), (15, 170), (30, 220), (60, 235), (120, 260), (180, 340))    # up to so many degrees, how long
FOLLOWS = .75                   # how often the view stays on a point while they move, and not on a direction
SLOW = math.radians(45) / 1000  # and how fast it goes along with it at most
PITCH = (-7.5, -3.6, -1.0, 1.0, 3.4)            # degrees off the height of a head


def draw(rng: Random, marks: Sequence[float]) -> float:
    """A number as often as it was measured, see above."""
    part, places = rng.random(), (0, .1, .25, .5, .75, .9, 1)
    ends = (marks[0] - .5 * (marks[1] - marks[0]), *marks, marks[4] + .5 * (marks[4] - marks[3]))
    k = bisect_right(places, part) - 1
    found = ends[k] + (ends[k + 1] - ends[k]) * (part - places[k]) / (places[k + 1] - places[k])
    return max(0.0, found) if marks[0] >= 0 else found


def short(angle: float) -> float:
    """An angle the short way round."""
    return (angle + math.pi) % (2 * math.pi) - math.pi


# ---------------------------------------------------------------------------
# Going somewhere
# ---------------------------------------------------------------------------

class Step(NamedTuple):
    """From one place on a way to another, without a break. Whoever is ``rolling`` was on
    the move already, or stays so."""
    start: float
    end: float
    way: Walk
    a: float                    # cm along the way
    b: float
    rolling: Tuple[bool, bool] = (False, False)

    def far(self, t: float) -> float:
        time = self.end - self.start
        if time <= 0:
            return self.b
        pace = min(1.0, abs(self.b - self.a) / time / RUN)
        up = 0 if self.rolling[0] else min(RISE * pace, .5 * time)
        down = 0 if self.rolling[1] else min(FALL * pace, .3 * time)
        t = min(max(t - self.start, 0), time)
        top = 1 / (time - up / 2 - down / 2)
        if t < up:
            part = top * t * t / (2 * up)
        elif t > time - down:
            part = 1 - top * (time - t) ** 2 / (2 * down)
        else:
            part = top * (t - up / 2)
        return self.a + (self.b - self.a) * part


def places(steps: Sequence[Step], first: Tuple[float, float, float], times: np.ndarray) -> np.ndarray:
    """Where somebody is at each time, who takes these steps and stands in between."""
    found = np.empty((len(times), 3))
    found[:] = first
    for step in steps:
        k, n = np.searchsorted(times, (step.start, step.end))
        for m in range(k, n):
            found[m] = step.way.along(step.far(times[m]))
        found[n:] = step.way.along(step.b)
    return found


def rounded(at: np.ndarray, jumps: Sequence[int] = ()) -> np.ndarray:
    """The same without sharp corners. At ``jumps`` somebody is suddenly elsewhere."""
    n = max(1, round(ROUND / TICK))
    weights = np.concatenate([np.arange(1, n + 2), np.arange(n, 0, -1)]).astype(float)
    parts = []
    for part in np.split(at, sorted(jumps)):
        if len(part):
            wide = np.pad(part, ((n, n), (0, 0)), mode="edge")
            part = np.stack([np.convolve(wide[:, k], weights / weights.sum(), "valid") for k in range(3)], axis=1)
        parts.append(part)
    return np.concatenate(parts)


# ---------------------------------------------------------------------------
# Looking
# ---------------------------------------------------------------------------

Look = Tuple[float, float]      # yaw and pitch


class Aim(NamedTuple):
    """Something somebody surely looks at, from ``start`` to ``end``: one direction, or
    whatever ``at`` says at a time."""
    start: float
    end: float
    look: Optional[Look] = None
    at: Optional[Callable[[float], Look]] = None
    sure: Tuple[float, float] = (0, 0)      # the part of the time that matters
    enemy: bool = False                     # somebody to shoot, and not only a place to watch

    def now(self, t: float) -> Look:
        return self.at(t) if self.at else self.look       # type: ignore[return-value]


def turn_ms(angle: float) -> float:
    """How long a turn of so many radians takes. A big one is hardly slower than a small one."""
    size, last = abs(math.degrees(angle)), (0, 60)
    for mark in TURN_MS:
        if size <= mark[0]:
            break
        last = mark
    part = min(1.0, (size - last[0]) / ((mark[0] - last[0]) or 1))
    return last[1] + (mark[1] - last[1]) * part


def in_turn(aims: Sequence[Aim]) -> List[Aim]:
    """The same one after the other, with the time to turn from one to the next. That is
    taken from the parts that don't matter first, and then from the later one, unless
    somebody follows an enemy: nothing is worth being late for that."""
    kept: List[Aim] = []
    for aim in sorted(aims, key=lambda aim: aim.sure):
        while kept:
            last = kept[-1]
            lead = turn_ms(short(aim.now(aim.sure[0])[0] - last.now(last.sure[1])[0]))
            if last.end + lead <= aim.start:
                break
            if aim.enemy and not last.enemy and last.sure[1] + lead > aim.sure[0]:
                kept.pop()
                continue
            end = max(last.sure[1], min(last.end, (last.end + aim.start - lead) / 2))
            start = max(aim.start, end + lead)
            if aim.enemy:
                start = min(start, max(aim.sure[0], end + 60))
            kept[-1], aim = last._replace(end=end), aim._replace(start=start)
            break
        if aim.end > aim.start:
            kept.append(aim)
    return kept


class Glance(NamedTuple):
    """Where to look, and the point there that the view may stay on."""
    look: Look
    point: Optional[Tuple[float, float]] = None


def views(rng: Random, times: np.ndarray, at: np.ndarray, aims: Sequence[Aim],
          wish: Callable[[float], Glance]) -> np.ndarray:
    """Yaw and pitch at each time of somebody who is ``at`` these places. The view rests on
    something, drifts a little, and turns to something else in one movement: to the next of
    the ``aims`` in time, or else to where there is something to see, which is what ``wish``
    says. It never stops dead or starts at full speed, as that looks like a stutter."""
    found = np.empty((len(times), 2))
    (now, point), k, n, hurry, coast = wish(times[0]), 0, 0, 1.0, (0.0, 0.0)

    def carried(look: Look, point: Optional[Tuple[float, float]]) -> Look:
        """A view one sample later, when it stays on a point while they move."""
        if not point or not k:
            return look
        was, now = (math.atan2(point[1] - at[m][1], point[0] - at[m][0]) for m in (k - 1, k))
        return look[0] + max(-SLOW * TICK, min(SLOW * TICK, short(now - was))), look[1]

    while k < len(times):
        t = times[k]
        while n < len(aims) and aims[n].end <= t:
            n += 1
        aim = aims[n] if n < len(aims) else None
        if aim and aim.start <= t:
            while k < len(times) and times[k] < aim.end:
                yaw, pitch = aim.now(times[k])
                last, now = now, (now[0] + short(yaw - now[0]), pitch)
                coast = tuple(max(-SLOW * TICK, min(SLOW * TICK, b - a)) for a, b in zip(last, now))   # type: ignore[assignment]
                found[k] = now
                k += 1
            point, hurry = None, .4
            continue
        rest, hurry = t + draw(rng, GLANCE) * hurry, 1.0
        goal, lead = None, 0.0
        if aim:
            goal = Glance(aim.now(aim.start))
            lead = rng.uniform(*EASY) * turn_ms(short(goal.look[0] - now[0]))
            if rest + lead > aim.start - 60:        # no time for anything else before it
                rest = max(t, aim.start - lead)
            else:
                goal = None
        while k < len(times) and times[k] < rest:
            coast = coast[0] * COASTS, coast[1] * COASTS
            now = carried(now, point)
            now = now[0] + coast[0], now[1] + coast[1]
            found[k] = now
            k += 1
        if k == len(times):
            break
        begin, final = times[k], goal is not None
        if goal is None:
            goal = wish(begin)
            size = short(goal.look[0] - now[0])
            lead = draw(rng, DRIFT_MS) if abs(size) < NEAR else rng.uniform(*EASY) * turn_ms(size)
            if aim:                                 # and enough time to be back for it
                then = aim.now(aim.start)
                final = begin + lead + EASY[1] * turn_ms(short(then[0] - goal.look[0])) > aim.start
        if final:
            lead = max(TICK, aim.start - begin)     # type: ignore[union-attr]
        # Both what they looked at and what they turn to stay where they are in the world.
        then, whole = goal.look, short(goal.look[0] - now[0])
        while k < len(times) and times[k] < begin + lead:
            coast = coast[0] * COASTS, coast[1] * COASTS
            now = carried(now, point)
            now = now[0] + coast[0], now[1] + coast[1]
            then = aim.now(times[k]) if final else carried(then, goal.point)        # type: ignore[union-attr]
            whole += short(then[0] - now[0] - whole)
            part = (times[k] - begin) / lead
            part = part ** 3 * (10 - 15 * part + 6 * part * part)
            found[k] = now[0] + whole * part, now[1] + (then[1] - now[1]) * part
            k += 1
        now, point, coast = (now[0] + whole, then[1]), goal.point, (0.0, 0.0)
    return found


def holding(rng: Random, start: float, end: float, spot, side: float,
            free: Callable[[Tuple[float, float]], Optional[Tuple[float, float, float]]]) -> List[Step]:
    """What somebody does who holds a place: a step to one side and back again, over and
    over. ``side`` is the direction across their view. ``free`` says where on the floor a
    place next to them is, or None when nobody should go there."""
    steps: List[Step] = []
    t, way = start + draw(rng, STEP_REST), rng.choice((-1, 1))
    while True:
        far, goal = draw(rng, STEP_SIDE), None
        for turn in (way, -way):
            turned = side + rng.uniform(-.5, .5)
            goal = goal or free((spot[0] + turn * far * math.cos(turned), spot[1] + turn * far * math.sin(turned)))
        there, wait, back = (0.0 if goal is None else math.dist(goal[:2], spot[:2]) / pace + (RISE + FALL) / 3
                             if pace else 0.0 if rng.random() < .4 else draw(rng, STEP_REST)
                             for pace in (rng.choice((RUN, RUN, QUIET)), 0, rng.choice((RUN, RUN, QUIET))))
        if t + there + wait + back > end:
            return steps
        if goal:
            steps += [Step(t, t + there, Walk([tuple(spot), goal]), 0, math.dist(goal[:2], spot[:2])),
                      Step(t + there + wait, t + there + wait + back, Walk([goal, tuple(spot)]), 0, math.dist(goal[:2], spot[:2]))]
        t, way = t + there + wait + back + draw(rng, STEP_REST), -way if rng.random() < .6 else way
