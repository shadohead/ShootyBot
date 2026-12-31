"""Accolades: two each, always true, and the first one never a put-down."""

import re
from datetime import datetime
from random import Random

import pytest

import match_awards
from award_player import Player, play
from award_rules import (ALIKE, ALL_AWARD_KEYS, ANY_SQUAD, ANYBODY, PERSONAL, RULES, SQUAD_RULES,
                         alike)
from award_squad import Squad
from match_awards import (EACH, LINE, ROOM, TITLE, Award, _award, _fitting, _of_the_squad,
                          accolades)
from match_facts import Facts
from records import RECORD_KEYS, RECORDS, SQUAD_RECORDS, Broken
from replay_chart import _font
from round_replay import build
from tests.matches import game, scored, wipe
from tests.replays import AGENTS, PLAYERS, raw_match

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
        assert all(len(theirs) == EACH for theirs in given.values())
        # Only what can be said of anybody is ever said of two.
        keys = [a.key for theirs in given.values() for a in theirs
                if a.key not in ('support', 'taken')]
        assert len(set(keys)) == len(keys)
        assert all(a.title and a.text and a.mark for theirs in given.values() for a in theirs)


@pytest.mark.parametrize('results', SHAPES)
def test_one_players_two_are_about_different_things(results):
    for squad in (RED, list(range(5, 10))):
        for first, *more in give(game(results), squad)[1].values():
            for second in more:
                assert first.text != second.text
                assert not alike(first.key, second.key)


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
    assert texts(give(raw)[1][4]) == {'Clutch gene': 'won a 1v5, round 2',
                                      'Ace': '5 kills in round 2'}


def test_the_play_of_the_match_says_how_unlikely_it_was():
    """In a close match a clutch is worth more than in one that was over."""
    raw = scored(raw_match(*[('red', *wipe('blue')), ('blue', *wipe('red'))] * 11,
                           ('red', *((5 + k, 'blue0', f'red{k}') for k in range(4)),
                            *((30 + 10 * k, 'red4', f'blue{k}') for k in range(5)))))
    facts = Facts(build(raw))
    found = {i: play(Player(facts, i, named)) for i in range(10)}
    assert [i for i in RED if found[i]] == [4]
    # What the other team did best is theirs.
    assert all(found[i] is None for i in range(5, 10))
    assert re.fullmatch(r'won a 1v5 from \d+%', _fitting(found[4][1]))


def test_kills_that_turned_the_match_say_what_the_odds_were():
    raw = scored(raw_match(*[('red', *wipe('blue')), ('blue', *wipe('red'))] * 11,
                           ('red', *((5 + k, 'blue0', f'red{k}') for k in range(3)),
                            *((30 + 5 * k, 'red4', f'blue{k}') for k in range(4)),
                            (60, 'red3', 'blue4'))))
    value, words = play(Player(Facts(build(raw)), 4, named))
    assert value >= 50 and re.fullmatch(r'4 kills at \d+% odds', _fitting(words))


def test_nobody_gets_the_play_of_the_match_and_what_it_was():
    for key in ('clutch', 'ace', 'army', 'hat_trick', 'ninja'):
        assert alike('play', key) and alike(key, 'play')
    assert not alike('clutch', 'ace') and not alike('play', 'streak')
    assert alike('kneecaps', 'legs') and alike('legs', 'record:legs')


def test_a_favourite_gun_gets_a_title_of_its_own():
    _, given = give(armed(game('rb' * 7), 'Marshal', 'red1'))
    assert re.fullmatch(r'\d+ Marshal kills', texts(given[1])['Marshal law'])


def test_numbers_in_an_award_are_the_players_own():
    """Whatever the award, a count it names can't be more than there was."""
    facts, given = give(game('bbrbrrbrbrbrrrrrbbr'))
    for i, award in ((i, award) for i, theirs in given.items() for award in theirs):
        kills = re.search(r'(\d+) kills', award.text)
        if kills:
            assert int(kills.group(1)) <= facts.lines[i].kills, award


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
        rule.key for rule in RULES if rule.totals} | {'support'}


def clutch(who, *others):
    return ('red', *((5 + k, 'blue0', p) for k, p in enumerate(others)),
            *((20 + 10 * k, who, f'blue{k}') for k in range(5)))


def test_a_second_clutch_is_told_too():
    """Only one of the two can be the clutch player, and both won one."""
    _, given = give(scored(raw_match(clutch('red4', 'red0', 'red1', 'red2', 'red3'),
                                     clutch('red3', 'red0', 'red1', 'red2', 'red4'))))
    for i, number in ((4, 1), (3, 2)):
        assert {f'won a 1v5, round {number}', f'5 kills in round {number}'} & {
            award.text for award in given[i]}


