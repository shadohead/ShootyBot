"""Where everyone is at any instant: exact at what is recorded, believable in between."""

import math
import random
from functools import lru_cache

import pytest
from PIL import Image, ImageDraw

import replay_ground
from replay_assets import MapArt
from replay_chart import painter_for
from replay_ground import CELL, DASH_SPEED, DROP, SPRINT, STILL_MS, Ground, Tracks
from replay_pace import Pace
from replay_video import FPS
from round_replay import OFF_MAP, Cast, build, tell
from tests.replays import PLAYERS, FakeAssets, raw_match

SIDES = ['attack'] * 5 + ['defense'] * 5
METRE = 16                              # art pixels
WALLS = ((0, 330, 380, 390), (620, 330, 1024, 390), (440, 480, 584, 560),
         (0, 640, 300, 700), (724, 640, 1024, 700), (300, 700, 360, 860))


class Rooms(FakeAssets):
    """A map of some 60 m each way, with thick walls and more than one way round."""

    def map_art(self, name):
        art = Image.new('RGBA', (1024, 1024), (118, 118, 118, 255))
        for box in WALLS:
            art.paste((0, 0, 0, 0), box)
        # 1 m is 16 px, with the origin in the middle.
        scale = {'xMultiplier': METRE / 100 / 1024, 'yMultiplier': METRE / 100 / 1024,
                 'xScalarToAdd': .5, 'yScalarToAdd': .5}
        return MapArt(art, scale, {'attack': [2700, 0], 'defense': [-2700, 0]})


class SmallRooms(Rooms):
    """The same at half the size, which is about the scale of the real maps."""

    def map_art(self, name):
        art, small = super().map_art(name), Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
        small.paste(art.image.resize((512, 512), Image.NEAREST), (256, 256))
        scale = {key: value / 2 if 'Multiplier' in key else value
                 for key, value in art.transform.items()}
        return art._replace(image=small, transform=scale)


@pytest.fixture(autouse=True)
def fresh_maps():
    replay_ground._grounds.clear()
    yield
    replay_ground._grounds.clear()


@pytest.fixture
def ground():
    return Ground(Rooms().map_art('Rooms'))


def world(at, metre=METRE):
    """Art pixels to world units, whose x runs down the picture."""
    return [round((v - 512) / metre * 100) for v in reversed(at)]


def event(kind, t, who, spots, victim=None, metre=METRE):
    """``spots`` are art pixels per player, the victim's being where they fell."""
    e = {'k': kind, 't': t, 'a': who,
         'p': [[i, *world(at, metre), None] for i, at in spots.items() if i != victim]}
    if kind == 'kill':
        e.update(v=victim, at=world(spots[victim], metre))
    elif kind in ('plant', 'defuse'):
        e['at'] = world(spots[who], metre)
    return e


def metres(a, b, metre=METRE):
    return math.dist(a, b) / metre


def paces(tracks, i, start, end, step=100):
    """Metres a second in every ``step`` ms."""
    spots = [tracks.at(t)[i].at for t in range(start, end + 1, step)]
    return [metres(a, b, tracks.ground.metre) * 1000 / step for a, b in zip(spots, spots[1:])]


# --- before the first kill --------------------------------------------------

def five(x, y, gap=40):
    return [(x + gap * k, y) for k in range(5)]


def test_a_kill_too_early_to_run_to_starts_while_people_still_buy(ground):
    """Everyone used to stand at the spawn and then jump half way across the map."""
    spots = dict(enumerate(five(430, 600) + five(430, 300)))
    tracks = Tracks([event('kill', 2_000, 0, spots, 5)], ground, SIDES)
    assert -30_000 < tracks.start < -2_000
    for i in range(10):
        begin = tracks.at(tracks.start)[i]
        assert metres(begin.at, ground.spawns[SIDES[i]]) < 14
        assert max(paces(tracks, i, int(tracks.start) + 1, 2_000)) <= SPRINT + .1
        assert all(tracks.at(t)[i].shown == 1 for t in range(int(tracks.start) + 1, 2_000, 50))
        assert math.dist(tracks.at(2_000)[i].at, spots[i]) < 1


def test_with_time_enough_the_video_starts_when_the_barriers_drop(ground):
    spots = dict(enumerate(five(430, 600) + five(430, 300)))
    tracks = Tracks([event('kill', 40_000, 0, spots, 5)], ground, SIDES)
    assert tracks.start == 0 and Pace(tell(*story((40, 'red0', 'blue0'))), tracks.start).at(0)[0] == 0


