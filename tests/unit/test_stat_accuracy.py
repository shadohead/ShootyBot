"""Accuracy regressions for the Valorant stats pipeline.

Each test builds a small synthetic match in the Henrik v2/v3 shape and runs
the real row builder, aggregator and recap helpers over it. Only the Henrik
fetch is faked.
"""

import copy
import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

from valorant_client import ValorantClient

RED = ['R1', 'R2', 'R3', 'R4', 'R5']
BLUE = ['B1', 'B2', 'B3', 'B4', 'B5']
PLAYERS = RED + BLUE


def team_of(puuid):
    return 'Red' if puuid in RED else 'Blue'


def kill(killer, victim, time_ms, assistants=(), assistant_key='assistant_puuid',
         weapon='Vandal'):
    """One kill event as Henrik nests it under the killer's round stats. A
    self-death has the same killer and victim and no weapon."""
    return {
        'killer_puuid': killer, 'killer_team': team_of(killer),
        'victim_puuid': victim, 'victim_team': team_of(victim),
        'kill_time_in_round': time_ms,
        'damage_weapon_name': None if killer == victim else weapon,
        'assistants': [{assistant_key: a, 'assistant_team': team_of(a)} for a in assistants],
    }


def make_round(winner='Red', kills=(), damage=(), afk=(), defuse=None, plant=None,
               loadout=3900, players=PLAYERS):
    """A round listing every player, like a real payload.

    ``damage`` is (dealer, receiver, amount) triples. ``defuse`` / ``plant``
    are (puuid, time_ms). Without them the blocks are Henrik's placeholders:
    time 0 and no actor.
    """
    player_stats = []
    for puuid in players:
        own_kills = [k for k in kills if k['killer_puuid'] == puuid]
        player_stats.append({
            'player_puuid': puuid, 'player_team': team_of(puuid),
            # The payload's own count includes self-deaths
            'kills': len(own_kills),
            'kill_events': own_kills,
            'damage_events': [{'receiver_puuid': receiver, 'receiver_team': team_of(receiver),
                               'damage': amount}
                              for dealer, receiver, amount in damage if dealer == puuid],
            'economy': {'loadout_value': loadout, 'spent': loadout},
            'was_afk': puuid in afk,
        })
    return {
        'winning_team': winner,
        'bomb_planted': plant is not None,
        'bomb_defused': defuse is not None,
        'plant_events': {
            'planted_by': {'puuid': plant[0]} if plant else None,
            'plant_time_in_round': plant[1] if plant else 0,
        },
        'defuse_events': {
            'defused_by': {'puuid': defuse[0]} if defuse else None,
            'defuse_time_in_round': defuse[1] if defuse else 0,
            'player_locations_on_defuse': None,
        },
        'player_stats': player_stats,
    }


def make_match(rounds, red_won=True, blue_won=False, scoreboard=None, game_start=1700000000,
               map_name='Ascent', players=PLAYERS):
    """A competitive match. ``scoreboard`` maps puuid -> overrides for the
    scoreboard stats block (plus damage_made / damage_received)."""
    scoreboard = scoreboard or {}
    all_players = []
    for puuid in players:
        line = {'kills': 0, 'deaths': 0, 'assists': 0, 'score': 0,
                'headshots': 0, 'bodyshots': 0, 'legshots': 0}
        overrides = dict(scoreboard.get(puuid, {}))
        damage_made = overrides.pop('damage_made', 0)
        damage_received = overrides.pop('damage_received', 0)
        line.update(overrides)
        all_players.append({
            'puuid': puuid, 'name': puuid, 'tag': 'NA1', 'team': team_of(puuid),
            'character': 'Jett', 'stats': line,
            'damage_made': damage_made, 'damage_received': damage_received,
            'behavior': {'afk_rounds': 0.3, 'friendly_fire': {'incoming': 0.0, 'outgoing': 0.0}},
            'ability_casts': {'c_cast': 1, 'q_cast': 2, 'e_cast': 3, 'x_cast': 4},
        })
    return {
        'metadata': {'matchid': 'm-%d' % game_start, 'map': map_name, 'mode': 'Competitive',
                     'mode_id': 'competitive', 'rounds_played': len(rounds),
                     'game_start': game_start},
        'players': {'all_players': all_players},
        'teams': {'red': {'has_won': red_won}, 'blue': {'has_won': blue_won}},
        'rounds': rounds,
    }


