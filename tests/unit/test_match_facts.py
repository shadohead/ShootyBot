"""Every number on the match card and page, counted from made-up rounds."""

import pytest

from match_facts import (Chance, Facts, backing, chances, duels, favourite, flow, nemesis, support,
                         together)
from round_replay import SPIKE, build, played_rounds
from tests.matches import game, scored, surrendered, wipe
from tests.replays import PLAYERS, raw_match
from valorant_client import ValorantClient

AT = {puuid: i for i, puuid in enumerate(PLAYERS)}


def facts(*rounds, **options):
    return Facts(build(scored(raw_match(*rounds, **options))))


def test_a_line_matches_the_scoreboard_and_the_rounds():
    f = facts(('red', (5, 'red0', 'blue0'), (6, 'red0', 'blue1'), (7, 'red0', 'blue2')),
              ('blue', (5, 'blue0', 'red0')))
    line = f.lines[AT['red0']]
    assert line[:3] == (3, 1, 0)
    assert (line.acs, line.adr, line.hs) == (375, 300, 33)      # 750 score, 600 damage, 2 rounds
    assert (line.first_kills, line.first_deaths, line.multikills) == (1, 1, 1)
    assert line.kast == 50                                      # died untraded in round 2
    assert f.lines[AT['red1']].kast == 100 and f.lines[AT['red1']].assists == 3


def test_lines_equal_the_stored_stat_rows():
    """The trends and the coach read those rows, so both have to agree."""
    raw = scored(raw_match(
        ('red', (5, 'red0', 'blue0'), (6, 'blue1', 'red0'), (7, 'red1', 'blue1'), (30, 'plant', 'red2')),
        ('blue', *wipe('red', 3)), ('blue', (4, 'red2', 'red2'), (9, 'blue2', 'red3')),
        ('red', *wipe('blue', 4, start=20))))
    f, client = Facts(build(raw)), ValorantClient()
    for puuid, i in AT.items():
        row, line = client.build_match_stats_row(raw, puuid), f.lines[i]
        assert (line.kills, line.deaths, line.assists) == (row['kills'], row['deaths'], row['assists'])
        assert line.kast == round(100 * row['kast_rounds'] / 4)
        assert (line.first_kills, line.first_deaths) == (row['first_bloods'], row['first_deaths'])
        assert sum(k.killer == i for k in f.kills) == row['kills']


def test_numbers_that_cannot_be_known_are_none():
    raw = raw_match(('red', (5, 'red0', 'blue0')), ('red', (5, 'red1', 'blue0')))
    for stats in raw['rounds'][1]['player_stats']:
        for kill in stats['kill_events']:
            kill['kill_time_in_round'] = None
    f = Facts(build(raw))
    assert not f.complete
    assert set(f.lines[AT['red0']]) == {None}


def test_a_replay_saved_before_totals_were_kept_still_works():
    replay = build(game('rrb'))
    del replay['totals'], replay['surrendered']
    line = Facts(replay).lines[AT['red0']]
    assert line.kills is line.acs is line.hs is None and line.kast is not None
    assert flow(replay, 'red').story


def test_trades_and_who_could_have_made_them():
    f = facts(('red', (5, 'blue0', 'red0'), (7, 'red1', 'blue0'),       # traded
               (20, 'blue1', 'red2'), (24, 'red3', 'blue1'),            # a second too late
               (30, 'red3', 'blue2'), (31, 'red3', 'blue3')))
    assert [k.avenged for k in f.kills if k.killer == AT['red1']] == [AT['red0']]
    assert support(f, AT['red0']) == (0, 1, 0, 1, 0)
    assert support(f, AT['red1']) == (0, 0, 1, 0, 0)
    assert support(f, AT['red2']) == (0, 0, 0, 0, 1)
    assert backing(f)[AT['red1'], AT['red0']] == (0, 1)
    # red4 gets the assist for red3's three kills.
    assert backing(f)[AT['red4'], AT['red3']] == (3, 0)
    assert not any(helper >= 5 for helper, helped in backing(f) if helped < 5)


def test_nobody_could_trade_the_last_one_alive():
    f = facts(('blue', *wipe('red')))
    assert [support(f, i).deaths_left for i in range(5)] == [1, 1, 1, 1, 0]


