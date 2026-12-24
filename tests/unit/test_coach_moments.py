"""Which rounds the coach sends a player back to, and what it asks of them."""

import copy

import pytest

import coach
import coach_moments
from coach_moments import KINDS, Moment, choose
from round_replay import build
from tests.replays import raw_match


def told(*rounds, me='red0', edit=None):
    raw = raw_match(*rounds)
    if edit:
        edit(raw)
    return {m.kind: m for m in coach_moments.moments(build(raw), [me])}


def place(raw, puuid, metres):
    """Move where one player died along their row."""
    for rnd in raw['rounds']:
        for stats in rnd['player_stats']:
            for kill in stats['kill_events']:
                if kill['victim_puuid'] == puuid:
                    kill['victim_death_location'] = dict(kill['victim_death_location'],
                                                         x=metres * 100)


def test_nothing_for_someone_who_was_not_there():
    replay = build(raw_match(('red', (5, 'red0', 'blue0'))))
    assert coach_moments.moments(replay, ['stranger']) == []
    assert coach_moments.moments(replay, []) == []


def test_every_question_is_one():
    found = told(('blue', (9, 'red0', 'blue0'), (12, 'blue1', 'red0'), (30, 'blue1', 'red1')),
                 ('red', (9, 'red0', 'blue0'), (12, 'red0', 'blue1'), (15, 'red0', 'blue2')))
    assert {'held', 'multi'} <= set(found)
    assert all(m.ask.endswith('?') and not m.what.endswith('.') for m in found.values())


def test_a_first_death_asks_about_whoever_was_near():
    lost = ('blue', (9, 'blue0', 'red0'), (40, 'red1', 'blue1'))
    near = told(lost)['first']
    assert (near.round, near.t, near.good) == (1, 9_000, False)
    assert near.what == "Died first, not traded, nearest teammate 5 m away"
    assert near.ask == "What was the nearest teammate watching?"

    def spread_out(raw):
        place(raw, 'red0', -20)
    far = told(lost, edit=spread_out)['first']
    assert "nearest teammate 25 m away" in far.what and far.ask.startswith("Could a teammate have")
    traded = told(('blue', (9, 'blue0', 'red0'), (10, 'red1', 'blue0')))['first']
    assert traded.what == "Died first, but got traded" and traded.weight < near.weight


def test_a_round_that_was_won_or_lost_alone():
    alone = [(5 + i, f'blue{i}', f'red{i + 1}') for i in range(4)]
    won = told(('red', *alone, (30, 'red0', 'blue0'), (35, 'red0', 'blue1'), (40, 'red0', 'blue2'),
                (45, 'red0', 'blue3'), (50, 'red0', 'blue4')))
    assert won['clutch'].what == "Won the 1v5" and won['clutch'].good
    lost = told(('blue', (4, 'red1', 'blue1'), (5, 'red1', 'blue2'), (6, 'red1', 'blue3'),
                 *[(10 + i, 'blue0', f'red{i + 1}') for i in range(4)], (30, 'blue0', 'red0')))
    assert lost['lost clutch'].what == "The 1v2 got away" and not lost['lost clutch'].good


def test_a_fight_that_was_not_needed():
    ahead = ('blue', (4, 'red1', 'blue1'), (5, 'red1', 'blue2'), (20, 'blue0', 'red0'),
             (30, 'blue0', 'red1'), (31, 'blue0', 'red2'), (32, 'blue0', 'red3'),
             (33, 'blue0', 'red4'))
    assert told(ahead)['ahead'].what == "Died while 5v3 up, and the round got away"
    assert 'ahead' not in told(('red', *ahead[1:4]))     # it did no harm


def test_what_happens_after_the_round_is_decided_says_nothing():
    over = told(('red', *[(5 + i, 'red1', f'blue{i}') for i in range(5)], (40, 'red2', 'red0')))
    assert 'first' not in over and 'untraded' not in over


def moment(number, kind, weight=50, good=False):
    return Moment(number, 0, kind, 'w', 'a?', good, True, weight)


def test_the_goal_and_the_focus_go_first():
    found = [moment(1, 'multi', 90, True), moment(2, 'multi', 95, True), moment(3, 'first', 40),
             moment(4, 'aim', 45), moment(5, 'lost clutch', 80), moment(6, 'ahead', 70)]
    assert [m.round for m in choose(found, 'fdr', 'hs')] == [2, 3, 4]
    assert [m.round for m in choose(found, 'fdr')] == [2, 3, 5]
    assert [m.round for m in choose(found)] == [2, 5, 6]


def test_small_things_are_left_out_and_rounds_are_not_repeated():
    assert choose([moment(1, 'aim'), moment(2, 'quiet')]) == []
    same = [moment(4, 'first', 70), moment(4, 'ahead', 80), moment(9, 'first', 65)]
    assert [(m.round, m.kind) for m in choose(same)] == [(4, 'ahead'), (9, 'first')]
    assert choose([]) == []


@pytest.mark.parametrize('stat', coach.REVIEW)
def test_every_stat_knows_what_to_look_for(stat):
    assert KINDS[stat]
    for kind in KINDS[stat]:
        assert choose([moment(1, kind, 1)], stat) == [moment(1, kind, 1)]


def test_reading_does_not_change_the_replay():
    replay = build(raw_match(('blue', (9, 'blue0', 'red0'))))
    before = copy.deepcopy(replay)
    coach_moments.moments(replay, ['red0'])
    assert replay == before


def test_of_two_rounds_alike_the_one_that_cost_more_is_watched():
    """Both times they died first and nobody traded it. The first time the round was
    still open, the second time it was a pistol against rifles."""
    lost = ('blue', *[(9 + i, f'blue{i}', f'red{i}') for i in range(5)])

    def poor(raw):
        for n, rnd in enumerate(raw['rounds']):
            for stats in rnd['player_stats']:
                red = stats['player_puuid'].startswith('red')
                stats['economy'] = {'loadout_value': 300 if n and red else 4000, 'remaining': 0,
                                    'weapon': {'name': 'Classic'}, 'armor': {'name': None}}
    raw = raw_match(lost, lost)
    poor(raw)
    even, eco = [m for m in coach_moments.moments(build(raw), ['red0']) if m.kind == 'first']
    assert (even.weight, even.round, eco.round) == (eco.weight, 1, 2)
    assert even.swing > eco.swing > 0
    assert choose([even, eco])[0] == even
