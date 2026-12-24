import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
from random import Random
from threading import Event, get_ident
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
import pytz
from freezegun import freeze_time

import bot
import chart_runtime
import insight_view
import insights
import trend_view
import trends
from api_clients import APIResponse
from database import DatabaseManager
from match_card import Panel
from tests.unit.test_henrik_efficiency import build_full_match
from tests.unit.test_trends import stored_entry
from valorant_client import ValorantClient


NOW = datetime(2026, 11, 15, 18, tzinfo=timezone.utc)
PLAYER = 'player-1'
MATCH = 'match-1'


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(str(tmp_path / 'trends.db'))


def light(start=NOW, kills=20):
    return {'mode': 'competitive', 'started_at': start.isoformat(), 'kills': kills,
            'deaths': 10, 'headshots': 10, 'bodyshots': 30, 'rounds_played': 20, 'won': 1}


@pytest.mark.asyncio
async def test_concurrent_render_jobs_use_one_worker():
    entered, release = Event(), Event()
    order = []

    def draw(index):
        order.append(('start', index))
        if index == 0:
            entered.set()
            assert release.wait(5)
        order.append(('finish', index))
        return get_ident()

    first = asyncio.create_task(chart_runtime.render(draw, 0))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        others = asyncio.gather(*(chart_runtime.render(draw, i) for i in range(1, 6)))
        await asyncio.sleep(0)
    finally:
        release.set()
    worker_ids = [await first, *await others]
    assert len(set(worker_ids)) == 1
    assert worker_ids[0] != get_ident()
    assert order == [(stage, i) for i in range(6) for stage in ('start', 'finish')]


def test_warm_up_says_whether_charts_can_be_drawn():
    try:
        import matplotlib  # noqa: F401
        available = True
    except ImportError:
        available = False
    assert chart_runtime.warm_up() is available


@pytest.mark.asyncio
@pytest.mark.parametrize('broken', [False, True])
async def test_setup_awaits_chart_warmup_and_survives_failure(monkeypatch, broken):
    app = bot.ShootyBot()
    monkeypatch.setattr(app, 'load_cogs', AsyncMock())
    workers = []

    def warm():
        workers.append(get_ident())
        if broken:
            raise ImportError('matplotlib unavailable')

    monkeypatch.setattr(bot, 'warm_up_charts', warm)
    await app.setup_hook()
    assert len(workers) == 1 and workers[0] != get_ident()


@pytest.mark.asyncio
@pytest.mark.parametrize('max_entries, max_bytes', [(2, 100), (100, 6)])
async def test_png_cache_deduplicates_and_evicts_lru(monkeypatch, max_entries, max_bytes):
    monkeypatch.setattr(chart_runtime, '_MAX_CHARTS', max_entries)
    monkeypatch.setattr(chart_runtime, '_MAX_CHART_BYTES', max_bytes)
    monkeypatch.setattr(chart_runtime, '_pngs', chart_runtime.OrderedDict())
    monkeypatch.setattr(chart_runtime, '_png_bytes', 0)
    draw = MagicMock(side_effect=lambda: BytesIO(b'png'))

    first, second = await asyncio.gather(*(chart_runtime.render_cached('a', draw) for _ in range(2)))
    draw.assert_called_once()
    first.close()
    assert second.read() == b'png'
    await chart_runtime.render_cached('b', draw)
    await chart_runtime.render_cached('a', draw)
    await chart_runtime.render_cached('c', draw)
    await chart_runtime.render_cached('a', draw)
    assert draw.call_count == 3
    await chart_runtime.render_cached('b', draw)
    assert draw.call_count == 4


@pytest.mark.asyncio
async def test_a_card_in_panels_is_kept_as_one(monkeypatch):
    monkeypatch.setattr(chart_runtime, '_MAX_CHART_BYTES', 9)
    monkeypatch.setattr(chart_runtime, '_pngs', chart_runtime.OrderedDict())
    monkeypatch.setattr(chart_runtime, '_png_bytes', 0)
    cut = [Panel(b'one', range(1)), Panel(b'two', range(1, 3))]
    draw = MagicMock(side_effect=lambda: list(cut))
    first = await chart_runtime.render_cached('a', draw)
    assert first == cut and chart_runtime._png_bytes == 6
    first.clear()                                   # whoever got it can do what they like
    assert await chart_runtime.render_cached('a', draw) == cut
    draw.assert_called_once()
    await chart_runtime.render_cached('b', MagicMock(return_value=BytesIO(b'four')))
    assert list(chart_runtime._pngs) == ['b'] and chart_runtime._png_bytes == 4


