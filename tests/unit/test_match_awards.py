"""Accolades: two each, always true, and the first one never a put-down."""

import re

import pytest

import match_awards
from match_awards import _KIND, EACH, GUNS, RULES, Award, Moment, _moments, _of_the_team, accolades
from match_facts import Facts
from round_replay import build
from tests.matches import game, scored, wipe
from tests.replays import raw_match

RED = list(range(5))


def named(i):
    return f"player {i}"


def give(raw, squad=RED):
    """What each of the squad gets, by index."""
    facts = Facts(build(raw))
    given = accolades(facts, facts.team[squad[0]], squad, named)
    return facts, {i: theirs for i, theirs in given.items() if i is not None}


def texts(theirs):
    return {award.title: award.text for award in theirs}


SHAPES = ['r', 'b' * 13, 'rb' * 15 + 'rr', 'r' * 13, 'bbrbrrbrbrbrrrrrbbr']
TEASES = {rule.key for rule in RULES if rule.tease}


def armed(raw, gun, killer):
    for rnd in raw['rounds']:
        for stats in rnd['player_stats']:
            for kill in stats['kill_events']:
                if kill['killer_puuid'] == killer:
                    kill['damage_weapon_name'] = gun
    return raw


@pytest.mark.parametrize('results', SHAPES)
def test_everyone_gets_something_and_no_two_are_the_same(results):
    for squad in (RED, list(range(5, 10)), [3], [1, 4]):
        _, given = give(game(results), squad)
        assert sorted(given) == sorted(squad)
        assert all(1 <= len(theirs) <= EACH for theirs in given.values())
        keys = [a.key for theirs in given.values() for a in theirs if a.key != 'support']
        assert len(set(keys)) == len(keys)
        assert all(a.title and a.text and a.mark for theirs in given.values() for a in theirs)


def test_a_full_match_has_two_for_everyone():
    for results in ('rb' * 12, 'bbrbrrbrbrbrrrrrbbr'):
        assert {len(theirs) for theirs in give(game(results))[1].values()} == {EACH}


@pytest.mark.parametrize('results', SHAPES)
def test_one_players_two_are_about_different_things(results):
    for squad in (RED, list(range(5, 10))):
        for first, *more in give(game(results), squad)[1].values():
            for second in more:
                assert first.text != second.text
                assert _KIND.get(first.key, first.key) != _KIND.get(second.key, second.key)


def test_no_match_no_accolades():
    facts = Facts({**build(game('r')), 'rounds': []})
    assert accolades(facts, 'red', RED, named) == {}


def test_an_award_goes_to_whoever_did_it_most():
    """red0 opens every round, red3 answers every death within the window."""
    rounds = [('red', (5, 'red0', f'blue{n % 4}'), (10, 'blue4', 'red1'), (11, 'red3', 'blue4'))
              for n in range(13)]
    facts, given = give(scored(raw_match(*rounds)))
    assert 'trades' in {award.key for award in given[3]}
    assert 'trades' not in {award.key for award in given[0]}
    assert 'first_kills' not in {award.key for award in given[3]}
    first = next(rule for rule in RULES if rule.key == 'first_kills')
    # Of all five, only red0 has what that rule counts.
    assert sum(k.opening for k in facts.kills if k.killer == 0) == 13 >= first.least


def test_an_ace_is_always_told():
    raw = scored(raw_match(*[('red', *wipe('blue', n)) for n in range(4)],
                           ('red', *((5 + k, 'red2', f'blue{k}') for k in range(5)))))
    _, given = give(raw)
    assert given[2][0][1:3] == ('Ace', '5 kills in round 5')


def test_a_clutch_names_its_size_and_round():
    raw = scored(raw_match(
        ('red', *wipe('blue')),
        ('red', *((5 + k, 'blue0', f'red{k}') for k in range(4)),
         (20, 'red4', 'blue0'), (30, 'red4', 'blue1'), (40, 'red4', 'blue2'),
         (50, 'red4', 'blue3'), (60, 'red4', 'blue4'))))
    assert texts(give(raw)[1][4]) == {'Clutch gene': 'won a 1v5 in round 2',
                                      'Ace': '5 kills in round 2'}


