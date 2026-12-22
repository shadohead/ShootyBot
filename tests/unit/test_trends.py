"""Stat trends: series maths, Henrik history sync, storage and the Discord view."""

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))

import trends
import trend_view
from api_clients import APIResponse
from database import DatabaseManager
from trend_chart import render_trend_chart
from valorant_client import ValorantClient

NOW = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)


def row(mode='competitive', days_ago=1.0, head=10, body=30, leg=0, kills=20, deaths=10,
        assists=5, score=5000, rounds=20, won=1, dmg=3000, taken=2500, **extra):
    base = {
        'match_id': extra.pop('match_id', f"{mode}-{days_ago}"),
        'puuid': 'p1', 'mode': mode,
        'started_at': (NOW - timedelta(days=days_ago)).isoformat(),
        'kills': kills, 'deaths': deaths, 'assists': assists, 'score': score,
        'headshots': head, 'bodyshots': body, 'legshots': leg,
        'damage_made': dmg, 'damage_received': taken,
        'rounds_played': rounds, 'won': won, 'has_rich': 0,
    }
    base.update(extra)
    return base


def stored_entry(match_id, mode='Competitive', days_ago=1.0, head=10, body=30, leg=2,
                 team='Red', red=13, blue=7, kills=20):
    return {
        'meta': {'id': match_id, 'map': {'id': 'x', 'name': 'Ascent'}, 'mode': mode,
                 'started_at': (NOW - timedelta(days=days_ago)).strftime('%Y-%m-%dT%H:%M:%S.000Z')},
        'stats': {'puuid': 'p1', 'team': team, 'character': {'id': 'j', 'name': 'Jett'},
                  'tier': 15, 'score': 5200, 'kills': kills, 'deaths': 12, 'assists': 4,
                  'shots': {'head': head, 'body': body, 'leg': leg},
                  'damage': {'made': 3100, 'received': 2400}},
        'teams': {'red': red, 'blue': blue},
    }


@pytest.fixture
def client():
    with patch('valorant_client.HENRIK_API_KEY', ''):
        return ValorantClient()


@pytest.fixture
def temp_db():
    with tempfile.TemporaryDirectory() as tmpdir:
        yield DatabaseManager(db_path=os.path.join(tmpdir, 'test.db'))


# ---------------------------------------------------------------------------
# Pure series maths
# ---------------------------------------------------------------------------

class TestModes:
    @pytest.mark.parametrize('raw,expected', [
        ('Competitive', 'competitive'), ('Team Deathmatch', 'teamdeathmatch'),
        ('hurm', 'teamdeathmatch'), ('teamdeathmatch', 'teamdeathmatch'),
        ('Deathmatch', 'deathmatch'), ('Spike Rush', 'spikerush'),
        ('', None), (None, None),
    ])
    def test_normalize_mode(self, raw, expected):
        assert trends.normalize_mode(raw) == expected


class TestStats:
    def test_ratio_uses_summed_counts_not_mean_of_percentages(self):
        # 1/2 (50%) and 10/100 (10%): the mean of percentages would be 30%.
        totals = trends.accumulate([row(head=1, body=1), row(head=10, body=90)])
        assert trends.STATS['hs'].compute(totals) == pytest.approx(11 / 102 * 100)

    def test_no_shots_is_no_data_not_zero_percent(self):
        totals = trends.accumulate([row(mode='deathmatch', head=0, body=0, leg=0, rounds=None)])
        assert trends.STATS['hs'].compute(totals) is None

    def test_round_stats_ignore_matches_without_rounds(self):
        rows = [row(score=4000, rounds=20, dmg=3000),
                row(mode='deathmatch', score=9000, rounds=None, dmg=0)]
        totals = trends.accumulate(rows)
        assert trends.STATS['acs'].compute(totals) == pytest.approx(200)
        assert trends.STATS['adr'].compute(totals) == pytest.approx(150)
        # ...while per-game stats count both
        assert trends.STATS['kills'].compute(totals) == pytest.approx(20)

    def test_win_rate_skips_undecided(self):
        totals = trends.accumulate([row(won=1), row(won=0), row(won=None)])
        assert trends.STATS['win'].compute(totals) == pytest.approx(50)

    def test_rich_stats_need_analysed_matches(self):
        plain = trends.accumulate([row(rounds=20)])
        assert trends.STATS['kast'].compute(plain) is None
        rich = trends.accumulate([row(rounds=20, has_rich=1, kast_rounds=15),
                                  row(rounds=20)])
        # Only the analysed match's rounds are in the denominator
        assert trends.STATS['kast'].compute(rich) == pytest.approx(75)

    def test_round_stats_pool_over_the_rounds_they_were_seen_in(self):
        rows = [row(rounds=20, assists=6, has_rich=1, first_deaths=3, multikills_2k=4,
                    multikills_3k=1, multikills_4k=1, multikills_5k=0),
                row(rounds=30, assists=4, has_rich=1, first_deaths=2, multikills_2k=2,
                    multikills_3k=0, multikills_4k=0, multikills_5k=2),
                row(rounds=25, assists=5, first_deaths=None),         # not analysed
                row('deathmatch', rounds=None, assists=9)]            # no rounds at all
        totals = trends.accumulate(rows)
        assert trends.STATS['fdr'].compute(totals) == 10              # 5 of 50 rounds
        assert trends.STATS['mk2'].compute(totals) == 20              # 10 of 50 rounds
        assert trends.STATS['apr'].compute(totals) == 0.2             # 15 in 75 rounds
        for key in ('fdr', 'mk2', 'apr'):
            assert not trends.totals_contribute(key, trends.accumulate(rows[3:]))
            assert trends.STATS[key].compute(trends.accumulate(rows[3:])) is None

    def test_the_stats_fit_in_one_discord_menu(self):
        assert len(trends.STATS) <= 25

    def test_every_rich_stat_is_registered(self):
        assert trends.RICH_STATS <= set(trends.STATS)

    @pytest.mark.parametrize('stat,value,delta,expected', [
        ('hs', 24.06, False, '24.1%'), ('hs', 1.74, True, '+1.7 pts'),
        ('hs', -0.02, True, '+0.0 pts'), ('kd', 1.236, False, '1.24'),
        ('kd', -0.2, True, '-0.20'), ('dd', 12.4, False, '+12'),
        ('dd', -0.3, False, '+0'), ('acs', None, False, '-'),
    ])
    def test_format_value(self, stat, value, delta, expected):
        assert trends.format_value(trends.STATS[stat], value, delta=delta) == expected