def test_duels_favourites_and_nemeses():
    f = facts(('red', (5, 'red0', 'blue0'), (6, 'red0', 'blue1')),
              ('red', (5, 'red0', 'blue1'), (9, 'blue2', 'red0')),
              ('blue', (5, 'blue2', 'red0'), (6, 'blue2', 'red1')))
    assert duels(f)[AT['red0'], AT['blue1']] == 2 and duels(f)[AT['blue2'], AT['red0']] == 2
    assert favourite(f, AT['red0']) == (AT['blue1'], 2, 0)
    assert nemesis(f, AT['red0']) == (AT['blue2'], 2, 0)
    assert favourite(f, AT['red1']) is None and nemesis(f, AT['red2']) is None


def test_killing_yourself_is_a_death_but_nobodys_kill():
    f = facts(('red', (5, 'blue0', 'blue0'), (8, 'red0', 'blue1')))
    assert [(d.victim, d.killer) for d in f.deaths] == [(AT['blue0'], None), (AT['blue1'], AT['red0'])]
    assert len(f.kills) == 1 and f.kills[0].opening
    assert not any(duels(f)[i, AT['blue0']] for i in range(10))


def test_dying_to_the_spike_is_told_apart():
    raw = raw_match(('red', (30, 'plant', 'red0'), (75, 'blue0', 'blue0')))
    raw['rounds'][0]['player_stats'][5]['kill_events'][0]['damage_weapon_name'] = SPIKE
    replay = build(raw)
    replay['rounds'][0]['e'][-1]['w'] = SPIKE
    assert [d.spike for d in Facts(replay).deaths] == [True]


def test_a_stand_is_the_last_one_alive_against_whoever_was_left():
    f = facts(('red', (5, 'blue0', 'red1'), (6, 'blue0', 'red2'), (7, 'blue0', 'red3'),
               (8, 'red0', 'blue0'), (9, 'red0', 'blue1'), (10, 'blue2', 'red4'),
               (20, 'red0', 'blue2'), (25, 'red0', 'blue3'), (30, 'red0', 'blue4')))
    assert (1, AT['red0'], 3, True) in f.stands


def test_a_defuse_with_someone_left_is_a_ninja():
    f = facts(('blue', (20, 'plant', 'red0'), (40, 'defuse', 'blue1')),
              ('blue', (10, 'plant', 'red0'), *wipe('red', start=20), (50, 'defuse', 'blue1')))
    assert f.defuses[AT['blue1']] == 2 and f.ninjas[AT['blue1']] == 1
    assert f.plants[AT['red0']] == 2


def test_a_team_together_is_the_sum_of_its_players():
    facts = Facts(build(game("rrbrrbrrrrbrrrrr")))
    for team in ("red", "blue"):
        players = [i for i, side in enumerate(facts.team) if side == team]
        helped, all_of_it = [support(facts, i) for i in players], together(facts, team)
        assert all_of_it.openings == sum(facts.lines[i].first_kills for i in players)
        assert all_of_it.assists == sum(facts.lines[i].assists for i in players)
        assert all_of_it.traded == (sum(h.deaths_traded for h in helped),
                                    sum(h.deaths_traded + h.deaths_left for h in helped))
        assert all_of_it.after_first == chances(facts, team)["first"]
    assert together(facts, "red").openings + together(facts, "blue").openings == 16


def test_what_a_team_did_is_unknown_without_any_kills():
    raw = raw_match(("red",), ("blue",))
    raw["rounds"][0]["plant_events"] = None
    replay = build(raw)
    for rnd in replay["rounds"]:
        rnd["timed"] = False
    facts = Facts(replay)
    assert not facts.kills_known
    ours = together(facts, "red")
    assert ours.openings is ours.traded is ours.after_first is None
    assert together(facts, None).assists == 0           # a match against nobody


