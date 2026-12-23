"""What counts as played in a session, and what is said about it."""

import random
from datetime import timedelta

import pytest

import sessions
from database import DatabaseManager
from sessions import Climb, Diary, Session, climb, story, tally
from tests import seasons
from tests.evenings import JUNO, KAI, MIKA, NOVA, NOW, match, session

START = NOW - timedelta(hours=6)


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(str(tmp_path / 'sessions.db'))


def at(minutes):
    return START + timedelta(minutes=minutes)


def evening(*players, end=300):
    return Session('s', 1, 1, START, None if end is None else at(end), players)


def row(match_id, minutes, seed=1, **changes):
    return dict(seasons.game(random.Random(seed), at(minutes), puuid=f'p{seed}'),
                match_id=match_id, **changes)


def played(rows, session):
    return {m: set(found) for m, found in Diary(rows).played(session).items()}


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

def test_a_session_nobody_ended_is_over_when_the_next_one_starts(db):
    session(db, [NOVA, MIKA], at(0), name='first')
    session(db, [NOVA], at(120), at(180), name='second')
    session(db, [JUNO], at(200), name='third')
    session(db, [KAI], at(60), name='elsewhere', channel=51)
    third, second, first = sessions.of_channel(db, 50)
    assert (third.id, third.end) == ('third', None)
    assert (second.end, first.end) == (at(180), at(120))
    assert first.players == (NOVA.id, MIKA.id) and first.started_by == NOVA.id
    assert sessions.find(db, 'first') == first and sessions.find(db, 'gone') is None
    assert sessions.of_channel(db, 52) == []


def test_only_ranked_matches_in_its_time_count():
    rows = [row('before', -11), row('early', -9), row('last', 304), row('after', 306),
            row('casual', 100, mode='unrated'), row('empty', 120, rounds_played=0)]
    assert set(played({1: rows}, evening(1))) == {'early', 'last'}
    assert set(played({1: rows}, evening(1, end=None))) == {'early', 'last', 'after'}
    assert played({1: rows}, evening(2)) == {}


def test_what_the_queue_played_together_is_the_session():
    """Somebody queued may play on their own before the others are there."""
    rows = {1: [row('solo', 10), row('b', 90), row('a', 50)], 2: [row('a', 50, 2), row('b', 90, 2)]}
    assert played(rows, evening(1, 2)) == {'a': {1, 2}, 'b': {1, 2}}
    assert list(played(rows, evening(1, 2))) == ['a', 'b']
    # With nothing played together, everything counts.
    assert set(played(rows, evening(1))) == {'solo', 'a', 'b'}
    # Meeting as enemies isn't playing together.
    rows = {1: [row('foes', 10)], 2: [row('foes', 10, 2, team='blue'), row('own', 60, 2)]}
    assert set(played({1: [dict(rows[1][0], team='red')], 2: rows[2]}, evening(1, 2))) == {
        'foes', 'own'}


# ---------------------------------------------------------------------------
# What is said
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('results, words', [
    ('W', ''), ('L', ''), ('LL', ''), ('WL', ''), ('WW', 'Won both'), ('WWWW', 'Won all 4'),
    ('LWW', 'Won the last 2'), ('LW', 'Ended on a win'), ('WWWL', 'Won 3 in a row'),
    ('WWL', ''), ('WD', ''), ('DWW', 'Won the last 2')])
def test_the_story_of_the_results(results, words):
    games = [sessions.Game('m', NOW, 'Ascent', {'W': True, 'L': False}.get(r), None) for r in results]
    assert story(games) == words
    assert tally(games) == tuple(map(results.count, 'WLD'))


