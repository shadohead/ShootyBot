"""The part of a map that matters, and the marks on it."""

import pytest

from canvas import Look
from map_scene import FINER, OWN, Scene, cross, sight
from replay_ground import CELL, Ground
from tests import deaths

GROUND = Ground(deaths.Assets().map_art(deaths.MAP))
LOOK = Look()
CORNER, PORCH = (GROUND.place(*at) for at in (deaths.CORNER, deaths.PORCH))
RED = (230, 103, 103)


def scene(*around):
    return Scene(GROUND, LOOK, 300, around)


def colour(shown, art):
    return shown.image.getpixel(tuple(round(v * FINER) for v in shown.at(art)))


def colours(shown):
    return {c for _, c in shown.image.getcolors(1 << 24)}


def close(a, b, by=40):
    return max(abs(x - y) for x, y in zip(a, b)) <= by


def test_what_matters_is_in_view_and_as_large_as_it_can_be():
    near, whole = scene(CORNER), scene(CORNER, PORCH)
    assert near.image.size == whole.image.size == (300 * FINER,) * 2
    assert near.shown < whole.shown
    for shown, places in ((near, [CORNER]), (whole, [CORNER, PORCH])):
        assert all(0 < v < 300 for art in places for v in shown.at(art))
    # It never shows what is beyond the map, however far away something was.
    far = scene((-5_000, -5_000), (5_000, 5_000))
    assert far.corner == (0, 0) and far.at(GROUND.place(3100, 3100)) == pytest.approx((150, 150), abs=5)


def test_a_place_is_its_floor():
    shown = scene(CORNER, PORCH)
    before = colour(shown, PORCH)
    x, y = (int(v // CELL) for v in CORNER)
    shown.place({(x + i, y + j) for i in range(-4, 5) for j in range(-4, 5)}, OWN)
    assert colour(shown, PORCH) == before
    inside = colour(shown, CORNER)
    assert inside[1] > inside[0] + 15                       # teal, with the map still behind it


@pytest.mark.parametrize('mark', [cross, sight])
def test_marks_have_an_edge_and_each_its_shape(mark):
    shown = scene(CORNER)
    shown.marks([CORNER], RED, mark, 20)
    assert {RED, LOOK.ground} <= colours(shown)
    # A cross is solid in the middle, a sight is open.
    assert (colour(shown, CORNER) == RED) == (mark is cross)


def test_a_line_is_strongest_where_it_hits():
    shown = scene(CORNER, GROUND.place(2900, 900))
    start, hit = GROUND.place(2900, 900), CORNER
    shown.lines([(start, hit)], RED)
    by_start, by_hit = (colour(shown, [a + (b - a) * part for a, b in zip(start, hit)])
                        for part in (.1, .9))
    assert by_hit[0] > by_start[0] + 20 and close(by_hit, RED, 90)


def test_a_letter_can_be_drawn_over():
    shown = scene(CORNER)
    blank = shown.image.copy()
    shown.letter(CORNER, 'A')
    assert shown.image.tobytes() != blank.tobytes() and LOOK.ink not in colours(shown)
