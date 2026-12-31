"""A made-up map with games on it, and what everybody's games would say about it, in
the shape of the files of vstats.gg."""

import gzip
import io
import json
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np
from matplotlib import colormaps
from PIL import Image

from replay_assets import MapArt
from round_replay import REPLAY_VERSION
from tests.matches import FakeArt

NAME, CODE, ACT = 'Testmap', 'Made', 'act-1'
# Places in the units of the game. On the art they are a tenth of that and 100 more,
# with x and y swapped.
PLACES = {'A Site': (1000, 1000), 'A Main': (1000, 3000), 'B Site': (1000, 7000), 'B Main': (3000, 7000),
          'Mid Top': (3000, 4000), 'Attacker Side Spawn': (7500, 4000),
          'Defender Side Spawn': (200, 4000)}
SPOTS = {'A0': (900, 900), 'A1': (1400, 1200), 'B0': (900, 6900), 'B1': (1500, 7300)}
GEOMETRY = {'maps': [{'displayName': NAME, 'mapUrl': f'/Game/Maps/{CODE}/{CODE}', 'callouts': [
    {'superRegionName': name.rsplit(' ', 1)[0], 'regionName': name.rsplit(' ', 1)[1],
     'location': dict(zip('xy', at))} for name, at in PLACES.items()]}]}
TRANSFORM = {'xMultiplier': 1 / 10240, 'yMultiplier': 1 / 10240,
             'xScalarToAdd': 100 / 1024, 'yScalarToAdd': 100 / 1024}
AGENTS = ('Jett', 'Omen', 'Sova', 'Sage', 'Raze')


def place(x, y):
    """The units of the game as pixels of the art."""
    return y / 10 + 100, x / 10 + 100


def art():
    picture = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
    picture.paste((118, 118, 118, 255), (100, 100, 924, 924))
    return picture


class Assets(FakeArt):
    def map_art(self, name):
        return MapArt(art(), TRANSFORM, {'attack': list(PLACES['Attacker Side Spawn']),
                                         'defense': list(PLACES['Defender Side Spawn'])}
                      ) if name == NAME else None

    def agent_id(self, name):
        return f'id-{name.lower()}'


# ---------------------------------------------------------------------------
# Our games
# ---------------------------------------------------------------------------

def kill(victim, at, killer, shot, t=5000):
    """Players 0 to 4 are red and attack first. Places have names or are spots."""
    at, shot = (list(PLACES.get(where, where)) for where in (at, shot))
    return {'k': 'kill', 't': t, 'a': killer, 'v': victim, 'at': at, 'w': 'Vandal',
            'p': [[killer, *shot, 0.0]]}


def plant(at, who=0, t=30_000):
    return {'k': 'plant', 't': t, 'a': who, 'at': list(PLACES.get(at, SPOTS.get(at, at))), 'p': []}


def replay(rounds, squad=('me', 'you'), rank='Gold 1', name=NAME):
    """Each round is what happened in it and who won. Red attacks in the first half."""
    half = len(rounds) / 2
    played = [{'win': win, 'atk': 'red' if n < half else 'blue', 'e': list(events), 'end': 'eliminated',
               'buy': None, 'timed': True, 'dmg': None} for n, (win, *events) in enumerate(rounds)]
    who = [*squad, *(f'stranger-{i}' for i in range(10))][:10]
    wins = [win for win, *_ in rounds]
    return {'v': REPLAY_VERSION, 'map': name, 'half': 12, 'surrendered': None,
            'players': [[puuid, AGENTS[i % 5], 'red' if i < 5 else 'blue', f'riot-{i}']
                        for i, puuid in enumerate(who)],
            'totals': [{'rank': rank}] * 10, 'rounds': played,
            'score': {team: wins.count(team) for team in ('red', 'blue')}}


def usual():
    """A game in which red goes A, mostly to one spot, and falls in A Main."""
    return replay([('red', kill(0, 'A Main', 5, 'A Site'), plant('A0')),
                   ('red', kill(1, 'A Main', 6, 'A Site'), plant('A0')),
                   ('blue', kill(7, 'Mid Top', 0, 'Mid Top'), plant('B0')),
                   ('blue', plant('B0', 5)), ('red', kill(0, 'B Main', 5, 'B Site')),
                   ('red', kill(8, 'B Main', 1, 'B Site'))])


def save(db, replays, people=None, name=NAME):
    """The replays of a squad in a real database, the last one as the newest."""
    for number, puuid in (people or {1: 'me', 2: 'you'}).items():
        if puuid not in db.get_linked_puuids():
            db.link_valorant_account(number, f'Player{number}', 'NA1', puuid)
    for number, document in enumerate(replays):
        match_id = f'{name.lower()}-{number}'
        started = (datetime(2026, 6, 1, tzinfo=timezone.utc) + timedelta(hours=number)).isoformat()
        conn = db._get_connection()
        with conn:
            conn.execute("INSERT INTO match_replays VALUES (?,?,?,?)", (
                match_id, REPLAY_VERSION, started, zlib.compress(json.dumps(document).encode())))
        conn.close()
        db.store_player_match_light_bulk([
            (player[0], match_id, {'mode': 'competitive', 'map': document['map'], 'team': player[2],
                                   'started_at': started, 'agent': player[1]})
            for player in document['players'] if not player[0].startswith('stranger')])


