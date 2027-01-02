"""The floor of a map, and everybody's guessed way over it."""

import json
import math

import numpy as np
import pytest

from replay_chart import painter_for
from round_replay import Cast, build, tell
from stage_floor import floors_for
from stage_maps import MAPS
from stage_motion import CHEST, EYE, HEAD, Guessed, look
from tests.replays import FakeAssets, raw_match, spot
from tests.stages import START, collision, floors


def guessed(*events, blocks=(), hurt=None):
    replay = build(raw_match(('red', *events)))
    for event in replay['rounds'][0]['e']:              # everybody faces the other team
        event['p'] = [[i, x, y, math.pi / 2 * (1 if i < 5 else -1)] for i, x, y, _ in event['p']]
    cast = Cast(replay, {'red0': 'Ming'})
    story = tell(replay, 1, cast)
    painter = painter_for(replay, story, cast, FakeAssets())
    return Guessed(story, cast, painter.ground, painter.tracks, floors(*blocks), hurt), painter


# --- the floor ---------------------------------------------------------------

def test_the_floor_is_what_can_be_reached():
    # A crate to jump on, a tower nobody gets up on, and a roof over a part of the floor.
    there = floors((400, 400, 700, 700, 0, 100), (1500, 400, 1800, 700, 0, 600), (2000, 2000, 2600, 2600, 300, 320))
    assert there.under(1000, 1000) == pytest.approx([0], abs=.1)
    assert there.under(550, 550) == pytest.approx([100], abs=.1)     # and not inside it
    assert there.under(1650, 550) == [] and there.near(1650, 550)
    assert there.under(2300, 2300) == pytest.approx([0], abs=.1)
    assert there.under(9000, 9000) == []


def test_a_way_goes_around_a_wall_and_stays_on_the_floor():
    there = floors((-1500, 1400, 2500, 1450, 0, 300))
    way = there.way([(500, 500), (500, 2500)])
    assert way[0][:2] == (500, 500) and way[-1][:2] == (500, 2500)
    assert max(x for x, _, _ in way) > 2500 and all(abs(z) < 1 for _, _, z in way)
    assert max(math.dist(a[:2], b[:2]) for a, b in zip(way, way[1:])) < 60
    assert there.way([(500, 500), (9000, 9000)]) is None


def test_a_way_up_a_rope_goes_straight_there():
    # Up on a tower that no stair leads to, but one beside it does.
    there = floors((0, 1500, 600, 2100, 0, 100), (0, 2100, 600, 2700, 0, 200), (0, 2700, 600, 3300, 0, 300))
    way = there.along([(300, 500), (300, 3000)])
    assert way[0] == pytest.approx((300, 500, 0), abs=.1) and way[-1] == pytest.approx((300, 3000, 300), abs=.1)
    assert {round(x) for x, _, _ in way} == {300} and all(b[2] >= a[2] - .1 for a, b in zip(way, way[1:]))
    # Whatever has no floor lies on a line between what has one.
    beyond = floors((0, 1500, 600, 2100, 0, 600)).along([(300, 500), (300, 3000)])
    assert max(abs(z) for _, _, z in beyond) < 1


def test_an_ability_takes_somebody_onto_a_crate_but_not_onto_a_roof():
    # A tall crate, and a closed room of the same height.
    room = [(-1000, 2000, -400, 2020, 0, 300), (-1000, 2580, -400, 2600, 0, 300), (-1000, 2000, -980, 2600, 0, 300),
            (-420, 2000, -400, 2600, 0, 300), (-1000, 2000, -400, 2600, 280, 300)]
    there = floors((0, 1500, 600, 2100, 0, 300), *room)
    assert there.under(300, 1800) == pytest.approx([300], abs=.1) and there.beside(300, 1800) == (300, 1800)
    assert there.under(-700, 2300) == []
    x, y = there.beside(-700, 2300)
    assert there.under(x, y) == pytest.approx([0], abs=.1)
    # At its edge they stand next to it, not on it.
    x, y = there.beside(300, 1510)
    assert there.under(x, y) == pytest.approx([0], abs=.1)
    # Nobody walks over it who only wants to get to the other side.
    past, onto = there.way([(300, 1300), (300, 2300)]), there.way([(300, 1300), (300, 1800)])
    assert max(z for _, _, z in past) < 1 and onto[-1] == pytest.approx((300, 1800, 300), abs=.1)
    down = there.way([(300, 1800, 300), (300, 2300)])
    assert down[0][2] == pytest.approx(300, abs=.1) and down[-1][2] == pytest.approx(0, abs=.1)