class TestFilterRows:
    def test_filters_mode_and_range_and_sorts_oldest_first(self):
        rows = [row(days_ago=1, match_id='a'), row(days_ago=40, match_id='old'),
                row(days_ago=5, match_id='b'), row(mode='unrated', days_ago=2, match_id='u')]
        kept = trends.filter_rows(rows, ('competitive',), '30d', NOW)
        assert [r['match_id'] for r in kept] == ['b', 'a']
        assert len(trends.filter_rows(rows, ('competitive',), 'all', NOW)) == 3

    def test_rows_without_a_timestamp_are_dropped(self):
        assert trends.filter_rows([dict(row(), started_at=None)], ('competitive',), 'all', NOW) == []

    def test_buckets_follow_the_local_calendar(self):
        import pytz
        tz = pytz.timezone('US/Pacific')
        # 06:00 UTC on Dec 5 is still Dec 4 in Pacific time
        late = dict(row(match_id='late'), started_at='2026-12-05T06:00:00+00:00')
        kept = trends.filter_rows([late], ('competitive',), 'all', NOW, tz)
        series = trends.build_series(kept, 'hs', ('competitive',), 'day')
        assert series[0].points[0].x.day == 4


class TestBuildSeries:
    def _rows(self, n, mode='competitive', head=10, start=30.0):
        return [row(mode=mode, days_ago=start - i, head=head, body=40 - head,
                    match_id=f'{mode}{i}') for i in range(n)]

    def test_per_game_points_are_a_moving_average_with_raw_values(self):
        rows = self._rows(3)
        rows[2]['headshots'], rows[2]['bodyshots'] = 40, 0  # a 100% game
        kept = trends.filter_rows(rows, ('competitive',), 'all', NOW)
        (series,) = trends.build_series(kept, 'hs', ('competitive',), 'game')
        assert [p.x for p in series.points] == [1, 2, 3]
        assert series.points[2].raw == pytest.approx(100)
        assert series.points[2].value == pytest.approx(60 / 120 * 100)
        assert series.points[2].games == 3

    def test_per_game_x_interleaves_modes_in_play_order(self):
        rows = [row(mode='deathmatch', days_ago=3, match_id='d1'),
                row(mode='competitive', days_ago=2, match_id='c1'),
                row(mode='deathmatch', days_ago=1, match_id='d2')]
        kept = trends.filter_rows(rows, ('competitive', 'deathmatch'), 'all', NOW)
        by_mode = {s.mode: s for s in trends.build_series(
            kept, 'kd', ('competitive', 'deathmatch'), 'game')}
        assert [p.x for p in by_mode['deathmatch'].points] == [1, 3]
        assert [p.x for p in by_mode['competitive'].points] == [2]

    def test_weekly_buckets_start_on_monday_and_pool_counts(self):
        # Dec 1 2026 is a Tuesday; Dec 3 a Thursday - same week
        a = dict(row(match_id='a', head=1, body=1), started_at='2026-12-01T12:00:00+00:00')
        b = dict(row(match_id='b', head=10, body=90), started_at='2026-12-03T12:00:00+00:00')
        kept = trends.filter_rows([a, b], ('competitive',), 'all', NOW)
        (series,) = trends.build_series(kept, 'hs', ('competitive',), 'week')
        (point,) = series.points
        assert (point.x.weekday(), point.x.day, point.games) == (0, 30, 2)
        assert point.value == pytest.approx(11 / 102 * 100)

    def test_week_spanning_daylight_saving_change_is_one_bucket(self):
        # US/Pacific falls back on Sun Nov 1 2026: the Tuesday is PST (-8) and
        # the Saturday before the change PDT (-7), both in the week of Oct 26.
        import pytz
        pacific = pytz.timezone('US/Pacific')
        before = dict(row(match_id='a'), started_at='2026-10-31T20:00:00+00:00')
        after = dict(row(match_id='b'), started_at='2026-10-27T20:00:00+00:00')
        late = dict(row(match_id='c'), started_at='2026-11-01T20:00:00+00:00')
        kept = trends.filter_rows([before, after, late], ('competitive',), 'all', NOW,
                                  pacific)
        (series,) = trends.build_series(kept, 'hs', ('competitive',), 'week')
        (point,) = series.points
        assert point.x == datetime(2026, 10, 26)
        assert point.games == 3

    def test_recent_vs_previous_comparison(self):
        rows = self._rows(20, head=10, start=60) + self._rows(20, head=20, start=30)
        for i, r in enumerate(rows):
            r['match_id'] = f'm{i}'
        kept = trends.filter_rows(rows, ('competitive',), 'all', NOW)
        (series,) = trends.build_series(kept, 'hs', ('competitive',), 'game')
        assert series.window == 20
        assert series.previous == pytest.approx(25)
        assert series.recent == pytest.approx(50)
        assert series.delta == pytest.approx(25)
        text = trends.summarize(series, 'hs')
        assert '▲ +25.0 pts' in text and 'over 40 games' in text

    def test_too_few_games_gives_no_comparison(self):
        kept = trends.filter_rows(self._rows(6), ('competitive',), 'all', NOW)
        (series,) = trends.build_series(kept, 'hs', ('competitive',), 'game')
        assert series.delta is None and series.window == 0
        assert '▲' not in trends.summarize(series, 'hs')

    def test_mode_without_stat_inputs_reports_no_data(self):
        rows = [row(mode='deathmatch', head=0, body=0, leg=0, rounds=None, won=None,
                    days_ago=i + 1, match_id=f'd{i}') for i in range(3)]
        kept = trends.filter_rows(rows, ('deathmatch',), 'all', NOW)
        (series,) = trends.build_series(kept, 'hs', ('deathmatch',), 'game')
        assert (series.games, series.games_with_data, series.points) == (3, 0, [])
        assert trends.summarize(series, 'hs') == '**Deathmatch** - no Headshot % data in 3 games'

    def test_modes_with_no_games_are_omitted(self):
        kept = trends.filter_rows(self._rows(2), ('competitive', 'deathmatch'), 'all', NOW)
        assert [s.mode for s in trends.build_series(
            kept, 'hs', ('competitive', 'deathmatch'), 'game')] == ['competitive']

    def test_deathless_game_stays_in_pooled_ratios(self):
        # 5/0 has no single-game K/D, but its kills still belong in every pool.
        rows = [row(match_id='zero', days_ago=2, kills=5, deaths=0, assists=2),
                row(match_id='normal', days_ago=1, kills=10, deaths=10, assists=3)]
        kept = trends.filter_rows(rows, ('competitive',), 'all', NOW)
        assert trends.STATS['kd'].compute(trends.accumulate([kept[0]])) is None
        for key, expected in (('kd', 1.5), ('kda', 2.0)):
            (series,) = trends.build_series(kept, key, ('competitive',), 'day')
            assert series.overall == pytest.approx(expected)
            assert series.games_with_data == 2
            # Each game is its own day: the deathless day has no finite
            # ratio, so it draws no point (the week pool below keeps it).
            assert [(p.value, p.games) for p in series.points] == [
                (pytest.approx(1.0 if key == 'kd' else 1.3), 1)]
        (kd,) = trends.build_series(kept, 'kd', ('competitive',), 'week')
        assert [(p.value, p.games) for p in kd.points] == [(pytest.approx(1.5), 2)]
        (per_game,) = trends.build_series(kept, 'kd', ('competitive',), 'game')
        # The deathless game gets no raw point of its own, but the next
        # game's moving window includes its kills.
        assert [p.x for p in per_game.points] == [2]
        assert per_game.points[0].value == pytest.approx(1.5)
        assert per_game.points[0].raw == pytest.approx(1.0)

    def test_deathless_game_stays_in_comparison_windows_and_side_kd(self):
        rows = [row(match_id=f'p{i}', days_ago=20 - i, kills=10, deaths=10)
                for i in range(5)]
        rows += [row(match_id=f'r{i}', days_ago=10 - i, kills=10, deaths=10)
                 for i in range(4)]
        rows.append(row(match_id='r4', days_ago=6, kills=50, deaths=0))
        kept = trends.filter_rows(rows, ('competitive',), 'all', NOW)
        (series,) = trends.build_series(kept, 'kd', ('competitive',), 'game')
        assert series.window == 5
        assert series.previous == pytest.approx(1.0)
        assert series.recent == pytest.approx((40 + 50) / 40)

        side = [row(match_id='a', days_ago=2, has_rich=1, has_sides=1,
                    atk_rounds=10, atk_wins=5, atk_kills=5, atk_deaths=0,
                    def_rounds=10, def_wins=5, def_kills=5, def_deaths=0),
                row(match_id='b', days_ago=1, has_rich=1, has_sides=1,
                    atk_rounds=10, atk_wins=5, atk_kills=10, atk_deaths=10,
                    def_rounds=10, def_wins=5, def_kills=10, def_deaths=10)]
        kept_side = trends.filter_rows(side, ('competitive',), 'all', NOW)
        for key in ('atkkd', 'defkd'):
            (found,) = trends.build_series(kept_side, key, ('competitive',), 'week')
            assert found.overall == pytest.approx(1.5) and found.games_with_data == 2

    def test_lower_is_better_is_respected(self):
        stat = trends.STATS['hs']._replace(higher_is_better=False)
        assert trends.is_improvement(stat, 2.0) is False
        assert trends.is_improvement(trends.STATS['hs'], 2.0) is True
        assert trends.is_improvement(trends.STATS['hs'], 0.001) is None


