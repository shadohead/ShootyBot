"""Made-up games on a small map of their own, with one player in all of them who does
what the test wants in two places. Everybody else is somebody new in every game, and
fights break out anywhere."""

import json
import random
import zlib

from PIL import Image

from replay_assets import MapArt
from round_replay import REPLAY_VERSION
from tests.replays import FakeAssets

MAP = 'Testmap'
CORNER, PORCH = (900, 900), (5200, 5000)        # the two places, in world units
CALLOUTS = [dict(superRegionName=area, regionName=name, location=dict(x=x, y=y))
            for area, name, x, y in (('A', 'Site', 3000, 500), ('A', 'Corner', *CORNER),
                                     ('B', 'Porch', *PORCH), ('B', 'Site', 1500, 5000),
                                     ('Attacker Side', 'Spawn', 5900, 300))]
GEOMETRY = {'maps': [dict(displayName=MAP, callouts=CALLOUTS)]}
WALL = 3000, 3200               # from top to bottom, most of the way across
ROUNDS = 20                     # the player's team attacks in the first half
MATES, FOES = range(1, 5), range(5, 10)


class Assets(FakeAssets):
    """62 metres across, with the wall in the middle."""

    def map_art(self, name):
        if not self.maps:
            return None
        art = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
        art.paste((118, 118, 118, 255), (200, 200, 704, 704))
        art.paste((0, 0, 0, 0), (200, 200 + WALL[0] * 8 // 100, 560, 200 + WALL[1] * 8 // 100))
        return MapArt(art, {'xMultiplier': 8 / 100 / 1024, 'yMultiplier': 8 / 100 / 1024,
                            'xScalarToAdd': 200 / 1024, 'yScalarToAdd': 200 / 1024},
                      {'attack': [5900, 300], 'defense': [300, 5900]})


def near(rnd, place, metres=3):
    return [round(v + rnd.uniform(-metres, metres) * 100) for v in place]


def anywhere(rnd):
    return [rnd.randint(50, 6200), rnd.choice((rnd.randint(50, 2900), rnd.randint(3300, 6200)))]


def kill(t, killer, victim, where, weapon='Vandal'):
    """``where`` has a place for each of the ten players."""
    return {'k': 'kill', 't': t, 'a': killer, 'v': victim, 'at': where[victim], 'w': weapon,
            'p': [[i, *at, 0.0] for i, at in enumerate(where)]}


def replay(number, puuid='mine', deaths=0, kills=0, defending=0, seed=0, fights=5):
    """A game with this many ``deaths`` in the corner and ``kills`` from the porch while
    attacking, and deaths in the corner while ``defending``, one a round each."""
    rnd = random.Random(number * 1_000 + seed)
    rounds = []
    for n in range(ROUNDS):
        events, alive = [], set(range(10))

        def fight(killer, victim, **places):
            where = [places.get(f'p{i}') or anywhere(rnd) for i in range(10)]
            events.append(kill(20_000 + 6_000 * len(events), killer, victim, where))
            alive.discard(victim)
        half = ROUNDS // 2
        if n < kills:
            fight(0, 5, p0=near(rnd, PORCH))
        if n < deaths or half <= n < half + defending:
            fight(6, 0, p0=near(rnd, CORNER), p6=near(rnd, (3000, 500)),
                  **{f'p{i}': near(rnd, (5000, 2000)) for i in MATES})
        for _ in range(fights):
            ours, theirs = (sorted(alive & set(team)) for team in ((0, *MATES), FOES))
            if ours and theirs:
                pair = [rnd.choice(ours), rnd.choice(theirs)]
                rnd.shuffle(pair)
                fight(*pair)
        rounds.append({'win': rnd.choice(('red', 'blue')), 'atk': 'red' if n < half else 'blue',
                       'e': events, 'end': 'eliminated', 'buy': None, 'timed': True, 'dmg': None})
    return {'v': REPLAY_VERSION, 'map': MAP, 'half': 12, 'surrendered': None,
            'players': [[puuid if i == 0 else f'{number}-{i}',
                         ('Jett', 'Omen', 'Sova', 'Sage', 'Raze')[i % 5],
                         'red' if i < 5 else 'blue', f'riot-{i}'] for i in range(10)],
            'totals': [None] * 10, 'score': {'red': 13, 'blue': 7}, 'rounds': rounds}


def save(db, match_id, started_at, document):
    """Into a real database, as ``replay_store.record`` does it."""
    conn = db._get_connection()
    with conn:
        conn.execute("INSERT OR REPLACE INTO match_replays VALUES (?,?,?,?)", (
            match_id, REPLAY_VERSION, started_at, zlib.compress(json.dumps(document).encode())))
    conn.close()
