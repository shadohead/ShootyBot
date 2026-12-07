"""User-visible regressions for practice coverage and measured round analysis."""
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun import freeze_time

import insight_chart
import insight_view
import insights
import trends
from api_clients import APIResponse
from database import DatabaseManager
from valorant_client import ValorantClient
from tests.unit.test_henrik_efficiency import build_full_match
from tests.unit.test_insights import NOW, build, prepared, row, _texts, game_round
from tests.unit.test_trends import stored_entry


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(str(tmp_path / 'pipeline.db'))


@pytest.fixture
def client():
    return ValorantClient()


def response(data):
    return APIResponse(data={'data': data}, status_code=200)


@pytest.mark.asyncio
async def test_background_sync_ingests_practice_and_propagates_failure(client, db):
    from commands.trend_commands import TrendCommands
    account = {'puuid': 'p1', 'username': 'A', 'tag': 'B'}
    practice = build_full_match('dm', 'p1')
    practice['metadata']['mode_id'] = 'deathmatch'
    client.get = AsyncMock(side_effect=lambda endpoint, params, **kw: response(
        [practice] if params.get('mode') == 'deathmatch' else []))
    cog = MagicMock()
    with patch('valorant_client.database_manager', db), \
            patch('commands.trend_commands.database_manager') as tracked, \
            patch('commands.trend_commands.valorant_client', client), \
            patch('commands.trend_commands.asyncio.sleep', AsyncMock()):
        tracked.get_trend_tracked_accounts.return_value = [account]
        await TrendCommands.sync_tracked_players.coro(cog)
        assert [r['mode'] for r in db.get_trend_rows(['p1'])] == ['deathmatch']
        client._light_sync_at.clear()
        client.get = AsyncMock(return_value=APIResponse(data={}, status_code=503))
        assert await client.sync_light_matches(account, force=True) is None
        assert 'p1' not in client._light_sync_at


@pytest.mark.asyncio
async def test_reconciliation_finds_hole_after_known_page(client, db):
    account = {'puuid': 'p1'}
    client.LIGHT_SYNC_PAGE_SIZE = 1
    client.get = AsyncMock(side_effect=lambda endpoint, params, **kw: response(
        [] if 'mode' in params else {1: [stored_entry('known')],
                                   2: [stored_entry('hole')], 3: []}[params['page']]))
    _, light = client.light_row_from_stored_entry(stored_entry('known'))
    db.store_player_match_light_bulk([('p1', 'known', light)])
    with patch('valorant_client.database_manager', db):
        await client.sync_light_matches(account)
    assert db.get_known_light_match_ids('p1', ['hole']) == {'hole'}


@pytest.mark.asyncio
async def test_warmup_card_excludes_unknown_history():
    rows = [row(days_ago=i + 1, practice_covered=False) for i in range(8)]
    with freeze_time(NOW):
        view, files, _ = await build(insight_view.InsightState(1, 'warmup'), rows)
    text = _texts(view)
    assert '8 games excluded' in text and 'practice history' in text
    assert '8 cold' not in text and files == []


@pytest.mark.asyncio
async def test_warmup_card_retains_practice_before_cutoff():
    cutoff = NOW - timedelta(days=14)
    rows = []
    for i in range(4):
        target = cutoff + timedelta(minutes=10, days=i)
        rows += [row(started_at=target.isoformat(), practice_covered=True),
                 row('deathmatch', started_at=(target - timedelta(minutes=20)).isoformat())]
        rows.append(row(started_at=(target + timedelta(hours=5)).isoformat(),
                        practice_covered=True, won=0))
    rows.append(row(started_at=(cutoff - timedelta(minutes=1)).isoformat(),
                    practice_covered=True))
    with freeze_time(NOW), patch('insight_view.insight_chart.render_warmup', return_value=None) as render:
        view, _, _ = await build(insight_view.InsightState(1, 'warmup', '14d'), rows)
    assert render.called
    warmup = render.call_args.args[0]
    assert (warmup.warm_games, warmup.cold_games) == (4, 4)
    assert 'start-to-start' in _texts(view)