class TestChart:
    def _series(self, granularity, modes=('competitive', 'deathmatch')):
        rows = []
        for i in range(12):
            rows.append(row(mode='competitive', days_ago=12 - i, head=8 + i, match_id=f'c{i}'))
            rows.append(row(mode='deathmatch', days_ago=12 - i + 0.1, kills=20 + i,
                            head=0, body=0, leg=0, rounds=None, won=None, match_id=f'd{i}'))
        kept = trends.filter_rows(rows, modes, 'all', NOW)
        return kept

    @pytest.mark.parametrize('granularity', ['game', 'day', 'week'])
    def test_renders_png(self, granularity):
        kept = self._series(granularity)
        series = trends.build_series(kept, 'kd', ('competitive', 'deathmatch'), granularity)
        buf = render_trend_chart(series, 'kd', granularity, 'K/D - Tester', 'sub')
        assert buf is not None and buf.getvalue()[:8] == b'\x89PNG\r\n\x1a\n'

    def test_single_point_and_signed_stat_render(self):
        kept = trends.filter_rows([row()], ('competitive',), 'all', NOW)
        series = trends.build_series(kept, 'dd', ('competitive',), 'day')
        assert render_trend_chart(series, 'dd', 'day', 't') is not None

    def test_nothing_to_plot_returns_none(self):
        kept = self._series('game')
        series = trends.build_series(kept, 'hs', ('deathmatch',), 'game')
        assert render_trend_chart(series, 'hs', 'game', 't') is None
        assert render_trend_chart([], 'hs', 'game', 't') is None


