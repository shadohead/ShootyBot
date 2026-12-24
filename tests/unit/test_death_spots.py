"""Which places stand out about a player, and above all when none does."""

import random
from functools import lru_cache

import pytest

import death_spots
from death_spots import Battles, ENOUGH, LATELY, _around, _fights
from replay_ground import CELL, Ground
from tests import deaths

GROUND = Ground(deaths.Assets().map_art(deaths.MAP))
CORNER, PORCH = (GROUND.place(*at) for at in (deaths.CORNER, deaths.PORCH))


@pytest.fixture(scope='module', autouse=True)
def one_map():
    """The places of the map are the same in every test, so they are worked out once."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(death_spots, '_around', lru_cache(maxsize=None)(_around))
        yield


def battles(*games):
    return Battles([(f'm{i}', replay) for i, replay in enumerate(games)], GROUND, deaths.CALLOUTS)


def season(games, **how):
    return [deaths.replay(n, **how) for n in range(games)]


def test_a_place_with_far_more_deaths_than_others_have_is_a_habit():
    found = battles(*season(14, deaths=2)).of({'mine'})
    habit = found.habit
    assert (habit.name, habit.side) == ('A Corner', 'atk') and len(found.matches) == 14
    assert len(habit.deaths) >= 25 and habit.usual < 8 and found.agent == 'Jett'
    assert all(f.victim == 'mine' and f.side == 'atk' for f in habit.deaths)
    x, y = habit.middle
    assert abs(x - CORNER[0]) < 5 * GROUND.metre and abs(y - CORNER[1]) < 5 * GROUND.metre
    assert sum(f.alone for f in habit.deaths) >= 25         # the others were far away


def test_the_own_spot_is_where_the_kills_come_from():
    found = battles(*season(14, kills=2)).of({'mine'})
    assert found.own.name == 'B Porch' and found.own.side == 'atk'
    assert len(found.own.kills) >= 25 > found.own.usual


def test_both_are_about_the_same_side():
    found = battles(*season(14, kills=2, defending=2)).of({'mine'})
    assert found.habit.side == 'def'
    assert found.own is None or found.own.side == 'def'
    both = battles(*season(14, deaths=2, kills=2)).of({'mine'})
    assert (both.habit.name, both.own.name) == ('A Corner', 'B Porch')
    assert not both.habit.cells & both.own.cells


def test_nothing_is_said_about_few_games():
    replays = season(ENOUGH, deaths=3)
    assert battles(*replays).of({'mine'}).habit
    few = battles(*replays[1:]).of({'mine'})
    assert not few.habit and not few.own and len(few.matches) == ENOUGH - 1
    assert battles(*replays).of({'nobody'}).matches == ()


def test_a_place_where_everybody_dies_is_nobodys_habit():
    replays = season(14, deaths=3)
    for game in replays:            # the player's deaths go around the whole team
        for n, played in enumerate(game['rounds']):
            for e in played['e'][:1]:
                if e['v'] == 0:
                    seat = n + int(game['players'][1][0].split('-')[0])
                    e['v'] = seat % 5
    assert not battles(*replays).of({'mine'}).habit


def test_everybody_else_is_every_saved_game_on_the_map():
    """Also those without the player: where everybody dies is nobody's habit, even if
    the few people they met didn't show it."""
    mine = season(14, deaths=2)
    quiet = [deaths.replay(n, 'other') for n in range(100, 130)]
    deadly = [deaths.replay(n, 'other', deaths=10) for n in range(100, 130)]
    alone, among, against = (battles(*mine, *games).of({'mine'}) for games in ([], quiet, deadly))
    assert alone.habit.name == among.habit.name == 'A Corner'
    assert len(among.matches) == 14                         # only the player's own are looked at
    assert not against.habit or against.habit.name != 'A Corner'
    # The average next to a habit is theirs too, in as many rounds as the player had.
    every = battles(*mine, *quiet)
    cells, played = among.habit.cells, len(quiet) + len(mine)
    others = sum(f.side == 'atk' and f.victim != 'mine' and every._cell(f.at) in cells
                 for f in every.fights)
    assert among.habit.usual == pytest.approx(others / (10 * played - 14) * 14)


