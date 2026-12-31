"""How high the floor is, for the 3D replays: everywhere somebody can walk to from a
spawn, on the shapes that stop a player.

Those shapes are also roofs, invisible ceilings and the ground far below, so a height
only counts when it can be reached on foot, by a jump or by dropping down. The top of a
tall crate counts as well, where there is nothing else: abilities take people there.

Positions are the game's, in centimetres. Pure apart from reading the file.
"""

import heapq
import json
import math
from collections import defaultdict, deque
from functools import lru_cache, partial
from typing import Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from stage_sight import Sight

CELL = 40                       # cm; how finely the way around the map is searched
STAND, KNEE = 150, 60           # a body needs room between these heights above the floor
JUMP, DROP = 125, 500           # how far up and down somebody gets from one cell to the next
LIFT = 7                        # how far the map's walkable surface floats above the ground
STEEP = .68                     # the upward part of a slope nobody can stand on, below it
SAME = 25                       # two floors this close are one
AROUND = 8                      # rings of cells to search for somebody beside the floor
START = 500                     # cm; how far from the known spot the search may begin
SIZE = 15000                    # cm; nothing is played further from the first spot than this
STAIR = 45                      # cm; up or down this much is still walking
LEAP = 300                      # cm of walking that a jump or a drop is worth avoiding
CLIMB = 450                     # how high a crate may be for somebody to get on top of it
EFFORT = 3000                   # cm of walking that this is worth avoiding
SHOULDER = 25                   # cm to either side that a straight line needs free
AHEAD = 60                      # cells a straight line may skip
STEP = 25                       # cm between the points of a way
STRAY = 200                     # cm; how far from the way suggested a cell costs double

Point = Tuple[float, float, float]
Node = Tuple[Tuple[int, int], float]
Patch = Tuple[Point, Point, Point, Point]


