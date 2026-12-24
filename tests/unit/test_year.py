"""What there is to say of a year: which matches count, and that luck is never a title."""

import copy
import random
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest
import pytz

import year
from award_icons import KEYS
from tests import seasons
from tests.matches import scored, wipe
from tests.replays import raw_match
from tests.years import LOST, WON, Made
from year import look_back

ZONE = pytz.timezone('US/Pacific')
NOVA, MIKA, JUNO = 1, 2, 3
TWO = {NOVA: 'red0', MIKA: 'red1'}


def at(month, day, hour=20, minute=0, number=2025):
    return ZONE.localize(datetime(number, month, day, hour, minute))


def told(made, number=2025, load=None):
    return look_back(number, made.rows, load or made.replay, ZONE)


def facts(some):
    return {fact.title: fact for fact in some}


# ---------------------------------------------------------------------------
# Which matches
# ---------------------------------------------------------------------------

def test_a_year_is_the_ranked_matches_of_it_in_the_bots_own_time():
    made = Made(TWO).evenings(2025)
    whole = told(made)
    assert whole.squad.matches == 24 and whole.squad.nights == 8
    assert whole.squad.rounds == 24 * 20
    assert whole.squad.kills == sum(r['kills'] for rows in made.rows.values() for r in rows)
    made.match(at(12, 31, 23, 50))              # already the next year in most of the world
    made.match(at(1, 1, 0, 10))
    made.match(at(1, 1, 0, 10, 2026))
    made.match(at(12, 31, 23, 50, 2024))
    for mode in ('deathmatch', 'swiftplay', 'unrated', 'spikerush', 'premier', 'teamdeathmatch'):
        made.match(at(5, 5), mode=mode)
    made.match(at(5, 6), 'rrrrr')               # given up long before the end
    assert told(made).squad.matches == 26 and told(made).people[NOVA].matches == 26


def test_whoever_plays_after_midnight_still_plays_the_night_before():
    made = Made(TWO).evenings(2025)
    made.match(at(7, 4, 23, 30))
    made.match(at(7, 5, 0, 20))
    made.match(at(7, 5, 1, 15))
    squad = told(made).squad
    assert squad.days[date(2025, 7, 4)] == 3 and date(2025, 7, 5) not in squad.days
    bed = facts(squad.records)['Past our bedtime']
    assert (bed.value, bed.text) == ('1:15 am', 'one more, Jul 4')


def test_nobody_goes_to_bed_late_who_is_done_before_midnight():
    assert 'Past our bedtime' not in facts(told(Made(TWO).evenings(2025)).squad.records)


def test_too_little_together_is_no_year():
    made = Made(TWO)
    for k in range(year.MIN_TOGETHER - 1):
        made.match(at(3, 1 + k))
    for k in range(30):
        made.match(at(5, 1 + k), squad=[NOVA])
    found = told(made)
    assert found.squad is None and found.people[NOVA].matches == 49
    made.match(at(6, 1))
    assert told(made).squad.matches == year.MIN_TOGETHER
    assert told(made, 2024) == year.Year(2024, None, {})
    assert look_back(2025, {}, made.replay, ZONE).people == {}


def test_two_accounts_are_one_player():
    made = Made(TWO).evenings(2025)
    for k in range(3):
        made.match(at(9, 1, 18 + k), puuids={MIKA: 'red4'})
    found = told(made)
    assert found.people[MIKA].matches == 27 and found.squad.closest.matches == 27
    assert len(found.people) == 2


def test_someone_who_joined_once_is_not_one_of_the_squad():
    made = Made(TWO).evenings(2025)
    made.rows[JUNO] = []
    made.match(at(8, 1), squad=[NOVA, MIKA, JUNO], puuids={JUNO: 'red2'})
    found = told(made)
    assert found.squad.members == (NOVA, MIKA) and found.people[JUNO].matches == 1


