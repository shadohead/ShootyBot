"""What a round replay says happened: trades, untraded deaths, 1v1s and leads."""

import json

import pytest

from round_replay import (OFF_MAP, SPIKE, Cast, attackers, build, buy_type, clock, key_rounds,
                          our_team, recap_rounds, stories, tell)
from tests.replays import raw_match, spot

NAMES = {'red0': 'ming', 'red1': 'Alex'}


def story(*events, winner='red', names=NAMES, **match):
    replay = build(raw_match((winner, *events), **match))
    return tell(replay, 1, Cast(replay, names))


def tags(beat):
    return [tag.text for tag in beat.tags]


def test_the_saved_replay_is_plain_json_with_in_game_names():
    replay = build(raw_match(('red', (5, 'red0', 'blue0')), ('blue', (9, 'blue1', 'red1'))))
    assert json.loads(json.dumps(replay)) == replay
    assert replay['players'][0] == ['red0', 'Jett', 'red', 'riot-red0']
    assert replay['score'] == {'red': 1, 'blue': 1}
    kill = replay['rounds'][0]['e'][0]
    assert (kill['t'], kill['w'], len(kill['p'])) == (5000, 'Vandal', 9)
    assert kill['at'] == [spot('blue0')['x'], spot('blue0')['y']]
    assert kill['h'] == [1, 2, 0] and kill['as'] == [1]
    assert replay['rounds'][0]['buy'][3] == [3900, 300, 'Phantom', 'Heavy Armor']


@pytest.mark.parametrize('raw', [
    {}, {'data': []}, raw_match(('red',), mode='Deathmatch'),
    dict(raw_match(('red',)), rounds=[])])
def test_matches_without_rounds_have_no_replay(raw):
    assert build(raw) is None


def test_a_kill_without_a_time_leaves_the_round_without_events():
    raw = raw_match(('red', (5, 'red0', 'blue0'), (9, 'red0', 'blue1')))
    raw['rounds'][0]['player_stats'][0]['kill_events'][0]['kill_time_in_round'] = None
    replay = build(raw)
    assert replay['rounds'][0]['e'] == [] and replay['rounds'][0]['win'] == 'red'
    told = tell(replay, 1, Cast(replay, NAMES))
    assert told.beats == () and told.headlines == ('Won',)


@pytest.mark.parametrize('gap,traded', [(0, False), (0.001, True), (3, True), (3.001, False)])
def test_the_trade_window(gap, traded):
    told = story((10, 'blue0', 'red0'), (10 + gap, 'red1', 'blue0'))
    death = next(b for b in told.beats if b.victim == 0)
    kill = next(b for b in told.beats if b.victim == 5)
    assert ('Not traded' in tags(death)) is not traded
    assert any(t.startswith('Traded ming in') for t in tags(kill)) is traded
    assert (kill.avenged == 0) is traded


def test_a_trade_needs_the_killer_and_a_teammate():
    told = story((10, 'blue0', 'red0'), (11, 'red1', 'blue1'), (12, 'blue0', 'blue2'))
    assert 'Not traded' in tags(told.beats[0])
    assert told.beats[1].avenged is None and told.beats[2].avenged is None


def test_an_enemy_trade_is_named_as_theirs():
    told = story((10, 'red0', 'blue0'), (11.5, 'blue1', 'red0'))
    assert 'They traded in 1.5s' in tags(told.beats[1])


def test_an_untraded_death_gives_the_nearest_living_teammate():
    told = story((5, 'blue0', 'red1'), (20, 'blue0', 'red0'))
    assert told.beats[1].helper == (2, 10)      # red1 is down, so red2, 10 m away
    assert 'Nearest teammate 10 m' in tags(told.beats[1])


def test_the_last_death_cannot_be_untraded():
    told = story(*((10 * i, 'blue0', f'red{i}') for i in range(5)), winner='blue')
    assert 'Not traded' in tags(told.beats[3]) and 'Not traded' not in tags(told.beats[4])


def test_self_deaths_and_team_kills_are_deaths_but_nobodys_kill():
    told = story((5, 'red0', 'red0'), (6, 'blue1', 'blue0'), (7, 'red1', 'blue1'))
    assert (told.beats[1].us, told.beats[1].them) == (4, 4)
    assert tags(told.beats[0]) == [] and tags(told.beats[2]) == ['First blood']


FOUR_EACH = [(i + 1, 'red0', f'blue{i}') for i in range(4)] + [
    (i + 10, 'blue4', f'red{i}') for i in range(1, 5)]


