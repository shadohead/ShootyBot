"""Accuracy regressions for the Valorant stats pipeline.

Each test builds a small synthetic match in the Henrik v2/v3 shape and runs
the real row builder, aggregator, command callbacks and recap helpers over
it. Only the Henrik fetch and Discord are faked.
"""

import copy
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
from discord.ext import commands

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

import match_stats_display as msd
from commands import valorant_commands
from commands.valorant_commands import ValorantCommands
from match_tracker import MatchTracker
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

    def test_recap_multikills_agree_with_the_row(self, client):
        match = make_match([make_round(kills=FOUR_KILLS_THEN_SELF_DEATH)], scoreboard={
            'R1': {'kills': 4, 'deaths': 1, 'headshots': 5, 'bodyshots': 10}})
        member = MagicMock()
        member.id = 1
        member.display_name = 'Alpha'
        discord_members = [{'member': member, 'account': {'puuid': 'R1'},
                            'player_data': match['players']['all_players'][0]}]
        _, mk_counts = MatchTracker._collect_player_stats(match, discord_members)
        assert mk_counts['R1'] == multikills(client.build_match_stats_row(match, 'R1'))

        tracker = MatchTracker(MagicMock(spec=discord.Client))
        other = MagicMock()
        other.id = 2
        other.display_name = 'Bravo'
        discord_members.append({'member': other, 'account': {'puuid': 'R2'},
                                'player_data': match['players']['all_players'][1]})
        with patch('match_tracker.random.choice', side_effect=lambda options: options[0]):
            highlights = tracker._calculate_fun_match_stats(match, discord_members)['highlights']
        assert not any('ACE' in text for text in highlights)
        assert any('4K' in text for text in highlights)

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

    def test_enemy_kills_by_round_is_the_shared_count(self):
        match = make_match([make_round(kills=FOUR_KILLS_THEN_SELF_DEATH),
                            make_round(kills=[kill('B1', 'R1', 5000)])])
        assert ValorantClient.enemy_kills_by_round(match) == [{'R1': 4}, {'B1': 1}]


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

    def test_aggregate_clutch_totals_include_1v1(self, client):
        rows = [row_for(client, [make_round(kills=last_one_standing(30000))])
                for _ in range(2)]
        lost = row_for(client, [make_round(kills=last_one_standing(30000), winner='Blue')],
                       red_won=False, blue_won=True)
        stats = client.aggregate_match_rows(rows + [lost])
        assert stats['clutches_attempted']['1v1'] == 3
        assert stats['clutches_won']['1v1'] == 2
        assert stats['clutch_success_rate'] == pytest.approx(200 / 3)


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
        assert client.aggregate_match_rows([row])['ability_casts'] == expected

    def test_shots_fired_is_never_measured(self, client):
        row = row_for(client, [make_round()],
                      scoreboard={'R1': {'headshots': 3, 'bodyshots': 6, 'legshots': 1}})
        assert row['shots_fired'] is None and row['shots_hit'] is None
        stats = client.aggregate_match_rows([row])
        assert stats['accuracy'] is None
        assert stats['headshot_percentage'] == pytest.approx(30)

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

    def test_win_rates_divide_by_decided_games(self, client):
        draw = row_for(client, [make_round()], red_won=False, blue_won=False,
                       game_start=1700000300)
        win = row_for(client, [make_round()], game_start=1700000200)
        loss = row_for(client, [make_round(winner='Blue')], red_won=False, blue_won=True,
                       game_start=1700000100, map_name='Bind')
        stats = client.aggregate_match_rows([draw, win, loss])   # newest first
        assert (stats['wins'], stats['losses'], stats['undecided_matches']) == (1, 1, 1)
        assert stats['decided_matches'] == 2
        assert stats['win_rate'] == pytest.approx(50)
        ascent = stats['map_performance']['Ascent']
        assert (ascent['matches'], ascent['decided'], ascent['wins']) == (2, 1, 1)
        jett = stats['agent_performance']['Jett']
        assert (jett['matches'], jett['decided'], jett['wins']) == (3, 2, 1)
        assert [m['won'] for m in stats['recent_matches']] == [None, True, False]

    def test_only_draws_have_no_win_rate(self, client):
        draw = row_for(client, [make_round()], red_won=False, blue_won=False)
        stats = client.aggregate_match_rows([draw])
        assert stats['win_rate'] is None
        assert (stats['current_win_streak'], stats['current_loss_streak']) == (0, 0)


