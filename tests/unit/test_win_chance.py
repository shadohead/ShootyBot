"""How likely a round is to be won at every moment of it, and what counts as a play."""

import math
from itertools import product
from pathlib import Path

import pytest

import win_chance
from match_facts import Facts
from round_replay import ROUND_MS, SPIKE_MS, build
from tests.matches import game, scored, wipe
from tests.replays import PLAYERS, raw_match
from win_chance import (Play, attack_chance, courses, deeds, match_chance, percent,
                        play_of_the_match, plays, turns)

AT = {puuid: i for i, puuid in enumerate(PLAYERS)}
MOMENTS = [(t, planted) for planted in (None, 30_000)
           for t in range(0, ROUND_MS if planted is None else planted + SPIKE_MS, 5_000)
           if t >= (planted or 0)]


def facts(*rounds, edit=None, **options):
    raw = scored(raw_match(*rounds, **options))
    if edit:
        edit(raw)
    return Facts(build(raw))


def attacking(facts, team):
    """Say who attacks, which the made-up rounds don't always tell."""
    for rnd in facts.replay['rounds']:
        rnd['atk'] = team
    return facts


# ---------------------------------------------------------------------------
# The chance
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('t, planted', MOMENTS)
def test_more_players_are_never_worse(t, planted):
    for a, d in product(range(1, 6), repeat=2):
        chance = attack_chance(a, d, t, planted)
        assert 0 < chance < 1
        assert attack_chance(a + 1, d, t, planted) > chance > attack_chance(a, d + 1, t, planted)
        assert attack_chance(a, d, t, planted, gear=3) > chance > attack_chance(a, d, t, planted, gear=.3)


def test_time_is_with_whoever_does_not_have_to_do_anything():
    for a, d in product(range(1, 6), repeat=2):
        open_ = [attack_chance(a, d, t) for t in range(0, ROUND_MS + 1, 5_000)]
        down = [attack_chance(a, d, t, 0) for t in range(0, SPIKE_MS + 1, 5_000)]
        assert open_ == sorted(open_, reverse=True) and down == sorted(down)
        assert open_[-1] < .5 * open_[0]


def test_a_round_is_decided_once_a_side_is_gone():
    assert attack_chance(1, 0, 50_000) == attack_chance(5, 0, 50_000, 20_000) == 1
    assert attack_chance(0, 1, 50_000) == 0
    # With the spike down, somebody still has to get to it.
    early, late = (attack_chance(0, 2, t, 30_000) for t in (40_000, 30_000 + SPIKE_MS - 3_000))
    assert early < .01 and late > .8


def test_a_kill_can_still_be_traded():
    fresh, old = attack_chance(4, 5, 20_000, lead=-1), attack_chance(4, 5, 20_000)
    assert fresh > old and attack_chance(5, 4, 20_000, lead=1) < attack_chance(5, 4, 20_000)


@pytest.mark.parametrize('chance, words', [(0, '1%'), (.004, '1%'), (.155, '16%'), (.999, '99%'), (1, '99%')])
def test_nothing_is_certain_before_it_happened(chance, words):
    assert percent(chance) == words


# ---------------------------------------------------------------------------
# Rounds
# ---------------------------------------------------------------------------

ROUNDS = {
    'a wipe': ('red', *wipe('blue')),
    'a defuse': ('blue', (20, 'red0', 'blue0'), (30, 'plant', 'red1'), (60, 'defuse', 'blue1')),
    'a detonation': ('red', (30, 'plant', 'red1'), (50, 'red0', 'blue0')),
    'time ran out': ('blue', (20, 'red0', 'blue0')),
    'the attackers died after the plant': (
        'red', (30, 'plant', 'red1'), *((40 + i, 'blue0', f'red{i}') for i in range(5))),
    'nothing happened': ('blue',),
}


@pytest.mark.parametrize('name', ROUNDS)
@pytest.mark.parametrize('side', ['red', None])
def test_both_teams_are_told_the_same_round(name, side):
    f = attacking(facts(ROUNDS[name]), side)
    ours, theirs = courses(f, 'red')[1], courses(f, 'blue')[1]
    assert ours.won is not theirs.won
    assert ours.start + theirs.start == pytest.approx(1)
    for mine, other in zip(ours.steps, theirs.steps):
        assert mine.before + other.before == pytest.approx(1)
        assert mine.after + other.after == pytest.approx(1)
        assert (mine.us, mine.them) == (other.them, other.us)
    assert ours.steps[-1].after == ours.won
    assert all(0 < step.after < 1 for step in ours.steps[:-1])
    assert [step.t for step in ours.steps] == sorted(step.t for step in ours.steps)
    if side is None and name == 'nothing happened':
        assert ours.start == .5