def test_a_1v1_is_marked_for_both_players_and_its_winner_named():
    told = story(*FOUR_EACH, (30, 'red0', 'blue4'))
    assert '1v1: ming v enemy Raze' in tags(told.beats[7])
    assert told.beats[-1].tags[0].text == 'Ace: ming'
    assert 'ming won the 1v1' in told.headlines


def test_a_lost_clutch_ends_with_the_death_not_the_later_defuse():
    told = story((5, 'plant', 'red1'),
                 *((i + 10, 'blue0', f'red{i}') for i in range(1, 5)),
                 (20, 'red0', 'blue1'), (22, 'blue0', 'red0'), (30, 'defuse', 'blue0'),
                 winner='blue')
    lost = [i for i, b in enumerate(told.beats) if 'ming lost the 1v5' in tags(b)]
    assert lost == [6] and 'They defused' in tags(told.beats[7])


def test_deaths_after_a_defuse_open_no_clutch():
    told = story((5, 'plant', 'blue0'), (8, 'blue0', 'red2'), (9, 'blue0', 'red3'),
                 (10, 'blue0', 'red4'), (12, 'defuse', 'red0'), (13, 'blue0', 'red1'))
    assert not any('1v' in text for b in told.beats for text in tags(b))
    assert not any('Not traded' in text for text in tags(told.beats[-1]))


def test_a_thrown_lead_and_a_comeback_mirror_each_other():
    events = [(1, 'red0', 'blue0'), (2, 'red0', 'blue1'), *(
        (i + 10, f'blue{2 + i % 3}', f'red{i}') for i in range(5))]
    ours = story(*events, winner='blue')
    assert ours.headlines[0] == 'Lost from 5v3'
    assert 'Up 5v3, lost the round' in tags(ours.beats[1])
    theirs = story(*events, winner='blue', names={'blue3': 'Sam'})
    assert 'Won from 3v5' in theirs.headlines
    assert 'Down 3v5, won the round' in tags(theirs.beats[1])


def test_a_revived_player_counts_again():
    told = story((5, 'blue0', 'red0'), (20, 'blue0', 'red0'), revive=('red0',))
    assert len(told.beats) == 2
    assert [b.us for b in told.beats] == [4, 4]


@pytest.mark.parametrize('sage_dies,headline', [
    (True, 'ming clutched the 1v4'),        # the revived player finished it alone
    (False, None)])                         # two were standing: nobody's clutch
def test_a_resurrection_ends_the_last_stand(sage_dies, headline):
    events = [(5 + i, 'blue0', f'red{i}') for i in range(4)]
    events += [(20, 'red4', 'blue0')] + [(22, 'blue1', 'red4')] * sage_dies
    events += [(30 + i, 'red0', f'blue{i}') for i in range(1, 5)]
    replay = build(raw_match(('red', *events), revive=('red0',)))
    for e in replay['rounds'][0]['e'][1:5]:         # still down until after the first trade
        e['p'] = [p for p in e['p'] if p[0] != 0]
    told = tell(replay, 1, Cast(replay, {'red0': 'ming', 'red4': 'Sage'}))
    assert [b.us for b in told.beats[3:6]] == [1, 1, 1 if sage_dies else 2]
    assert [h for h in told.headlines if 'clutched' in h] == [headline] * bool(headline)
    assert not any('Sage clutched' in tag for b in told.beats for tag in tags(b))


def test_sides_come_from_the_resolver():
    replay = build(raw_match(('red', (5, 'red0', 'blue0'))), lambda rounds, roster, mode: ['blue'])
    assert tell(replay, 1, Cast(replay, NAMES)).side == 'defense'


def test_overtime_swaps_sides_every_round_starting_as_the_match_did():
    known = ['red'] * 12 + ['blue'] * 12
    replay = build(raw_match(*[('red', (5, 'red0', 'blue0'))] * 28), lambda *_: known + [None] * 4)
    sides = [tell(replay, n, Cast(replay, NAMES)).side for n in range(24, 29)]
    assert sides == ['defense', 'attack', 'defense', 'attack', 'defense']
    # A plant settles it, whatever the order says, and nothing known stays unknown.
    replay['rounds'][25]['atk'] = 'red'
    assert attackers(replay, 26) == 'red'
    replay['rounds'][0]['atk'] = replay['rounds'][20]['atk'] = None
    assert attackers(replay, 25) is None and attackers(replay, 21) is None


