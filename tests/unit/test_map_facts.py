"""What is said about a map: only what holds up, and as what it is."""

import random

import pytest

import map_facts
from map_facts import (ATTACK, CAREFUL, DEFENSE, FIGHT, PLANT, Everybody, Fall, Hold, Places, brief,
                       different, games, picks, plan)
from round_replay import OFF_MAP
from tests import maps
from tests.maps import SPOTS, kill, place, plant, replay

SQUAD = 'me', 'you'
PLANTS = {'A': [.5, .72, {'0': [.6, .70], '1': [.2, .80]}], 'B': [.5, .68, {'0': [.7, .68]}]}


def places(spots=SPOTS):
    return Places(maps.GEOMETRY['maps'][0]['callouts'], place, spots)


def played(*rounds, count=1, spots=SPOTS):
    return games([replay(rounds)] * count, SQUAD, places(spots))


def said(line):
    return line and (line.title, *line.words)


def hold(name, at=None):
    at = place(*(at or maps.PLACES[name]))
    return Hold(name, at, ((at[0], at[1]), (at[0] + 4, at[1])), 4)


# --- Places -----------------------------------------------------------------------

def test_a_spot_is_called_what_is_closest():
    found = places()
    assert found.name(place(1100, 1200)) == 'A Site' and found.name(place(7400, 4100)) == 'Attacker Spawn'
    assert found.site(place(2000, 6000)) == 'B'
    assert found.spot(place(1000, 950)) == 'A0' and found.spot(place(1800, 1800)) is None


def test_spots_of_another_map_are_no_use():
    assert places({'A0': (900, 6900), 'B0': (900, 900)}).spots == {}


def test_a_place_ends_at_a_wall():
    floor = {(x, y) for x in range(20) for y in range(20) if x != 5}       # 50 pixels each
    small = Places([{'superRegionName': 'A', 'regionName': name, 'location': dict(zip('xy', at))}
                    for name, at in (('Main', (100, 100)), ('Site', (900, 900)))], lambda x, y: (x, y))
    here = small.cells('A Main', floor, 50)
    assert (2, 2) in here and all(x < 5 for x, _ in here)
    assert any(x > 5 for x, _ in small.cells('A Main', floor, 50, [(320, 100)]))


# --- What we did ------------------------------------------------------------------

def test_a_game_is_added_up_from_our_side():
    ours = games([maps.usual()], SQUAD, places())
    attack, defense = ours.halves[ATTACK], ours.halves[DEFENSE]
    assert (ours.games, ours.won) == (1, 1)
    assert (attack.rounds, attack.won, defense.rounds, defense.won) == (3, 2, 3, 2)
    assert attack.planted('A') == (2, 2) and attack.planted('B') == (1, 0)
    assert defense.planted('B') == (1, 0) and attack.plants[0].spot == 'A0'
    assert [(f.place, f.source) for f in attack.falls] == [('A Main', 'A Site')] * 2
    assert [f.place for f in defense.falls] == ['B Main']
    assert ours.agents == (('Jett', 1), ('Omen', 1))


def test_fights_count_whoever_had_them():
    ours = games([maps.usual()], SQUAD, places())
    assert [(f.place, f.won) for f in ours.fights[ATTACK]] == [
        ('A Main', False), ('A Main', False), ('Mid Top', True), ('B Site', True), ('B Main', False)]
    assert sum(f.won for f in ours.fights[DEFENSE]) == 3


def test_what_was_late_or_has_no_time_is_no_early_fight():
    late, own = kill(0, 'A Main', 5, 'A Site', t=10_001), kill(1, 'A Main', 0, 'A Site')
    document = replay([('red', late), ('red', own), ('red', kill(1, 'A Main', 5, 'A Site'))])
    document['rounds'][2]['timed'] = False
    ours = games([document], SQUAD, places())
    assert not ours.halves[ATTACK].falls and not ours.fights[ATTACK]


def test_a_duel_in_isos_arena_is_nowhere_on_the_map():
    arena, shot_from_there = (OFF_MAP + 9_000, 0), kill(1, 'A Main', 5, (OFF_MAP + 9_000, 900))
    ours = games([replay([('red', kill(0, arena, 5, arena)), ('red', shot_from_there), ('blue',)])],
                 SQUAD, places())
    assert ours.halves[ATTACK].falls == (Fall('A Main', place(*maps.PLACES['A Main']), None, None),)
    assert [(f.place, f.won) for side in (ATTACK, DEFENSE) for f in ours.fights[side]] == [('A Main', False)]


