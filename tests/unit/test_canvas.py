"""The canvas that draws a card with more pixels than it is laid out in."""

import pytest
from PIL import Image, ImageChops

from canvas import SCALE, Canvas, Look, real, small
from palette import GROUND
from replay_chart import _font

RED, BLUE = (200, 30, 30), (30, 30, 200)


def box_of(image, colour):
    """Where something in a colour is, as (left, top, right, bottom)."""
    seen = Image.new("L", image.size)
    seen.putdata([255 * (pixel == colour) for pixel in image.getdata()])
    return seen.getbbox()


def test_places_and_sizes_are_scaled_however_they_are_nested():
    assert real(10) == 10 * SCALE and real(7.4) == round(7.4 * SCALE)
    assert real([(0, 2), (4, 6, 8)]) == ((0, 3), (6, 9, 12))


def test_a_canvas_has_more_pixels_than_its_layout():
    canvas = Canvas(100, 40)
    assert canvas.image.size == (150, 60) and canvas.image.getpixel((0, 0)) == GROUND
    canvas.d.cut_rectangle((10, 10, 30, 20), 0, RED)
    assert box_of(canvas.image, RED) == (15, 15, 45, 30)
    part = canvas.crop((10, 10, 30, 20))
    assert part.size == (30, 15) and part.getpixel((0, 0)) == RED


@pytest.mark.parametrize("bold", [True, False])
def test_words_are_measured_as_they_come_out(bold):
    canvas, font = Canvas(400, 60), _font(26, bold)
    wide = canvas.d.textlength("Openings", font=font)
    assert wide == _font(39, bold).getlength("Openings") / SCALE
    canvas.d.text((10, 30), "Openings", font=font, fill=(255, 255, 255), anchor="lm")
    lit = canvas.image.convert("L").point(lambda level: 255 * (level > 60)).getbbox()
    assert lit[0] >= real(10) and real(10 + wide) - 6 <= lit[2] <= real(10 + wide) + 1


def test_a_small_picture_keeps_the_pixels_of_the_large_one():
    """One that was enlarged again would be blurred between its stripes."""
    large = Image.new("RGBA", (30, 30), (*BLUE, 255))
    for x in range(0, 30, 2):
        large.paste((*RED, 255), (x, 0, x + 1, 30))
    picture = small(large, 20)
    assert picture.size == (20, 20)
    canvas = Canvas(40, 40)
    canvas.paste(picture, (4, 4), picture)
    got = canvas.image.crop((6, 6, 36, 36))
    assert [got.getpixel((x, 9)) for x in range(4)] == [RED, BLUE, RED, BLUE]
    assert canvas.image.getpixel((5, 5)) == GROUND


def test_a_picture_without_a_larger_one_and_with_a_mask_can_be_pasted_too():
    canvas = Canvas(40, 40)
    canvas.paste(Image.new("RGB", (20, 20), RED), (0, 0))
    canvas.paste(Image.new("RGB", (20, 20), BLUE), (20, 0), Image.new("L", (20, 20), 0))
    assert box_of(canvas.image, RED) == (0, 0, 30, 30) and box_of(canvas.image, BLUE) is None


def test_a_heading_shrinks_until_it_fits():
    d = Canvas(1000, 100).d
    whole = d.look.heading(d, (0, 50), "Winning night", 84)
    assert whole == d.look.wide(d, "Winning night", 84)
    assert d.look.heading(d, (0, 50), "Winning night", 84, width=whole - 100) <= whole - 100


def test_a_look_is_that_of_its_canvas_alone():
    class Other(Look):
        ground = BLUE
    canvas = Canvas(10, 10, Other())
    assert canvas.image.getpixel((0, 0)) == BLUE and canvas.d.look is canvas.look
    assert Canvas(10, 10).image.getpixel((0, 0)) == GROUND


@pytest.mark.parametrize("upper", [False, True])
def test_a_corner_can_be_cut_off_a_box(upper):
    canvas = Canvas(100, 60)
    canvas.look.box(canvas.d, (10, 10, 50, 40), RED, "round", upper=upper)
    assert box_of(canvas.image, RED) == (15, 15, 75, 60)
    corners = [canvas.image.getpixel(at) == RED for at in ((15, 15), (74, 15), (15, 59), (74, 59))]
    assert corners == [True, not upper, True, upper]
    # The cut is a smooth line rather than stairs.
    assert {pixel for _, pixel in canvas.image.getcolors()} - {RED, GROUND}


def test_a_picture_loses_the_corner_a_box_does():
    canvas, picture = Canvas(100, 60), Canvas(100, 60)
    canvas.look.box(canvas.d, (10, 10, 70, 50), RED, "tile")
    picture.cut_out(Image.new("RGB", (60, 40), RED), (10, 10), "tile")
    assert ImageChops.difference(canvas.image, picture.image).getbbox() is None


def test_a_shape_has_smooth_edges_and_stays_between_its_corners():
    canvas = Canvas(100, 60)
    canvas.d.polygon([(10, 10), (50, 10), (10, 50)], fill=RED)
    changed = ImageChops.difference(canvas.image, Image.new("RGB", canvas.image.size, GROUND)).getbbox()
    assert changed == (15, 15, 75, 75)
    assert len(canvas.image.getcolors()) > 2


def test_a_picture_and_a_box_of_its_size_take_the_same_pixels():
    for at in (10, 11, 12.5):
        canvas, picture = Canvas(100, 60), Image.new("RGBA", (15, 15), (*BLUE, 255))
        canvas.d.cut_rectangle((at, 10, at + 15, 25), 0, RED)
        canvas.paste(picture, (at, 10), picture)
        left, top, right, bottom = box_of(canvas.image, BLUE)
        assert (left, right) == (real(at), real(at + 15)) and (top, bottom) == (real(10), real(25))
