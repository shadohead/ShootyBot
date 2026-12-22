"""The stats site exporter: roster, saved state, exported files and sync."""
import gzip
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import match_failures
import site_export
import trends
from api_clients import RATE_RESERVE
from database import DatabaseManager
from position_geometry import geometry_cache
from positions import RULES_VERSION
from site_export import Account, Member, SyncReport, parse_roster
from tests.unit.test_henrik_efficiency import build_full_match
from valorant_client import ValorantClient

REPO = Path(__file__).resolve().parents[2]
START = datetime(2026, 11, 1, 20, 0, tzinfo=timezone.utc)


def light(start=START, **over):
    row = {'mode': 'competitive', 'map': 'Ascent', 'agent': 'Jett',
           'started_at': start.isoformat(), 'kills': 20, 'deaths': 10, 'assists': 4,
           'score': 5000, 'headshots': 10, 'bodyshots': 30, 'legshots': 2,
           'damage_made': 3000, 'damage_received': 2500, 'won': 1,
           'rounds_played': 20, 'team': 'red'}
    row.update(over)
    return row


def fact(match_id, team, round_index, isolated=None):
    return {'match_id': match_id, 'team': team, 'round_index': round_index,
            'phase': 'first_contact', 'map': 'Ascent', 'side': 'attack', 'won': True,
            'eligible': True, 'excluded': None, 'snapshot_ms': 9000, 'within_15s': True,
            'cluster_sizes': [4, 1], 'region_counts': {'A': 4, 'Mid': 1},
            'isolated_puuid': isolated, 'rules_version': RULES_VERSION,
            'geometry_hash': 'g1', 'players': ['puuid-a', 'enemy-puuid']}