# --- Where to plant ---------------------------------------------------------------

def test_the_best_spot_is_the_one_that_beats_the_rest_of_its_site():
    ours = played(*[('red', plant('A0'))] * 5, *[('blue',)] * 5, count=2)
    line = plan(ours, Everybody(plants=PLANTS), places(), ATTACK)[0]
    assert line.kind == PLANT and line.at == place(*SPOTS['A1'])
    assert said(line) == ('Plant A here', '80% won, rest of A 70%', '0 of your 10 A plants')


def test_a_few_plants_of_ours_are_not_mentioned():
    line, = plan(played(('red', plant('A0')), ('red',)), Everybody(plants=PLANTS), places(), ATTACK)
    assert said(line) == ('Plant A here', '80% won, rest of A 70%')


@pytest.mark.parametrize('spot', [[.04, .95], [.2, .74]], ids=['hardly used', 'hardly better'])
def test_without_a_better_spot_it_is_the_better_site(spot):
    usual = {'A': [.5, .72, {'0': [.6, .72], '1': spot}], 'B': [.5, .68, {'0': [.9, .68]}]}
    line, = plan(played(('red',), ('red',)), Everybody(plants=usual), places(), ATTACK)
    assert said(line) == ('Plant A if you can', '72% won, B 68%', '60% of A plants are here')
    assert line.at == place(*SPOTS['A0'])


def test_sites_that_are_alike_say_nothing_and_ours_is_said_as_that():
    alike = Everybody(plants={'A': [.5, .70, {'0': [.9, .70]}], 'B': [.5, .69, {}]})
    ours = played(*[('red', plant('B0'))] * 6, ('blue', plant('A0')), *[('blue',)] * 7, count=2)
    line = plan(ours, alike, places(), ATTACK)[0]
    assert said(line) == ('You plant here the most', '12 of your 14 plants', '12 of them won')
    assert not line.everybody
    assert plan(played(('red', plant('B0')), ('red',)), alike, places(), ATTACK) == []


# --- Where to fight and be careful ------------------------------------------------

def early(where, count, shot='A Site', others=()):
    return played(*[('red', kill(n % 2, where, 5, shot)) for n in range(count)],
                  *[('red', kill(n % 2, spot, 5, spot)) for n, spot in enumerate(others)],
                  *[('red',)] * (count + len(others)))


def test_where_we_die_early_and_from_where():
    line = plan(early('A Main', 6), Everybody(), places(), ATTACK)[-1]
    assert (line.kind, line.place) == (CAREFUL, 'A Main') and not line.everybody
    assert said(line) == ('Careful in A Main', '6 of 6 early deaths', '6 shot from A Site')


def test_a_few_deaths_or_deaths_all_over_are_no_place_to_avoid():
    all_over = early('A Main', 5, others=[*['Mid Top'] * 4, *['B Main'] * 4, *['A Site'] * 4,
                                          *['B Site'] * 4, *['Attacker Side Spawn'] * 4,
                                          *['Defender Side Spawn'] * 4] * 2)
    known = Everybody(hottest={ATTACK: 'B Main'})
    assert CAREFUL not in {line.kind for line in plan(early('A Main', 4), Everybody(), places(), ATTACK)}
    assert [line for line in plan(all_over, known, places(), ATTACK) if line.kind == CAREFUL
            and line.place == 'A Main'] == []


def test_until_we_have_played_it_is_where_everybody_dies():
    known = Everybody(hottest={ATTACK: 'B Main'})
    line, = plan(played(('red',), ('red',)), known, places(), ATTACK)
    assert said(line) == ('Careful in B Main', 'Most early deaths are there') and line.everybody


