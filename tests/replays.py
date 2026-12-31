"""Small made-up matches for the round replay tests, in Henrik's v2 shape."""

import asyncio
import json
import os
import shutil

from PIL import Image, ImageDraw

import replay_sound
from replay_assets import INDEX_VERSION, SOUND_VERSION, MapArt
from replay_studio import Video

AGENTS = ('Jett', 'Omen', 'Sova', 'Sage', 'Raze')
PLAYERS = [f"{team}{i}" for team in ('red', 'blue') for i in range(5)]


def spot(puuid):
    """Everyone stands still: a team in a row, 5 m apart, 30 m from the other."""
    return {'x': int(puuid[-1]) * 500, 'y': 3000 if puuid.startswith('blue') else 0}


def raw_match(*rounds, match_id='m1', mode='Competitive', revive=()):
    """Each round is ``(winner, *events)``. An event is ``(seconds, killer,
    victim)``, ``(seconds, 'plant', who)`` or ``(seconds, 'defuse', who)``.
    ``revive`` holds players who are back on the map right after dying. Every
    kill took one head and two body hits, and the next teammate assisted."""
    result = []
    for winner, *events in rounds:
        dead, kills = set(), []
        entry = {'winning_team': winner.title(), 'bomb_planted': False, 'bomb_defused': False,
                 'plant_events': {}, 'defuse_events': {}}

        def where():
            return [{'player_puuid': p, 'player_team': p[:-1].title(), 'location': spot(p),
                     'view_radians': 1.0} for p in PLAYERS if p not in dead]
        for t, first, second in events:
            if first in ('plant', 'defuse'):
                done = 'planted' if first == 'plant' else 'defused'
                entry[f'bomb_{done}'] = True
                entry[f'{first}_events'] = {
                    f'{first}_location': spot(second), f'{first}_time_in_round': int(t * 1000),
                    f'{done}_by': {'puuid': second, 'team': second[:-1].title()},
                    'plant_site': 'A', f'player_locations_on_{first}': where()}
                continue
            dead.add(second)
            kills.append({
                'kill_time_in_round': int(t * 1000), 'killer_puuid': first,
                'killer_team': first[:-1].title(), 'victim_puuid': second,
                'victim_team': second[:-1].title(), 'victim_death_location': spot(second),
                'damage_weapon_name': None if first == second else 'Vandal',
                'assistants': [] if first == second else [
                    {'assistant_puuid': f'{first[:-1]}{(int(first[-1]) + 1) % 5}'}],
                'player_locations_on_kill': where()})
            if second in revive:
                dead.discard(second)
        entry['player_stats'] = [
            {'player_puuid': p, 'player_team': p[:-1].title(),
             'kill_events': [k for k in kills if k['killer_puuid'] == p],
             'damage_events': [
                 {'receiver_puuid': v, 'headshots': 1, 'bodyshots': 2, 'legshots': 0, 'damage': 200}
                 for v in dict.fromkeys(k['victim_puuid'] for k in kills
                                        if p == k['killer_puuid'] != k['victim_puuid'])],
             'economy': {'loadout_value': 3900, 'remaining': 100 * int(p[-1]),
                         'weapon': {'name': 'Phantom'}, 'armor': {'name': 'Heavy Armor'}}}
            for p in PLAYERS]
        entry['end_type'] = ('Bomb defused' if entry['bomb_defused'] else
                             'Bomb detonated' if entry['bomb_planted'] else 'Eliminated')
        result.append(entry)
    return {
        'metadata': {'matchid': match_id, 'mode': mode, 'map': 'Testmap',
                     'game_start': 1766300000, 'rounds_played': len(result)},
        'players': {'all_players': [
            {'puuid': p, 'team': p[:-1].title(), 'name': f'riot-{p}', 'tag': 'NA1',
             'character': AGENTS[int(p[-1])]} for p in PLAYERS]},
        'rounds': result}


