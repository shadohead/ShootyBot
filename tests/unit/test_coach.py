"""The coaching maths, and that players are told the truth about luck."""

import math
import random
from collections import Counter
from datetime import timedelta

import pytest

import coach
import trends
from tests.seasons import START, game, role_of, season

HOUR = timedelta(hours=1)
LATER = START + timedelta(days=999)


@pytest.fixture(scope='module')
def pool():
    """Six hundred games in which nothing about the player ever changes."""
    return season(600, seed=7)


def dated(rows, first=0):
    """The rows again, an hour apart."""
    return [dict(r, _started_at_utc=START + HOUR * (first + i), match_id=f'm{first + i}')
            for i, r in enumerate(rows)]


def goal_at(games, stat, block=coach.BLOCK_GAMES):
    return coach.Goal(stat, coach.started(games[-1]) + HOUR / 2, coach.baseline(stat, games), block)


def verdicts(before_pool, after_pool, trials, seed, stat=None, block=coach.BLOCK_GAMES):
    """Verdicts of goals set on the stat a player was worst at lately, or on ``stat``."""
    rnd, found = random.Random(seed), Counter()
    for _ in range(trials):
        before = dated(rnd.choices(before_pool, k=100))
        after = dated(rnd.choices(after_pool, k=block), first=100)
        goal = goal_at(before, stat or coach.standings(before)[0].stat, block)
        found[coach.progress(goal, after, LATER).verdict] += 1
    return found


# --- Stats and games ---------------------------------------------------------

@pytest.mark.parametrize('key', [k for k in coach.REVIEW if k in trends.STATS])
def test_every_stat_agrees_with_the_trends(pool, key):
    assert coach.value(key, pool[:50]) == pytest.approx(
        trends.STATS[key].compute(trends.accumulate(pool[:50])))


def test_stats_that_need_the_rounds_wait_for_them():
    row = game(random.Random(1), analysed=False)
    assert [k for k in coach.REVIEW if coach.parts(k, row) is None] == ['fdr', 'mk2', 'kast', 'surv']


def test_only_finished_competitive_games_count():
    rows = season(5)
    rows[0]['mode'] = 'unrated'
    rows[1]['rounds_played'] = 7            # a remake or a forfeit
    rows[2]['rounds_played'] = None
    rows[3]['_started_at_utc'], rows[3]['started_at'] = None, 'garbage'
    assert coach.ranked_games(rows[::-1]) == [rows[4]]


@pytest.mark.parametrize('rounds, won, share', [
    (20, 1, 13 / 20), (20, 0, 7 / 20), (24, 1, 13 / 24), (26, 1, 14 / 26), (30, 0, 14 / 30),
    (28, None, 0.5)])
def test_rounds_won_from_the_result(rounds, won, share):
    assert coach.rounds_won({'rounds_played': rounds, 'won': won}) == pytest.approx(share)


# --- One game ----------------------------------------------------------------

def test_a_game_is_compared_with_the_same_role():
    rows = [game(random.Random(i), START + HOUR * i, i, agent='Sova' if i % 2 else 'Jett',
                 assists=0.45 if i % 2 else 0.15) for i in range(100)]
    today = game(random.Random(5), START + HOUR * 100, 100, agent='Sova', assists=0.45)
    alike = coach.compare('apr', [today], rows, role_of)
    assert (alike.role, alike.games) == ('initiator', 50)
    assert alike.usual > coach.compare('apr', [today], rows).usual + 0.1
    # Too few games in the role, or an unknown agent: everything is the usual.
    assert coach.compare('apr', [dict(today, agent='Omen')], rows, role_of).role is None
    assert coach.compare('apr', [dict(today, agent='Newcomer')], rows, role_of).games == 100


