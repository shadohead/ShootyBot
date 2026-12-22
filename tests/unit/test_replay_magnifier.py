"""A fight that is too tight to read on the map gets a magnifier beside it."""

import pytest

from replay_ground import SIZE, Spot
from replay_magnifier import (CLOSE, CROWDED, FADE_MS, GLASS, LEAD_MS, LINGER_MS, MAX_ZOOM,
                              MIN_ZOOM, WIDE, Magnifiers, crowd)
from replay_pace import Pace
from round_replay import Beat, Story


class Ground:
    walk = {(x, y) for x in range(10, 60) for y in range(10, 60)}

    @staticmethod
    def pixel(at):
        return at


class Tracks:
    ground = Ground

    def __init__(self, where, others):
        self.where, self.others = where, others     # time -> player -> spot, and who else is up

    def at(self, t):
        spots = {**self.others, **self.where[max((k for k in self.where if k <= t), default=min(self.where))]}
        return {i: Spot(at, None, 0) for i, at in spots.items()}


def magnifiers(*kills, others=()):
    """A round of (ms, killer's spot, victim's spot) kills, a new pair each time."""
    beats, where = [], {}
    for n, (t, killer, victim) in enumerate(kills):
        beats.append(Beat(t, 'kill', 2 * n, 2 * n + 1, '', None, 5, 5, (), None, None, frozenset()))
        where[t] = {2 * n: killer, 2 * n + 1: victim}
    story = Story(1, True, None, tuple(beats), (), 0, 0, kills[-1][0], '', (0, 0), None, None, False)
    pace = Pace(story)
    return Magnifiers(story, pace, Tracks(where, {20 + i: at for i, at in enumerate(others)})), pace


FAR, TIGHT = ((100, 100), (100, 300)), ((400, 400), (400, 420))


def test_a_kill_with_room_around_it_stays_on_the_map():
    shown, pace = magnifiers((5_000, *FAR))
    assert shown.all == [] and shown.of == [None] and shown.at(pace.beats[0]) == (None, 0)
    assert crowd(*FAR, [(300, 300)]) is None


def test_a_tight_kill_is_magnified_from_just_before_it_until_just_after():
    shown, pace = magnifiers((20_000, *TIGHT))
    start, end, (one,) = pace.beats[0], pace.ends[0], shown.all
    assert shown.of == [one] and one.view.zoom == pytest.approx(MAX_ZOOM) and one.view.holds(TIGHT)
    assert shown.at(start - LEAD_MS)[1] == 0 and shown.at(end + LINGER_MS)[1] == 0
    assert shown.at(start - LEAD_MS + FADE_MS / 2) == (one, .5)
    assert shown.at(start) == shown.at(end) == (one, 1)


def test_someone_on_top_of_either_player_is_reason_enough_and_is_included():
    killer, victim = (200, 200), (200, 200 + CLOSE + 1)
    beside = (200 + CROWDED - 4, 200)
    assert crowd(killer, victim, []) is None
    assert crowd(killer, victim, [beside, (500, 500)]) == [killer, victim, beside]
    # Too far apart to gain anything from it.
    assert crowd(killer, (200, 500), [beside]) is None


def test_a_fight_shares_one_magnifier_and_another_place_gets_its_own():
    trade, elsewhere = ((410, 420), (405, 398)), ((120, 120), (120, 140))
    shown, pace = magnifiers((9_000, *TIGHT), (9_400, *trade), (9_800, *elsewhere))
    first, second = shown.all
    assert shown.of == [first, first, second]
    assert first.view.holds(TIGHT + trade) and second.view.holds(elsewhere)
    assert first.end <= second.start                    # never two at once
    for beat, one in zip(pace.beats, shown.of):
        assert shown.at(beat + FADE_MS) == (one, 1)


def test_a_kill_already_in_view_is_marked_there_too():
    inside = ((380, 389), (420, 430))
    shown, _ = magnifiers((9_000, *TIGHT), (10_000, *inside))
    assert crowd(*inside, []) is None and shown.of == [shown.all[0]] * 2


@pytest.mark.parametrize('others', [[(50, 50)], [(50, 530)], [(530, 50), (50, 50)], [(300, 60)]])
def test_it_covers_neither_the_fight_nor_a_lurker(others):
    shown, _ = magnifiers((9_000, *TIGHT), others=others)
    left, top = shown.all[0].at
    assert left >= 0 and top >= 0 and max(left, top) + GLASS <= SIZE
    for x, y in others + list(TIGHT):
        assert not (left <= x <= left + GLASS and top <= y <= top + GLASS)


def test_the_whole_map_is_the_plain_view():
    assert WIDE.zoom == 1 and WIDE.size == SIZE and MIN_ZOOM > 1
