"""Records from a real database: whose games count, and when there are none."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import player_view
import record_history
import replay_store
from database import DatabaseManager
from tests import seasons
from tests.matches import game

STARTED = datetime(2025, 12, 21, 6, 53, 20, tzinfo=timezone.utc)    # as in tests.replays
LONG_AGO = datetime(2025, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path, monkeypatch):
    db = DatabaseManager(str(tmp_path / 'bot.db'))
    for module in (record_history, player_view):
        monkeypatch.setattr(module, 'database_manager', db)
    record_history._winners.cache_clear()
    yield db
    record_history._winners.cache_clear()


def server(*ids):
    """A server with these members."""
    members = {i: MagicMock(id=i, display_name=f'Member {i}', bot=False) for i in ids}
    return MagicMock(get_member=members.get)


def add(db, who, puuid, kills, games=120, prefix='old', last=None):
    """Somebody's games, all with as many kills, and the match itself."""
    rows = seasons.season(games, start=LONG_AGO, puuid=puuid)
    rows = [dict(r, kills=kills, score=200 * r['rounds_played'], match_id=f'{prefix}{n}')
            for n, r in enumerate(rows)]
    if last is not None:
        rows.append(dict(rows[-1], match_id='m1', kills=last, started_at=STARTED.isoformat(),
                         rounds_played=20))
    seasons.store(db, who, rows, puuid, name=puuid)


def test_two_accounts_are_one_person(db):
    add(db, 1, 'main', 15, last=20)
    assert record_history.look('m1', 'red', server(1))['main'].words == '20 kills, was 15'
    add(db, 1, 'second', 25)
    assert record_history.look('m1', 'red', server(1)) == {}


def test_an_account_that_two_linked_is_whose_did_it_first(db):
    add(db, 1, 'main', 15, last=20)
    db.link_valorant_account(2, 'main', 'NA1', 'main')
    assert set(record_history.look('m1', 'red', server(1, 2))) == {'main'}


def test_who_is_not_in_the_server_holds_no_record_there(db):
    for who, puuid, kills in ((1, 'a', 15), (2, 'b', 16), (3, 'c', 17), (4, 'd', 40)):
        add(db, who, puuid, kills, prefix=puuid, last=20 if puuid == 'a' else None)
    found = record_history.look('m1', 'red', server(1, 2, 3))
    assert (found['a'].title, found['a'].words[0]) == ('Server record', '20 kills, 17 by Member 3')
    assert record_history.look('m1', 'red', server(1, 2, 3, 4))['a'].title == 'Personal best'


def test_rounds_come_from_the_replays_and_are_read_once(db, monkeypatch):
    """Two win sixty games round by round, and then one without losing any."""
    results = ['rb' * 12 + 'rr'] * 60 + ['r' * 13]
    for n, rounds in enumerate(results):
        match = game(rounds, match_id=f'm{n}')
        match['metadata']['game_start'] = int((STARTED + timedelta(hours=n)).timestamp())
        assert replay_store.record(db, f'm{n}', match)
    for who, puuid in ((1, 'red0'), (2, 'red1')):
        seasons.store(db, who, [dict(
            row, match_id=f'm{n}', won=1, rounds_played=len(results[n]),
            started_at=(STARTED + timedelta(hours=n)).isoformat())
            for n, row in enumerate(seasons.season(61, puuid=puuid))], puuid, name=puuid)
    found = record_history.look('m60', 'red', server(1, 2))
    assert found[None].words == ('13 rounds, was 2',)
    load = MagicMock(side_effect=AssertionError('read again'))
    monkeypatch.setattr(replay_store, 'load', load)
    assert record_history.look('m60', 'red', server(1, 2)) == found


async def test_a_recap_goes_out_without_them(db, monkeypatch):
    assert await record_history.records(None, 'red', server(1)) == {}
    assert await record_history.records('m1', 'red', None) == {}
    assert await record_history.records('m1', 'red', server(1)) == {}       # no games at all
    monkeypatch.setattr(record_history, 'look', MagicMock(side_effect=ValueError))
    assert await record_history.records('m1', 'red', server(1)) == {}