# ---------------------------------------------------------------------------
# Henrik rows + storage
# ---------------------------------------------------------------------------

class TestLightRows:
    def test_row_from_stored_entry(self, client):
        match_id, r = client.light_row_from_stored_entry(stored_entry('m1'))
        assert match_id == 'm1'
        assert (r['mode'], r['map'], r['agent']) == ('competitive', 'Ascent', 'Jett')
        assert (r['headshots'], r['bodyshots'], r['legshots']) == (10, 30, 2)
        assert (r['damage_made'], r['damage_received']) == (3100, 2400)
        assert (r['rounds_played'], r['won']) == (20, 1)

    def test_losing_side_and_draw(self, client):
        assert client.light_row_from_stored_entry(stored_entry('m', team='Blue'))[1]['won'] == 0
        assert client.light_row_from_stored_entry(
            stored_entry('m', red=12, blue=12))[1]['won'] is None

    def test_team_deathmatch_scores_are_not_rounds(self, client):
        _, r = client.light_row_from_stored_entry(
            stored_entry('m', mode='Team Deathmatch', red=100, blue=87))
        assert (r['mode'], r['rounds_played'], r['won']) == ('teamdeathmatch', None, 1)

    def test_free_for_all_deathmatch_has_no_result_or_rounds(self, client):
        entry = stored_entry('m', mode='Deathmatch', team='some-puuid', red=0, blue=0,
                             head=0, body=0, leg=0)
        _, r = client.light_row_from_stored_entry(entry)
        assert (r['mode'], r['rounds_played'], r['won']) == ('deathmatch', None, None)

    @pytest.mark.parametrize('broken', [
        {'meta': {'map': {}}, 'stats': {}},
        {'meta': {'id': 'm', 'mode': 'Competitive'}, 'stats': {}},
        {'meta': {'id': 'm', 'started_at': '2026-01-01T00:00:00Z'}, 'stats': {}},
        {'meta': {'id': 'm', 'mode': 'Competitive', 'started_at': '2026-01-01T00:00:00Z'},
         'stats': None, 'teams': None},
    ])
    def test_incomplete_entries(self, client, broken):
        result = client.light_row_from_stored_entry(broken)
        if broken.get('stats') is None:
            assert result[1]['kills'] == 0 and result[1]['won'] is None
        else:
            assert result is None

    def test_row_from_full_match(self, client):
        from tests.unit.test_henrik_efficiency import build_full_match
        r = client.light_row_from_match(build_full_match(), 'player-1')
        assert (r['mode'], r['kills'], r['headshots'], r['won']) == ('competitive', 3, 2, 1)
        assert r['rounds_played'] == 2
        assert client.light_row_from_match(build_full_match(), 'nobody') is None

    def test_row_from_full_deathmatch(self, client):
        match = {
            'metadata': {'matchid': 'dm', 'mode': 'Deathmatch', 'mode_id': 'deathmatch',
                         'rounds_played': 1, 'game_start': 1700000000, 'map': 'Ascent'},
            'players': {'all_players': [{
                'puuid': 'p1', 'team': 'p1', 'character': 'Jett',
                'stats': {'kills': 25, 'deaths': 30, 'assists': 3, 'score': 7734,
                          'headshots': 0, 'bodyshots': 0, 'legshots': 0},
                'damage_made': 0, 'damage_received': 0}]},
            'teams': {'red': {'has_won': None}, 'blue': {'has_won': None}},
        }
        r = client.light_row_from_match(match, 'p1')
        assert (r['mode'], r['kills'], r['rounds_played'], r['won']) == ('deathmatch', 25, None, None)