@pytest.mark.asyncio
async def test_png_cache_retries_failed_renders():
    key = object()
    draw = MagicMock(side_effect=[RuntimeError(), None, BytesIO(b'png')])
    with pytest.raises(RuntimeError):
        await chart_runtime.render_cached(key, draw)
    assert await chart_runtime.render_cached(key, draw) is None
    with await chart_runtime.render_cached(key, draw) as chart:
        assert chart.read() == b'png'
    with await chart_runtime.render_cached(key, draw) as chart:
        assert chart.read() == b'png'
    assert draw.call_count == 3


def test_row_cache_returns_fresh_lists_and_keeps_since_and_order(db):
    db.store_player_match_light_bulk([
        ('b', 'new', light(NOW)), ('a', 'old', light(NOW - timedelta(days=1))),
        ('a', 'tied', light(NOW)),
    ])
    snapshot = db.get_trend_rows(['b', 'a', 'b'])
    assert [r['match_id'] for r in snapshot] == ['old', 'tied', 'new']
    immutable = snapshot.pop()
    with pytest.raises(TypeError):
        immutable['kills'] = 0
    with patch.object(db, '_get_connection', side_effect=AssertionError('cache miss')):
        cached = db.get_trend_rows(['b', 'a'], since=NOW.isoformat())
    assert [r['match_id'] for r in cached] == ['tied', 'new']
    assert cached[-1] is immutable
    assert cached.generations == snapshot.generations
    assert [r['match_id'] for r in trends.filter_rows(
        snapshot, ['competitive'], 'all', NOW
    )] == ['old', 'tied']
    assert [r['match_id'] for r in trends.filter_rows(
        cached, ['competitive'], 'all', NOW
    )] == ['tied', 'new']


def test_row_cache_keeps_only_the_most_recent_accounts(db):
    players = [str(i) for i in range(db._MAX_TREND_PLAYERS + 1)]
    db.store_player_match_light_bulk([(p, p, light()) for p in players])
    snapshots = [db.get_trend_rows([p]) for p in players[:-1]]
    db.get_trend_rows(players[:1])
    db.get_trend_rows(players[-1:])
    assert len(db._trend_cache) == db._MAX_TREND_PLAYERS
    assert db.get_trend_rows(players[:1])[0] is snapshots[0][0]
    assert db.get_trend_rows(players[1:2]).generations != snapshots[1].generations


@pytest.mark.parametrize('write', ['light', 'single rich', 'bulk rich'])
def test_committed_writes_refresh_only_affected_accounts(db, write):
    db.store_player_match_light_bulk([(p, MATCH, light()) for p in (PLAYER, 'other')])
    db.store_player_match_stats_bulk([(PLAYER, MATCH, {'kast_rounds': 5, 'extra': {'analysis_version': trends.ANALYSIS_VERSION,
                                              'analysis_valid': True}})])
    before = db.get_trend_rows([PLAYER])
    other = db.get_trend_rows(['other'])
    rich = {'kast_rounds': 15, 'extra': {'atk_rounds': 10, 'analysis_version': trends.ANALYSIS_VERSION,
                                                 'analysis_valid': True, 'sides_analysed': True}}
    if write == 'light':
        assert db.store_player_match_light_bulk([(PLAYER, MATCH, light(kills=42))]) == 1
    elif write == 'single rich':
        assert db.store_player_match_stats_bulk([(PLAYER, MATCH, rich)])
    else:
        assert db.store_player_match_stats_bulk([(PLAYER, MATCH, rich)]) == 1

    after = db.get_trend_rows([PLAYER])
    assert after.generations != before.generations
    if write == 'light':
        assert (before[0]['kills'], after[0]['kills']) == (20, 42)
    else:
        assert (before[0]['kast_rounds'], after[0]['kast_rounds']) == (5, 15)
        assert after[0]['atk_rounds'] == 10
    assert db.get_trend_rows(['other'])[0] is other[0]


def test_skipped_and_rolled_back_writes_preserve_cached_rows(db):
    db.store_player_match_light_bulk([(PLAYER, MATCH, light())])
    before = db.get_trend_rows([PLAYER])
    assert db.store_player_match_light_bulk([(PLAYER, MATCH, {})]) == 0
    assert db.store_player_match_stats_bulk([(PLAYER, MATCH, {}), (None, MATCH, {})]) == 0
    after = db.get_trend_rows([PLAYER])
    assert after.generations == before.generations
    assert after[0] is before[0] and not after[0]['has_rich']


