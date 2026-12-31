"""What each accolade of a player counts, and that its words are true of made-up rounds."""

import json

import pytest

import award_player as finds
from award_player import Player
from match_facts import Facts
from round_replay import build
from tests.matches import game, scored, wipe
from tests.replays import PLAYERS, raw_match, spot

AT = {puuid: i for i, puuid in enumerate(PLAYERS)}
ARENA = {'x': -50_000, 'y': 500}


def change(raw, number, seconds, **new):
    """Change the kill at ``seconds`` of round ``number``. ``hits`` are to the
    head, body and legs, ``helpers`` who assisted, ``at`` where it happened, and
    ``where`` puts players somewhere else."""
    stats = raw['rounds'][number - 1]['player_stats']
    p, kill = next((p, k) for p in stats for k in p['kill_events']
                   if k['kill_time_in_round'] == int(seconds * 1000))
    if 'gun' in new:
        kill['damage_weapon_name'] = new['gun']
    if 'hits' in new:
        dealt = next(d for d in p['damage_events'] if d['receiver_puuid'] == kill['victim_puuid'])
        dealt.update(zip(('headshots', 'bodyshots', 'legshots'), new['hits']))
    if 'helpers' in new:
        kill['assistants'] = [{'assistant_puuid': who} for who in new['helpers']]
    if 'at' in new:
        kill['victim_death_location'] = new['at']
    for q in kill['player_locations_on_kill']:
        q['location'] = new.get('where', {}).get(q['player_puuid'], q['location'])
    return raw


def gear(raw, number, who, **new):
    """Change what somebody had when round ``number`` began."""
    raw['rounds'][number - 1]['player_stats'][AT[who]]['economy'].update(new)
    return raw


def player(raw, who='red0'):
    return Player(Facts(build(raw)), AT[who], lambda i: f'player {i}')


def rounds(*played):
    return scored(raw_match(*played))


def quiet(n, winner='red'):
    return [(winner,)] * n


KILL = ('red', (5, 'red0', 'blue0'))
DEATH = ('blue', (5, 'blue0', 'red0'))


# --- fights -----------------------------------------------------------------

def test_counts_of_one_and_of_many():
    p = player(rounds(('red', (5, 'red0', 'blue0'), (6, 'red0', 'blue1'), (7, 'red0', 'blue2')), KILL,
                      ('red', (5, 'blue0', 'red1'), (6, 'red0', 'blue0'))))
    assert finds.best_round(p) == (3, '3 kills in round 1')
    assert finds.first_kills(p) == (2, '2 first kills')
    assert finds.trades(p) == (1, 'avenged an ally')
    assert finds.multikills(p) == (1, 'a round of 3+ kills')
    assert finds.streak(p) == (3, '3-round kill streak')
    assert finds.victim(p) == (3, ('3 kills on player 5', '3 kills on one foe'))
    assert finds.survived(p) == (3, 'survived 3 rounds')
    assert finds.assists(p) == (0, '0 assists')
    assert finds.wingman(player(rounds(KILL), 'red1')) == (
        1, ('an assist for player 0', 'an assist for 1 ally'))
    assert finds.best_round(player(rounds(*quiet(1))))[0] == 0


def test_kills_before_and_after_half_time():
    twice = ('red', (5, 'red0', 'blue0'), (6, 'red0', 'blue1'))
    raw = rounds(*[twice] * 6, *quiet(6), KILL, *quiet(9, 'blue'))
    assert finds.peaked(player(raw)) == (11, ('12 kills early, 1 late', '12 kills, then 1'))
    assert finds.second_wind(player(raw))[0] == -11
    late = rounds(KILL, *quiet(11), *[twice] * 8)
    assert finds.second_wind(player(late)) == (15, ('1 kill early, 16 late', '1 kill, then 16'))
    # There was hardly a second half.
    assert finds.peaked(player(rounds(*[twice] * 12, *quiet(1)))) is None


def test_the_first_to_die_and_what_it_cost():
    raw = gear(rounds(DEATH, DEATH, KILL), 2, 'red0', loadout_value=7300)
    assert finds.first_deaths(player(raw)) == (2, 'died first twice')
    assert finds.priciest(player(raw)) == (7300, 'lost 7,300 in gear')
    assert finds.priciest(player(raw, 'red1')) is None