class TestLightStorage:
    def test_store_and_join_rich_columns(self, client, temp_db):
        _, light = client.light_row_from_stored_entry(stored_entry('m1', days_ago=2))
        _, other = client.light_row_from_stored_entry(stored_entry('m2', days_ago=1))
        assert temp_db.store_player_match_light_bulk([('p1', 'm1', light), ('p1', 'm2', other)]) == 2
        temp_db.store_player_match_stats('p1', 'm2', {
            'mode': 'competitive', 'started_at': other['started_at'], 'rounds_played': 20,
            'kast_rounds': 15, 'first_bloods': 3, 'first_deaths': 1, 'multikills_2k': 4,
            'extra': {'analysis_version': trends.ANALYSIS_VERSION, 'analysis_valid': True}})

        rows = temp_db.get_trend_rows(['p1'])
        assert [r['match_id'] for r in rows] == ['m1', 'm2']
        assert (rows[0]['has_rich'], rows[0]['kast_rounds']) == (0, None)
        assert (rows[0]['multikills_2k'], rows[1]['multikills_2k']) == (None, 4)
        assert (rows[1]['has_rich'], rows[1]['kast_rounds'], rows[1]['first_bloods']) == (1, 15, 3)
        assert temp_db.get_known_light_match_ids('p1', ['m1', 'zzz']) == {'m1'}
        assert temp_db.count_player_match_light('p1') == 2

    def test_rows_missing_mode_or_time_are_not_stored(self, temp_db):
        assert temp_db.store_player_match_light_bulk([
            ('p1', 'm1', {'mode': None, 'started_at': 'x'}),
            ('p1', 'm2', {'mode': 'competitive', 'started_at': None}),
            ('', 'm3', {'mode': 'competitive', 'started_at': 'x'}),
        ]) == 0

    def test_since_and_multiple_accounts(self, client, temp_db):
        for puuid, mid, days in (('p1', 'a', 10), ('p2', 'b', 1)):
            _, r = client.light_row_from_stored_entry(stored_entry(mid, days_ago=days))
            temp_db.store_player_match_light_bulk([(puuid, mid, r)])
        assert len(temp_db.get_trend_rows(['p1', 'p2'])) == 2
        since = (NOW - timedelta(days=5)).isoformat()
        assert [r['match_id'] for r in temp_db.get_trend_rows(['p1', 'p2'], since=since)] == ['b']
        assert temp_db.get_trend_rows([]) == []

    def test_tracked_accounts_are_linked_accounts_with_history(self, client, temp_db):
        temp_db.create_or_update_user(1)
        temp_db.link_valorant_account(1, 'Ming', 'NA1', 'p1', True)
        temp_db.link_valorant_account(1, 'Alt', 'NA1', 'p-unused', False)
        assert temp_db.get_trend_tracked_accounts() == []
        _, r = client.light_row_from_stored_entry(stored_entry('a'))
        temp_db.store_player_match_light_bulk([('p1', 'a', r)])
        assert temp_db.get_trend_tracked_accounts() == [
            {'username': 'Ming', 'tag': 'NA1', 'puuid': 'p1'}]


