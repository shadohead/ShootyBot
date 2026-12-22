"""Small made-up matches for the round replay tests, in Henrik's v2 shape."""

from PIL import Image

from replay_assets import MapArt

AGENTS = ('Jett', 'Omen', 'Sova', 'Sage', 'Raze')
PLAYERS = [f"{team}{i}" for team in ('red', 'blue') for i in range(5)]


def spot(puuid):
    """Everyone stands still: a team in a row, 5 m apart, 30 m from the other."""
    return {'x': int(puuid[-1]) * 500, 'y': 3000 if puuid.startswith('blue') else 0}


def raw_match(*rounds, match_id='m1', mode='Competitive', revive=()):
    """Each round is ``(winner, *events)``. An event is ``(seconds, killer,
    victim)``, ``(seconds, 'plant', who)`` or ``(seconds, 'defuse', who)``.
    ``revive`` holds players who are back on the map right after dying."""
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
                'damage_weapon_name': 'Vandal', 'player_locations_on_kill': where()})
            if second in revive:
                dead.discard(second)
        entry['player_stats'] = [
            {'player_puuid': p, 'player_team': p[:-1].title(),
             'kill_events': [k for k in kills if k['killer_puuid'] == p]} for p in PLAYERS]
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
                            'xScalarToAdd': 200 / 1024, 'yScalarToAdd': 200 / 1024})

    def agent_icon(self, name):
        return Image.new('RGBA', (128, 128), (200, 180, 160, 255))
