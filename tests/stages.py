"""A made-up map in 3D, and a replay file as vrfkit reads it, for ``tests.replays``' matches."""

import json
import math

from stage_floor import Floors
from stage_maps import StageMap
from tests.replays import AGENTS, PLAYERS, spot

CODES = dict(zip(AGENTS, ('Wushu', 'Wraith', 'Hunter', 'Thorne', 'Clay')))
START = (1000, 1500, 0)
TESTMAP = StageMap('testmap', (START,))
LIVE, SHIFT = 30_000, 40        # ms into the file at which a round starts, and how much later its kills are
LONG = 60_000                   # ms from a round to the next


def block(x0, y0, x1, y1, z0, z1):
    """The triangles of a box, in the game's centimetres and seen from outside."""
    def side(a, b, c, d):
        return [(a, b, c), (a, c, d)]
    p = {(i, j, k): ((x0, x1)[i], (y0, y1)[j], (z0, z1)[k]) for i in (0, 1) for j in (0, 1) for k in (0, 1)}
    return (side(p[0, 0, 1], p[1, 0, 1], p[1, 1, 1], p[0, 1, 1]) + side(p[0, 1, 0], p[1, 1, 0], p[1, 0, 0], p[0, 0, 0])
            + side(p[0, 0, 0], p[1, 0, 0], p[1, 0, 1], p[0, 0, 1]) + side(p[1, 1, 0], p[0, 1, 0], p[0, 1, 1], p[1, 1, 1])
            + side(p[1, 0, 0], p[1, 1, 0], p[1, 1, 1], p[1, 0, 1]) + side(p[0, 1, 0], p[0, 0, 0], p[0, 0, 1], p[0, 1, 1]))


def collision(*blocks):
    """The file with a map's solid shapes: a floor of 50 by 60 m, and what stands on it."""
    corners = [corner for b in ((-1500, -1500, 3500, 4500, -50, 0), *blocks) for corner in block(*b)]
    # In the file it is metres, and turned.
    pos = [n for triangle in corners for x, y, z in triangle for n in (y / 100, z / 100, -x / 100)]
    part = {'tris': len(corners), 'count': 1, 'prim': [0], 'm': [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]}
    return {'sets': {'pawn': part}, 'prims': [{'pos': pos}]}


def floors(*blocks, ground=()):
    return Floors(collision(*blocks), (START,), ground)


def view(rounds, crouched=(), jumping=(), players=PLAYERS):
    """What vrfkit finds in the file of a match: the ``rounds`` of ``raw_match`` with kills
    only. Everybody stands where they do there, apart from ``crouched`` and ``jumping``, and
    whoever shoots looks at the victim."""
    ids = {p: 100 + n for n, p in enumerate(players)}
    events, tracks, states = [], {p: [] for p in players}, []
    listed = []
    for n, (winner, *kills) in enumerate(rounds):
        begin = n * LONG
        live = begin + LIVE
        listed.append({'number': n + 1, 'start': begin, 'live': live, 'end': begin + LONG, 'winner': winner.title()})
        dead = {}
        for t, killer, victim in kills:
            at, dead[victim] = live + t * 1000 + SHIFT, live + t * 1000 + SHIFT
            (ax, ay), (bx, by) = (spot(p).values() for p in (killer, victim))
            far = math.dist((ax, ay), (bx, by))
            for back in (200, 100, 0):
                events.append({'kind': 'shot', 't': at - back, 'p': ids[killer], 'weapon': 'Vandal',
                               'vector': [(bx - ax) / far, (by - ay) / far, 0]})
            events.append({'kind': 'kill', 't': at, 'p': ids[killer], 'target': ids[victim], 'weapon': 'Vandal'})
        for p in players:
            x, y = spot(p).values()
            up = 80.3 if p in crouched else 180 if p in jumping else 100.3
            for t in range(begin, int(dead.get(p, begin + LONG - 1)) + 1, 50):
                aims = next((spot(v) for s, k, v in kills if k == p and live + s * 1000 + SHIFT >= t), None)
                yaw = math.degrees(math.atan2(aims['y'] - y, aims['x'] - x)) if aims else 0
                tracks[p] += [t, x, y, up, yaw % 360, 358]
            states += [{'t': begin, 'p': ids[p], 'hp': 100.0, 'armor': 50.0, 'weapon': 'Classic'},
                       {'t': live - 5000, 'p': ids[p], 'weapon': 'Vandal'}]
            states += [{'t': dead[p], 'p': ids[p], 'hp': 0.0}] if p in dead else []
    return {
        'format': 'vrfview', 'version': 1, 'map': {'name': 'Testmap', 'url': '/Game/Maps/Test'},
        'players': [{'id': ids[p], 'team': p[:-1].title(), 'agent': CODES[AGENTS[int(p[-1])]]} for p in players],
        'rounds': listed, 'tracks': [{'p': ids[p], 'samples': tracks[p], 'cuts': []} for p in players],
        'states': sorted(states, key=lambda s: s['t']), 'events': sorted(events, key=lambda e: e['t']),
        'provenance': {'build': '++Ares-Core+release-13.11'}}


def fake_vrfkit(path, match_id, found):
    """A stand-in for the program that reads replay files."""
    (path.parent / 'view.json').write_text(json.dumps(found))
    path.write_text(f'''#!/usr/bin/env python3
import json, shutil, sys
file = open(sys.argv[2 if sys.argv[1] == "vrfview" else 3], "rb").read()
if file != b"a replay":
    sys.exit("error: this is no replay")
if sys.argv[1] == "inspect":
    print(json.dumps({{"replay_info": {{"friendly_name": "{match_id}"}}}}))
else:
    shutil.copy({str(path.parent / 'view.json')!r}, sys.argv[sys.argv.index("--out") + 1])
''')
    path.chmod(0o755)