class TestSync:
    @pytest.fixture(autouse=True)
    def successful_practice(self, client, request):
        if request.node.name != 'test_forced_sync_also_pulls_practice_modes':
            client._ingest_practice_matches = AsyncMock(return_value=0)

    ACCOUNT = {'username': 'Ming', 'tag': 'NA1', 'puuid': 'p1'}

    def _page(self, entries):
        return APIResponse(data={'status': 200, 'data': entries}, status_code=200)

    @pytest.mark.asyncio
    async def test_first_sync_pages_until_history_ends(self, client, temp_db):
        client.LIGHT_SYNC_PAGE_SIZE = 2
        pages = {1: [stored_entry('m4', days_ago=1), stored_entry('m3', days_ago=2)],
                 2: [stored_entry('m2', days_ago=3), stored_entry('m1', days_ago=4)],
                 3: [stored_entry('m0', days_ago=5)]}
        client.get = AsyncMock(side_effect=lambda endpoint, params=None, **kw:
                               self._page(pages[params['page']]))
        with patch('valorant_client.database_manager', temp_db):
            assert await client.sync_light_matches(self.ACCOUNT) == 5
        assert client.get.call_count == 3
        assert client.get.call_args.args[0] == 'v1/by-puuid/stored-matches/na/p1'
        assert client.get.call_args.kwargs['use_cache'] is False
        assert temp_db.count_player_match_light('p1') == 5

    @pytest.mark.asyncio
    async def test_routine_sync_stops_at_first_page_with_nothing_new(self, client, temp_db):
        client.LIGHT_SYNC_PAGE_SIZE = 2
        client.LIGHT_SYNC_MIN_INTERVAL = 0
        client.LIGHT_RECONCILE_PAGES = 2
        page = [stored_entry('m2'), stored_entry('m1', days_ago=2)]
        client.get = AsyncMock(return_value=self._page(page))
        with patch('valorant_client.database_manager', temp_db):
            assert await client.sync_light_matches(self.ACCOUNT) == 2
            assert await client.sync_light_matches(self.ACCOUNT) == 0
        # First sync: page 1 (new) + page 2 (nothing new). Second: page 1 only.
        assert client.get.call_count == 3

    @pytest.mark.asyncio
    async def test_throttled_within_interval(self, client, temp_db):
        client.get = AsyncMock(return_value=self._page([stored_entry('m1')]))
        with patch('valorant_client.database_manager', temp_db):
            await client.sync_light_matches(self.ACCOUNT)
            assert await client.sync_light_matches(self.ACCOUNT) == 0
        assert client.get.call_count == 1

    @pytest.mark.asyncio
    async def test_api_failure_returns_none_and_allows_retry(self, client, temp_db):
        client.get = AsyncMock(return_value=APIResponse(data={}, status_code=503))
        with patch('valorant_client.database_manager', temp_db):
            assert await client.sync_light_matches(self.ACCOUNT) is None
            client.get = AsyncMock(return_value=self._page([stored_entry('m1')]))
            assert await client.sync_light_matches(self.ACCOUNT) == 1

    @pytest.mark.asyncio
    async def test_manual_placeholder_accounts_are_skipped(self, client):
        client.get = AsyncMock()
        assert await client.sync_light_matches({'username': 'x', 'tag': 'y',
                                                'puuid': 'manual_x_y'}) == 0
        client.get.assert_not_called()

    @pytest.mark.asyncio
    async def test_forced_sync_also_pulls_practice_modes(self, client, temp_db):
        deathmatch = {
            'metadata': {'matchid': 'dm1', 'mode': 'Deathmatch', 'mode_id': 'deathmatch',
                         'rounds_played': 1, 'game_start': 1700000000, 'map': 'Ascent'},
            'players': {'all_players': [{'puuid': 'p1', 'team': 'p1', 'character': 'Jett',
                                         'stats': {'kills': 25, 'deaths': 30}}]},
            'teams': {},
        }

        def fake_get(endpoint, params=None, **kw):
            if endpoint.startswith('v3/'):
                data = [deathmatch] if params['mode'] == 'deathmatch' else []
                return APIResponse(data={'data': data}, status_code=200)
            return self._page([])

        client.get = AsyncMock(side_effect=fake_get)
        with patch('valorant_client.database_manager', temp_db):
            assert await client.sync_light_matches(self.ACCOUNT, force=True) == 1
        modes = [c.kwargs['params'].get('mode') for c in client.get.call_args_list
                 if c.args[0].startswith('v3/')]
        assert modes == ['deathmatch', 'teamdeathmatch']
        assert temp_db.get_trend_rows(['p1'])[0]['mode'] == 'deathmatch'

    def test_tracker_recorded_matches_feed_trends(self, client, temp_db):
        from tests.unit.test_henrik_efficiency import build_full_match
        with patch('valorant_client.database_manager', temp_db):
            assert client.record_match_stats_for_players(build_full_match(), ['player-1']) == 1
        (r,) = temp_db.get_trend_rows(['player-1'])
        assert (r['mode'], r['has_rich'], r['headshots']) == ('competitive', 1, 2)

    @pytest.mark.asyncio
    async def test_rich_backfill_analyses_newest_first_once(self, client, temp_db):
        from tests.unit.test_henrik_efficiency import build_full_match
        client.RICH_BACKFILL_BATCH = 1
        client.get_match_details = AsyncMock(
            return_value=build_full_match(match_id='new', player_puuid='p1'))
        rows = [{'match_id': 'old', 'puuid': 'p1', 'started_at': '2026-01-01'},
                {'match_id': 'new', 'puuid': 'p1', 'started_at': '2026-02-01'}]
        with patch('valorant_client.database_manager', temp_db):
            assert client.schedule_rich_backfill(rows) is True
            assert client.schedule_rich_backfill(rows) is False  # one run at a time
            await client._rich_backfill_task
        client.get_match_details.assert_awaited_once_with('new')
        assert temp_db.get_player_match_stats_for_ids('p1', ['new'])

    @pytest.mark.asyncio
    async def test_rich_backfill_does_not_retry_failures(self, client, temp_db):
        client.get_match_details = AsyncMock(return_value=None)
        rows = [{'match_id': 'gone', 'puuid': 'p1', 'started_at': '2026-01-01'}]
        with patch('valorant_client.database_manager', temp_db):
            client.schedule_rich_backfill(rows)
            await client._rich_backfill_task
            assert client.schedule_rich_backfill(rows) is False


# ---------------------------------------------------------------------------
# Discord view
# ---------------------------------------------------------------------------

def _custom_ids(view):
    return [c.custom_id for c in view.walk_children() if getattr(c, 'custom_id', None)]


def _texts(view):
    import discord
    return '\n'.join(c.content for c in view.walk_children()
                     if isinstance(c, discord.ui.TextDisplay))


