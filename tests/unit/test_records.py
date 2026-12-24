"""Which records a match breaks, from made-up games."""

from datetime import datetime, timedelta, timezone

import pytest

from award_player import Words
from match_awards import LINE, ROOM, TITLE, _fitting
from records import (GAMES, RECORD_KEYS, RECORDS, SQUAD_RECORDS, TOGETHER, Broken, History, broken,
                     matches_together)
from replay_chart import _font

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
NAMES = {'me': 'Bo', 'you': 'Kit', 'she': 'Lou'}


def game(n, **new):
    """The n-th game: 20 rounds, 10 kills, and nothing special about it."""
    return {'puuid': 'p', 'match_id': f'm{n}', 'started_at': (START + timedelta(hours=n)).isoformat(),
            'map': 'Haven', 'agent': 'Omen', 'team': 'Red', 'won': 1, 'rounds_played': 20,
            'kills': 10, 'deaths': 10, 'assists': 5, 'score': 4000,
            'headshots': 10, 'bodyshots': 40, 'legshots': 2, **new}


def fell(last, before=GAMES, who='me', others=None, rounds=None, **old):
    """What broke in a game after ``before`` like it, by who. ``old`` changes the
    first of those, and ``others`` are more players' games."""
    games = [game(n, **(old if n == 0 else {})) for n in range(before)]
    history = History({who: [*games, game(before, **last)], **(others or {})}, NAMES)
    return broken(f'm{before}', 'red', history, rounds or {})


def told(found, who='me'):
    return found and (found[who].title, found[who].words)


def test_more_than_ever_is_a_record_and_as_many_is_not():
    assert told(fell({'kills': 26}, kills=25)) == ('Personal best', '26 kills, was 25')
    assert fell({'kills': 25}, kills=25) == {}


def test_a_short_history_has_no_records():
    assert fell({'kills': 40, 'map': 'Bind', 'agent': 'Jett'}, before=GAMES - 1) == {}


def test_only_what_was_played_before_counts():
    """A recap that is made again later still says the same."""
    history = History({'me': [game(n) for n in range(GAMES)]
                       + [game(GAMES, kills=20), game(GAMES + 1, kills=30)]}, NAMES)
    assert told(broken(f'm{GAMES}', 'red', history, {})) == ('Personal best', '20 kills, was 10')
    assert told(broken(f'm{GAMES + 1}', 'red', history, {})) == ('Personal best', '30 kills, was 20')


def test_overtime_alone_makes_no_record():
    """29 kills in 30 rounds would have been 23 in 24."""
    assert fell({'kills': 29, 'rounds_played': 30}, kills=25) == {}
    assert told(fell({'kills': 33, 'rounds_played': 30}, kills=25))[1] == '33 kills, was 25'


@pytest.mark.parametrize('last,old,words', [
    ({'score': 7000}, {'score': 6000}, ('New high score', '350 ACS, was 300')),
    ({'score': 6080}, {'score': 6000}, None),               # 304 is hardly more
    ({'assists': 14}, {'assists': 13}, ('Most helpful yet', '14 assists, was 13')),
    ({'headshots': 25, 'bodyshots': 25}, {'headshots': 24, 'bodyshots': 26},
     ('Sharpest aim yet', '48% heads, was 46')),
    ({'headshots': 25, 'bodyshots': 10}, {}, None),         # too few hits to say
    ({'deaths': 21}, {'deaths': 20}, ('Personal worst', '21 deaths, was 20')),
    ({'legshots': 9}, {'legshots': 8}, ('Leg day record', '9 leg shots, was 8'))])
def test_what_there_are_records_in(last, old, words):
    assert (told(fell(last, **old)) or None) == words


def test_a_worst_is_a_tease_and_a_best_comes_first():
    assert fell({'deaths': 21})['me'].tease
    both = fell({'deaths': 21, 'kills': 30, 'score': 9000})
    assert told(both) == ('Personal best', '30 kills, was 10') and not both['me'].tease


@pytest.mark.parametrize('where,title', [('map', 'Best Bind yet'), ('agent', 'Best Bind yet')])
def test_the_best_on_a_map_or_with_an_agent(where, title):
    def mine(before, kills):
        games = [game(0, kills=40), *(game(n, **{where: 'Bind'}) for n in range(1, before + 1)),
                 game(before + 1, kills=kills, **{where: 'Bind'})]
        return broken(f'm{before + 1}', 'red', History({'me': games}, NAMES), {})
    assert told(mine(20, 12)) == (title, '12 kills, was 10')
    assert mine(20, 11) == mine(19, 30) == {}               # hardly more, and too few games


def test_a_game_without_a_known_map_is_the_best_on_none():
    assert told(fell({'kills': 30, 'map': None}, kills=40, agent='Jett')) == (
        'Best Omen yet', '30 kills, was 10')


def many(who, n, **best):
    return {who: [game(k, match_id=f'{who}{k}', **(best if k == 0 else {})) for k in range(n)]}


def test_the_best_of_the_whole_server_and_whose_it_was():
    others = {**many('you', 100, kills=30), **many('she', 100)}
    assert told(fell({'kills': 31}, others=others)) == (
        'Server record', ('31 kills, 30 by Kit', '31 kills, was 30'))
    assert told(fell({'kills': 36}, others=others, kills=35)) == ('Server record', '36 kills, was 35')
    # Between two it would only be who of them is better.
    assert told(fell({'kills': 31}, others=many('you', 200, kills=30)))[0] == 'Personal best'