class FakeAssets:
    """An all-floor map with one wall across the middle, and plain icons."""

    def __init__(self, maps=True):
        self.maps = maps

    def map_art(self, name):
        if not self.maps:
            return None
        art = Image.new('RGBA', (1024, 1024), (118, 118, 118, 255))
        art.paste((0, 0, 0, 0), (0, 500, 800, 524))
        # 1 m is 20 px, with the origin at (200, 200).
        return MapArt(art, {'xMultiplier': 20 / 100 / 1024, 'yMultiplier': 20 / 100 / 1024,
                            'xScalarToAdd': 200 / 1024, 'yScalarToAdd': 200 / 1024},
                      {'attack': [1000, 3500], 'defense': [1000, -500]})

    def agent_icon(self, name):
        return Image.new('RGBA', (128, 128), (200, 180, 160, 255))

    def weapon_icon(self, name):
        icon = Image.new('RGBA', (300, 90), (0, 0, 0, 0))
        ImageDraw.Draw(icon).rectangle((0, 30, 299, 60), fill=(255, 255, 255, 255))
        return icon if name in ('Vandal', 'Phantom') else None

    def armour_icon(self, name):
        return Image.new('RGBA', (64, 64), (255, 255, 255, 255)) if name else None

    def sound(self, name):
        return None             # so every sound is one made in replay_sound


def save_art(folder):
    """Put ``FakeAssets`` where the real ones are cached, sounds included, so a
    worker process finds everything without the network."""
    folder.mkdir(parents=True, exist_ok=True)
    art, fake = FakeAssets().map_art('Testmap'), FakeAssets()
    index = {'version': INDEX_VERSION, 'maps': {}, 'agents': {}, 'weapons': {}, 'armour': {}}
    names = [('maps', 'map', 'Testmap', art.image)]
    names += [('agents', 'agent', a, fake.agent_icon(a)) for a in AGENTS]
    names += [('weapons', 'weapon', w, fake.weapon_icon(w)) for w in ('Vandal', 'Phantom')]
    names += [('armour', 'armour', 'Heavy Armor', fake.armour_icon('Heavy Armor'))]
    for i, (kind, file, name, image) in enumerate(names):
        uuid = f'{i:08d}-0000-0000-0000-000000000000'
        index[kind][name.lower()] = {'uuid': uuid, 'url': ''}
        image.save(folder / f'{file}-{uuid}.png')
    index['maps']['testmap'].update(art.transform, spawns=art.spawns)
    (folder / 'index.json').write_text(json.dumps(index))
    for name in replay_sound.RECORDINGS:
        (folder / f"sound{SOUND_VERSION}-{name.replace(' ', '-')}.s16").write_bytes(
            b'\1\1' * (replay_sound.RATE // 10))


def tiny_video(size=64, fill=b'v'):
    """``size`` bytes that pass for a finished MP4."""
    def box(kind, content):
        return (len(content) + 8).to_bytes(4, 'big') + kind + content
    head = box(b'ftyp', b'isom') + box(b'moov', b'')
    return head + box(b'mdat', fill * (size - len(head) - 8))


class FakeWorker:
    """Stands in for a ``replay_worker`` process. ``render(replay, story, cast)``, or
    ``render(clips)`` for a reel, gives the video's bytes, or None when it can't be made."""

    def __init__(self, folder, render, rough=False):
        self.folder, self.render, self.rough = folder, render, rough
        self.alive = True

    async def make(self, draw, *of):
        data = self.render(*of[-3:])        # without the match's id
        if asyncio.iscoroutine(data):
            data = await data
        if data is None:
            return None
        path = os.path.join(self.folder, 'finished.mp4')
        with open(path, 'wb') as file:
            file.write(data)
        return Video(path, self.rough)

    async def stop(self):
        self.alive = False
        shutil.rmtree(self.folder, ignore_errors=True)