class TestTrendState:
    def test_round_trip_through_every_control(self):
        state = trend_view.TrendState(123456789012345678, 'kd', ('deathmatch', 'unrated'),
                                      'week', '90d')
        for item_cls, custom_id in (
                (trend_view.StatSelect, trend_view.StatSelect(state).custom_id),
                (trend_view.ModeSelect, trend_view.ModeSelect(state).custom_id),
                (trend_view.PlayerSelect, trend_view.PlayerSelect(state).custom_id),
                (trend_view.TrendButton, trend_view.TrendButton(state, 'g', 'day').custom_id)):
            match = item_cls.__discord_ui_compiled_template__.fullmatch(custom_id)
            assert match, custom_id
            assert trend_view.TrendState.decode(match) == state
            assert len(custom_id) <= 100

    def test_unknown_fields_fall_back_to_defaults(self):
        match = trend_view.StatSelect.__discord_ui_compiled_template__.fullmatch(
            'shooty:trend:s:42:retired:9:hourly:5y')
        assert trend_view.TrendState.decode(match) == trend_view.TrendState(42)

    def test_longest_custom_id_fits_discord_limit(self):
        state = trend_view.TrendState(2 ** 64 - 1, max(trends.STATS, key=len),
                                      tuple(trends.MODES), 'week', 'all')
        ids = [trend_view.TrendButton(state, kind, value).custom_id
               for kind, values in (('g', trends.GRANULARITIES), ('r', trends.RANGES))
               for value in values]
        assert max(map(len, ids)) <= 100


class TestBuildTrendMessage:
    def _patches(self, temp_db, accounts, sync_result=0):
        fake_client = MagicMock()
        fake_client.get_all_linked_accounts.return_value = accounts
        fake_client._usable_puuid = ValorantClient._usable_puuid
        fake_client.sync_light_matches = AsyncMock(return_value=sync_result)
        fake_client.schedule_rich_backfill = MagicMock(return_value=True)
        return fake_client, (patch('trend_view.valorant_client', fake_client),
                             patch('trend_view.database_manager', temp_db))

    def _guild(self):
        guild = MagicMock()
        guild.get_member.return_value = MagicMock(display_name='Ming')
        return guild

    def _seed(self, client, temp_db, days_base=None):
        base = (datetime.now(timezone.utc) - NOW).total_seconds() / 86400
        entries = []
        for i in range(12):
            entries.append(stored_entry(f'c{i}', days_ago=i + 1 - base, head=10 + i))
            entries.append(stored_entry(f'd{i}', mode='Deathmatch', days_ago=i + 1.1 - base,
                                        team='p1', red=0, blue=0, head=0, body=0, leg=0))
        rows = [client.light_row_from_stored_entry(e) for e in entries]
        temp_db.store_player_match_light_bulk([('p1', mid, r) for mid, r in rows])

    @pytest.mark.asyncio
    async def test_full_card_with_chart_and_controls(self, client, temp_db):
        self._seed(client, temp_db)
        fake, (p1, p2) = self._patches(temp_db, [{'username': 'Ming', 'tag': 'NA1', 'puuid': 'p1'}])
        with p1, p2:
            view, files = await trend_view.build_trend_message(
                trend_view.TrendState(1), self._guild(), MagicMock())

        assert [f.filename for f in files] == ['trend.png']
        text = _texts(view)
        assert '## 📈 Headshot % - Ming' in text
        assert '**Competitive** - **' in text and 'over 12 games' in text
        assert '**Deathmatch** - no Headshot % data in 12 games' in text
        assert "Riot doesn't publish the data Headshot % needs for Deathmatch" in text
        assert 'No Team Deathmatch games in this range.' in text
        ids = _custom_ids(view)
        assert len(ids) == len(set(ids)) == 3 + len(trends.GRANULARITIES) + 1 + len(trends.RANGES)
        # Discord validates the payload shape; make sure it serialises.
        payload = view.to_components()
        assert payload[0]['type'] == 17  # container
        fake.sync_light_matches.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_active_choices_are_highlighted_and_disabled(self, client, temp_db):
        self._seed(client, temp_db)
        _, (p1, p2) = self._patches(temp_db, [{'username': 'Ming', 'tag': 'NA1', 'puuid': 'p1'}])
        state = trend_view.TrendState(1, granularity='week', range='90d')
        with p1, p2:
            view, _ = await trend_view.build_trend_message(state, self._guild(), MagicMock())
        import discord
        buttons = {b.item.label: b.item for b in view.walk_children()
                   if isinstance(b, trend_view.TrendButton)}
        assert buttons['Weekly'].disabled and buttons['90 days'].disabled
        assert buttons['Weekly'].style == discord.ButtonStyle.primary
        assert not buttons['Per game'].disabled and not buttons['Refresh'].disabled

    @pytest.mark.asyncio
    async def test_unlinked_player_keeps_controls(self, temp_db):
        _, (p1, p2) = self._patches(temp_db, [])
        with p1, p2:
            view, files = await trend_view.build_trend_message(
                trend_view.TrendState(1), self._guild(), MagicMock())
        assert files == []
        assert "hasn't linked a Valorant account" in _texts(view)
        assert any(i.startswith('shooty:trend:u:') for i in _custom_ids(view))

    @pytest.mark.asyncio
    async def test_api_down_with_no_history(self, temp_db):
        _, (p1, p2) = self._patches(
            temp_db, [{'username': 'Ming', 'tag': 'NA1', 'puuid': 'p1'}], sync_result=None)
        with p1, p2:
            view, files = await trend_view.build_trend_message(
                trend_view.TrendState(1), self._guild(), MagicMock())
        assert files == [] and "Couldn't reach the Valorant API" in _texts(view)

    @pytest.mark.asyncio
    async def test_api_down_still_shows_saved_games(self, client, temp_db):
        self._seed(client, temp_db)
        _, (p1, p2) = self._patches(
            temp_db, [{'username': 'Ming', 'tag': 'NA1', 'puuid': 'p1'}], sync_result=None)
        with p1, p2:
            view, files = await trend_view.build_trend_message(
                trend_view.TrendState(1), self._guild(), MagicMock())
        assert len(files) == 1 and 'showing saved games' in _texts(view)

    @pytest.mark.asyncio
    async def test_no_games_in_range(self, client, temp_db):
        self._seed(client, temp_db)
        _, (p1, p2) = self._patches(temp_db, [{'username': 'Ming', 'tag': 'NA1', 'puuid': 'p1'}])
        state = trend_view.TrendState(1, modes=('swiftplay',))
        with p1, p2:
            view, files = await trend_view.build_trend_message(state, self._guild(), MagicMock())
        assert files == [] and 'No Swiftplay games in this range (30 days)' in _texts(view)

    @pytest.mark.asyncio
    async def test_rich_stat_schedules_backfill_and_says_so(self, client, temp_db):
        self._seed(client, temp_db)
        fake, (p1, p2) = self._patches(temp_db, [{'username': 'Ming', 'tag': 'NA1', 'puuid': 'p1'}])
        state = trend_view.TrendState(1, stat='kast', modes=('competitive',))
        with p1, p2:
            view, _ = await trend_view.build_trend_message(state, self._guild(), MagicMock())
        (pending,) = fake.schedule_rich_backfill.call_args.args
        assert len(pending) == 12 and all(r['mode'] == 'competitive' for r in pending)
        assert "12 of these games aren't analysed yet" in _texts(view)