def test_chances_say_what_became_of_a_good_start():
    f = facts(('red', (5, 'red0', 'blue0'), (6, 'red0', 'blue1'), (40, 'red0', 'blue2')),
              ('blue', (5, 'red0', 'blue0'), (6, 'red0', 'blue1'), *wipe('red', 2, start=20)),
              ('red', (5, 'blue0', 'red0'), *wipe('blue', 1)))
    made = chances(f, 'red')
    assert made['first'] == Chance(1, 2) and made['second'] == Chance(1, 1)
    assert made['ahead'] == Chance(2, 3)
    assert made['richer'] == Chance(0, 0)
    for rnd, ours in zip(f.replay['rounds'], (5_000, 3_900, 1_000)):
        for i in range(5):
            rnd['buy'][i][0] = ours
    assert chances(f, 'red')['richer'] == Chance(1, 1)
    assert chances(f, 'blue')['richer'] == Chance(0, 1)


# ---------------------------------------------------------------------------
# How the match went
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('results, won, story', [
    ('bbbbb' + 'r' * 13, True, "Came back from 0-5"),
    ('rrrrr' + 'b' * 13, False, "Threw away a 5-0 lead"),
    ('r' * 8 + 'b' * 13, False, "Threw away an 8-0 lead"),
    ('rb' * 12 + 'rr', True, "Needed 26 rounds to settle it"),
    ('r' * 13, True, "Never behind, won 13 in a row"),
    ('brrbrrbrrbrrrrrrb', True, "Won 6 rounds in a row"),
    ('rbbrrbbrrbbrbrbrbrbrbrb', False, "Close all the way"),
    ('bbbbbrrrrbbbbbb' + 'bb', False, "Lost 8 rounds in a row"),
    ('bbbbbrrrrrbrbrbrbrbrbb', False, "Nearly came back from 0-5"),
    ('bbrbbrbbrbbrbbrbb', False, "4-8 at half-time"),
])
def test_the_story_of_a_match(results, won, story):
    replay = build(game(results))
    played = flow(replay, 'red')
    assert (played.won, played.story) == (won, story)
    assert (played.us, played.them) == (results.count('r'), results.count('b'))
    other = flow(replay, 'blue')
    assert other.won is not won and (other.us, other.them) == (played.them, played.us)


def test_the_parts_of_a_match():
    parts = flow(build(game('r' * 7 + 'b' * 5 + 'b' * 7 + 'r' * 5 + 'rr')), 'red').parts
    assert [p[1:] for p in parts] == [(1, 12, 7, 5), (13, 24, 5, 7), (25, 26, 2, 0)]
    assert parts[2].name == 'Overtime'
    quick = flow(build(game('rrrrbr', mode='Swiftplay')), 'red').parts
    assert [p[1:3] for p in quick] == [(1, 4), (5, 6)]


def test_the_halves_are_named_after_our_side():
    raw = game('r' * 13)
    replay = build(raw, lambda rounds, *_: ['red'] * 12 + ['blue'])
    assert [p.name for p in flow(replay, 'red').parts] == ['Attack', 'Defense']
    assert [p.name for p in flow(replay, 'blue').parts] == ['Defense', 'Attack']


def test_a_draw_has_no_winner():
    assert flow(build(game('rb' * 12, mode='Unrated')), 'red').won is None


def test_a_surrender_leaves_out_the_rounds_nobody_played():
    """Henrik fills the match up with them, which halved everyone's average."""
    raw = surrendered(game('bbbbbrb'), 7, 'blue')
    replay = build(raw)
    assert len(replay['rounds']) == 7 and replay['score'] == {'red': 1, 'blue': 6}
    ours, theirs = flow(replay, 'red'), flow(replay, 'blue')
    assert (ours.won, ours.us, ours.them, ours.story) == (False, 1, 6, "We called it early")
    assert (theirs.won, theirs.story) == (True, "They gave up")
    plain = Facts(build(game('bbbbbrb')))
    assert Facts(replay).lines == plain.lines
    kept = played_rounds(raw)
    assert kept['metadata']['rounds_played'] == 7 and raw['metadata']['rounds_played'] == 14
    assert played_rounds(kept) is kept and build(kept) == replay


def test_whoever_gave_up_at_a_tie_lost():
    replay = build(surrendered(game('rbrbrb'), 7, 'red'))
    assert flow(replay, 'red').won is True and flow(replay, 'blue').won is False
