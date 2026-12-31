"""Whether two people on a map can see each other, on the shapes that stop a player.

Exact, unlike what the map's picture says: a low wall hides nobody, and a window does not
stop a look. Positions are the game's, in centimetres.
"""

import math
from collections import defaultdict
from typing import Dict, List, Sequence, Tuple

import numpy as np

CELL = 100                      # cm; how the shapes are sorted
CLOSE = .002                    # this part of a line at either end may be inside something


class Sight:
    def __init__(self, corners: np.ndarray) -> None:
        """``corners``: the triangles, as an array of (n, 3, 3)."""
        self._at = corners[:, 0]
        self._one, self._two = corners[:, 1] - self._at, corners[:, 2] - self._at
        low = np.floor(corners[:, :, :2].min(axis=1) / CELL).astype(int).tolist()
        high = np.floor(corners[:, :, :2].max(axis=1) / CELL).astype(int).tolist()
        cells: Dict[Tuple[int, int], List[int]] = defaultdict(list)
        for n, ((i0, j0), (i1, j1)) in enumerate(zip(low, high)):
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    cells[i, j].append(n)
        self._cells = {cell: np.array(found) for cell, found in cells.items()}

    def clear(self, a: Sequence[float], b: Sequence[float]) -> bool:
        """Whether nothing solid is between two points."""
        return self.reach(a, b) == 1

    def reach(self, a: Sequence[float], b: Sequence[float]) -> float:
        """How much of the way from one point to another is free, up to 1."""
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = max(1, int(math.hypot(dx, dy) / (CELL * .45)))
        cells = {(math.floor((a[0] + dx * k / n) / CELL), math.floor((a[1] + dy * k / n) / CELL)) for k in range(n + 1)}
        near = [self._cells[cell] for cell in cells if cell in self._cells]
        if not near:
            return 1.0
        found = np.unique(np.concatenate(near))
        start, way = np.asarray(a, dtype=float), np.subtract(b, a, dtype=float)
        one, two, off = self._one[found], self._two[found], start - self._at[found]
        across = np.cross(way, two)
        size = np.einsum("ij,ij->i", one, across)
        real = np.abs(size) > 1e-6                  # or the line runs along the triangle
        size = np.where(real, size, 1)
        v = np.einsum("ij,ij->i", off, across) / size
        turned = np.cross(off, one)
        w = turned @ way / size
        far = np.einsum("ij,ij->i", two, turned) / size
        hit = real & (v >= 0) & (w >= 0) & (v + w <= 1) & (far > CLOSE) & (far < 1 - CLOSE)
        return float(far[hit].min()) if hit.any() else 1.0