# ---------------------------------------------------------------------------
# Everybody's
# ---------------------------------------------------------------------------

def rows(*found):
    return gzip.compress(json.dumps(found).encode(), mtime=0)      # the same every second


def plants(rank=13, **won):
    """``A0=(rounds, percent)`` and so on, and ``A=`` for anywhere else on the site."""
    return rows(*({'r': rank, 's': spot[0], 'p': int(spot[1:] or -1), 'e': 'unknown', 'ro': n, 'a_wr': wr}
                  for spot, (n, wr) in won.items()))


def heat(places, colours='jet', size=1024):
    """The minimap with something at these places: ``(x, y, radius, value)`` in its
    pixels, with a value from 0 to 255 in ``jet``, and red or blue in ``seismic``."""
    ground = np.asarray(art(), dtype=float).copy()
    y, x = np.mgrid[:1024, :1024]
    for left, top, radius, value in places:
        here = (x - left) ** 2 + (y - top) ** 2 <= radius ** 2
        solid = min(1, .2 + .0089 * value) if colours == 'jet' else .9
        ground[here, :3] = (np.array(colormaps[colours](value / 255)[:3]) * 255 * solid
                            + ground[here, :3] * (1 - solid))
    out = io.BytesIO()
    Image.fromarray(ground.astype(np.uint8), 'RGBA').resize((size, size)).save(out, 'WEBP', lossless=True)
    return out.getvalue()


def script(codes=(CODE, 'B1', 'C1', 'D1', 'E1')):
    """The part of the site's script that says where the spots are."""
    spots = ','.join(f'{name}:[{x},{y / 1e3}e3]' for name, (x, y) in SPOTS.items())
    return ('const jt={Made:{A:[1,2]}},zt={' + ','.join(f'{code}:{{{spots}}}' for code in codes)
            + '},N={Made:{xMultiplier:7e-5}}').encode()


def site(**changed):
    """Everything there is on the site about this map, by path."""
    act = f'/statistics/{ACT}/ALL'
    agents = rows(*({'r': 13, 'a': f'ID-{name}', 'm': 9000, 'nm': 5000, 'nwr': wins, 'ro': 100_000}
                    for name, wins in (('jett', 50), ('omen', 46), ('sage', 53), ('sova', 51))))
    files = {
        '/': b'<script src="/assets/index-Ab_1.js"></script>',
        '/assets/index-Ab_1.js': b'["assets/PlantsRoot-x.js","assets/PlantsTierlist-Cd-2.js"]',
        '/assets/PlantsTierlist-Cd-2.js': script(),
        f'{act}/maps.json.gz': rows({'r': 13, 'm': f'/Game/Maps/{CODE}/{CODE}', 'ro': 50_000, 'a_wr': 48}),
        f'{act}/ALL/agent.json.gz': agents,
        f'{act}/ALL/abilities.json.gz': rows({'r': 13, 'a': 'id-omen', 'c': 270_000},
                                             {'r': 13, 'a': 'id-jett', 'c': 190_000}),
        f'{act}/{CODE}/agent.json.gz': agents,
        f'{act}/{CODE}/map.json.gz': plants(A=(2000, 70), A0=(6000, 70), A1=(2000, 80), B=(2000, 68),
                                            B0=(4000, 68)),
        **{f'{act}/{CODE}/heatmaps/kills_10_{side}_mid_Deaths.webp': heat([(400, 200, 40, 200)])
           for side in ('Attacker', 'Defender')},
        f'{act}/{CODE}/heatmaps/kills_10_Attacker_mid_KD.webp': heat(
            [(500, 400, 40, 230), (400, 200, 40, 20)], 'seismic'),
        f'{act}/{CODE}/heatmaps/kills_10_Defender_mid_KD.webp': heat(
            [(200, 200, 40, 230), (400, 200, 40, 20)], 'seismic')}
    return {**files, **{path: changed[path] for path in changed}}


def rich(everyone, **changed):
    """Have ``everyone`` know all of it."""
    from vstats import GENERAL, about
    files = site(**changed)
    everyone._get, everyone._sleep = files.__getitem__, lambda seconds: None
    everyone.refresh(ACT, [*GENERAL, *about(CODE, 'mid', art)])
    everyone._get = None                # and ask for nothing more
    return everyone


def stand_in(monkeypatch, db, everyone):
    """Have the bot look at this map, in ``db``, and next to ``everyone``."""
    import map_brief
    for name, value in dict(database_manager=db, assets=Assets(), everyone=everyone,
                            ground_for=lambda name, assets: _ground(name)).items():
        monkeypatch.setattr(map_brief, name, value)
    monkeypatch.setattr(map_brief.geometry_cache, 'snapshot', lambda: GEOMETRY)
    monkeypatch.setattr(map_brief.geometry_cache, 'refresh', lambda: None)


def _ground(name):
    from replay_ground import Ground
    if name == NAME and not _GROUNDS:
        _GROUNDS.append(Ground(Assets().map_art(name)))
    return _GROUNDS[0] if name == NAME else None


_GROUNDS = []
