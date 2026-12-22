"""Stack insights: together detection, maths, charts, the card and command."""

import os
from itertools import combinations
import re
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
import pytz

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

import trends
import stack_chart
import stack_insights
import stack_view
from database import DatabaseManager
from trend_view import PlayerData
from valorant_client import ValorantClient

NOW = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
UTC = pytz.UTC
PNG = b'\x89PNG'
NAMES = {1: 'Alice', 2: 'Bob', 3: 'Carol'}


def row(puuid='p1', match_id='m1', mode='competitive', days_ago=1.0, head=10,
        body=30, kills=15, deaths=10, score=4000, won=1, team='red',
        map_name='Ascent', rounds=20, **extra):
    base = {
        'match_id': match_id, 'puuid': puuid, 'mode': mode, 'map': map_name,
        'agent': 'Jett',
        'started_at': (NOW - timedelta(days=days_ago)).isoformat(),
        'kills': kills, 'deaths': deaths, 'assists': 5, 'score': score,
        'headshots': head, 'bodyshots': body, 'legshots': 0,
        'damage_made': 3000, 'damage_received': 2500,
        'rounds_played': rounds, 'won': won, 'team': team,
        'has_rich': 0, 'has_sides': 0,
    }
    base.update(extra)
    return base


def prepared(rows_by_member, range_key='all'):
    return {m: trends.filter_rows(rows, tuple(trends.MODES), range_key, NOW, UTC)
            for m, rows in rows_by_member.items()}


def data_of(rows_by_member):
    return stack_insights.build_stack_data(prepared(rows_by_member))


