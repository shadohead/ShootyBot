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
        earned = [title.title for own in found.values() for title in own
                  if title.key not in {key for key, _ in year.ANYBODYS}]
        assert len(set(earned)) == len(earned)


def test_a_tease_is_only_for_whoever_there_is_nothing_else_to_say_of():
    """Here it is clear that they miss heads, and only that."""
    def given(agents):
        rows = players(5, headshots=.09)
        for k, row in enumerate(rows[0]):
            row['agent'] = agents[k % len(agents)]
        return titles(rows)[0]
    _, second = given(('Jett', 'Omen', 'Sova', 'Sage', 'Raze'))
    assert second.key == 'allergic' and second.tease
    _, second = given(('Neon', 'Neon', 'Omen', 'Sova'))
    assert (second.title, second.text, second.tease) == ('The real Neon', '50% of their matches', False)


def test_no_two_play_the_real_one():
    """One has hardly any other agent, and the other more matches with it."""
    rows = players(5)
    for user, neon in ((0, 1), (1, 2)):
        for k, row in enumerate(rows[user]):
            row['agent'] = 'Neon' if k % neon == 0 else ('Omen', 'Sova', 'Sage', 'Raze')[k // 2 % 4]
    rows[0] = rows[0][:25]
    for own in rows.values():
        for row in own:
            row['damage_made'] = 140 * row['rounds_played']
    found = [title.title for own in titles(rows).values() for title in own]
    assert found.count('The real Neon') == 1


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
    assert 'Worst night' not in records
    most = records['Most kills']
    assert (most.value, most.users, most.agent, most.text) == ('45 kills', (MIKA,), 'Raze', 'Pearl, Jun 15')
    assert [title for title, record in records.items() if record.tease] == ['Biggest throw']


def test_the_longest_match_went_to_overtime():
    made = Made(TWO).evenings(2025)
    assert 'Longest match' not in facts(told(made).squad.records)
    assert 'Never enough' not in facts(told(made).squad.fun.facts)
    for k, end in enumerate(('rr', 'rbrr', 'bb')):
        made.match(at(6, 1 + k), 'rb' * 12 + end, map_name='Split')
    found = told(made).squad
    longest, close = facts(found.records)['Longest match'], facts(found.fun.facts)['Never enough']
    assert (longest.value, longest.text, longest.map) == ('28 rounds', 'won 15-13 on Split', 'Split')
    assert (close.value, close.text) == ('3 overtimes', '2 won, 1 lost')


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
    assert [fact.title for fact in without.squad.pairs] == ['Dynamic duo'] and without.squad.moments == ()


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
    assert not any(tie.tease for tie in found.pairs)
    most, duo = max((sum(rows['kills'] for rows in two), users) for users, two in (
        ((one, other), (a, b)) for one, other in ((NOVA, MIKA), (NOVA, JUNO), (MIKA, JUNO))
        for a in made.rows[one] for b in made.rows[other] if a['match_id'] == b['match_id']))
    assert (ties['Dynamic duo'].value, ties['Dynamic duo'].users) == (f'{most} kills', duo)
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


def test_a_count_says_when_matches_are_missing_from_it():
    made = Made(TWO).evenings(2025)
    gone = made.match(at(8, 3), LOST)
    found = told(made, load=lambda key: None if key == gone else made.replay(key))
    assert not found.squad.fun.whole and not found.people[MIKA].fun.whole
    assert facts(found.squad.fun.facts)["It's complicated"].text.endswith(', at least')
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
    thrown = facts(found.squad.fun.facts)['Somehow lost']
    assert (thrown.value, thrown.text, thrown.users) == ('5v1', f'to one {thrown.agent}, Pearl', ())
    assert 'Somehow lost' not in facts(found.people[JUNO].fun.facts)        # who won it


def one_sided():
    """red0 gets every kill of their team, and blue0 every one of theirs."""
    return scored(raw_match(*(
        ('red', *((10 + 5 * k, 'red0', f'blue{k}') for k in range(5))) if won == 'r' else
        ('blue', *((10 + 5 * k, 'blue0', f'red{k}') for k in range(5))) for won in WON)))


def jokes(made, user):
    """What there would be to tease a player with."""
    rows = {row['match_id']: {user: row} for row in made.rows[user]}
    seen = {key: year._read(made.replay(key), squad, squad) for key, squad in rows.items()}
    return facts(year._jokes(year._parts(rows, seen), str, 'Jett', ZONE))


def test_the_worst_match_of_somebody():
    made = Made(TWO).evenings(2025)
    made.match(at(8, 3), raw=one_sided(), map_name='Pearl', agent='Sage')
    mine = jokes(made, MIKA)
    vegan, chef = mine['Went vegan'], mine['Personal chef']
    assert (vegan.value, vegan.text, vegan.agent) == ('20 rounds', 'without a kill, Aug 3', 'Sage')
    assert chef.value == '7 deaths' and chef.text.endswith(', Pearl') and chef.agent == 'Sage'
    assert 'Went vegan' not in jokes(Made(TWO).evenings(2025), MIKA)
    # The most unusual one is what they get to read, and nobody else does.
    found = told(made)
    assert [fact.title for fact in found.people[MIKA].fun.facts if fact.tease] == ['Went vegan']
    assert 'Went vegan' not in facts(found.squad.fun.facts)


def test_whoever_has_the_same_agent_and_twice_the_kills_is_the_real_one():
    made = Made(TWO).evenings(2025)
    raw = one_sided()
    raw['players']['all_players'][5]['character'] = raw['players']['all_players'][1]['character']
    assert raw['players']['all_players'][5]['puuid'] == 'blue0'
    made.match(at(8, 3), raw=raw, agent='Sage', kills=0)
    temu = jokes(made, MIKA)['Temu Sage']
    assert (temu.value, temu.text) == ('0 kills', 'the real one had 35')


def test_who_stays_with_the_spike():
    raw = scored(raw_match(('red', (30, 'plant', 'red0'), (75.2, 'red1', 'red1')), *(
        ('red', *wipe('blue')) if won == 'r' else ('blue', *wipe('red')) for won in WON[1:])))
    made = Made(TWO).evenings(2025)
    for k, value in enumerate((None, None, '3 times')):
        made.match(at(8, 3 + k), raw=copy.deepcopy(raw))
        beep = jokes(made, MIKA).get("Didn't hear it beep")
        assert (beep and beep.value) == value


def test_no_list_teases_more_than_once_and_the_squads_teases_nobody():
    made = Made({NOVA: 'red0', MIKA: 'red1', JUNO: 'red2'}).evenings(2025, 45)
    made.match(at(8, 3), raw=one_sided())
    made.match(at(6, 8), 'r' * 9 + 'b' * 13, map_name='Lotus')
    for k in range(6):
        made.match(at(12, 5, 14) + timedelta(hours=k), LOST)
    found = told(made)
    lists = [found.squad.pairs, found.squad.records, found.squad.moments, found.squad.fun.facts]
    assert not [fact for told_of in lists for fact in told_of if fact.tease and fact.users]
    lists += [told_of for person in found.people.values() for told_of in (person.facts, person.fun.facts)]
    assert all(sum(fact.tease for fact in told_of) <= year.TEASES for told_of in lists)
    # Their own year has no need for names.
    assert not any(fact.users for fact in found.people[NOVA].fun.facts)


def test_who_they_met_and_with_what():
    made = Made(TWO).evenings(2025)
    whole = facts(told(made).squad.fun.facts)
    rival = whole["It's complicated"]
    killed, died = (int(n.replace(',', '')) for n in rival.value.split('-'))
    # Everybody shoots a Vandal here, so there is no debate.
    assert 'The great debate' not in whole
    every = [year._read(made.replay(row['match_id']), {NOVA: row}, {NOVA}) for row in made.rows[NOVA]]
    every += [year._read(made.replay(row['match_id']), {MIKA: row}, {MIKA}) for row in made.rows[MIKA]]
    assert rival.text == f'against {rival.agent}'
    assert killed == sum(won[rival.agent] for seen in every for won in seen.victims.values())
    assert died == sum(n for seen in every for lost in seen.killers.values()
                       for (_, agent), n in lost.items() if agent == rival.agent)


def test_which_rifle_it_is():
    made = Made(TWO).evenings(2025)
    shots = [kill for raw in list(made.raw.values())[:15] for entry in raw['rounds']
             for stats in entry['player_stats'] for kill in stats['kill_events']]
    for kill in shots:
        kill['damage_weapon_name'] = 'Phantom'
    debate = facts(told(made).squad.fun.facts)['The great debate']
    ours = [kill for raw in made.raw.values() for entry in raw['rounds'] for stats in entry['player_stats']
            for kill in stats['kill_events'] if kill['killer_puuid'] in TWO.values()]
    phantom = sum(kill['damage_weapon_name'] == 'Phantom' for kill in ours)
    assert (debate.value, debate.text, debate.gun) == (
        f'{phantom}-{len(ours) - phantom}', 'Phantom vs Vandal', 'Phantom')


def test_how_many_agents_they_played():
    everyone = ('Jett', 'Omen', 'Sova', 'Sage', 'Raze', 'Viper', 'Yoru', 'Skye', 'Neon', 'Fade')
    made = Made(TWO)
    for k in range(30):
        made.match(at(3, 1) + timedelta(days=k), agent=everyone[k % 9 if k < 29 else 9])
    found = facts(told(made).squad.fun.facts)["Gotta play 'em all"]
    assert (found.value, found.text, found.agent) == ('All 10 agents', 'even Fade, 2 times', 'Fade')
    for row in (*made.rows[NOVA], *made.rows[MIKA]):
        row['agent'] = {'Jett': 'Clove'}.get(row['agent'], row['agent'])
    found = facts(told(made).squad.fun.facts)['Variety pack']
    assert (found.value, found.text) == ('10 agents', 'but never Jett')


def test_their_favorite_night():
    made = Made(TWO).evenings(2025)
    for k in range(30):
        made.match(at(4, 1) + timedelta(days=7 * k), map_name='Lotus')
    night = facts(told(made).squad.fun.facts)['Favorite night']
    assert (night.value, night.text, night.map) == ('Tuesday', '30 of 54 matches', 'Lotus')


# ---------------------------------------------------------------------------
# Moments
# ---------------------------------------------------------------------------

def moment(number, strength=1.0, user=NOVA, key='far'):
    return year._Told(number, strength, year.Fact(key, key, str(number), '', (user,)))


def test_everybody_has_a_moment_and_no_two_the_same():
    found = [{NOVA: moment(5), MIKA: moment(4, user=MIKA)},
             {NOVA: moment(9, key='play'), MIKA: moment(3, user=MIKA, key='play')},
             {JUNO: moment(1, user=JUNO, key='ninja')}]
    # Nova has the most of both, so Mika's best is the one that is left.
    assert [(fact.key, fact.users) for fact in year._one_each(found)] == [
        ('far', (NOVA,)), ('play', (MIKA,)), ('ninja', (JUNO,))]
    assert year._one_each([{NOVA: moment(5), MIKA: moment(4, user=MIKA)}, {}])[0].users == (NOVA,)


def test_a_defuse_in_the_last_second_is_a_moment():
    raw = scored(raw_match(
        ('red', (20, 'blue0', 'red4'), (30, 'plant', 'blue1'), (74.95, 'defuse', 'red0')),
        *(('red', *wipe('blue')) if won == 'r' else ('blue', *wipe('red')) for won in WON[1:])))
    made = Made(TWO).evenings(2025)
    made.match(at(8, 3), raw=raw, map_name='Pearl', agent='Sage')
    found = told(made)
    close = facts(found.squad.moments)['Cutting it close']
    assert (close.value, close.text, close.users, close.agent) == (
        '0.05 s left', 'on a defuse, Pearl', (NOVA,), 'Sage')
    assert not any(one.tease for one in found.squad.moments)
    assert len({one.users for one in found.squad.moments}) == len(found.squad.moments)


def test_a_moment_counted_all_year_says_when_matches_are_missing():
    made = Made(TWO).evenings(2025, 27)
    dead = [(10, 'blue0', 'red0'), (12, 'red0', 'blue0'), (14, 'red1', 'blue1'), (16, 'red2', 'blue2'),
            (18, 'red3', 'blue3'), (20, 'red4', 'blue4')]
    raw = scored(raw_match(*(('red', *dead) for _ in range(4)), *(
        ('red', *wipe('blue')) if won == 'r' else ('blue', *wipe('red')) for won in WON[4:])))
    made.match(at(8, 3), raw=raw)
    gone = made.match(at(8, 4), squad=[MIKA])

    def load(key):
        return None if key == gone else made.replay(key)
    ghost = facts(told(made, load=load).squad.moments)['Haunting']
    assert (ghost.value, ghost.text, ghost.users) == ('4 kills', 'while already dead', (NOVA,))
    gone = made.match(at(8, 5))
    assert facts(told(made, load=load).squad.moments)['Haunting'].value == '4+ kills'


def test_odds_are_what_is_large():
    assert year._odds(0, 'won a 1v3 at 6% odds') == ('6% odds', 'won a 1v3')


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
    keys |= {one.key for one in year.MOMENTS}
    keys |= {fact.key for person in found.people.values() for fact in (*person.facts, *person.fun.facts)}
    keys |= set(year.JOKES) | {'chef', 'team:robbed', 'balanced', 'overtime', 'ace', 'commitment'}
    assert keys <= set(KEYS)


def test_nothing_is_said_with_a_name_in_it():
    made = Made(TWO).evenings(2025)
    assert 'red0' not in str(told(made)) and 'match-' not in str(told(made))


def test_a_clock_time():
    assert year._clock(datetime(2025, 1, 1, 0, 5, tzinfo=timezone.utc)) == '12:05 am'
    assert year._clock(datetime(2025, 1, 1, 13, 5, tzinfo=timezone.utc)) == '1:05 pm'