def test_somebody_in_an_arena_is_nobodys_nearest_teammate():
    """Iso's arena is far off the map, and help was once "568 m away"."""
    raw = raw_match(('red', (5, 'blue0', 'red0'), (20, 'blue0', 'red2')))
    first, second = raw['rounds'][0]['player_stats'][5]['kill_events']
    for place in first['player_locations_on_kill']:
        if place['player_puuid'] == 'red1':
            place['location'] = {'x': OFF_MAP + 5_000, 'y': 0}
    second['victim_death_location'] = {'x': OFF_MAP + 5_000, 'y': 0}
    replay = build(raw)
    told = tell(replay, 1, Cast(replay, NAMES))
    assert told.beats[0].helper == (2, 10)              # red1 fights elsewhere: red2 it is
    assert told.beats[1].helper is None and 'Not traded' in tags(told.beats[1])


@pytest.mark.parametrize('ms,shown', [(0, '0:00'), (61_900, '1:01'), (-1, '-0:01'), (-5_000, '-0:05')])
def test_the_clock_runs_from_before_zero(ms, shown):
    assert clock(ms) == shown


def test_the_story_is_told_from_the_linked_players_side():
    replay = build(raw_match(('red', (5, 'red0', 'blue0'))))
    assert our_team(replay, {'blue1': 'Sam'}) == 'blue'
    assert our_team(replay, {}) == 'red'                    # nobody linked: the winners
    assert Cast(replay, {}, {'blue1'}).us == 'blue'         # linked but not nameable here
    told = tell(replay, 1, Cast(replay, {'blue1': 'Sam'}))
    assert (told.won, told.beats[0].good) == (False, False)


def test_players_who_never_linked_go_by_their_in_game_name():
    replay = build(raw_match(('blue', (5, 'red2', 'blue0'),
                              *((i + 6, 'blue4', f'red{i}') for i in range(5)))))
    cast = Cast(replay, NAMES, others={p[0]: p[3] for p in replay['players'] if p[0] != 'blue0'})
    told = tell(replay, 1, cast)
    # Neither a name's own spelling nor whose player it is gets lost.
    assert '1v4: riot-red4' in tags(told.beats[4])
    assert 'riot-red4 lost the 1v4' in told.headlines
    assert 'Ace by enemy riot-blue4' in told.headlines
    assert (cast.short(0), cast.short(5), cast.short(9)) == ('ming', 'Jett', 'riot-blue4')


def test_a_player_without_a_name_goes_by_their_agent():
    raw = raw_match(('red', (5, 'red0', 'blue0')))
    del raw['players']['all_players'][1]['name']
    assert build(raw)['players'][1] == ['red1', 'Omen', 'red', None]
    # Both teams can have a Raze, so a phrase always says whose.
    told = story(*((i + 1, 'blue4', f'red{i}') for i in range(5)), winner='blue')
    assert '1v5: our Raze' in tags(told.beats[3])
    assert 'Our Raze lost the 1v5' in told.headlines and 'Ace by enemy Raze' in told.headlines


def test_key_rounds_are_the_most_telling_in_playing_order():
    replay = build(raw_match(
        ('red', (5, 'red0', 'blue0')),
        ('red', *((i + 1, 'red1', f'blue{i}') for i in range(5))),
        ('red',),
        ('blue', (1, 'red0', 'blue0'), (2, 'red0', 'blue1'),
         *((i + 10, 'blue2', f'red{i}') for i in range(5)))))
    told = stories(replay, Cast(replay, NAMES))
    assert [s.number for s in key_rounds(told, 2)] == [2, 4]
    assert [s.number for s in key_rounds(told, 9)] == [1, 2, 4]     # never an empty round


def test_a_recap_shows_the_best_win_and_the_most_telling_loss():
    def three(killer, *order):
        return [(10 * n + 1, killer, v) for n, v in enumerate(order)]
    dull = ('red', (5, 'red0', 'blue0'))
    replay = build(raw_match(
        dull,
        ('red', *three('red1', 'blue0', 'blue1', 'blue2')),
        ('red', *three('red1', *(f'blue{i}' for i in range(5)))),
        ('blue', (1, 'red0', 'blue0'), (2, 'red0', 'blue1'),
         *((i + 10, f'blue{2 + i % 3}', f'red{i}') for i in range(5))),
        ('blue', *three('blue2', *(f'red{i}' for i in range(5))))))
    told = stories(replay, Cast(replay, NAMES))
    # Round 4 threw a 5v3; round 5 was only the enemy playing well.
    assert [(s.number, s.won) for s in recap_rounds(told)] == [(3, True), (4, False)]
    # A quiet match still gets one, as long as any round can be shown.
    replay = build(raw_match(dull, dull, ('red',)))
    assert [s.number for s in recap_rounds(stories(replay, Cast(replay, NAMES)))] == [2]
    replay = build(raw_match(('red',), ('blue',)))
    assert recap_rounds(stories(replay, Cast(replay, NAMES))) == []