# --- aggregates -----------------------------------------------------------------

def scored_row(client, score, rounds, game_start, red_won=True, **scoreboard):
    line = dict(score=score, **scoreboard)
    return row_for(client, [make_round(winner='Red' if red_won else 'Blue')
                            for _ in range(rounds)],
                   red_won=red_won, blue_won=not red_won, game_start=game_start,
                   scoreboard={'R1': line})


class TestAggregates:
    def test_acs_is_total_score_over_total_rounds(self, client):
        rows = [scored_row(client, 6000, 20, 2, kills=30, assists=2, damage_made=2000),
                scored_row(client, 2600, 23, 1, kills=5, assists=12, damage_made=4100)]
        stats = client.aggregate_match_rows(rows)
        assert stats['acs'] == pytest.approx(8600 / 43)
        # Not the old damage + 70 * kills + 25 * assists estimate
        assert stats['acs'] != pytest.approx((6100 + 70 * 35 + 25 * 14) / 43)
        assert stats['adr'] == pytest.approx(6100 / 43)

    def test_a_legacy_row_without_a_score_has_no_acs(self, client):
        scored = scored_row(client, 6000, 20, 2)
        legacy = scored_row(client, 2600, 23, 1)
        legacy['score'] = None
        stats = client.aggregate_match_rows([scored, legacy])
        assert stats['acs'] == pytest.approx(6000 / 20)     # the scored match only
        assert client.aggregate_match_rows([legacy])['acs'] is None

    def test_recent_matches_stay_newest_first(self, client):
        # Newest first: a loss, then two wins, then an older loss
        outcomes = [(False, 4), (True, 3), (True, 2), (False, 1)]
        rows = [scored_row(client, 1000 * start, 13, start, red_won=won)
                for won, start in outcomes]
        stats = client.aggregate_match_rows(rows)
        assert [m['score'] for m in stats['recent_matches']] == [4000, 3000, 2000, 1000]
        assert [m['won'] for m in stats['recent_matches']] == [False, True, True, False]
        assert (stats['current_win_streak'], stats['current_loss_streak']) == (0, 1)
        assert (stats['max_win_streak'], stats['max_loss_streak']) == (2, 1)

    def test_a_draw_ends_a_streak(self, client):
        rows = [scored_row(client, 1000, 13, 3),
                row_for(client, [make_round()], red_won=False, blue_won=False, game_start=2),
                scored_row(client, 1000, 13, 1)]
        stats = client.aggregate_match_rows(rows)
        assert stats['max_win_streak'] == 1
        assert stats['current_win_streak'] == 1

    def test_unmeasured_rates_are_none_not_zero(self, client):
        row = scored_row(client, 4000, 20, 1, kills=15, headshots=5, bodyshots=15)
        row['extra']['analysis_valid'] = False
        stats = client.aggregate_match_rows([row])
        assert stats['analysed_matches'] == 0
        for key in ('kast_percentage', 'first_blood_rate', 'survival_rate', 'pistol_win_rate',
                    'eco_win_rate', 'clutch_success_rate', 'entry_success_rate', 'accuracy'):
            assert stats[key] is None, key
        for key in ('plants', 'defuses', 'money_spent', 'friendly_fire_damage', 'afk_rounds'):
            assert stats[key] is None, key
        # Scoreboard stats are still there
        assert stats['acs'] == pytest.approx(200)
        assert stats['headshot_percentage'] == pytest.approx(25)
        assert set(stats['performance_ratings']) == {'fragger', 'support', 'accuracy'}

    def test_no_clutch_attempts_means_no_clutch_rate(self, client):
        stats = client.aggregate_match_rows([scored_row(client, 4000, 20, 1)])
        assert stats['clutch_success_rate'] is None
        assert stats['performance_ratings']['clutch'] == '🎲 Learning Clutches'

    def test_entry_success_is_first_kills_over_opening_duels(self, client):
        rounds = [make_round(kills=[kill('R1', 'B1', 5000)]),
                  make_round(kills=[kill('B1', 'R1', 5000)]),
                  make_round(kills=[kill('B1', 'R1', 5000)]),
                  make_round(kills=[kill('R2', 'B1', 5000)])]
        stats = client.aggregate_match_rows([row_for(client, rounds)])
        assert (stats['first_bloods'], stats['first_deaths']) == (1, 2)
        assert stats['entry_success_rate'] == pytest.approx(100 / 3)
        assert stats['first_blood_rate'] == pytest.approx(25)     # per round, a different stat

    @pytest.mark.parametrize('headshots, expected', [
        (40, '🎯 Headshot Machine'), (30, '🔥 Sharp Shooter'), (10, None)])
    def test_headshot_badges_read_the_headshot_share(self, client, headshots, expected):
        """The badge used to be computed before headshot % existed, so it read 0."""
        row = scored_row(client, 4000, 20, 1, headshots=headshots, bodyshots=100 - headshots)
        ratings = client.aggregate_match_rows([row])['performance_ratings']
        # Below 25% the verdict would need shot accuracy, which is unmeasured
        assert ratings.get('accuracy') == expected

    def test_no_survival_or_clutch_badge_without_measurement(self, client):
        ratings = client._calculate_performance_ratings(
            {'avg_kills': 10, 'avg_assists': 2, 'survival_rate': None, 'accuracy': None,
             'headshot_percentage': None, 'analysed_matches': 0})
        assert set(ratings) == {'fragger', 'support'}