@pytest.mark.parametrize('gap,told', [(8, False), (9, False), (10, True), (23, True)])
def test_a_few_kills_behind_the_same_agent_is_no_temu(gap, told):
    rule = next(rule for rule in RULES if rule.key == 'temu')
    assert (gap >= rule.least and rule.strength(gap, 24) >= 0) is told


def test_an_ace_is_not_told_twice():
    """It is also the most kills in a round, and one of the multikills."""
    _, given = give(scored(raw_match(*[
        ('red', *((5 + k, 'red2', f'blue{k}') for k in range(5)))] * 4)))
    assert len({'ace', 'army', 'multikills', 'hat_trick', 'blink'}
               & {award.key for award in given[2]}) == 1


# ---------------------------------------------------------------------------
# The whole squad
# ---------------------------------------------------------------------------

SQUAD_TEASES = {rule.key for rule in SQUAD_RULES if rule.tease}


@pytest.mark.parametrize('results', SHAPES)
def test_there_are_always_two_about_the_squad(results):
    for team in ('red', 'blue'):
        found = _of_the_squad(Squad(Facts(build(game(results))), team, named))
        assert len({award.key for award in found}) == len(found) == EACH or results == 'r'
        assert all(award.key.startswith('team:') and award.mark for award in found)
        assert found[0].key not in SQUAD_TEASES


def test_a_squad_is_told_of_what_stands_out_most(monkeypatch):
    def rule(key, value, tease=False):
        return SQUAD_RULES[0]._replace(key=key, title=key, find=lambda squad: (value, key),
                                       usual=1, great=2, least=.1, most=9, tease=tease)

    def picked(*rules):
        monkeypatch.setattr(match_awards, 'SQUAD_RULES', rules)
        squad = Squad(Facts(build(game('rb'))), 'red', named)
        return [award.key for award in _of_the_squad(squad)]
    good, better, bad = rule('good', .5), rule('better', 2), rule('bad', 3, True)
    assert picked(good, better) == ['better', 'good']
    assert picked(good, bad, better) == ['better', 'bad']       # which never comes first
    assert picked(bad) == ['team:effort', 'bad']
    assert picked(bad, rule('worse', 4, True)) == ['team:effort', 'worse']
    assert picked(good, rule('meh', .9, True)) == ['good', 'team:effort']
    assert picked() == ['team:effort']


def test_the_squad_is_told_how_late_it_was():
    def keys(started):
        facts = Facts(build(game('rb' * 7)))
        return {a.key for a in accolades(facts, 'red', RED, named, started)[None]}
    assert 'team:bedtime' in keys(datetime(2026, 12, 24, 1, 30))
    assert 'team:bedtime' not in keys(datetime(2026, 12, 24, 20, 30)) | keys(None)


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

def record(key, tease=False):
    return Broken(key, '🏆', key, ('a line that no card has room for, however small', key), tease)


def test_a_best_comes_first_and_a_worst_second():
    facts = Facts(build(game('bbrbrrbrbrbrrrrrbbr')))
    records = {0: record('best'), 1: record('worst', True), None: record('team:best')}
    given = accolades(facts, 'red', RED, named, None, records)
    assert given[0][0] == Award('best', 'best', 'best', '🏆')
    assert (given[1][1].key, given[None][0].key) == ('worst', 'team:best')
    assert {len(theirs) for theirs in given.values()} == {EACH}
    assert not TEASES & {theirs[0].key for i, theirs in given.items() if i is not None}
    # Everybody else has what they would have had, or something that became free.
    keys = [award.key for theirs in given.values() for award in theirs]
    assert len(set(keys)) == len(keys)


def test_the_worst_of_a_squad_comes_second():
    facts = Facts(build(game('bbrbrrbrbrbrrrrrbbr')))
    given = accolades(facts, 'red', RED, named, None, {None: record('team:worst', True)})
    assert given[None][1].key == 'team:worst' and given[None][0].key not in SQUAD_TEASES


def test_a_record_is_not_told_twice():
    """Thirteen rounds in a row are also the longest run of the match."""
    facts = Facts(build(game('r' * 13)))
    assert 'team:run' in {award.key for award in accolades(facts, 'red', RED, named)[None]}
    given = accolades(facts, 'red', RED, named, None, {None: record('team:record_rounds')})
    assert given[None][0].key == 'team:record_rounds' and given[None][1].key != 'team:run'


# ---------------------------------------------------------------------------
# The words, and the room there is for them
# ---------------------------------------------------------------------------