@pytest.mark.parametrize('gun,n', [('Vandal', 1), ('Judge', 0), ('Classic', 0), (None, 0)])
def test_two_kills_at_the_same_moment_are_one_bullet(gun, n):
    raw = rounds(('red', (5, 'red0', 'blue0'), (5, 'red0', 'blue1'), (7, 'red0', 'blue2')))
    for stats in raw['rounds'][0]['player_stats']:
        for kill in stats['kill_events']:
            kill['damage_weapon_name'] = gun
    assert finds.one_bullet(player(raw)) == ((1, '2 kills, 1 bullet') if n else None)


def test_the_enemy_on_the_same_agent():
    raw = rounds(('red', (5, 'red0', 'blue1'), (6, 'red0', 'blue2'), (7, 'red0', 'blue3'),
                  (8, 'blue0', 'red1')))
    assert finds.real_agent(player(raw)) == (2, '3 kills, theirs 1')
    assert finds.temu(player(raw, 'blue0')) == (2, '1 kill, theirs 3')
    raw['players']['all_players'][5]['character'] = 'Viper'
    assert finds.real_agent(player(raw)) is finds.temu(player(raw)) is None


def test_as_many_kills_as_the_enemy_on_the_same_agent():
    raw = rounds(*[('red', (5, 'red0', 'blue1'), (6, 'blue0', 'red1'))] * 10)
    assert finds.evil_twin(player(raw)) == (1, '10 kills, theirs 10')
    assert finds.evil_twin(player(rounds(*[KILL] * 10))) is None
    few = rounds(*[('red', (5, 'red0', 'blue1'), (6, 'blue0', 'red1'))] * 9)
    assert finds.evil_twin(player(few)) is None


def scoreboard(who='red0', damage=None, spent=None, **stats):
    """A player with this on the final scoreboard."""
    raw = rounds(*quiet(20))
    p = raw['players']['all_players'][AT[who]]
    p['stats'].update(stats)
    if damage is not None:
        p['damage_made'] = damage
    if spent is not None:
        p['economy'] = {'spent': {'overall': spent}}
    return player(raw, who)


def test_kills_next_to_deaths():
    good = scoreboard(kills=24, deaths=9)
    assert finds.cheat_code(good) == (15, '24 kills, 9 deaths')
    assert finds.chaos(good) == (33, '24 kills, 9 deaths')
    assert finds.balanced(good) is None
    assert finds.balanced(scoreboard(kills=15, deaths=15)) == (15, '15 kills, 15 deaths')
    unknown = scoreboard(kills=None, deaths=3)
    assert finds.cheat_code(unknown) is finds.chaos(unknown) is finds.balanced(unknown) is None


def test_kills_next_to_assists():
    p = scoreboard(kills=11, assists=14)
    assert finds.double_double(p) == (11, '11 kills, 14 assists')
    assert finds.point_guard(p) == (3, '11 kills, 14 assists')
    # More than their kills, but still not a lot.
    assert finds.point_guard(scoreboard(kills=2, assists=7)) is None


def test_the_share_of_heads_needs_enough_hits():
    p = scoreboard(headshots=20, bodyshots=25, legshots=5)
    assert finds.headhunter(p) == (40, '40% headshots')
    assert finds.headhunter(scoreboard(headshots=20, bodyshots=5, legshots=4)) is None


def test_what_a_kill_cost_in_credits_and_in_damage():
    cheap = scoreboard(kills=20, spent=36_000)
    assert finds.bargain(cheap) == (3200, '1,800 credits a kill')
    assert finds.bargain(scoreboard(kills=11, spent=11_000)) is None
    assert finds.trust_fund(scoreboard(kills=5, spent=46_000)) == (
        9200, ('9,200 credits a kill', '9k credits a kill'))
    assert finds.trust_fund(scoreboard(kills=0, spent=46_000)) is None
    assert finds.tenderizer(scoreboard(kills=10, damage=2700)) == (270, '270 damage a kill')
    assert finds.tenderizer(scoreboard(kills=4, damage=2700)) is None