# --- commands: what a Discord user sees ---------------------------------------

def make_cog():
    bot = MagicMock(spec=commands.Bot)
    with patch('commands.valorant_commands.BaseCommandCog.__init__', return_value=None):
        cog = ValorantCommands(bot)
    cog.logger = MagicMock()
    cog.match_tracker = MagicMock()
    cog.send_embed = AsyncMock()
    cog.send_error_embed = AsyncMock()
    cog.defer_if_slash = AsyncMock()
    return cog


def make_ctx():
    ctx = MagicMock(spec=commands.Context)
    ctx.author = MagicMock(spec=discord.Member)
    ctx.author.id = 1
    ctx.author.display_name = 'Tester'
    ctx.guild = MagicMock(spec=discord.Guild)
    ctx.send = AsyncMock()
    ctx.interaction = None
    return ctx


ACCOUNT = {'username': 'Tester', 'tag': 'NA1', 'puuid': 'R1'}


async def detailed_fields(stats):
    """Run /shootystatsdetailed over an aggregate; {field name: value}."""
    cog, ctx = make_cog(), make_ctx()
    with patch('commands.valorant_commands.valorant_client') as fake:
        fake.get_all_linked_accounts.return_value = [ACCOUNT]
        fake.get_linked_account.return_value = ACCOUNT
        fake.get_player_stats = AsyncMock(return_value=stats)
        await cog.detailed_valorant_stats.callback(cog, ctx)
    cog.send_error_embed.assert_not_awaited()
    return {f['name']: f['value'] for f in cog.send_embed.call_args.kwargs['fields'] if f}


async def fun_fields(stats):
    """Run /shootyfun over an aggregate; {field name: value}."""
    cog, ctx = make_cog(), make_ctx()
    with patch('commands.valorant_commands.valorant_client') as fake:
        fake.get_all_linked_accounts.return_value = [ACCOUNT]
        fake.get_linked_account.return_value = ACCOUNT
        fake.get_player_stats = AsyncMock(return_value=stats)
        await cog.fun_valorant_stats.callback(cog, ctx)
    cog.send_error_embed.assert_not_awaited()
    return {f.name: f.value for f in ctx.send.call_args.kwargs['embed'].fields}


