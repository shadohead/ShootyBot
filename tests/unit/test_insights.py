"""Stat insights: side analysis, relationship maths, charts, the card and command."""

import math
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
import pytz
from freezegun import freeze_time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

import insight_chart
import insight_view
import insights
import trends
from database import DatabaseManager
from tests.drawings import chart_words
from trend_view import PlayerData
from valorant_client import ValorantClient

NOW = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
UTC = pytz.UTC
PNG = b'\x89PNG'


def row(mode='competitive', days_ago=1.0, head=10, body=30, kills=20, deaths=10,
        won=1, rounds=20, **extra):
    base = {
        'match_id': extra.pop('match_id', f"{mode}-{days_ago}"),
        'puuid': 'p1', 'mode': mode, 'map': 'Ascent', 'agent': 'Jett',
        'started_at': (NOW - timedelta(days=days_ago)).isoformat(),
        'kills': kills, 'deaths': deaths, 'assists': 5, 'score': 5000,
        'headshots': head, 'bodyshots': body, 'legshots': 0,
        'damage_made': 3000, 'damage_received': 2500,
        'rounds_played': rounds, 'won': won, 'has_rich': 0, 'has_sides': 0,
        'practice_covered': True, 'analysis_version': trends.ANALYSIS_VERSION,
        'analysis_valid': True,
    }
    base.update(extra)
    return base


def prepared(rows, range_key='all'):
    return trends.filter_rows(rows, tuple(trends.MODES), range_key, NOW, UTC)