def test_floor_that_a_map_lacks_can_be_added():
    ramp = ((3500, 0, 0), (4500, 0, 100), (4500, 1000, 100), (3500, 1000, 0))
    assert floors().under(4000, 500) == []
    there = floors(ground=(ramp,))
    assert there.under(4000, 500) == pytest.approx([50], abs=.1)
    assert there.way([(3000, 500), (4400, 500)])[-1][2] == pytest.approx(90, abs=.1)
    for stage in MAPS.values():
        for a, b, c, d in stage.ground:         # anticlockwise from above, or it is a ceiling
            assert all((q[0] - p[0]) * (r[1] - p[1]) > (q[1] - p[1]) * (r[0] - p[0]) for p, q, r in ((a, b, c), (a, c, d)))


def test_whoever_was_recorded_in_a_wall_stands_beside_it():
    there = floors((0, 1500, 600, 2100, 0, 600))
    x, y = there.beside(300, 1600)
    assert there.under(x, y) and math.dist((x, y), (300, 1600)) < 200
    assert there.beside(300, 1000) == (300, 1000) and there.beside(9000, 9000) == (9000, 9000)


def test_a_map_that_cannot_be_read_has_no_floors(tmp_path):
    (tmp_path / 'map.json').write_text('{"sets": {}}')
    assert floors_for(str(tmp_path / 'map.json'), (START,)) is None
    assert floors_for(str(tmp_path / 'none.json'), (START,)) is None
    (tmp_path / 'good.json').write_text(json.dumps(collision()))
    assert floors_for(str(tmp_path / 'good.json'), (START,))


# --- the way over it ---------------------------------------------------------

def test_recorded_places_are_kept_and_whoever_shoots_looks_at_the_victim():
    motion, _ = guessed((5, 'red0', 'blue0'), (9, 'blue1', 'red1'))
    states = motion.at(5000)
    for name, i, off in (('red0', 0, 2), ('blue1', 6, 40)):         # who kills stands still, the other may not
        assert states[i].at == pytest.approx((spot(name)['x'], spot(name)['y'], 0), abs=off)
    (ax, ay), (bx, by) = spot('red0').values(), spot('blue0').values()
    yaw, _ = look((ax, ay, EYE), (bx, by, HEAD))
    assert states[0].yaw == pytest.approx(yaw, abs=.03)
    assert not motion.exact and motion.health(0, 5000) is None and not motion.reloads


def test_a_kill_has_as_many_shots_as_hits_and_the_last_is_the_kill():
    motion, _ = guessed((5, 'red0', 'blue0'))
    assert [f.t for f in motion.fires] == pytest.approx([5000 - 2000 / 9.75, 5000 - 1000 / 9.75, 5000])
    assert [round(f.to[2]) for f in motion.fires] == [CHEST, CHEST, HEAD]
    death, = motion.deaths
    assert (death.t, death.who, death.by) == (5000, 5, 0)
    assert 5 not in motion.at(5001)


def test_somebody_without_a_kill_holds_what_they_bought():
    motion, _ = guessed((5, 'red0', 'blue0'), (9, 'red3', 'red3'))
    assert motion.gun(0, 0) == 'Vandal' and motion.gun(2, 0) == 'Phantom'
    assert not [f for f in motion.fires if f.who == 3]      # a fall is no shot


def test_people_walk_over_a_crate_and_not_through_it():
    # Everybody comes from a spawn, some 10 m away.
    motion, painter = guessed((12, 'red0', 'blue0'), blocks=((900, 1700, 1300, 2300, 0, 100),))
    heights = [state.at[2] for t in range(int(motion.start), 12_000, 100) for state in motion.at(t).values()]
    assert min(heights) > -2 and max(heights) < 102


# --- as people play ------------------------------------------------------------

# Something to hide behind next to both of them, and to step out from.
COVER = ((80, 250, 700, 300, 0, 300), (-700, 2700, -80, 2750, 0, 300))


def in_sight(motion, t, a=0, b=5):
    here = motion.at(t)
    return motion.floors.sees(*((x, y, z + EYE - 14) for x, y, z in (here[a].at, here[b].at)))


def speeds(motion, i, start, end, step=20):
    at = [motion.at(t)[i].at for t in range(start, end + 1, step)]
    return [math.dist(a[:2], b[:2]) / step * 10 for a, b in zip(at, at[1:])]        # metres a second