def field(fields, fragment):
    return next(value for name, value in fields.items() if fragment in name)


def busy_stats(client):
    """Two analysed matches for R1: Ascent (20 rounds, a win) is the newest,
    Bind (10 rounds, a loss) the older. Ascent holds one 3K, one 2K and a
    lost first duel; Bind holds one 4K."""
    ascent_rounds = ([make_round(kills=[kill('R1', v, 5000 + i)
                                        for i, v in enumerate(['B1', 'B2', 'B3'])]),
                      make_round(kills=[kill('R1', 'B1', 5000), kill('R1', 'B2', 6000)]),
                      make_round(kills=[kill('B1', 'R1', 5000)])]
                     + [make_round() for _ in range(17)])
    bind_rounds = ([make_round(winner='Blue', kills=[kill('R1', v, 5000 + i) for i, v in
                                                     enumerate(['B1', 'B2', 'B3', 'B4'])])]
                   + [make_round(winner='Blue') for _ in range(9)])
    ascent = row_for(client, ascent_rounds, game_start=2000, scoreboard={'R1': {
        'kills': 5, 'deaths': 1, 'score': 5000, 'damage_made': 3000, 'damage_received': 2000,
        'headshots': 10, 'bodyshots': 30}})
    bind = row_for(client, bind_rounds, game_start=1000, map_name='Bind',
                   red_won=False, blue_won=True, scoreboard={'R1': {
                       'kills': 4, 'deaths': 0, 'score': 1000, 'damage_made': 900,
                       'damage_received': 1500, 'headshots': 2, 'bodyshots': 8}})
    return client.aggregate_match_rows([ascent, bind])


