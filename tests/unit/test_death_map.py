"""The picture of where a player keeps dying, and what it says."""

from io import BytesIO

import pytest
from PIL import Image

import death_map
from canvas import real
from death_spots import Battles, Fight, Found, Spot
from match_card import Art
from replay_ground import Ground
from tests import deaths
from tests.drawings import check_words, words_of
from tests.matches import FakeArt

GROUND = Ground(deaths.Assets().map_art(deaths.MAP))
BATTLES = Battles([], GROUND, deaths.CALLOUTS)
CORNER, PORCH, SITE = (GROUND.place(*at) for at in (deaths.CORNER, deaths.PORCH, (500, 3000)))
LONG = "Bartholomew the Unusually Long 3rd"


def around(middle, size=5):
    x, y = (int(v // death_map.CELL) for v in middle)
    return frozenset((x + i, y + j) for i in range(-size, size + 1) for j in range(-size, size + 1))


def fights(count, at, alone=0, traded=0, shot_from=SITE):
    return tuple(Fight(f'm{i}', i, 20_000, 'mine', 'foe', 'atk', (at[0] + i % 7 * 3, at[1]),
                       shot_from, 'Vandal', i < alone, i < traded, False) for i in range(count))


def habit(count=8, kills=0, usual=3.2, name='A Corner', **how):
    return Spot(name, 'atk', CORNER, around(CORNER), fights(count, CORNER, **how),
                fights(kills, SITE), usual)


def own(count=20, name='B Porch'):
    return Spot(name, 'atk', PORCH, around(PORCH), (), fights(count, PORCH), 4.6)


def found(habit=None, own=None):
    return Found(tuple(f'm{i}' for i in range(14)), 'Jett', habit, own)


PICTURES = {
    "a habit": (found(habit(alone=8)), "Robin"),
    "a habit and an own spot": (found(habit(12, 4, alone=9, traded=2), own()), "Robin"),
    "an own spot": (found(None, own(31)), LONG),
    "as much as there can be": (found(habit(29, 12, usual=14.6, alone=25, name="Attacker Teleporter"),
                                      own(name="Defender Teleporter")), LONG),
    "more deaths than fit": (found(habit(80, 1, usual=31)), "W" * 16),
}


@pytest.mark.parametrize('name', PICTURES)
@pytest.mark.parametrize('art', [Art(agents=['Jett']).fetch(FakeArt()), Art()])
def test_everything_can_be_drawn(name, art):
    data = death_map.render(PICTURES[name][0], BATTLES, PICTURES[name][1], art).getvalue()
    image = Image.open(BytesIO(data))
    assert image.size == (real(death_map.WIDE), real(death_map.TALL)) and image.format == 'JPEG'
    assert len(data) < 600_000


def drawn(name):
    return lambda: death_map.render(PICTURES[name][0], BATTLES, PICTURES[name][1], Art())


@pytest.mark.parametrize('name', PICTURES)
def test_no_words_overlap_or_leave_the_picture(monkeypatch, name):
    check_words(monkeypatch, drawn(name))


def said(monkeypatch, name):
    return [words for words, _ in words_of(monkeypatch, drawn(name))]


def test_a_habit_is_put_next_to_what_is_usual(monkeypatch):
    words = said(monkeypatch, "a habit and an own spot")
    assert words[words.index("Attacking, 14 games") + 1] == "A Corner"
    assert {"Robin: 12 deaths", "Average: 3", "Alone 9 of 12 times", "Traded twice",
            "12 of 12 from A Site", "Got 4 kills there", "B Porch", "20 kills, average 5"} <= {*words}


def test_a_long_name_gives_way_to_the_number(monkeypatch):
    line, = (words for words in said(monkeypatch, "as much as there can be") if "deaths" in words)
    assert line.startswith("Bar") and line.endswith("…: 29 deaths")


def test_without_a_habit_the_kills_are_counted(monkeypatch):
    words = said(monkeypatch, "an own spot")
    assert "B Porch" in words and any("31 kills" in w for w in words)
    assert not any("death" in w for w in words)


@pytest.mark.parametrize('how, words', [
    (dict(alone=8), ["Always alone", "Never traded"]),
    (dict(alone=6, traded=1), ["Alone 6 of 8 times", "Traded once"]),
    (dict(alone=4, traded=3), ["Traded 3 times"]),          # neither, so nothing is said of it
    (dict(alone=1), ["Alone only once", "Never traded"]),
    (dict(alone=0), ["Never alone", "Never traded"])])
def test_what_the_deaths_have_in_common(how, words):
    assert death_map.circumstances(habit(**how), BATTLES)[:len(words)] == words
    assert ("lone" in str(words)) == ("lone" in str(death_map.circumstances(habit(**how), BATTLES)))


def test_where_from_is_only_said_when_it_is_mostly_one_place():
    spread = habit()._replace(deaths=fights(3, CORNER) + fights(3, CORNER, shot_from=PORCH)
                              + fights(2, CORNER, shot_from=CORNER))
    assert not any(" from " in words for words in death_map.circumstances(spread, BATTLES))
    near = habit(shot_from=CORNER)                          # its own place says nothing new
    assert not any(" from " in words for words in death_map.circumstances(near, BATTLES))
    assert "Got 1 kill there" in death_map.circumstances(habit(kills=1), BATTLES)


def test_the_picture_in_words():
    assert death_map.in_words(found(habit(alone=8), own()), BATTLES, "Robin", "Testmap") == (
        "Robin attacking on Testmap, 14 games. 8 deaths in A Corner, 3 for an average player. "
        "Always alone. Never traded. 8 of 8 from A Site. "
        "20 kills from B Porch, 5 for an average player.")
