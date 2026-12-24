"""The pictures of a map, by what is on them."""

from io import BytesIO

import pytest
from PIL import Image

import map_card
from map_card import Heat, Mark, Match, Sheet, Site, render, render_heat, render_match
from map_facts import ATTACK, CAREFUL, DEFENSE, FIGHT, PLANT, Line
from map_scene import OWN
from match_card import GOLD
from replay_chart import THEM, US
from tests import maps
from tests.maps import SPOTS, place

SITES = tuple((name[0], place(*maps.PLACES[name])) for name in ('A Site', 'B Site'))
LINES = (Line(PLANT, ATTACK, 'Plant A here', ('80% won, rest of A 70%',), at=place(*SPOTS['A0'])),
         Line(CAREFUL, ATTACK, 'Careful in A Main', ('6 of 12 early deaths', '4 shot from A Site'), 'A Main',
              everybody=False),
         Line(FIGHT, DEFENSE, 'Hold Mid Top', ('Most fights there are won',), 'Mid Top',
              place(*maps.PLACES['Mid Top'])))
MARKS = (Mark(), Mark(frozenset({(48, 24), (49, 24), (50, 24)}), ((SITES[0][1], (400, 200)),)),
         Mark(frozenset({(62, 50), (63, 50)})))


def opened(data):
    return Image.open(BytesIO(data)).convert('RGB')


def has(picture, colour, box=None, least=30):
    """Whether there is some of a colour in a part of the layout."""
    if box:
        picture = picture.crop([round(v * 1.5) for v in box])
    near = sum(count for count, pixel in picture.getcolors(1 << 24)
               if max(abs(a - b) for a, b in zip(pixel, colour)) < 26)
    return near >= least


@pytest.fixture
def ground():
    return maps._ground(maps.NAME)


def test_each_thing_is_on_the_map_in_the_colour_of_its_line(ground):
    whole, texts = (0, 0, 630, 630), (640, 110, 1080, 630)
    for line, mark, colour in zip(LINES, MARKS, (GOLD, THEM, OWN)):
        picture = opened(render(Sheet('Testmap', '6 of 9 won', (line,), (mark,), SITES), ground))
        assert picture.size == (1620, 945)
        assert has(picture, colour, whole) and has(picture, colour, texts)
        others = {GOLD, THEM, OWN} - {colour}
        assert not any(has(picture, other, whole) for other in others)


def test_the_crosses_of_one_place_dont_cover_the_mark_of_another(ground):
    at = place(*maps.PLACES['Mid Top'])
    hold = Sheet('Testmap', '', LINES[2:], MARKS[2:], SITES)
    alone = opened(render(hold, ground))
    both = opened(render(hold._replace(lines=hold.lines + LINES[1:2],
                                       marks=hold.marks + (Mark(falls=((at, at),) * 3),)), ground))
    x, y = map_card.Scene(ground, map_card.RECAP, 630, map_card._whole(ground)).at(at)
    around = (x - 20, y - 20, x + 20, y + 20)
    assert has(alone, OWN, around, 900) and has(both, OWN, around, 900)


def test_the_source_stands_on_what_uses_its_numbers(ground):
    corner = (0, 580, 200, 630)
    for line, mark, credited in zip(LINES, MARKS, (True, False, True)):
        picture = opened(render(Sheet('Testmap', '', (line,), (mark,), SITES), ground))
        assert has(picture, map_card.RECAP.faint, corner) == credited


def test_names_keep_off_each_other_and_stay_on_the_picture(ground, monkeypatch):
    """Two places next to each other at the edge of the map."""
    boxes, box = [], map_card.RECAP.box
    monkeypatch.setattr(map_card.RECAP, 'box', lambda d, place, *more: boxes.append(place) or box(d, place, *more))
    marks = [Mark(frozenset({(x, 13)})) for x in (13, 14)]
    lines = [LINES[1]._replace(place=name) for name in ('Defender Spawn', 'Attacker Spawn')]
    render(Sheet('Testmap', '', tuple(lines), tuple(marks), SITES), ground)
    one, other = boxes
    assert not map_card._overlap(one, other)
    assert all(0 <= v <= 630 for v in (*one, *other))


def test_long_words_stay_inside(ground):
    long = [line._replace(title='Fight from Defender Side Spawn', words=('7 shot from Defender Side Spawn',) * 2)
            for line in LINES]
    picture = opened(render(Sheet('A very long name of a map', '10 of 31 won together', tuple(long), MARKS,
                                  SITES), ground))
    assert not has(picture, map_card.RECAP.ink, (1068, 0, 1080, 630), 1)


def test_a_heat_map_has_everybody_and_us(ground):
    grey = Image.new('L', (256, 256))
    grey.paste(255, (90, 40, 110, 60))
    out = BytesIO()
    grey.save(out, 'PNG')
    hot = (250, 150, 70)
    left, right = (0, 122, 508, 630), (572, 122, 1080, 630)
    picture = opened(render_heat(Heat(ATTACK, out.getvalue(), (), SITES), ground))
    assert has(picture, hot, left) and not has(picture, hot, right)
    picture = opened(render_heat(Heat(ATTACK, out.getvalue(), ((800, 200),), SITES), ground))
    assert has(picture, hot, left) and has(picture, hot, right)


def test_a_lost_round_is_hollow(ground):
    """Not only the colour says so."""
    def tile(won):
        match = Match((('We planted', (Site('A', ((7, won),), None),)), ('They planted', ())),
                      ('None in the first 10 seconds',), (), SITES)
        return opened(render_match(match, ground))
    rows = (594, 0, 1080, 630)
    assert has(tile(True), US, rows, 1500) and has(tile(False), THEM, rows, 200)
    assert not has(tile(False), THEM, rows, 1500)


@pytest.mark.parametrize('rounds', [1, 8, 13])
def test_a_long_match_fits(ground, rounds):
    sites = tuple(Site(name, tuple((n + 10, n % 2 == 0) for n in range(rounds)), .7) for name in 'ABC')
    picture = opened(render_match(Match((('We planted', sites), ('They planted', sites)),
                                        ('12 in the first 10 seconds', '4 in A Main'),
                                        ((SITES[0][1], (400, 200)),), SITES), ground))
    ink = picture.crop((900, 0, 1620, 945)).point(lambda v: 255 if v > 200 else 0).getbbox()
    assert ink[1] > 15 and ink[3] < 930 and ink[2] <= 1620 - 900 - 50