class TestCommandDisplays:
    async def test_detailed_multikills_count_three_plus_kill_rounds(self, client):
        stats = busy_stats(client)
        assert stats['multikills'] == {'2k': 1, '3k': 1, '4k': 1, '5k': 0}
        advanced = field(await detailed_fields(stats), 'Advanced Stats')
        assert '**Multi-Kills:** 2 *(3+ kill rounds)*' in advanced

    async def test_detailed_shows_score_based_acs_and_newest_match_first(self, client):
        fields = await detailed_fields(busy_stats(client))
        assert '**ACS:** 200 ' in field(fields, 'Core Performance')      # 6000 / 30
        recent = field(fields, 'Recent Matches').split('\n')
        assert recent[0].startswith('W 5/1/0')        # Ascent, the newest
        assert recent[1].startswith('L 4/0/0')

    async def test_detailed_marks_a_draw_and_keeps_it_out_of_the_win_rate(self, client):
        draw = row_for(client, [make_round()], red_won=False, blue_won=False, game_start=5)
        win = row_for(client, [make_round()], game_start=4)
        fields = await detailed_fields(client.aggregate_match_rows([draw, win]))
        results = field(fields, 'Match Results')
        assert '**Win Rate:** 100.0%' in results
        assert '**Draws:** 1' in results
        assert field(fields, 'Recent Matches').split('\n')[0].startswith('D ')

    async def test_detailed_renders_unmeasured_values_as_a_dash(self, client):
        row = scored_row(client, 4000, 20, 1, kills=15, deaths=10)
        row['extra']['analysis_valid'] = False
        fields = await detailed_fields(client.aggregate_match_rows([row]))
        assert '**KAST:** - ' in field(fields, 'Core Performance')
        advanced = field(fields, 'Advanced Stats')
        for label in ('First Kills', 'First Deaths', 'Multi-Kills', 'FB Rate'):
            assert f'**{label}:** -' in advanced
        assert '**Clutch Success:** -' in field(fields, 'Streaks')
        assert not any('Player Style' in name for name in fields)

    async def test_fun_map_adr_is_damage_per_round(self, client):
        maps = field(await fun_fields(busy_stats(client)), 'Favorite Maps')
        assert '**Ascent:** 100%WR, 150 ADR (1G)' in maps      # 3000 / 20
        assert '**Bind:** 0%WR, 90 ADR (1G)' in maps           # 900 / 10

    async def test_fun_specialty_stats_use_the_labelled_definitions(self, client):
        specialty = field(await fun_fields(busy_stats(client)), 'Specialty Stats')
        # Four opening duels involved R1: three first kills, one first death
        assert '**Entry Success:** 75.0% (3 first kills, 1 first deaths)' in specialty
        # (3900 - 3500) / 30 rounds
        assert '+13 damage delta per round' in specialty
        assert 'Shot Accuracy' not in specialty
        assert '**Headshot Rate:** 24.0%' in specialty

    async def test_fun_lists_only_awarded_badges_and_all_clutch_sizes(self, client):
        rows = [row_for(client, [make_round(kills=last_one_standing(30000))])]
        fields = await fun_fields(client.aggregate_match_rows(rows))
        assert 'Unknown' not in field(fields, 'Player Archetype')
        assert '**1V1:** 1/1' in field(fields, 'Clutch Master')

    async def test_fun_unmeasured_stats_render_as_a_dash(self, client):
        row = scored_row(client, 4000, 20, 1, kills=15, deaths=10)
        row['extra']['analysis_valid'] = False
        fields = await fun_fields(client.aggregate_match_rows([row]))
        specialty = field(fields, 'Specialty Stats')
        assert '**Entry Success:** -' in specialty
        assert '**Survival Rate:** -' in specialty
        assert field(fields, 'Clutch Master').startswith('-')
        assert field(fields, 'Multi-Kill').startswith('-')

    async def test_fun_draws_do_not_lower_agent_or_map_win_rates(self, client):
        draw = row_for(client, [make_round()], red_won=False, blue_won=False, game_start=5)
        win = row_for(client, [make_round()], game_start=4)
        only_draw = row_for(client, [make_round()], red_won=False, blue_won=False,
                            game_start=3, map_name='Bind')
        fields = await fun_fields(client.aggregate_match_rows([draw, win, only_draw]))
        assert '**Jett:** 100%WR' in field(fields, 'Agent Mastery')
        maps = field(fields, 'Favorite Maps')
        assert '**Ascent:** 100%WR' in maps
        assert '**Bind:** no decided games' in maps

    async def leaderboard(self, stats_by_name, stat_type):
        cog, ctx = make_cog(), make_ctx()
        members = []
        for index, (name, stats) in enumerate(stats_by_name.items()):
            member = MagicMock(spec=discord.Member)
            member.id = index
            member.display_name = name
            members.append({'member': member, 'account': ACCOUNT, 'stats': stats})
        cog._gather_member_stats = AsyncMock(return_value=members)
        await cog.valorant_leaderboard.callback(cog, ctx, stat_type)
        return cog, ctx

    async def test_leaderboard_multikill_server_average_is_the_member_mean(self, client):
        def three_matches(kills_per_round):
            """Three one-round matches with that many R1 kills in the round."""
            victims = BLUE[:kills_per_round]
            return client.aggregate_match_rows([
                row_for(client, [make_round(kills=[kill('R1', v, 5000 + i)
                                                   for i, v in enumerate(victims)])],
                        game_start=start)
                for start in (3, 2, 1)])

        cog, ctx = await self.leaderboard(
            {'Bravo': three_matches(2), 'Alpha': three_matches(4), 'Charlie': three_matches(1)},
            'multikill')
        embed = ctx.send.call_args.kwargs['embed']
        server = next(f.value for f in embed.fields if 'Server Stats' in f.name)
        assert '**Server Average:** 2' in server            # (3 + 3 + 0) / 3, not 0
        top = next(f.value for f in embed.fields if 'Top Performers' in f.name)
        assert '**Alpha** - 3 ' in top and '**Charlie** - 0 ' in top
        assert top.index('Charlie') > max(top.index('Alpha'), top.index('Bravo'))

    async def test_leaderboard_leaves_out_members_without_a_measured_value(self, client):
        unmeasured = scored_row(client, 4000, 20, 1)
        unmeasured['extra']['analysis_valid'] = False
        no_clutch_data = client.aggregate_match_rows([unmeasured] * 3)
        clutcher = client.aggregate_match_rows(
            [row_for(client, [make_round(kills=last_one_standing(30000))])] * 3)
        cog, ctx = await self.leaderboard(
            {'Alpha': clutcher, 'Bravo': no_clutch_data}, 'clutch')
        embed = ctx.send.call_args.kwargs['embed']
        top = next(f.value for f in embed.fields if 'Top Performers' in f.name)
        assert 'Alpha' in top and 'Bravo' not in top
        assert '**Players:** 1' in next(f.value for f in embed.fields
                                        if 'Server Stats' in f.name)

    async def test_leaderboard_with_nothing_measured_says_so(self, client):
        unmeasured = scored_row(client, 4000, 20, 1)
        unmeasured['extra']['analysis_valid'] = False
        stats = client.aggregate_match_rows([unmeasured] * 3)
        cog, ctx = await self.leaderboard({'Alpha': stats}, 'clutch')
        ctx.send.assert_not_awaited()
        assert 'measured' in cog.send_embed.call_args.args[2]

    async def test_compare_shows_a_dash_and_awards_no_category_for_unmeasured(self, client):
        unmeasured = scored_row(client, 4000, 20, 1, kills=15, deaths=10)
        unmeasured['extra']['analysis_valid'] = False
        stats = {'A': busy_stats(client), 'B': client.aggregate_match_rows([unmeasured])}
        other = MagicMock(spec=discord.Member)
        other.id = 2
        other.display_name = 'Other'
        cog, ctx = make_cog(), make_ctx()
        with patch('commands.valorant_commands.valorant_client') as fake:
            fake.get_linked_account.side_effect = lambda uid: dict(
                ACCOUNT, username='A' if uid == 2 else 'B')
            fake.get_player_stats = AsyncMock(side_effect=lambda u, t, **kw: stats[u])
            fake.get_mmr = AsyncMock(return_value=None)
            await cog.compare_players.callback(cog, ctx, other)
        cog.send_error_embed.assert_not_awaited()
        table = ctx.send.call_args.kwargs['embed'].description
        kast_line = next(line for line in table.split('\n') if line.startswith('KAST'))
        measured = f"{stats['A']['kast_percentage']:.0f}%"
        assert kast_line.split() == ['KAST', measured, '-']   # no star for either side


