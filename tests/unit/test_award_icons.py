"""Tests for the icons of the accolades."""

from itertools import combinations

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

import award_icons
from award_icons import BONE, FINER, KEYS, award_icon
from award_rules import ALL_AWARD_KEYS

SHOWN = 29                      # pixels an icon takes up on a screen: 37 on a computer, 22 on a phone
APART = .18                     # a copy that is only a little smaller is under .17


class Guns:
    """Pictures of guns without the network: the same one for each, or none."""

    def __init__(self, picture=None):
        self.picture = picture

    def weapon_icon(self, name):
        return self.picture


@pytest.fixture(autouse=True)
def guns(monkeypatch):
    guns = Guns()
    monkeypatch.setattr(award_icons, "assets", guns)
    monkeypatch.setattr(award_icons, "_ready", {})
    return guns


def shape(key, monkeypatch, size=SHOWN):
    """A drawing in greys, as seen at a glance: without its plate or its colours, in
    the middle and a little blurred, so that moving it doesn't make another one."""
    family, draw = award_icons._DRAWN[key]
    with monkeypatch.context() as patch:
        patch.setitem(award_icons._DRAWN, key, (family._replace(ink=BONE, accent=(125, 125, 125)), draw))
        glyph = award_icons._glyph(key, size).image.resize((size, size), Image.LANCZOS)
    glyph = glyph.crop(glyph.getbbox())
    image = Image.new("RGBA", (SHOWN, SHOWN), (0, 0, 0, 255))
    image.alpha_composite(glyph, tuple((SHOWN - side) // 2 for side in glyph.size))
    return image.convert("L").filter(ImageFilter.GaussianBlur(1))


def total(image):
    return ImageStat.Stat(image).sum[0]


def difference(a, b):
    """0 for the same picture, 1 for two that have nothing in common."""
    return total(ImageChops.difference(a, b)) / (total(a) + total(b))


def test_every_accolade_has_a_drawing_and_nothing_else_has():
    assert KEYS == ALL_AWARD_KEYS


@pytest.mark.parametrize("size", [110, 99, 22, 1])
def test_icons_have_the_asked_size_and_two_cut_corners(size):
    for key in KEYS:
        icon = award_icon(key, size)
        assert (icon.mode, icon.size) == ("RGBA", (size, size))
        if size > 1:
            end, inside = size - 1, round(.08 * size)
            clear = icon.getpixel((0, 0)), icon.getpixel((0, end)), icon.getpixel((inside, end - inside))
            assert max(colour[3] for colour in clear) < 40, key
            assert min(icon.getpixel((at, at))[3] for at in (inside, end - inside)) > 240, key


def test_nothing_is_drawn_over_the_line_or_a_filled_corner():
    room = 100 * FINER
    for key, (family, _) in award_icons._DRAWN.items():
        around = Image.new("L", (room, room), 255)
        draw = ImageDraw.Draw(around)
        draw.polygon([(FINER * x, FINER * y) for x, y in award_icons._INSIDE], fill=0)
        if family.corner:
            draw.polygon([(FINER * x, FINER * y) for x, y in award_icons._CORNER], fill=255)
        over = ImageChops.multiply(award_icons._glyph(key, 100).image.getchannel("A"), around)
        assert not over.getbbox(), key


def test_no_two_icons_look_the_same(monkeypatch):
    shapes = {key: shape(key, monkeypatch) for key in sorted(KEYS)}
    alike = [(a, b) for a, b in combinations(shapes, 2) if difference(shapes[a], shapes[b]) < APART]
    assert not alike


def test_a_slightly_smaller_copy_would_be_noticed(monkeypatch):
    for key in KEYS:
        assert difference(shape(key, monkeypatch), shape(key, monkeypatch, SHOWN - 1)) < APART, key


def test_a_gun_that_could_not_be_had_is_asked_for_again(guns):
    key = "gun:Op diff"
    without = award_icon(key, 99)
    assert without.getbbox()
    guns.picture = Image.new("RGBA", (476, 95), (255, 255, 255, 255))
    real = award_icon(key, 99)
    assert real.tobytes() != without.tobytes()
    guns.picture = None
    assert award_icon(key, 99) is real


def test_an_icon_is_drawn_once():
    assert award_icon("ace", 99) is award_icon("ace", 99)
    assert award_icon("ace", 99) is not award_icon("ace", 72)


def test_an_unknown_accolade_gets_a_rosette():
    icon = award_icon("nobody drew this", 52)
    assert icon.size == (52, 52) and icon.getbbox()
    assert all(icon.tobytes() != award_icon(key, 52).tobytes() for key in KEYS)