def test_a_game_without_a_death_counts_with_the_others(pool):
    """Its kills belong in the K/D of several games; alone it has none."""
    before, rest = pool[:100], pool[100:104]
    flawless = dict(rest[0], kills=26, deaths=0)
    evening = [flawless, *rest[1:]]
    expected = sum(r['kills'] for r in evening) / sum(r['deaths'] for r in evening)
    assert coach.value('kd', evening) == pytest.approx(expected)
    assert coach.compare('kd', evening, before, role_of).value == pytest.approx(expected)
    assert coach.value('kd', [flawless]) is None
    assert coach.compare('kd', [flawless], before, role_of) is None
    # One in the history moves the usual a little, not what counts as luck.
    plain, moved = coach.baseline('kd', before), coach.baseline('kd', [*before[1:], flawless])
    assert plain.value < moved.value < plain.value + 0.1
    assert moved.spread == pytest.approx(plain.spread, rel=0.1)


def test_the_scoreline_is_allowed_for(pool):
    """A K/D is judged against games that went the same way, or every loss would be a bad game."""
    history = pool[:100]
    lost = min(pool[100:200], key=coach.rounds_won)
    won = max(pool[100:200], key=coach.rounds_won)
    in_a_loss, in_a_win = (coach.compare('kd', [g], history) for g in (lost, won))
    assert in_a_loss.usual < in_a_loss.plain - 0.1 and in_a_win.usual > in_a_win.plain + 0.1
    assert coach.compare('hs', [lost], history).usual == coach.compare('hs', [won], history).usual


def test_a_review_finds_what_was_far_from_usual(pool):
    history, today = pool[:100], dict(pool[100])
    today.update(headshots=30, bodyshots=30, legshots=0, first_deaths=9)
    result = coach.review(today, history)
    assert (result.strength.stat, result.focus.stat) == ('hs', 'fdr')
    assert result.strength.value > result.strength.high
    assert result.focus.value > result.focus.high and result.focus.spreads < 0


def test_a_review_mostly_leaves_ordinary_games_alone(pool):
    flagged = [coach.review(pool[i], pool[:i], role_of) for i in range(100, 250)]
    # Nine stats are looked at, so one of them strays in about half of all games.
    assert 0.3 < sum(bool(r.strength) for r in flagged) / 150 < 0.6
    assert 0.3 < sum(bool(r.focus) for r in flagged) / 150 < 0.6


def test_nothing_is_said_before_there_is_a_usual(pool):
    assert coach.review(pool[19], pool[:19]) == (None, None, ())
    assert len(coach.review(pool[20], pool[:20]).all) == len(coach.REVIEW)


def test_the_recap_has_a_line_for_two_or_three_of_five(pool):
    found = [coach.standouts([pool[i]], pool[:i], role_of) for i in range(100, 400)]
    assert 0.4 < sum(any(f) for f in found) / 300 < 0.6
    ups, downs = zip(*found)
    assert abs(sum(map(bool, ups)) - sum(map(bool, downs))) < 45        # neither is favoured
    assert all(c.spreads >= coach.STANDOUT <= c.plain_spreads for c in ups if c)
    assert all(c.spreads <= -coach.STANDOUT >= c.plain_spreads for c in downs if c)


def test_games_together_are_judged_as_strictly_as_one(pool):
    found = [coach.compare(key, pool[i:i + 4], pool[:i], role_of, coach.REVIEW)
             for i in range(100, 396, 2) for key in coach.REVIEW]
    assert 0.05 < sum(abs(c.spreads) >= coach.STANDOUT for c in found) / len(found) < 0.15
    # Four of them leave less to luck than one.
    one, four = (coach.compare('hs', pool[100:n], pool[:100]) for n in (101, 104))
    assert four.high - four.low < 0.7 * (one.high - one.low)
    assert four.value == pytest.approx(coach.value('hs', pool[100:104]))