class TestDisplayHelpers:
    def test_format_stat(self):
        assert valorant_commands.format_stat(None) == '-'
        assert valorant_commands.format_stat(12.345, '.1f', '%') == '12.3%'
        assert valorant_commands.format_stat(0.0, '.1f', '%') == '0.0%'
        assert valorant_commands.format_stat(-3.6, '+.0f') == '-4'

    def test_multikill_rounds(self):
        stats = {'analysed_matches': 2, 'multikills': {'2k': 64, '3k': 20, '4k': 9, '5k': 1}}
        assert valorant_commands.multikill_rounds(stats) == 30
        assert valorant_commands.multikill_rounds(stats, 2) == 94
        assert valorant_commands.multikill_rounds({'analysed_matches': 0}) is None

    def test_result_marker(self):
        assert [valorant_commands.result_marker(v) for v in (True, False, None)] == ['W', 'L', 'D']

    def test_recap_headshot_share_is_unavailable_without_hits(self):
        match = {'metadata': {'rounds_played': 20}, 'rounds': [], 'players': {'all_players': []}}
        pdata = {'stats': {'kills': 1, 'deaths': 1, 'assists': 0, 'score': 100}}
        stats = msd.player_display_stats(match, pdata, puuid=None)
        assert stats['hs'] is None
        assert msd._format_value('hs', stats['hs']) == '-'


def test_fixture_matches_are_not_mutated_by_the_row_builder(client):
    match = make_match([make_round(kills=FOUR_KILLS_THEN_SELF_DEATH,
                                   damage=[('R1', 'R2', 12)], afk=['R3'])])
    before = copy.deepcopy(match)
    client.build_match_stats_row(match, 'R1')
    assert match == before