def history():
    """40 competitive games where good aim goes with winning, plus team
    deathmatch practice before every other one."""
    rows = []
    for i in range(40):
        won = i % 2
        rows.append(row(days_ago=40 - i, won=won, match_id=f'c{i}',
                        head=8 + 6 * won + i % 3, kills=12 + 8 * won + i % 4,
                        deaths=16 - 6 * won, map=('Ascent', 'Bind', 'Split')[i % 3],
                        agent=('Jett', 'Omen')[i % 2 if i % 5 else 0],
                        # The (i // 2) term keeps attack win % varying among the
                        # won games, the only days the cross-mode link pairs.
                        # Without it that link is a constant whenever the card's
                        # shifted timestamps stay on the same calendar day.
                        has_rich=1, has_sides=1, atk_rounds=10,
                        atk_wins=4 + 3 * won + (i // 2) % 3,
                        atk_kills=8, atk_deaths=7, def_rounds=10, def_wins=5,
                        def_kills=7, def_deaths=7))
        if won:
            rows.append(row('teamdeathmatch', days_ago=40 - i + 0.03, won=None, rounds=None,
                            match_id=f't{i}', head=12 + i % 5, kills=30))
    return rows


@pytest.fixture
def client():
    with patch('valorant_client.HENRIK_API_KEY', ''):
        return ValorantClient()


@pytest.fixture
def temp_db():
    with tempfile.TemporaryDirectory() as tmpdir:
        yield DatabaseManager(db_path=os.path.join(tmpdir, 'test.db'))


# ---------------------------------------------------------------------------
# Attack / defense inference
# ---------------------------------------------------------------------------

PLAYERS = {'p1': {'puuid': 'p1', 'team': 'Red'}, 'p2': {'puuid': 'p2', 'team': 'Blue'}}


def game_round(winner, planter=None, kills=()):
    """One round: ``kills`` are (killer, victim) pairs."""
    stats = []
    for puuid in PLAYERS:
        events = [{'victim_puuid': victim, 'kill_time_in_round': 1000 * (n + 1)}
                  for n, (killer, victim) in enumerate(kills) if killer == puuid]
        stats.append({'player_puuid': puuid, 'kills': len(events), 'kill_events': events,
                      'damage': 0, 'economy': {'loadout_value': 800}})
    return {'winning_team': winner,
            'plant_events': {'planted_by': {'puuid': planter}} if planter else None,
            'player_stats': stats}


class TestAttackingTeam:
    def sides(self, rounds, mode='Competitive'):
        return ValorantClient._attacking_team_by_round(rounds, PLAYERS, mode)

    def test_first_half_planter_attacks_then_sides_swap(self):
        rounds = [game_round('Red')] * 3 + [game_round('Red', planter='p1')] \
            + [game_round('Blue')] * 20
        sides = self.sides(rounds)
        assert sides[:12] == ['red'] * 12
        assert sides[12:24] == ['blue'] * 12

    def test_no_first_half_plant_falls_back_to_second_half(self):
        rounds = [game_round('Red')] * 12 + [game_round('Blue', planter='p1')]
        sides = self.sides(rounds)
        assert sides[:12] == ['blue'] * 12 and sides[12] == 'red'

    def test_overtime_round_only_known_when_spike_planted(self):
        rounds = [game_round('Red', planter='p1')] * 24 \
            + [game_round('Red'), game_round('Blue', planter='p2')]
        sides = self.sides(rounds)
        assert sides[24] is None and sides[25] == 'blue'

    def test_no_plants_at_all_means_unknown(self):
        assert self.sides([game_round('Red')] * 13) == [None] * 13

    def test_modes_without_halves_have_no_sides(self):
        assert self.sides([game_round('Red', planter='p1')] * 3, 'Team Deathmatch') == [None] * 3

    def test_swiftplay_half_is_four_rounds(self):
        sides = self.sides([game_round('Red', planter='p2')] * 8, 'Swiftplay')
        assert sides == ['blue'] * 4 + ['red'] * 4


class TestSideStatsInMatchRow:
    def match(self):
        # p1 (red) attacks first: wins 2 of 12 attack rounds with 3 kills and
        # 1 death, then wins all 5 defense rounds with 5 kills.
        rounds = [game_round('Red', planter='p1', kills=[('p1', 'p2')]),
                  game_round('Red', kills=[('p1', 'p2'), ('p1', 'p2')])]
        rounds += [game_round('Blue', kills=[('p2', 'p1')])] + [game_round('Blue')] * 9
        rounds += [game_round('Red', kills=[('p1', 'p2')])] * 5
        return {
            'metadata': {'matchid': 'm1', 'mode': 'Competitive', 'map': 'Ascent',
                         'game_start': 1796500000, 'rounds_played': len(rounds)},
            'players': {'all_players': [
                {'puuid': 'p1', 'team': 'Red', 'character': 'Jett', 'name': 'a', 'tag': '1',
                 'stats': {'kills': 8, 'deaths': 1, 'assists': 0, 'score': 2000,
                           'headshots': 4, 'bodyshots': 8, 'legshots': 0},
                 'damage_made': 1500, 'damage_received': 300},
                {'puuid': 'p2', 'team': 'Blue', 'character': 'Omen', 'name': 'b', 'tag': '2',
                 'stats': {'kills': 1, 'deaths': 8, 'assists': 0, 'score': 400,
                           'headshots': 0, 'bodyshots': 3, 'legshots': 0},
                 'damage_made': 300, 'damage_received': 1500}]},
            'teams': {'red': {'has_won': False, 'rounds_won': 7, 'rounds_lost': 10},
                      'blue': {'has_won': True, 'rounds_won': 10, 'rounds_lost': 7}},
            'rounds': rounds,
        }

    def test_extra_carries_the_split(self, client):
        extra = client.build_match_stats_row(self.match(), 'p1')['extra']
        assert (extra['atk_rounds'], extra['atk_wins']) == (12, 2)
        assert (extra['atk_kills'], extra['atk_deaths']) == (3, 1)
        assert (extra['def_rounds'], extra['def_wins']) == (5, 5)
        assert (extra['def_kills'], extra['def_deaths']) == (5, 0)

    def test_opponent_sees_the_mirror_image(self, client):
        extra = client.build_match_stats_row(self.match(), 'p2')['extra']
        assert (extra['def_rounds'], extra['def_wins']) == (12, 10)
        assert (extra['atk_rounds'], extra['atk_wins']) == (5, 0)

    def test_trend_rows_expose_sides_only_when_analysed(self, client, temp_db):
        match = self.match()
        stats_row = client.build_match_stats_row(match, 'p1')
        temp_db.store_player_match_stats_bulk([('p1', 'm1', stats_row)])
        temp_db.store_player_match_light_bulk(
            [('p1', 'm1', client.light_row_from_match(match, 'p1'))])
        # A row analysed before side tracking existed: no side keys in extra.
        old = dict(stats_row, extra={k: v for k, v in stats_row['extra'].items()
                                     if k[:4] not in ('atk_', 'def_')})
        old['extra']['analysis_version'] = 0
        temp_db.store_player_match_stats_bulk([('p1', 'm0', old)])
        light_old = dict(client.light_row_from_match(match, 'p1'),
                         started_at='2020-01-01T00:00:00+00:00')
        temp_db.store_player_match_light_bulk([('p1', 'm0', light_old)])

        before, after = temp_db.get_trend_rows(['p1'])
        assert before['has_rich'] == 0 and before['has_sides'] == 0
        assert trends.needs_analysis(before)
        assert after['has_sides'] == 1 and after['atk_rounds'] == 12 and after['def_wins'] == 5
        assert not trends.needs_analysis(after)

        atk = trends.STATS['atk'].compute(trends.accumulate([before, after]))
        assert atk == pytest.approx(2 / 12 * 100)   # the unanalysed row adds nothing

    def test_practice_games_never_need_analysis(self):
        assert not trends.needs_analysis(row('deathmatch', rounds=None))


class TestSideStats:
    def test_side_stats_pool_counts(self):
        rows = [row(has_rich=1, has_sides=1, atk_rounds=12, atk_wins=3, atk_kills=6,
                    atk_deaths=12, def_rounds=10, def_wins=8, def_kills=12, def_deaths=6),
                row(has_rich=1, has_sides=1, atk_rounds=4, atk_wins=4, atk_kills=6,
                    atk_deaths=0, def_rounds=0, def_wins=0, def_kills=0, def_deaths=0)]
        totals = trends.accumulate(rows)
        assert trends.STATS['atk'].compute(totals) == pytest.approx(7 / 16 * 100)
        assert trends.STATS['def'].compute(totals) == pytest.approx(80)
        assert trends.STATS['atkkd'].compute(totals) == pytest.approx(1.0)
        assert trends.STATS['defkd'].compute(totals) == pytest.approx(2.0)

    def test_no_side_data_is_no_value(self):
        assert trends.STATS['atk'].compute(trends.accumulate([row()])) is None

    def test_pistol_rounds(self):
        totals = trends.accumulate([row(has_rich=1, pistol_rounds_won=1, pistol_rounds_played=2),
                                    row(has_rich=1, pistol_rounds_won=2, pistol_rounds_played=2)])
        assert trends.STATS['pistol'].compute(totals) == pytest.approx(75)

    def test_side_stats_are_rich_stats(self):
        assert trends.SIDE_STATS < trends.RICH_STATS


# ---------------------------------------------------------------------------
# Insight maths
# ---------------------------------------------------------------------------

class TestWinFactors:
    def test_ranks_the_stat_that_separates_results_first(self):
        factors = insights.win_factors(prepared(history()), ('hs', 'kd', 'def'))
        by_stat = {f.stat: f for f in factors}
        assert factors[0].stat == 'kd' and factors[0].effect > 0.8
        assert by_stat['kd'].in_wins > by_stat['kd'].in_losses
        assert by_stat['kd'].wins == by_stat['kd'].losses == 20
        # Defense win rate is identical in every game: nothing to separate.
        assert 'def' not in by_stat

    def test_levels_are_pooled_from_counts_not_averaged(self):
        rows = [row(won=1, head=1, body=1, days_ago=i) for i in range(1, 6)]
        rows += [row(won=1, head=0, body=98, days_ago=6)]
        rows += [row(won=0, head=1, body=9, days_ago=10 + i) for i in range(6)]
        (factor,) = insights.win_factors(rows, ('hs',))
        assert factor.in_wins == pytest.approx(5 / 108 * 100)

    def test_needs_enough_wins_and_losses(self):
        rows = [row(won=1, days_ago=i, head=i) for i in range(1, 30)]
        rows += [row(won=0, days_ago=40 + i) for i in range(insights.MIN_GROUP_GAMES - 1)]
        assert insights.win_factors(rows, ('hs',)) == []

    def test_undecided_games_are_ignored(self):
        assert insights.win_factors([row('deathmatch', won=None)] * 30, ('kd',)) == []

    def test_gap_and_negative_direction(self):
        rows = [row(won=1, deaths=5 + i % 2, days_ago=i) for i in range(1, 8)]
        rows += [row(won=0, deaths=2 + i % 2, days_ago=20 + i) for i in range(7)]
        (factor,) = insights.win_factors(rows, ('kd',))
        assert factor.effect < 0 and factor.gap < 0

    def test_perfect_separation_is_explicit_not_dropped(self):
        import math
        rows = [row(won=1, kills=20, days_ago=i) for i in range(1, 6)]
        rows += [row(won=0, kills=10, days_ago=10 + i) for i in range(5)]
        (factor,) = insights.win_factors(rows, ('kills',))
        assert factor.separated and math.isinf(factor.effect) and factor.effect > 0
        assert (factor.in_wins, factor.in_losses) == (20, 10)
        assert insights.effect_label(factor.effect) == 'complete separation'
        # The same constant on both sides is still nothing to separate.
        flat = [row(won=i % 2, kills=15, days_ago=i) for i in range(1, 11)]
        assert insights.win_factors(flat, ('kills',)) == []

    def test_pooled_levels_keep_deathless_games(self):
        rows = [row(won=1, kills=10 + i, deaths=10, days_ago=i) for i in range(1, 6)]
        rows.append(row(won=1, kills=30, deaths=0, days_ago=6))
        rows += [row(won=0, kills=5 + i % 2, deaths=10, days_ago=10 + i)
                 for i in range(5)]
        (factor,) = insights.win_factors(rows, ('kd',))
        # Pooled wins count the deathless game's kills and the game itself,
        # even though its own K/D cannot join the per-game effect sample.
        assert factor.in_wins == pytest.approx((sum(range(11, 16)) + 30) / 50)
        assert factor.wins == 6

    def test_mixed_direction_is_flagged(self):
        # Per game, headshot % runs higher in wins; pooled over all shots it
        # runs lower, because the one huge game in wins drags the pool down.
        rows = [row(won=1, head=8, body=12, days_ago=i) for i in range(1, 5)]
        rows.append(row(won=1, head=20, body=180, days_ago=5))
        rows += [row(won=0, head=25, body=75, days_ago=10 + i) for i in range(5)]
        (factor,) = insights.win_factors(rows, ('hs',))
        assert factor.effect > 0 and factor.gap < 0
        assert factor.mixed and not factor.separated

    @pytest.mark.parametrize('effect,label', [
        (0.1, 'no real difference'), (-0.3, 'small difference'),
        (0.6, 'clear difference'), (-1.4, 'big difference')])
    def test_effect_label(self, effect, label):
        assert insights.effect_label(effect) == label


class TestLevels:
    def test_thirds_of_own_games_with_win_rates(self):
        levels = insights.win_rate_by_level(prepared(history()), 'kd')
        assert [level.label for level in levels] == ['Low', 'Middle', 'High']
        assert sum(level.games for level in levels) == 40
        assert levels[0].win_rate == 0 and levels[-1].win_rate == 100
        assert levels[0].high <= levels[1].low <= levels[1].high <= levels[2].low

    def test_equal_values_are_never_split_by_result(self):
        # 10 losses then 20 wins, all with the same headshot %, plus a spread.
        same = [row(days_ago=i, won=int(i > 10), head=10, body=30) for i in range(1, 31)]
        spread = [row(days_ago=40 + i, won=i % 2, head=1 + i % 2, body=30) for i in range(6)]
        spread += [row(days_ago=50 + i, won=i % 2, head=20 + i, body=30) for i in range(6)]
        levels = insights.win_rate_by_level(same + spread, 'hs')
        assert [level.games for level in levels] == [6, 30, 6]
        assert levels[1].low == levels[1].high == 25
        assert levels[1].wins == 20

    def test_a_stat_that_never_varies_has_no_levels(self):
        rows = [row(days_ago=i, won=i % 2) for i in range(1, 31)]
        assert insights.win_rate_by_level(rows, 'hs') == []

    def test_too_few_games(self):
        rows = [row(days_ago=i) for i in range(1, insights.MIN_LEVEL_GAMES)]
        assert insights.win_rate_by_level(rows, 'hs') == []

    def test_games_without_the_stat_do_not_count(self):
        rows = [row(days_ago=i, head=0, body=0) for i in range(1, 30)]
        assert insights.win_rate_by_level(rows, 'hs') == []


class TestRelationship:
    def test_same_mode_pairs_per_game(self):
        rel = insights.relationship(prepared(history()), 'hs', 'competitive',
                                    'kd', 'competitive')
        assert rel.unit == 'game' and len(rel.points) == 40
        assert rel.r > 0.5 and rel.slope > 0

    def test_across_modes_pairs_days_with_both(self):
        rel = insights.relationship(prepared(history()), 'hs', 'teamdeathmatch',
                                    'hs', 'competitive')
        assert rel.unit == 'day' and len(rel.points) == 20
        assert rel.r is not None

    def test_win_rate_is_always_per_day(self):
        rows = [row(days_ago=1 + i // 2, won=i % 2, match_id=f'm{i}') for i in range(8)]
        rel = insights.relationship(prepared(rows), 'kd', 'competitive',
                                    'win', 'competitive')
        assert rel.unit == 'day' and len(rel.points) == 4
        assert all(y == 50 for _, y in rel.points)

    def test_too_few_points_gives_points_but_no_verdict(self):
        rows = [row(days_ago=i, head=i) for i in range(1, insights.MIN_POINTS)]
        rel = insights.relationship(prepared(rows), 'hs', 'competitive', 'kd', 'competitive')
        assert len(rel.points) == insights.MIN_POINTS - 1
        assert rel.r is None and rel.slope is None

    def test_constant_stat_has_no_correlation(self):
        rows = [row(days_ago=i, head=i) for i in range(1, 12)]
        rel = insights.relationship(prepared(rows), 'kd', 'competitive', 'hs', 'competitive')
        assert rel.r is None

    def test_pearson_and_fitted_line(self):
        points = [(1, 3), (2, 5), (3, 7), (4, 9), (5, 11), (6, 13)]
        assert insights.pearson(points) == pytest.approx(1)
        assert insights.pearson([(x, -y) for x, y in points]) == pytest.approx(-1)
        assert insights.pearson(points[:1]) is None

    @pytest.mark.parametrize('r,label', [
        (None, 'not enough data'), (0.1, 'no clear link'), (0.3, 'weak positive link'),
        (-0.5, 'moderate negative link'), (0.9, 'strong positive link')])
    def test_correlation_label(self, r, label):
        assert insights.correlation_label(r) == label


class TestWarmup:
    def test_splits_games_by_practice_beforehand(self):
        warmup = insights.warmup_effect(prepared(history()), 'competitive')
        assert (warmup.warm_games, warmup.cold_games) == (20, 20)
        by_stat = {m.stat: m for m in warmup.metrics}
        assert by_stat['win'].warm == 100 and by_stat['win'].cold == 0
        assert by_stat['kd'].warm > by_stat['kd'].cold

    def test_practice_outside_the_window_or_after_does_not_count(self):
        rows = [row(days_ago=1, match_id='g'),
                row('deathmatch', days_ago=1 + 3 / 24, won=None, match_id='early'),
                row('deathmatch', days_ago=1 - 1 / 24, won=None, match_id='after')]
        warmup = insights.warmup_effect(prepared(rows), 'competitive')
        assert (warmup.warm_games, warmup.cold_games) == (0, 1)
        assert all(m.warm is None for m in warmup.metrics)


class TestBreakdown:
    def test_maps_best_first(self):
        rows = [row(map='Bind', won=0, days_ago=1), row(map='Bind', won=1, days_ago=2),
                row(map='Ascent', won=1, days_ago=3), row(map=None, won=0, days_ago=4)]
        groups = insights.breakdown(prepared(rows), 'map', 'win')
        assert [(g.label, g.value, g.games) for g in groups] == [
            ('Ascent', 100, 1), ('Bind', 50, 2), ('Unknown', 0, 1)]

    def test_the_best_map_for_a_lower_is_better_stat_is_the_lowest(self):
        rows = [row(map=name, has_rich=1, first_deaths=deaths, days_ago=1 + i)
                for i, (name, deaths) in enumerate((('Bind', 4), ('Ascent', 1), ('Split', 2)))]
        groups = insights.breakdown(prepared(rows), 'map', 'fdr')
        assert [(g.label, g.value) for g in groups] == [
            ('Ascent', 5), ('Split', 10), ('Bind', 20)]

    def test_session_position_resets_after_a_long_break(self):
        hours = [0, 1, 2, 3, 4, 5, 20, 21]
        rows = [row(days_ago=5 - h / 24, match_id=f'm{h}') for h in hours]
        groups = insights.breakdown(prepared(rows), 'session', 'win')
        assert [(g.label, g.games) for g in groups] == [
            ('1st', 2), ('2nd', 2), ('3rd', 1), ('4th', 1), ('5th+', 2)]

    def test_weekdays_keep_calendar_order(self):
        rows = [row(days_ago=d) for d in range(7)]      # NOW is a Sunday
        groups = insights.breakdown(prepared(rows), 'weekday', 'kd')
        assert [g.label for g in groups] == ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

    def test_groups_without_the_stat_sort_last(self):
        rows = [row(agent='Jett', head=0, body=0, days_ago=1), row(agent='Omen', days_ago=2)]
        groups = insights.breakdown(prepared(rows), 'agent', 'hs')
        assert [g.label for g in groups] == ['Omen', 'Jett'] and groups[1].value is None

    def test_group_games_count_only_measured_games(self):
        # One analysed KAST game plus four unanalysed ones is one eligible
        # game, not five: thresholds and the games column must say so.
        rows = [row(map='Ascent', has_rich=1, kast_rounds=20, days_ago=1)]
        rows += [row(map='Ascent', days_ago=2 + i) for i in range(4)]
        rows += [row(map='Bind', has_rich=1, kast_rounds=10, days_ago=10 + i)
                 for i in range(5)]
        groups = {g.label: g for g in insights.breakdown(prepared(rows), 'map', 'kast')}
        assert (groups['Ascent'].value, groups['Ascent'].games) == (100, 1)
        assert (groups['Bind'].value, groups['Bind'].games) == (50, 5)

    def test_session_gap_of_exactly_three_hours_starts_a_new_session(self):
        rows = [row(days_ago=1 + 3 / 24, match_id='a'), row(days_ago=1, match_id='b')]
        groups = insights.breakdown(prepared(rows), 'session', 'win')
        assert [(g.label, g.games) for g in groups] == [('1st', 2)]

    def test_annotated_positions_carry_pre_range_session_context(self):
        full = prepared([row(days_ago=1 + 1 / 24, match_id='prior'),
                         row(days_ago=1, match_id='edge')])
        insights.annotate_session_positions(full)
        groups = insights.breakdown(full[1:], 'session', 'win')
        assert [(g.label, g.games) for g in groups] == [('2nd', 1)]

    def test_describe_modes(self):
        assert insights.describe_modes('competitive', 'competitive') == 'Competitive'
        assert (insights.describe_modes('teamdeathmatch', 'competitive')
                == 'Team Deathmatch vs Competitive')


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

def _png_height(chart):
    return int.from_bytes(chart.getvalue()[20:24], 'big')


class TestCharts:
    def rows(self):
        return prepared(history())

    def test_factors(self):
        factors = insights.win_factors(self.rows())
        assert insight_chart.render_factors(factors, 'T', 'S').getvalue().startswith(PNG)
        assert insight_chart.render_factors([], 'T') is None

    def test_levels(self):
        levels = insights.win_rate_by_level(self.rows(), 'hs')
        assert insight_chart.render_levels(levels, 'hs', 'T', 'S').getvalue().startswith(PNG)
        assert insight_chart.render_levels([], 'hs', 'T') is None

    def test_relationship_with_and_without_a_line(self):
        rel = insights.relationship(self.rows(), 'hs', 'competitive', 'dd', 'competitive')
        chart = insight_chart.render_relationship(rel, 'hs', 'dd', 'X', 'Y', 'T', 'S')
        assert chart.getvalue().startswith(PNG)
        few = insights.Relationship([(1.0, 2.0), (1.0, 2.0)], 'day', None, None, None)
        assert insight_chart.render_relationship(
            few, 'hs', 'kd', 'X', 'Y', 'T').getvalue().startswith(PNG)
        none = insights.Relationship([], 'day', None, None, None)
        assert insight_chart.render_relationship(none, 'hs', 'kd', 'X', 'Y', 'T') is None

    def test_warmup(self):
        warmup = insights.warmup_effect(self.rows(), 'competitive')
        assert insight_chart.render_warmup(warmup, 'T', 'S').getvalue().startswith(PNG)
        empty = insights.warmup_effect([], 'competitive')
        assert insight_chart.render_warmup(empty, 'T') is None

    def test_breakdown_including_negative_values(self):
        comp = [r for r in self.rows() if r['mode'] == 'competitive']
        for stat in ('win', 'dd'):
            groups = insights.breakdown(comp, 'map', stat)
            chart = insight_chart.render_breakdown(
                groups, stat, insights.pooled(trends.STATS[stat], comp), 'T', 'S')
            assert chart.getvalue().startswith(PNG)
        assert insight_chart.render_breakdown([], 'win', None, 'T') is None

    def test_breakdown_marks_groups_with_too_few_games(self):
        groups = [insights.Group('Ascent', 60.0, 9), insights.Group('Bind', 100.0, 1)]
        chart = insight_chart.render_breakdown(groups, 'win', 64.0, 'T', 'S', min_games=3)
        plain = insight_chart.render_breakdown(groups, 'win', 64.0, 'T', 'S')
        assert chart.getvalue() != plain.getvalue()

    def test_words_never_overlap_and_no_colour_is_explained(self, monkeypatch):
        rows, factor = self.rows(), insights.Factor
        gaps = [factor('kd', 1.3, 0.7, 9, 9, 1.4), factor('def', 61.0, 35.0, 9, 9, math.inf),
                factor('mk', 0.6, 0.9, 9, 9, -1.5), factor('atk', 61.0, 65.0, 9, 9, 0.5)]
        warmup = insights.Warmup(5, 5, [insights.WarmupMetric('win', 100.0, 0.0, 5, 5),
                                        insights.WarmupMetric('dd', -30.0, 120.0, 5, 5),
                                        insights.WarmupMetric('kd', 0.9, 1.2, 5, 1)])
        groups = [insights.Group('Ascent', 60.0, 9), insights.Group('Iron 1 and Bronze 3', -100.0, 1)]
        rel = insights.relationship(rows, 'hs', 'competitive', 'dd', 'competitive')

        def words(render, *args, **kwargs):
            shown = chart_words(monkeypatch, lambda: render(*args, 'A title', 'who', **kwargs))
            assert not re.search('gr[ae]y|colou?r|longer|better|dot|bar', ' '.join(shown), re.I)
            return shown
        shown = words(insight_chart.render_factors, gaps)
        assert {'higher in losses', 'higher in wins', 'completely separates'} <= set(shown)
        assert 'Attack round win % (mixed)' in shown and shown.count('big gap') == 2
        assert 'higher in wins' not in words(insight_chart.render_factors, gaps[:2])
        assert 'only 1' in words(insight_chart.render_breakdown, groups, 'dd', 64.0, min_games=3)
        assert {'warm', 'cold'} <= set(words(insight_chart.render_warmup, warmup))
        words(insight_chart.render_levels, insights.win_rate_by_level(rows, 'hs'), 'hs')
        words(insight_chart.render_relationship, rel, 'hs', 'dd', 'X', 'Y')

    def test_warmup_with_no_difference_and_a_drop(self):
        warmup = insights.Warmup(5, 5, [insights.WarmupMetric('win', 50.0, 50.0, 5, 5),
                                        insights.WarmupMetric('kd', 0.9, 1.2, 5, 5)])
        assert insight_chart.render_warmup(warmup, 'T', 'S').getvalue().startswith(PNG)

    @pytest.mark.parametrize('title,lines', [
        ('Short title', ['Short title']),
        ('KAST separates your wins from your losses the most',
         ['KAST separates your wins from your losses the most']),
        ('When Team Deathmatch Headshot % is higher, Competitive Attack round win % '
         'tends to be higher',
         ['When Team Deathmatch Headshot % is higher,',
          'Competitive Attack round win % tends to be higher']),
        ('', [''])])
    def test_titles_wrap_evenly_without_orphans(self, title, lines):
        assert insight_chart._wrap_title(title) == lines

    def test_long_titles_make_the_image_taller_not_clipped(self):
        levels = insights.win_rate_by_level(self.rows(), 'hs')
        short = insight_chart.render_levels(levels, 'hs', 'Short')
        long = insight_chart.render_levels(levels, 'hs', 'word ' * 30)
        assert _png_height(long) > _png_height(short)


# ---------------------------------------------------------------------------
# The card
# ---------------------------------------------------------------------------

def _custom_ids(view):
    return [c.custom_id for c in view.walk_children() if getattr(c, 'custom_id', None)]


def _texts(view):
    return '\n'.join(c.content for c in view.walk_children()
                     if isinstance(c, discord.ui.TextDisplay))


def _selects(view):
    return {c.kind: c.item for c in view.walk_children()
            if isinstance(c, insight_view.InsightSelect)}


def recent_history():
    """history(), shifted to end within the last day (the card filters on the
    real clock). Whole days only: games minutes apart must not straddle
    midnight just because the tests ran near it."""
    shift = timedelta(days=(datetime.now(timezone.utc) - NOW).days)
    rows = history()
    for r in rows:
        r['started_at'] = (datetime.fromisoformat(r['started_at']) + shift).isoformat()
    return rows


async def build(state, rows=None, accounts=None, sync_failed=False):
    accounts = [{'puuid': 'p1'}] if accounts is None else accounts
    data = PlayerData('Ming', accounts, [a['puuid'] for a in accounts],
                      recent_history() if rows is None else rows, sync_failed)
    fake_client = MagicMock()
    with patch('insight_view.load_player_data', AsyncMock(return_value=data)), \
            patch('insight_view.valorant_client', fake_client):
        view, files = await insight_view.build_insight_message(state, MagicMock(), MagicMock())
    return view, files, fake_client


class TestInsightState:
    STATE = insight_view.InsightState(123456789012345678, 'link', '30d', 'unrated', 'atk',
                                      'deathmatch', 'kd', 'agent')

    def test_round_trip_through_every_control(self):
        items = [insight_view.InsightSelect(self.STATE, kind) for kind in insight_view._SELECTS]
        items += [insight_view.InsightPlayerSelect(self.STATE),
                  insight_view.InsightButton(self.STATE, 'r', '14d'),
                  insight_view.InsightButton(self.STATE, 'f', 'now')]
        for item in items:
            pattern = type(item).__discord_ui_compiled_template__
            match = pattern.fullmatch(item.custom_id)
            assert match, item.custom_id
            assert insight_view.InsightState.decode(match) == self.STATE

    def test_unknown_fields_fall_back_to_defaults(self):
        match = re.fullmatch(insight_view._STATE_RE, '5:gone:1y:9:nope:8:nah:planet')
        assert insight_view.InsightState.decode(match) == insight_view.InsightState(5)

    def test_longest_custom_id_fits_discord_limit(self):
        def longest(keys):
            return max(keys, key=len)

        state = insight_view.InsightState(
            2 ** 64 - 1, longest(insight_view.VIEWS), longest(trends.RANGES), 'spikerush',
            longest(trends.STATS), 'spikerush', longest(trends.STATS),
            longest(insights.DIMENSIONS))
        ids = [insight_view.InsightSelect(state, kind).custom_id
               for kind in insight_view._SELECTS]
        ids += [insight_view.InsightButton(state, 'r', key).custom_id for key in trends.RANGES]
        assert max(map(len, ids)) <= 100

    def test_views_swap_choices_they_cannot_use(self):
        state = insight_view.InsightState(1, 'levels', stat='win').normalized()
        assert state.stat == trends.DEFAULT_STAT
        state = insight_view.InsightState(1, 'warmup', mode='deathmatch').normalized()
        assert state.mode == 'competitive'
        untouched = insight_view.InsightState(1, 'split', stat='win', mode='deathmatch')
        assert untouched.normalized() == untouched

    def test_every_select_stays_within_discord_limits(self):
        for view in insight_view.VIEWS:
            state = insight_view.InsightState(1, view)
            for kind in insight_view._SELECTS:
                options = insight_view._select_options(state, kind)
                assert 1 <= len(options) <= 25
                assert sum(o.default for o in options) == 1
                assert all(len(o.label) <= 100 and len(o.description or '') <= 100
                           for o in options)


class TestBuildInsightMessage:
    @pytest.mark.asyncio
    async def test_factors_card(self):
        view, files, client = await build(insight_view.InsightState(1))
        assert [f.filename for f in files] == ['insight.png']
        text = _texts(view)
        assert '## 🔎 What separates wins from losses - Ming' in text
        assert 'in wins,' in text and 'big difference' in text
        assert 'not proof of cause' in text
        assert set(_selects(view)) == {'v', 'm'}
        ids = _custom_ids(view)
        assert len(ids) == len(set(ids)) == 2 + len(trends.RANGES) + 1 + 1
        assert view.to_components()[0]['type'] == 17
        client.schedule_rich_backfill.assert_not_called()

    @pytest.mark.asyncio
    async def test_factors_without_enough_results(self):
        view, files, _ = await build(insight_view.InsightState(1, mode='deathmatch'))
        assert files == []
        text = _texts(view)
        assert 'Not enough Deathmatch results' in text and '0 wins and 0 losses' in text
        assert 'not proof of cause' not in text

    @pytest.mark.asyncio
    async def test_levels_card(self):
        view, files, _ = await build(insight_view.InsightState(1, 'levels', stat='kd'))
        text = _texts(view)
        assert len(files) == 1 and '**0% → ' in text and '→ 100%**' in text
        assert 'You win more often in your high K/D games (100 pts).' in text
        selects = _selects(view)
        assert set(selects) == {'v', 'm', 's'}
        assert 'win' not in [o.value for o in selects['s'].options]

    @pytest.mark.asyncio
    async def test_levels_too_few_games(self):
        view, files, _ = await build(insight_view.InsightState(1, 'levels', mode='unrated'))
        assert files == [] and f'0 of the {insights.MIN_LEVEL_GAMES} needed' in _texts(view)

    @pytest.mark.asyncio
    async def test_levels_of_a_stat_that_never_varies(self):
        view, files, _ = await build(insight_view.InsightState(1, 'levels', stat='def'))
        assert files == []
        assert 'Your Defense round win % is the same in too many' in _texts(view)

    @pytest.mark.asyncio
    async def test_link_across_modes(self):
        rows = history()
        # The paired days all have wins in this fixture, so vary attack stats
        # within those wins to give the link two non-constant inputs.
        for i, row in enumerate(r for r in rows if r['mode'] == 'competitive'):
            row['atk_wins'] = 4 + i % 5
        with freeze_time(NOW), patch('insight_view._timezone', return_value=UTC):
            view, files, _ = await build(insight_view.InsightState(1, 'link', stat='atk'), rows)
        text = _texts(view)
        assert len(files) == 1 and 'across 20 days' in text
        assert 'each point is a day you played both modes' in text
        assert 'Team Deathmatch Headshot %' in text and 'Competitive Attack round win %' in text
        selects = _selects(view)
        assert list(selects) == ['v', 'xs', 'xm', 's', 'm']
        chosen = {kind: next(o.label for o in s.options if o.default)
                  for kind, s in selects.items()}
        assert chosen == {'v': 'Stat vs stat', 'xs': 'Horizontal: Headshot %',
                          'xm': 'In: Team Deathmatch', 's': 'Vertical: Attack round win %',
                          'm': 'In: Competitive'}

    @pytest.mark.asyncio
    async def test_link_within_a_mode_is_per_game(self):
        state = insight_view.InsightState(1, 'link', x_mode='competitive', stat='kd')
        view, files, _ = await build(state)
        text = _texts(view)
        assert 'across 40 games' in text and 'each point is a game' in text
        assert 'Games with higher Competitive Headshot % tend to have higher Competitive K/D' in text

    @pytest.mark.asyncio
    async def test_link_needs_two_different_things(self):
        state = insight_view.InsightState(1, 'link', x_mode='competitive')
        view, files, _ = await build(state)
        assert files == [] and 'same stat in the same mode' in _texts(view)

    @pytest.mark.asyncio
    async def test_link_with_too_few_days_still_shows_the_points(self):
        rows = [r for r in recent_history() if r['match_id'] in ('c1', 't1', 'c3', 't3')]
        view, files, _ = await build(insight_view.InsightState(1, 'link'), rows)
        assert len(files) == 1
        assert 'Only 2 days' in _texts(view) and f'needs {insights.MIN_POINTS}' in _texts(view)

    @pytest.mark.asyncio
    async def test_warmup_card(self):
        view, files, _ = await build(insight_view.InsightState(1, 'warmup'))
        text = _texts(view)
        assert len(files) == 1
        assert '**Win rate**: 100% warm, 0% no warm-up (+100 pts)' in text
        assert 'within 2 hours before the game' in text
        modes = [o.value for o in _selects(view)['m'].options]
        assert 'deathmatch' not in modes and 'competitive' in modes

    @pytest.mark.asyncio
    async def test_warmup_without_practice(self):
        rows = [r for r in recent_history() if r['mode'] == 'competitive']
        view, files, _ = await build(insight_view.InsightState(1, 'warmup'), rows)
        assert files == [] and '0 after a warm-up and 40 with no recorded warm-up' in _texts(view)

    @pytest.mark.asyncio
    async def test_split_card(self):
        state = insight_view.InsightState(1, 'split', stat='win', dimension='agent')
        view, files, _ = await build(state)
        text = _texts(view)
        assert len(files) == 1 and 'Overall: **50%** across 40 games' in text
        assert 'Best: **' in text and 'Worst: **' in text
        assert set(_selects(view)) == {'v', 'm', 's', 'd'}

    @pytest.mark.asyncio
    async def test_split_by_session_explains_sessions(self):
        state = insight_view.InsightState(1, 'split', dimension='session')
        view, _, _ = await build(state)
        text = _texts(view)
        assert 'A gap of 3 hours or more between game starts starts a new session' in text
        assert 'Sessions count games in every mode' in text

    @pytest.mark.asyncio
    async def test_split_counts_only_measured_games_for_best_and_worst(self):
        rows = [row(map='Ascent', has_rich=1, kast_rounds=20, days_ago=1)]
        rows += [row(map='Ascent', days_ago=2 + i) for i in range(4)]
        rows += [row(map='Bind', has_rich=1, kast_rounds=10, days_ago=10 + i)
                 for i in range(5)]
        state = insight_view.InsightState(1, 'split', stat='kast', dimension='map')
        with freeze_time(NOW), patch('insight_view._timezone', return_value=UTC), \
                patch('insight_view.insight_chart.render_breakdown',
                      return_value=None) as render:
            view, _, _ = await build(state, rows)
        text = _texts(view)
        assert 'across 6 games with KAST' in text
        assert 'Best: **Ascent**' not in text
        assert 'KAST is best on Ascent' not in str(render.call_args)

    @pytest.mark.asyncio
    async def test_session_split_uses_history_before_the_range_and_all_modes(self):
        rows = [row('deathmatch', days_ago=14 + 30 / 1440, won=None, rounds=None,
                    match_id='prior'),
                row(days_ago=14 - 10 / 1440, match_id='edge')]
        state = insight_view.InsightState(1, 'split', range='14d', stat='kd',
                                          dimension='session')
        with freeze_time(NOW), patch('insight_view._timezone', return_value=UTC), \
                patch('insight_view.insight_chart.render_breakdown',
                      return_value=None) as render:
            await build(state, rows)
        groups = render.call_args.args[0]
        assert [(g.label, g.games) for g in groups] == [('2nd', 1)]

    @pytest.mark.asyncio
    async def test_levels_describe_a_middle_peak(self):
        rows = [row(head=20, body=80, won=0, days_ago=1 + i) for i in range(4)]
        rows += [row(head=30, body=70, won=1, days_ago=10 + i) for i in range(4)]
        rows += [row(head=40, body=60, won=0, days_ago=20 + i) for i in range(4)]
        with freeze_time(NOW), patch('insight_view._timezone', return_value=UTC), \
                patch('insight_view.insight_chart.render_levels',
                      return_value=None) as render:
            await build(insight_view.InsightState(1, 'levels', stat='hs'), rows)
        title = render.call_args.args[2]
        assert 'peaks in your middle' in title and 'barely' not in title

    @pytest.mark.asyncio
    async def test_a_middle_level_tied_with_the_top_is_not_a_peak(self):
        # Low wins 1 of 6; middle 4 of 7 (57%) sits a hair above high's 5 of 9 (56%).
        rows = [row(head=20, body=80, won=int(i < 1), days_ago=1 + i) for i in range(6)]
        rows += [row(head=30, body=70, won=int(i < 4), days_ago=10 + i) for i in range(7)]
        rows += [row(head=40, body=60, won=int(i < 5), days_ago=20 + i) for i in range(9)]
        with freeze_time(NOW), patch('insight_view._timezone', return_value=UTC), \
                patch('insight_view.insight_chart.render_levels',
                      return_value=None) as render:
            view, _, _ = await build(insight_view.InsightState(1, 'levels', stat='hs'), rows)
        assert render.call_args.args[2] == 'You win more often when your Headshot % is high'
        assert 'peaks' not in _texts(view) and '(39 pts)' in _texts(view)

    @pytest.mark.asyncio
    async def test_levels_with_tiny_groups_get_no_verdict_or_thirds(self):
        rows = [row(kills=0, won=0, days_ago=1)]
        rows += [row(kills=10, won=0, days_ago=2 + i) for i in range(9)]
        rows += [row(kills=20, won=1, days_ago=20 + i) for i in range(2)]
        with freeze_time(NOW), patch('insight_view._timezone', return_value=UTC), \
                patch('insight_view.insight_chart.render_levels',
                      return_value=None) as render:
            view, _, _ = await build(
                insight_view.InsightState(1, 'levels', stat='kills'), rows)
        text = _texts(view)
        title = render.call_args.args[2]
        assert 'Not enough games in every' in title
        assert 'You win more often' not in text and 'thirds' not in text
        assert 'Low 1 game' in text and 'Middle 9 games' in text \
            and 'High 2 games' in text

    @pytest.mark.asyncio
    async def test_factors_mixed_direction_gets_no_directional_title(self):
        rows = [row(won=1, head=8, body=12, days_ago=i) for i in range(1, 5)]
        rows.append(row(won=1, head=20, body=180, days_ago=5))
        rows += [row(won=0, head=25, body=75, days_ago=10 + i) for i in range(5)]
        with freeze_time(NOW), patch('insight_view._timezone', return_value=UTC), \
                patch('insight_view.insight_chart.render_factors',
                      return_value=None) as render:
            view, _, _ = await build(insight_view.InsightState(1), rows)
        text = _texts(view)
        title = render.call_args.args[1]
        assert 'mixed signal' in text
        assert 'separates your wins from your losses the most' not in title

    @pytest.mark.asyncio
    async def test_factors_complete_separation_is_named(self):
        rows = [row(won=1, kills=20, days_ago=i) for i in range(1, 6)]
        rows += [row(won=0, kills=10, days_ago=10 + i) for i in range(5)]
        with freeze_time(NOW), patch('insight_view._timezone', return_value=UTC), \
                patch('insight_view.insight_chart.render_factors',
                      return_value=None) as render:
            view, _, _ = await build(insight_view.InsightState(1), rows)
        assert 'complete separation' in _texts(view)
        assert 'completely' in render.call_args.args[1]

    @pytest.mark.asyncio
    async def test_split_with_no_games(self):
        state = insight_view.InsightState(1, 'split', mode='swiftplay')
        view, files, _ = await build(state)
        assert files == [] and 'No Swiftplay games with Headshot %' in _texts(view)

    @pytest.mark.asyncio
    @pytest.mark.parametrize('state,renderer,title', [
        (insight_view.InsightState(1), 'render_factors',
         'KDA separates your wins from your losses the most'),
        (insight_view.InsightState(1, 'levels', stat='kd'), 'render_levels',
         'You win more often when your K/D is high'),
        (insight_view.InsightState(1, 'link', x_mode='competitive', stat='kd'),
         'render_relationship',
         'When Competitive Headshot % is higher, Competitive K/D tends to be higher'),
        (insight_view.InsightState(1, 'warmup'), 'render_warmup',
         'Observed win rate: 100% after warm-up, 0% without'),
        (insight_view.InsightState(1, 'split', stat='win', dimension='agent'),
         'render_breakdown', 'Win rate is best as Omen, worst as Jett'),
    ])
    async def test_chart_title_states_the_finding(self, state, renderer, title):
        with patch(f'insight_view.insight_chart.{renderer}', return_value=None) as render:
            await build(state)
        args = render.call_args.args
        assert title in args
        subtitle = args[args.index(title) + 1]
        assert subtitle.startswith('Ming  ·  ') and '90 days' in subtitle

    @pytest.mark.asyncio
    async def test_levels_title_when_the_stat_makes_no_difference(self):
        rows = recent_history()
        for i, r in enumerate(r for r in rows if r['mode'] == 'competitive'):
            r['headshots'] = 5 + (i // 2) % 7       # unrelated to the alternating result
        with patch('insight_view.insight_chart.render_levels', return_value=None) as render:
            await build(insight_view.InsightState(1, 'levels'), rows)
        assert render.call_args.args[2] == 'Your win rate barely changes with your Headshot %'

    @pytest.mark.asyncio
    async def test_unanalysed_games_are_backfilled_and_mentioned(self):
        rows = recent_history()
        for r in rows[:6]:
            if r['mode'] == 'competitive':
                r['has_sides'] = 0
                r['analysis_version'] = 0
        pending_ids = {r['match_id'] for r in rows[:6] if r['mode'] == 'competitive'}
        view, _, client = await build(insight_view.InsightState(1), rows)
        (pending,) = client.schedule_rich_backfill.call_args.args
        assert {r['match_id'] for r in pending} == pending_ids
        assert f"{len(pending_ids)} of these games aren't analysed yet" in _texts(view)

    @pytest.mark.asyncio
    async def test_plain_stats_never_trigger_backfill(self):
        rows = recent_history()
        for r in rows:
            r['has_rich'] = r['has_sides'] = 0
            r['analysis_version'] = 0
        state = insight_view.InsightState(1, 'split', stat='kd')
        _, _, client = await build(state, rows)
        client.schedule_rich_backfill.assert_not_called()

    @pytest.mark.asyncio
    async def test_unlinked_player_keeps_controls(self):
        view, files, _ = await build(insight_view.InsightState(1), rows=[], accounts=[])
        assert files == [] and "hasn't linked a Riot account" in _texts(view)
        assert any(i.startswith('shooty:ins:u:') for i in _custom_ids(view))

    @pytest.mark.asyncio
    async def test_api_down_is_reported(self):
        view, files, _ = await build(insight_view.InsightState(1), sync_failed=True)
        assert len(files) == 1 and 'showing saved games' in _texts(view)

    @pytest.mark.asyncio
    async def test_chart_failure_degrades_to_text(self):
        with patch('insight_view.insight_chart.render_factors', side_effect=RuntimeError('x')), \
                patch('insight_view.log_error'):
            view, files, _ = await build(insight_view.InsightState(1))
        assert files == [] and 'in wins,' in _texts(view)

    @pytest.mark.asyncio
    async def test_active_range_is_highlighted_and_disabled(self):
        view, _, _ = await build(insight_view.InsightState(1, range='14d'))
        buttons = {b.item.label: b.item for b in view.walk_children()
                   if isinstance(b, insight_view.InsightButton)}
        assert buttons['2 weeks'].disabled
        assert buttons['2 weeks'].style == discord.ButtonStyle.primary
        assert not buttons['90 days'].disabled and not buttons['Refresh'].disabled


class TestControls:
    def interaction(self, values=None):
        interaction = MagicMock()
        interaction.data = {'values': values} if values is not None else {}
        return interaction

    @pytest.mark.asyncio
    @pytest.mark.parametrize('kind,value,field', [
        ('v', 'warmup', 'view'), ('m', 'unrated', 'mode'), ('s', 'kd', 'stat'),
        ('xm', 'deathmatch', 'x_mode'), ('xs', 'acs', 'x_stat'), ('d', 'weekday', 'dimension')])
    async def test_select_sets_its_field(self, kind, value, field):
        state = insight_view.InsightState(1, 'link')
        with patch('insight_view.apply_state', AsyncMock()) as apply:
            await insight_view.InsightSelect(state, kind).callback(self.interaction([value]))
        assert apply.call_args.args[1] == state._replace(**{field: value})

    @pytest.mark.asyncio
    async def test_switching_view_normalises_the_carried_state(self):
        state = insight_view.InsightState(1, 'split', stat='win', mode='deathmatch')
        with patch('insight_view.apply_state', AsyncMock()) as apply:
            await insight_view.InsightSelect(state, 'v').callback(self.interaction(['levels']))
        assert apply.call_args.args[1].stat == trends.DEFAULT_STAT
        with patch('insight_view.apply_state', AsyncMock()) as apply:
            await insight_view.InsightSelect(state, 'v').callback(self.interaction(['warmup']))
        assert apply.call_args.args[1].mode == 'competitive'

    @pytest.mark.asyncio
    @pytest.mark.parametrize('values', [['bogus'], [], None])
    async def test_select_ignores_values_it_does_not_offer(self, values):
        state = insight_view.InsightState(1, 'levels')
        with patch('insight_view.apply_state', AsyncMock()) as apply:
            await insight_view.InsightSelect(state, 's').callback(self.interaction(values))
        assert apply.call_args.args[1] == state

    @pytest.mark.asyncio
    async def test_player_select(self):
        state = insight_view.InsightState(1, 'warmup')
        with patch('insight_view.apply_state', AsyncMock()) as apply:
            await insight_view.InsightPlayerSelect(state).callback(self.interaction(['42']))
            await insight_view.InsightPlayerSelect(state).callback(self.interaction(['x']))
        assert [c.args[1].target_id for c in apply.call_args_list] == [42, 1]

    @pytest.mark.asyncio
    async def test_range_and_refresh_buttons(self):
        state = insight_view.InsightState(1)
        with patch('insight_view.apply_state', AsyncMock()) as apply:
            await insight_view.InsightButton(state, 'r', 'all').callback(self.interaction())
            await insight_view.InsightButton(state, 'f', 'now').callback(self.interaction())
        first, second = apply.call_args_list
        assert first.args[1].range == 'all' and first.kwargs == {'force_sync': False}
        assert second.args[1] == state and second.kwargs == {'force_sync': True}

    @pytest.mark.asyncio
    async def test_apply_state_builds_with_a_sync_and_edits_in_place(self):
        interaction = MagicMock()
        interaction.user.id = 1
        interaction.message.interaction_metadata.user.id = 1
        interaction.message.flags.ephemeral = False
        interaction.response.defer = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        state = insight_view.InsightState(1)
        with patch('insight_view.build_insight_message',
                   AsyncMock(return_value=('view', ['f']))) as build_message:
            await insight_view.apply_state(interaction, state, force_sync=True)
        build_message.assert_awaited_once_with(
            state, interaction.guild, interaction.client, sync=True, force_sync=True)
        interaction.edit_original_response.assert_awaited_once_with(view='view', attachments=['f'])