@pytest.mark.parametrize('t', range(9, 15))
def test_two_enemies_step_into_each_others_sight_just_before_the_kill(t):
    motion, _ = guessed((t, 'red0', 'blue0'), blocks=COVER)
    seen = [in_sight(motion, t * 1000 - back) for back in range(0, 3_001, 40)]
    assert seen[0] and not all(seen)
    first = seen.index(False) * 40
    assert 200 <= first < 3_000
    # Out from behind something means sideways, and whoever shoots stands.
    out = [math.dist(motion.at(t * 1000 - first)[i].at[:2], motion.at(t * 1000)[i].at[:2]) for i in (0, 5)]
    assert 20 < max(out) < 500
    assert max(speeds(motion, 0, t * 1000 - 100, t * 1000)) < 2
    # Before it they aim where the other will be.
    here = motion.at(t * 1000 - first)
    yaw, _ = look(here[0].at, here[5].at)
    assert abs(math.remainder(here[0].yaw - yaw, 2 * math.pi)) < math.radians(15)


def test_nobody_is_faster_than_the_game_allows_or_snaps_round():
    motion, _ = guessed((9, 'red0', 'blue0'), (10, 'blue1', 'red1'), (10.3, 'blue1', 'red2'), (14, 'red3', 'blue3'), blocks=COVER)
    for i in (0, 4, 6, 9):
        assert max(speeds(motion, i, int(motion.start), 16_000)) < 7.5
        yaws = [motion.at(t)[i].yaw for t in range(int(motion.start), 16_000, 20)]
        assert max(abs(b - a) for a, b in zip(yaws, yaws[1:])) < math.radians(60)
    # They do more than stand about, and look up and down as well.
    states = [motion.at(t)[4] for t in range(0, 14_000, 100)]
    assert len({state.pitch for state in states}) > 10
    assert sum(speed > .3 for speed in speeds(motion, 4, 0, 14_000)) > 200


def test_views_drift_and_turn_and_hardly_ever_hop():
    motion, _ = guessed((9, 'red0', 'blue0'), (10, 'blue1', 'red1'), (10.3, 'blue1', 'red2'), (14, 'red3', 'blue3'), blocks=COVER)
    hops = seconds = 0
    for i in (0, 4, 6, 7, 9):
        yaws = np.array([motion.at(t)[i].yaw for t in range(int(motion.start), 14_000, 20)])
        fast = np.abs(np.degrees(np.diff(np.unwrap(yaws)))) / .02 > 15
        begins, ends = np.flatnonzero(np.diff(np.r_[0, fast, 0])).reshape(-1, 2).T
        hops, seconds = hops + int((ends - begins < 10).sum()), seconds + len(yaws) * .02
    assert hops / seconds < .3                          # it was once a second when they did


def test_a_victim_who_hit_back_was_looking_at_the_killer():
    for t in range(9, 21):
        motion, _ = guessed((t, 'red0', 'blue0'), blocks=COVER, hurt={(5, 0): 80})
        state = motion.deaths[0].state
        yaw, _ = look(state.at, motion.at(t * 1000)[0].at)
        assert abs(math.remainder(state.yaw - yaw, 2 * math.pi)) < math.radians(13)


def test_a_victim_who_hit_back_shot_back():
    shots = 0
    for t in range(9, 15):
        motion, _ = guessed((t, 'red0', 'blue0'), blocks=COVER, hurt={(5, 0): 80})
        back = [f.t for f in motion.fires if f.who == 5]
        assert len(back) <= 2 and all(in_sight(motion, when) and when < t * 1000 for when in back)
        assert all(math.dist(f.to[:2], motion.at(f.t)[0].at[:2]) < 1 for f in motion.fires if f.who == 5)
        assert not [f for f in guessed((t, 'red0', 'blue0'), blocks=COVER)[0].fires if f.who == 5]
        shots += len(back)
    assert shots > 3


def test_nobody_turns_to_their_killer_right_after_a_kill_of_their_own():
    motion, _ = guessed((9, 'red0', 'blue0'), (9.08, 'blue1', 'red0'), hurt={(0, 6): 80})
    yaws = [motion.at(t)[0].yaw for t in range(8_000, 9_080, 20)]
    assert max(abs(math.remainder(b - a, 2 * math.pi)) for a, b in zip(yaws, yaws[1:])) < math.radians(35)
    assert not [f for f in motion.fires if f.who == 0 and f.t > 9_000]


def test_the_same_round_always_looks_the_same():
    one, two = (guessed((9, 'red0', 'blue0'), (12, 'blue1', 'red1'), blocks=COVER)[0] for _ in range(2))
    assert all(one.at(t) == two.at(t) for t in range(0, 13_000, 500)) and one.fires == two.fires


def test_life_goes_on_after_the_last_kill():
    motion, _ = guessed((9, 'red0', 'blue0'))
    assert sum(speeds(motion, 0, 9_000, 13_000)) > 0
    assert set(motion.at(13_000)) == set(range(10)) - {5}