def test_the_place_to_fight_is_where_fights_are_won():
    known = Everybody(holds={ATTACK: [hold('Mid Top')], DEFENSE: [hold('A Site')]})
    ours = early('A Main', 12)
    attack, defense = (plan(ours, known, places(), side) for side in (ATTACK, DEFENSE))
    assert said(attack[0]) == ('Fight from Mid Top', 'Most fights there are won')
    assert said(defense[0]) == ('Hold A Site', 'Most fights there are won', '12 of 12 in your games')
    assert defense[0].kind == FIGHT and defense[0].at == place(*maps.PLACES['A Site'])


def test_our_own_games_can_speak_against_a_spot():
    known = Everybody(holds={ATTACK: [hold('A Main'), hold('Mid Top')]})
    # Ten strangers fell there, so it isn't one of our places to be careful
    ours = played(*[('red', kill(2, 'A Main', 5, 'A Site'))] * 10, *[('red',)] * 10)
    assert [line.title for line in plan(ours, known, places(), ATTACK)] == ['Fight from Mid Top']
    # and nobody is sent where they are told to be careful
    assert [line.title for line in plan(early('A Main', 6), known, places(), ATTACK)] == [
        'Fight from Mid Top', 'Careful in A Main']


def test_without_everybody_it_is_where_the_fights_are_and_called_that():
    ours = played(*[('red', kill(2, 'A Main', 5, 'A Site'))] * 10, *[('red',)] * 10)
    line, = plan(ours, Everybody(), places(), ATTACK)
    assert said(line) == ('Early fights in A Main', '10 of 10 in your games') and line.at is None


# --- The brief --------------------------------------------------------------------

def test_a_brief_is_three_lines_of_both_sides():
    known = Everybody(plants=PLANTS, holds={side: [hold('Mid Top')] for side in (ATTACK, DEFENSE)},
                      hottest={side: 'A Main' for side in (ATTACK, DEFENSE)})
    ours = played(('red',), ('red',))
    assert [(line.kind, line.side) for line in brief(ours, known, places())] == [
        (PLANT, ATTACK), (CAREFUL, ATTACK), (FIGHT, DEFENSE)]
    fewer = known._replace(plants={}, holds={ATTACK: [hold('Mid Top')]})
    assert [(line.kind, line.side) for line in brief(ours, fewer, places())] == [
        (FIGHT, ATTACK), (CAREFUL, ATTACK), (CAREFUL, DEFENSE)]
    assert brief(ours, Everybody(), places()) == []


def test_every_line_fits_next_to_the_map():
    known = Everybody(plants=PLANTS, holds={side: [hold('Defender Spawn', (200, 4000))]
                                            for side in (ATTACK, DEFENSE)})
    for line in brief(early('A Main', 12), known, places()):
        assert 1 <= len(line.words) <= 2 and all(len(words) <= 30 for words in (line.title, *line.words))


# --- Being different --------------------------------------------------------------

USUAL = Everybody(attack=.5, plants={'A': [.5, .7, {}], 'B': [.5, .7, {}]})


def test_a_big_difference_over_many_rounds_is_said():
    ours = played(*[('red', plant('A0'))] * 3, ('blue', plant('A0')), *[('red',)] * 2, *[('blue',)] * 2,
                  count=20)
    assert different(ours, USUAL) == ['100% of your 80 plants are on A, everyone 50%',
                                      'You win 75% of 80 rounds on attack, everyone 50%']


def test_luck_is_rarely_called_a_difference():
    """Squads that play like everybody, in games that go well or badly as a whole."""
    rnd, wrong = random.Random(5), 0
    for _ in range(150):
        rounds = []
        for _ in range(25):
            day = rnd.gauss(0, .07)
            rounds.append(replay([(
                'red' if rnd.random() < ((.7 if spot else .3) if n < 11 else
                                         (.3 if spot else .7)) + day else 'blue',
                *([plant(spot, 0 if n < 11 else 5)] if spot else []))
                for n in range(22) for spot in [rnd.choice(('A0', 'B0', None, None))]]))
        wrong += bool(different(games(rounds, SQUAD, places()), USUAL))
    assert wrong <= 15


def test_agents_hardly_anybody_plays_are_not_picks():
    known = Everybody(agents={'Jett': (.50, .6), 'Sage': (.53, .2), 'Yoru': (.60, .01), 'Omen': (.46, .5)})
    assert picks(known, 2) == ['Sage', 'Jett'] and picks(Everybody()) == []
    assert map_facts.percent(.456) == '46%'