@pytest.fixture
def client():
    with patch('valorant_client.HENRIK_API_KEY', ''):
        return ValorantClient()


def row_for(client, rounds, puuid='R1', **match_kwargs):
    return client.build_match_stats_row(make_match(rounds, **match_kwargs), puuid)


def multikills(row):
    return {k: row['multikills_' + k] for k in ('2k', '3k', '4k', '5k')}


# --- self-deaths are not kills ------------------------------------------------

FOUR_KILLS_THEN_SELF_DEATH = [
    kill('R1', 'B1', 10000), kill('R1', 'B2', 12000), kill('R1', 'B3', 14000),
    kill('R1', 'B4', 16000), kill('R1', 'R1', 30000),
]


class TestSelfDeathsAreNotKills:
    def test_four_enemy_kills_then_a_self_death_is_a_4k_not_an_ace(self, client):
        rounds = [make_round(kills=FOUR_KILLS_THEN_SELF_DEATH)]
        # The payload's own round field says five
        assert rounds[0]['player_stats'][0]['kills'] == 5
        row = row_for(client, rounds)
        assert multikills(row) == {'2k': 0, '3k': 0, '4k': 1, '5k': 0}

    def test_a_self_death_is_not_first_blood_or_the_fastest_kill(self, client):
        rounds = [make_round(kills=[kill('R1', 'R1', 4777), kill('R2', 'B1', 16000),
                                    kill('R1', 'B2', 20000)], winner='Red')]
        match = make_match(rounds)
        own = client.build_match_stats_row(match, 'R1')
        assert own['first_bloods'] == 0
        assert own['first_deaths'] == 0          # the opening duel was R2 against B1
        assert own['extra']['fastest_kill_ms'] == 20000
        assert client.build_match_stats_row(match, 'R2')['first_bloods'] == 1
        assert client.build_match_stats_row(match, 'B1')['first_deaths'] == 1

    def test_a_self_death_still_counts_as_a_death(self, client):
        rounds = [make_round(kills=[kill('R1', 'R1', 4777)], plant=('R1', 3000))]
        row = row_for(client, rounds)
        assert row['rounds_survived'] == 0
        assert row['extra']['atk_deaths'] == 1
        assert row['extra']['atk_kills'] == 0

    def test_a_self_death_earns_no_kast(self, client):
        # The only "kill" is the self-death, with its 999 self-damage event
        rounds = [make_round(kills=[kill('R1', 'R1', 4777)], damage=[('R1', 'R1', 999)])]
        assert row_for(client, rounds)['kast_rounds'] == 0

    def test_a_team_kill_is_not_a_kill(self, client):
        rounds = [make_round(kills=[kill('R1', 'R2', 5000), kill('R1', 'B1', 9000)])]
        row = row_for(client, rounds)
        assert multikills(row) == {'2k': 0, '3k': 0, '4k': 0, '5k': 0}
        assert row['first_bloods'] == 1          # the enemy kill, not the team kill
        assert row['extra']['fastest_kill_ms'] == 9000

    def test_weapon_kills_skip_self_deaths(self, client):
        events = [kill('R1', 'B1', 5000, weapon='Sheriff'), kill('R1', 'R1', 9000)]
        events[1]['damage_weapon_name'] = 'Fall Damage'
        row = row_for(client, [make_round(kills=events)])
        assert row['weapon_kills'] == {'Sheriff': 1}

# --- KAST -----------------------------------------------------------------------