@pytest.mark.asyncio
async def test_the_backfill_refreshes_previously_cached_light_history(db, monkeypatch):
    db.store_player_match_light_bulk([(PLAYER, MATCH, light())])
    before = db.get_trend_rows([PLAYER])
    monkeypatch.setattr('valorant_client.database_manager', db)
    monkeypatch.setattr('valorant_client.HENRIK_API_KEY', '')
    client = ValorantClient()
    match = build_full_match()
    client.fetch_match = AsyncMock(return_value=match)
    monkeypatch.setattr('match_backfill.database_manager', db)
    client.schedule_rich_backfill(before)
    await client.backfill._task
    after = db.get_trend_rows([PLAYER])
    assert not before[0]['has_rich'] and after[0]['has_rich']
    assert after.generations != before.generations


@pytest.mark.asyncio
@pytest.mark.parametrize('force', [False, True])
async def test_light_sync_refreshes_cached_history(db, monkeypatch, force):
    before = db.get_trend_rows([PLAYER])
    monkeypatch.setattr('valorant_client.database_manager', db)
    client = ValorantClient()
    practice = build_full_match()
    practice['metadata']['mode_id'] = 'deathmatch'

    async def get(endpoint, params, **kwargs):
        if '/stored-matches/' in endpoint:
            data = [] if force else [stored_entry(MATCH)]
        else:
            data = [practice] if params['mode'] == 'deathmatch' else []
        return APIResponse(data={'data': data}, status_code=200)

    monkeypatch.setattr(client, 'get', get)
    assert await client.sync_light_matches({'puuid': PLAYER}, force=force) == 1
    after = db.get_trend_rows([PLAYER])
    assert not before and after.generations != before.generations
    assert [(r['match_id'], r['mode']) for r in after] == [
        (MATCH, 'deathmatch' if force else 'competitive')]


def test_unlinking_does_not_delete_trend_history(db):
    assert db.link_valorant_account(1, 'Player', 'NA1', PLAYER)
    db.store_player_match_light_bulk([(PLAYER, MATCH, light())])
    db.store_player_match_stats_bulk([(PLAYER, MATCH, {'kast_rounds': 5, 'extra': {'analysis_version': trends.ANALYSIS_VERSION,
                                              'analysis_valid': True}})])
    before = db.get_trend_rows([PLAYER])

    assert db.remove_valorant_account(1, 'Player', 'NA1')
    assert db.get_trend_tracked_accounts() == []

    after = db.get_trend_rows([PLAYER])
    assert after.generations == before.generations
    assert after[0] is before[0] and after[0]['kast_rounds'] == 5


@pytest.mark.parametrize('tz', [pytz.timezone('US/Pacific'), ZoneInfo('America/Los_Angeles')])
def test_filter_matches_legacy_with_offsets_dst_ties_and_invalid_dates(db, tz):
    random = Random(26)
    cutoff = NOW - timedelta(days=14)
    times = [cutoff + timedelta(minutes=random.randrange(-180, 180)) for _ in range(80)]
    times.extend([cutoff, cutoff, 'invalid', '2026-11-01T01:30:00-07:00',
                  '2026-11-01T01:30:00-08:00', '2026-11-04T01:30:00Z',
                  '2026-11-04T01:30:00', '2026-11-04T01:30:00+01:00'])
    db.store_player_match_light_bulk([
        (PLAYER, str(i), {'started_at': str(t), 'mode': random.choice(trends.DEFAULT_MODES)})
        for i, t in enumerate(times)
    ])
    cached = db.get_trend_rows([PLAYER])
    rows = [{k: v for k, v in r.items() if k != '_started_at_utc'} for r in cached]
    modes = ['competitive', 'deathmatch']
    for rng in ('14d', 'all'):
        lower = NOW.astimezone(tz) - timedelta(days=14) if rng == '14d' else None
        expected = []
        for row in rows:
            start = trends.parse_started_at(row['started_at'], tz)
            if row['mode'] in modes and start is not None and (lower is None or start >= lower):
                expected.append(dict(row, _dt=start))
        expected.sort(key=lambda r: r['_dt'])
        assert trends.filter_rows(rows, modes, rng, NOW, tz) == expected
        with patch('trends.parse_started_at', side_effect=AssertionError('reparsed cached row')):
            assert trends.filter_rows(cached, modes, rng, NOW, tz) == expected