def test_the_last_of_both_teams():
    duel = ('red', *((5 + k, f'red{k % 4}', f'blue{k}') for k in range(4)),
            *((20 + k, 'blue4', f'red{k + 1}') for k in range(4)), (40, 'red0', 'blue4'))
    assert finds.one_v_one(player(rounds(duel, duel))) == (2, 'won the 1v1 twice')
    assert finds.one_v_one(player(rounds(duel), 'blue4'))[0] == 0


def test_rounds_in_which_somebody_was_useful():
    died = ('blue', (5, 'blue0', 'red0'))
    assert finds.reliable(player(rounds(KILL, *quiet(14), died))) == (
        93.75, ('useful in 15/16 rounds', 'useful 15/16 rounds'))
    assert finds.reliable(player(rounds(KILL, *quiet(2)))) is None      # too short to say


def test_the_spike_both_ways():
    p = player(rounds(KILL))
    p.facts.plants[0], p.facts.defuses[0] = 3, 1
    assert finds.full_service(p) == (1, '3 plants, 1 defuse')


def test_an_agent_nobody_knows_is_nobodys_twin():
    raw = rounds(KILL)
    for p in raw['players']['all_players']:
        p['character'] = None
    assert finds.temu(player(raw, 'blue0')) is None


@pytest.mark.parametrize('kills,left,n', [(4, True, 1), (3, True, 0), (4, False, 0)])
def test_an_ace_is_denied_only_at_four_kills_and_with_someone_left(kills, left, n):
    """Without anyone left it was somebody's last ability that got the enemy."""
    events = [(5 + k, 'blue0', f'red{k + 1}') for k in range(kills)]
    events += [] if left else [(18, 'blue1', 'red0')]
    raw = rounds(('red', *events, (20, 'red0', 'blue0')))
    assert finds.denied(player(raw)) == (n, 'stopped an ace' if n else 'stopped 0 aces')


@pytest.mark.parametrize('seconds,left', [(54.4, 0.6), (44, 11), (55.2, None)])
def test_seconds_left_when_the_spike_was_defused(seconds, left):
    raw = rounds(('blue', (10, 'plant', 'red1'), (seconds, 'defuse', 'blue0')))
    found = finds.last_second(player(raw, 'blue0'))
    assert found == (left and (pytest.approx(10 - left), f'defused, {left:.1f}s left'))
    assert finds.last_second(player(raw)) is None


def test_seconds_left_when_the_spike_was_planted():
    raw = rounds(('red', (99.9, 'plant', 'red0')), ('red', (50, 'plant', 'red0')))
    assert finds.procrastinator(player(raw))[1] == 'planted, 0.1s left'
    assert finds.procrastinator(player(rounds(('red', (101, 'plant', 'red0'))))) is None


def test_only_an_ability_kill_is_thrown_far():
    raw = rounds(('red', (5, 'red0', 'blue0'), (9, 'red0', 'blue4')))
    assert finds.kobe(player(raw)) is None
    change(raw, 1, 5, gun=None)
    assert finds.kobe(player(raw)) == (30, '30 m ability kill')


@pytest.mark.parametrize('seconds,words', [
    ((5, 6, 6.5), '3 kills in 1.5s'), ((5, 5, 5), '3 kills at once')])
def test_three_kills_in_a_blink(seconds, words):
    raw = rounds(('red', *((t, 'red0', f'blue{k}') for k, t in enumerate(seconds))))
    assert finds.blink(player(raw))[1] == words
    over_two_rounds = rounds(('red', (5, 'red0', 'blue0'), (6, 'red0', 'blue1')), KILL)
    assert finds.blink(player(over_two_rounds)) is None


def test_no_shield_counts_outside_of_the_pistol_rounds():
    raw = rounds(*[KILL] * 14)
    for number in (1, 2, 13, 14):
        gear(raw, number, 'red0', armor={'name': None})
    assert finds.unarmoured(player(raw)) == (2, '2 kills, no shield')
    gear(raw, 14, 'red0', armor={'name': 'Light Armor'})
    assert finds.unarmoured(player(raw)) == (1, 'a kill, no shield')


