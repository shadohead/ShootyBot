"""The background analysis of past games, against a stand-in for Henrik that
sees every request, over simulated hours and weeks."""

import asyncio
import copy
import sqlite3
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

import match_backfill
import match_failures
import replay_store
import trends
from api_clients import RATE_RESERVE
from database import DatabaseManager
from tests.unit.test_henrik_efficiency import build_full_match
from tests.unit.virtual_time import VirtualTime
from valorant_client import ValorantClient

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
CLOCKED = ('api_clients', 'match_failures')


class FakeHenrik:
    """Stands in for the client's HTTP session. ``answers`` maps a match id to
    its payload, or to the status to fail with; anything else is a 404."""
    closed = False

    def __init__(self, clock, answers=None, limit=30):
        self.clock, self.limit = clock, limit
        self.answers = {} if answers is None else answers
        self.down = False
        self.asked = []             # (time, match id) of every request
        self.remaining_seen = []    # what each request left of the minute

    def request(self, method, url, params=None, json=None):
        match_id = url.rsplit('/', 1)[1]
        self.asked.append((self.clock.now, match_id))
        minute = int(self.clock.seconds // 60)
        used = sum(1 for t, _ in self.asked
                   if (t - self.clock.start).total_seconds() // 60 == minute)
        self.remaining_seen.append(self.limit - used)
        answer = 503 if self.down else self.answers.get(match_id, 404)
        status, body = (200, {'data': copy.deepcopy(answer)}) if isinstance(answer, dict) \
            else (answer, {})
        return _Response(status, body, {
            'content-type': 'application/json', 'x-ratelimit-limit': str(self.limit),
            'x-ratelimit-remaining': str(self.limit - used),
            'x-ratelimit-reset': str(60 - int(self.clock.seconds) % 60)})

    @property
    def match_ids(self):
        return [match_id for _, match_id in self.asked]


class _Response:
    request_info, history = None, ()

    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, headers

    async def json(self):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def db(tmp_path):
    db = DatabaseManager(str(tmp_path / 'test.db'))
    db.link_valorant_account(1, 'Ana', 'one', 'ana')
    db.link_valorant_account(1, 'AnaAlt', 'one', 'ana-alt')
    db.link_valorant_account(2, 'Bo', 'two', 'bo')
    return db


@pytest.fixture
def clock():
    return VirtualTime(START)


@pytest.fixture
def world(db, clock):
    """Everything wired to the test database and the stand-in for Henrik."""
    with patch('valorant_client.database_manager', db), \
            patch('match_backfill.database_manager', db):
        yield World(db, clock)


class World:
    def __init__(self, db, clock):
        self.db, self.clock = db, clock
        self.henrik = FakeHenrik(clock)
        self.playing = False
        self.restart()

    def restart(self):
        with patch('valorant_client.HENRIK_API_KEY', 'test-key'):
            self.client = ValorantClient()
        self.client._session = self.henrik

    def play(self, match_id, *puuids, days_ago=1.0, mode='competitive', answer=None):
        """A game the scoreboard history knows, and what Henrik says of it."""
        start = START - timedelta(days=days_ago)
        match = build_full_match(match_id, puuids[0], int(start.timestamp()))
        match['metadata'].update(mode=mode, mode_id=mode, queue=mode)
        for puuid in puuids[1:]:
            player = dict(match['players']['all_players'][0], puuid=puuid)
            match['players']['all_players'].append(player)
            for played in match['rounds']:
                played['player_stats'].append(
                    dict(played['player_stats'][0], player_puuid=puuid, kills=0, kill_events=[]))
        self.db.store_player_match_light_bulk(
            [(p, match_id, self.client.light_row_from_match(match, p)) for p in puuids])
        self.henrik.answers[match_id] = match if answer is None else answer

    def run(self, *steps):
        """Let the background work for the given hours, with functions to call
        in between."""
        async def script():
            self.client.backfill.start(busy=lambda: self.playing)
            for step in steps:
                if callable(step):
                    step()
                else:
                    await asyncio.sleep(step * 3600)
            self.client.backfill.stop()
        return self.clock.run(script(), *CLOCKED)

    def analysed(self, *puuids):
        return {r['match_id'] for r in self.db.get_trend_rows(list(puuids)) if r['has_rich']}


async def test_fills_everyones_history_newest_first_with_one_request_a_match(world):
    world.play('solo-old', 'ana', days_ago=9)
    world.play('together', 'ana', 'bo', days_ago=5)
    world.play('alt', 'ana-alt', days_ago=3)
    world.play('aim practice', 'ana', days_ago=2, mode='deathmatch')
    world.play('newest', 'bo', days_ago=1)
    await world.run(1)
    assert world.henrik.match_ids == ['newest', 'alt', 'together', 'solo-old']
    assert world.analysed('ana', 'ana-alt') == {'alt', 'together', 'solo-old'}
    assert world.analysed('bo') == {'newest', 'together'}


async def test_games_played_later_are_picked_up_too(world):
    world.play('first', 'ana', days_ago=2)
    await world.run(1, lambda: world.play('second', 'ana', days_ago=1), 1)
    assert world.henrik.match_ids == ['first', 'second']


async def test_nothing_is_fetched_while_a_stack_plays(world):
    for i in range(10):
        world.play(f'm{i}', 'ana', days_ago=i + 1)
    started = []

    def play():
        world.playing = True
        started.append(world.clock.now)

    def stop():
        world.playing = False
        started.append(world.clock.now)
    await world.run(0.05, play, 3, stop, 1)
    during = [m for t, m in world.henrik.asked if started[0] < t < started[1]]
    before = [m for t, m in world.henrik.asked if t <= started[0]]
    assert before and not during
    assert len(world.analysed('ana')) == 10


async def test_old_payloads_neither_fill_the_cache_nor_wear_it_out(world):
    recent = build_full_match('recent', 'ana', int(START.timestamp()))
    world.play('recent', 'ana', days_ago=0.5)
    world.db.store_match('recent', recent)
    for i in range(3):
        world.play(f'old{i}', 'ana', days_ago=10 + i)

    def cached():
        conn = world.db._get_connection()
        try:
            return [tuple(r) for r in conn.execute(
                'SELECT match_id, last_accessed FROM henrik_matches')]
        finally:
            conn.close()
    before = cached()
    await world.run(1)
    assert len(world.analysed('ana')) == 4
    assert 'recent' not in world.henrik.match_ids       # the cached copy was used
    assert cached() == before and len(before) == 1


async def test_old_replays_do_not_push_out_newer_ones(world):
    world.play('older', 'ana', days_ago=30)
    with patch('replay_store.MAX_REPLAYS', 2), patch('replay_store.build', return_value={}):
        for i in range(2):
            newer = build_full_match(f'new{i}', 'ana', int(START.timestamp()) + i)
            replay_store.record(world.db, f'new{i}', newer)
        await world.run(1)
        kept = [i for i in ('older', 'new0', 'new1') if replay_store.is_current(world.db, i)]
    assert world.analysed('ana') == {'older'} and kept == ['new0', 'new1']


async def test_a_match_henrik_does_not_have_is_let_go_and_stays_let_go(world):
    world.play('gone', 'ana', days_ago=2, answer=404)
    world.play('no rounds', 'ana', days_ago=3)
    world.henrik.answers['no rounds']['rounds'] = []
    world.play('fine', 'ana', days_ago=4)

    for days in (0, 6, 2, 6, 2, 30, 300):
        world.clock.now += timedelta(days=days)
        await world.run(1)
        world.restart()             # the bot restarts; nothing is forgotten
    asked = Counter(world.henrik.match_ids)
    assert asked == {'gone': 3, 'no rounds': 3, 'fine': 1}
    times = [t for t, m in world.henrik.asked if m == 'gone']
    assert all(b - a >= timedelta(days=7) for a, b in zip(times, times[1:]))
    assert match_failures.MAX_ATTEMPTS == 3


async def test_an_outage_is_waited_out_and_blames_no_match(world):
    for i in range(6):
        world.play(f'm{i}', 'ana', days_ago=i + 1)
    world.henrik.down = True

    def recover():
        assert not match_failures.blocked(world.db)
        # Backing off: a handful of tries (three requests each) in half a day.
        assert len(world.henrik.asked) < 3 * 20
        world.henrik.down = False
    await world.run(12, recover, 3)
    assert len(world.analysed('ana')) == 6
    assert not match_failures.blocked(world.db)


async def test_a_match_that_always_errors_does_not_hold_up_the_rest(world):
    world.play('broken', 'ana', days_ago=1, answer=500)
    for i in range(5):
        world.play(f'm{i}', 'ana', days_ago=i + 2)
    await world.run(1)
    assert len(world.analysed('ana')) == 5
    await world.run(24)
    assert match_failures.blocked(world.db, world.clock.now) == {'broken'}
    # Six tries of three requests, then peace.
    assert Counter(world.henrik.match_ids)['broken'] <= 3 * (match_backfill.MAX_SILENT + 1)


async def test_the_reserve_is_never_touched(world):
    """Now and then something else uses most of the minute's requests."""
    for i in range(30):
        world.play(f'm{i}', 'ana', days_ago=i + 1)

    async def others():
        while True:
            for _ in range(25):
                await world.client.get('v1/other/x', use_cache=False)
            await asyncio.sleep(170)

    async def both():
        rest = asyncio.ensure_future(others())
        world.client.backfill.start(busy=lambda: False)
        await asyncio.sleep(3 * 3600)
        world.client.backfill.stop()
        rest.cancel()
    await world.clock.run(both(), *CLOCKED)
    assert len(world.analysed('ana')) == 30
    left = [r for r, m in zip(world.henrik.remaining_seen, world.henrik.match_ids) if m != 'x']
    assert min(left) >= RATE_RESERVE > min(world.henrik.remaining_seen)


async def test_a_card_gets_its_games_first_and_right_away(world):
    for i in range(20):
        world.play(f'm{i}', 'ana', days_ago=i + 1)
    world.play('unrated', 'bo', days_ago=40, mode='unrated')
    asked = []

    def open_card():
        asked.append(world.clock.now)
        rows = world.db.get_trend_rows(['bo'])
        world.client.schedule_rich_backfill(rows)
        world.client.schedule_rich_backfill(rows)       # opened twice
    await world.run(0.05, open_card, 0.05)
    (when,) = [t for t, m in world.henrik.asked if m == 'unrated']
    assert (when - asked[0]).total_seconds() < 1
    assert world.analysed('bo') == {'unrated'}


async def test_a_card_opened_while_a_match_is_being_analysed_does_not_wait(world):
    world.play('old', 'ana', days_ago=2)
    world.play('unrated', 'bo', days_ago=40, mode='unrated')
    analyse = world.client.analyse_match

    async def busy_with(match_id, puuids):
        if match_id == 'old':
            world.client.schedule_rich_backfill(world.db.get_trend_rows(['bo']))
        return await analyse(match_id, puuids)
    world.client.analyse_match = busy_with
    await world.run(1)
    (first, _), (second, match_id) = world.henrik.asked
    assert match_id == 'unrated' and (second - first).total_seconds() < 1


async def test_a_card_works_without_the_background_job(world):
    """TRENDS_SYNC_INTERVAL_HOURS=0 turns the job off, not the cards."""
    for i in range(8):
        world.play(f'm{i}', 'ana', days_ago=i + 1)

    async def open_card():
        world.client.schedule_rich_backfill(
            [r for r in world.db.get_trend_rows(['ana']) if trends.needs_analysis(r)])
        await world.client.backfill._task
    await world.clock.run(open_card(), *CLOCKED)
    assert world.henrik.match_ids == [f'm{i}' for i in range(match_backfill.ASKED_MATCHES)]
    await world.clock.run(open_card(), *CLOCKED)
    assert len(world.analysed('ana')) == 8 and len(world.henrik.asked) == 8


async def test_without_a_key_nothing_starts(world):
    world.play('m', 'ana')
    with patch('valorant_client.HENRIK_API_KEY', ''):
        world.client = ValorantClient()
    world.client._session = world.henrik
    await world.run(1)
    assert world.henrik.asked == []


async def test_the_job_starts_and_stops_with_the_trends_commands():
    from commands.trend_commands import TrendCommands
    bot = MagicMock()
    bot.is_ready.return_value, bot.count_active_sessions.return_value = True, 0
    with ExitStack() as stack:
        client = stack.enter_context(patch('commands.trend_commands.valorant_client'))
        stack.enter_context(patch.object(TrendCommands.sync_tracked_players, 'start'))
        cog = TrendCommands(bot)
        await cog.cog_load()
        busy = client.backfill.start.call_args.kwargs['busy']
        assert busy() is False
        bot.count_active_sessions.return_value = 1
        assert busy() is True
        bot.count_active_sessions.return_value = 0
        bot.is_ready.return_value = False       # sessions are not known yet
        assert busy() is True
        await cog.cog_unload()
        client.backfill.stop.assert_called_once()


# ---------------------------------------------------------------------------
# How much history a player has
# ---------------------------------------------------------------------------

def test_progress_counts_the_newest_games_that_can_be_analysed(world, db):
    for i in range(6):
        world.play(f'm{i}', 'ana' if i % 2 else 'ana-alt', days_ago=i + 1)
    world.play('practice', 'ana', days_ago=0.1, mode='deathmatch')
    for i in (0, 3):
        world.client.record_match_stats_for_players(
            world.henrik.answers[f'm{i}'], ['ana', 'ana-alt'])
    everything = ['ana', 'ana-alt']
    assert db.get_analysis_progress(everything) == (2, 4)
    assert db.get_analysis_progress(everything, limit=3) == (1, 2)
    match_failures.record(db, 'm1')     # gone: an older game takes its place
    assert db.get_analysis_progress(everything, limit=3) == (2, 1)
    assert db.get_analysis_progress(everything) == (2, 3)
    assert db.get_analysis_progress(['bo']) == (0, 0)


def test_the_queue_stops_at_the_limit_per_player_not_per_account(world, db):
    for i in range(6):
        world.play(f'a{i}', 'ana' if i % 2 else 'ana-alt', days_ago=2 * i + 1)
        world.play(f'b{i}', 'bo', days_ago=2 * i + 2)
    assert db.get_matches_to_analyse(limit=2) == ['a0', 'b0', 'a1', 'b1']


def test_the_sites_old_list_of_failures_is_kept(tmp_path):
    db = DatabaseManager(str(tmp_path / 'test.db'))
    conn = db._get_connection()
    conn.execute('ALTER TABLE match_failures RENAME TO site_fetch_failures')
    conn.execute("INSERT INTO site_fetch_failures VALUES ('gone', 3, '2020-01-01T00:00:00+00:00')")
    conn.commit()
    conn.close()
    again = DatabaseManager(str(tmp_path / 'test.db'))
    assert match_failures.blocked(again) == {'gone'}


# ---------------------------------------------------------------------------
# Rounds nobody played
# ---------------------------------------------------------------------------

def surrendered(match_id='surrender', puuid='ana', made_up=3):
    match = build_full_match(match_id, puuid, int(START.timestamp()))
    match['metadata']['rounds_played'] += made_up
    match['rounds'] += [{'winning_team': 'Red', 'end_type': 'Surrendered',
                         'player_stats': [{'player_puuid': puuid, 'kills': 0, 'kill_events': [],
                                           'economy': {'loadout_value': 0}}]}
                        for _ in range(made_up)]
    return match


async def test_rounds_made_up_after_a_surrender_are_not_counted(world, db):
    world.play('surrender', 'ana', answer=surrendered())
    db.store_match('cached', surrendered('cached'))
    await world.run(0.1)
    fetched = await world.client.fetch_match('surrender')
    for match in (fetched, db.get_stored_match('cached')):
        assert match['metadata']['rounds_played'] == len(match['rounds']) == 2
        # The match card says who gave up, which only the dropped rounds tell.
        assert match['metadata']['surrendered'] == 'blue'
    (row,) = db.get_trend_rows(['ana'])
    assert (row['rounds_played'], row['observed_rounds'], row['kast_rounds']) == (2, 2, 2)


async def test_games_analysed_with_made_up_rounds_are_done_again(world, db):
    world.play('surrender', 'ana', answer=surrendered())
    old = world.client.build_match_stats_row(surrendered(), 'ana')
    del old['extra']['only_played_rounds']      # as saved before they were left out
    assert old['extra']['analysis_valid'] and old['rounds_played'] == 5
    db.store_player_match_stats_bulk([('ana', 'surrender', old)])
    (before,) = db.get_trend_rows(['ana'])      # the scoreboard says two rounds
    assert not before['has_rich'] and trends.needs_analysis(before)
    await world.run(1)
    (after,) = db.get_trend_rows(['ana'])
    assert after['has_rich'] and after['observed_rounds'] == 2
    assert world.henrik.match_ids == ['surrender']


async def test_a_poorer_answer_never_replaces_a_good_one(world):
    world.play('shared', 'ana', 'bo')
    await world.run(1)
    good = world.db.get_player_match_stats_for_ids('ana', ['shared'])['shared']
    assert good['extra']['analysis_valid'] and good['kast_rounds']
    poor = dict(world.henrik.answers['shared'], rounds=[])
    assert world.client._analyse_payload('shared', poor, ['ana', 'bo'])
    assert world.db.get_player_match_stats_for_ids('ana', ['shared'])['shared'] == good


async def test_a_database_that_cannot_be_read_is_not_asked_over_and_over(world, monkeypatch):
    world.play('old', 'ana')
    tries, blocked = [], match_failures.blocked

    def broken(db):
        tries.append(world.clock.now)
        if len(tries) > 20:         # it would never end
            return blocked(db)
        raise sqlite3.OperationalError('unable to open database file')
    rows = world.db.get_trend_rows(['ana'])
    monkeypatch.setattr(match_failures, 'blocked', broken)
    await world.run(lambda: world.client.schedule_rich_backfill(rows), 0.01)
    assert 1 <= len(tries) <= 2


async def test_more_players_than_usual_do_not_make_every_step_read_everyone(world, db):
    """The histories kept in memory used to be 16, so 20 players pushed each
    other out and every match read all of them again."""
    names = [f'player{n}' for n in range(20)]
    for n, name in enumerate(names):
        db.create_or_update_user(100 + n)
        db.link_valorant_account(100 + n, name, 'X', name)
        world.play(f'match{n}', name, days_ago=1 + n / 24)
    read, reads = db._read_trend_rows, []
    def counted(puuids, match_id=None):
        reads.extend(puuids if match_id is None else [])
        return read(puuids, match_id)
    db._read_trend_rows = counted
    await world.run(3)
    assert len(world.analysed(*names)) == 20
    assert len(reads) == 23 + 20        # everyone once, and each again after their match