def test_warmup_eligible_counts_gate_each_metric():
    rows = []
    for i in range(8):
        rows.append(row(days_ago=i + 1, won=1 if i == 0 else None,
                        practice_covered=True, has_rich=int(i == 0), kast_rounds=15))
        if i < 4:
            rows.append(row('deathmatch', days_ago=i + 1.01))
    with patch('insights.WARMUP_STATS', ('win', 'kast', 'kd')):
        result = insights.warmup_effect(prepared(rows), 'competitive')
    metrics = {m.stat: m for m in result.metrics}
    assert (metrics['win'].warm_games, metrics['win'].cold_games) == (1, 0)
    assert (metrics['kast'].warm_games, metrics['kast'].cold_games) == (1, 0)
    assert (metrics['kd'].warm_games, metrics['kd'].cold_games) == (4, 4)
    assert insight_chart.render_warmup(result._replace(metrics=[metrics['win']]), 'T') is None


def test_missing_rounds_are_unavailable_in_storage_and_aggregate(client, db):
    match = build_full_match(player_puuid='p1')
    match['rounds'] = []
    with patch('valorant_client.database_manager', db):
        client.record_match_stats_for_players(match, ['p1'])
    (saved,) = db.get_trend_rows(['p1'])
    assert not saved['has_rich'] and not saved['has_sides']
    assert saved['kast_rounds'] is None and saved['rounds_survived'] is None
    assert trends.STATS['surv'].compute(trends.accumulate([saved])) is None
    assert trends.needs_analysis(saved)
    raw = client.build_match_stats_row(match, 'p1')
    measured = client.build_match_stats_row(build_full_match(player_puuid='p1'), 'p1')
    totals = client.aggregate_match_rows([raw, measured])
    assert totals['kast_percentage'] == 100
    assert totals['survival_rate'] == 100  # neither round contains the player's death
    assert totals['analysed_matches'] == 1


def test_survival_includes_kill_and_assist_rounds(client):
    match = build_full_match(player_puuid='p1')
    match['players']['all_players'][1]['puuid'] = 'p2'
    match['rounds'] = [game_round('Red', kills=[('p1', 'p2')]), game_round('Red')]
    match['rounds'][1]['player_stats'][1]['kill_events'] = [
        {'victim_puuid': 'other', 'assistants': [{'puuid': 'p1'}]}]
    result = client.build_match_stats_row(match, 'p1')
    assert result['rounds_survived'] == result['kast_rounds'] == 2
    assert client.aggregate_match_rows([result])['survival_rate'] == 100


@pytest.mark.parametrize('mode,expected', [('swiftplay', (1, 2)), ('spikerush', (None, None)),
                                         ('teamdeathmatch', (None, None))])
def test_mode_specific_pistols(client, mode, expected):
    match = build_full_match(player_puuid='p1')
    match['metadata'].update(mode_id=mode, rounds_played=5)
    match['rounds'] = [game_round('Blue')] * 4 + [game_round('Red')]
    result = client.build_match_stats_row(match, 'p1')
    assert (result['pistol_rounds_won'], result['pistol_rounds_played']) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('cached', [True, False])
async def test_old_analysis_reprocessed_with_or_without_raw_cache(client, db, cached):
    match = build_full_match(player_puuid='p1')
    old = client.build_match_stats_row(match, 'p1')
    old['extra'].update(analysis_version=0, analysis_valid=True)
    db.store_player_match_stats('p1', 'match-1', old)
    db.store_player_match_light_bulk([('p1', 'match-1', client.light_row_from_match(match, 'p1'))])
    if cached:
        db.store_match('match-1', match)
    client.get = AsyncMock(return_value=response(match))
    with patch('valorant_client.database_manager', db):
        (before,) = db.get_trend_rows(['p1'])
        assert trends.needs_analysis(before)
        assert not before['has_rich']
        assert client.schedule_rich_backfill([before])
        await client._rich_backfill_task
    (after,) = db.get_trend_rows(['p1'])
    assert after['has_rich'] and not after['has_sides']
    assert not trends.needs_analysis(after)  # no plant means unknown sides, not stale analysis
    assert client.get.await_count == (0 if cached else 1)