def test_opponents_did_not_play_together():
    made = Made(TWO).evenings(2025)
    name = made.match(at(8, 1))
    made.rows[MIKA][-1].update(team='blue', won=0, puuid='blue1')
    assert len(made.rows[NOVA]) == 25 and made.rows[NOVA][-1]['match_id'] == name
    assert told(made).squad.matches == 24


def test_who_played_against_the_others_still_has_that_match_in_their_own_year():
    made = Made({**TWO, JUNO: 'red2'}).evenings(2025)
    alone = [(10 + k, f'red{k}', f'blue{k + 1}') for k in range(4)] + [
        (30 + k, 'blue0', f'red{k}') for k in range(5)]
    raw = scored(raw_match(('blue', *alone), *(
        ('red', *wipe('blue')) if won == 'r' else ('blue', *wipe('red')) for won in WON[1:])))
    made.match(at(8, 3), raw=raw, map_name='Pearl')
    made.rows[JUNO][-1].update(team='blue', won=0, puuid='blue0')
    found = told(made)
    assert facts(found.people[JUNO].facts)['Biggest clutch'].value == '1v5'
    assert found.squad.matches == 25 and 'Biggest clutch' not in facts(found.squad.records)


# ---------------------------------------------------------------------------
# Titles
# ---------------------------------------------------------------------------

def players(count, games=60, **special):
    """So many players who are all the same, but for what is ``special`` about the first."""
    return {user: seasons.season(games, 100 * special.get('seed', 1) + user, puuid=f'p{user}',
                                 start=at(2, 1), **({k: v for k, v in special.items() if k != 'seed'}
                                                    if user == 0 else {}))
            for user in range(count)}


def titles(rows):
    # Nobody met anybody, so that only what the rows say counts.
    for user, own in rows.items():
        for row in own:
            row['match_id'] = f'{user}-{row["match_id"]}'
    return {user: person.titles
            for user, person in look_back(2025, rows, lambda _: None, ZONE).people.items()}


@pytest.mark.parametrize('special, key', [
    (dict(headshots=.30), 'gun:One-tap club'), (dict(headshots=.09), 'allergic'),
    (dict(more_damage=60), 'damage')])
def test_who_clearly_stands_out_is_known_for_it(special, key):
    found = titles(players(5, **special))
    assert key in {title.key for title in found[0]}
    assert all(key not in {title.key for title in own} for user, own in found.items() if user)


def test_luck_is_no_title():
    anybody = {key for key, _ in year.ANYBODYS}
    earned = [title.key for seed in range(12) for own in titles(players(5, seed=seed)).values()
              for title in own if title.key not in anybody]
    # 60 players who are all the same, and room for 120 titles.
    assert len(earned) <= 4, Counter(earned)


def test_everybody_has_two_and_the_first_is_never_a_joke():
    for seed in range(6):
        rows = players(7, seed=seed, headshots=.09)
        rnd = random.Random(seed)
        for user, own in rows.items():
            good = rnd.uniform(.7, 1.4)
            for row in own:
                for key in ('damage_made', 'headshots', 'assists', 'rounds_survived'):
                    row[key] = round(row[key] * good)
        found = titles(rows)
        assert all(len(own) == 2 and not own[0].tease and own[0].key != own[1].key
                   for own in found.values())
        earned = [title.key for own in found.values() for title in own
                  if title.key not in {key for key, _ in year.ANYBODYS}]
        assert len(set(earned)) == len(earned)


def test_somebody_new_is_not_compared():
    rows = players(4, headshots=.4)
    rows[0] = rows[0][:year.MIN_GAMES - 1]
    assert [title.key for title in titles(rows)[0]] == ['helper', 'support']


