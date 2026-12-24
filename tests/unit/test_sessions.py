"""Which matches make a night, and what is said about it."""

import random
from datetime import timedelta

import pytest

import sessions
from database import DatabaseManager
from sessions import Climb, climb, nights, story, tally
from tests import seasons
from tests.evenings import JUNO, MIKA, NOVA, NOW, match

START = NOW - timedelta(hours=6)


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(str(tmp_path / 'sessions.db'))


def at(minutes):
    return START + timedelta(minutes=minutes)


def row(match_id, minutes, seed=1, **changes):
    return dict(seasons.game(random.Random(seed), at(minutes), puuid=f'p{seed}'),
                match_id=match_id, **changes)


def played(rows):
    """Which matches each night has, and who was there."""
    return [(list(night.matches), night.players) for night in nights(rows)]


# ---------------------------------------------------------------------------
# Nights
# ---------------------------------------------------------------------------

def test_a_night_is_what_was_played_together():
    rows = {1: [row('solo', 10), row('b', 90), row('a', 50), row('late', 200)],
            2: [row('a', 50, 2), row('b', 90, 2)], 3: [row('late', 200, 3), row('own', 220, 3)]}
    # Somebody else came along in the end, and it is still the same night.
    assert played(rows) == [(['a', 'b', 'late'], (1, 2, 3))]
    night, = nights(rows)
    assert (night.start, night.last, night.last_start) == (at(50), 'late', at(200))
    assert night.end == at(200) + rows[1][3]['rounds_played'] * sessions.ROUND
    assert played({1: rows[1]}) == [] == played({})


def test_only_ranked_matches_count():
    odd = [row('casual', 100, mode='unrated'), row('empty', 120, rounds_played=0)]
    assert played({1: [row('a', 10), *odd], 2: [row('a', 10, 2), *odd]}) == [(['a'], (1, 2))]


def test_a_long_break_begins_another_night():
    gap = sessions.GAP.total_seconds() / 60
    rows = [row('a', 0), row('b', gap - 1), row('c', 2 * gap)]
    assert played({1: rows, 2: rows}) == [(['c'], (1, 2)), (['a', 'b'], (1, 2))]


def test_two_squads_at_once_have_a_night_each():
    rows = {1: [row('a', 0), row('c', 50)], 2: [row('a', 0), row('c', 50)],
            3: [row('b', 10), row('d', 60)], 4: [row('b', 10), row('d', 60)]}
    assert played(rows) == [(['b', 'd'], (3, 4)), (['a', 'c'], (1, 2))]
    # Somebody who changes over goes with the bigger part of the squad.
    rows[5] = [row('a', 0), row('d', 60)]
    assert played(rows) == [(['b', 'd'], (3, 4, 5)), (['a', 'c'], (1, 2, 5))]


def test_meeting_as_enemies_is_not_playing_together():
    foes = {1: [row('foes', 10, team='red')], 2: [row('foes', 10, 2, team='blue')]}
    assert played(foes) == []
    foes[3] = [row('foes', 10, 3, team='blue')]
    assert played(foes) == [(['foes'], (2, 3))]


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


def test_several_games_as_one_line():
    tonight = [row('a', 10, kills=20, deaths=10, assists=4, rounds_played=25, score=6000),
               row('b', 60, kills=10, deaths=20, assists=0, rounds_played=15, score=2000)]
    member = sessions.member(1, 'p1', 'Riot', tonight)
    assert member.line[:4] == (30, 30, 4, 200) and member.games == 2
    # A game without the full analysis leaves out what it doesn't know.
    short = sessions.member(1, 'p1', None, [dict(tonight[0], has_rich=0, kast_rounds=None)])
    assert short.line.kast is None and short.line.kills == 20 and short.name == short.agent


@pytest.mark.parametrize('acs, way', [(320, 1), (205, 0), (90, -1)])
def test_numbers_far_from_a_players_usual_stand_out(acs, way):
    before = [row(f'h{i}', -9000 + 60 * i, rounds_played=20, won=i % 2, score=20 * (180 + 20 * (i % 3)))
              for i in range(40)]
    tonight = [row(m, at, rounds_played=20, score=20 * acs, won=1) for m, at in (('a', 10), ('b', 60))]

    def moved(history):
        return dict(sessions.member(1, 'p1', 'Riot', tonight, history).moved)
    # The games after the first of a session aren't part of anyone's usual.
    assert moved(before + tonight).get('acs', 0) == moved(before).get('acs', 0) == way
    assert not moved(before[-19:]) and not moved(())        # too few to know


def member(acs, games, kills=10, deaths=10):
    return sessions.Member(None, f'p{acs}', 'x', 'Jett', games, sessions.Line(
        kills, deaths, 5, acs, 100, 20, 70, None, None, None))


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