def test_every_role_of_an_evening_has_its_own_usual():
    rows = [game(random.Random(i), START + HOUR * i, i, agent='Sova' if i % 2 else 'Jett',
                 assists=0.45 if i % 2 else 0.15) for i in range(100)]
    jett, sova = (game(random.Random(7), START + HOUR * 100, 100, agent=a, assists=0.3)
                  for a in ('Jett', 'Sova'))
    low, high = (coach.compare('apr', [g], rows, role_of) for g in (jett, sova))
    both = coach.compare('apr', [jett, sova], rows, role_of)
    assert both.usual == pytest.approx((low.usual + high.usual) / 2) and both.role is None
    assert coach.compare('apr', [sova, sova], rows, role_of).role == 'initiator'


def test_a_game_can_go_far_up_and_far_down(pool):
    today = dict(pool[100], headshots=30, bodyshots=30, legshots=0, first_deaths=9)
    best, worst = coach.standouts([today], pool[:100])
    assert (best.stat, worst.stat) == ('hs', 'fdr')
    assert best.plain == pytest.approx(coach.baseline('hs', pool[:100]).value)


def test_a_line_has_to_look_like_one_next_to_the_plain_usual(pool):
    """Great for a crushing loss is not something to print as "1.4 K/D, usually 1.0"."""
    lost = dict(min(pool[100:200], key=coach.rounds_won))
    kd = coach.compare('kd', [lost], pool[:100])
    error = (kd.value - kd.usual) / kd.spreads
    lost['kills'] = math.ceil((kd.usual + coach.STANDOUT * error) * lost['deaths'])
    kd = coach.compare('kd', [lost], pool[:100])
    assert kd.spreads >= coach.STANDOUT > kd.plain_spreads > 0
    best, _ = coach.standouts([lost], pool[:100])
    assert best is None or best.stat != 'kd'


def test_losing_badly_is_not_something_to_work_on():
    """When every stat follows the scoreline, a lost game has no low of its own."""
    rnd = random.Random(4)
    games = season(300, 9)
    for row in games:
        rate = 130 + 200 * (coach.rounds_won(row) - .5) + rnd.gauss(0, 10)
        row['damage_made'] = round(row['rounds_played'] * rate)
    lost = [i for i in range(100, 300) if coach.rounds_won(games[i]) < .35]
    assert len(lost) > 15

    def lows(level):
        found = [coach.compare('adr', [games[i]], games[:i], level=level) for i in lost]
        return sum(c.spreads <= -coach.STANDOUT for c in found) / len(found)
    assert lows(()) > .2 > .1 > lows(coach.REVIEW)
    low = [coach.standouts([games[i]], games[:i])[1] for i in lost]
    assert sum(bool(c) and c.stat == 'adr' for c in low) / len(low) < .1


# --- Form --------------------------------------------------------------------

def test_form_is_the_share_of_games_beaten(pool):
    history = pool[:100]
    best = dict(pool[100], damage_made=9_000, damage_received=500, kast_rounds=20,
                first_bloods=10, first_deaths=0)
    worst = dict(pool[100], damage_made=300, damage_received=5_000, kast_rounds=2,
                 first_bloods=0, first_deaths=9, assists=0)
    assert coach.form(best, history) == 100 and coach.form(worst, history) == 0
    scores = [coach.form(pool[i], pool[:i]) for i in range(100, 400)]
    assert 45 < sum(scores) / len(scores) < 55


def test_form_waits_for_sixty_analysed_games(pool):
    unread = [dict(r, has_rich=0) for r in pool[100:200]]
    assert coach.form(pool[59], pool[:59]) is None
    assert coach.form(pool[60], pool[:59] + unread) is None
    assert coach.form(pool[60], pool[:60] + unread) is not None
    assert coach.form(unread[0], pool[:60]) is None


def test_recent_form_skips_games_still_waiting(pool):
    rows = pool[:70]
    rows[68] = dict(rows[68], has_rich=0)
    recent = coach.recent_form(rows, 4)
    assert [r['match_id'] for r, _ in recent] == ['m65', 'm66', 'm67', 'm69']
    assert recent[-1][1] == coach.form(rows[69], rows[:69])
    assert len(coach.recent_form(pool[:63], 8)) == 3