def test_a_bigger_lead_lost_stands_out_more():
    def thrown(dead):
        return ('blue', *((i + 1, 'red0', f'blue{i}') for i in range(dead)),
                *((i * 10 + 20, f'blue{4 - i % (5 - dead)}', f'red{i}') for i in range(5)))
    replay = build(raw_match(thrown(3), thrown(2)))
    told = stories(replay, Cast(replay, NAMES))
    assert [s.headlines[0] for s in told] == ['Lost from 5v2', 'Lost from 5v3']
    assert told[0].weight > told[1].weight and recap_rounds(told) == [told[0]]


def test_the_story_carries_the_score_the_buys_and_running_totals():
    replay = build(raw_match(('red', (5, 'red0', 'blue0'), (9, 'blue1', 'red0')),
                             ('blue', (4, 'red0', 'blue0')), ('red', (4, 'red0', 'blue0'))))
    first, second, third = stories(replay, Cast(replay, NAMES))
    assert [s.score for s in (first, second, third)] == [(0, 0), (1, 0), (1, 1)]
    assert first.tally[0] == (0, 0, 0) and second.tally[0] == (1, 1, 0) and third.tally[0] == (2, 1, 0)
    assert second.tally[1] == (0, 0, 1)                     # red1 assisted red0
    assert buy_type(first, range(5)) == (19500, 'Pistol')
    assert buy_type(second, range(5)) == (19500, 'Semi-buy')
    assert second.beats[0].headshot and second.beats[0].weapon == 'Vandal'


def test_totals_are_unknown_after_a_round_with_an_untimed_kill():
    raw = raw_match(('red', (5, 'red0', 'blue0')), ('red', (5, 'red0', 'blue0')))
    raw['rounds'][0]['player_stats'][0]['kill_events'][0]['kill_time_in_round'] = None
    replay = build(raw)
    assert tell(replay, 1, Cast(replay, NAMES)).tally is not None
    assert tell(replay, 2, Cast(replay, NAMES)).tally is None


def test_dying_in_the_explosion_is_not_a_death_but_falling_is():
    """Riot's scoreboard does the same; Henrik calls both a self-kill."""
    replay = build(raw_match(
        ('red', (10, 'plant', 'red0'), (30, 'blue1', 'blue1'), (55.1, 'blue0', 'blue0')), ('red',)))
    fall, blast = (e for e in replay['rounds'][0]['e'] if e['k'] == 'kill')
    assert 'w' not in fall and blast['w'] == SPIKE
    boom, after = stories(replay, Cast(replay, NAMES))
    assert (boom.beats[2].victim, boom.beats[2].weapon) == (5, SPIKE)
    assert after.tally[5] == (0, 0, 0) and after.tally[6] == (0, 1, 0)


@pytest.mark.parametrize('events,end,ending', [
    ([(5, 'red0', 'blue0')], 5000, 'Elimination'),
    ([(5, 'plant', 'red0'), (20, 'defuse', 'blue0'), (22, 'red0', 'blue0')], 20000, 'Spike defused'),
    ([(5, 'plant', 'red0'), (20, 'red0', 'blue0')], 50000, 'Spike detonated')])
def test_when_and_how_a_round_ended(events, end, ending):
    told = story(*events)
    assert (told.end, told.ending) == (end, ending)


def test_a_round_that_ran_out_of_time_lasts_to_the_whistle():
    raw = raw_match(('red', (5, 'red0', 'blue0')))
    raw['rounds'][0]['end_type'] = 'Round timer expired'
    replay = build(raw)
    assert tell(replay, 1, Cast(replay, NAMES)).end == 100_000


def test_hits_are_left_out_when_one_player_killed_another_twice():
    replay = build(raw_match(('red', (5, 'red0', 'blue0'), (15, 'red0', 'blue0')), revive=('blue0',)))
    assert [e.get('h') for e in replay['rounds'][0]['e']] == [None, None]
