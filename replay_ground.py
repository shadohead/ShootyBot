"""One map as a place: its picture, the ways across it, and who was where.

Positions are recorded only at kills, plants and defuses. ``Tracks`` returns
those exactly. Everything between them is a guess: players take the shortest
walkable route at a pace the game allows, wait where nobody sees them and are
in place exactly when the next thing is recorded. Before the first one they come
from their spawn.

Uses Pillow for the map's picture only. Blocking.
"""

import heapq
import math
import random
from bisect import bisect_right
from collections import OrderedDict
from itertools import accumulate, permutations
from typing import Dict, Iterator, List, NamedTuple, Optional, Tuple

from palette import GROUND
from positions import uv
from round_replay import UNITS_PER_METRE, on_map

SIZE = 576                      # the map on the picture, square
FLOOR, SITE, EDGE = (52, 63, 74), (84, 84, 70), (118, 124, 130)
PIPE = (22, 74, 64)             # Bind's teleporters, green as on Riot's map

_ART = 1024                     # map art is square, this many pixels
CELL = 8                        # walking grid, in art pixels
_MARGIN = 26                    # art pixels kept around the playable area

# Riot's label for a spawn isn't always on it, and Summit's is off the map. These
# are where people who had not moved yet stood in saved rounds, in world units.
SPAWNS = {
    "bind": {"attack": (900, 125)},
    "breeze": {"defense": (10_850, 1_400)},
    "summit": {"attack": (350, 5_950)},
    "sunset": {"attack": (-5_550, 500), "defense": (5_700, 0)},
}
# One-way teleporters, from and to, in world units.
TELEPORTERS = {"bind": (((9_100, -7_300), (7_700, 5_860)), ((9_580, 290), (8_970, -1_420)))}
TEAM = 5
APART = 6.5                     # metres between teammates at the start, if there is room


# ---------------------------------------------------------------------------
# The map
# ---------------------------------------------------------------------------

_NEIGHBOURS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


def _largest(cells: set) -> set:
    """The largest connected part of ``cells``: a ledge nobody can walk to would
    leave whoever is recorded near it without a way there."""
    best, left = set(), set(cells)
    while len(left) > len(best):
        part, edge = set(), [left.pop()]
        while edge:
            x, y = edge.pop()
            part.add((x, y))
            near = {(x + i, y + j) for i, j in _NEIGHBOURS[:4]} & left
            left -= near
            edge += near
        best = max(best, part, key=len)
    return best