def test_the_arena_is_nowhere_near_the_map():
    raw = change(rounds(KILL, KILL), 1, 5, at=ARENA, where={'red0': ARENA})
    p = player(raw)
    assert finds.arena(p) == (1, 'won an Iso duel')
    assert [bool(k.spot) for k in p.kills] == [False, True]
    assert player(raw, 'blue0').deaths[0].near == ()        # nobody was near or far
    assert finds.arena(player(change(raw, 2, 5, at=ARENA))) == (2, 'won 2 Iso duels')


# --- just silly -------------------------------------------------------------

def test_the_fifth_kill_is_stolen():
    four = [(5 + k, 'red0', f'blue{k}') for k in range(4)]
    assert finds.ace_thief(player(rounds(('red', *four, (20, 'red1', 'blue4'))), 'red1')) == (
        1, ("stole player 0's ace", "stole a friend's ace"))
    assert finds.ace_thief(player(rounds(('red', *four, (20, 'red0', 'blue4'))))) is None
    first = rounds(('red', (4, 'red1', 'blue4'), *four))    # which is fair
    assert finds.ace_thief(player(first, 'red1')) is None


@pytest.mark.parametrize('new,n', [
    ({}, 1), ({'hits': (1, 0, 0)}, 0), ({'hits': (0, 2, 0)}, 0), ({'helpers': ()}, 0),
    ({'gun': 'Operator'}, 0), ({'gun': None}, 0)])
def test_a_kill_somebody_else_had_nearly_made(new, n):
    raw = change(rounds(KILL), 1, 5, **{'hits': (0, 1, 0), 'helpers': ['red1'], **new})
    assert finds.yoink(player(raw)) == (n, 'a stolen kill' if n else '0 stolen kills')


def test_many_guns_or_only_one():
    raw = rounds(*[('red', *((5 + k, 'red0', f'blue{k}') for k in range(4)))] * 3)
    assert finds.soulmates(player(raw)) == (100, ('12/12 Vandal kills', '12 Vandal kills'))
    change(raw, 1, 5, gun='Ghost')
    change(raw, 1, 6, gun=None)                             # an ability is no gun
    change(raw, 1, 7, gun='Melee')                          # and neither is a knife
    assert finds.soulmates(player(raw)) == (75, ('9/12 Vandal kills', '9 Vandal kills'))
    assert finds.commitment(player(raw)) == (2, 'kills with 2 guns')
    assert finds.soulmates(player(rounds(KILL))) is None    # too few to call it love


def test_as_many_kills_as_deaths():
    even = [KILL, DEATH] * 3
    assert finds.complicated(player(rounds(*even, ('red', (5, 'red0', 'blue1'))))) == (
        3, ('3-3 in duels vs player 5', '3-3 duels vs 1 foe'))
    assert finds.complicated(player(rounds(*even, KILL))) is None


def test_who_was_always_near_whom():
    """The next one stands 5 m away, and is gone for two in three moments."""
    raw = rounds(*[('red', (5, 'red0', 'blue0'), (6, 'blue1', 'red1'), (7, 'red0', 'blue1'))] * 10)
    assert finds.clingy(player(raw)) == (
        pytest.approx(100 / 3),
        ('10 times near player 1', '10 times near 1 ally', '10 times together'))
    assert finds.clingy(player(rounds(KILL))) is None       # too few moments to say


def test_the_same_spot():
    raw = rounds(*[('red', (5, 'red0', 'blue0'), (9, 'blue1', 'red0'))] * 4)
    assert finds.lease(player(raw)) == (4, '1 spot, 4 kills')
    assert finds.groundhog(player(raw)) == (4, '1 spot, 4 deaths')
    away = {'x': 301, 'y': 0}
    change(raw, 1, 5, where={'red0': away})
    change(raw, 1, 9, at=away)
    assert finds.lease(player(raw))[0] == finds.groundhog(player(raw))[0] == 3


def test_a_kill_from_the_grave():
    events = ('red', (5, 'blue0', 'red0'), (7, 'red0', 'blue0'))
    assert finds.haunting(player(rounds(events))) == (1, 'a kill while dead')
    both = rounds(('red', (5, 'blue0', 'red0'), (5, 'red0', 'blue0')))
    assert finds.haunting(player(both))[0] == 0             # at the same moment
    revived = scored(raw_match(events, revive=('red0',)))
    assert finds.haunting(player(revived))[0] == 0


