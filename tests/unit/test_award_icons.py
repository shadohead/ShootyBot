"""Tests for the icons of the accolades."""

import inspect
import re
from itertools import combinations

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

import award_icons
import match_awards
from award_icons import KEYS, award_icon

SHOWN = 29                      # pixels an icon takes up on a screen, or a little less
APART = .16                     # a copy that is only a little smaller is under .15


def keys_given_out():
    """Every key an accolade can have: from the tables of rules, and those
    written out where an award is made."""
    source = inspect.getsource(match_awards)
    return ({rule.key for rule in match_awards.RULES} | {row[0] for row in match_awards.PERSONAL}
            | set(re.findall(r'\bAward\(\s*"([^"]+)"', source)) | set(re.findall(r'"(team:\w+)"', source)))


def shape(key, size=SHOWN):
    """The glyph in greys without its ground, as seen at a glance: in the
    middle and a little blurred, so that moving it doesn't make another one."""
    glyph = award_icons._glyph(key, size)
    glyph = glyph.crop(glyph.getbbox())
    image = Image.new("RGBA", (SHOWN, SHOWN), (0, 0, 0, 255))
    image.alpha_composite(glyph, tuple((SHOWN - side) // 2 for side in glyph.size))
    return image.convert("L").filter(ImageFilter.GaussianBlur(1))


def total(image):
    return ImageStat.Stat(image).sum[0]


def difference(a, b):
    """0 for the same picture, 1 for two that have nothing in common."""
    return total(ImageChops.difference(a, b)) / (total(a) + total(b))


def test_every_accolade_has_a_drawing():
    given = keys_given_out()
    assert {"ace", "gun:Op diff", "helper", "support", "team:heist", "team:effort"} <= given
    assert not given - KEYS


@pytest.mark.parametrize("size", [96, 52, 19, 1])
def test_icons_have_the_asked_size_and_clear_corners(size):
    for key in KEYS:
        icon = award_icon(key, size)
        assert (icon.mode, icon.size) == ("RGBA", (size, size))
        if size > 1:
            end = size - 1
            assert max(icon.getpixel(at)[3] for at in ((0, 0), (end, 0), (0, end), (end, end))) < 9, key
            assert icon.getpixel((size // 2, 1))[3] == 255, key


def test_nothing_is_drawn_over_the_rim():
    for key in KEYS:
        family = award_icons._DRAWN[key][0]
        edge = Image.new("L", (100, 100), 255)
        corner = 50 if family.round else 26
        ImageDraw.Draw(edge).rounded_rectangle((4, 4, 95, 95), corner - 4, fill=0)
        over = ImageChops.multiply(award_icons._glyph(key, 100).getchannel("A"), edge)
        assert over.getextrema()[1] < 40, key


def test_no_two_icons_look_the_same():
    shapes = {key: shape(key) for key in sorted(KEYS)}
    alike = [(a, b) for a, b in combinations(shapes, 2) if difference(shapes[a], shapes[b]) < APART]
    assert not alike


def test_a_slightly_smaller_copy_would_be_noticed():
    for key in KEYS:
        assert difference(shape(key), shape(key, SHOWN - 1)) < APART, key


def test_an_unknown_accolade_gets_a_rosette():
    icon = award_icon("nobody drew this", 52)
    assert icon.size == (52, 52) and icon.getbbox()
    assert all(icon.tobytes() != award_icon(key, 52).tobytes() for key in KEYS)