def test_totals_and_the_usual_in_as_many_rounds():
    before = [row(f'h{i}', -5000 + 60 * i, kills=10, deaths=20, assists=5, rounds_played=20,
                  score=4000) for i in range(20)]
    tonight = [row('a', 10, kills=20, deaths=10, assists=4, rounds_played=25, score=6000),
               row('b', 60, kills=10, deaths=20, assists=0, rounds_played=15, score=2000)]
    member = sessions.member(1, 'p1', 'Riot', tonight, before + tonight)
    assert member.line[:4] == (30, 30, 4, 200) and member.games == 2
    assert member.usual[:4] == (20, 40, 10, 200)        # 40 rounds, where a game has 20
    # Nineteen games don't make a usual, and later ones aren't part of it.
    assert sessions.member(1, 'p1', 'Riot', tonight, before[1:] + tonight).usual is None
    # A game without the full analysis leaves out what it doesn't know.
    short = sessions.member(1, 'p1', None, [dict(tonight[0], has_rich=0, kast_rounds=None)])
    assert short.line.kast is None and short.line.kills == 20 and short.name == short.agent


def member(acs, games, kills=10, deaths=10):
    return sessions.Member(None, f'p{acs}', 'x', 'Jett', games, sessions.Line(
        kills, deaths, 5, acs, 100, 20, 70, None, None, None), None)


def test_one_good_game_does_not_beat_a_whole_session():
    order = sessions.ranked([member(180, 5), member(320, 1), member(240, 3)], 5)
    assert [m.line.acs for m in order] == [240, 180, 320]


def test_what_a_session_did_to_a_rank():
    def update(match_id, tier, rr):
        return dict(match_id=match_id, tier_name=tier, rr_change=rr)
    updates = [update('later', 'Gold 3', 20), update('b', 'Gold 2', 25), update('solo', 'Gold 1', -9),
               update('a', 'Gold 1', 18), update('old', 'Silver 3', 11)]
    assert climb(updates, ['a', 'b'], 'Iron 1', 'Iron 2') == Climb('Gold 2', 'Silver 3', 43)
    # One it says nothing about leaves the sum open, and one that isn't there everything.
    assert climb(updates, ['a', 'b', 'c'], None, None) == Climb('Gold 2', 'Silver 3', None)
    assert climb(updates[:-1], ['a'], 'Silver 2', None) == Climb('Gold 1', 'Silver 2', 18)
    # Older sessions only have the ranks saved with the replays.
    assert climb(None, ['a'], 'Gold 1', 'Gold 2') == Climb('Gold 2', 'Gold 1', None)
    assert climb([], ['a'], 'Gold 1', None) is None
    assert climb(None, ['a'], 'Unrated', 'Gold 2') == Climb('Gold 2', None, None)
    assert climb([update('a', 'Unrated', 0)], ['a'], None, None) is None


def test_strangers_are_left_out_and_friends_who_never_linked_are_not(db):
    def others(*matches):
        replays, rows = {}, {}
        for k, (people, strangers) in enumerate(matches):
            replays[f'm{k}'] = match(db, people, at(50 * k), strangers=strangers, name=f'm{k}')
            rows[f'm{k}'] = {p.id: {'puuid': p.puuid} for p in people}
        return {seen[-1][1]: len(seen) for seen in sessions.teammates(rows, replays).values()}
    # Next to three of us, or there again and again.
    assert others(([NOVA, MIKA, JUNO], ['Remy', 'Zed'])) == {'Remy': 1, 'Zed': 1}
    duo = [NOVA, MIKA]
    assert set(others((duo, ['Remy', 'Zed', 'Ann']), (duo, ['Remy', 'Zed', 'Bo']),
                      (duo, ['Remy', 'Zed', 'Cy']))) == {'Remy', 'Zed', 'Cy'}
    # Whoever was there for a single match without a party is a stranger.
    assert others(([NOVA], ['Remy', 'Zed', 'Ann'])) == {} == others((duo, ['Remy', 'Zed', 'Ann']))
    # Without a replay nobody else is known.
    assert sessions.teammates({'m': {1: {'puuid': 'red0'}}}, {}) == {}


def test_the_score_comes_from_the_replay(db):
    replay = match(db, [NOVA], at(0), (13, 9), name='m')
    found = sessions.game('m', {1: dict(row('m', 0, won=1), puuid='red0', map='Bind')}, replay)
    assert (found.score, found.won, found.map) == ((13, 9), True, 'Bind')
    unknown = sessions.game('m', {1: row('m', 0, won=None, map=None)})
    assert (unknown.score, unknown.won, unknown.map) == (None, None, 'Unknown map')