def test_a_number_that_clearly_changed_is_a_title_or_a_fact():
    rows = {NOVA: [*seasons.season(60, 1, start=at(2, 1), headshots=.12),
                   *seasons.season(60, 2, start=at(8, 1), first=60, headshots=.25)],
            **{user: seasons.season(60, user, start=at(2, 1), puuid=f'p{user}') for user in (MIKA, JUNO)}}
    for user, own in rows.items():
        for k, row in enumerate(own):
            row['match_id'] = f'{user}-{k}'
    person = look_back(2025, rows, lambda _: None, ZONE).people[NOVA]
    said = [title.text for title in person.titles if title.key == 'second_wind']
    said += [f'{fact.value} {fact.title.lower()}' for fact in person.facts if fact.key == 'second_wind']
    text, = [one for one in said if 'headshots' in one]
    before, after = (int(part.strip('%')) for part in text.replace(' headshots', '').split(' to '))
    assert 9 <= before <= 15 and 22 <= after <= 28
    assert 'peaked' not in {title.key for title in person.titles}


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

def test_the_records_of_a_squad():
    made = Made(TWO).evenings(2025)
    made.match(at(6, 1), 'b' * 8 + 'r' * 13, map_name='Icebox')
    made.match(at(6, 8), 'r' * 9 + 'b' * 13, map_name='Lotus')
    for k in range(3):
        made.match(at(10, 7, 19 + k), LOST, map_name='Split')
    made.match(at(6, 15), kills=44, agent='Raze', map_name='Pearl', squad=[NOVA, MIKA])
    made.rows[MIKA][-1]['kills'] = 45
    records = facts(told(made).squad.records)
    assert (records['Biggest comeback'].value, records['Biggest comeback'].text) == (
        '0-8', 'won 13-8 on Icebox')
    assert (records['Biggest throw'].value, records['Biggest throw'].text) == ('9-0', 'lost 9-13 on Lotus')
    assert (records['Worst night'].value, records['Worst night'].text) == ('0-3', 'Tue, Oct 7')
    most = records['Most kills']
    assert (most.value, most.users, most.agent, most.text) == ('45 kills', (MIKA,), 'Raze', 'Pearl, Jun 15')
    assert records['Biggest throw'].tease and not records['Biggest comeback'].tease


def test_a_clutch_needs_a_replay_to_be_known():
    alone = [(10 + k, f'blue{k}', f'red{k + 1}') for k in range(4)] + [
        (30 + k, 'red0', f'blue{k}') for k in range(5)]
    raw = scored(raw_match(('red', *alone), *(
        ('red', *wipe('blue')) if won == 'r' else ('blue', *wipe('red')) for won in WON[1:])))
    made = Made(TWO).evenings(2025)
    made.match(at(8, 3), raw=raw, map_name='Pearl', agent='Sage')
    clutch = facts(told(made).squad.records)['Biggest clutch']
    assert (clutch.value, clutch.text, clutch.users, clutch.agent) == ('1v5', 'Pearl, round 1', (NOVA,), 'Sage')
    assert 'Biggest clutch' in facts(told(made).people[NOVA].facts)
    assert 'Biggest clutch' not in facts(told(made).people[MIKA].facts)
    without = told(made, load=lambda _: None)
    assert {'Biggest clutch', 'Biggest comeback', 'Biggest throw'}.isdisjoint(facts(without.squad.records))
    assert without.squad.pairs == ()


def test_runs_are_only_told_when_they_are_long():
    made = Made(TWO).evenings(2025)
    assert {'On fire', 'Groundhog day'}.isdisjoint(facts(told(made).squad.records))
    for k in range(5):
        made.match(at(12, 1 + k), LOST)
    records = facts(told(made).squad.records)
    assert (records['Groundhog day'].value, records['Groundhog day'].text) == ('5 losses', 'in a row, Dec 5')


def test_good_and_bad_are_what_they_say():
    """The better of two lost maps is nobody's home turf."""
    made = Made(TWO)
    for k in range(30):
        made.match(at(2, 1) + timedelta(days=3 * k), LOST if k % 10 else WON, map_name=('Ascent', 'Bind')[k % 2])
    found = facts(told(made).people[NOVA].facts)
    assert 'Home turf' not in found and found['Cursed map'].value == '0-15'
    made = Made(TWO)
    for k in range(30):
        made.match(at(2, 1) + timedelta(days=3 * k), WON if k % 10 else LOST, map_name=('Ascent', 'Bind')[k % 2])
    found = facts(told(made).people[NOVA].facts)
    assert 'Cursed map' not in found and 'Home turf' in found


