"""The rounds of a match on a card: their marks, and where each one goes."""

import pytest
from PIL import Image, ImageChops

import round_strip
from canvas import Canvas, Look, real
from match_card import EDGE, HEAD, NARROW, PAD, TALLEST, WIDTH
from match_facts import flow
from replay_chart import THEM, US
from round_replay import build
from round_strip import ENDINGS, ROW, Columns, halves, mark, two_rows
from tests.drawings import check_words, written
from tests.matches import game


def played(results, half=12, endings=()):
    """A match by who won each round, "r" for us, "b" for them and "-" for nobody."""
    replay = build(game(results.replace("-", "r")))
    replay["half"] = half
    for rnd, won in zip(replay["rounds"], results):
        rnd["win"] = None if won == "-" else rnd["win"]
    for rnd, ending in zip(replay["rounds"], endings):
        rnd["end"] = ending
    return replay, flow(replay, "red")


def rows(*match, look=Look()):
    canvas = Canvas(NARROW, TALLEST, look)
    return halves(canvas, canvas.d, *played(*match), HEAD + 8, NARROW - look.margin)


def tiles(monkeypatch, *match):
    """Every tile as (place, colour, whether it's the upper corner that is off), and all marks."""
    seen, marks = [], []

    class Noting(Look):
        def box(self, d, place, colour, kind="row", more=0, upper=False):
            seen.append((place, colour, upper))
    monkeypatch.setattr(round_strip, "mark", lambda *how: marks.append(how[0]) or mark(*how))
    rows(*match, look=Noting())
    return seen, marks


def test_every_mark_is_another_shape_even_when_it_is_small():
    """Seen the way a phone shows them, about a third as large."""
    shapes = [mark(ending, 36).getchannel("A").resize((13, 13), Image.LANCZOS) for ending in ENDINGS]
    for k, one in enumerate(shapes):
        assert max(one.tobytes()) > 200
        for other in shapes[:k]:
            apart = ImageChops.difference(one, other).tobytes()
            assert sum(apart) / len(apart) > 30


def test_a_mark_has_all_of_its_pixels_on_a_canvas():
    assert mark("eliminated", 36).size == (36, 36) and mark("eliminated", 36).large.width >= real(36)
    pliers = mark("bomb defused", 30, (9, 8, 7))
    solid = [pixel[:3] for _, pixel in pliers.getcolors(9999) if pixel[3] == 255]
    assert solid and all(abs(a - b) <= 1 for pixel in solid for a, b in zip(pixel, (9, 8, 7)))


def test_a_round_says_who_won_by_more_than_its_colour(monkeypatch):
    seen, marks = tiles(monkeypatch, "rrbrb" * 3)
    assert [(colour, upper) for _, colour, upper in seen] == [
        (US, True) if won == "r" else (THEM, False) for won in "rrbrb" * 3]
    assert marks == ["eliminated"] * 15


def test_an_ending_nobody_knows_leaves_a_plain_tile(monkeypatch):
    seen, marks = tiles(monkeypatch, "rrbr-r", 12, (
        "eliminated", "Something new", None, "bomb detonated", "eliminated", "round timer expired"))
    assert [colour for _, colour, _ in seen] == [US, US, THEM, US, Look.empty, US]
    assert marks == ["eliminated", "bomb detonated", "round timer expired"]


@pytest.mark.parametrize("results, half, count", [
    ("r" * 13, 12, 2), ("rb" * 11, 12, 2), ("rb" * 15, 12, 3), ("rb" * 30, 12, 3), ("rrbbrrbb", 4, 1), ("rrbbrrbbr", 4, 3),
    ("r" * 5, 4, 1), ("r", 12, 1), ("rrrrr", 12, 1), ("rb" * 12, 12, 2)])
def test_every_half_has_a_row_unless_all_fit_in_one(monkeypatch, results, half, count):
    seen, _ = tiles(monkeypatch, results, half)
    assert len(seen) == len(results)
    assert len({place[1] for place, *_ in seen}) == count
    for (left, top, right, bottom), *_ in seen:
        assert Look.margin < left < right <= NARROW - Look.margin + .01 and bottom - top == ROW
    # Even gaps within a row, and the same width everywhere.
    assert max(p[2] - p[0] for p, *_ in seen) - min(p[2] - p[0] for p, *_ in seen) < .01
    for (a, *_), (b, *_) in zip(seen, seen[1:]):
        assert a[1] != b[1] or b[0] - a[2] > round_strip.APART - .01
    assert rows(results, half) + EDGE <= TALLEST
    check_words(monkeypatch, lambda: rows(results, half))


def test_each_part_has_its_score(monkeypatch):
    """Which side a team was on isn't known when nothing says who attacked."""
    texts = written(monkeypatch, lambda: rows("rrrrrrbbbbbb" + "brrrrbrbbrrb" + "rr"))
    assert " ".join(text.words for text in texts) == "Rounds 6 - 6 Rounds 7 - 5 Overtime 2 - 0"


def test_a_match_without_rounds_has_no_rows():
    replay, _ = played("r")
    canvas = Canvas(WIDTH, 400)
    nothing = {**replay, "rounds": []}
    assert halves(canvas, canvas.d, nothing, flow(nothing, "red"), 300, WIDTH) == 300


def test_columns_keep_inside_the_picture_whatever_their_number(monkeypatch):
    for n in (1, 7, 13, 24, 30, 42):
        replay, told = played(("rb" * 21)[:n])
        columns = Columns(told, PAD, WIDTH - PAD)
        assert len(columns.starts) == n
        assert columns.starts[0] == PAD
        assert columns.starts[-1] + columns.tile <= WIDTH - PAD
        assert columns.starts == sorted(columns.starts) and columns.tile > 8

        def draw():
            canvas = Canvas(WIDTH, 400)
            two_rows(canvas, canvas.d, replay, told, 20, columns, range(1, n + 1))
        check_words(monkeypatch, draw)