@pytest.mark.asyncio
async def test_practice_coverage_persists_and_excludes_gaps_and_old_games(client, db):
    account = {'puuid': 'p1'}
    client.get = AsyncMock(return_value=response([]))
    first = NOW - timedelta(hours=10)
    with patch('valorant_client.database_manager', db):
        with freeze_time(first):
            await client.sync_light_matches(account)
        assert db.get_practice_coverage('p1')['since'] == first.isoformat()
        client._light_sync_at.clear()
        with freeze_time(first + timedelta(hours=3)):
            await client.sync_light_matches(account)
        # A long offline gap starts a separate interval instead of certifying the gap.
        client._light_sync_at.clear()
        with freeze_time(NOW):
            await client.sync_light_matches(account)
    for mid, start in [('old', first - timedelta(days=1)),
                       ('lookback', first + timedelta(hours=1)),
                       ('covered', first + timedelta(hours=2)),
                       ('gap', first + timedelta(hours=5)), ('new', NOW)]:
        db.store_player_match_light_bulk([('p1', mid, row(started_at=start.isoformat()))])
    reopened = DatabaseManager(db.db_path)
    by_id = {r['match_id']: r['practice_covered'] for r in reopened.get_trend_rows(['p1'])}
    assert by_id == {'old': 0, 'lookback': 0, 'covered': 1, 'gap': 0, 'new': 0}


@pytest.mark.asyncio
async def test_practice_is_cadenced_and_partial_failure_does_not_certify_coverage(client, db):
    client.LIGHT_SYNC_MIN_INTERVAL = 0
    calls = []

    def get(endpoint, params, **kw):
        calls.append(params)
        return response([])

    client.get = AsyncMock(side_effect=get)
    with patch('valorant_client.database_manager', db), freeze_time(NOW):
        assert await client.sync_light_matches({'puuid': 'p1'}) == 0
        assert await client.sync_light_matches({'puuid': 'p1'}) == 0
    assert len([c for c in calls if 'mode' in c]) == 2
    assert len(calls) == 4  # two practice calls, one stored page per light sync
    client.get = AsyncMock(side_effect=lambda endpoint, params, **kw:
                           APIResponse(data={}, status_code=503)
                           if params.get('mode') == 'teamdeathmatch' else response([]))
    with patch('valorant_client.database_manager', db), freeze_time(NOW + timedelta(hours=3)):
        assert await client.sync_light_matches({'puuid': 'p1'}) is None
    assert db.get_practice_coverage('p1')['through'] == NOW.isoformat()


@pytest.mark.asyncio
async def test_saturated_recent_list_does_not_bridge_a_practice_gap(client, db):
    db.record_practice_coverage('p1', NOW - timedelta(hours=3), False)
    client.MATCH_LIST_MAX_SIZE = 1
    practice = build_full_match('dm', 'p1', int((NOW - timedelta(minutes=10)).timestamp()))
    practice['metadata']['mode_id'] = 'deathmatch'
    client.get = AsyncMock(return_value=response([practice]))
    with patch('valorant_client.database_manager', db), freeze_time(NOW):
        assert await client._ingest_practice_matches('', '', 'p1') == 2
    # The new interval starts at the oldest game the list proves, not before.
    assert db.get_practice_coverage('p1')['since'] == (NOW - timedelta(minutes=10)).isoformat()


@pytest.mark.asyncio
async def test_first_practice_sync_covers_the_history_it_returned(client, db):
    # Right after deploy, recent ranked games must not all read as unknown:
    # the returned practice lists prove coverage back to their oldest game.
    def practice(mode, minutes_ago):
        match = build_full_match(f'{mode}{minutes_ago}', 'p1',
                                 int((NOW - timedelta(minutes=minutes_ago)).timestamp()))
        match['metadata']['mode_id'] = mode
        return match

    lists = {'deathmatch': [practice('deathmatch', 60 * 24 * 3)],
             'teamdeathmatch': [practice('teamdeathmatch', 60 * 24 * 5)]}
    client.get = AsyncMock(side_effect=lambda endpoint, params, **kw:
                           response(lists[params['mode']]))
    with patch('valorant_client.database_manager', db), freeze_time(NOW):
        await client._ingest_practice_matches('', '', 'p1')
    # Both modes are known after the later of the two oldest games.
    assert db.get_practice_coverage('p1')['since'] == (NOW - timedelta(days=3)).isoformat()
    ranked = [('p1', 'r_in', row(started_at=(NOW - timedelta(days=2)).isoformat())),
              ('p1', 'r_out', row(started_at=(NOW - timedelta(days=4)).isoformat()))]
    db.store_player_match_light_bulk(ranked)
    by_id = {r['match_id']: r['practice_covered'] for r in db.get_trend_rows(['p1'])
             if r['match_id'].startswith('r_')}
    assert by_id == {'r_in': 1, 'r_out': 0}


