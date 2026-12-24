"""Which rounds are worth watching, and in the same words as on the match page."""

import re

import pytest

from card_art import Art
from match_facts import Facts, flow
from match_page import Page, render_view
from round_picks import retold, to_watch
from round_replay import Cast, build, stories
from tests.drawings import written
from tests.matches import wipe
from tests.replays import raw_match
from win_chance import courses, play_of_the_match

NAMES = {'red0': 'Ming', 'red1': 'Alex'}
ALONE = [(5 + i, f'blue{i}', f'red{i + 1}') for i in range(4)]


def by(killer, *victims, start=20):
    return [(start + 2 * n, killer, victim) for n, victim in enumerate(victims)]


def match(*rounds, side='red', names=NAMES):
    replay = build(raw_match(*rounds))
    for rnd in replay['rounds']:
        rnd['atk'] = side
    cast = Cast(replay, names, None, {p[0]: p[3] for p in replay['players']})
    return replay, cast, retold(replay, cast)


def watched(*rounds, **options):
    replay, cast, told = match(*rounds, **options)
    return [s.number for s in to_watch(replay, cast, told)]


CLUTCH = ('red', *ALONE, *by('red0', *(f'blue{i}' for i in range(5)), start=60))
THREE = ('red', *by('blue0', 'red2', 'red3'), *by('red1', 'blue0', 'blue1', 'blue2', start=30),
         *by('red0', 'blue3', 'blue4', start=40))
DULL = ('red', *wipe('blue'))
# Up by two, and then one of them does it all.
THROWN = ('blue', *by('red0', 'blue0', 'blue1'), *by('blue2', 'red0', 'red1', 'red2', start=30),
          *by('blue3', 'red3', 'red4', start=40))
THEIR_CLUTCH = ('blue', *by('red0', *(f'blue{i}' for i in range(4))),
                *by('blue4', *(f'red{i}' for i in range(5)), start=40))
OUTPLAYED = ('blue', *wipe('red'))
LEFT_ALONE = ('blue', *by('red0', 'blue0', 'blue1'), *by('blue2', 'red0', 'red1', start=30),
              *by('blue3', 'red2', 'red3', start=36), (50, 'blue4', 'red4'))


# --- the words --------------------------------------------------------------

def test_a_headline_says_who_did_what_against_which_odds():
    _, _, told = match(CLUTCH, THREE, THEIR_CLUTCH, THROWN)
    clutch, three, theirs, thrown = (s.headlines[0] for s in told)
    assert clutch == 'Ming won a 1v5 from 1%'
    assert re.fullmatch(r'Alex got 3 kills, won from \d\d%', three)
    assert re.fullmatch(r'Enemy riot-blue4 won a 1v5, lost from 9\d%', theirs)
    assert re.fullmatch(r'Enemy riot-blue2 got 3 kills, lost from \d\d%', thrown)


def test_a_clutch_is_only_won_from_where_it_began():
    """At its worst the round was still somebody else's to win."""
    _, _, told = match(('red', *by('blue0', 'red2', 'red3', 'red4'), *by(
        'red1', 'blue0', 'blue1', 'blue2', start=30), (40, 'blue4', 'red1'),
        *by('red0', 'blue3', 'blue4', start=50)), CLUTCH)
    assert re.fullmatch(r'Ming won a 1v2, won from \d%', told[0].headlines[0])


def test_an_expected_win_has_no_odds():
    _, _, told = match(('red', *by('red0', 'blue0', 'blue1', 'blue2'),
                        *by('red1', 'blue3', 'blue4', start=30)), CLUTCH)
    assert told[0].headlines[0] == 'Ming got 3 kills'


def test_without_a_play_a_loss_says_how_good_it_looked():
    one_up = ('blue', (5, 'red0', 'blue0'), *((20 + 4 * i, f'blue{1 + i % 4}', f'red{i}')
                                              for i in range(5)))
    _, _, told = match(LEFT_ALONE, one_up, OUTPLAYED)
    assert told[0].headlines[0] == 'Lost from 5v3'
    assert re.fullmatch(r'Lost from \d\d%', told[1].headlines[0])
    # That one was never theirs to lose.
    assert told[2].headlines[0] == 'riot-red4 lost the 1v5'


def test_the_same_player_is_not_told_of_twice():
    _, _, told = match(CLUTCH, THROWN)
    assert not [h for h in told[0].headlines[1:] if 'Ming' in h]
    assert not [h for h in told[1].headlines[1:] if 'riot-blue2' in h]
    assert 'Lost from 5v3' in told[1].headlines


