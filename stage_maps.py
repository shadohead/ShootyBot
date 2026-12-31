"""The maps there is a 3D version of, for ``stage_floor`` and ``stage_video``."""

from typing import Dict, NamedTuple, Tuple

Point = Tuple[float, float, float]


class StageMap(NamedTuple):
    file: str                   # the game's own name for it, which its files have
    starts: Tuple[Point, ...]   # spots on its floor: see stage_floor.Floors
    ground: Tuple[Tuple[Point, Point, Point, Point], ...] = ()      # floor its file lacks


# In the game's centimetres. A second spot is for a part of the map behind a shut door or
# up a rope.
MAPS: Dict[str, StageMap] = {
    "Abyss": StageMap("infinity", ((950, 4950, 800),)),
    "Ascent": StageMap("ascent", ((60, 50, 200),)),
    "Bind": StageMap("duality", ((6113, 3159, 110),)),
    "Corrode": StageMap("rook", ((-25, 5675, 300),)),
    "Fracture": StageMap("canyon", ((3810, -1235, 303), (9705, 2967, 763)), (       # the sand outside
        ((10250, 1250, 550), (11150, 1250, 550), (11150, 3050, 550), (10250, 3050, 550)),
        ((11150, 1150, 550), (12480, 1150, 453), (12480, 2200, 453), (11150, 2200, 550)))),
    "Haven": StageMap("triad", ((1742, -2643, 300),)),
    "Icebox": StageMap("port", ((-3925, -4450, 585), (363, 3595, 1250))),
    "Lotus": StageMap("jam", ((9687, 1698, 500),)),
    "Pearl": StageMap("pitt", ((-224, 650, 900),)),
    "Split": StageMap("bonsai", ((1902, 60, 300),)),
    "Summit": StageMap("plummet", ((12075, 6175, 400), (10250, 1300, 553))),
    "Sunset": StageMap("juliett", ((-6025, -400, 190),)),
}