def test_what_happens_after_a_round_is_decided_is_left_out():
    f = facts(('red', *wipe('blue'), (40, 'red0', 'red1')),
              ('blue', (30, 'plant', 'red0'), (50, 'defuse', 'blue0'), (52, 'red0', 'blue0')))
    wiped, defused = courses(f, 'red').values()
    assert len(wiped.steps) == 5 and [step.kind for step in defused.steps] == ['plant', 'defuse']
    assert defused.steps[-1].after == 0


def test_a_round_ends_when_its_time_does():
    f = attacking(facts(('blue', (20, 'red0', 'blue0'), (103, 'red0', 'blue1')),
                        ('blue', (101, 'red0', 'blue0'))), 'red')
    early, late = courses(f, 'blue').values()
    assert [step.kind for step in early.steps] == ['kill', 'end']
    # Nobody had to win the last fight, with no time left to plant.
    assert late.steps[0].before > .9 and late.steps[-1].t == 101_000


def test_someone_who_came_back_counts_again():
    f = facts(('red', (10, 'blue0', 'red0'), (20, 'red1', 'blue0'), (30, 'red1', 'blue1')),
              revive=('red0',))
    assert [(step.us, step.them) for step in courses(f, 'red')[1].steps] == [(4, 5), (5, 4), (5, 3), (5, 3)]


def test_a_defuse_is_worth_what_it_was_when_it_began():
    """Six of its seven seconds in, it looks lost on the clock alone."""
    f = attacking(facts(('blue', (30, 'plant', 'red0'), (74, 'defuse', 'blue0'))), 'red')
    defuse = courses(f, 'blue')[1].steps[-1]
    assert defuse.before == pytest.approx(1 - attack_chance(5, 5, 67_000, 30_000))
    assert defuse.before > 1 - attack_chance(5, 5, 74_000, 30_000)


def test_rounds_that_cannot_be_told_are_left_out():
    def edit(raw):
        for stats in raw['rounds'][0]['player_stats']:
            for kill in stats['kill_events']:
                kill['kill_time_in_round'] = None
    f = facts(('red', *wipe('blue')), ('blue', *wipe('red')), edit=edit)
    assert list(courses(f, 'red')) == [2] and len(turns(f, 'red')) == 2


def test_better_gear_is_a_better_chance():
    f = attacking(facts(('red', *wipe('blue'))), 'red')
    f.replay['rounds'][0]['buy'] = [[4000, 0, 'Vandal', None]] * 5 + [[200, 0, 'Classic', None]] * 5
    rich = courses(f, 'red')[1].start
    f.replay['rounds'][0]['buy'] = []
    assert rich > courses(f, 'red')[1].start + .2


# ---------------------------------------------------------------------------
# The match
# ---------------------------------------------------------------------------

def test_a_match_is_a_coin_toss_for_every_round():
    assert match_chance(0, 0, 12) == match_chance(12, 12, 12) == match_chance(15, 15, 12) == .5
    assert match_chance(12, 11, 12) == .75 and match_chance(13, 12, 12) == .75
    assert match_chance(13, 11, 12) == match_chance(15, 13, 12) == 1 and match_chance(4, 13, 12) == 0
    assert match_chance(4, 4, 4) == .5 and match_chance(5, 4, 4) == 1       # no overtime
    assert match_chance(3, 3, 3) == .5 and match_chance(4, 0, 3) == 1
    for us, them in product(range(13), repeat=2):
        assert match_chance(us, them, 12) + match_chance(them, us, 12) == pytest.approx(1)


def test_a_round_counts_for_more_when_it_is_close():
    close, clear = turns(Facts(build(game('rb' * 11 + 'rr'))), 'red'), turns(Facts(build(game('r' * 13))), 'red')
    assert close[-1].won == clear[-1].won == 1
    assert close[-1].won - close[-1].lost > 20 * (clear[-1].won - clear[-1].lost)


# ---------------------------------------------------------------------------
# Plays
# ---------------------------------------------------------------------------

ALONE = [(5 + i, f'blue{i}', f'red{i + 1}') for i in range(4)]