ALL_AGENTS = ('Astra', 'Breach', 'Brimstone', 'Chamber', 'Clove', 'Cypher', 'Deadlock', 'Fade',
              'Gekko', 'Harbor', 'Iso', 'Jett', 'KAY/O', 'Killjoy', 'Neon', 'Omen', 'Phoenix',
              'Raze', 'Reyna', 'Sage', 'Skye', 'Sova', 'Tejo', 'Viper', 'Vyse', 'Waylay', 'Yoru')
WIDEST = 'W' * 16                       # the longest name there can be
WEAPONS = ('Vandal', 'Phantom', 'Operator', 'Sheriff', 'Judge', 'Odin', 'Marshal', 'Outlaw',
           'Guardian', 'Spectre', 'Stinger', 'Bulldog', 'Bucky', 'Warden', 'Ghost', 'Melee', None)


def wide(text, font):
    return _font(*font).getlength(text)


def lively(seed):
    """A made-up match in which about anything can happen, and more of it than in a
    real one: long, lopsided, with every gun, rich and poor, near and far."""
    r = Random(seed)
    star, lazy, better = r.choice(PLAYERS), r.choice(PLAYERS), r.choice(('red', 'blue'))
    favourite, loyal, much = r.choice(WEAPONS), r.choice((.5, .97)), r.random() / 2
    played, n = [], r.choice((3, 13, 20, 24, 36))
    comeback = r.random() < .2          # after losing the first twelve
    for number in range(n):
        won = number >= 12 if comeback else r.random() < .5 + much
        winner = better if won else 'blue' if better == 'red' else 'red'
        loser, alive, events, t, planted = 'rb'[winner == 'red'], list(PLAYERS), [], 1.3, None
        attack = 'rb'[12 <= number < 24]
        defend = 'br'[12 <= number < 24]
        if r.random() < .4:
            t = planted = r.choice((20, 60, 99.9))
            events.append((t, 'plant', r.choice([p for p in PLAYERS if p[0] == attack])))
        while any(p[0] == loser for p in alive) and len(alive) > 1:
            t = round(t + r.choice((0, .3, 1, 4, 12)), 1)
            if planted and t > planted + 44:
                break
            killer = star if star in alive and r.random() < .6 else r.choice(alive)
            foes = [p for p in alive if p[0] != killer[0]]
            if not foes or r.random() < .02:
                foes = [p for p in alive if p != killer]
            if killer == lazy and r.random() < .9:
                continue
            victim = lazy if lazy in foes and r.random() < .5 else r.choice(foes)
            events.append((t, killer, victim))
            alive.remove(victim)
            if r.random() < .05 and any(p[0] == killer[0] for p in alive):
                events.append((round(t + 2, 1), victim, killer))    # from the grave
                alive.remove(killer)
        left = [p for p in alive if p[0] == defend]
        if planted and winner[0] == defend and left:
            events.append((planted + 44.4, 'defuse', left[0]))
        elif planted:
            events += [(planted + 45.1, p, p) for p in left[:2]]
        played.append((winner, *events))
    raw = raw_match(*played)
    places = [{'x': x, 'y': y} for x in (0, 900, 6000) for y in (0, 5000)]
    for rnd in raw['rounds']:
        for stats in rnd['player_stats']:
            stats['economy'].update(loadout_value=r.choice((200, 3900, 4700, 9700)),
                                    remaining=r.choice((0, 2000, 9000)),
                                    armor={'name': r.choice(('Heavy Armor', None))})
            for hit in stats['damage_events']:
                hit.update(zip(('headshots', 'bodyshots', 'legshots'),
                               r.choice(((1, 0, 0), (0, 4, 1), (0, 1, 0), (0, 0, 3)))))
            stats['damage_events'] += [
                {'receiver_puuid': p, 'headshots': 0, 'bodyshots': 1, 'legshots': 0, 'damage': 120}
                for p in PLAYERS if r.random() < .1]
            for kill in stats['kill_events']:
                arena = r.random() < .03
                kill['damage_weapon_name'] = favourite if r.random() < loyal else r.choice(WEAPONS)
                kill['victim_death_location'] = ({'x': -50_000, 'y': 0} if arena else
                                                 r.choice(places))
                if r.random() < .3:
                    kill['assistants'] = []
                for p in kill['player_locations_on_kill']:
                    p['location'] = {'x': -50_000, 'y': 900} if arena else r.choice(places)
    raw = scored(raw)
    for p in raw['players']['all_players']:
        p['stats'].update(headshots=r.choice((0, 9, 90)), bodyshots=r.choice((40, 180)),
                          legshots=r.choice((3, 35)))
        p['damage_made'] = round(p['damage_made'] * r.choice((1, 1.6)))
        p['damage_received'] = r.choice((900, 3950, 9999))
        p['ability_casts']['x_cast'] = r.choice((0, 20, 120))
    return raw