class Floors:
    def __init__(self, collision: dict, starts: Sequence[Point], ground: Sequence[Patch] = ()) -> None:
        """``starts``: a spot on the floor, and one more for every part of the map that a
        shut door or a teleporter keeps apart from it. ``ground``: floor that the shapes
        lack, as four corners each, anticlockwise from above."""
        middle = np.asarray(starts[0][:2])
        self._low, self._high = (np.floor((middle + side) / CELL).astype(int) for side in (-SIZE, SIZE))
        self._planes: Dict[Tuple[int, int], List[tuple]] = defaultdict(list)
        solid, solid_up = self._part(collision, "pawn", middle)
        for a, b, c, d in ground:
            solid, solid_up = np.concatenate([solid, [(a, b, c), (a, c, d)]]), np.append(solid_up, (1, 1))
        # The ground itself is missing from the solid shapes in places. The other set has
        # it, a little higher, and no walls.
        ways, ways_up = self._part(collision, "gameplay", middle)
        sight = Sight(solid)
        self.sees, self.reach = sight.clear, sight.reach
        heights = self._heights(np.concatenate([solid[solid_up >= STEEP], ways[ways_up >= STEEP] - (0, 0, LIFT)]))
        walls = self._walls(solid[np.abs(solid_up) < STEEP])
        under = self._heights(solid[solid_up <= -STEEP], stand=False)
        self._reached: Dict[Tuple[int, int], List[float]] = defaultdict(list)
        self._next: Dict[Node, List[Node]] = {}         # where one step leads
        self._tops: Set[Tuple[int, int]] = set()        # the cells of crates
        for start in starts:
            self._walk(heights, walls, under, start)
        self._climb(heights, walls, under)

    def _part(self, collision: dict, name: str, middle) -> Tuple[np.ndarray, np.ndarray]:
        """The triangles of a set that are near enough to matter, and the upward part of each."""
        part = collision["sets"].get(name) or {}
        if not part.get("tris"):
            return np.empty((0, 3, 3)), np.empty(0)
        corners = np.concatenate([self._shape(collision["prims"][part["prim"][n]], part["m"][12 * n:12 * n + 12])
                                  for n in range(part["count"])])
        across = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        size = np.linalg.norm(across, axis=1)
        kept = ((size > 1) & (corners[:, :, :2].min(axis=1) < middle + SIZE).all(axis=1)
                & (corners[:, :, :2].max(axis=1) > middle - SIZE).all(axis=1))
        return corners[kept], across[kept, 2] / size[kept]

    @staticmethod
    def _shape(shape: dict, m: Sequence[float]) -> np.ndarray:
        """The triangles of one shape, in the game's centimetres and with the side that can
        be touched in front. The file has metres, turned, and mirrored shapes inside out."""
        points = np.asarray(shape["pos"], dtype=float).reshape(-1, 3)
        turn = np.asarray(m, dtype=float).reshape(3, 4)
        placed = points @ turn[:, :3].T + turn[:, 3]
        game = np.stack([-placed[:, 2], placed[:, 0], placed[:, 1]], axis=1) * 100
        index = np.asarray(shape.get("idx") or range(len(points)), dtype=int)
        corners = game[index[:len(index) // 3 * 3]].reshape(-1, 3, 3)
        return corners[:, ::-1] if np.linalg.det(turn[:, :3]) < 0 else corners

    def _heights(self, corners: np.ndarray, stand: bool = True) -> Dict[Tuple[int, int], List[float]]:
        """Every height there is to stand on, or to hit one's head on, by cell."""
        heights: Dict[Tuple[int, int], List[float]] = defaultdict(list)
        for a, b, c in corners:
            area = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            low = np.maximum(np.floor(np.minimum(np.minimum(a, b), c)[:2] / CELL).astype(int), self._low)
            high = np.minimum(np.floor(np.maximum(np.maximum(a, b), c)[:2] / CELL).astype(int), self._high)
            i, j = np.meshgrid(np.arange(low[0], high[0] + 1), np.arange(low[1], high[1] + 1), indexing="ij")
            x, y = (i + .5) * CELL, (j + .5) * CELL
            v = ((x - a[0]) * (c[1] - a[1]) - (y - a[1]) * (c[0] - a[0])) / area
            w = ((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])) / area
            z = a[2] + v * (b[2] - a[2]) + w * (c[2] - a[2])
            plane = (*a, *b[:2], *c[:2], b[2] - a[2], c[2] - a[2], area)
            # The cells whose middle is beside it may still have some of it in a corner.
            near = CELL * (abs(b[0] - a[0]) + abs(c[0] - a[0]) + abs(b[1] - a[1]) + abs(c[1] - a[1])) / abs(area)
            for cell in () if not stand else zip(*(k[(v >= -near) & (w >= -near) & (v + w <= 1 + near)].tolist() for k in (i, j))):
                self._planes[cell].append(plane)
            inside = (v >= -1e-3) & (w >= -1e-3) & (v + w <= 1 + 1e-3)
            for p, q, height in zip(i[inside].tolist(), j[inside].tolist(), z[inside].tolist()):
                heights[p, q].append(height)
        return {cell: self._apart(found) for cell, found in heights.items()}

    @staticmethod
    def _walls(corners: np.ndarray) -> Dict[Tuple[int, int], List[Tuple[float, float]]]:
        """What stands in each cell, as heights from and to."""
        walls: Dict[Tuple[int, int], List[Tuple[float, float]]] = defaultdict(list)
        for corner in corners:
            a, b, c = corner
            flat = max(math.hypot(*(q - p)[:2]) for p, q in ((a, b), (b, c), (c, a)))
            n = max(1, int(flat / (CELL / 3)))
            # Along two sides at once: each step is a line up the triangle.
            order = corner[np.argsort((corner[:, :2] @ (max((b - a, c - b, a - c), key=lambda s: math.hypot(*s[:2]))[:2])))]
            low, mid, high = order
            span = np.linspace(0, 1, n + 1)[:, None]
            long = low + (high - low) * span
            reach = np.clip(np.linalg.norm((mid - low)[:2]) / (np.linalg.norm((high - low)[:2]) or 1), 1e-6, 1 - 1e-6)
            short = np.where(span < reach, low + (mid - low) * span / reach,
                             mid + (high - mid) * (span - reach) / (1 - reach))
            for p, q in zip(long.tolist(), short.tolist()):
                walls[math.floor(p[0] / CELL), math.floor(p[1] / CELL)].append((min(p[2], q[2]), max(p[2], q[2])))
        return walls

    @staticmethod
    def _apart(heights: List[float]) -> List[float]:
        heights.sort()
        return [z for k, z in enumerate(heights) if not k or z - heights[k - 1] > SAME]

    @staticmethod
    def _free(walls, under, cell, z: float, top: float) -> bool:
        """Whether a body has room in a cell, coming from ``z`` and standing at ``top`` at most."""
        return not (any(z + KNEE < low < top + STAND for low in under.get(cell, ()))
                    or any(low < top + STAND and high > top + KNEE for low, high in walls.get(cell, ())))

    def _walk(self, heights, walls, under, start: Point) -> None:
        """Find everywhere that can be reached from a spot."""
        free = partial(self._free, walls, under)
        here, rings = (math.floor(start[0] / CELL), math.floor(start[1] / CELL)), START // CELL
        first = min(((abs(z - start[2]) + CELL * math.hypot(i, j), (here[0] + i, here[1] + j), z)
                     for i in range(-rings, rings + 1) for j in range(-rings, rings + 1)
                     for z in heights.get((here[0] + i, here[1] + j), ())
                     if abs(z - start[2]) < STAND and free((here[0] + i, here[1] + j), z, z)), default=None)
        if first is None or first[2] in self._reached.get(first[1], ()):
            return
        reached = self._reached
        reached[first[1]].append(first[2])
        todo = deque([first[1:]])
        while todo:
            (i, j), z = todo.popleft()
            self._next[(i, j), z] = steps = []
            for cell in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                found = heights.get(cell, ())
                land = max((other for other in found if other <= z), default=-math.inf)     # nobody falls through that
                for other in found:
                    if max(land, z - DROP) <= other <= z + JUMP and free(cell, other, max(z, other)):
                        steps.append((cell, other))
                        if other not in reached.get(cell, ()):
                            reached[cell].append(other)
                            todo.append((cell, other))

    def _climb(self, heights, walls, under) -> None:
        """Add the tops of crates beside the floor, where there is no floor yet."""
        def solid(cell, z: float, top: float) -> bool:
            """Not a room with a roof: nobody is on that, they are inside."""
            return not any(z < low < top and low - max((h for h in heights[cell] if h < low), default=z) > STAND
                           for low in under.get(cell, ()))

        todo = deque((cell, z, CLIMB) for cell, found in self._reached.items() for z in found)
        while todo:
            (i, j), z, up = todo.popleft()
            for cell in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if cell in self._reached and cell not in self._tops:
                    if (i, j) in self._tops:                # and down again
                        self._next[(i, j), z] += [(cell, low) for low in self._reached[cell] if z - DROP <= low <= z + STAIR]
                    continue
                for top in heights.get(cell, ()):
                    if not (z + JUMP < top <= z + up if up == CLIMB else abs(top - z) <= JUMP):
                        continue
                    if not self._free(walls, under, cell, top, top) or not solid(cell, z - (0 if up == CLIMB else CLIMB), top):
                        continue
                    self._next[(i, j), z].append((cell, top))
                    if top not in self._reached.get(cell, ()):
                        self._reached[cell].append(top)
                        self._tops.add(cell)
                        self._next[cell, top] = []
                        todo.append((cell, top, JUMP))

    def __bool__(self) -> bool:
        return bool(self._reached)

    def under(self, x: float, y: float) -> List[float]:
        """Every floor at a place, from the lowest up."""
        cell, found = (math.floor(x / CELL), math.floor(y / CELL)), []
        known = self._reached.get(cell)
        if not known:
            return []
        for ax, ay, az, bx, by, cx, cy, up, over, area in self._planes[cell]:
            v = ((x - ax) * (cy - ay) - (y - ay) * (cx - ax)) / area
            w = ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / area
            if v >= -1e-3 and w >= -1e-3 and v + w <= 1 + 1e-3:
                z = az + v * up + w * over
                if any(abs(z - k) < CELL * 1.5 for k in known):
                    found.append(z)
        return self._apart(found) or sorted(known)

    def beside(self, x: float, y: float) -> Tuple[float, float]:
        """The same place, or the nearest one with a floor if it has none. An ability can
        take somebody into a wall. Right at the edge of a crate they stand next to it."""
        def here(x: float, y: float, tops: bool) -> bool:
            return bool(self.under(x, y)) and (tops or (math.floor(x / CELL), math.floor(y / CELL)) not in self._tops)

        for rings, tops in ((range(2), False), (range(AROUND + 1), True)):
            for ring in rings:
                turns = [2 * math.pi * k / (8 * ring) for k in range(8 * ring)]
                spots = [(x + CELL * ring * math.cos(turn), y + CELL * ring * math.sin(turn)) for turn in turns] or [(x, y)]
                found = next((at for at in spots if here(*at, tops)), None)
                if found:
                    return found
        return x, y

    def near(self, x: float, y: float) -> List[float]:
        """The floors at a place, or at the nearest one that has any."""
        found = self.under(x, y)
        for ring in range(1, AROUND + 1) if not found else ():
            for k in range(8 * ring):
                turn = 2 * math.pi * k / (8 * ring)
                found += self.under(x + CELL * ring * math.cos(turn), y + CELL * ring * math.sin(turn))
            if found:
                return self._apart(found)
        return found

    # --- ways ---------------------------------------------------------------

    def _nodes(self, x: float, y: float) -> List[Node]:
        """The floors of the nearest cell that has any."""
        here = math.floor(x / CELL), math.floor(y / CELL)
        for ring in range(AROUND + 1):
            found = [(cell, z) for cell in ((here[0] + i, here[1] + j) for i in range(-ring, ring + 1)
                                            for j in range(-ring, ring + 1) if max(abs(i), abs(j)) == ring)
                     for z in self._reached.get(cell, ())]
            if found:
                return found
        return []

    def _steps(self, node: Node):
        """Where to go from here and what it costs, slantwise too where nothing is cut."""
        here, z = node
        sides = self._next[node]
        beside = CELL * .25 * (4 - min(4, len({cell for cell, _ in sides})))    # not along a wall
        slant: Dict[Node, int] = {}
        for cell, other in sides:
            climbing = cell in self._tops and here not in self._tops
            yield (cell, other), CELL + beside + (EFFORT if climbing else LEAP if abs(other - z) > STAIR else 0)
            if abs(other - z) <= STAIR:
                for far in self._next.get((cell, other), ()):
                    if far[0][0] != here[0] and far[0][1] != here[1] and abs(far[1] - other) <= STAIR:
                        slant[far] = slant.get(far, 0) + 1
        for far, ways in slant.items():
            if ways > 1:
                yield far, CELL * 1.42 + beside

    def way(self, path: Sequence[Tuple[float, ...]]) -> Optional[List[Point]]:
        """How to walk from one end of ``path`` to the other, much the way it goes, with a
        point every step or two. None when nobody can. If the first spot has a height, it
        starts on the floor nearest to that."""
        starts, goals = self._nodes(*path[0][:2]), set(self._nodes(*path[-1][:2]))
        if not starts or not goals:
            return None
        if len(path[0]) > 2:
            starts = [min(starts, key=lambda node: abs(node[1] - path[0][2]))]
        # Onto a crate goes only who wants to be there.
        climbs = any(cell in self._tops for cell, _ in (*starts, *goals))
        path = [at[:2] for at in path]
        wide, near = STRAY // CELL, set()
        for a, b in zip(path, path[1:]):
            n = max(1, int(math.dist(a, b) / STRAY))
            for k in range(n + 1):
                i, j = (math.floor((p + (q - p) * k / n) / CELL) for p, q in zip(a, b))
                near.update((i + di, j + dj) for di in range(-wide, wide + 1) for dj in range(-wide, wide + 1))
        aim = path[-1][0] / CELL - .5, path[-1][1] / CELL - .5
        best: Dict[Node, float] = {start: 0.0 for start in starts}
        before: Dict[Node, Node] = {}
        queue = [(0.0, start) for start in starts]
        end = None
        while queue:
            _, node = heapq.heappop(queue)
            if node in goals:
                end = node
                break
            for other, cost in self._steps(node):
                if other[0] in self._tops and not climbs:
                    continue
                cost = best[node] + cost * (1 if other[0] in near else 2)
                if cost < best.get(other, math.inf):
                    best[other], before[other] = cost, node
                    heapq.heappush(queue, (cost + CELL * math.dist(other[0], aim), other))
        if end is None:
            return None
        nodes = [end]
        while nodes[-1] in before:
            nodes.append(before[nodes[-1]])
        return self._smooth(path[0], nodes[::-1], path[-1])

    def along(self, path: Sequence[Tuple[float, ...]]) -> List[Point]:
        """Exactly the way of ``path``, with the heights that go up and down the least: up a
        rope or along a zipline, where no floor leads."""
        flat = [path[0][:2]]
        for a, b in zip(path, path[1:]):
            n = max(1, round(math.dist(a[:2], b[:2]) / STEP))
            flat += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
        found = [(at, self.under(*at)) for at in flat]
        found[0] = flat[0], [path[0][2]] if len(path[0]) > 2 else self.near(*flat[0])
        found[-1] = flat[-1], self.near(*flat[-1])
        known = [(n, at, heights) for n, (at, heights) in enumerate(found) if heights]
        if not known:
            return [(*at, 0.0) for at in flat]
        costs, before = {z: 0.0 for z in known[0][2]}, []
        for _, _, heights in known[1:]:
            best = {z: min((cost + abs(z - low), low) for low, cost in costs.items()) for z in heights}
            before.append({z: low for z, (_, low) in best.items()})
            costs = {z: cost for z, (cost, _) in best.items()}
        chosen = [min(costs, key=costs.__getitem__)]
        for step in reversed(before):
            chosen.append(step[chosen[-1]])
        heights = np.interp(range(len(flat)), [n for n, _, _ in known], chosen[::-1])
        return [(*at, float(sum(heights[max(0, k - 2):k + 3]) / len(heights[max(0, k - 2):k + 3])) if 0 < k < len(flat) - 1
                 else float(heights[k])) for k, at in enumerate(flat)]

    def _smooth(self, start, nodes: List[Node], end) -> List[Point]:
        """The way through some cells as somebody would walk it: straight wherever that is
        possible, and following the floor up and down."""
        points = [((i + .5) * CELL, (j + .5) * CELL, z) for (i, j), z in nodes]
        points[0], points[-1] = ((*at, self.level(*at, z)) for at, z in ((start, points[0][2]), (end, points[-1][2])))
        if len(points) == 1:
            points = [(*at, self.level(*at, nodes[0][1])) for at in (start, end)]
        kept, k = [points[0]], 0
        while k < len(points) - 1:
            far = min(len(points) - 1, k + AHEAD)
            while far > k + 1 and not self.straight(points[k], points[far]):
                far -= max(1, (far - k) // 8)
            kept.append(points[far])
            k = far
        way: List[Point] = [kept[0]]
        for a, b in zip(kept, kept[1:]):
            n = max(1, round(math.dist(a[:2], b[:2]) / STEP))
            for k in range(1, n + 1):
                x, y = (p + (q - p) * k / n for p, q in zip(a[:2], b[:2]))
                z = self.level(x, y, way[-1][2]) if k < n else b[2]
                way.append((x, y, z))
        heights = [z for _, _, z in way]                    # a stair is a slope to walk on
        for k in range(1, len(way) - 1):
            around = heights[max(0, k - 2):k + 3]
            way[k] = (*way[k][:2], sum(around) / len(around))
        return way

    def straight(self, a: Point, b: Point) -> bool:
        """Whether a straight line stays on one floor, with room for the shoulders."""
        flat = math.dist(a[:2], b[:2])
        n, z = max(1, int(flat / (CELL / 2))), a[2]
        aside = ((b[1] - a[1]) / (flat or 1) * SHOULDER, (a[0] - b[0]) / (flat or 1) * SHOULDER)
        for k in range(1, n + 1):
            x, y = (p + (q - p) * k / n for p, q in zip(a[:2], b[:2]))
            here = min((h for h in self._reached.get((math.floor(x / CELL), math.floor(y / CELL)), ())),
                       key=lambda h: abs(h - z), default=None)
            if here is None or abs(here - z) > STAIR:
                return False
            for side in (-1, 1) if 1 < k < n else ():
                cell = (math.floor((x + side * aside[0]) / CELL), math.floor((y + side * aside[1]) / CELL))
                if not any(abs(h - here) <= STAIR for h in self._reached.get(cell, ())):
                    return False
            z = here
        return abs(z - b[2]) <= STAIR

    def level(self, x: float, y: float, z: float) -> float:
        """The floor there that is nearest to a height, or the height itself."""
        return min(self.under(x, y), key=lambda h: abs(h - z), default=z)


@lru_cache(maxsize=2)
def floors_for(path: str, starts: Tuple[Point, ...], ground: Tuple[Patch, ...] = ()) -> Optional[Floors]:
    try:
        with open(path, encoding="utf-8") as file:
            return Floors(json.load(file), starts, ground) or None
    except (OSError, ValueError, KeyError):
        return None