# --- Goals: what counts ------------------------------------------------------

def test_a_goal_counts_the_next_twenty_ranked_games(pool):
    games = dated(pool[:130])
    goal = goal_at(games[:100], 'hs')
    assert coach.progress(goal, games[:100], LATER) == ((), None, (), None, 0.0)
    part = coach.progress(goal, games[:119], LATER)
    assert (len(part.games), part.verdict) == (19, None)
    full = coach.progress(goal, games, LATER)
    assert [r['match_id'] for r in full.games] == [f'm{i}' for i in range(100, 120)]
    assert full.verdict and full == coach.progress(goal, games[:120], LATER)
    assert full.value == coach.value('hs', games[100:120])


def test_a_game_being_analysed_keeps_its_place(pool):
    games = dated(pool[:125])
    games[110] = dict(games[110], has_rich=0, analysis_version=0)
    now = coach.started(games[-1])
    goal = goal_at(games[:100], 'fdr')
    held = coach.progress(goal, games, now)
    assert (len(held.games), len(held.waiting), held.verdict) == (19, 1, None)
    # After a week without one its place goes to the next game.
    done = coach.progress(goal, games, now + coach.GIVE_UP)
    assert done.verdict and done.games[-1]['match_id'] == 'm120'
    # A stat that needs no analysis doesn't wait for it.
    assert coach.progress(goal_at(games[:100], 'hs'), games, now).verdict


def test_a_long_break_changes_nothing(pool):
    games = dated(pool[:120])
    goal = goal_at(games[:100], 'adr')
    split = games[:110] + [dict(r, _started_at_utc=coach.started(r) + timedelta(days=90))
                           for r in games[110:]]
    assert coach.progress(goal, split, LATER).value == coach.progress(goal, games, LATER).value


def test_a_draw_and_overtime_count(pool):
    games = dated(pool[:120])
    games[105] = dict(games[105], won=None, rounds_played=28)
    assert len(coach.progress(goal_at(games[:100], 'adr'), games, LATER).games) == 20


def test_the_verdict_compares_what_is_shown(pool):
    goal = coach.Goal('fdr', START, coach.Usual(14.5, 40.0, 2000, 100))
    bars = coach.bars(goal)
    assert bars.improved < bars.better < 14.5 < bars.slipped
    just = float(coach.text('fdr', bars.improved).rstrip('%'))
    assert coach.verdict(goal, just + 0.04) == 'improved'
    assert coach.verdict(goal, just + 0.06) == 'better'
    assert coach.verdict(goal, 14.5) == 'flat'
    assert coach.verdict(goal, bars.slipped + 0.1) == 'slipped'


def test_what_an_improvement_came_to():
    before = [dict(game(random.Random(i), START + HOUR * i, i), rounds_played=20, first_deaths=3)
              for i in range(100)]
    before[0]['first_deaths'], before[1]['first_deaths'] = 2, 4
    after = [dict(r, _started_at_utc=coach.started(r) + timedelta(days=30), first_deaths=2)
             for r in before[2:22]]
    done = coach.progress(goal_at(before, 'fdr'), after, LATER)
    assert done.verdict == 'improved' and done.saved == pytest.approx(20)


# --- Goals: luck -------------------------------------------------------------

def test_luck_rarely_passes_for_improvement(pool):
    """Even for the stat someone was worst at lately, which would get better by
    itself if it were compared with the slump that made them pick it."""
    found = verdicts(pool, pool, trials=700, seed=1)
    assert 0.03 < found['improved'] / 700 < 0.10
    assert 0.03 < found['slipped'] / 700 < 0.10
    assert found['improved'] + found['better'] < 0.25 * 700
    assert verdicts(pool, pool, trials=400, seed=2, block=40)['improved'] < 0.12 * 400


