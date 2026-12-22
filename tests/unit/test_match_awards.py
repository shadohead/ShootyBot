"""Awards: one each, always true, and never a put-down."""

import re

import pytest

from match_awards import GUNS, RULES, awards, more, upset
from match_facts import Facts
from round_replay import build
from tests.matches import game, scored, wipe
from tests.replays import raw_match

RED = list(range(5))


def named(i):
    return f"player {i}"


def give(raw, squad=RED):
    facts = Facts(build(raw))
    return facts, awards(facts, squad, named)


def armed(raw, gun, killer):
    for rnd in raw['rounds']:
        for stats in rnd['player_stats']:
            for kill in stats['kill_events']:
                if kill['killer_puuid'] == killer:
                    kill['damage_weapon_name'] = gun
    return raw


@pytest.mark.parametrize('results', ['r', 'b' * 13, 'rb' * 15 + 'rr', 'r' * 13, 'bbrbrrbrbrbrrrrrbbr'])
def test_everyone_gets_one_and_no_two_are_the_same(results):
    for squad in (RED, list(range(5, 10)), [3], [1, 4]):
        _, given = give(game(results), squad)
        assert sorted(given) == sorted(squad)
        keys = [a.key for a in given.values() if a.key != 'support']
        assert len(set(keys)) == len(keys)
        assert all(a.title and a.text for a in given.values())


def test_no_match_no_awards():
    facts = Facts({**build(game('r')), 'rounds': []})
    assert awards(facts, RED, named) == {}


def test_an_award_goes_to_whoever_did_it_most():
    """red0 opens every round, red3 answers every death within the window."""
    rounds = [('red', (5, 'red0', f'blue{n % 4}'), (10, 'blue4', 'red1'), (11, 'red3', 'blue4'))
              for n in range(13)]
    facts, given = give(scored(raw_match(*rounds)))
    assert given[3].key in ('trades', 'victim', 'giant')
    assert given[0].key != 'trades' and given[3].key != 'first_kills'
    first = next(rule for rule in RULES if rule.key == 'first_kills')
    # Of all five, only red0 has what that rule counts.
    assert sum(k.opening for k in facts.kills if k.killer == 0) == 13 >= first.least


def test_an_ace_is_always_told():
    raw = scored(raw_match(*[('red', *wipe('blue', n)) for n in range(4)],
                           ('red', *((5 + k, 'red2', f'blue{k}') for k in range(5)))))
    _, given = give(raw)
    assert (given[2].title, given[2].text) == ('Ace', '5 kills in round 5')


def test_a_clutch_names_its_size_and_round():
    raw = scored(raw_match(
        ('red', *wipe('blue')),
        ('red', *((5 + k, 'blue0', f'red{k}') for k in range(4)),
         (20, 'red4', 'blue0'), (30, 'red4', 'blue1'), (40, 'red4', 'blue2'),
         (50, 'red4', 'blue3'), (60, 'red4', 'blue4'))))
    texts = {a.title: a.text for a in give(raw)[1].values()}
    assert texts.get('Clutch gene', texts.get('Ace')) in ('won a 1v5 in round 2', '5 kills in round 2')


def test_a_favourite_gun_gets_a_title_of_its_own():
    _, given = give(armed(game('rb' * 7), 'Marshal', 'red1'))
    assert given[1].title == 'Marshal law' and re.fullmatch(r'\d+ Marshal kills', given[1].text)
    assert 'Vandal' not in GUNS and 'Phantom' not in GUNS


def test_numbers_in_an_award_are_the_players_own():
    """Whatever the award, a count it names can't be more than there was."""
    facts, given = give(game('bbrbrrbrbrbrrrrrbbr'))
    for i, award in given.items():
        kills = re.search(r'(\d+) kills', award.text)
        if kills and 'set up' not in award.text:
            assert int(kills.group(1)) <= facts.lines[i].kills, award


def test_names_come_last_so_a_number_never_follows_one():
    """After a name written from right to left it would end up on the other side."""
    for results in ('rb' * 13, 'r' * 13, 'bbrbrrbrbrbrrrrrbbr'):
        for award in give(game(results))[1].values():
            if 'player' in award.text:
                assert re.search(r'player \d$', award.text), award.text


def test_nothing_in_the_rules_makes_fun_of_a_bad_game():
    """The deaths, the misses and the lost rounds stay out of it."""
    words = ' '.join(rule.title for rule in RULES).lower()
    assert not re.search(r'worst|fewest|feeder|least|bottom|died|lost', words)


def test_without_every_kill_only_the_scoreboard_counts():
    raw = game('rrrrrbbbbbrrr')
    raw['rounds'][3]['player_stats'][3]['kill_events'][0]['kill_time_in_round'] = None
    facts, given = give(raw)
    assert not facts.complete
    assert {a.key for a in given.values()} <= {'damage', 'casts', 'taken', 'spent'}
    assert given and len(given) < 5         # and nobody gets a made-up one


# ---------------------------------------------------------------------------
# What else stood out
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('results', ['r', 'b' * 13, 'rb' * 15 + 'rr', 'bbrbrrbrbrbrrrrrbbr'])
def test_more_never_repeats_the_awards_or_itself(results):
    for squad in (RED, list(range(5, 10)), [3]):
        facts, given = give(game(results), squad)
        lines = more(facts, squad, named, given)
        assert len(lines) <= 3
        assert len({i for i, _ in lines}) == len({a.key for _, a in lines}) == len(lines)
        assert not {(i, a.text) for i, a in lines} & {(i, a.text) for i, a in given.items()}


def test_a_second_clutch_is_told_too():
    """Only one of the two can have the award, and both won one."""
    def clutch(who, *others):
        return ('red', *((5 + k, 'blue0', p) for k, p in enumerate(others)),
                *((20 + 10 * k, who, f'blue{k}') for k in range(5)))
    raw = scored(raw_match(clutch('red4', 'red0', 'red1', 'red2', 'red3'),
                           clutch('red3', 'red0', 'red1', 'red2', 'red4')))
    facts, given = give(raw)
    told = {(i, a.text) for i, a in [*given.items(), *more(facts, RED, named, given)]}
    for i, number in ((4, 1), (3, 2)):
        assert {(i, f'won a 1v5 in round {number}'), (i, f'5 kills in round {number}')} & told


def test_an_ordinary_match_has_nothing_more_to_tell():
    facts, given = give(game('r'))
    assert more(facts, RED, named, given) == []
    assert more(Facts({**build(game('r')), 'rounds': []}), RED, named, {}) == []


def test_an_upset_is_the_round_won_against_the_most_gear():
    replay = build(game('rrb'))
    for rnd, (ours, theirs) in zip(replay['rounds'], ((1000, 3000), (800, 4000), (500, 5000))):
        rnd['buy'] = [(ours, 0)] * 5 + [(theirs, 0)] * 5
    assert upset(Facts(replay), 'red') == "won round 2 with 16,000 credits less gear"
    assert upset(Facts(replay), 'blue') is None     # they had more in the round they won
    replay['rounds'][1]['buy'] = None               # and round 1 wasn't unusual
    assert upset(Facts(replay), 'red') is None