def test_the_most_credits_kept():
    raw = gear(rounds(*quiet(3)), 2, 'red0', remaining=8750)
    assert finds.retirement(player(raw)) == (8750, 'sat on 8,750 credits')
    for rnd in raw['rounds']:
        rnd['player_stats'][0]['economy'] = {}
    assert finds.retirement(player(raw)) is None


def test_a_gun_from_the_floor():
    raw = rounds(KILL, KILL, KILL)                          # they had a Phantom
    change(raw, 1, 5, gun='Phantom')
    change(raw, 2, 5, gun='Ghost')
    assert finds.thrift(player(raw)) == (1, 'a looted-gun kill')
    gear(raw, 1, 'red0', weapon={'name': 'Ghost'})
    assert finds.thrift(player(raw)) == (2, '2 looted-gun kills')


@pytest.mark.parametrize('new,n', [
    ({}, 1), ({'hits': (0, 1, 4)}, 0), ({'helpers': ['red1']}, 0), ({'gun': 'Judge'}, 0)])
def test_nothing_but_leg_shots(new, n):
    raw = change(rounds(KILL), 1, 5, **{'hits': (0, 0, 5), 'helpers': (), **new})
    assert finds.kneecaps(player(raw))[0] == n


# --- teasing ----------------------------------------------------------------

def test_who_was_fed():
    raw = rounds(*[('blue', (5, 'blue3', 'red0'))] * 3, ('blue', (5, 'blue1', 'red0')))
    assert finds.chef(player(raw)) == (3, ('3 deaths to player 8', '3 deaths to 1 foe'))
    assert finds.chef(player(raw, 'red1')) is None


def test_a_death_next_to_a_teammate():
    """red1 stands 5 m away, red2 is 10."""
    raw = rounds(DEATH, ('red', (5, 'blue0', 'red0'), (6, 'red2', 'blue0')))
    assert finds.left_on_read(player(raw)) == (1, 'a death, no help')
    assert finds.bystander(player(raw, 'red1')) == (2, 'stood by 2 deaths')
    assert finds.bystander(player(raw, 'red2'))[0] == 0     # too far away to be blamed
    got_them = rounds(('red', (5, 'blue0', 'red0'), (20, 'red1', 'blue0')))
    assert finds.bystander(player(got_them, 'red1'))[0] == 0


def test_the_explosion_counts_for_the_spike():
    raw = rounds(('red', (10, 'plant', 'red1'), (55.1, 'blue0', 'blue0')))
    assert finds.beeping(player(raw, 'blue0')) == (1, 'blown up once')


def test_far_from_everybody():
    raw = change(rounds(DEATH), 1, 5, at={'x': 500, 'y': -8000})
    assert finds.left_chat(player(raw)) == (80, 'died 80 m from us')
    alone = rounds(('blue', (5, 'blue0', 'red1'), (6, 'blue0', 'red2'), (7, 'blue0', 'red0')))
    assert finds.left_chat(player(alone)) is None           # few were left to be near


def test_carried_to_a_win():
    raw = rounds(('red', *((5 + k, 'red1', f'blue{k}') for k in range(4)), (15, 'red0', 'blue4')))
    assert finds.passenger(player(raw)) == (0, 'won with 1 kill')
    assert finds.passenger(player(raw, 'red2')) == (20, 'won with 0 kills')
    assert finds.passenger(player(raw, 'blue0')) is None


def test_a_full_buy_for_nothing():
    raw = rounds(KILL, *quiet(3))
    assert finds.refund(player(raw)) == (3, '3 full buys, 0 kills')
    gear(raw, 2, 'red0', loadout_value=3800)
    gear(raw, 3, 'red0', armor={'name': None})
    assert finds.refund(player(raw)) == (1, 'a full buy, 0 kills')


@pytest.mark.parametrize('heads,words', [(0, '0 heads in 40 hits'), (1, '1 head in 41 hits')])
def test_no_heads(heads, words):
    raw = rounds(KILL)
    stats = raw['players']['all_players'][0]['stats']
    stats.update(headshots=heads, bodyshots=30, legshots=10)
    assert finds.allergic(player(raw))[1] == words
    stats['bodyshots'] = 3
    assert finds.allergic(player(raw)) is None              # too few to say