@pytest.mark.parametrize('stat, change, twenty, forty', [
    ('hs', dict(headshots=0.24), 0.80, 0.95),
    ('fdr', dict(first_deaths=0.073), 0.40, 0.60),
    ('adr', dict(more_damage=15), 0.35, 0.55),
    ('mk2', dict(more_kills=0.04), 0.45, 0.65),
])
def test_real_improvement_is_recognised(pool, stat, change, twenty, forty):
    better = season(300, seed=9, **change)
    assert verdicts(pool, better, 200, 3, stat)['improved'] > twenty * 200
    assert verdicts(pool, better, 200, 4, stat, block=40)['improved'] > forty * 200


def test_getting_worse_is_never_an_improvement(pool):
    worse = season(300, seed=9, headshots=0.15)
    found = verdicts(pool, worse, 200, 5, 'hs')
    assert found['improved'] == 0 and found['slipped'] > 100


def test_standings_put_the_weakest_stat_first(pool):
    games = pool[:100] + season(20, seed=3, headshots=0.10)
    found = coach.standings(games)
    assert {s.stat for s in found} == set(coach.GOALS)
    assert found[0].stat == 'hs' and found[0].low
    assert [s.spreads for s in found] == sorted(s.spreads for s in found)
    # Only what has enough games behind it can be a goal.
    unread = [dict(r, has_rich=0) for r in games[:90]] + games[90:]
    assert {s.stat for s in coach.standings(unread)} == {'hs', 'adr', 'apr'}
    assert coach.standings(games[:39]) == []


def test_a_change_that_came_with_another_role_is_named():
    def played(agent, assists, first, count):
        return [game(random.Random(first + i), START + HOUR * (first + i), first + i, agent=agent,
                     assists=assists) for i in range(count)]
    before = played('Jett', 0.15, 0, 60) + played('Sova', 0.45, 60, 40)
    goal = goal_at(before, 'apr')
    swapped = played('Sova', 0.45, 100, 20)
    assert coach.progress(goal, swapped, LATER).verdict == 'improved'
    assert coach.role_shift(goal, swapped, before, role_of) == 'initiator'
    mixed = played('Jett', 0.40, 100, 12) + played('Sova', 0.70, 112, 8)
    assert coach.role_shift(goal, mixed, before, role_of) is None
    assert coach.role_shift(goal, swapped, before, lambda agent: None) is None


# --- What goes with a stat ---------------------------------------------------

def played_under(row):
    return {'agent': row['agent'], 'map': row['map'], 'role': role_of(row['agent']),
            'day': 'weekend' if coach.started(row).weekday() >= 5 else None}


def test_a_real_difference_is_found():
    rnd = random.Random(1)
    rows = [game(rnd, START + HOUR * i, i, agent=agent, headshots=0.14 if agent == 'Omen' else 0.24)
            for i, agent in enumerate(rnd.choices(('Omen', 'Jett', 'Sova'), k=150))]
    found = coach.finding('hs', rows, played_under)
    assert found.name == 'Omen' and found.inside < found.outside - 5
    assert found.inside_games + found.outside_games == 150
    assert coach.finding('hs', rows, played_under) == found


def test_nothing_is_found_where_there_is_nothing():
    """With a dozen things to look at, one always stands out by luck."""
    found = sum(bool(coach.finding('hs', season(120, seed=100 + i), played_under))
                for i in range(120))
    assert found <= 14


def test_a_slow_change_is_not_blamed_on_what_changed_with_it():
    """Someone who got better and also switched maps in the same month."""
    rnd = random.Random(2)
    rows = [game(rnd, START + HOUR * i, i, headshots=0.14 if i < 100 else 0.24) for i in range(200)]
    for i, row in enumerate(rows):
        row['map'] = 'Bind' if i < 100 else 'Lotus'
    found = coach.finding('hs', rows, lambda r: {'map': r['map']})
    assert found is None


def test_too_little_to_compare():
    assert coach.finding('hs', season(1), played_under) is None
    assert coach.finding('hs', season(15), played_under) is None