def store_facts(db, facts):
    with db._lock:
        conn = db._get_connection()
        try:
            conn.executemany(
                'INSERT INTO match_round_positions VALUES (?,?,?,?,?,?,?)',
                [(f['match_id'], f['team'], f['round_index'], f['phase'],
                  RULES_VERSION, 'g1', json.dumps(f)) for f in facts])
            conn.commit()
        finally:
            conn.close()


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A database in a private DATA_DIR, wired in wherever the exporter looks."""
    data_dir = tmp_path / 'data'
    data_dir.mkdir()
    manager = DatabaseManager(str(data_dir / 'shooty_bot.db'))
    monkeypatch.setattr('config.DATA_DIR', str(data_dir))
    monkeypatch.setattr('database.database_manager', manager)
    monkeypatch.setattr('valorant_client.database_manager', manager)
    monkeypatch.setattr(geometry_cache, 'refresh', lambda *a, **k: None)
    monkeypatch.setattr(geometry_cache, 'schedule_refresh', lambda *a, **k: None)
    return manager


MEMBERS = [Member('ana', 'Ana', (('Ana', 'NA1'), ('AnaAlt', 'two'))),
           Member('bo', 'Bo', (('Bo', 'NA1'),))]
ACCOUNTS = [Account('ana.0', 'ana', 'Ana', 'NA1', 'puuid-a'),
            Account('ana.1', 'ana', 'AnaAlt', 'two', 'puuid-a2'),
            Account('bo.0', 'bo', 'Bo', 'NA1', 'puuid-b')]


def report(accounts=ACCOUNTS, **over):
    values = dict(accounts=list(accounts), unresolved=[], sync_failed=[],
                  ranks={'ana.0': {'tier': 'Gold 2', 'rr': 40, 'peak': 'Platinum 1'}},
                  analysed=0, failed=0, pending=0, requests=0)
    values.update(over)
    return SyncReport(**values)


class TestRoster:
    def test_plain_riot_ids_and_named_members(self):
        members = parse_roster(json.dumps(
            ['Solo#NA1', {'name': 'Ming', 'accounts': ['main#one', 'alt#two']}]))
        assert members == [Member('solo', 'Solo', (('Solo', 'NA1'),)),
                           Member('ming', 'Ming', (('main', 'one'), ('alt', 'two')))]

    def test_the_tag_is_what_follows_the_last_hash(self):
        assert parse_roster('["a#b#c"]')[0].riot_ids == (('a#b', 'c'),)

    def test_names_keep_their_spelling_and_ids_stay_url_safe(self):
        member = parse_roster('["Seleção#NA1"]')[0]
        assert (member.name, member.id) == ('Seleção', 'selecao')
        assert parse_roster('["spooky meme slam#kewk"]')[0].id == 'spooky-meme-slam'
        assert parse_roster('[{"name": "한글", "accounts": ["x#y"]}]')[0].id == 'player'

    def test_members_whose_names_collide_get_distinct_ids(self):
        members = parse_roster(json.dumps(
            [{'name': 'Sam', 'accounts': ['a#1']}, {'name': 'sam', 'accounts': ['b#1']},
             {'name': 'SAM', 'accounts': ['c#1']}]))
        assert [m.id for m in members] == ['sam', 'sam-2', 'sam-3']

    @pytest.mark.parametrize('text, message', [
        ('not json', 'not valid JSON'),
        ('[]', 'non-empty'),
        ('{"name": "x"}', 'non-empty'),
        ('[{"name": "x"}]', 'needs accounts'),
        ('[42]', 'needs accounts'),
        ('["no-tag"]', 'name#tag'),
        ('["#tag"]', 'name#tag'),
        ('["One#NA1", {"name": "Two", "accounts": ["one#na1"]}]', 'listed twice'),
    ])
    def test_a_bad_roster_says_what_is_wrong(self, text, message):
        with pytest.raises(ValueError, match=message):
            parse_roster(text)

    def test_the_roster_is_capped(self):
        assert len(parse_roster(json.dumps([f"p{i}#t" for i in range(40)]))) == 40
        with pytest.raises(ValueError, match='limited to 40'):
            parse_roster(json.dumps([f"p{i}#t" for i in range(41)]))


class TestSavedState:
    def test_round_trip_keeps_stats_and_drops_raw_payloads(self, db, tmp_path):
        db.store_player_match_light_bulk([('puuid-a', 'm1', light())])
        db.store_match('m1', {'metadata': {'matchid': 'm1'}, 'blob': 'x' * 5000})
        state = tmp_path / 'out' / 'state.db.gz'
        assert site_export.save_state(state) == state.stat().st_size > 0
        assert not list(state.parent.glob('*.tmp.db')) and not list(state.parent.glob('*.part'))

        os.unlink(site_export._db_path())
        assert site_export.load_state(state) is True
        restored = DatabaseManager(str(site_export._db_path()))
        assert [r['match_id'] for r in restored.get_trend_rows(['puuid-a'])] == ['m1']
        conn = sqlite3.connect(site_export._db_path())
        try:
            assert conn.execute('SELECT COUNT(*) FROM henrik_matches').fetchone()[0] == 0
        finally:
            conn.close()

    def test_nobodys_goals_are_published(self, db, tmp_path):
        with db._get_connection() as conn:
            conn.execute("INSERT INTO player_goals (discord_id, stat, started_at, baseline_value,"
                         " baseline_spread, baseline_bottom, baseline_games, block_games, status)"
                         " VALUES (1, 'hs', '2026-01-01', 20, 30, 1000, 100, 20, 'slipped')")
        conn.close()
        state = tmp_path / 'state.db.gz'
        site_export.save_state(state)
        os.unlink(site_export._db_path())
        site_export.load_state(state)
        with sqlite3.connect(site_export._db_path()) as conn:
            assert conn.execute('SELECT COUNT(*) FROM player_goals').fetchone()[0] == 0
        conn.close()

    def test_saving_leaves_the_live_database_untouched(self, db, tmp_path):
        db.store_match('m1', {'metadata': {'matchid': 'm1'}})
        site_export.save_state(tmp_path / 'state.db.gz')
        assert db.get_stored_match('m1') is not None

    def test_no_state_yet_is_not_an_error(self, db, tmp_path):
        assert site_export.load_state(tmp_path / 'missing.db.gz') is False
        empty = tmp_path / 'empty.db.gz'
        empty.write_bytes(b'')
        assert site_export.load_state(empty) is False

    @pytest.mark.parametrize('content', [
        b'this is not gzip',
        gzip.compress(b'this is not a database'),
        gzip.compress(b'SQLite format 3\x00' + b'\x00' * 4096)[:-12],
    ], ids=['not gzip', 'not a database', 'cut short'])     # gzip holds the time, names must not
    def test_a_damaged_state_stops_the_run_and_keeps_what_was_there(self, db, tmp_path, content):
        db.store_player_match_light_bulk([('puuid-a', 'm1', light())])
        state = tmp_path / 'state.db.gz'
        state.write_bytes(content)
        with pytest.raises(RuntimeError, match='damaged'):
            site_export.load_state(state)
        assert [r['match_id'] for r in db.get_trend_rows(['puuid-a'])] == ['m1']
        assert not list(site_export._db_path().parent.glob('*.incoming'))


class TestExport:
    def seed(self, db):
        client = ValorantClient()
        match = build_full_match('rich', 'puuid-a', int(START.timestamp()))
        assert client.record_match_stats_for_players(match, ['puuid-a']) == 1
        db.store_player_match_light_bulk([
            ('puuid-a', 'solo', light(START + timedelta(days=1))),
            ('puuid-a2', 'alt', light(START + timedelta(days=2), team='blue')),
            ('puuid-a', 'shared', light(START + timedelta(days=3))),
            ('puuid-b', 'shared', light(START + timedelta(days=3))),
            ('puuid-a', 'versus', light(START + timedelta(days=4))),
            ('puuid-b', 'versus', light(START + timedelta(days=4), team='blue', won=0)),
        ])

    def test_a_player_file_is_columnar_oldest_first_and_names_no_puuid(self, db):
        self.seed(db)
        player = site_export.export_player(db, MEMBERS[0], ACCOUNTS[:2])
        columns = player['columns']
        assert columns == list(site_export.ROW_COLUMNS + site_export.EXTRA_COLUMNS)
        assert all(len(row) == len(columns) for row in player['rows'])
        rows = [dict(zip(columns, row)) for row in player['rows']]
        assert [r['match_id'] for r in rows] == ['rich', 'solo', 'alt', 'shared', 'versus']
        assert [r['puuid'] for r in rows] == ['ana.0', 'ana.0', 'ana.1', 'ana.0', 'ana.0']
        assert 'puuid-a' not in json.dumps(player)

    def test_extra_counters_exist_only_for_analysed_matches(self, db):
        self.seed(db)
        player = site_export.export_player(db, MEMBERS[0], ACCOUNTS[:2])
        rich, solo = (dict(zip(player['columns'], row)) for row in player['rows'][:2])
        assert rich['has_rich'] == 1 and rich['analysis_valid'] == 1
        assert rich['analysis_version'] == trends.ANALYSIS_VERSION
        assert rich['weapon_kills'] == {'Vandal': 2, 'Phantom': 1}
        assert len(rich['clutches_attempted']) == len(rich['clutches_won']) == 5
        assert solo['has_rich'] == 0 and solo['analysis_valid'] == 0
        assert all(solo[key] is None for key in site_export.EXTRA_COLUMNS)

    def test_formations_cover_only_the_side_two_members_shared(self, db):
        self.seed(db)
        store_facts(db, [
            fact('shared', 'red', 0, isolated='puuid-b'),
            fact('shared', 'red', 1, isolated='stranger-puuid'),
            fact('shared', 'red', 2),
            fact('shared', 'blue', 0, isolated='enemy-puuid'),    # the other team
            fact('versus', 'red', 0), fact('versus', 'blue', 0),  # members opposed
            fact('solo', 'red', 0),                               # one member only
        ])
        out = site_export.export_formations(db, ACCOUNTS, RULES_VERSION, 'g1')
        assert out['columns'] == list(site_export.FACT_COLUMNS)
        facts = [dict(zip(out['columns'], row)) for row in out['facts']]
        assert [(f['match_id'], f['team'], f['round_index']) for f in facts] == [
            ('shared', 'red', 0), ('shared', 'red', 1), ('shared', 'red', 2)]
        assert [f['isolated_puuid'] for f in facts] == ['bo.0', 'other', None]
        assert 'puuid' not in json.dumps(out).replace('isolated_puuid', '')

    def test_a_members_two_accounts_do_not_make_a_shared_game(self, db):
        db.store_player_match_light_bulk([('puuid-a', 'both', light()),
                                          ('puuid-a2', 'both', light())])
        store_facts(db, [fact('both', 'red', 0)])
        assert site_export.export_formations(db, ACCOUNTS, RULES_VERSION, 'g1')['facts'] == []

    def test_the_site_files_describe_the_roster_without_puuids(self, db, tmp_path):
        self.seed(db)
        store_facts(db, [fact('shared', 'red', 0, isolated='puuid-a')])
        out = tmp_path / 'data'
        (out / 'players').mkdir(parents=True)
        (out / 'players' / 'left-the-roster.json').write_text('{}')
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        ghost = Member('cy', 'Cy', (('Cy', 'NA1'),))

        meta = site_export.export_site(
            out, MEMBERS + [ghost],
            report(unresolved=['Cy#NA1'], analysed=3, failed=1, pending=7, requests=12), now)

        assert sorted(p.name for p in (out / 'players').iterdir()) == [
            'ana.json', 'bo.json', 'cy.json']
        assert json.loads((out / 'meta.json').read_text()) == meta
        assert meta['schema'] == site_export.SCHEMA_VERSION
        assert meta['generated_at'] == now.isoformat()
        ana, bo, cy = meta['members']
        assert ana['accounts'] == [
            {'key': 'ana.0', 'riot_id': 'Ana#NA1',
             'rank': {'tier': 'Gold 2', 'rr': 40, 'peak': 'Platinum 1'}},
            {'key': 'ana.1', 'riot_id': 'AnaAlt#two', 'rank': None}]
        assert (ana['games'], ana['round_games'], ana['analysed_games']) == (5, 5, 1)
        assert ana['first_game'] == START.isoformat()
        assert ana['last_game'] == (START + timedelta(days=4)).isoformat()
        assert (bo['games'], bo['analysed_games']) == (2, 0)
        assert cy == {'id': 'cy', 'name': 'Cy', 'accounts': [], 'games': 0,
                      'round_games': 0, 'analysed_games': 0,
                      'first_game': None, 'last_game': None}
        assert meta['analysis']['analysis_version'] == trends.ANALYSIS_VERSION
        assert meta['sync'] == {'unresolved': ['Cy#NA1'], 'failed': [], 'analysed': 3,
                                'analysis_failed': 1, 'pending_analysis': 7,
                                'requests': 12, 'formation_rounds': 1}
        published = ''.join(p.read_text() for p in out.rglob('*.json'))
        assert 'puuid-' not in published
        assert not list(out.rglob('*.part'))

    def test_meta_names_the_repository_requests_go_to(self, db, tmp_path, monkeypatch):
        monkeypatch.setenv('GITHUB_REPOSITORY', 'owner/repo')
        assert site_export.export_site(tmp_path / 'a', MEMBERS, report())['repository'] == 'owner/repo'
        monkeypatch.delenv('GITHUB_REPOSITORY')
        assert site_export.export_site(tmp_path / 'b', MEMBERS, report())['repository'] is None

    def test_deathmatch_counts_as_a_game_but_not_a_round_game(self, db, tmp_path):
        db.store_player_match_light_bulk([
            ('puuid-b', 'dm', light(mode='deathmatch', rounds_played=None, team=None))])
        meta = site_export.export_site(tmp_path / 'data', MEMBERS, report())
        bo = meta['members'][1]
        assert (bo['games'], bo['round_games']) == (1, 0)


class TestSync:
    @pytest.fixture
    def client(self, db, monkeypatch):
        """The real client with Henrik stubbed: Ana resolves, her alt does not."""
        client = ValorantClient()
        puuids = {'Ana': 'puuid-a', 'Bo': 'puuid-b'}

        async def account(username, tag):
            return {'puuid': puuids[username], 'name': username.upper(), 'tag': tag} \
                if username in puuids else None

        async def sync(account, force=False):
            if account['puuid'] == 'puuid-b':
                return None
            db.store_player_match_light_bulk([
                ('puuid-a', 'new', light(START + timedelta(days=1))),
                ('puuid-a', 'old', light(START)),
                ('puuid-a', 'dm', light(START, mode='deathmatch', rounds_played=None))])
            return 3

        async def mmr(username, tag, puuid=None):
            return {'tier': 'Gold 2', 'rr': 40, 'peak': 'Platinum 1', 'emoji': 'x'} \
                if puuid == 'puuid-a' else None

        client.get_account_info = AsyncMock(side_effect=account)
        client.sync_light_matches = AsyncMock(side_effect=sync)
        client.get_mmr = AsyncMock(side_effect=mmr)
        client.fetch_match = AsyncMock(side_effect=lambda match_id: build_full_match(
            match_id, 'puuid-a', int((START + timedelta(days=match_id == 'new')).timestamp())))
        monkeypatch.setattr('valorant_client.valorant_client', client)
        return client

    @pytest.mark.asyncio
    async def test_resolves_syncs_and_analyses_newest_first(self, client):
        result = await site_export.sync_roster(MEMBERS, minutes=5)

        assert result.accounts == [Account('ana.0', 'ana', 'ANA', 'NA1', 'puuid-a'),
                                   Account('bo.0', 'bo', 'BO', 'NA1', 'puuid-b')]
        assert result.unresolved == ['AnaAlt#two']
        assert result.sync_failed == ['BO#NA1']
        assert result.ranks == {'ana.0': {'tier': 'Gold 2', 'rr': 40, 'peak': 'Platinum 1'}}
        # Round-based matches only, the most recent one first.
        assert [c.args[0] for c in client.fetch_match.call_args_list] == ['new', 'old']
        assert (result.analysed, result.failed, result.pending) == (2, 0, 0)
        assert client.follow_server_limit is True
        assert client.rate_reserve == RATE_RESERVE
        client.sync_light_matches.assert_any_call(
            {'username': 'ANA', 'tag': 'NA1', 'puuid': 'puuid-a'}, force=True)

    @pytest.mark.asyncio
    async def test_a_second_run_has_nothing_left_to_fetch(self, client):
        await site_export.sync_roster(MEMBERS, minutes=5)
        client.fetch_match.reset_mock()
        result = await site_export.sync_roster(MEMBERS, minutes=5)
        client.fetch_match.assert_not_called()
        assert (result.analysed, result.pending) == (0, 0)

    @pytest.mark.asyncio
    async def test_out_of_time_leaves_the_queue_for_the_next_run(self, client):
        result = await site_export.sync_roster(MEMBERS, minutes=0)
        client.fetch_match.assert_not_called()
        assert (result.analysed, result.failed, result.pending) == (0, 0, 2)

    @pytest.mark.asyncio
    async def test_a_match_that_fails_waits_a_week_and_gives_up_after_three_tries(
            self, client, db):
        client.fetch_match = AsyncMock(
            side_effect=lambda match_id: None if match_id == 'old' else
            build_full_match(match_id, 'puuid-a', int(START.timestamp())))
        first = await site_export.sync_roster(MEMBERS, minutes=5)
        assert (first.analysed, first.failed, first.pending) == (1, 1, 0)

        client.fetch_match.reset_mock()
        await site_export.sync_roster(MEMBERS, minutes=5)
        client.fetch_match.assert_not_called()      # failed moments ago

        def age_failures(days):
            with db._lock:
                conn = db._get_connection()
                try:
                    conn.execute('UPDATE match_failures SET last_attempt = ?', (
                        (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(),))
                    conn.commit()
                finally:
                    conn.close()

        for attempt in (2, 3):
            age_failures(match_failures.RETRY_DAYS + 1)
            client.fetch_match.reset_mock()
            retry = await site_export.sync_roster(MEMBERS, minutes=5)
            assert [c.args[0] for c in client.fetch_match.call_args_list] == ['old']
            assert retry.failed == 1
        assert match_failures.MAX_ATTEMPTS == 3

        age_failures(match_failures.RETRY_DAYS + 1)
        client.fetch_match.reset_mock()
        final = await site_export.sync_roster(MEMBERS, minutes=5)
        client.fetch_match.assert_not_called()
        assert final.pending == 0

    @pytest.mark.asyncio
    async def test_an_error_while_analysing_counts_as_a_failure(self, client):
        client.record_match_stats_for_players = MagicMock(side_effect=RuntimeError('boom'))
        result = await site_export.sync_roster(MEMBERS, minutes=5)
        assert (result.analysed, result.failed, result.pending) == (0, 2, 0)

    @pytest.mark.asyncio
    async def test_a_match_without_usable_rounds_is_not_fetched_every_run(self, client):
        client.fetch_match = AsyncMock(side_effect=lambda match_id: dict(
            build_full_match(match_id, 'puuid-a', int(START.timestamp())), rounds=[]))
        result = await site_export.sync_roster(MEMBERS, minutes=5)
        assert (result.analysed, result.failed, result.pending) == (0, 2, 0)

    @pytest.mark.asyncio
    async def test_an_outage_is_not_held_against_the_matches(self, client, db):
        client.fetch_match = AsyncMock(side_effect=RuntimeError('Henrik answered 503'))
        result = await site_export.sync_roster(MEMBERS, minutes=5)
        assert (result.analysed, result.failed, result.pending) == (0, 0, 2)
        assert match_failures.blocked(db) == set()

    @pytest.mark.asyncio
    async def test_a_match_that_errors_while_others_work_is_at_fault(self, client, db):
        good = client.fetch_match.side_effect

        def fetch(match_id):
            if match_id == 'new':
                raise RuntimeError('Henrik answered 500')
            return good(match_id)
        client.fetch_match = AsyncMock(side_effect=fetch)
        result = await site_export.sync_roster(MEMBERS, minutes=5)
        assert (result.analysed, result.failed, result.pending) == (1, 1, 0)
        assert match_failures.blocked(db) == {'new'}

    @pytest.mark.asyncio
    async def test_only_requests_that_reached_henrik_are_counted(self, client):
        from api_clients import APIResponse
        responses = [APIResponse(data={}, status_code=200, cached=False),
                     APIResponse(data={}, status_code=200, cached=True),
                     APIResponse(data={}, status_code=404, cached=False)]
        client._make_request = AsyncMock(side_effect=responses)

        async def account(username, tag):
            await client._make_request('GET', 'v1/account')
            return None
        client.get_account_info = AsyncMock(side_effect=account)
        result = await site_export.sync_roster(MEMBERS, minutes=0)
        assert result.requests == 2 and result.accounts == []


class TestCommandLine:
    @pytest.fixture(autouse=True)
    def quiet_client(self, monkeypatch):
        monkeypatch.setattr('valorant_client.close_valorant_client', AsyncMock())
        monkeypatch.delenv('SHOOTY_ROSTER', raising=False)

    def test_no_roster_exits_with_2(self, db, tmp_path, capsys):
        assert site_export.main(['--out', str(tmp_path / 'site')]) == 2
        assert 'No roster' in capsys.readouterr().err
        assert not (tmp_path / 'site').exists()

    def test_an_invalid_roster_exits_with_2(self, db, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv('SHOOTY_ROSTER', '["no-tag"]')
        assert site_export.main(['--out', str(tmp_path / 'site')]) == 2
        assert 'Roster error' in capsys.readouterr().err

    def test_a_missing_key_stops_before_anything_is_written(self, db, tmp_path, monkeypatch):
        monkeypatch.setenv('SHOOTY_ROSTER', '["Ana#NA1"]')
        monkeypatch.setattr('config.HENRIK_API_KEY', '')
        with pytest.raises(SystemExit, match='HENRIK_API_KEY'):
            site_export.main(['--out', str(tmp_path / 'site')])
        assert not (tmp_path / 'site').exists()

    def test_no_sync_exports_what_is_stored_and_saves_state(self, db, tmp_path):
        db.store_account({'puuid': 'puuid-a', 'name': 'Ana', 'tag': 'NA1'})
        db.store_player_match_light_bulk([('puuid-a', 'm1', light())])
        roster = tmp_path / 'roster.json'
        roster.write_text('[{"name": "Ana", "accounts": ["Ana#NA1"]}, "Ghost#NA1"]')
        out, state = tmp_path / 'site', tmp_path / 'state.db.gz'
        with patch('site_export.sync_roster', AsyncMock()) as sync:
            code = site_export.main(['--out', str(out), '--roster', str(roster),
                                     '--no-sync', '--save-state', str(state)])
        assert code == 0
        sync.assert_not_called()
        meta = json.loads((out / 'meta.json').read_text())
        assert [(m['id'], m['games']) for m in meta['members']] == [('ana', 1), ('ghost', 0)]
        assert meta['sync']['unresolved'] == ['Ghost#NA1']
        assert json.loads((out / 'players' / 'ana.json').read_text())['rows'][0][0] == 'ana.0'
        assert state.stat().st_size > 0

    def test_a_roster_nobody_can_be_found_for_exits_with_1(self, db, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv('SHOOTY_ROSTER', '["Ghost#NA1"]')
        assert site_export.main(['--out', str(tmp_path / 'site'), '--no-sync']) == 1
        assert 'No roster account' in capsys.readouterr().err

    def test_the_run_restores_state_before_exporting(self, db, tmp_path):
        db.store_account({'puuid': 'puuid-a', 'name': 'Ana', 'tag': 'NA1'})
        db.store_player_match_light_bulk([('puuid-a', 'm1', light())])
        state = tmp_path / 'state.db.gz'
        site_export.save_state(state)
        os.unlink(site_export._db_path())
        roster = tmp_path / 'roster.json'
        roster.write_text('["Ana#NA1"]')
        fresh = DatabaseManager.__new__(DatabaseManager)

        def reopen(path):
            ok = original(path)
            fresh.__init__(str(site_export._db_path()))
            return ok
        original = site_export.load_state
        with patch('site_export.load_state', side_effect=reopen), \
                patch('database.database_manager', fresh):
            code = site_export.main(['--out', str(tmp_path / 'site'), '--roster', str(roster),
                                     '--no-sync', '--load-state', str(state)])
        assert code == 0
        meta = json.loads((tmp_path / 'site' / 'meta.json').read_text())
        assert meta['members'][0]['games'] == 1


def test_the_data_directory_follows_the_environment(tmp_path):
    """The export job points DATA_DIR at a scratch folder; config must obey."""
    env = dict(os.environ, DATA_DIR=str(tmp_path / 'elsewhere'))
    out = subprocess.run(
        [sys.executable, '-c', 'import config; print(config.DATA_DIR); '
                               'print(config.CHANNEL_DATA_FILE)'],
        cwd=REPO, env=env, capture_output=True, text=True, check=True).stdout.split()
    assert out == [str(tmp_path / 'elsewhere'),
                   str(tmp_path / 'elsewhere' / 'channel_data.json')]