class Ground:
    """One map's picture in our colours, and which parts can be walked."""

    def __init__(self, art, name: str = "") -> None:
        from PIL import Image, ImageChops
        image, self.transform = art.image, art.transform
        self.spawns = {side: self.place(*at) for side, at in {
            **art.spawns, **SPAWNS.get(name.lower(), {})}.items()}
        self.teleporters = [(self.place(*a), self.place(*b))
                            for a, b in TELEPORTERS.get(name.lower(), ())]
        self._starts: Dict[str, List[Tuple[float, float]]] = {}
        red, green, blue, alpha = image.split()
        light = red.point(lambda v: 255 if v > 190 else 0)
        sites = ImageChops.subtract(red, blue).point(lambda v: 255 if v > 15 else 0)
        # Riot shades raised floor slightly lighter; keep that relief.
        shade = Image.merge("RGB", [red.point(lambda v, c=c: min(255, v * c // 118))
                                    for c in FLOOR])
        shade.paste(SITE, (0, 0), sites)
        shade.paste(EDGE, (0, 0), light)
        pipes = ImageChops.subtract(green, red).point(lambda v: 255 if v > 60 else 0)
        shade.paste(PIPE, (0, 0), pipes)
        picture = Image.new("RGB", image.size, GROUND)
        picture.paste(shade, (0, 0), alpha)

        n = _ART // CELL
        floor = ImageChops.subtract(alpha.point(lambda v: 255 if v > 40 else 0), pipes)
        cells = floor.resize((n, n), Image.BOX).load()
        self.walk = _largest({(x, y) for x in range(n) for y in range(n) if cells[x, y] > 150})
        # Where a step can lead and what it costs. Hugging a wall costs a little
        # extra, which keeps routes in the open, and no step cuts a corner.
        cost = {(x, y): 1 + .25 * sum((x + i, y + j) not in self.walk
                                      for i, j in _NEIGHBOURS) for x, y in self.walk}
        self.steps = {(x, y): [((x + i, y + j), math.hypot(i, j) * cost[x + i, y + j])
                               for i, j in _NEIGHBOURS if (x + i, y + j) in cost
                               and (x + i, y) in cost and (x, y + j) in cost]
                      for x, y in self.walk}
        self.metre = UNITS_PER_METRE * abs(self.transform["xMultiplier"]) * _ART

        # Art has empty borders. Cut to the playable square so the map is as
        # large as it can be.
        xs, ys = zip(*self.walk) if self.walk else ((0, n - 1), (0, n - 1))
        left, top, right, bottom = (CELL * v for v in (
            min(xs), min(ys), max(xs) + 1, max(ys) + 1))
        side = max(right - left, bottom - top) + 2 * _MARGIN
        self.left, self.top = (left + right - side) / 2, (top + bottom - side) / 2
        self.scale = SIZE / side
        self.picture = Image.new("RGB", (SIZE, SIZE), GROUND)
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
            resample=Image.BICUBIC, fillcolor=GROUND)

    def place(self, x: float, y: float) -> Tuple[float, float]:
        """World units to art pixels."""
        u, v = uv({"x": x, "y": y}, self.transform)
        return u * _ART, v * _ART

    def world(self, at) -> Tuple[float, float]:
        """And back."""
        m = self.transform
        return ((at[1] / _ART - m["yScalarToAdd"]) / m["yMultiplier"],
                (at[0] / _ART - m["xScalarToAdd"]) / m["xMultiplier"])

    def pixel(self, at) -> Tuple[float, float]:
        """Art pixels to pixels on the picture."""
        return (at[0] - self.left) * self.scale, (at[1] - self.top) * self.scale

    def clear(self, a, b, walk=None) -> bool:
        """Whether the straight line between two spots stays on the floor."""
        walk, steps = walk or self.walk, max(1, int(math.dist(a, b) / 3))
        return all((int((a[0] + (b[0] - a[0]) * i / steps) // CELL),
                    int((a[1] + (b[1] - a[1]) * i / steps) // CELL)) in walk
                   for i in range(steps + 1))

    def starts(self, side: str) -> List[Tuple[float, float]]:
        """Where a team stands at its spawn: around it, on open floor, and as far
        from each other as there is room for, so that everyone can be seen."""
        if side not in self._starts:
            x, y = self._nearest(self.spawns[side], self.walk)
            middle = (x + .5) * CELL, (y + .5) * CELL
            around = sorted((math.dist(p, middle), p) for p in (
                ((x + .5) * CELL, (y + .5) * CELL) for x, y in self.walk
                if all((x + i, y + j) in self.walk for i, j in _NEIGHBOURS)))
            found, gap = [], APART * self.metre
            while len(found) < TEAM and gap > 1:
                found = []
                for away, p in around:
                    if len(found) == TEAM or away > 3 * APART * self.metre:
                        break
                    if all(math.dist(p, q) >= gap for q in found) and self.clear(middle, p):
                        found.append(p)
                gap *= .8
            self._starts[side] = found + [middle] * (TEAM - len(found))
        return self._starts[side]

    def route(self, a, b, aside: float = 0, avoid=(), room: float = 0
              ) -> Optional[List[Tuple[float, float]]]:
        """The shortest walkable way between two spots, or None without one. It
        takes corners ``aside`` art pixels wider where that fits, and keeps
        ``room`` away from every spot in ``avoid``."""
        walk = {c for c in self.walk if all(math.dist(
            ((c[0] + .5) * CELL, (c[1] + .5) * CELL), p) >= room for p in avoid)} if avoid else self.walk
        path = self._shortest(a, b, walk)
        for k in range(1, len(path) - 1 if path and aside else 0):
            before, corner, after = path[k - 1:k + 2]
            out = [sum((c - p) / (math.dist(corner, q) or 1) for c, p, q in (
                (corner[axis], before[axis], before), (corner[axis], after[axis], after)))
                for axis in (0, 1)]
            size = math.hypot(*out)
            if size > .05:
                wide = corner[0] + out[0] / size * aside, corner[1] + out[1] / size * aside
                if self.clear(before, wide, walk) and self.clear(wide, after, walk):
                    path[k] = wide
        return path

    def _shortest(self, a, b, walk) -> Optional[List[Tuple[float, float]]]:
        if self.clear(a, b, walk):
            return [a, b]
        if not walk:
            return None
        start, goal = self._nearest(a, walk), self._nearest(b, walk)
        best, previous, queue = {start: 0.0}, {}, [(0.0, start)]
        while queue:
            _, here = heapq.heappop(queue)
            if here == goal:
                break
            for there, step in self.steps[here]:
                cost = best[here] + step
                if cost < best.get(there, math.inf) and there in walk:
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
            while j > i + 1 and not self.clear(points[i], points[j], walk):
                j -= 1
            path.append(points[j])
            i = j
        return path

    @staticmethod
    def _nearest(p, walk):
        c = (int(p[0] // CELL), int(p[1] // CELL))
        return c if c in walk else min(
            walk, key=lambda w: (w[0] - c[0]) ** 2 + (w[1] - c[1]) ** 2)


_grounds: "OrderedDict[str, Ground]" = OrderedDict()


def ground_for(name: str, assets) -> Optional[Ground]:
    """The map's ground, keeping the last two maps in memory."""
    if name not in _grounds:
        art = assets.map_art(name)
        if art is None:
            return None
        _grounds[name] = Ground(art, name)
        while len(_grounds) > 2:
            _grounds.popitem(last=False)
    _grounds.move_to_end(name)
    return _grounds[name]


# ---------------------------------------------------------------------------
# Where everyone is
# ---------------------------------------------------------------------------

# Metres a second, as in the game: with a knife out, with a rifle, and quietly.
SPRINT, RUN, WALK = 6.6, 5.4, 2.9
MAX_SPEED = 8.0                 # nobody is on foot faster than this for long
DASH, DASH_SPEED = 15.0, 30.0   # metres an ability can add, and how fast
HOP = 3.0                       # metres somebody just steps, whatever is in between
DROP = 8.0                      # and that a jump over or through something may be
BUY_MS = 30_000                 # before the barriers drop, when people already move
EARLY_MS = 4_000                # nobody leaves the spawn sooner unless they have to
STILL_MS = {"plant": 4_000, "defuse": 7_000}    # how long either takes, on the spot
SIGHT = 45.0                    # metres at which enemies would see each other
NEAR = 12.0                     # and at which they would hear each other through a wall
ROOM = 7.0                      # and that people keep away from an enemy they pass
ELBOW = 4.0                     # or from a teammate they wait with
WAIT_MS = 1_500                 # a shorter wait can be anywhere
TURN_MS = 700                   # to look from one way to another
BLINK_MS = 300                  # to be gone in one place and there in another


class Spot(NamedTuple):
    at: Tuple[float, float]     # art pixels
    angle: Optional[float]      # facing on the picture, radians
    shown: float = 1            # less than 1 in the middle of a teleport


class Point(NamedTuple):
    """Something recorded, or where a player begins."""
    t: int
    at: Tuple[float, float]
    angle: Optional[float]
    died: bool = False
    still: int = 0              # ms they were busy here before it


class Walk:
    """A way, and how far along it someone is at which time."""

    def __init__(self, path, stops=()) -> None:
        self.path = path
        self.marks = [0.0, *accumulate(math.dist(a[:2], b[:2]) for a, b in zip(path, path[1:]))]
        self.length = self.marks[-1]
        self.stops = stops      # (ms, art pixels along the way), in order

    def along(self, far: float) -> Tuple[float, float]:
        k = bisect_right(self.marks, far) - 1
        if k < 0 or k >= len(self.path) - 1:
            return self.path[0 if k < 0 else -1]
        a, b = self.path[k], self.path[k + 1]
        part = (far - self.marks[k]) / (self.marks[k + 1] - self.marks[k])
        return tuple(p + (q - p) * part for p, q in zip(a, b))

    def far(self, t: float) -> float:
        for (t0, a), (t1, b) in zip(self.stops, self.stops[1:]):
            if t < t1:
                return a + (b - a) * max(0, t - t0) / (t1 - t0)
        return self.stops[-1][1]

    def heading(self, t: float, metre: float) -> Optional[float]:
        """Which way they walk or, while they wait, will: over a step or two, so
        that a corner is a turn and not a snap. None when they don't move."""
        far = self.far(t)
        a, b = self.along(far - 1.2 * metre), self.along(far + 2.5 * metre)
        return (math.atan2(b[1] - a[1], b[0] - a[0]) if math.dist(a, b) > .2 * metre else None)


class Leg(NamedTuple):
    """From one point to the next. With a teleport it is two walks, the second
    from ``cut`` on."""
    first: Walk
    second: Optional[Walk] = None
    cut: float = 0


def _turned(a: Optional[float], b: Optional[float], part: float) -> Optional[float]:
    """From facing ``a`` to facing ``b``, the short way round."""
    if a is None or b is None:
        return b if a is None else a
    part = min(1.0, max(0.0, part))
    return a + ((b - a + math.pi) % (2 * math.pi) - math.pi) * part * part * (3 - 2 * part)


class Tracks:
    """Every player's recorded positions in one round, and the ways between.

    ``sides`` is attack or defense per player. With it everyone starts at their
    spawn at ``start``, which is before 0:00 when somebody was in place sooner
    than they could have run there: people take up positions while buying. Without
    it they wait where they are first seen.

    A position in Iso's arena is on no map, so it counts as not recorded, and
    whoever dies there falls where they were last seen.
    """

    def __init__(self, events, ground: Ground, sides=None) -> None:
        self.ground, self.sides = ground, sides
        self.points: Dict[int, List[Point]] = {}
        self.deaths: List[Tuple[int, int, Tuple[float, float]]] = []
        self._recorded: Dict[int, Dict[int, Tuple[float, float]]] = {}
        for e in events:
            for i, x, y, facing in e["p"]:
                if on_map(x, y):
                    angle = None if facing is None else math.atan2(
                        -math.cos(facing), math.sin(facing))
                    self._add(i, Point(e["t"], ground.place(x, y), angle, still=STILL_MS.get(
                        e["k"], 0) if i == e["a"] else 0))
            if e["k"] == "kill" and "at" in e:
                i, seen = e["v"], self.points.get(e["v"])
                if on_map(*e["at"]):
                    at = ground.place(*e["at"])
                elif seen:
                    at = seen[-1].at
                elif sides and sides[i] in ground.spawns:
                    at = ground.starts(sides[i])[i % TEAM]
                else:               # and never seen on the map before it
                    continue
                self._add(i, Point(e["t"], at, None, True))
                self.deaths.append((e["t"], i, at))
        self._waits: Dict[int, Dict[int, Tuple[float, float]]] = {}
        self._legs: Dict[Tuple[int, int], Leg] = {}
        self.start = 0.0
        self._open()
        for i, n in sorted(((i, n) for i, points in self.points.items()
                            for n in range(len(points) - 1)),
                           key=lambda leg: (self.points[leg[0]][leg[1] + 1].t, leg)):
            if (i, n) not in self._legs and not self.points[i][n].died:
                self._legs[i, n] = self._between(i, *self.points[i][n:n + 2])
        self._times = {i: [p.t for p in points] for i, points in self.points.items()}

    def _add(self, i: int, point: Point) -> None:
        points = self.points.setdefault(i, [])
        self._recorded.setdefault(point.t, {})[i] = point.at
        if points and points[-1].t == point.t:
            if point.died:
                points[-1] = point._replace(angle=points[-1].angle)
            return
        points.append(point)

    # -- the ways ---------------------------------------------------------------

    def _open(self) -> None:
        """From the spawns to where everyone is first seen."""
        ground = self.ground
        begin = {i: points[0] for i, points in self.points.items() if points[0].t > 0}
        teams, ways, paces = [], {}, {}
        for side in ("attack", "defense"):
            team = [i for i in begin if self.sides and self.sides[i] == side]
            if not team or side not in ground.spawns:
                continue
            spots, toward, need = ground.starts(side), {}, {}
            for i in team:
                way = Walk(ground.route(ground.spawns[side], begin[i].at) or [begin[i].at])
                toward[i] = way.along(2 * APART * ground.metre)
                need[i] = way.length / begin[i].t
            # Whoever goes left starts on the left, and whoever is in a hurry in front.
            team.sort(key=lambda i: -need[i])
            order = min(permutations(spots, len(team)), key=lambda order: sum(
                math.dist(at, toward[i]) * (need[i] + .001) for i, at in zip(team, order))
                ) if len(team) <= TEAM else [spots[k % TEAM] for k in range(len(team))]
            for i, at in zip(team, order):
                way = self._way(i, at, begin[i].at, self.start, begin[i].t)
                if way:
                    ways[i] = way
                    paces[i] = self._pace(
                        SPRINT * random.Random(i * 31 + begin[i].t).uniform(.95, 1))
                    self.start = min(self.start, begin[i].t - 500 - Walk(way).length / paces[i])
            teams.append([i for i in team if i in ways])
        self.start = max(self.start, -BUY_MS)
        for team in teams:
            go = {i: max(self.start, min(begin[i].t - Walk(ways[i]).length / paces[i],
                                         max(self.start, -EARLY_MS))) for i in team}
            # At one pace they stay a team and don't run through each other.
            together = max((1.3 * Walk(ways[i]).length / (begin[i].t - go[i]) for i in team),
                           default=0)
            for k, i in enumerate(team):
                late = 300 * k + 200 * random.Random(i * 7_919 + begin[i].t).random()
                walk = self._walk(i, ways[i], go[i], begin[i], paces[i], together, late)
                walk.stops.insert(0, (self.start, 0.0))
                self._legs[i, 0] = Leg(walk)
        for i, point in begin.items():
            self.points[i].insert(0, Point(self.start, ways[i][0] if i in ways else point.at, None))

    def _pace(self, speed: float) -> float:
        """Metres a second as art pixels a millisecond."""
        return speed * self.ground.metre / 1000

    def _foes(self, i, t0: float, t1: float) -> List[Tuple[float, float]]:
        """Where the other team is recorded at either end of a stretch, and where
        those already sent on their way wait in between."""
        return [at for spots in (self._recorded.get(t0), self._recorded.get(t1), self._waits.get(t1))
                for j, at in (spots or {}).items() if self.sides and self.sides[j] != self.sides[i]]

    def _way(self, i, a, b, t0: float, t1: float, hurry: bool = False):
        """The path, straight for a mere step: a recorded spot can be on the far
        side of a thin wall or on top of a box.

        Without a ``hurry`` teammates take corners differently, and it keeps out
        of enemies' way if there is another one that is not much longer: walking
        right past each other would have been a fight, and all of those are
        recorded."""
        ground = self.ground
        if math.dist(a, b) <= HOP * ground.metre:
            return [a, b]
        if hurry:
            return ground.route(a, b)
        aside, room = (i % TEAM) * .5 * ground.metre, ROOM * ground.metre
        path = ground.route(a, b, aside)
        foes = [at for at in self._foes(i, t0, t1) if math.dist(at, a) > room < math.dist(at, b)]
        if path and foes:
            walk = Walk(path)
            steps = [walk.along(far) for far in range(0, int(walk.length), int(room / 3) or 1)]
            foes = [at for at in foes if any(
                math.dist(at, p) < room and ground.clear(at, p) for p in steps)]
            around = foes and ground.route(a, b, aside, foes, room)
            if around and Walk(around).length <= 1.5 * walk.length:
                return around
        return path

    def _can(self, length: float, ms: float) -> bool:
        """Whether anyone gets that far in that time without a teleport."""
        metres, seconds = length / self.ground.metre, ms / 1000
        return metres <= HOP or metres <= min(DASH + MAX_SPEED * seconds, DASH_SPEED * seconds)

    def _walk(self, i, path, t0: float, to: Point, fastest: float, slowest: float = 0,
              late: Optional[float] = None) -> Walk:
        """Along ``path`` at a pace the game knows, setting off ``late`` ms after
        ``t0``. With time to spare they stop where no enemy sees them, and take
        the last steps so as to arrive on time."""
        walk = Walk(path)
        length = walk.length
        if not length:
            walk.stops = [(t0, 0.0)]
            return walk
        ready = max(min(to.t, t0 + length / fastest), to.t - to.still)
        need = length / (ready - t0)
        pace = max(need, min(fastest, max(self._pace(WALK), slowest, 1.3 * need)))
        spare = ready - t0 - length / pace
        go = t0 + (min(late, spare) if late is not None else
                   .4 * spare * random.Random(i * 7_919 + int(to.t)).random())
        back = self._hidden(i, walk, t0, to.t) if spare > WAIT_MS else 0
        walk.stops = [(t0, 0.0), (go, 0.0), (go + (length - back) / pace, length - back),
                      (ready - back / pace, length - back), (ready, length), (to.t, length)]
        return walk

    def _hidden(self, i, walk: Walk, t0: float, t1: float) -> float:
        """How far before the end of a way to wait: as near as no enemy sees
        or hears and no teammate waits already, or else where the nearest enemy
        who does is farthest off. Standing there face to face would look like a fight nobody
        recorded."""
        ground, foes = self.ground, self._foes(i, t0, t1)
        mates = [at for j, at in self._waits.get(t1, {}).items()
                 if self.sides and self.sides[j] == self.sides[i]]
        best, back = (-1.0, False, 0.0), 0.0
        while foes or mates:
            at = walk.along(walk.length - back)
            gaps = [(math.dist(at, foe) / ground.metre, foe) for foe in foes]
            near = min((gap for gap, foe in gaps if gap < NEAR or
                        gap < SIGHT and ground.clear(at, foe)), default=math.inf)
            free = all(math.dist(at, mate) > ELBOW * ground.metre for mate in mates)
            if (near, free) > best[:2]:
                best = near, free, back
            if (near == math.inf and free) or back == walk.length:
                break
            back = min(walk.length, back + 2 * ground.metre)
        self._waits.setdefault(t1, {})[i] = walk.along(walk.length - best[2])
        return best[2]

    def _between(self, i, a: Point, b: Point) -> Leg:
        ground, ms = self.ground, b.t - a.t
        run = self._pace(RUN * random.Random(i * 31 + b.t).uniform(.9, 1))
        path = self._way(i, a.at, b.at, a.t, b.t)
        if path and Walk(path).length <= run * ms:
            return Leg(self._walk(i, path, a.t, b, run))
        path = self._way(i, a.at, b.at, a.t, b.t, True)
        ways = [((path,), path)]
        for entry, way_out in ground.teleporters:
            one, two = (self._way(i, *ends, a.t, b.t, True)
                        for ends in ((a.at, entry), (way_out, b.at)))
            ways.insert(0, ((one, two), one and two))
        if math.dist(a.at, b.at) <= DROP * ground.metre:
            ways.append((([a.at, b.at],), True))
        ways = [(parts, sum(Walk(part).length for part in parts)) for parts, there in ways if there]
        parts, far = next((way for way in ways if way[1] <= run * ms),
                          next((way for way in ways if self._can(way[1], ms)), ((), 0)))
        if len(parts) == 1:
            return Leg(self._walk(i, parts[0], a.t, b, run))
        if parts:
            one, two = parts
            edge = min(BLINK_MS / 2, ms / 4)        # both walks take some time
            cut = a.t + min(max(ms * Walk(one).length / (far or 1), edge), ms - edge)
            return Leg(self._walk(i, one, a.t, Point(cut, one[-1], None), run),
                       self._walk(i, two, cut, b, run), cut)
        # Nobody walks that, so they are gone here and there again, at a time
        # when the video runs at normal speed.
        cut = b.t - 1.5 * BLINK_MS if ms > 3 * BLINK_MS else (a.t + b.t) / 2
        return Leg(Walk([a.at], [(a.t, 0.0)]), Walk([b.at], [(cut, 0.0)]), cut)

    def walks(self, i) -> Iterator[Tuple[Walk, float, float]]:
        """Every walk of a player, with when it begins and when it has to be over."""
        for n, (a, b) in enumerate(zip(self.points[i], self.points[i][1:])):
            leg = self._legs.get((i, n))
            if leg:
                yield leg.first, a.t, leg.cut if leg.second else b.t
                if leg.second:
                    yield leg.second, leg.cut, b.t

    # -- any instant --------------------------------------------------------------

    def at(self, t: float) -> Dict[int, Spot]:
        """Everyone on the map at ``t``, including anyone dying right then.

        After their last recorded position a survivor stays put."""
        result = {}
        for i, points in self.points.items():
            n = bisect_right(self._times[i], t) - 1
            if n < 0:
                continue
            here = points[n]
            if here.t == t:
                result[i] = Spot(here.at, self._facing(i, n, t) if here.angle is None and not
                                 here.died else here.angle)
            elif not here.died:
                result[i] = (self._moving(i, n, t) if n + 1 < len(points)
                             else Spot(here.at, here.angle))
        return result

    def _moving(self, i, n, t) -> Spot:
        leg = self._legs[i, n]
        walk = leg.second if leg.second and t >= leg.cut else leg.first
        a, b = self.points[i][n:n + 2]
        half = min(BLINK_MS / 2, leg.cut - a.t, b.t - leg.cut) if leg.second else 0
        return Spot(walk.along(walk.far(t)), self._facing(i, n, t),
                    min(1, abs(t - leg.cut) / half) if half else 1)

    def _facing(self, i, n, t) -> Optional[float]:
        """As recorded at both ends, and the way they are going in between."""
        if n + 1 == len(self.points[i]):
            return None
        (a, b), leg = self.points[i][n:n + 2], self._legs[i, n]
        walk = leg.second if leg.second and t >= leg.cut else leg.first
        turn = min(TURN_MS, (b.t - a.t) / 2)
        way = walk.heading(t, self.ground.metre)
        if way is None:
            return _turned(a.angle, b.angle, (t - b.t + turn) / turn)
        leave = next((t1 for (t1, _), (_, far) in zip(walk.stops, walk.stops[1:]) if far), a.t)
        there = next(t1 for t1, far in walk.stops if far == walk.length)
        angle = way
        if a.angle is not None and walk is leg.first:
            angle = _turned(a.angle, angle, (t - max(a.t, leave - turn)) / turn)
        if b.angle is not None and walk is (leg.second or leg.first):
            angle = _turned(angle, b.angle, (t - min(there, b.t - turn)) / turn)
        return angle