def test_pairs():
    puuids = {NOVA: 'red0', MIKA: 'red1', JUNO: 'red2'}
    made = Made(puuids).evenings(2025, 21)
    for k in range(20):
        made.match(at(11, 1 + k), LOST, squad=[NOVA, JUNO])
        made.match(at(11, 1 + k, 15), WON, squad=[MIKA, JUNO])
    found = told(made).squad
    assert found.closest.users == (NOVA, JUNO) and found.closest.matches == 41
    ties = facts(found.pairs)
    assert ties['Good together'].users == (MIKA, JUNO) and ties['Good together'].value == '34-7'
    assert 'Better apart' not in ties           # the other two won more than they lost
    # Every kill in these matches has the next teammate's assist.
    assert ties['Personal assistant'].users in {(MIKA, NOVA), (JUNO, MIKA)}


# ---------------------------------------------------------------------------
# What nobody asked for
# ---------------------------------------------------------------------------

def test_what_they_spent_and_what_it_would_have_bought():
    made = Made(TWO).evenings(2025)
    found = told(made)
    # 3,000 credits a round.
    assert found.squad.fun.spent == 2 * 24 * 20 * 3000 and found.squad.fun.whole
    assert found.people[NOVA].fun.spent == 24 * 20 * 3000
    assert found.people[NOVA].fun.vandals == 24 * 20 * 3000 // 2900
    assert facts(found.squad.fun.facts)['The usual'][2:4] == ('7-13', '8 times')


def test_a_count_says_when_matches_are_missing_from_it():
    made = Made(TWO).evenings(2025)
    gone = made.match(at(8, 3), LOST)
    found = told(made, load=lambda key: None if key == gone else made.replay(key))
    assert not found.squad.fun.whole and not found.people[MIKA].fun.whole
    assert facts(found.squad.fun.facts)['The usual'].text == '8+ times'
    for title in ('Nemesis', 'I want a refund'):
        assert facts(found.squad.fun.facts)[title].value.endswith('+')
    # Somebody whose matches are all there has exact numbers.
    made.rows[JUNO] = []
    made.match(at(8, 5), squad=[NOVA, MIKA, JUNO], puuids={JUNO: 'red2'})
    assert told(made, load=lambda key: None if key == gone else made.replay(key)).people[JUNO].fun.whole


def test_without_a_replay_there_is_nothing_nobody_asked_for():
    found = told(Made(TWO).evenings(2025), load=lambda _: None)
    assert found.squad.fun is None and found.people[NOVA].fun is None


def test_a_round_lost_to_the_only_enemy_left():
    made = Made({**TWO, JUNO: 'red2'}).evenings(2025)
    alone = [(10 + k, f'red{k}', f'blue{k + 1}') for k in range(4)] + [
        (30 + k, 'blue0', f'red{k}') for k in range(5)]
    raw = scored(raw_match(('blue', *alone), *(
        ('red', *wipe('blue')) if won == 'r' else ('blue', *wipe('red')) for won in WON[1:])))
    made.match(at(8, 3), raw=raw, map_name='Pearl')
    made.rows[JUNO][-1].update(team='blue', won=0, puuid='blue0')
    found = told(made)
    for fun in (found.squad.fun, found.people[NOVA].fun):
        thrown = facts(fun.facts)['Somehow lost']
        assert (thrown.value, thrown.text, thrown.users) == ('5v1', f'to one {thrown.agent}, Pearl', ())
    assert 'Somehow lost' not in facts(found.people[JUNO].fun.facts)        # who won it


def one_sided():
    """red0 gets every kill of their team, and blue0 every one of theirs."""
    return scored(raw_match(*(
        ('red', *((10 + 5 * k, 'red0', f'blue{k}') for k in range(5))) if won == 'r' else
        ('blue', *((10 + 5 * k, 'blue0', f'red{k}') for k in range(5))) for won in WON)))