def test_kills_that_did_not_help():
    lost = ('blue', *((5 + k, 'red0', f'blue{k}') for k in range(4)))
    assert finds.empty_calories(player(rounds(lost, lost, lost, KILL))) == (
        pytest.approx(1200 / 13), '12/13 kills in vain')
    assert finds.empty_calories(player(rounds(lost))) is None


def test_rounds_without_a_kill():
    raw = rounds(KILL, *quiet(4), KILL, *quiet(2))
    assert finds.vegan(player(raw)) == (4, 'no kill for 4 rounds')


def test_a_loss_despite_everything():
    raw = rounds(('red', *wipe('blue')), KILL, *quiet(3, 'blue'))
    assert finds.back_pain(player(raw)) == (2, '2 kills, still lost')
    assert finds.back_pain(player(raw, 'blue0')) is None
    assert finds.back_pain(player(rounds(KILL, *quiet(1, 'blue')))) is None     # a draw is no loss


def test_one_peek_too_many():
    raw = change(rounds(DEATH, DEATH), 1, 5, gun='Operator')
    assert finds.peek(player(raw)) == (1, '1 death to an Op')


def test_a_teammate_who_was_not_an_enemy():
    raw = rounds(('red', (5, 'red0', 'red3'), (9, 'red1', 'red1')))
    assert finds.hr(player(raw)) == (1, ('killed their own player 3', 'killed a teammate'))
    assert finds.hr(player(raw, 'red1')) is None            # only themselves


# --- damage -----------------------------------------------------------------

def hurt(raw, number, who, foe, much):
    raw['rounds'][number - 1]['player_stats'][AT[who]]['damage_events'].append(
        {'receiver_puuid': foe, 'headshots': 0, 'bodyshots': 1, 'legshots': 0, 'damage': much})
    return raw


def test_damage_is_saved_by_player_and_enemy():
    raw = rounds(KILL, *quiet(1))
    for much in (60, 45):
        hurt(raw, 2, 'red0', 'blue3', much)
    hurt(raw, 2, 'red0', 'red1', 40)                        # a teammate is no enemy
    replay = build(raw)
    assert [rnd['dmg'] for rnd in replay['rounds']] == [[[0, 5, 200]], [[0, 8, 105]]]
    assert Facts(json.loads(json.dumps(replay))).damage == [{(0, 5): 200}, {(0, 8): 105}]


def test_an_enemy_who_was_nearly_dead():
    raw = hurt(rounds(KILL, *quiet(3)), 2, 'red0', 'blue3', 99)
    assert finds.one_shot(player(raw))[0] == 0              # and blue0 did die
    hurt(raw, 3, 'red0', 'blue3', 100)
    hurt(raw, 4, 'red0', 'blue3', 140)
    assert finds.one_shot(player(raw)) == (2, 'left 2 nearly dead')


def test_rounds_without_any_damage():
    raw = hurt(rounds(KILL, *quiet(3)), 2, 'red0', 'blue3', 5)
    assert finds.pacifist(player(raw)) == (2, '2 harmless rounds')


@pytest.mark.parametrize('spoil', [
    lambda rnd: rnd['player_stats'].pop(),
    lambda rnd: rnd['player_stats'][0].pop('damage_events'),
    lambda rnd: rnd['player_stats'][0]['damage_events'][0].update(damage=None)],
    ids=['a player', 'their list', 'an amount'])
def test_damage_that_is_not_all_known_is_not_counted(spoil):
    raw = rounds(KILL)
    spoil(raw['rounds'][0])
    p = player(raw)
    assert p.facts.damage is finds.one_shot(p) is finds.pacifist(p) is None


def test_a_match_saved_before_damage_was_kept():
    replay = build(game('rb'))
    for rnd in replay['rounds']:
        del rnd['dmg']
    p = Player(Facts(replay), 0, str)
    assert finds.one_shot(p) is finds.pacifist(p) is None
    assert finds.vegan(p) and p.facts.lines[0].kills


def test_everyone_stands_five_metres_apart():
    """What the distances in here rest on."""
    assert spot('red1')['x'] - spot('red0')['x'] == 500 and spot('blue0')['y'] == 3000