def test_a_map_has_a_record_too():
    others = {**many('you', 100, kills=30, map='Bind'), **many('she', 100, kills=20)}
    assert told(fell({'kills': 25}, others=others, kills=28, map='Bind')) == (
        'Haven record', ('25 kills, 20 by Lou', '25 kills, was 20'))


def test_only_one_can_hold_the_server_record():
    """Both had more than anybody before. The other one still has their own best."""
    others = {**many('she', 100), 'you': [*many('you', 100)['you'], game(GAMES, kills=32)]}
    found = fell({'kills': 31}, others=others)
    assert told(found, 'you')[0] == 'Server record' and told(found)[0] == 'Personal best'


def test_the_other_team_is_not_in_it():
    others = {'you': [*many('you', 100)['you'], game(GAMES, kills=30, team='Blue')]}
    assert 'you' not in fell({'kills': 31}, others=others)


# ---------------------------------------------------------------------------
# The squad
# ---------------------------------------------------------------------------

def played(results, **last):
    """The games of two who always play together, by result: w, l or d."""
    rows = [game(n, won={'w': 1, 'l': 0, 'd': None}[won]) for n, won in enumerate(results)]
    rows[-1].update(last)
    return {'me': rows, 'you': rows}


def squad(results, rounds=None, **last):
    found = broken(f'm{len(results) - 1}', 'red', History(played(results, **last), NAMES),
                   rounds or {}).get(None)
    return found and (found.key, found.words[0], found.tease)


LONG = 'wl' * 30                # sixty matches without two of the same in a row


@pytest.mark.parametrize('results,expected', [
    (LONG + 'w', None),
    (LONG + 'ww', ('team:record_wins', '2 matches, was 1', False)),
    (LONG + 'www', ('team:record_wins', '3 matches, was 1', False)),    # not 2, that's the same run
    (LONG + 'wwwlww', None),
    (LONG + 'wdw', None),                                               # a draw ends it
    (LONG + 'l', ('team:record_losses', '2 Ls in a row, was 1', True)),
    ('wl' * 10 + 'ww', None)])                                          # not enough matches
def test_wins_and_losses_in_a_row(results, expected):
    assert squad(results) == expected


def test_the_longest_match():
    assert squad(LONG + 'w', rounds_played=30) == (
        'team:record_length', '30 rounds, was 20', False)


def rounds_of(results, last, usual='brrb' * 5):
    names = {'r': 'red', 'b': 'blue', '-': None}
    return {f'm{n}': [names[won] for won in (last if n == len(results) - 1 else usual)]
            for n in range(len(results))}


@pytest.mark.parametrize('won,last,expected', [
    ('w', 'rrrrrrbbrb', ('team:record_rounds', '6 rounds, was 2', False)),
    ('w', 'bbb-brrrrr', ('team:record_comeback', 'from 4 down, was 1', False)),
    ('l', 'rrbrrbbbbb', ('team:record_throw', '3 up and lost, was 1', True)),
    ('w', 'rbrbrbrbrb', None)])
def test_what_happened_in_the_rounds(won, last, expected):
    """Before it, each side was one round up at some point and never more, and won
    two in a row."""
    results = LONG + ('' if won == 'w' else 'w') + won
    assert squad(results, rounds_of(results, last)) == expected


def test_rounds_that_are_not_known():
    results = LONG + 'w'
    rounds = rounds_of(results, 'r' * 13)
    assert squad(results, {k: r for k, r in rounds.items() if k != 'm60'}) is None
    few = dict(list(rounds.items())[-TOGETHER:])            # with the last one, one too few
    assert squad(results, few) is None


def test_together_is_two_of_us_on_one_team():
    games = {'me': [game(0), game(1), game(2)], 'you': [game(1), game(2, team='Blue'), game(3)]}
    assert [match.id for match in matches_together(games)] == ['m1']


# ---------------------------------------------------------------------------
# The words
# ---------------------------------------------------------------------------

MAPS = ('Abyss', 'Ascent', 'Bind', 'Breeze', 'Corrode', 'Fracture', 'Haven', 'Icebox', 'Lotus',
        'Pearl', 'Split', 'Summit', 'Sunset')


def fits(words: Words, font=LINE):
    text = words if font == TITLE else _fitting(words)
    return _font(*font).getlength(text) <= ROOM


def test_there_is_room_for_every_record():
    for record in RECORDS:
        most = 600 if 'ACS' in record.words else 50
        assert fits(f'{record.words.format(most)}, was {most - 1}'), record
        for name in MAPS + ('Brimstone', 'Deadlock'):
            assert fits(record.title.format(map=name, agent=name), TITLE), record
    for record in SQUAD_RECORDS:
        assert fits(record.title, TITLE)
        assert fits(tuple(words.format(12, 11) for words in record.words)), record


def test_every_record_has_its_own_key_and_mark():
    everything = [*RECORDS, *SQUAD_RECORDS]
    assert len(RECORD_KEYS) == len(everything) == len({record.mark for record in everything})
    assert Broken._fields[:3] == ('key', 'mark', 'title')
