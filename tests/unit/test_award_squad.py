"""What each accolade of the whole squad counts, from made-up rounds."""

from datetime import datetime

import pytest

import award_squad as finds
from award_squad import Squad
from match_facts import Facts
from round_replay import build
from tests.matches import game, scored, surrendered, wipe
from tests.replays import raw_match


def squad(raw, team='red', started=None):
    return Squad(Facts(build(raw)), team, lambda i: f'player {i}', started)


def rounds(*played):
    return scored(raw_match(*played))


def test_a_heist_for_one_team_is_a_robbery_for_the_other():
    replay = build(game('rrb'))
    for rnd, (ours, theirs) in zip(replay['rounds'], ((1000, 2000), (800, 4000), (500, 5000))):
        rnd['buy'] = [(ours, 0)] * 5 + [(theirs, 0)] * 5
    red, blue = (Squad(Facts(replay), team, str) for team in ('red', 'blue'))
    assert finds.heist(red) == (16_000, 'beat 16k more gear')
    assert finds.robbed(blue) == (16_000, 'lost to 16k less gear')
    assert finds.heist(blue) is None                # they had more in the round they won
    replay['rounds'][1]['buy'] = None
    assert finds.heist(red) == (5000, 'beat 5k more gear')


def test_pistol_rounds_flawless_rounds_and_runs():
    raw = rounds(*[('red', (5, 'red0', 'blue0'))] * 3, *[('blue', *wipe('red'))] * 9,
                 ('red', *wipe('blue')), *[('blue', *wipe('red'))] * 3)
    red, blue = squad(raw), squad(raw, 'blue')
    assert finds.sweep(red) == (1, 'won both pistols') and finds.no_pistols(red)[0] == 0
    assert finds.no_pistols(blue) == (1, 'lost both pistols') and finds.sweep(blue)[0] == 0
    assert finds.untouched(red) == (4, '4 flawless rounds')
    assert finds.run(blue) == (9, '9-round win streak') and finds.nap(red) == (9, '9-round loss streak')
    assert finds.sweep(squad(game('r' * 12))) is None       # there was only one


def test_first_kills_and_trades():
    behind = ('red', (5, 'blue0', 'red0'), (6, 'red1', 'blue0'), (10, 'blue1', 'red1'),
              (11, 'red2', 'blue1'), (30, 'blue2', 'red2'), (50, 'red3', 'blue2'))
    s = squad(rounds(*[('red', *wipe('blue'))] * 4, behind))
    assert finds.first_blood(s) == (4, '4 in a row paid off')
    assert finds.traded(s) == (2, '2 trades in round 5')


def test_players_down_and_players_up():
    swing = [(5 + 20 * k, 'blue0', f'red{k}') for k in range(3)]
    raw = rounds(('red', *swing, *((100 + 20 * k, 'red4', f'blue{k}') for k in range(5))))
    assert finds.odds(squad(raw)) == (3, 'won a 2v5, round 1')
    assert finds.polite(squad(raw, 'blue')) == (3, 'lost a 5v2, round 1')
    assert finds.odds(squad(raw, 'blue'))[0] == finds.polite(squad(raw))[0] == 0


def test_nobody_left_on_a_side_is_no_lead():
    """All of the attackers were dead, but the spike was down."""
    raw = rounds(('blue', (4, 'plant', 'blue0'), *wipe('blue')))
    assert finds.polite(squad(raw)) == (4, 'lost a 5v1, round 1')


def test_the_enemy_with_the_most_kills():
    raw = rounds(('blue', (5, 'blue2', 'red0'), (6, 'blue2', 'red1'), (7, 'red0', 'blue1')))
    assert finds.reported(squad(raw)) == (2, ('their 2-kill Sova', '2 kills by their best'))


def test_a_whole_team_falls():
    raw = rounds(('red', *wipe('blue')),
                 ('blue', *((5 + k / 2, f'blue{k}', f'red{k}') for k in range(5))))
    assert finds.strike(squad(raw)) == (0, 'killed all 5 in 20.0s')
    assert finds.dominoes(squad(raw)) == (18, 'all 5 died in 2.0s')
    assert finds.strike(squad(raw, 'blue')) == (18, 'killed all 5 in 2.0s')


def test_the_explosion_is_no_strike():
    raw = rounds(('red', (10, 'plant', 'red0'), *((55.1, f'blue{k}', f'blue{k}') for k in range(5))))
    assert finds.dominoes(squad(raw, 'blue')) is finds.strike(squad(raw)) is None


def test_one_player_did_most_of_it():
    raw = rounds(('red', *((5 + k, 'red3', f'blue{k}') for k in range(4)), (15, 'red0', 'blue4')))
    assert finds.project(squad(raw)) == (80, ('80% of kills by player 3', '80% of kills by one'))
    assert finds.project(squad(raw, 'blue')) is None


@pytest.mark.parametrize('results,n', [
    ('b' * 12 + 'r' * 13, 12), ('b' * 11 + 'r' * 11 + 'brr', 1),
    ('rb' * 12 + 'brrr', 1),                                # in overtime
    ('r' * 13, 0), ('r' * 12 + 'b' * 13, None)])
def test_match_points_survived(results, n):
    found = finds.doubt(squad(game(results)))
    assert (found and found[0]) == n
    if n == 1:
        assert found[1][0] == 'beat 1 match point'


def test_a_mode_without_a_half_has_no_match_points():
    assert finds.doubt(squad(game('b' * 5 + 'r' * 7, mode='Spike Rush'))) is None


def test_a_match_they_gave_up_was_won():
    raw = surrendered(game('rb'), 11, 'red')
    assert squad(raw).won and not squad(raw, 'blue').won


@pytest.mark.parametrize('hour,words', [
    (0, 'began at 12:57 AM'), (2, 'began at 2:57 AM'), (5, None), (22, None)])
def test_a_match_in_the_middle_of_the_night(hour, words):
    found = finds.bedtime(squad(game('r'), started=datetime(2026, 12, 24, hour, 57)))
    assert found == (words and (hour + 1, words))


def test_a_match_that_began_who_knows_when():
    assert finds.bedtime(squad(game('r'))) is None