def test_a_round_without_times_is_left_as_it_was():
    replay, cast, _ = match(CLUTCH, DULL)
    replay['rounds'][1].update(timed=False, e=[])
    told = retold(replay, cast)
    assert (told[1].headlines, told[1].weight) == (stories(replay, cast)[1].headlines, 0)
    assert [s.number for s in to_watch(replay, cast, told)] == [1]


def test_the_match_page_says_the_same(monkeypatch):
    replay, cast, told = match(CLUTCH, THREE, THEIR_CLUTCH, THROWN, LEFT_ALONE)
    facts = Facts(replay)
    page = Page(facts, flow(replay, cast.us), facts.ranked(cast.us),
                facts.ranked(cast.us, ours=False), {i: cast.short(i) for i in range(10)},
                stories(replay, cast), Art())
    drawn = {text.words for text in written(monkeypatch, lambda: render_view('rounds', page))}
    for story in told:
        words, _, odds = re.sub('^Enemy ', '', story.headlines[0]).partition(', ')
        clutch = re.fullmatch(r'(.+) from (\d+%)', words)
        if clutch and 'won a' in words:
            words, odds = clutch[1], f'won from {clutch[2]}'
        name, _, deed = words.partition(' ')
        assert words in drawn or {name, deed} <= drawn, story.headlines[0]
        assert not odds or odds in drawn


# --- the choice -------------------------------------------------------------

def test_the_play_of_the_match_comes_first():
    """Also when two of us turned another round from further down."""
    together = ('red', *by('blue0', 'red2', 'red3', 'red4'), *(
        (30 + 3 * i, f'red{i % 2}', f'blue{i}') for i in range(5)))
    clutch = ('red', *((20 + 2 * i, *pair) for i, pair in enumerate((
        ('blue0', 'red1'), ('red2', 'blue0'), ('blue1', 'red2'), ('red3', 'blue1'), ('blue2', 'red3'),
        ('red4', 'blue2'), ('blue3', 'red4')))), *by('red0', 'blue3', 'blue4', start=40))
    replay, cast, told = match(clutch, THROWN, together)
    known = courses(Facts(replay), 'red')
    assert known[3].weight > known[1].weight and play_of_the_match(Facts(replay), 'red').round == 1
    assert [s.number for s in to_watch(replay, cast, told)] == [1, 2]
    assert max(told, key=lambda s: s.weight).number == 1


def test_the_other_one_is_the_loss_that_turned_the_most():
    """Not the one in which an enemy did well from the start."""
    aced = ('blue', *by('blue0', *(f'red{i}' for i in range(5))))
    assert watched(CLUTCH, aced, THROWN, OUTPLAYED) == [1, 3]


def test_there_are_always_two():
    assert watched(DULL, DULL) == [2, 1]
    assert watched(OUTPLAYED, THROWN) == [2, 1]
    assert watched(CLUTCH, THREE, DULL) == [1, 2]
    assert watched(DULL, ('red',), OUTPLAYED) == [1, 3]
    # As far as there are two to show.
    assert watched(DULL, ('red',), ('blue',)) == [1]
    assert watched(('red',), ('blue',)) == []


def test_two_of_a_kind_make_room_for_something_else():
    clutches = [CLUTCH, THEIR_CLUTCH]
    assert watched(*clutches, OUTPLAYED) == [1, 2]              # nothing else comes close
    # Kills instead of a second clutch, from nearly as good a position.
    close = ('blue', *by('red0', 'blue0', 'blue1', 'blue2'),
             *by('blue3', 'red0', 'red1', 'red2', 'red3', start=40), (60, 'blue4', 'red4'))
    replay, cast, told = match(*clutches, close)
    assert told[2].weight < told[1].weight and 'got 4 kills' in told[2].headlines[0]
    assert [s.number for s in to_watch(replay, cast, told)] == [1, 3]


@pytest.mark.parametrize('names', [{}, {'blue0': 'Sam'}])
def test_it_is_told_from_our_side(names):
    """Without anybody we know, that is whoever won."""
    _, cast, told = match(CLUTCH, THROWN, THROWN, names=names)
    assert cast.us == 'blue' and told[1].won
    assert told[0].headlines[0].startswith('Enemy riot-red0 won a 1v5, lost from 9')