class TestKastAssists:
    def test_an_assistant_under_assistant_puuid_earns_kast(self, client):
        # R1 dies untraded, then is the official assistant on a later kill
        rounds = [make_round(kills=[kill('B1', 'R1', 16000),
                                    kill('R2', 'B2', 24000, assistants=['R1'])])]
        assert row_for(client, rounds)['kast_rounds'] == 1

    def test_the_v4_puuid_key_is_read_too(self, client):
        rounds = [make_round(kills=[kill('B1', 'R1', 16000),
                                    kill('R2', 'B2', 24000, assistants=['R1'],
                                         assistant_key='puuid')])]
        assert row_for(client, rounds)['kast_rounds'] == 1

    def test_an_assistant_on_a_self_death_event_counts(self, client):
        rounds = [make_round(kills=[kill('B1', 'R1', 16000),
                                    kill('B2', 'B2', 24000, assistants=['R1'])])]
        assert row_for(client, rounds)['kast_rounds'] == 1

    def test_damage_without_an_official_assist_earns_nothing(self, client):
        # 140 damage to a player who later dies, but no assistant entry
        rounds = [make_round(kills=[kill('B1', 'R1', 16000), kill('R2', 'B2', 24000)],
                             damage=[('R1', 'B2', 140)])]
        assert row_for(client, rounds)['kast_rounds'] == 0

    @pytest.mark.parametrize('delay, expected', [(3000, 1), (3001, 0), (0, 0)])
    def test_trade_window_is_three_seconds_after_the_death(self, client, delay, expected):
        rounds = [make_round(kills=[kill('B1', 'R1', 10000), kill('R2', 'B1', 10000 + delay)])]
        assert row_for(client, rounds)['kast_rounds'] == expected

    def test_killing_someone_else_is_not_a_trade(self, client):
        rounds = [make_round(kills=[kill('B1', 'R1', 10000), kill('R2', 'B2', 11000)])]
        assert row_for(client, rounds)['kast_rounds'] == 0


# --- clutches ---------------------------------------------------------------------

def last_one_standing(start_ms):
    """Four Red deaths that leave R1 alone against B1 (a 1v1) from start_ms."""
    events = [kill('R1', v, 5000 + i) for i, v in enumerate(['B2', 'B3', 'B4', 'B5'])]
    events += [kill('B1', v, start_ms + i) for i, v in enumerate(['R2', 'R3', 'R4', 'R5'])]
    return events


class TestClutches:
    def test_a_clutch_cannot_open_after_the_defuse(self, client):
        rounds = [make_round(kills=last_one_standing(52000), defuse=('R1', 51000),
                             plant=('B1', 20000))]
        row = row_for(client, rounds)
        assert sum(row['clutches_attempted'].values()) == 0
        assert sum(row['clutches_won'].values()) == 0

    def test_post_defuse_kills_stay_in_the_kill_counts(self, client):
        events = last_one_standing(52000) + [kill('R1', 'B1', 53000)]
        rounds = [make_round(kills=events, defuse=('R1', 51000), plant=('B1', 20000))]
        row = row_for(client, rounds)
        assert row['multikills_5k'] == 1         # four before the defuse, one after
        assert sum(row['clutches_attempted'].values()) == 0

    def test_a_clutch_before_the_defuse_counts(self, client):
        rounds = [make_round(kills=last_one_standing(30000), defuse=('R1', 51000),
                             plant=('B1', 20000))]
        row = row_for(client, rounds)
        assert row['clutches_attempted']['1v1'] == 1
        assert row['clutches_won']['1v1'] == 1

    def test_the_placeholder_defuse_block_is_not_a_cutoff(self, client):
        # No defuse: Henrik still sends the block with time 0 and no actor
        rounds = [make_round(kills=last_one_standing(52000))]
        assert rounds[0]['defuse_events']['defuse_time_in_round'] == 0
        assert row_for(client, rounds)['clutches_attempted']['1v1'] == 1

    def test_a_defuse_actor_without_the_flag_is_real(self, client):
        rounds = [make_round(kills=last_one_standing(52000), defuse=('R1', 51000),
                             plant=('B1', 20000))]
        del rounds[0]['bomb_defused']
        assert sum(row_for(client, rounds)['clutches_attempted'].values()) == 0

    def test_real_defuse_time(self):
        real = make_round(defuse=('R1', 51000))
        assert ValorantClient._real_defuse_time(real) == 51000
        assert ValorantClient._real_defuse_time(make_round()) is None
        # The flag wins over a stray actor
        flagged_off = make_round(defuse=('R1', 51000))
        flagged_off['bomb_defused'] = False
        assert ValorantClient._real_defuse_time(flagged_off) is None

# --- friendly fire, AFK, ability casts, shots ---------------------------------

