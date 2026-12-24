"""Which moments of a night are worth a clip, how they are ranked and how a clip runs."""

import pytest

from reel_moments import (AGAIN, CLIPS, GREAT, LEAD_MS, LIVELY, LONGEST_MS, OVER_MS, TITLE_MS,
                          WAIT_MS, choose, find, in_words, length, parts, said, worth)
from replay_pace import Pace
from round_replay import RECAP_WEIGHT, Cast, build
from tests.replays import raw_match

SQUAD = {'red0': 'Nova', 'red1': 'Mika'}


def kills(who, *when, first=0):
    """``who`` gets one enemy after the other."""
    them = 'blue' if who.startswith('red') else 'red'
    return [(t, who, f'{them}{first + k}') for k, t in enumerate(when)]


ACE = ('red', *kills('red0', 10, 12, 14, 16, 18))
# Three of theirs are left when everyone but Mika is down.
CLUTCH = ('red', *kills('red0', 10, 11), (20, 'blue2', 'red0'), (21, 'blue2', 'red2'),
          (22, 'blue3', 'red3'), (23, 'blue4', 'red4'), *kills('red1', 30, 50, 70, first=2))
LATE = ('red', (10, 'red2', 'blue0'), (20, 'plant', 'blue1'), (30, 'red3', 'blue1'),
        (40, 'red4', 'blue2'), (50, 'red0', 'blue3'), (55, 'red0', 'blue4'),
        (64.2, 'defuse', 'red1'))
WIPED = ('blue', *kills('blue0', 10, 11, 12, 13, 14.4))
OWN_GOAL = ('blue', (8, 'red0', 'red0'), *kills('blue0', 20, 40, 60, 80, first=1))
QUIET = ('red', (10, 'red0', 'blue0'), (30, 'red2', 'blue1'), (50, 'red3', 'blue2'),
         (70, 'red4', 'blue3'), (90, 'red1', 'blue4'))


def told(*rounds, match='m1', squad=SQUAD, **options):
    replay = build(raw_match(*rounds, match_id=match, **options))
    cast = Cast(replay, squad)
    who = {i: player[0] for i, player in enumerate(replay['players']) if player[0] in squad}
    return find(match, replay, cast, who)


@pytest.mark.parametrize('rnd, words', [
    (ACE, 'Nova: Ace in 8 seconds on Ascent'),
    (('red', *kills('red0', 10, 30, 50, 70, 90)), 'Nova: Ace on Ascent'),
    (CLUTCH, 'Mika: 1v3 on Ascent'),
    (LATE, 'Mika: 0.8 s left on the defuse on Ascent'),
    (('red', *kills('red1', 10, 11, 12, 13), (14, 'red2', 'blue4')),
     'Mika: 4 kills in 3 seconds on Ascent'),
    (WIPED, 'All five gone in 4 seconds on Ascent'),
    (OWN_GOAL, 'Nova: Own goal No enemy needed on Ascent')])
def test_what_is_a_moment(rnd, words):
    moment, = told(rnd)
    assert in_words(moment, 'Ascent') == words
    assert worth(moment) >= RECAP_WEIGHT


@pytest.mark.parametrize('rnd', [
    QUIET,
    ('red', *kills('red3', 10, 11, 12, 13, 14)),                # an ace of somebody we don't know
    ('red', *kills('red0', 10, 40, 70), (80, 'red2', 'blue3'), (90, 'red2', 'blue4')),  # slow
    ('blue', (10, 'plant', 'blue0'), *kills('blue0', 20, 30, 40, 50, 60)),
    ('blue', *CLUTCH[1:-1], (80, 'blue4', 'red1')),             # a 1v3 that was lost
    ('red', *ACE[1:3], (20, 'red2', 'blue2'), (21, 'red2', 'blue3'), (22, 'red3', 'blue4'),
     (23, 'red0', 'red0'))])                                    # after it was over
def test_what_is_none(rnd):
    assert told(rnd) == []


def test_the_death_of_the_last_but_one_opens_a_clutch():
    clutch, = told(CLUTCH)
    beats = clutch.story.beats
    assert [beats[n].t for n in clutch.beats] == [23_000, 30_000, 50_000, 70_000]
    assert (clutch.kills, clutch.against, clutch.who) == (3, 3, 'red1')
    revived, = told(CLUTCH, revive=('red4',))       # so nobody was alone, and it's three kills
    assert not revived.against and revived.kills == 3


def test_kills_from_before_a_clutch_are_part_of_it_when_there_are_many():
    moment, = told(('red', *kills('red1', 5, 6), *[(t, 'blue2', f'red{n}') for t, n in (
        (10, 0), (11, 2), (12, 3), (13, 4))], *kills('red1', 20, 21, 22, first=2)))
    assert said(moment) == ('Ace', 'and a 1v3') and len(moment.beats) == 6
    moment, = told(('red', *kills('red1', 5, 6), (8, 'red0', 'blue2'), *[
        (t, 'blue3', f'red{n}') for t, n in ((10, 0), (11, 2), (12, 3), (13, 4))],
        *kills('red1', 20, 21, first=3)))
    assert said(moment) == ('1v2', 'with 4 kills')


def of(*rnd):
    moment, = told(rnd)
    return worth(moment)


def test_the_better_the_more_it_is_worth():
    four, three = (of('red', *kills('red0', *range(10, 10 + n)), *kills(
        'red2', *range(20, 25 - n), first=n)) for n in (4, 3))
    assert of(*ACE) > of(*CLUTCH) >= GREAT > four > three > RECAP_WEIGHT
    assert of(*ACE) > of('red', *kills('red0', 10, 30, 50, 70, 90)) >= GREAT    # not as fast
    # In a round they lost it turned nothing.
    assert told(('blue', *kills('red0', 10, 11, 12, 13), *kills('blue4', 20, 30, 40, 50, 60))) == []