def test_a_favourite_gun_gets_a_title_of_its_own():
    _, given = give(armed(game('rb' * 7), 'Marshal', 'red1'))
    assert re.fullmatch(r'\d+ Marshal kills', texts(given[1])['Marshal law'])
    assert 'Vandal' not in GUNS and 'Phantom' not in GUNS


def test_numbers_in_an_award_are_the_players_own():
    """Whatever the award, a count it names can't be more than there was."""
    facts, given = give(game('bbrbrrbrbrbrrrrrbbr'))
    for i, award in ((i, award) for i, theirs in given.items() for award in theirs):
        kills = re.search(r'(\d+) kills', award.text)
        if kills and 'set up' not in award.text:
            assert int(kills.group(1)) <= facts.lines[i].kills, award


def test_names_come_last_so_a_number_never_follows_one():
    """After a name written from right to left it would end up on the other side."""
    for results in ('rb' * 13, 'r' * 13, 'bbrbrrbrbrbrrrrrbbr'):
        for award in (a for theirs in give(game(results))[1].values() for a in theirs):
            if 'player' in award.text:
                assert re.search(r'player \d$', award.text), award.text


def test_what_comes_first_never_makes_fun_of_a_bad_game():
    """The deaths, the misses and the lost rounds can only come second."""
    for results in SHAPES:
        for squad in (RED, list(range(5, 10))):
            assert not TEASES & {theirs[0].key for theirs in give(game(results), squad)[1].values()}


def test_a_tease_comes_second():
    """red1 is the first to die in every round of a match, which is worth a smile."""
    _, given = give(scored(raw_match(*[
        ('blue', (5, f'blue{n % 5}', 'red1'), *((20 + k, f'blue{k}', f'red{p}')
                                                for k, p in enumerate((0, 2, 3, 4))))
        for n in range(13)])))
    assert TEASES & {award.key for award in given[1][1:]}


def test_a_tease_needs_something_unusual():
    """One early death is nothing to tell anybody about."""
    _, given = give(scored(raw_match(('blue', *wipe('red')), *[('red', *wipe('blue'))] * 12)))
    assert 'first_deaths' not in {award.key for theirs in given.values() for award in theirs}


def test_without_every_kill_only_the_scoreboard_counts():
    raw = game('rrrrrbbbbbrrr')
    raw['rounds'][3]['player_stats'][3]['kill_events'][0]['kill_time_in_round'] = None
    facts, given = give(raw)
    assert not facts.complete and sorted(given) == RED      # and still nobody is left out
    assert {a.key for theirs in given.values() for a in theirs} <= {
        'damage', 'casts', 'taken', 'spent', 'support'}


def clutch(who, *others):
    return ('red', *((5 + k, 'blue0', p) for k, p in enumerate(others)),
            *((20 + 10 * k, who, f'blue{k}') for k in range(5)))


def test_a_second_clutch_is_told_too():
    """Only one of the two can be the clutch player, and both won one."""
    _, given = give(scored(raw_match(clutch('red4', 'red0', 'red1', 'red2', 'red3'),
                                     clutch('red3', 'red0', 'red1', 'red2', 'red4'))))
    for i, number in ((4, 1), (3, 2)):
        assert {f'won a 1v5 in round {number}', f'5 kills in round {number}'} & {
            award.text for award in given[i]}


def test_an_ace_is_not_told_twice():
    """It is also the most kills in a round, and one of the multikills."""
    _, given = give(scored(raw_match(*[
        ('red', *((5 + k, 'red2', f'blue{k}') for k in range(5)))] * 4)))
    assert len({'ace', 'army', 'multikills', 'doubles', 'hat_trick', 'double'}
               & {award.key for award in given[2]}) == 1


# ---------------------------------------------------------------------------
# The whole team
# ---------------------------------------------------------------------------

