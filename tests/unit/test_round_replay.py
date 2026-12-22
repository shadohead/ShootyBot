"""What a round replay says happened: trades, untraded deaths, 1v1s and leads."""

import json

import pytest

from round_replay import Cast, build, key_rounds, our_team, stories, tell
from tests.replays import raw_match, spot

NAMES = {'red0': 'ming', 'red1': 'Alex'}


def story(*events, winner='red', names=NAMES, **match):
    replay = build(raw_match((winner, *events), **match))
    return tell(replay, 1, Cast(replay, names))


def tags(beat):
    return [tag.text for tag in beat.tags]


def test_the_saved_replay_is_plain_json_without_names():
    replay = build(raw_match(('red', (5, 'red0', 'blue0')), ('blue', (9, 'blue1', 'red1'))))
    assert json.loads(json.dumps(replay)) == replay
    assert 'riot-' not in json.dumps(replay)
    assert replay['score'] == {'red': 1, 'blue': 1}
    kill = replay['rounds'][0]['e'][0]
    assert (kill['t'], kill['w'], len(kill['p'])) == (5000, 'Vandal', 9)
    assert kill['at'] == [spot('blue0')['x'], spot('blue0')['y']]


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
    assert [b.text for b in told.beats[:2]] == [
        'ming (Jett) died', 'Enemy Jett was killed by enemy Omen, on their own team']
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


def test_sides_come_from_the_resolver():
    replay = build(raw_match(('red', (5, 'red0', 'blue0'))), lambda rounds, roster, mode: ['blue'])
    assert tell(replay, 1, Cast(replay, NAMES)).side == 'defense'


def test_the_story_is_told_from_the_linked_players_side():
    replay = build(raw_match(('red', (5, 'red0', 'blue0'))))
    assert our_team(replay, {'blue1': 'Sam'}) == 'blue'
    assert our_team(replay, {}) == 'red'                    # nobody linked: the winners
    assert Cast(replay, {}, {'blue1'}).us == 'blue'         # linked but not nameable here
    told = tell(replay, 1, Cast(replay, {'blue1': 'Sam'}))
    assert (told.won, told.beats[0].good) == (False, False)


def test_only_linked_players_are_named():
    told = story((5, 'red2', 'blue0'), (6, 'red0', 'blue1'))
    assert told.beats[0].text == 'Teammate Sova killed enemy Jett with Vandal'
    assert told.beats[1].text == 'ming (Jett) killed enemy Omen with Vandal'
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