def test_the_same_kills_are_worth_more_from_behind():
    three = kills('red0', 40, 42, 44, first=2)
    behind = of('red', *[(t, 'blue2', f'red{n}') for t, n in ((10, 2), (11, 3), (12, 4))],
                (20, 'red1', 'blue0'), (21, 'red1', 'blue1'), *three)
    assert behind > RECAP_WEIGHT + 5
    assert told(('red', (20, 'red2', 'blue0'), (21, 'red2', 'blue1'), *three)) == []


@pytest.mark.parametrize('theirs', [1, 2])
def test_a_clutch_never_loses_to_easy_kills(theirs):
    """Not even one without a kill, which the spike won."""
    fell = [(20 + n, 'blue4', f'red{n}') for n in (0, 2, 3, 4)]
    hidden = of('red', *kills('red2', 5, 6, 7), (10, 'plant', 'red1'), *fell)
    won = of('red', *kills('red2', 5, 6, 7), (10, 'plant', 'red1'), *fell,
             *[(30 + n, 'red1', f'blue{3 + n}') for n in range(theirs)])
    easy, = told(('red', *kills('red0', 10, 11, 12), (20, 'red2', 'blue3'), (21, 'red2', 'blue4')))
    easy = easy._replace(turned=.3, took=0)
    assert won > hidden > worth(easy)


def test_a_night_with_nothing_special_has_no_reel():
    good = ('red', *kills('red0', 10, 11, 12), (20, 'red2', 'blue3'), (21, 'red2', 'blue4'))
    assert choose([]) == [] and choose(told(QUIET)) == []
    assert choose(told(good, good)) == []           # not even two that are only good
    assert len(choose(told(good, good, good))) == 3
    assert len(choose(told(ACE))) == 1              # but one that is great
    assert choose(told(WIPED, OWN_GOAL)) == []


def test_it_starts_strong_and_ends_with_the_best():
    four = ('red', *kills('red1', 10, 11, 12, 13), (20, 'red2', 'blue4'))
    found = told(ACE, WIPED, four, CLUTCH, QUIET)
    assert [m.story.number for m in choose(found)] == [4, 2, 3, 1]


def test_everyone_gets_one_before_somebody_gets_a_third():
    squad = {'red0': 'Nova', 'red1': 'Mika', 'red2': 'Juno', 'red3': 'Kai'}
    small = [('red', *kills(who, 10, 11, 12), (20, 'red4', 'blue3'), (21, 'red4', 'blue4'))
             for who in ('red1', 'red2', 'red3')]
    shown = choose(told(*[ACE] * 6, *small, squad=squad))
    assert sorted(m.who for m in shown) == ['red0', 'red0', 'red1', 'red2', 'red3']
    assert sum(map(length, shown)) <= LONGEST_MS
    # And a second one has to be clearly better than somebody else's first.
    first, second = told(ACE, ('red', *kills('red0', 10, 30, 50, 70, 90)))
    assert 0 < worth(first) - worth(second) < AGAIN


def test_never_more_than_fits_and_only_one_to_laugh_about():
    small = ('red', *kills('red0', 10, 10.5, 11), (20, 'red4', 'blue3'), (21, 'red4', 'blue4'))
    assert len(choose(told(*[small] * 9))) == CLIPS
    shown = choose(told(*[CLUTCH] * 9))
    assert 2 < len(shown) < CLIPS and sum(map(length, shown)) <= LONGEST_MS
    shown = choose(told(OWN_GOAL, ACE, WIPED, CLUTCH, OWN_GOAL))
    assert sum(m.funny for m in shown) == 1 and not shown[0].funny and not shown[-1].funny


@pytest.mark.parametrize('rnd', [ACE, CLUTCH, LATE, WIPED, OWN_GOAL])
def test_a_clip_has_what_matters_and_hurries_through_the_rest(rnd):
    moment, = told(rnd)
    pace = Pace(moment.story)
    clip = parts(moment, pace)
    assert clip[0].start == max(0, pace.beats[moment.beats[0]] - LEAD_MS)
    assert all(one.end == after.start and one.start < one.end for one, after in zip(clip, clip[1:]))
    for n in moment.beats:                          # all of it can be seen
        assert any(part.start <= pace.beats[n] and pace.ends[n] <= part.end and not part.hurried
                   for part in clip)
    assert all(part.length <= WAIT_MS + 1 for part in clip if part.hurried)
    assert length(moment) == TITLE_MS + sum(part.length for part in clip) < 20_000
    ends = moment.kind != 'alone'                   # with the round, which goes on after that
    assert (clip[-1].end == pace.result + OVER_MS) == ends


def test_an_ace_is_shown_until_the_round_is_over():
    moment, = told(('red', *kills('red0', 10, 11, 12, 13, 14), (30, 'blue1', 'red0'),
                    (60, 'red2', 'blue1')), revive=('blue1',))
    pace = Pace(moment.story)
    clip = parts(moment, pace)
    assert moment.beats == (0, 1, 2, 3, 4) and moment.story.beats[4].them
    assert clip[-1].end == pace.result + OVER_MS and clip[-2].hurried


def test_a_clip_is_livelier_than_the_round():
    moment, = told(ACE)
    assert {part.rate for part in parts(moment, Pace(moment.story))} == {LIVELY}