@pytest.fixture(scope='module')
def told():
    """Everything every rule has to say of ``lively`` matches: (key, words)."""
    said = []
    for seed in range(120):
        facts = Facts(build(lively(seed)))
        name = WIDEST if seed % 2 else 'Bo'
        started = datetime(2026, 12, 24, seed % 5, 57)
        everyone = [Player(facts, i, lambda i, name=name: name) for i in range(10)]
        squads = [Squad(facts, team, lambda i, name=name: name, started)
                  for team in ('red', 'blue')]
        for rules, who in ((RULES, everyone), (SQUAD_RULES, squads)):
            said += [(rule.key, found[1]) for rule in rules
                     for found in map(rule.find, who) if found and found[0] >= rule.least]
        said += [(key, words) for key, _, find, least in PERSONAL
                 for value, words in map(find, everyone) if value >= least]
    return said


def test_every_accolade_can_happen(told):
    rules = {rule.key for rule in (*RULES, *SQUAD_RULES)} | {key for key, *_ in PERSONAL}
    assert rules - {key for key, _ in told} == set()


def test_there_is_room_for_every_line(told):
    """However long a name is: then there are words without it, never half a name."""
    for key, words in told:
        text = _fitting(words)
        assert wide(text, LINE) <= ROOM, (key, text)
        assert '{' not in text and '  ' not in text and WIDEST not in text


def test_there_is_room_for_every_title():
    for rule in (*RULES, *ANYBODY, *SQUAD_RULES, ANY_SQUAD):
        for agent in ALL_AGENTS:
            title = _award(rule, 'words', agent).title
            assert wide(title, TITLE) <= ROOM and '{' not in title, title
    assert all(wide(title, TITLE) <= ROOM for _, title, *_ in PERSONAL)
    real = next(rule for rule in RULES if rule.key == 'real_agent')
    assert _award(real, '', 'Brimstone').title == 'The real Brimstone'


def test_a_name_is_used_when_there_is_room():
    words = ('12 kills on Bo', '12 kills on one foe')
    assert _fitting(words) == words[0]
    assert _fitting((f'12 kills on {WIDEST}', words[1])) == words[1]
    assert _fitting('only one way to say it') == 'only one way to say it'


def test_a_number_never_follows_a_name(told):
    """After a name written from right to left it would end up on the other side."""
    with_name = [text for _, words in told if not isinstance(words, str)
                 for text in words if re.search(r'\bBo\b', text)]
    assert with_name and not [text for text in with_name if re.search(r'\bBo\b.*\d', text)]


def test_one_is_never_many(told):
    for _, words in told:
        text = _fitting(words)
        assert not re.search(r'(?<![\d.,-])1 ([a-z-]+ )?(kills|rounds|times|deaths|assists|enemies|'
                             r'hits|credits|guns|heads|points|trades|abilities|buys)\b', text), text


def test_keys_and_titles_are_all_different():
    rules = [*RULES, *SQUAD_RULES]
    keys = [rule.key for rule in rules] + [key for key, *_ in PERSONAL]
    titles = [rule.title for rule in (*rules, *RECORDS, *SQUAD_RECORDS)] + [
        title for _, title, *_ in PERSONAL]
    assert len(set(keys)) == len(keys) and len(set(titles)) == len(titles)
    assert {key for alike in ALIKE for key in alike} <= ALL_AWARD_KEYS
    assert ALL_AWARD_KEYS == {*keys, *RECORD_KEYS, 'support', 'team:effort'}
    assert len(ALL_AWARD_KEYS) == len(keys) + len(RECORD_KEYS) + 2
    assert all(rule.great > rule.usual and rule.mark for rule in rules)


@pytest.mark.parametrize('seed', range(12))
def test_everyone_gets_two_in_any_match(seed):
    """And nothing that icons don't know of, because they go by these keys."""
    facts = Facts(build(lively(seed)))
    for team, squad in (('red', RED), ('blue', [5, 7])):
        given = accolades(facts, team, squad, named)
        assert {len(theirs) for theirs in given.values()} == {EACH}
        assert {award.key for theirs in given.values() for award in theirs} <= ALL_AWARD_KEYS
        assert not TEASES & {given[i][0].key for i in squad}
        assert given[None][0].key not in SQUAD_TEASES
        assert all(set(AGENTS) & set(a.title.split()) for i in squad for a in given[i]
                   if a.key in ('temu', 'real_agent'))