def test_people_get_into_place_at_a_normal_pace_and_hold_there(ground):
    """They used to creep all the way at a few centimetres a second."""
    spots = dict(enumerate(five(430, 600) + five(430, 300)))
    tracks = Tracks([event('kill', 60_000, 0, spots, 5)], ground, SIDES)
    arrived = []
    for i in range(10):
        moving = [p for p in paces(tracks, i, 0, 60_000) if p > .05]
        steps = sorted(moving)[4:]          # but for the instants they set off or stop
        assert min(steps) > 2.5 and max(steps) <= SPRINT + .1
        assert len(moving) < 300            # and stand still for half of the minute or more
        arrived.append(next(t for t in range(0, 60_000, 100) if metres(
            tracks.at(t)[i].at, tracks.at(t + 5_000)[i].at) < .01 and t > 5_000))
    assert len(set(arrived)) > 3            # not all in the same instant


def test_a_team_starts_around_its_spawn_with_everybody_to_be_seen(ground):
    """Five portraits used to lie in a ring 3 m wide, on top of each other."""
    for side in ('attack', 'defense'):
        spots = ground.starts(side)
        assert len(spots) == 5 and all(ground.clear(ground.spawns[side], p) for p in spots)
        assert min(metres(a, b) for a in spots for b in spots if a != b) > 5
        assert max(metres(p, ground.spawns[side]) for p in spots) < 14


def test_whoever_goes_left_starts_on_the_left(ground):
    goal = {0: (900, 600), 1: (512, 600), 2: (100, 600)}
    tracks = Tracks([event('plant', 30_000, 0, goal)], ground, SIDES)
    begin = tracks.at(0)
    assert begin[2].at[0] < begin[1].at[0] < begin[0].at[0]


