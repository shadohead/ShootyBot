"""One map as a place: its picture, the ways across it, and who was where.

Positions are recorded only at kills, plants and defuses. ``Tracks`` returns
those exactly, and between them moves players along the shortest walkable
route at an even pace. That is an estimate, and ``Spot.guess`` says how far it
is from the last or next recorded position so a picture can show it as one.

Uses Pillow for the map's picture only. Blocking.
"""

import heapq
import math
import threading
from collections import OrderedDict
from typing import Dict, List, NamedTuple, Optional, Tuple

from positions import uv
from round_replay import UNITS_PER_METRE

SIZE = 576                      # the map on the picture, square
MAX_SPEED = 8.0                 # metres a second; faster means a teleport
BG, FLOOR, SITE, EDGE = (26, 26, 25), (62, 62, 60), (84, 80, 58), (120, 119, 114)

_ART = 1024                     # map art is square, this many pixels
CELL = 8                        # walking grid, in art pixels
_MARGIN = 26                    # art pixels kept around the playable area


# ---------------------------------------------------------------------------
# The map
# ---------------------------------------------------------------------------

_NEIGHBOURS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


class Ground:
    """One map's picture in our colours, and which parts can be walked."""

    def __init__(self, art) -> None:
        from PIL import Image, ImageChops
        image, self.transform = art.image, art.transform
        self.spawns = {side: self.place(*at) for side, at in art.spawns.items()}
        red, _, blue, alpha = image.split()
        light = red.point(lambda v: 255 if v > 190 else 0)
        sites = ImageChops.subtract(red, blue).point(lambda v: 255 if v > 15 else 0)
        # Riot shades raised floor slightly lighter; keep that relief.
        shade = Image.merge("RGB", [red.point(lambda v, c=c: min(255, v * c // 118))
                                    for c in FLOOR])
        shade.paste(SITE, (0, 0), sites)
        shade.paste(EDGE, (0, 0), light)
        picture = Image.new("RGB", image.size, BG)
        picture.paste(shade, (0, 0), alpha)

        n = _ART // CELL
        cells = alpha.point(lambda v: 255 if v > 40 else 0).resize((n, n), Image.BOX).load()
        self.walk = {(x, y) for x in range(n) for y in range(n) if cells[x, y] > 150}
        # Hugging a wall costs a little extra, which keeps routes in the open.
        self.cost = {(x, y): 1 + .25 * sum((x + i, y + j) not in self.walk
                                           for i, j in _NEIGHBOURS) for x, y in self.walk}
        self.metre = UNITS_PER_METRE * abs(self.transform["xMultiplier"]) * _ART

        # Art has empty borders. Cut to the playable square so the map is as
        # large as it can be.
        xs, ys = zip(*self.walk) if self.walk else ((0, n - 1), (0, n - 1))
        left, top, right, bottom = (CELL * v for v in (
            min(xs), min(ys), max(xs) + 1, max(ys) + 1))
        side = max(right - left, bottom - top) + 2 * _MARGIN
        self.left, self.top = (left + right - side) / 2, (top + bottom - side) / 2
        self.scale = SIZE / side
        self.picture = Image.new("RGB", (SIZE, SIZE), BG)
        whole = picture.resize((round(_ART * self.scale),) * 2, Image.LANCZOS)
        self.picture.paste(whole, (round(-self.left * self.scale), round(-self.top * self.scale)))
        self._art = picture         # as sharp as it comes, to magnify

    def view(self, left: float, top: float, size: float, side: int):
        """A square of the picture, given in its pixels, ``side`` pixels large."""
        from PIL import Image
        if (left, top, size, side) == (0, 0, SIZE, SIZE):
            return self.picture
        step = size / side / self.scale
        return self._art.transform(
            (side, side), Image.AFFINE,
            (step, 0, self.left + left / self.scale, 0, step, self.top + top / self.scale),
            resample=Image.BICUBIC, fillcolor=BG)

    def place(self, x: float, y: float) -> Tuple[float, float]:
        """World units to art pixels."""
        u, v = uv({"x": x, "y": y}, self.transform)
        return u * _ART, v * _ART

    def pixel(self, at) -> Tuple[float, float]:
        """Art pixels to pixels on the picture."""
        return (at[0] - self.left) * self.scale, (at[1] - self.top) * self.scale

    def clear(self, a, b) -> bool:
        steps = max(1, int(math.dist(a, b) / 3))
        return all((int((a[0] + (b[0] - a[0]) * i / steps) // CELL),
                    int((a[1] + (b[1] - a[1]) * i / steps) // CELL)) in self.walk
                   for i in range(steps + 1))

    def route(self, a, b) -> Optional[List[Tuple[float, float]]]:
        """The shortest walkable way between two spots, or None without one."""
        if self.clear(a, b):
            return [a, b]
        if not self.walk:
            return None
        start, goal = self._cell(a), self._cell(b)
        best, previous, queue = {start: 0.0}, {}, [(0.0, start)]
        while queue:
            _, here = heapq.heappop(queue)
            if here == goal:
                break
            for i, j in _NEIGHBOURS:
                there = (here[0] + i, here[1] + j)
                if there not in self.walk or (
                        i and j and ((there[0], here[1]) not in self.walk
                                     or (here[0], there[1]) not in self.walk)):
                    continue
                cost = best[here] + math.hypot(i, j) * self.cost[there]
                if cost < best.get(there, math.inf):
                    best[there], previous[there] = cost, here
                    heapq.heappush(queue, (cost + math.dist(there, goal), there))
        if goal not in best:
            return None
        cells = [goal]
        while cells[-1] != start:
            cells.append(previous[cells[-1]])
        points = [a] + [((x + .5) * CELL, (y + .5) * CELL) for x, y in reversed(cells)] + [b]
        path, i = [a], 0
        while i < len(points) - 1:      # pull the string tight
            j = len(points) - 1
            while j > i + 1 and not self.clear(points[i], points[j]):
                j -= 1
            path.append(points[j])
            i = j
        return path

    def _cell(self, p):
        c = (int(p[0] // CELL), int(p[1] // CELL))
        return c if c in self.walk else min(
            self.walk, key=lambda w: (w[0] - c[0]) ** 2 + (w[1] - c[1]) ** 2)


def _length(path) -> float:
    return sum(math.dist(a, b) for a, b in zip(path, path[1:]))


def _along(path, fraction: float):
    left = _length(path) * fraction
    for a, b in zip(path, path[1:]):
        step = math.dist(a, b)
        if step and left <= step:
            return a[0] + (b[0] - a[0]) * left / step, a[1] + (b[1] - a[1]) * left / step
        left -= step
    return path[-1]


_grounds: "OrderedDict[str, Ground]" = OrderedDict()
_grounds_lock = threading.Lock()        # stills and videos have a thread each


def ground_for(name: str, assets) -> Optional[Ground]:
    """The map's ground, keeping the last two maps in memory."""
    with _grounds_lock:
        if name not in _grounds:
            art = assets.map_art(name)
            if art is None:
                return None
            _grounds[name] = Ground(art)
            while len(_grounds) > 2:
                _grounds.popitem(last=False)
        _grounds.move_to_end(name)
        return _grounds[name]


# ---------------------------------------------------------------------------
# Where everyone is
# ---------------------------------------------------------------------------

class Spot(NamedTuple):
    at: Tuple[float, float]     # art pixels
    angle: Optional[float]      # facing on the picture, radians
    guess: float                # ms to the nearest recorded position, 0 = recorded


class Tracks:
    """Every player's recorded positions in one round, and the ways between.

    Nothing is recorded before the first kill or plant. With ``sides`` (attack
    or defense per player) everyone starts that stretch at their spawn; without
    them, as in overtime rounds, they wait where they are first seen.
    """

    def __init__(self, events, ground: Ground, sides=None) -> None:
        self.ground = ground
        self.points: Dict[int, List[Tuple[int, Tuple[float, float], Optional[float], bool]]] = {}
        self.deaths: List[Tuple[int, int, Tuple[float, float]]] = []
        for e in events:
            for i, x, y, facing in e["p"]:
                angle = None if facing is None else math.atan2(-math.cos(facing), math.sin(facing))
                self._add(i, e["t"], ground.place(x, y), angle, False)
            if e["k"] == "kill" and "at" in e:
                at = ground.place(*e["at"])
                self._add(e["v"], e["t"], at, None, True)
                self.deaths.append((e["t"], e["v"], at))
        self.assumed = set()    # players whose first point is made up
        for i, points in self.points.items():
            if points[0][0] > 0:
                spawn = sides and ground.spawns.get(sides[i])
                start = self._beside(spawn, i) if spawn else points[0][1]
                points.insert(0, (0, start, None, False))
                self.assumed.add(i)
        self._legs: Dict[Tuple[int, int], Optional[List[Tuple[float, float]]]] = {}

    def _beside(self, spawn, i):
        """Spread a team out around its spawn, staying on the floor."""
        turn = 2 * math.pi * (i % 5) / 5
        at = (spawn[0] + 3 * self.ground.metre * math.cos(turn),
              spawn[1] + 3 * self.ground.metre * math.sin(turn))
        return at if self.ground.clear(spawn, at) else spawn

    def _add(self, i, t, at, angle, died) -> None:
        points = self.points.setdefault(i, [])
        if points and points[-1][0] == t:
            if died:
                points[-1] = (t, at, points[-1][2], True)
            return
        points.append((t, at, angle, died))

    def at(self, t: float) -> Dict[int, Spot]:
        """Everyone on the map at ``t``, including anyone dying right then.

        After their last recorded position a survivor stays put, as a guess."""
        result = {}
        for i, points in self.points.items():
            before = after = None
            for n, point in enumerate(points):
                if point[0] <= t:
                    before = n
                elif after is None:
                    after = n
            if before is None:
                continue
            t0, at0, angle0, died = points[before]
            if t0 == t and not (before == 0 and i in self.assumed):
                result[i] = Spot(at0, angle0, 0)
            elif not died and after is not None:
                t1, at1, _, _ = points[after]
                result[i] = self._between(i, before, t, t0, at0, t1, at1)
            elif not died:
                result[i] = Spot(at0, angle0, t - t0)
        return result

    def _between(self, i, n, t, t0, at0, t1, at1) -> Spot:
        guess, part = min(t - t0, t1 - t), (t - t0) / (t1 - t0)
        if n == 0 and i in self.assumed:
            guess = t1 - t
        if (i, n) not in self._legs:
            path = self.ground.route(at0, at1)
            if path and _length(path) / self.ground.metre / ((t1 - t0) / 1000) > MAX_SPEED:
                path = None
            self._legs[i, n] = path
        path = self._legs[i, n]
        if path is None:        # a teleport: show both ends, never a slide
            return Spot(at0 if part < .5 else at1, None, guess)
        here, ahead = _along(path, part), _along(path, min(1, part + .04))
        angle = (math.atan2(ahead[1] - here[1], ahead[0] - here[0])
                 if math.dist(here, ahead) > 1 else None)
        return Spot(here, angle, guess)