def test_warmup_bisect_matches_pairwise_scan_on_random_games():
    random = Random(42)
    tz = pytz.timezone('US/Pacific')
    for _ in range(20):
        rows = [dict(light(kills=random.randrange(5, 35)),
                     _dt=(NOW - timedelta(days=14, minutes=30 * random.randrange(180))).astimezone(tz),
                     mode=random.choice(trends.DEFAULT_MODES), won=random.choice([0, 1, None]),
                     practice_covered=True)
                for _ in range(120)]
        practice = [r['_dt'] for r in rows if r['mode'] in insights.WARMUP_MODES]
        warm, cold = [], []
        for r in rows:
            if r['mode'] == 'competitive':
                start = r['_dt']
                warmed = any(start - insights.WARMUP_WINDOW <= p < start for p in practice)
                (warm if warmed else cold).append(r)
        expected = [insights.WarmupMetric(key, insights.pooled(trends.STATS[key], warm),
                                          insights.pooled(trends.STATS[key], cold),
                                          sum(insights.game_value(trends.STATS[key], r) is not None for r in warm),
                                          sum(insights.game_value(trends.STATS[key], r) is not None for r in cold))
                    for key in insights.WARMUP_STATS]
        assert insights.warmup_effect(rows, 'competitive') == insights.Warmup(len(warm), len(cold), expected, 0)


def test_win_factors_and_same_game_link_compute_one_total_per_game():
    rows = [dict(light(kills=10 + i), won=i % 2) for i in range(20)]
    with patch('insights.accumulate', wraps=trends.accumulate) as accumulate:
        factors = insights.win_factors(rows, ('kd', 'kda', 'kills'))
        assert len(factors) == 3
        assert sum(len(c.args[0]) == 1 for c in accumulate.call_args_list) == len(rows)
        assert accumulate.call_count == len(rows) + 2
        accumulate.reset_mock()
        rel = insights.relationship(rows, 'kd', 'competitive', 'kills', 'competitive')
        assert rel.points == [(r['kills'] / r['deaths'], r['kills']) for r in rows]
        assert accumulate.call_count == len(rows)


def test_win_factors_pool_only_games_that_have_the_stat():
    rows = [dict(light(kills=i + 10), won=won, deaths=i,
                 headshots=i + (10 if won else 5), bodyshots=20)
            for won in (0, 1) for i in range(8)]
    factors = {f.stat: f for f in insights.win_factors(rows, ('hs', 'kd', 'kills'))}
    for key, factor in factors.items():
        stat = trends.STATS[key]
        # Pools take games carrying the stat's inputs, including a deathless
        # game whose own K/D is undefined (its kills still pool).
        wins, losses = [[r for r in rows if r['won'] == won
                         and trends.row_contributes(key, r)] for won in (1, 0)]
        assert (factor.wins, factor.losses) == (len(wins), len(losses))
        assert factor.in_wins == insights.pooled(stat, wins)
        assert factor.in_losses == insights.pooled(stat, losses)


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['trend', 'insight'])
async def test_card_png_cache_tracks_state_writes_and_intra_day_cutoffs(db, monkeypatch, kind):
    db.store_player_match_light_bulk([
        (PLAYER, 'edge', light(NOW - timedelta(days=14))),
        (PLAYER, MATCH, light()),
    ])
    client = MagicMock()
    client.get_user.return_value = None
    api = MagicMock()
    api.get_all_linked_accounts.return_value = [{'puuid': PLAYER}]
    monkeypatch.setattr(trend_view, 'valorant_client', api)
    monkeypatch.setattr(trend_view, 'database_manager', db)
    draw = MagicMock(side_effect=lambda *args, **kwargs: BytesIO(b'png'))
    if kind == 'trend':
        build, state = trend_view.build_trend_message, trend_view.TrendState(1, range='14d')
        monkeypatch.setattr(trend_view, 'render_trend_chart', draw)
    else:
        build = insight_view.build_insight_message
        state = insight_view.InsightState(1, 'split', '14d')
        monkeypatch.setattr(insight_view.insight_chart, 'render_breakdown', draw)

    async def file_for(state):
        _, (file,) = await build(state, None, client, sync=False)
        return file

    with freeze_time(NOW) as clock:
        first, second = await file_for(state), await file_for(state)
        draw.assert_called_once()
        first.close()
        assert second.fp.read() == b'png'
        second.close()
        (await file_for(state._replace(stat='kd'))).close()
        assert draw.call_count == 2
        db.store_player_match_light_bulk([(PLAYER, MATCH, light(kills=40))])
        (await file_for(state)).close()
        assert draw.call_count == 3
        clock.tick(timedelta(seconds=1))
        (await file_for(state)).close()
        assert draw.call_count == 4