def best(*rounds, side='red', team='red', **options):
    return plays(attacking(facts(*rounds, **options), side), team)[0]


def test_a_chain_of_kills_is_one_play():
    play = best(('red', *((20 + i, 'red0', f'blue{i}') for i in range(3)),
                 (40, 'red1', 'blue3'), (41, 'red2', 'blue4')))
    assert (play.player, play.kills, play.t) == (AT['red0'], 3, 20_000)
    assert play.deed == 'got 3 kills' and play.words.startswith('got 3 kills in round 1, from 5')


def test_a_clutch_is_one_play_with_the_waiting_in_it():
    kills = ('red', *ALONE, *((60 + i, 'red0', f'blue{i}') for i in range(5)))
    play = best(kills)
    assert play.deed == 'won a 1v5' and play.after == 1 and play.chance < .02
    assert play.words == 'won a 1v5 in round 1, from 1% to a win'
    # Hiding until the time was up is a clutch too, and nobody was killed for it.
    hid = best(('red', *ALONE), side='blue')
    assert (hid.deed, hid.kills) == ('won a 1v5', 0)


def test_a_clutch_that_began_before_they_were_alone():
    def run(*first):
        return best(('red', *first, *((30 + i, 'red0', f'blue{i}') for i in range(2, 5))))
    behind = run(*((3 + i, 'blue2', f'red{i + 1}') for i in range(3)), (10, 'red0', 'blue0'),
                 (11, 'red0', 'blue1'), (12, 'blue2', 'red4'))
    assert (behind.deed, behind.t, behind.after) == ('got an ace and won a 1v3', 10_000, 1)
    # From five against five it was at its worst when they were left alone. So it began
    # there, but nobody forgets the first two kills of an ace.
    ahead = run((3, 'red0', 'blue0'), (4, 'red0', 'blue1'),
                *((5 + i, 'blue2', f'red{i + 1}') for i in range(4)))
    assert (ahead.t, ahead.kills, ahead.deed) == (8_000, 3, 'got an ace and won a 1v3')


def test_kills_are_those_of_the_whole_round():
    """What turned a round can begin after somebody's first kill, but three kills that are
    called two would be wrong to whoever got them."""
    play = best(('red', (3, 'red0', 'blue0'), (10, 'blue1', 'red1'), (11, 'blue1', 'red2'),
                 (12, 'blue1', 'red3'), (30, 'red0', 'blue1'), (32, 'red0', 'blue2'),
                 (50, 'red4', 'blue3')), side='blue')
    assert (play.player, play.t, play.kills, play.deed) == (AT['red0'], 30_000, 2, 'got 3 kills')


def test_a_sneaky_defuse_is_a_play_and_an_empty_site_is_not():
    sneaky = best(('blue', (30, 'plant', 'red0'), (60, 'defuse', 'blue3')), team='blue')
    assert (sneaky.player, sneaky.deed) == (AT['blue3'], 'defused with 5 enemies alive')
    # They were all dead with time to spare, so the last kill is what won it.
    safe = best(('blue', (30, 'plant', 'red0'), *((32 + i, 'blue0', f'red{i}') for i in range(5)),
                 (50, 'defuse', 'blue3')), team='blue')
    assert safe.player == AT['blue0'] and not safe.defused


def test_teammates_keep_what_they_did():
    """Everybody's part of a round adds up to no more than the whole of it."""
    f = attacking(facts(('red', *wipe('blue'))), 'red')
    told = courses(f, 'red')[1]
    each = [play.worth / (1 + told.stakes) for play in plays(f, 'red')]
    assert len(each) == 5 and all(worth > 0 for worth in each)
    assert sum(each) <= 1 - told.start + .05


def test_only_rounds_that_were_won_have_plays():
    f = facts(('red', *wipe('blue')), ('blue', *wipe('red')))
    assert {play.round for play in plays(f, 'red')} == {1}
    assert {play.round for play in plays(f, 'blue')} == {2}


def test_a_defuse_with_nobody_left_only_beats_the_clock():
    died = [(64 + i, f'blue{i % 3}', f'red{i}') for i in range(5)]
    late = best(('blue', (30, 'plant', 'red0'), *died, (74.9, 'defuse', 'blue3')), team='blue')
    assert (late.player, late.deed, late.short) == (
        AT['blue3'], 'defused just in time', 'a last-second defuse')


