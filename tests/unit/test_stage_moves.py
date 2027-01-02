"""How people move and look around, apart from any round."""

import math
from random import Random

import numpy as np
import pytest

import stage_moves as moves
from replay_ground import Walk
from stage_moves import Aim, Glance, Step, short
from stage_sight import Sight
from tests.stages import block

TIMES = np.arange(0, 6_000, moves.TICK)


def far_apart(yaws):
    return np.degrees(np.abs(np.diff(yaws))) / moves.TICK * 1000        # degrees a second


# --- sight -------------------------------------------------------------------

def test_a_wall_hides_somebody_and_a_low_one_or_a_window_does_not():
    # A wall with a hole in it, and a low one behind.
    sight = Sight(np.array(block(-500, 0, -50, 20, 0, 300) + block(50, 0, 500, 20, 0, 300)
                           + block(-50, 0, 50, 20, 0, 100) + block(-500, 500, 500, 520, 0, 100), dtype=float))
    assert not sight.clear((-200, -300, 160), (-200, 300, 160))
    assert sight.clear((0, -300, 160), (0, 300, 160)) and not sight.clear((0, -300, 50), (0, 300, 50))
    assert sight.clear((0, 300, 160), (0, 900, 160)) and not sight.clear((0, 300, 60), (0, 900, 60))
    assert sight.reach((-200, -300, 160), (-200, 700, 160)) == pytest.approx(.3)
    assert sight.clear((9_000, 0, 0), (9_000, 500, 0))      # nothing is there at all


# --- going somewhere -----------------------------------------------------------

def test_a_run_begins_and_ends_gently_and_stopping_is_quicker():
    step = Step(1_000, 3_000, Walk([(0, 0, 0), (1_000, 0, 0)]), 0, 1_000)
    far = [step.far(t) for t in range(900, 3_101, 20)]
    assert far[0] == 0 and far[-1] == 1_000 and far == sorted(far)
    pace = np.diff(far) / 20
    assert pace.max() == pytest.approx(.56, abs=.03)
    assert np.count_nonzero((pace[:60] > .01) & (pace[:60] < .5)) > np.count_nonzero((pace[60:] > .01) & (pace[60:] < .5))
    rolling = step._replace(rolling=(True, True))
    assert np.ptp(np.diff([rolling.far(t) for t in range(1_000, 3_001, 20)])) < 1e-6


def test_between_steps_somebody_stands_and_corners_are_round():
    way = Walk([(0, 0, 0), (500, 0, 0), (500, 500, 0)])
    at = moves.places([Step(500, 2_500, way, 0, 1_000)], (0, 0, 0), TIMES)
    assert tuple(at[0]) == (0, 0, 0) and tuple(at[-1]) == (500, 500, 0)
    corner = np.hypot(*(moves.rounded(at)[:, :2] - (500, 0)).T).min()
    assert 5 < corner < 40
    there = np.concatenate([at, at + (5_000, 0, 0)])            # a teleport stays one
    assert np.abs(moves.rounded(there, [len(at)])[len(at) - 1] - at[-1]).max() < 1e-6


def test_whoever_holds_a_place_is_back_there_in_the_end():
    for seed in range(30):
        steps = moves.holding(Random(seed), 1_000, 6_000, (100, 100, 0), 0, lambda at: (*at, 0))
        assert steps and steps[0].start >= 1_000 and steps[-1].end <= 6_000
        assert all(a.end <= b.start for a, b in zip(steps, steps[1:]))
        assert steps[-1].way.path[-1] == (100, 100, 0)
        assert max(math.dist(step.way.path[0][:2], step.way.path[-1][:2]) for step in steps) < 300
    assert moves.holding(Random(1), 0, 6_000, (0, 0, 0), 0, lambda at: None) == []


# --- looking ---------------------------------------------------------------------

def test_a_number_is_drawn_as_often_as_it_was_measured():
    rng, marks = Random(3), (10, 20, 30, 50, 90)
    found = [moves.draw(rng, marks) for _ in range(8_000)]
    assert np.quantile(found, (.1, .25, .5, .75, .9)) == pytest.approx(marks, rel=.12)
    assert min(moves.draw(rng, (0, 0, 10, 20, 30)) for _ in range(500)) == 0


def test_a_big_turn_is_hardly_slower_than_a_small_one():
    small, big = (moves.turn_ms(math.radians(angle)) for angle in (10, 120))
    assert 90 < small < big < 2.5 * small
    assert moves.turn_ms(math.radians(-10)) == small


def test_the_view_is_where_it_has_to_be_in_time_and_never_snaps():
    aims = moves.in_turn([Aim(2_000, 2_600, (2.8, .1), sure=(2_300, 2_300)),
                          Aim(2_650, 3_200, (-2.8, 0), sure=(3_000, 3_000))])
    for seed in range(20):
        rng = Random(seed)
        view = moves.views(rng, TIMES, np.zeros((len(TIMES), 3)), aims,
                           lambda t: Glance((rng.uniform(-3, 3), 0)))
        for t, yaw in ((2_300, 2.8), (3_000, -2.8)):
            assert abs(short(view[t // moves.TICK][0] - yaw)) < 1e-6
        assert far_apart(view[:, 0]).max() < 2_600


def test_following_an_enemy_comes_before_anything_else():
    look = Aim(1_000, 2_000, (3, 0), sure=(1_950, 1_950))
    follow = Aim(1_900, 2_400, at=lambda t: (t / 10_000, 0), sure=(2_000, 2_300), enemy=True)
    kept = moves.in_turn([look, follow])
    assert kept == [follow]
    view = moves.views(Random(1), TIMES, np.zeros((len(TIMES), 3)), kept, lambda t: Glance((0, 0)))
    assert view[2_200 // moves.TICK][0] == pytest.approx(.22)


def test_looking_around_is_a_drift_and_not_a_hop():
    rng, times = Random(3), np.arange(0, 60_000, moves.TICK)
    view = moves.views(rng, times, np.zeros((len(times), 3)), [], lambda t: Glance(
        (math.radians(rng.uniform(-6, 6)), math.radians(rng.uniform(-2, 2)))))
    speed = far_apart(view[:, 0])
    assert np.degrees(np.ptp(view[:, 0])) > 8           # it does look around,
    assert speed.max() < 80 and np.abs(np.diff(speed)).max() < 15       # and nothing jolts


def test_a_view_is_not_let_go_at_full_speed():
    follow = Aim(500, 2_000, at=lambda t: (t / 2_000, 0), sure=(600, 1_990), enemy=True)
    view = moves.views(Random(2), TIMES, np.zeros((len(TIMES), 3)), [follow], lambda t: Glance((1, 0)))
    speed = far_apart(view[:, 0])[1_000 // moves.TICK:2_100 // moves.TICK]
    assert speed.max() == pytest.approx(math.degrees(.5), abs=.5)
    assert np.abs(np.diff(speed)).max() < .35 * speed.max()


def test_a_view_stays_on_its_point_as_somebody_walks_by():
    at = np.stack([np.linspace(0, 1_000, len(TIMES)), np.zeros(len(TIMES)), np.zeros(len(TIMES))], axis=1)
    view = moves.views(Random(5), TIMES, at, [], lambda t: Glance(
        (math.atan2(2_000, 500 - at[int(t // moves.TICK)][0]), 0), (500, 2_000)))
    off = [view[k][0] - math.atan2(2_000, 500 - at[k][0]) for k in range(len(TIMES))]
    assert np.abs(off).max() < math.radians(3)