def test_dying_no_more_often_than_winning_there_is_no_habit():
    replays = season(14, deaths=4)
    for game in replays:
        for played in game['rounds'][:4]:
            e = played['e'][0]
            e['at'] = e['p'][0][1:3] = deaths.CORNER
    assert battles(*replays).of({'mine'}).habit.name == 'A Corner'
    for game in replays:            # now it is the other one who dies, every other time
        for played in game['rounds'][:2]:
            e = played['e'][0]
            e['a'], e['v'], e['at'] = 0, 6, e['p'][6][1:3]
    habit = battles(*replays).of({'mine'}).habit
    assert not habit or habit.name != 'A Corner'


def test_a_habit_that_ended_is_not_brought_up_again():
    ended = season(14, deaths=2) + [
        deaths.replay(n, fights=0) for n in range(14, 14 + LATELY)]
    assert not battles(*ended).of({'mine'}).habit


def test_accounts_of_one_person_count_together():
    replays = [deaths.replay(n, puuid=('mine', 'alt')[n % 2], deaths=2) for n in range(14)]
    assert not battles(*replays).of({'mine'}).habit         # seven games
    assert battles(*replays).of({'mine', 'alt'}).habit.name == 'A Corner'


def test_luck_rarely_looks_like_something():
    """Forty players without any habit."""
    found = [battles(*season(12, seed=seed)).of({'mine'}) for seed in range(1, 41)]
    assert sum(f.habit is not None for f in found) <= 5
    assert sum(f.own is not None for f in found) <= 5


def test_the_same_games_always_give_the_same_answer():
    replays = season(14, deaths=1)
    assert battles(*replays).of({'mine'}) == battles(*replays).of({'mine'})


def test_a_place_never_goes_through_a_wall():
    above, below = (tuple(int(v // CELL) for v in GROUND.place(x, 1000))
                    for x in (deaths.WALL[0] - 100, deaths.WALL[1] + 100))
    cells = _around(GROUND, above)
    assert below in GROUND.walk and cells <= GROUND.walk
    assert below not in cells                               # four metres away as the crow flies
    assert max(y for _, y in cells) < below[1]


def fights(*events, **played):
    game = deaths.replay(0)
    game['rounds'] = [{**game['rounds'][0], 'e': list(events), **played}]
    return list(_fights('m0', game, GROUND))


def test_what_a_fight_was():
    where = [deaths.anywhere(random.Random(i)) for i in range(10)]
    where[0], where[1] = [900, 900], [900, 1300]            # four metres apart
    death = deaths.kill(5_000, 7, 0, where, 'Phantom')
    first, answer = fights(death, deaths.kill(6_000, 1, 7, where), win='blue')
    assert first[:3] == ('m0', 1, 5_000) and first.side == 'atk' and first.weapon == 'Phantom'
    assert first.at == GROUND.place(900, 900) and first.shot_from == GROUND.place(*where[7])
    assert first.traded and not first.alone and not first.won
    assert answer.side == 'def' and answer.won and not answer.traded
    late, _ = fights(death, deaths.kill(9_000, 1, 7, where))
    assert not late.traded


def test_what_does_not_count_as_a_fight():
    where = [deaths.anywhere(random.Random(i)) for i in range(10)]
    death = deaths.kill(5_000, 7, 0, where)
    assert not fights(deaths.kill(5_000, 1, 0, where))              # by a teammate
    assert not fights({**death, 'a': None})                         # the spike, a fall
    assert not fights({k: v for k, v in death.items() if k != 'at'})
    assert not fights({**death, 'p': [p for p in death['p'] if p[0] != 7]})
    assert not fights(death, timed=False) and not fights(death, atk=None)
    planted = {'k': 'plant', 't': 1_000, 'a': 1, 'at': [0, 0], 'p': []}
    assert not fights(planted, {**death, 't': 60_000}) and fights(planted, death)
    defused = {'k': 'defuse', 't': 4_000, 'a': 7, 'at': [0, 0], 'p': []}
    assert not fights(planted, defused, death)


def test_places_are_called_what_most_of_them_are():
    game = battles(deaths.replay(0))
    spawn = GROUND.place(300, 5900)
    assert game.named([CORNER, CORNER, PORCH]) == ('A Corner', 2)
    assert game.named([spawn]) == ('Attacker Spawn', 1)