def test_a_spawn_with_little_room_still_holds_five():
    art = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
    art.paste((118, 118, 118, 255), (480, 480, 560, 560))
    art.paste((118, 118, 118, 255), (510, 100, 530, 480))
    small = Ground(MapArt(art, Rooms().map_art('').transform, {'attack': [0, 0]}))
    spots = small.starts('attack')
    assert len(spots) == 5 and len(set(spots)) == 5
    assert all((int(x // CELL), int(y // CELL)) in small.walk for x, y in spots)


def test_a_spawn_label_off_the_map_is_corrected():
    """Summit's attackers used to start outside the walls."""
    art = Rooms().map_art('')
    off = art._replace(spawns={'attack': [9_000, 9_000], 'defense': [-2700, 0]})
    assert Ground(off, 'Summit').spawns['attack'] != Ground(off).spawns['attack']
    # And a label that is only a little off still starts people on the floor.
    away = Ground(off)
    assert all((int(x // CELL), int(y // CELL)) in away.walk for x, y in away.starts('attack'))


def test_without_sides_people_wait_where_they_are_first_seen(ground):
    spots = {0: (200, 600), 5: (800, 600)}
    tracks = Tracks([event('kill', 20_000, 0, spots, 5)], ground)
    assert tracks.start == 0
    assert all(math.dist(tracks.at(4_000)[i].at, spots[i]) < 1 for i in spots)


# --- between two recorded moments --------------------------------------------

def two(ground, a, b, ms, first='plant', then='kill', sides=None):
    """One player at ``a``, and ``ms`` later at ``b``."""
    far = (40, 40)
    return Tracks([event(first, 1_000, 0, {0: a}),
                   event(then, 1_000 + ms, 0, {0: b, 9: far}, 9 if then == 'kill' else None)],
                  ground, sides)


@pytest.mark.parametrize('ms,fastest', [(20_000, 5.5), (9_000, 5.5), (5_000, 10), (3_000, 14)])
def test_a_faster_move_is_better_than_a_jump(ground, ms, fastest):
    """More than 8 m a second used to be a jump, although dashes and boosts exist."""
    a, b = (200, 600), (800, 600)               # 37 m, round the pillar in the middle
    tracks = two(ground, a, b, ms)
    assert max(paces(tracks, 0, 1_000, 1_000 + ms)) < fastest
    assert all(tracks.at(t)[0].shown == 1 for t in range(1_000, 1_000 + ms, 20))


def test_what_nobody_can_walk_is_one_short_blink_right_before_it(ground):
    a, b, ms = (100, 100), (900, 900), 1_500    # 70 m in a second and a half
    tracks = two(ground, a, b, ms)
    spots = {t: tracks.at(t)[0] for t in range(1_000, 1_000 + ms + 1, 10)}
    assert all(min(math.dist(s.at, a), math.dist(s.at, b)) < 1 for s in spots.values())
    gone = [t for t, s in spots.items() if s.shown < 1]
    assert min(s.shown for s in spots.values()) < .1 and gone[-1] - gone[0] <= 300
    assert spots[1_000].shown == spots[1_000 + ms].shown == 1
    # The video runs at normal speed by then, so the blink can be followed.
    assert gone[0] > 1_000 + ms - 700


@pytest.fixture
def teleporter(monkeypatch):
    """The rooms, with a way from one corner to the other and a line drawn for it."""
    art = Rooms().map_art('')
    ImageDraw.Draw(art.image).rectangle((440, 480, 583, 559), fill=(20, 170, 140, 255))
    monkeypatch.setitem(replay_ground.TELEPORTERS, 'rooms',
                        ((tuple(world((60, 100))), tuple(world((960, 900)))),))
    return Ground(art, 'Rooms')


def test_teleporters_are_used_and_the_line_between_them_is_no_floor(teleporter):
    """On Bind people used to walk inside the line drawn for a teleporter."""
    ground = teleporter
    assert (512 // CELL, 520 // CELL) not in ground.walk
    tracks = two(ground, (100, 100), (900, 900), 4_000)
    spots = [tracks.at(t)[0] for t in range(1_000, 5_001, 20)]
    leaps = [(a, b) for a, b in zip(spots, spots[1:]) if metres(a.at, b.at) > 1]
    assert len(leaps) == 1 and leaps[0][0].shown < .2
    assert metres(leaps[0][0].at, (60, 100)) < 1 and metres(leaps[0][1].at, (960, 900)) < 1


@pytest.mark.parametrize('ms', [1, 60, 150, 200, 300, 400])
def test_a_teleporter_can_be_taken_in_no_time(teleporter, ms):
    """Two things recorded right before and after it used to cost the whole video."""
    a, b = (80, 100), (944, 900)
    tracks = two(teleporter, a, b, ms)
    leg = tracks._legs[max(leg for leg in tracks._legs if leg[0] == 0)]
    assert leg.second and 1_000 < leg.cut < 1_000 + ms
    assert metres(tracks.at(1_000)[0].at, a) < .1 and metres(tracks.at(1_000 + ms)[0].at, b) < .1
    assert all(0 <= tracks.at(1_000 + ms * k / 20)[0].shown <= 1 for k in range(21))


@pytest.mark.parametrize('kind,since', [('plant', 13_000), ('defuse', 17_000)])
def test_nobody_plants_or_defuses_on_the_run(ground, kind, since):
    """Both used to happen in the very instant somebody came running in."""
    a, b = (300, 600), (860, 600)               # 35 m
    first = event('plant' if kind == 'defuse' else 'kill', 1_000, 0, {0: a, 9: (40, 40)}, 9)
    tracks = Tracks([first, event(kind, since, 0, {0: b})], ground)
    assert math.dist(tracks.at(since - STILL_MS[kind] + 10)[0].at, b) < 1
    assert metres(tracks.at(4_000)[0].at, b) > 10


def test_people_wait_out_of_sight_of_the_enemy_they_are_about_to_meet(ground):
    """Two enemies used to stand and look at each other until the shot fell."""
    spots = {0: (512, 440), 5: (512, 200)}
    tracks = Tracks([event('kill', 60_000, 0, spots, 5)], ground, ['attack', *SIDES[1:]])
    for t in range(20_000, 55_000, 500):
        a, b = (tracks.at(t)[i].at for i in (0, 5))
        assert not ground.clear(a, b) or metres(a, b) > 20


@pytest.mark.parametrize('foe', [(350, 520), (674, 520)])
def test_nobody_runs_right_past_an_enemy_if_there_is_another_way(ground, foe):
    """That would have been a fight, and all of those are recorded."""
    a, b = (512, 420), (512, 620)               # either side of the pillar in the middle
    events = [event('plant', 1_000, 0, {0: a, 5: foe}),
              event('kill', 21_000, 0, {0: b, 5: foe, 6: (60, 60)}, 6)]
    tracks = Tracks(events, ground, SIDES)
    assert min(metres(tracks.at(t)[0].at, foe) for t in range(1_000, 21_000, 100)) > 10


def test_teammates_who_wait_for_the_same_spot_stand_apart(ground):
    spots = {0: (512, 440), 1: (512, 440), 2: (512, 440), 5: (512, 200)}
    tracks = Tracks([event('kill', 60_000, 0, spots, 5)], ground, SIDES)
    waiting = [tracks.at(40_000)[i].at for i in (0, 1, 2)]
    assert min(metres(a, b) for a in waiting for b in waiting if a is not b) > 1.5


# --- what is recorded --------------------------------------------------------

def test_an_arena_is_on_no_map(ground):
    """Iso takes people 500 m away, and they used to fly off the picture."""
    away = [OFF_MAP + 20_000, 0]
    first = event('plant', 10_000, 0, {0: (300, 600), 5: (700, 600)})
    duel = event('kill', 14_000, 0, {0: (300, 600), 5: (700, 600)}, 5)
    duel['at'], duel['p'] = away, [[0, *away, None]]
    after = event('kill', 20_000, 0, {0: (340, 600), 6: (700, 100)}, 6)
    tracks = Tracks([first, duel, after], ground, SIDES)
    for t in range(0, 20_001, 100):
        assert all(0 <= v <= 1024 for spot in tracks.at(t).values() for v in spot.at)
    assert tracks.deaths[0][2] == pytest.approx((700, 600), abs=1)      # where last seen
    assert 5 not in tracks.at(14_100)
    # Never seen on the map before: they fall at their spawn.
    alone = Tracks([duel, after], ground, SIDES)
    assert metres(alone.deaths[0][2], ground.spawns['defense']) < 14


def test_people_face_where_they_go_and_never_lose_their_pointer(ground):
    """It used to vanish at every wait and snap round at every corner."""
    a, b = (200, 600), (800, 600)
    events = [event('plant', 1_000, 0, {0: a}), event('kill', 21_000, 0, {0: b, 9: (40, 40)}, 9)]
    events[0]['p'][0][3], events[1]['p'][0][3] = 1.0, -2.0
    tracks = Tracks(events, ground)
    angles = [tracks.at(t)[0].angle for t in range(1_000, 21_001, 40)]
    assert None not in angles
    turns = [abs((q - p + math.pi) % (2 * math.pi) - math.pi) for p, q in zip(angles, angles[1:])]
    assert max(turns) < math.radians(40)
    middle = tracks.at(1_000), tracks.at(21_000)
    assert [s[0].angle for s in middle] == pytest.approx(
        [math.atan2(-math.cos(f), math.sin(f)) for f in (1.0, -2.0)])


def test_a_ledge_nobody_can_walk_to_is_no_floor():
    art = Image.new('RGBA', (1024, 1024), (118, 118, 118, 255))
    art.paste((0, 0, 0, 0), (700, 0, 760, 1024))
    ground = Ground(MapArt(art, Rooms().map_art('').transform, {}))
    assert max(x for x, _ in ground.walk) * CELL < 700
    assert ground.route((100, 100), (900, 900))                 # so there always is a way


# --- made-up rounds ------------------------------------------------------------

SMALL = METRE / 2                       # art pixels to a metre there


def story(*events):
    replay = build(raw_match(('red', *events)))
    return replay, 1, Cast(replay, {})


def made_up(seed):
    """A round of kills, a plant and a defuse at random times and places. Most of
    it can be walked in time and some of it can't."""
    dice, ground = random.Random(seed), Ground(SmallRooms().map_art('Rooms'))
    floor = sorted(c for c in ground.walk if all(
        (c[0] + i, c[1] + j) in ground.walk for i, j in replay_ground._NEIGHBOURS))
    alive, t, events = set(range(10)), dice.choice((1_500, 6_000, 14_000, 45_000)), []
    where = {i: dice.choice(floor) for i in alive}
    for n in range(dice.randint(3, 8)):
        teams = [[i for i in sorted(alive) if (i < 5) == red] for red in (True, False)]
        if not all(teams):
            break
        dice.shuffle(teams)
        kind = 'plant' if n == 2 else 'defuse' if n == 5 else 'kill'
        who = dice.choice(teams[0])
        victim = dice.choice(teams[1]) if kind == 'kill' else None
        spots = {i: ((where[i][0] + .5) * CELL, (where[i][1] + .5) * CELL) for i in alive}
        events.append(event(kind, t, who, spots, victim, SMALL))
        alive -= {victim}
        gap = dice.choice((0, 400, 2_000, 7_000, 25_000))
        t += gap
        for i in alive:
            if gap and dice.random() < .8:
                near = [c for c in dice.sample(floor, 60) if math.dist(c, where[i]) * CELL / SMALL
                        < (6 * gap / 1000 if dice.random() < .8 else 99)]
                where[i] = near[0] if near else where[i]
    return events


@lru_cache(maxsize=None)
def painted(seed):
    events = made_up(seed)
    replay = build(raw_match(('red', *(
        (e['t'] / 1000, PLAYERS[e['a']], PLAYERS[e['v']]) if e['k'] == 'kill' else
        (e['t'] / 1000, e['k'], PLAYERS[e['a']]) for e in events))),
        lambda rounds, roster, mode: ['red'])
    replay['rounds'][0]['e'] = events
    cast = Cast(replay, {})
    painter = painter_for(replay, tell(replay, 1, cast), cast, SmallRooms())
    seen = []
    for k in range(int(painter.pace.length * FPS / 1000) + 1):
        t, _ = painter.pace.at(k * 1000 / FPS)
        seen.append((t, painter.tracks.at(t)))
    return painter, events, seen


@pytest.fixture(params=range(12))
def played(request):
    """A made-up round as it is painted: the painter, every recorded event, and
    everyone on every frame of the video."""
    return painted(request.param)


def test_everyone_is_exactly_where_recorded_when_it_is_recorded(played):
    painter, events, _ = played
    for e, video in zip(events, painter.pace.beats):
        assert painter.pace.at(video)[0] == e['t']
        spots = painter.tracks.at(e['t'])
        for i, *at, _ in e['p'] + ([[e['v'], *e['at'], None]] if e['k'] == 'kill' else []):
            assert math.dist(spots[i].at, painter.ground.place(*at)) < .01, (i, e)


def test_everyone_starts_at_their_own_spawn(played):
    painter, _, frames = played
    begin = frames[0][1]
    assert len(begin) == 10
    for i, spot in begin.items():
        assert metres(spot.at, painter.ground.spawns[SIDES[i]], SMALL) < 14
    assert len({spot.at for spot in begin.values()}) == 10


def test_nobody_jumps_unless_it_could_not_be_walked(played):
    painter, _, frames = played
    before, was = {}, None
    for t, spots in frames:
        for i in spots.keys() & before.keys():
            far = metres(spots[i].at, before[i].at, SMALL)
            if min(spots[i].shown, before[i].shown) < 1 or far < .5:
                continue
            assert far <= DASH_SPEED * (t - was) / 1000 + .5
        before, was = spots, t
    # A blink only where even the best way is too long.
    tracks = painter.tracks
    for (i, n), leg in tracks._legs.items():
        if leg.second:
            a, b = tracks.points[i][n:n + 2]
            way = replay_ground.Walk(painter.ground.route(a.at, b.at)).length
            assert n > 0 and not tracks._can(way, b.t - a.t)


def test_everyone_stays_on_the_floor(played):
    """Give or take a grazed corner, and except for a step over something between
    two recorded spots close by."""
    painter, _, frames = played
    floor, tracks = painter.ground.walk, painter.tracks
    for t, spots in frames:
        for i, spot in spots.items():
            if not any((int((spot.at[0] + dx) // CELL), int((spot.at[1] + dy) // CELL)) in floor
                       for dx, dy in ((0, 0), (3, 3), (3, -3), (-3, 3), (-3, -3))):
                ends = [p.at for p in tracks.points[i]]
                assert any(metres(a, b, SMALL) <= DROP and metres(a, spot.at, SMALL) <= DROP
                           for a, b in zip(ends, ends[1:])), (i, t)


def test_nobody_creeps(played):
    """Whoever moves for a second or more does so at a pace the game knows."""
    painter, _, _ = played
    for i, points in painter.tracks.points.items():
        end = points[-1].t if points[-1].died else int(painter.story.end)
        steps = paces(painter.tracks, i, int(painter.tracks.start) + 1, end - 1, 250)
        slow = [0 < a < 1.5 and 0 < b < 1.5 and 0 < c < 1.5 and 0 < d < 1.5
                for a, b, c, d in zip(steps, steps[1:], steps[2:], steps[3:])]
        assert not any(slow)


def test_people_move_early_only_when_somebody_has_to(played):
    painter, events, _ = played
    start = painter.tracks.start
    assert -replay_ground.BUY_MS <= start <= 0
    assert start < 0 or events[0]['t'] > 5_000