@pytest.mark.asyncio
async def test_later_stored_page_failure_reports_sync_failure(client, db):
    client.LIGHT_SYNC_PAGE_SIZE = 1
    client.get = AsyncMock(side_effect=lambda endpoint, params, **kw:
                           APIResponse(data={}, status_code=503) if params.get('page') == 2
                           else response([stored_entry('m')] if 'page' in params else []))
    with patch('valorant_client.database_manager', db):
        assert await client.sync_light_matches({'puuid': 'p1'}) is None
    assert db.get_known_light_match_ids('p1', ['m']) == {'m'}
    assert 'p1' not in client._light_sync_at


def test_partial_round_payload_is_not_measured(client, db):
    match = build_full_match(player_puuid='p1')
    match['rounds'] = match['rounds'][:1]
    with patch('valorant_client.database_manager', db):
        client.record_match_stats_for_players(match, ['p1'])
    (saved,) = db.get_trend_rows(['p1'])
    assert saved['observed_rounds'] == 1
    assert not saved['has_rich'] and trends.needs_analysis(saved)


def test_missing_rounds_cannot_create_recap_highlights(client):
    from match_tracker import MatchTracker
    match = build_full_match(player_puuid='p1')
    match['metadata']['rounds_played'] = 20
    match['rounds'] = []
    match['players']['all_players'][0]['stats']['kills'] = 80
    member = MagicMock(id=1, display_name='Player')
    tracker = MatchTracker(MagicMock())
    candidates = []
    with patch('match_tracker.valorant_client', client):
        tracker._add_advanced_candidates(candidates, match, [
            {'member': member, 'account': {'puuid': 'p1'},
             'player_data': match['players']['all_players'][0]}])
    assert candidates == []


def test_recap_scoreboard_displays_missing_round_stats_as_unavailable(client):
    import match_stats_display
    match = build_full_match(player_puuid='p1')
    match['rounds'] = []
    with patch('match_stats_display.valorant_client', client):
        display = match_stats_display.player_display_stats(
            match, match['players']['all_players'][0], 'p1')
        assert display['kast'] is None and display['mk'] is None
        text = match_stats_display.build_advanced_scoreboard(match)
    assert 'KAST' in text and '-' in text and 'None' not in text
    from match_tracker import MatchTracker
    _, squad = MatchTracker._build_squad_field(match, [
        {'member': MagicMock(id=1, display_name='Player'), 'account': {'puuid': 'p1'},
         'player_data': match['players']['all_players'][0]}], {})
    assert 'FK' not in squad and '3/1/0' in squad


@pytest.mark.asyncio
async def test_backfill_skips_unavailable_round_payload_on_following_batch(client, db):
    match = build_full_match('unavailable', 'p1')
    match['rounds'] = []
    client.get_match_details = AsyncMock(return_value=match)
    candidates = [{'match_id': 'unavailable', 'puuid': 'p1'}]
    with patch('valorant_client.database_manager', db):
        assert client.schedule_rich_backfill(candidates)
        await client._rich_backfill_task
        assert not client.schedule_rich_backfill(candidates)


@pytest.mark.asyncio
async def test_warmup_card_counts_decided_games_without_claiming_a_win_effect():
    rows = []
    for i in range(8):
        rows.append(row(days_ago=i + 1, practice_covered=True,
                        won=1 if i in (0, 4) else None))
        if i < 4:
            rows.append(row('deathmatch', days_ago=i + 1.01))
    with freeze_time(NOW), patch('insight_view.insight_chart.render_warmup', return_value=None) as render:
        view, _, _ = await build(insight_view.InsightState(1, 'warmup'), rows)
    text = _texts(view)
    assert '**Win rate**: 1 warm / 1 no warm-up eligible games; need 4' in text
    assert 'makes little difference' not in text and 'win more often' not in text
    assert render.call_args.args[1] == 'Observed stats with and without a recorded warm-up'