def stack_rows():
    """Three members: 20 trio games (Alice carries wins, Carol carries
    losses), 10 Alice+Bob duos that mostly win, and 8 solo games each."""
    rows = {1: [], 2: [], 3: []}
    for i in range(20):
        won = i % 2
        days_ago = 70 - i * 3
        map_name = 'Ascent' if won else 'Bind'
        rows[1].append(row('p1', f't{i}', days_ago=days_ago, won=won,
                           map_name=map_name,
                           head=14 + i % 3 if won else 6 + i % 3,
                           score=(5600 if won else 2800) + i % 4 * 100))
        rows[2].append(row('p2', f't{i}', days_ago=days_ago, won=won,
                           map_name=map_name, score=4000 + (i // 2) % 5 * 120))
        rows[3].append(row('p3', f't{i}', days_ago=days_ago, won=won,
                           map_name=map_name,
                           score=(3600 if won else 4400) + i % 7 * 150))
    for i in range(10):
        won = 0 if i in (3, 7) else 1
        days_ago = 65 - i * 6
        rows[1].append(row('p1', f'd{i}', days_ago=days_ago, won=won,
                           map_name='Split', head=12 + i % 3,
                           score=(5400 if won else 3000) + i % 3 * 100))
        rows[2].append(row('p2', f'd{i}', days_ago=days_ago, won=won,
                           map_name='Split', score=4000 + (i // 2) % 5 * 120))
    for member, solo_head in ((1, 5), (2, 10), (3, 12)):
        for i in range(8):
            rows[member].append(row(f'p{member}', f's{member}-{i}',
                                    days_ago=60 - i * 7 + member, won=i % 2,
                                    map_name='Haven', head=solo_head))
    return rows


def recent(rows_by_member):
    """stack_rows(), shifted so it ends today (the card uses the real clock)."""
    shift = datetime.now(timezone.utc) - NOW
    shifted = {}
    for member, rows in rows_by_member.items():
        copied = [dict(r) for r in rows]
        for r in copied:
            r['started_at'] = (datetime.fromisoformat(r['started_at']) + shift).isoformat()
        shifted[member] = copied
    return shifted


@pytest.fixture
def client():
    with patch('valorant_client.HENRIK_API_KEY', ''):
        return ValorantClient()


@pytest.fixture
def temp_db():
    with tempfile.TemporaryDirectory() as tmpdir:
        yield DatabaseManager(db_path=os.path.join(tmpdir, 'test.db'))


# ---------------------------------------------------------------------------
# Same-team detection
# ---------------------------------------------------------------------------

class TestSameTeam:
    def test_team_column_decides(self):
        assert stack_insights.same_team(row(team='red', won=1), row(team='red', won=0))
        assert not stack_insights.same_team(row(team='red'), row(team='blue'))
        assert stack_insights.same_team(row(team='Red'), row(team='RED'))

    def test_won_fallback_without_teams(self):
        assert stack_insights.same_team(row(team=None, won=1), row(team=None, won=1))
        assert not stack_insights.same_team(row(team=None, won=1), row(team=None, won=0))

    def test_one_sided_team_falls_back_to_the_result(self):
        assert stack_insights.same_team(row(team='red', won=0), row(team=None, won=0))
        assert not stack_insights.same_team(row(team='red', won=0), row(team=None, won=1))

    def test_undecidable_rows_are_not_together(self):
        assert not stack_insights.same_team(row(team=None, won=None),
                                            row(team=None, won=None))
        assert not stack_insights.same_team(row(team='red', won=None),
                                            row(team=None, won=None))

    def test_deathmatch_is_never_together(self):
        a = row(mode='deathmatch', team='red', won=1)
        b = row(mode='deathmatch', team='red', won=1)
        assert not stack_insights.same_team(a, b)


class TestCollectStackGames:
    def test_a_stack_game_is_counted_once(self):
        data = data_of(stack_rows())
        trio = [g for g in data.games if len(g.member_ids) == 3]
        duo = [g for g in data.games if len(g.member_ids) == 2]
        assert len(trio) == 20 and len(duo) == 10
        assert {g.member_ids for g in duo} == {(1, 2)}
        assert trio[0].won == 0 and trio[0].map == 'Bind'
        assert [g.dt for g in data.games] == sorted(g.dt for g in data.games)

    def test_opponents_are_not_a_stack_game(self):
        rows = {1: [row('p1', 'm1', team='red', won=1)],
                2: [row('p2', 'm1', team='blue', won=0)],
                3: [row('p3', 'm1', team='red', won=1)]}
        data = data_of(rows)
        assert len(data.games) == 1 and data.games[0].member_ids == (1, 3)

    def test_two_pairs_in_one_match_form_two_games(self):
        rows = {1: [row('p1', 'm1', team='red', won=1)],
                2: [row('p2', 'm1', team='red', won=1)],
                3: [row('p3', 'm1', team='blue', won=0)],
                4: [row('p4', 'm1', team='blue', won=0)]}
        data = data_of(rows)
        assert sorted(g.member_ids for g in data.games) == [(1, 2), (3, 4)]
        assert {g.won for g in data.games} == {0, 1}

    def test_multi_account_member_counts_once(self):
        # Member 1 was in the match on both accounts; member 2 queued with them.
        rows = {1: [row('p1', 'm1', team='red'), row('p1-alt', 'm1', team='red')],
                2: [row('p2', 'm1', team='red')]}
        data = data_of(rows)
        assert len(data.games) == 1 and data.games[0].member_ids == (1, 2)
        assert data.games[0].rows[1]['puuid'] == 'p1'

    def test_teammate_on_an_alt_account_still_counts(self):
        rows = {1: [row('p1-alt', 'm1', team='blue', won=0)],
                2: [row('p2', 'm1', team='blue', won=0)]}
        data = data_of(rows)
        assert len(data.games) == 1 and data.games[0].won == 0

    def test_old_rows_match_on_the_result(self):
        rows = {1: [row('p1', 'm1', team=None, won=1), row('p1', 'm2', team=None, won=1)],
                2: [row('p2', 'm1', team=None, won=1), row('p2', 'm2', team=None, won=0)]}
        data = data_of(rows)
        assert [g.match_id for g in data.games] == ['m1']

    def test_unknown_team_row_cannot_merge_known_opponents(self):
        # A legacy row with no team and a loss matches both known teams on
        # the result, so it must join neither instead of merging them.
        rows = {1: [row('p1', 'm1', team='red', won=0)],
                2: [row('p2', 'm1', team=None, won=0)],
                3: [row('p3', 'm1', team='blue', won=0)]}
        assert data_of(rows).games == []

    def test_unknown_team_row_joins_the_one_compatible_team(self):
        rows = {1: [row('p1', 'm1', team='red', won=1)],
                2: [row('p2', 'm1', team=None, won=1)],
                3: [row('p3', 'm1', team='blue', won=0)]}
        data = data_of(rows)
        assert len(data.games) == 1 and data.games[0].member_ids == (1, 2)

    def test_one_riot_account_linked_to_two_members_is_not_a_stack(self):
        rows = {1: [row('same', 'm1', team='red', won=1)],
                2: [row('same', 'm1', team='red', won=1)],
                3: [row('p3', 'm1', team='red', won=1)]}
        data = data_of(rows)
        assert data.games == []
        assert data.overlaps == (('same', (1, 2)),)
        assert data.rows_by_member[1] == [] and data.rows_by_member[2] == []
        assert len(data.rows_by_member[3]) == 1

    def test_shared_deathmatch_and_undecided_rows_make_no_game(self):
        rows = {1: [row('p1', 'dm', mode='deathmatch', team='red', won=None, rounds=None),
                    row('p1', 'm1', team=None, won=None)],
                2: [row('p2', 'dm', mode='deathmatch', team='red', won=None, rounds=None),
                    row('p2', 'm1', team=None, won=None)]}
        assert data_of(rows).games == []


# ---------------------------------------------------------------------------
# View maths
# ---------------------------------------------------------------------------

class TestWinRateBySize:
    def test_sizes_in_order_with_pooled_solo(self):
        groups = stack_insights.win_rate_by_size(data_of(stack_rows()), 'competitive')
        assert [(g.label, g.games, g.wins) for g in groups] == [
            ('Solo', 24, 12), ('Duo', 10, 8), ('Trio', 20, 10)]
        assert groups[1].win_rate == pytest.approx(80)

    def test_sizes_the_stack_cannot_reach_are_left_out(self):
        rows = {1: [row('p1', 'm1')], 2: [row('p2', 'm1')]}
        groups = stack_insights.win_rate_by_size(data_of(rows), 'competitive')
        assert [g.label for g in groups] == ['Duo']

    def test_other_modes_and_undecided_games_do_not_count(self):
        rows = {1: [row('p1', 'u1', mode='unrated'), row('p1', 'c1', won=None)],
                2: [row('p2', 'u1', mode='unrated'), row('p2', 'c1', won=None)]}
        data = data_of(rows)
        assert stack_insights.win_rate_by_size(data, 'competitive') == []
        assert [(g.label, g.games) for g in
                stack_insights.win_rate_by_size(data, 'unrated')] == [('Duo', 1)]


class TestPairSynergy:
    def test_pairs_ranked_against_the_stack_baseline(self):
        pairs = stack_insights.pair_synergy(data_of(stack_rows()), 'competitive')
        assert [(p.a, p.b) for p in pairs] == [(1, 2), (1, 3), (2, 3)]
        top = pairs[0]
        assert (top.games, top.wins) == (30, 18)
        assert top.win_rate == pytest.approx(60)
        # The baseline pools every pair's games: 38 wins in 70 pair-games.
        assert all(p.baseline == pytest.approx(38 / 70 * 100) for p in pairs)
        assert top.delta == pytest.approx(60 - 38 / 70 * 100)
        assert pairs[1].delta == pytest.approx(50 - 38 / 70 * 100)

    def test_baseline_does_not_credit_a_pair_for_a_third_member(self):
        # Carol wins every game she is in, which are all trios. Against
        # their own (solo-heavy) win rates Alice + Bob would look strong;
        # against the average pair they are the weak link.
        rows = {1: [], 2: [], 3: []}
        for i in range(10):
            for m in (1, 2, 3):
                rows[m].append(row(f'p{m}', f'w{i}', won=1))
        for i in range(10):
            for m in (1, 2):
                rows[m].append(row(f'p{m}', f'l{i}', won=0))
            for m in (1, 2):
                rows[m].append(row(f'p{m}', f's{m}{i}', won=0))
        by_pair = {(p.a, p.b): p for p in
                   stack_insights.pair_synergy(data_of(rows), 'competitive')}
        # 30 wins in 40 pair-games: 75% average pair.
        assert by_pair[(1, 2)].win_rate == pytest.approx(50)
        assert by_pair[(1, 2)].delta == pytest.approx(-25)
        assert by_pair[(1, 3)].delta == pytest.approx(25)

    def test_big_stacks_winning_more_does_not_lift_every_pair(self):
        # 5-stacks win 60%, duos 40%: every pair plays both. With a per-game
        # baseline every pair would sit above it; pooled, they all match it.
        rows = {m: [] for m in range(1, 6)}
        for i in range(10):
            for m in range(1, 6):
                rows[m].append(row(f'p{m}', f'f{i}', won=1 if i < 6 else 0))
        for a, b in combinations(range(1, 6), 2):
            for i in range(10):
                for m in (a, b):
                    rows[m].append(row(f'p{m}', f'd{a}{b}{i}', won=1 if i < 4 else 0))
        pairs = stack_insights.pair_synergy(data_of(rows), 'competitive')
        assert all(p.delta == pytest.approx(0) for p in pairs)

    def test_pair_without_games_or_an_own_rate(self):
        rows = {1: [row('p1', 'm1')], 2: [row('p2', 'm1')], 3: [row('p3', 'x1', won=None)]}
        pairs = stack_insights.pair_synergy(data_of(rows), 'competitive')
        by_pair = {(p.a, p.b): p for p in pairs}
        assert by_pair[(1, 2)].games == 1
        assert by_pair[(1, 3)].games == 0 and by_pair[(1, 3)].win_rate is None
        assert by_pair[(1, 3)].delta is None
        assert pairs[-1].games == 0


class TestCompareWithWithout:
    def test_pooled_with_and_without(self):
        compares = {c.member_id: c for c in stack_insights.compare_with_without(
            data_of(stack_rows()), 'competitive', 'hs')}
        alice = compares[1]
        assert (alice.with_games, alice.without_games) == (30, 8)
        assert alice.without_stack == pytest.approx(5 / 35 * 100)
        assert alice.with_stack > alice.without_stack and alice.delta > 0
        assert compares[2].delta == pytest.approx(0)
        assert compares[3].delta < 0

    def test_member_with_no_games_on_one_side(self):
        rows = {1: [row('p1', 'm1')], 2: [row('p2', 'm1'), row('p2', 's1', days_ago=2)]}
        compares = {c.member_id: c for c in stack_insights.compare_with_without(
            data_of(rows), 'competitive', 'hs')}
        assert compares[1].without_stack is None and compares[1].delta is None
        assert compares[1].with_stack == pytest.approx(25)
        assert compares[2].delta == pytest.approx(0)


    def test_games_count_only_measured_games(self):
        rows = {1: [], 2: []}
        for i in range(5):
            rows[1].append(row('p1', f't{i}', days_ago=10 - i,
                               **({'has_rich': 1, 'kast_rounds': 20} if i == 0 else {})))
            rows[2].append(row('p2', f't{i}', days_ago=10 - i))
            rows[1].append(row('p1', f's{i}', days_ago=20 - i,
                               **({'has_rich': 1, 'kast_rounds': 5} if i == 0 else {})))
        compares = {c.member_id: c for c in stack_insights.compare_with_without(
            data_of(rows), 'competitive', 'kast')}
        alice = compares[1]
        assert (alice.with_games, alice.without_games) == (1, 1)
        assert (alice.with_stack, alice.without_stack) == (100, 25)


class TestMemberImpact:
    def test_perfect_separation_is_explicit(self):
        import math
        rows = {1: [], 2: []}
        for i in range(10):
            won = 1 if i < 5 else 0
            rows[1].append(row('p1', f'm{i}', days_ago=i + 1, won=won,
                               score=6000 if won else 2000))
            rows[2].append(row('p2', f'm{i}', days_ago=i + 1, won=won, score=4000))
        impacts = stack_insights.member_impact(data_of(rows), 'competitive', 'acs')
        assert [i.member_id for i in impacts] == [1]
        assert impacts[0].separated and math.isinf(impacts[0].effect)
    def test_ranked_by_the_standardised_gap(self):
        impacts = stack_insights.member_impact(data_of(stack_rows()), 'competitive', 'acs')
        assert [i.member_id for i in impacts] == [1, 3, 2]
        alice, carol, bob = impacts
        assert alice.effect > 0.8 and alice.in_wins > alice.in_losses
        assert (alice.wins, alice.losses) == (18, 12)
        assert carol.effect < -0.8 and carol.gap < 0
        assert abs(bob.effect) < 0.2

    def test_needs_enough_stack_wins_and_losses_per_member(self):
        rows = {1: [], 2: []}
        for i in range(9):  # 5 wins but only 4 losses
            won = 1 if i < 5 else 0
            for member in (1, 2):
                rows[member].append(row(f'p{member}', f'm{i}', days_ago=i + 1, won=won,
                                        score=4000 + i * 37))
        assert stack_insights.member_impact(data_of(rows), 'competitive', 'acs') == []

    def test_solo_results_do_not_count(self):
        rows = stack_rows()
        for i in range(10):  # Bob pops off alone; his stack form must not move
            rows[2].append(row('p2', f'pop{i}', days_ago=2 + i, won=1, score=9000))
        impacts = {i.member_id: i for i in stack_insights.member_impact(
            data_of(rows), 'competitive', 'acs')}
        assert abs(impacts[2].effect) < 0.2


class TestMapsAndTrends:
    def test_stack_win_rate_by_map_best_first(self):
        groups = stack_insights.stack_win_rate_by_map(data_of(stack_rows()), 'competitive')
        assert [(g.label, g.value, g.games) for g in groups] == [
            ('Ascent', 100, 10), ('Split', 80, 10), ('Bind', 0, 10)]

    def test_weekly_points_are_pooled_from_counts(self):
        rows = {1: [row('p1', 'w1a', days_ago=13, head=1, body=1),
                    row('p1', 'w1b', days_ago=12, head=0, body=98),
                    row('p1', 'w2', days_ago=5, head=10, body=10),
                    row('p1', 'solo', days_ago=5, head=99, body=1)],
                2: [row('p2', 'w1a', days_ago=13), row('p2', 'w1b', days_ago=12),
                    row('p2', 'w2', days_ago=5)]}
        member_trends = {t.member_id: t for t in stack_insights.member_trends(
            data_of(rows), 'competitive', 'hs')}
        alice = member_trends[1]
        assert alice.games == 3  # the solo game is not a stack game
        assert [p[1] for p in alice.points] == pytest.approx([1 / 100 * 100, 50])
        assert [p[2] for p in alice.points] == [2, 1]

    def test_member_without_stack_games_is_left_out(self):
        rows = {1: [row('p1', 'm1')], 2: [row('p2', 'm1')], 3: [row('p3', 's1')]}
        assert [t.member_id for t in stack_insights.member_trends(
            data_of(rows), 'competitive', 'hs')] == [1, 2]


# ---------------------------------------------------------------------------
# Team column: parsing, storage and the migration
# ---------------------------------------------------------------------------

class TestTeamColumn:
    def test_stored_entry_team_is_lowercased(self, client):
        from tests.unit.test_trends import stored_entry
        assert client.light_row_from_stored_entry(stored_entry('m', team='Red'))[1]['team'] == 'red'
        assert client.light_row_from_stored_entry(stored_entry('m', team='Blue'))[1]['team'] == 'blue'
        entry = stored_entry('m')
        del entry['stats']['team']
        assert client.light_row_from_stored_entry(entry)[1]['team'] is None

    def test_full_match_team_is_lowercased(self, client):
        from tests.unit.test_henrik_efficiency import build_full_match
        assert client.light_row_from_match(build_full_match(), 'player-1')['team'] == 'red'
        assert client.light_row_from_match(build_full_match(), 'enemy-1')['team'] == 'blue'
        match = build_full_match()
        match['players']['all_players'][0]['team'] = match['players']['all_players'][0]['puuid']
        assert client.light_row_from_match(match, 'player-1')['team'] is None

    def test_team_round_trips_through_trend_rows(self, temp_db):
        light = row('p1', 'm1', team='blue')
        light['started_at'] = '2026-01-01T00:00:00+00:00'
        temp_db.store_player_match_light_bulk([('p1', 'm1', light)])
        old = dict(light, team=None, started_at='2026-01-02T00:00:00+00:00')
        temp_db.store_player_match_light_bulk([('p1', 'm0', old)])
        by_match = {r['match_id']: r for r in temp_db.get_trend_rows(['p1'])}
        assert by_match['m1']['team'] == 'blue' and by_match['m0']['team'] is None

    def test_existing_database_gains_the_column(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, 'old.db')
            conn = sqlite3.connect(path)
            conn.execute("""
                CREATE TABLE player_match_light (
                    puuid TEXT NOT NULL, match_id TEXT NOT NULL, mode TEXT NOT NULL,
                    map TEXT, agent TEXT, started_at TEXT NOT NULL,
                    kills INTEGER DEFAULT 0, deaths INTEGER DEFAULT 0,
                    assists INTEGER DEFAULT 0, score INTEGER DEFAULT 0,
                    headshots INTEGER DEFAULT 0, bodyshots INTEGER DEFAULT 0,
                    legshots INTEGER DEFAULT 0, damage_made INTEGER DEFAULT 0,
                    damage_received INTEGER DEFAULT 0, rounds_played INTEGER,
                    won INTEGER, stored_at TEXT NOT NULL,
                    PRIMARY KEY (puuid, match_id))""")
            conn.execute("INSERT INTO player_match_light (puuid, match_id, mode, "
                         "started_at, stored_at) VALUES ('p1', 'm0', 'competitive', "
                         "'2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')")
            conn.commit()
            conn.close()

            db = DatabaseManager(db_path=path)
            rows = db.get_trend_rows(['p1'])
            assert rows[0]['team'] is None  # the old row survives, undecided
            light = row('p1', 'm1', team='red')
            light['started_at'] = '2026-01-02T00:00:00+00:00'
            db.store_player_match_light_bulk([('p1', 'm1', light)])
            assert db.get_trend_rows(['p1'])[1]['team'] == 'red'


class TestStackIdTable:
    def test_same_members_same_id_any_order(self, temp_db):
        first = temp_db.get_or_create_stack_id([3, 1, 2])
        assert temp_db.get_or_create_stack_id([1, 2, 3]) == first
        assert temp_db.get_stack_members(first) == [1, 2, 3]

    def test_different_stacks_get_different_ids(self, temp_db):
        assert (temp_db.get_or_create_stack_id([1, 2])
                != temp_db.get_or_create_stack_id([1, 2, 3]))

    def test_unknown_stack_has_no_members(self, temp_db):
        assert temp_db.get_stack_members(999) == []


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

class TestCharts:
    def data(self):
        return data_of(stack_rows())

    def test_sizes_and_maps(self):
        import insights
        data = self.data()
        sizes = [insights.Group(g.label, g.win_rate, g.games)
                 for g in stack_insights.win_rate_by_size(data, 'competitive')]
        assert stack_chart.render_sizes(sizes, 55.0, 'T', 'S', min_games=5) \
            .getvalue().startswith(PNG)
        maps = stack_insights.stack_win_rate_by_map(data, 'competitive')
        assert stack_chart.render_maps(maps, 60.0, 'T', 'S', min_games=3) \
            .getvalue().startswith(PNG)
        assert stack_chart.render_sizes([], None, 'T') is None
        assert stack_chart.render_maps([], None, 'T') is None

    def test_sizes_with_one_gray_group(self):
        import insights
        groups = [insights.Group('Duo', 100.0, 1)]
        chart = stack_chart.render_sizes(groups, 100.0, 'T', 'S', min_games=5)
        assert chart.getvalue().startswith(PNG)

    def test_duos(self):
        pairs = stack_insights.pair_synergy(self.data(), 'competitive')
        chart = stack_chart.render_duos(pairs, NAMES, 'T', 'S', min_games=5)
        assert chart.getvalue().startswith(PNG)
        assert stack_chart.render_duos([], NAMES, 'T') is None
        unplayed = [stack_insights.PairResult(1, 2, 0, 0, None)]
        assert stack_chart.render_duos(unplayed, NAMES, 'T') is None

    def test_duos_all_gray_and_missing_baseline(self):
        pairs = [stack_insights.PairResult(1, 2, 2, 1, None),
                 stack_insights.PairResult(1, 3, 1, 0, 50.0),
                 stack_insights.PairResult(2, 3, 2, 2, 50.0)]
        chart = stack_chart.render_duos(pairs, NAMES, 'T', 'S', min_games=5)
        assert chart.getvalue().startswith(PNG)

    def test_compare(self):
        compares = stack_insights.compare_with_without(self.data(), 'competitive', 'hs')
        chart = stack_chart.render_compare(compares, NAMES, 'hs', 'T', 'S')
        assert chart.getvalue().startswith(PNG)
        one_side = [stack_insights.MemberCompare(1, 25.0, None, 4, 0)]
        assert stack_chart.render_compare(one_side, NAMES, 'hs', 'T') is None
        assert stack_chart.render_compare([], NAMES, 'hs', 'T') is None

    def test_compare_with_negative_values(self):
        compares = [stack_insights.MemberCompare(1, -12.0, 8.0, 9, 9),
                    stack_insights.MemberCompare(2, 4.0, -20.0, 9, 9)]
        chart = stack_chart.render_compare(compares, NAMES, 'dd', 'T', 'S')
        assert chart.getvalue().startswith(PNG)

    def test_impact_in_both_directions(self):
        impacts = stack_insights.member_impact(self.data(), 'competitive', 'acs')
        chart = stack_chart.render_impact(impacts, NAMES, 'acs', 'T', 'S')
        assert chart.getvalue().startswith(PNG)
        assert stack_chart.render_impact([], NAMES, 'acs', 'T') is None

    def test_impact_all_flat_is_all_gray(self):
        impacts = [stack_insights.MemberImpact(1, 201.0, 200.0, 9, 9, 0.05),
                   stack_insights.MemberImpact(2, 198.0, 200.0, 9, 9, -0.1)]
        chart = stack_chart.render_impact(impacts, NAMES, 'acs', 'T', 'S')
        assert chart.getvalue().startswith(PNG)

    def test_trend(self):
        member_trends = stack_insights.member_trends(self.data(), 'competitive', 'hs')
        chart = stack_chart.render_trend(member_trends, NAMES, 'hs', 'T', 'S')
        assert chart.getvalue().startswith(PNG)
        assert stack_chart.render_trend([], NAMES, 'hs', 'T') is None

    def test_trend_with_a_single_point_and_a_signed_stat(self):
        member_trends = stack_insights.member_trends(self.data(), 'competitive', 'dd')
        single = [t._replace(points=t.points[:1]) for t in member_trends[:1]]
        assert stack_chart.render_trend(single, NAMES, 'dd', 'T', 'S') \
            .getvalue().startswith(PNG)
        assert stack_chart.render_trend(member_trends, NAMES, 'dd', 'T', 'S') \
            .getvalue().startswith(PNG)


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
            if isinstance(c, stack_view.StackSelect)}


def make_datas(member_ids=(1, 2, 3), rows_by_member=None, accounts=None,
               sync_failed_ids=()):
    rows_by_member = recent(stack_rows()) if rows_by_member is None else rows_by_member
    datas = {}
    for member_id in member_ids:
        member_accounts = [{'puuid': f'p{member_id}'}] if accounts is None else accounts
        datas[member_id] = PlayerData(
            NAMES.get(member_id, f'Player {member_id}'), member_accounts,
            [a['puuid'] for a in member_accounts],
            rows_by_member.get(member_id, []), member_id in sync_failed_ids)
    return datas


async def build(state, member_ids=(1, 2, 3), datas=None):
    datas = make_datas(member_ids) if datas is None else datas

    async def load(target_id, guild, client, sync=True, force_sync=False):
        return datas[target_id]

    fake_client = MagicMock()
    fake_db = MagicMock()
    fake_db.get_stack_members.return_value = list(member_ids)
    with patch('stack_view.load_player_data', AsyncMock(side_effect=load)), \
            patch('stack_view.database_manager', fake_db), \
            patch('stack_view.valorant_client', fake_client):
        view, files = await stack_view.build_stack_message(
            state, MagicMock(), MagicMock())
    return view, files, fake_client


class TestStackState:
    STATE = stack_view.StackState(42, 'compare', '30d', 'unrated', 'kd')

    def test_round_trip_through_every_control(self):
        items = [stack_view.StackSelect(self.STATE, kind) for kind in stack_view._SELECTS]
        items += [stack_view.StackMemberSelect(self.STATE, [1, 2, 3]),
                  stack_view.StackButton(self.STATE, 'r', '14d'),
                  stack_view.StackButton(self.STATE, 'f', 'now')]
        for item in items:
            pattern = type(item).__discord_ui_compiled_template__
            match = pattern.fullmatch(item.custom_id)
            assert match, item.custom_id
            assert stack_view.StackState.decode(match) == self.STATE

    def test_unknown_fields_fall_back_to_defaults(self):
        match = re.fullmatch(stack_view._STATE_RE, '5:gone:1y:9:nope')
        assert stack_view.StackState.decode(match) == stack_view.StackState(5)

    def test_longest_custom_id_fits_discord_limit(self):
        state = stack_view.StackState(999999999, 'together', 'all', 'spikerush',
                                      max(trends.STATS, key=len))
        ids = [stack_view.StackSelect(state, kind).custom_id
               for kind in stack_view._SELECTS]
        ids += [stack_view.StackMemberSelect(state, [1, 2]).custom_id]
        ids += [stack_view.StackButton(state, 'r', key).custom_id for key in trends.RANGES]
        assert max(map(len, ids)) <= 100

    def test_views_swap_choices_they_cannot_use(self):
        state = stack_view.StackState(1, 'impact', stat='win').normalized()
        assert state.stat == 'acs'
        state = stack_view.StackState(1, mode='deathmatch').normalized()
        assert state.mode == 'competitive'
        untouched = stack_view.StackState(1, 'trend', stat='win', mode='unrated')
        assert untouched.normalized() == untouched

    def test_every_select_stays_within_discord_limits(self):
        for view in stack_view.VIEWS:
            state = stack_view.StackState(1, view)
            for kind in stack_view._SELECTS:
                options = stack_view._select_options(state, kind)
                assert 1 <= len(options) <= 25
                assert sum(o.default for o in options) == 1
                assert all(len(o.label) <= 100 and len(o.description or '') <= 100
                           for o in options)
        impact_stats = stack_view._select_options(stack_view.StackState(1, 'impact'), 's')
        assert 'win' not in [o.value for o in impact_stats]
        modes = stack_view._select_options(stack_view.StackState(1), 'm')
        assert 'deathmatch' not in [o.value for o in modes]


class TestBuildStackMessage:
    @pytest.mark.asyncio
    async def test_together_card(self):
        view, files, client = await build(stack_view.StackState(1))
        assert [f.filename for f in files] == ['stack.png']
        text = _texts(view)
        assert '## 👥 Win rate by stack size - Alice, Bob, Carol' in text
        assert '**Duo**: 80% over 10 games' in text
        assert 'not proof of cause' in text
        assert set(_selects(view)) == {'v', 'm'}
        ids = _custom_ids(view)
        assert len(ids) == len(set(ids)) == 2 + len(trends.RANGES) + 1 + 1
        assert all(i.startswith('shooty:stk:') for i in ids)
        client.schedule_rich_backfill.assert_not_called()

    @pytest.mark.asyncio
    async def test_duos_card(self):
        view, files, _ = await build(stack_view.StackState(1, 'duos'))
        text = _texts(view)
        assert len(files) == 1
        assert '**Alice + Bob**: 60% together (▲ +6 pts vs the average pair) over 30 games' \
            in text
        assert '**Alice + Carol**: 50% together (▼ -4 pts vs the average pair) over 20 games' \
            in text
        assert 'The average pair wins 54% of its Competitive games together' in text

    @pytest.mark.asyncio
    async def test_compare_card(self):
        state = stack_view.StackState(1, 'compare', stat='hs')
        view, files, _ = await build(state)
        text = _texts(view)
        assert len(files) == 1 and set(_selects(view)) == {'v', 'm', 's'}
        assert '**Alice**: ' in text and 'with the stack' in text and '▲' in text
        assert '**Bob**: ' in text and '(same)' in text

    @pytest.mark.asyncio
    async def test_impact_card_defaults_to_acs(self):
        view, files, _ = await build(stack_view.StackState(1, 'impact'))
        text = _texts(view)
        assert len(files) == 1
        assert '**Alice**: ' in text and 'in stack wins' in text
        assert 'big difference' in text

    @pytest.mark.asyncio
    async def test_maps_card(self):
        view, files, _ = await build(stack_view.StackState(1, 'maps'))
        text = _texts(view)
        assert len(files) == 1
        assert 'Overall: **60%** across 30 stack games' in text
        assert 'Best: **Ascent** 100%' in text and 'Worst: **Bind** 0%' in text
        assert set(_selects(view)) == {'v', 'm'}

    @pytest.mark.asyncio
    async def test_trend_card(self):
        state = stack_view.StackState(1, 'trend', stat='hs')
        view, files, _ = await build(state)
        text = _texts(view)
        assert len(files) == 1 and set(_selects(view)) == {'v', 'm', 's'}
        assert '**Alice** - **' in text and 'stack games' in text

    @pytest.mark.asyncio
    async def test_no_games_together_explains_itself(self):
        solo = {m: [row(f'p{m}', f's{m}', days_ago=1)] for m in (1, 2, 3)}
        view, files, _ = await build(stack_view.StackState(1, 'maps'),
                                     datas=make_datas(rows_by_member=recent(solo)))
        assert files == [] and 'No decided Competitive stack games' in _texts(view)
        assert 'not proof of cause' not in _texts(view)

    @pytest.mark.asyncio
    async def test_fewer_than_two_usable_members_keeps_the_picker(self):
        datas = make_datas()
        datas[2] = PlayerData('Bob', [], [], [], False)
        datas[3] = PlayerData('Carol', [{'puuid': 'p3'}], ['p3'], [], False)
        view, files, _ = await build(stack_view.StackState(1), datas=datas)
        text = _texts(view)
        assert files == []
        assert 'at least 2 members with saved match history' in text
        assert 'Bob has no linked account' in text
        assert 'Carol has no saved games yet' in text
        assert any(i.startswith('shooty:stk:u:') for i in _custom_ids(view))

    @pytest.mark.asyncio
    async def test_excluded_member_is_named_in_the_footer(self):
        datas = make_datas(member_ids=(1, 2, 3, 4))
        datas[4] = PlayerData('Dave', [], [], [], False)
        view, files, _ = await build(stack_view.StackState(1), member_ids=(1, 2, 3, 4),
                                     datas=datas)
        assert len(files) == 1
        assert 'Dave has no linked account' in _texts(view)

    @pytest.mark.asyncio
    async def test_unknown_stack_keeps_controls(self):
        view, files, _ = await build(stack_view.StackState(9), member_ids=(),
                                     datas={})
        assert files == [] and 'could not be found' in _texts(view)
        assert any(i.startswith('shooty:stk:u:') for i in _custom_ids(view))

    @pytest.mark.asyncio
    async def test_api_down_is_reported(self):
        view, files, _ = await build(stack_view.StackState(1),
                                     datas=make_datas(sync_failed_ids=(2,)))
        assert len(files) == 1 and 'showing saved games' in _texts(view)

    @pytest.mark.asyncio
    @pytest.mark.parametrize('state,renderer,title', [
        (stack_view.StackState(1), 'render_sizes',
         'You win most often as a duo'),
        (stack_view.StackState(1, 'duos'), 'render_duos',
         'Alice + Bob win the most together'),
        (stack_view.StackState(1, 'compare', stat='hs'), 'render_compare',
         "Alice's Headshot % rises most with the stack"),
        (stack_view.StackState(1, 'impact'), 'render_impact',
         "The stack wins most when Alice's ACS is high"),
        (stack_view.StackState(1, 'maps'), 'render_maps',
         "Your stack's best map is Ascent, worst Bind"),
    ])
    async def test_chart_title_states_the_finding(self, state, renderer, title):
        with patch(f'stack_view.stack_chart.{renderer}', return_value=None) as render:
            await build(state)
        args = render.call_args.args
        assert title in args
        subtitle = args[args.index(title) + 1]
        assert subtitle.startswith('Alice, Bob, Carol  ·  Competitive  ·  90 days')
        assert subtitle.endswith('30 games together')

    @pytest.mark.asyncio
    async def test_unanalysed_games_are_backfilled_and_mentioned(self):
        datas = make_datas()
        datas[1].rows[0]['has_sides'] = 0
        datas[1].rows[0]['rounds_played'] = 20
        state = stack_view.StackState(1, 'compare', stat='kast')
        view, _, client = await build(state, datas=datas)
        client.schedule_rich_backfill.assert_called_once()
        assert "aren't analysed yet" in _texts(view)

    @pytest.mark.asyncio
    async def test_maps_tied_at_the_top_are_called_tied(self):
        rows = {1: [], 2: []}
        for i in range(6):
            for m in (1, 2):
                rows[m].append(row(f'p{m}', f'a{i}', days_ago=30 - i, won=1,
                                   map_name='Ascent'))
                rows[m].append(row(f'p{m}', f'b{i}', days_ago=20 - i, won=1,
                                   map_name='Bind'))
                rows[m].append(row(f'p{m}', f'c{i}', days_ago=10 - i, won=0,
                                   map_name='Split'))
        with patch('stack_view.stack_chart.render_maps', return_value=None) as render:
            view, _, _ = await build(stack_view.StackState(1, 'maps'),
                                     member_ids=(1, 2),
                                     datas=make_datas((1, 2), recent(rows)))
        text = _texts(view)
        title = render.call_args.args[2]
        assert 'tied' in title and "best map is Ascent" not in title
        assert '**Ascent**' in text and '**Bind**' in text

    @pytest.mark.asyncio
    async def test_compare_with_one_game_each_side_is_insufficient_not_flat(self):
        rows = {1: [row('p1', 't1', kills=30), row('p1', 's1', days_ago=2, kills=1)],
                2: [row('p2', 't1', kills=10), row('p2', 's2', days_ago=2, kills=10)]}
        state = stack_view.StackState(1, 'compare', stat='kills')
        with patch('stack_view.stack_chart.render_compare', return_value=None) as render:
            view, _, _ = await build(state, member_ids=(1, 2),
                                     datas=make_datas((1, 2), recent(rows)))
        title = render.call_args.args[3]
        assert 'Not enough games on both sides' in title
        assert 'changes much' not in title
        assert 'too few games to call' in _texts(view)

    @pytest.mark.asyncio
    async def test_duos_tied_pairs_have_no_single_best(self):
        rows = {1: [], 2: [], 3: []}
        for i in range(10):
            for m in (1, 2, 3):
                rows[m].append(row(f'p{m}', f't{i}', days_ago=20 - i, won=i % 2))
        with patch('stack_view.stack_chart.render_duos', return_value=None) as render:
            await build(stack_view.StackState(1, 'duos'),
                        datas=make_datas((1, 2, 3), recent(rows)))
        title = render.call_args.args[2]
        assert 'tied' in title and 'win the most together' not in title

    @pytest.mark.asyncio
    async def test_trend_from_one_game_names_no_leader(self):
        rows = {1: [row('p1', 't1', kills=30)], 2: [row('p2', 't1', kills=10)]}
        state = stack_view.StackState(1, 'trend', stat='kills')
        with patch('stack_view.stack_chart.render_trend', return_value=None) as render:
            await build(state, member_ids=(1, 2), datas=make_datas((1, 2), recent(rows)))
        title = render.call_args.args[3]
        assert 'Not enough stack games' in title and 'leads the stack' not in title

    @pytest.mark.asyncio
    async def test_leading_a_lower_is_better_stat_is_said_as_the_lowest(self):
        rows = {1: [row('p1', f't{i}', days_ago=i + 1, has_rich=1, first_deaths=1)
                    for i in range(6)],
                2: [row('p2', f't{i}', days_ago=i + 1, has_rich=1, first_deaths=4)
                    for i in range(6)]}
        state = stack_view.StackState(1, 'trend', stat='fdr')
        with patch('stack_view.stack_chart.render_trend', return_value=None) as render:
            await build(state, member_ids=(1, 2), datas=make_datas((1, 2), recent(rows)))
        title = render.call_args.args[3]
        assert title.endswith('has the lowest First death % with the stack')
        assert title.startswith(NAMES[1].split()[0])

    @pytest.mark.asyncio
    async def test_trend_from_two_single_game_weeks_names_no_rise(self):
        rows = {1: [row('p1', 'w1', days_ago=8, kills=1),
                    row('p1', 'w2', days_ago=1, kills=30)],
                2: [row('p2', 'w1', days_ago=8, kills=10),
                    row('p2', 'w2', days_ago=1, kills=10)]}
        state = stack_view.StackState(1, 'trend', stat='kills')
        with patch('stack_view.stack_chart.render_trend', return_value=None) as render:
            await build(state, member_ids=(1, 2), datas=make_datas((1, 2), recent(rows)))
        title = render.call_args.args[3]
        assert 'rising most' not in title and 'Not enough stack games' in title

    @pytest.mark.asyncio
    async def test_impact_with_too_few_measured_games_says_so(self):
        rows = {1: [], 2: []}
        for i in range(10):
            won = 1 if i < 5 else 0
            rich = {'has_rich': 1, 'kast_rounds': 20 if won else 10} \
                if i in (0, 5) else {}
            for m in (1, 2):
                rows[m].append(row(f'p{m}', f'm{i}', days_ago=20 - i, won=won, **rich))
        state = stack_view.StackState(1, 'impact', stat='kast')
        view, files, _ = await build(state, member_ids=(1, 2),
                                     datas=make_datas((1, 2), recent(rows)))
        text = _texts(view)
        assert files == [] and 'measured' in text
        assert 'is the same in too many' not in text

    @pytest.mark.asyncio
    async def test_impact_complete_separation_is_named(self):
        rows = {1: [], 2: []}
        for i in range(10):
            won = 1 if i < 5 else 0
            rows[1].append(row('p1', f'm{i}', days_ago=20 - i, won=won,
                               score=6000 if won else 2000))
            rows[2].append(row('p2', f'm{i}', days_ago=20 - i, won=won, score=4000))
        state = stack_view.StackState(1, 'impact', stat='acs')
        with patch('stack_view.stack_chart.render_impact', return_value=None) as render:
            view, _, _ = await build(state, member_ids=(1, 2),
                                     datas=make_datas((1, 2), recent(rows)))
        assert 'complete separation' in _texts(view)
        assert 'completely separates' in render.call_args.args[3]

    @pytest.mark.asyncio
    async def test_impact_mixed_direction_gets_no_directional_title(self):
        rows = {1: [], 2: []}
        for i in range(5):
            head, body = (20, 180) if i == 4 else (8, 12)
            rows[1].append(row('p1', f'w{i}', days_ago=20 - i, won=1,
                               head=head, body=body))
            rows[2].append(row('p2', f'w{i}', days_ago=20 - i, won=1))
            rows[1].append(row('p1', f'l{i}', days_ago=10 - i, won=0,
                               head=25, body=75))
            rows[2].append(row('p2', f'l{i}', days_ago=10 - i, won=0))
        state = stack_view.StackState(1, 'impact', stat='hs')
        with patch('stack_view.stack_chart.render_impact', return_value=None) as render:
            view, _, _ = await build(state, member_ids=(1, 2),
                                     datas=make_datas((1, 2), recent(rows)))
        assert 'mixed signal' in _texts(view)
        assert 'wins most when' not in render.call_args.args[3]

    @pytest.mark.asyncio
    async def test_shared_riot_account_is_warned_about_and_not_a_duo(self):
        rows = recent({1: [row('same', 'm1', team='red', won=1)],
                       2: [row('same', 'm1', team='red', won=1)]})
        datas = {1: PlayerData('Alice', [{'puuid': 'same'}], ['same'], rows[1], False),
                 2: PlayerData('Bob', [{'puuid': 'same'}], ['same'], rows[2], False)}
        view, files, _ = await build(stack_view.StackState(1), member_ids=(1, 2),
                                     datas=datas)
        text = _texts(view)
        assert 'same Riot account' in text
        assert 'No decided Competitive games for this stack' in text

    @pytest.mark.asyncio
    async def test_chart_failure_degrades_to_text(self):
        with patch('stack_view.stack_chart.render_sizes', side_effect=RuntimeError('x')), \
                patch('stack_view.log_error'):
            view, files, _ = await build(stack_view.StackState(1))
        assert files == [] and '**Duo**: 80%' in _texts(view)


class TestStackControls:
    def interaction(self, values=None):
        interaction = MagicMock()
        interaction.data = {'values': values} if values is not None else {}
        return interaction

    @pytest.mark.asyncio
    @pytest.mark.parametrize('kind,value,field', [
        ('v', 'maps', 'view'), ('m', 'unrated', 'mode'), ('s', 'kd', 'stat')])
    async def test_select_sets_its_field(self, kind, value, field):
        state = stack_view.StackState(1, 'compare')
        with patch('stack_view.apply_state', AsyncMock()) as apply:
            await stack_view.StackSelect(state, kind).callback(self.interaction([value]))
        assert apply.call_args.args[1] == state._replace(**{field: value})

    @pytest.mark.asyncio
    async def test_switching_to_impact_normalises_win_rate(self):
        state = stack_view.StackState(1, 'trend', stat='win')
        with patch('stack_view.apply_state', AsyncMock()) as apply:
            await stack_view.StackSelect(state, 'v').callback(self.interaction(['impact']))
        assert apply.call_args.args[1].stat == 'acs'

    @pytest.mark.asyncio
    @pytest.mark.parametrize('values', [['bogus'], [], None])
    async def test_select_ignores_values_it_does_not_offer(self, values):
        state = stack_view.StackState(1, 'compare')
        with patch('stack_view.apply_state', AsyncMock()) as apply:
            await stack_view.StackSelect(state, 's').callback(self.interaction(values))
        assert apply.call_args.args[1] == state

    @pytest.mark.asyncio
    async def test_member_select_creates_the_new_stack(self):
        state = stack_view.StackState(1, 'duos')
        with patch('stack_view.database_manager') as db, \
                patch('stack_view.apply_state', AsyncMock()) as apply:
            db.get_or_create_stack_id.return_value = 7
            db.get_stack_members.return_value = [1, 2, 3]
            select = stack_view.StackMemberSelect(state, [1, 2, 3])
            await select.callback(self.interaction(['30', '10', '20', '10']))
        db.get_or_create_stack_id.assert_called_once_with([30, 10, 20])
        assert apply.call_args.args[1] == state._replace(stack_id=7)

    @pytest.mark.asyncio
    async def test_member_select_ignores_a_single_member(self):
        state = stack_view.StackState(1)
        with patch('stack_view.database_manager') as db, \
                patch('stack_view.apply_state', AsyncMock()) as apply:
            select = stack_view.StackMemberSelect(state, [1, 2])
            await select.callback(self.interaction(['9']))
        db.get_or_create_stack_id.assert_not_called()
        assert apply.call_args.args[1] == state

    @pytest.mark.asyncio
    async def test_range_and_refresh_buttons(self):
        state = stack_view.StackState(1)
        with patch('stack_view.apply_state', AsyncMock()) as apply:
            await stack_view.StackButton(state, 'r', 'all').callback(self.interaction())
            await stack_view.StackButton(state, 'f', 'now').callback(self.interaction())
        first, second = apply.call_args_list
        assert first.args[1].range == 'all' and first.kwargs == {'force_sync': False}
        assert second.args[1] == state and second.kwargs == {'force_sync': True}


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

class TestShootyStack:
    @pytest.fixture
    def cog(self):
        from commands.trend_commands import TrendCommands
        instance = TrendCommands(MagicMock())
        instance.logger = MagicMock()
        instance.send_error_embed = AsyncMock()
        instance.defer_if_slash = AsyncMock()
        return instance

    @pytest.fixture
    def ctx(self):
        from discord.ext import commands as ext_commands
        context = MagicMock(spec=ext_commands.Context)
        context.author = MagicMock(spec=discord.Member)
        context.author.id = 111
        context.author.bot = False
        context.channel = MagicMock()
        context.channel.id = 999
        context.guild = MagicMock(spec=discord.Guild)
        context.send = AsyncMock()
        context.interaction = None
        return context

    def member(self, member_id):
        found = MagicMock(spec=discord.Member)
        found.id = member_id
        found.bot = False
        return found

    async def test_named_players(self, cog, ctx):
        with patch('commands.trend_commands.database_manager') as db, \
                patch('commands.trend_commands.build_stack_message',
                      AsyncMock(return_value=('view', ['file']))) as build:
            db.get_or_create_stack_id.return_value = 7
            await cog.stat_stack.callback(cog, ctx, self.member(222), self.member(333))
        db.get_or_create_stack_id.assert_called_once_with([222, 333])
        assert build.call_args.args[0] == stack_view.StackState(stack_id=7, view='together')
        ctx.send.assert_awaited_once_with(view='view', files=['file'])

    async def test_one_named_player_means_me_and_them(self, cog, ctx):
        with patch('commands.trend_commands.database_manager') as db, \
                patch('commands.trend_commands.build_stack_message',
                      AsyncMock(return_value=('view', []))):
            db.get_or_create_stack_id.return_value = 7
            await cog.stat_stack.callback(cog, ctx, self.member(222))
        db.get_or_create_stack_id.assert_called_once_with([111, 222])
        ctx.send.assert_awaited_once_with(view='view')

    async def test_no_players_uses_the_channel_queue(self, cog, ctx):
        with patch('commands.trend_commands.context_manager') as contexts, \
                patch('commands.trend_commands.database_manager') as db, \
                patch('commands.trend_commands.build_stack_message',
                      AsyncMock(return_value=('view', []))) as build:
            queued = contexts.get_context.return_value
            queued.bot_soloq_user_set = {self.member(222)}
            queued.bot_fullstack_user_set = {self.member(333), self.member(444)}
            db.get_or_create_stack_id.return_value = 7
            await cog.stat_stack.callback(cog, ctx, None, None, None, None, None, 'Maps')
        contexts.get_context.assert_called_once_with(999)
        db.get_or_create_stack_id.assert_called_once_with([111, 222, 333, 444])
        assert build.call_args.args[0] == stack_view.StackState(stack_id=7, view='maps')

    async def test_too_few_players_gets_a_private_hint(self, cog, ctx):
        ctx.interaction = MagicMock()
        ctx.interaction.response.is_done.return_value = False
        ctx.interaction.response.send_message = AsyncMock()
        with patch('commands.trend_commands.context_manager') as contexts, \
                patch('commands.trend_commands.build_stack_message', AsyncMock()) as build:
            queued = contexts.get_context.return_value
            queued.bot_soloq_user_set = set()
            queued.bot_fullstack_user_set = set()
            await cog.stat_stack.callback(cog, ctx)
        build.assert_not_called()
        hint, = ctx.interaction.response.send_message.await_args.args
        assert ctx.interaction.response.send_message.await_args.kwargs == {'ephemeral': True}
        assert 'Name 2 to 5 players' in hint

    async def test_unknown_view_is_rejected(self, cog, ctx):
        with patch('commands.trend_commands.build_stack_message', AsyncMock()) as build:
            await cog.stat_stack.callback(
                cog, ctx, self.member(222), self.member(333), None, None, None, 'vibes')
        build.assert_not_called()
        assert cog.send_error_embed.call_args.args[1] == "Unknown view"

    def test_every_view_is_a_slash_choice(self, cog):
        choices = cog.stat_stack.app_command._params['view'].choices
        assert [c.value for c in choices] == list(stack_view.VIEWS)