def moments(replay, team):
    return {m.award.key: m.award.text for m in _moments(Facts(replay), team)}


@pytest.mark.parametrize('results', SHAPES)
def test_there_is_always_something_about_the_team(results):
    for team in ('red', 'blue'):
        found = _of_the_team(Facts(build(game(results))), team)
        assert 1 <= len(found) <= EACH and len({award.key for award in found}) == len(found)
        assert all(award.key.startswith('team:') and award.mark for award in found)
        assert found[0].key not in ('team:robbed', 'team:no_pistols')


def test_a_team_is_told_of_what_stands_out_most(monkeypatch):
    def moment(strength, key, tease=False):
        return Moment(strength, Award(key, key, key), tease)

    def picked(*found):
        monkeypatch.setattr(match_awards, '_moments', lambda facts, team: list(found))
        return [award.key for award in _of_the_team(Facts(build(game('rb'))), 'red')]
    good, better, bad = moment(-.5, 'good'), moment(1, 'better'), moment(2, 'bad', True)
    assert picked(good, better) == ['better', 'good']
    assert picked(good, bad, better) == ['better', 'bad']       # which never comes first
    assert picked(bad) == ['team:effort', 'bad']
    assert picked() == ['team:effort']


def test_a_heist_for_one_team_is_a_robbery_for_the_other():
    replay = build(game('rrb'))
    for rnd, (ours, theirs) in zip(replay['rounds'], ((1000, 2000), (800, 4000), (500, 5000))):
        rnd['buy'] = [(ours, 0)] * 5 + [(theirs, 0)] * 5
    assert moments(replay, 'red')['team:heist'] == "won round 2, 16k poorer"
    blue = moments(replay, 'blue')
    assert blue['team:robbed'] == "lost round 2, 16k richer"
    assert 'team:heist' not in blue                 # they had more in the round they won
    replay['rounds'][1]['buy'] = None               # and nobody would call round 1 a robbery
    assert moments(replay, 'red')['team:heist'] == "won round 1, 5k poorer"
    assert 'team:robbed' not in moments(replay, 'blue')


def test_pistol_rounds_untouched_rounds_and_a_run():
    raw = raw_match(*[('red', (5, 'red0', 'blue0'))] * 3, *[('blue', *wipe('red'))] * 9,
                    ('red', *wipe('blue')), *[('blue', *wipe('red'))] * 3)
    ours, theirs = (moments(build(scored(raw)), team) for team in ('red', 'blue'))
    assert ours['team:sweep'] == "won both pistol rounds"
    assert ours['team:untouched'] == "won 4 rounds without a death"
    assert ours['team:run'] == "won 3 rounds in a row"
    assert theirs['team:no_pistols'] == "lost both pistol rounds"
    assert theirs['team:run'] == "won 9 rounds in a row"
    assert not {'team:sweep', 'team:no_pistols'} & {*moments(build(game('r' * 12)), 'red')}


def test_moments_of_opening_duels_and_trades():
    """They name one round or run. How many there were in all is said elsewhere."""
    behind = ('red', (5, 'blue0', 'red0'), (6, 'red1', 'blue0'), (10, 'blue1', 'red1'),
              (11, 'red2', 'blue1'), (30, 'blue2', 'red2'), (50, 'red3', 'blue2'),
              (70, 'red3', 'blue3'), (90, 'red3', 'blue4'))
    ours = moments(build(scored(raw_match(*[('red', *wipe('blue'))] * 4, behind))), 'red')
    assert ours['team:first'] == "4 first kills in a row paid off"
    assert ours['team:traded'] == "traded 2 teammates in round 5"
    three = ('red', *((5 + 20 * k, 'blue0', f'red{k}') for k in range(3)),
             *((100 + 20 * k, 'red4', f'blue{k}') for k in range(5)))
    assert moments(build(scored(raw_match(three))), 'red')['team:odds'] == (
        "3 players down, won round 1")
    assert 'team:odds' not in moments(build(game('b' * 5)), 'red')