def test_the_play_of_the_match_is_the_best_of_one_team():
    clutch = ('blue', *[(5 + i, f'red{i}', f'blue{i + 1}') for i in range(4)],
              *((60 + i, 'blue0', f'red{i}') for i in range(5)))
    f = facts(('red', *wipe('blue')), clutch, ('red', *wipe('blue')))
    play = play_of_the_match(f, 'blue')
    assert (play.player, play.round, play.deed) == (AT['blue0'], 2, 'won a 1v5')
    assert play_of_the_match(f, 'red') is None          # whatever the others did


def test_a_match_that_nobody_turned_has_no_play():
    assert play_of_the_match(facts(('red',)), 'red') is None
    assert play_of_the_match(Facts(build(game('r' * 13))), 'red') is None


def test_the_same_play_means_more_in_a_close_match():
    clutch = ('red', *ALONE, *((60 + i, 'red0', f'blue{i}') for i in range(5)))
    others = [('red', *wipe('blue')), ('blue', *wipe('red'))]
    close, clear = facts(*others * 11, clutch), facts(*others[:1] * 11, clutch)
    worth = [play_of_the_match(f, 'red').worth for f in (close, clear)]
    assert worth[0] > worth[1] + .2


def test_a_round_is_told_by_what_won_it():
    def told(*rounds):
        return {n: play.deed for n, play in deeds(facts(*rounds), 'red').items()}
    clutch = ('red', *ALONE, *((60 + i, 'red0', f'blue{i}') for i in range(5)))
    two = [(5, 0, 0), (9, 0, 1), (12, 1, 2), (14, 2, 3), (16, 3, 4)]
    won, lost = (('red', *((t, f'red{a}', f'blue{v}') for t, a, v in two)),
                 ('blue', *((t, f'blue{a}', f'red{v}') for t, a, v in two)))
    three = ('blue', *((t, f'blue{a // 2}', f'red{v}') for t, a, v in two))
    # An enemy's two kills are no news. A round nobody died in has nothing to tell.
    assert told(clutch, won, lost, three, ('red',)) == {
        1: 'won a 1v5', 2: 'got 2 kills', 4: 'got 3 kills'}


def test_an_ace_is_told_whoever_did_more_for_the_round():
    ace = ('blue', (30, 'plant', 'red0'), *((40 + i, 'blue0', f'red{i}') for i in range(4)),
           (66, 'blue0', 'red4'), (74.9, 'defuse', 'blue3'))
    assert deeds(attacking(facts(ace), 'red'), 'red')[1].deed == 'got an ace'


@pytest.mark.parametrize('kills, alone, early, defused, left, deed, short', [
    (3, 0, False, False, 2, 'got 3 kills', '3 kills'),
    (1, 0, False, False, 0, 'got a kill', 'a kill'),
    (5, 0, False, False, 0, 'got an ace', 'an ace'),
    (2, 3, False, True, 1, 'won a 1v3', 'a 1v3'),
    (4, 2, True, False, 0, 'got 4 kills and won a 1v2', '4 kills and a 1v2'),
    (2, 0, False, True, 1, 'got 2 kills and defused', '2 kills and a defuse'),
    (0, 0, False, True, 1, 'defused with an enemy alive', 'a sneaky defuse'),
    (0, 0, False, True, 4, 'defused with 4 enemies alive', 'a sneaky defuse')])
def test_a_play_in_words(kills, alone, early, defused, left, deed, short):
    play = Play(7, 0, 0, kills, kills, alone, early, defused, left, .12, 1, 1)
    assert (play.deed, play.short) == (deed, short)
    assert play.words == f'{deed} in round 7, from 12% to a win'
    assert play._replace(after=.8).words == f'{deed} in round 7, from 12% to 80%'


def test_the_numbers_are_the_ones_the_document_has():
    """Fitted once, on data that isn't in the repository, so nobody should nudge them."""
    text = (Path(win_chance.__file__).parent / 'docs/win-chance.md').read_text('utf-8')
    for number in (*win_chance._OPEN, *win_chance._PLANTED, win_chance._FRESH, win_chance._DEFUSE_S,
                   win_chance._DEFUSE_STEP, win_chance._PLANT_S, win_chance._PLANT_STEP):
        assert f"{number:g}".lstrip('-') in text, number
    assert math.isclose(attack_chance(5, 5, 0), .52, abs_tol=.03)