class TestApplyState:
    def _interaction(self, owner_id, user_id, ephemeral=False):
        interaction = MagicMock()
        interaction.user.id = user_id
        interaction.response.defer = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        interaction.followup.send = AsyncMock()
        interaction.message.flags.ephemeral = ephemeral
        if owner_id is None:
            interaction.message.interaction_metadata = None
        else:
            interaction.message.interaction_metadata.user.id = owner_id
        return interaction

    @pytest.mark.asyncio
    async def test_author_updates_in_place(self):
        interaction = self._interaction(owner_id=1, user_id=1)
        with patch('trend_view.build_trend_message', AsyncMock(return_value=('view', ['f']))):
            await trend_view.apply_state(interaction, trend_view.TrendState(1))
        interaction.response.defer.assert_awaited_once_with()
        interaction.edit_original_response.assert_awaited_once_with(view='view', attachments=['f'])
        interaction.followup.send.assert_not_called()

    @pytest.mark.asyncio
    async def test_someone_else_gets_a_private_copy(self):
        interaction = self._interaction(owner_id=1, user_id=2)
        with patch('trend_view.build_trend_message', AsyncMock(return_value=('view', ['f']))):
            await trend_view.apply_state(interaction, trend_view.TrendState(1))
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        interaction.followup.send.assert_awaited_once_with(view='view', files=['f'], ephemeral=True)
        interaction.edit_original_response.assert_not_called()

    @pytest.mark.asyncio
    async def test_private_copy_and_authorless_message_update_in_place(self):
        for interaction in (self._interaction(owner_id=1, user_id=2, ephemeral=True),
                            self._interaction(owner_id=None, user_id=2)):
            with patch('trend_view.build_trend_message', AsyncMock(return_value=('v', []))):
                await trend_view.apply_state(interaction, trend_view.TrendState(1))
            interaction.edit_original_response.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_failure_is_reported_privately(self):
        interaction = self._interaction(owner_id=1, user_id=1)
        with patch('trend_view.build_trend_message', AsyncMock(side_effect=RuntimeError('x'))):
            await trend_view.apply_state(interaction, trend_view.TrendState(1))
        assert interaction.followup.send.call_args.kwargs['ephemeral'] is True

    @pytest.mark.asyncio
    async def test_control_callbacks_change_only_their_field(self):
        state = trend_view.TrendState(1)
        cases = [
            (trend_view.StatSelect(state), ['kd'], state._replace(stat='kd'), False),
            (trend_view.ModeSelect(state), ['unrated', 'competitive'],
             state._replace(modes=('competitive', 'unrated')), False),
            (trend_view.PlayerSelect(state), ['77'], state._replace(target_id=77), False),
            (trend_view.TrendButton(state, 'g', 'week'), None,
             state._replace(granularity='week'), False),
            (trend_view.TrendButton(state, 'r', 'all'), None, state._replace(range='all'), False),
            (trend_view.TrendButton(state, 'f', 'now'), None, state, True),
        ]
        for item, values, expected, forced in cases:
            interaction = MagicMock()
            interaction.data = {'values': values} if values else {}
            with patch('trend_view.apply_state', AsyncMock()) as apply:
                await item.callback(interaction)
            assert apply.call_args.args[1] == expected, type(item).__name__
            assert apply.call_args.kwargs.get('force_sync', False) is forced