class TestMeasuredFromRounds:
    def test_friendly_fire_is_damage_between_teammates(self, client):
        rounds = [
            make_round(damage=[('R1', 'R2', 12), ('R1', 'B1', 140), ('R1', 'R1', 999),
                               ('R3', 'R1', 7), ('B1', 'R1', 150)]),
            make_round(damage=[('R1', 'R4', 6)]),
        ]
        extra = row_for(client, rounds)['extra']
        assert extra['friendly_fire_damage'] == 18
        assert extra['friendly_fire_received'] == 7

    def test_afk_rounds_count_the_round_flags(self, client):
        rounds = [make_round(afk=['R1']), make_round(), make_round(afk=['R1', 'B2'])]
        match = make_match(rounds)
        # The behavior block's fractional summary is not the count
        assert match['players']['all_players'][0]['behavior']['afk_rounds'] == 0.3
        assert client.build_match_stats_row(match, 'R1')['extra']['afk_rounds'] == 2
        assert client.build_match_stats_row(match, 'R2')['extra']['afk_rounds'] == 0

    def test_without_the_round_fields_they_are_unknown(self, client):
        rounds = [make_round()]
        for player_round in rounds[0]['player_stats']:
            del player_round['damage_events']
            del player_round['was_afk']
        extra = row_for(client, rounds)['extra']
        assert extra['friendly_fire_damage'] is None
        assert extra['friendly_fire_received'] is None
        assert extra['afk_rounds'] is None

    @pytest.mark.parametrize('ability_casts, expected', [
        ({'c_cast': 1, 'q_cast': 2, 'e_cast': 3, 'x_cast': 4}, 10),
        ({'c_cast': 0, 'q_cast': 0, 'e_cast': 0, 'x_cast': 0}, 0),
        ({'c_cast': None, 'q_cast': None, 'e_cast': None, 'x_cast': None}, None),
        ({'c_cast': 3, 'q_cast': None, 'e_cast': 2, 'x_cast': 1}, None),
        ({}, None),
        (None, None),
    ])
    def test_unknown_ability_casts_stay_unknown(self, client, ability_casts, expected):
        match = make_match([make_round()])
        match['players']['all_players'][0]['ability_casts'] = ability_casts
        row = client.build_match_stats_row(match, 'R1')
        assert row['extra']['ability_casts'] == expected

    def test_shots_fired_is_never_measured(self, client):
        row = row_for(client, [make_round()],
                      scoreboard={'R1': {'headshots': 3, 'bodyshots': 6, 'legshots': 1}})
        assert row['shots_fired'] is None and row['shots_hit'] is None

    def test_a_player_missing_from_a_round_is_not_measured(self, client):
        rounds = [make_round(), make_round()]
        rounds[1]['player_stats'] = [pr for pr in rounds[1]['player_stats']
                                     if pr['player_puuid'] != 'R1']
        match = make_match(rounds)
        missing = client.build_match_stats_row(match, 'R1')
        assert missing['extra']['analysis_valid'] is False
        assert missing['kast_rounds'] is None and missing['rounds_survived'] is None
        assert client.build_match_stats_row(match, 'R2')['extra']['analysis_valid'] is True


# --- results --------------------------------------------------------------------

class TestResults:
    @pytest.mark.parametrize('red_won, blue_won, expected', [
        (True, False, 1), (False, True, 0), (False, False, None)])
    def test_rich_and_light_rows_agree_on_the_result(self, client, red_won, blue_won, expected):
        match = make_match([make_round()], red_won=red_won, blue_won=blue_won)
        assert client.build_match_stats_row(match, 'R1')['won'] == expected
        assert client.light_row_from_match(match, 'R1')['won'] == expected

    def test_an_unknown_team_is_undecided(self, client):
        match = make_match([make_round()])
        match['players']['all_players'][0]['team'] = None
        assert client.build_match_stats_row(match, 'R1')['won'] is None

# --- aggregates -----------------------------------------------------------------

def test_fixture_matches_are_not_mutated_by_the_row_builder(client):
    match = make_match([make_round(kills=FOUR_KILLS_THEN_SELF_DEATH,
                                   damage=[('R1', 'R2', 12)], afk=['R3'])])
    before = copy.deepcopy(match)
    client.build_match_stats_row(match, 'R1')
    assert match == before