def test_the_worst_match_of_somebody():
    made = Made(TWO).evenings(2025)
    made.match(at(8, 3), raw=one_sided(), map_name='Pearl', agent='Sage')
    mine = facts(told(made).people[MIKA].fun.facts)
    vegan, chef = mine['Went vegan'], mine['Personal chef']
    assert (vegan.value, vegan.text, vegan.agent) == ('20 rounds', 'without a kill, Aug 3', 'Sage')
    assert chef.value == '7 deaths' and chef.text.endswith(', Pearl') and chef.agent == 'Sage'
    squads = facts(told(made).squad.fun.facts)
    assert squads['Went vegan'].users == (MIKA,)
    assert 'Went vegan' not in facts(told(Made(TWO).evenings(2025)).squad.fun.facts)


def test_whoever_has_the_same_agent_and_twice_the_kills_is_the_real_one():
    made = Made(TWO).evenings(2025)
    raw = one_sided()
    raw['players']['all_players'][5]['character'] = raw['players']['all_players'][1]['character']
    assert raw['players']['all_players'][5]['puuid'] == 'blue0'
    made.match(at(8, 3), raw=raw, agent='Sage', kills=0)
    temu = facts(told(made).people[MIKA].fun.facts)['Temu Sage']
    assert (temu.value, temu.text) == ('0 kills', 'the real one had 35')


def test_who_stays_with_the_spike():
    raw = scored(raw_match(('red', (30, 'plant', 'red0'), (75.2, 'red1', 'red1')), *(
        ('red', *wipe('blue')) if won == 'r' else ('blue', *wipe('red')) for won in WON[1:])))
    made = Made(TWO).evenings(2025)
    for k, value in enumerate((None, None, '3 times')):
        made.match(at(8, 3 + k), raw=copy.deepcopy(raw))
        beep = facts(told(made).people[MIKA].fun.facts).get("Didn't hear it beep")
        assert (beep and beep.value) == value


def test_nobody_is_teased_twice_before_the_others():
    made = Made(TWO).evenings(2025)
    made.match(at(8, 3), raw=one_sided())
    order = [fact.users for fact in told(made).squad.fun.facts]
    teased = [users for users in order if users]
    assert set(teased[:2]) == {(NOVA,), (MIKA,)} and len(teased) > 2
    assert order[-len(teased[2:]):] == teased[2:]           # after everything else
    # Their own year has no need for names.
    assert not any(fact.users for fact in told(made).people[NOVA].fun.facts)


# ---------------------------------------------------------------------------
# All of it
# ---------------------------------------------------------------------------

def test_everything_that_can_be_said_has_a_drawing():
    keys = {kind.key for kind in year.KINDS} | {key for key, _ in year.ANYBODYS} | {'second_wind', 'peaked'}
    made = Made({NOVA: 'red0', MIKA: 'red1', JUNO: 'red2'}).evenings(2025, 45)
    for k in range(6):
        made.match(at(12, 5, 14) + timedelta(hours=k), LOST)
    found = told(made)
    keys |= {fact.key for fact in (*found.squad.records, *found.squad.pairs, *found.squad.fun.facts)}
    keys |= {fact.key for person in found.people.values() for fact in (*person.facts, *person.fun.facts)}
    keys |= set(year.JOKES) | {'chef', 'team:robbed'}
    assert keys <= set(KEYS)


def test_nothing_is_said_with_a_name_in_it():
    made = Made(TWO).evenings(2025)
    assert 'red0' not in str(told(made)) and 'match-' not in str(told(made))


def test_a_clock_time():
    assert year._clock(datetime(2025, 1, 1, 0, 5, tzinfo=timezone.utc)) == '12:05 am'
    assert year._clock(datetime(2025, 1, 1, 13, 5, tzinfo=timezone.utc)) == '1:05 pm'
