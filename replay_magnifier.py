"""When a round's video magnifies a fight, what it magnifies and where that goes.

Many kills happen with people on top of each other, where the whole map is too
small to tell them apart. Those get a magnifier beside the fight. The map itself
never moves, so a lurker or the other half of a split stays in sight all along.
"""

import math
from typing import List, NamedTuple, Optional, Tuple

from replay_ground import CELL, SIZE

CLOSE = 50                      # px between killer and victim, on the map
CROWDED = 24                    # px from either of them to someone else
NEAR = 40                       # others this close belong in the magnifier
GLASS = 220                     # px, how large the magnifier is
FILL = .55                      # how much of it those people take up
MAX_ZOOM, MIN_ZOOM = 3.5, 2.0   # less than MIN_ZOOM is not worth a magnifier
GAP_MS = 2_000                  # kills this close together can share one
LEAD_MS = 500                   # it is up this long before the kill
LINGER_MS = 300                 # and stays this long after it
FADE_MS = 200
_EDGE = 6                       # px kept free around it


class View(NamedTuple):
    """A square of the map's picture, in its pixels, and how large it is drawn."""
    left: float
    top: float
    size: float
    side: int

    @property
    def zoom(self) -> float:
        return self.side / self.size

    def holds(self, points) -> bool:
        """Are they all well inside it, with room for a name?"""
        edge = self.size * .15
        return all(self.left + edge <= x <= self.left + self.size - edge
                   and self.top + edge <= y <= self.top + self.size - edge for x, y in points)


WIDE = View(0, 0, SIZE, SIZE)


def _around(points) -> View:
    xs, ys = zip(*points)
    spread = max(max(xs) - min(xs), max(ys) - min(ys))
    size = max(spread / FILL, GLASS / MAX_ZOOM)
    return View((min(xs) + max(xs) - size) / 2, (min(ys) + max(ys) - size) / 2, size, GLASS)


def crowd(killer, victim, others) -> Optional[List[Tuple[float, float]]]:
    """Who to magnify when a kill is too tight to read on the map, or None."""
    pair = [killer, victim]

    def away(p):
        return min(math.dist(p, q) for q in pair)
    if math.dist(killer, victim) >= CLOSE and all(away(p) >= CROWDED for p in others):
        return None
    for points in (pair + [p for p in others if away(p) < NEAR], pair):
        if _around(points).zoom >= MIN_ZOOM:
            return points
    return None


class Magnifier:
    """One fight's: up from ``start`` to ``end`` in the video."""

    def __init__(self, start: float, end: float, points) -> None:
        self.start, self.end, self.points = start, end, points
        self.view = _around(points)
        self.at = (_EDGE, _EDGE)        # its top left corner on the map

    def strength(self, video: float) -> float:
        """0 when it is away, 1 when it is fully there."""
        return max(0.0, min(1.0, (video - self.start) / FADE_MS, (self.end - video) / FADE_MS))


class Magnifiers:
    def __init__(self, story, pace, tracks) -> None:
        self.of: List[Optional[Magnifier]] = []         # the one each beat is shown in
        self.all: List[Magnifier] = []
        for beat, start, end in zip(story.beats, pace.beats, pace.ends):
            self.of.append(self._for(beat, start, end, tracks))
        for one, after in zip(self.all, self.all[1:]):  # never two at once
            one.end = min(one.end, after.start + LEAD_MS)
            after.start = max(after.start, one.end)
        for one in self.all:
            self._put(one, pace, tracks)

    def _for(self, beat, start, end, tracks) -> Optional[Magnifier]:
        spots = {i: tracks.ground.pixel(s.at) for i, s in tracks.at(beat.t).items()}
        if beat.kind != "kill" or beat.actor == beat.victim or not (
                beat.actor in spots and beat.victim in spots):
            return None
        pair = [spots[beat.actor], spots[beat.victim]]
        points = crowd(*pair, [at for i, at in spots.items() if i not in beat.fallen
                               and i not in (beat.actor, beat.victim)])
        last = self.all[-1] if self.all else None
        if last and start - last.end < GAP_MS:
            both = _around(last.points + (points or pair))
            if last.view.holds(points or pair) or (points and both.zoom >= MIN_ZOOM):
                if not last.view.holds(points or pair):
                    last.points, last.view = last.points + points, both
                last.end = end + LINGER_MS
                return last
        if not points:
            return None
        self.all.append(Magnifier(start - LEAD_MS, end + LINGER_MS, points))
        return self.all[-1]

    @staticmethod
    def _put(one: Magnifier, pace, tracks) -> None:
        """At the side of the map, off the fight itself, where it hides the
        fewest people and then the least of the map."""
        ground, view = tracks.ground, one.view
        steps = max(2, math.ceil((one.end - one.start) / 250))
        people = []
        for k in range(steps + 1):
            t, _ = pace.at(max(0, one.start + (one.end - one.start) * k / steps))
            people += [ground.pixel(s.at) for s in tracks.at(t).values()]
        floor = [ground.pixel(((x + .5) * CELL, (y + .5) * CELL)) for x, y in ground.walk
                 if x % 2 == y % 2 == 0]                # a quarter of it is enough to compare
        room = SIZE - GLASS - _EDGE

        def cost(at):
            def inside(p, edge):
                return (at[0] - edge < p[0] < at[0] + GLASS + edge
                        and at[1] - edge < p[1] < at[1] + GLASS + edge)
            across, down = (max(0, min(a + GLASS, b + view.size) - max(a, b))
                            for a, b in zip(at, view))
            return (across * down > 0, sum(inside(p, 12) for p in people),
                    sum(inside(p, 0) for p in floor))
        one.at = min(((x, _EDGE + (room - _EDGE) * k / 4) for x in (_EDGE, room)
                      for k in range(5)), key=cost)

    def at(self, video: float) -> Tuple[Optional[Magnifier], float]:
        """The one to show ``video`` ms into the video, and how strongly."""
        return max(((one, one.strength(video)) for one in self.all),
                   key=lambda shown: shown[1], default=(None, 0.0))
