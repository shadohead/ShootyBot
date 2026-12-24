"""The game's pictures on a card: loading them together, and what is known about them."""

import threading

import pytest
from PIL import Image

import card_art
from canvas import Look, Navy
from card_art import HEADS, NOBODYS, Art, face, head_of, strongest
from tests.matches import FakeArt


def figure(colour):
    """An agent in one colour, with an empty edge around them."""
    picture = Image.new("RGBA", (400, 900), (255, 0, 0, 0))
    picture.paste((*colour, 255), (100, 50, 300, 900))
    return picture


def test_everything_is_loaded_at_the_same_time():
    """A squad's portraits one after the other would be too late for the recap."""
    agents = ["Jett", "Omen", "Sova"]
    everybody = threading.Barrier(2 * len(agents) + 1, timeout=5)

    class Slow(FakeArt):
        def wait(self, found):
            everybody.wait()            # breaks if any of them starts after another is done
            return found

        def agent_icon(self, name):
            return self.wait(super().agent_icon(name))

        def agent_portrait(self, name):
            return self.wait(super().agent_portrait(name))

        def map_splash(self, name):
            return self.wait(super().map_splash(name))
    art = Art("Testmap", agents, agents).fetch(Slow())
    assert set(art.icons) == set(art.portraits) == set(agents)
    assert art.splash.size == (1080, 608)


def test_what_is_late_does_not_hold_up_the_rest():
    """The card is drawn with what is there after a while."""
    late, others = threading.Event(), threading.Event()

    class OneLate(FakeArt):
        def agent_portrait(self, name):
            if name == "Jett":
                late.wait(5)
            return super().agent_portrait(name)

        def map_splash(self, name):
            others.set()
            return super().map_splash(name)
    art = Art("Testmap", ["Jett", "Omen"], ["Jett"])
    loading = threading.Thread(target=art.fetch, args=(OneLate(),))
    loading.start()
    try:
        assert others.wait(5)
        while not (art.splash and art.portraits.get("Omen")):
            assert loading.is_alive()
        assert "Jett" not in art.portraits
    finally:
        late.set()
        loading.join()
    assert art.portraits["Jett"]


def test_an_agent_is_loaded_once_and_nobody_not_at_all():
    asked = []

    class Counting(FakeArt):
        def agent_portrait(self, name):
            asked.append(name)
    art = Art(None, ["Jett", None, "Jett", ""], ["Jett"]).fetch(Counting())
    assert asked == ["Jett"] and art.splash is None and art.portraits == {"Jett": None}


@pytest.mark.parametrize("colour, strongest_part", [((30, 60, 200), 2), ((20, 160, 60), 1), ((190, 20, 90), 0)])
def test_an_agents_colour_is_their_strongest(colour, strongest_part):
    """Dark enough for white letters, and never that of the empty part around them."""
    picture = figure((120, 120, 120))
    picture.paste((*colour, 255), (150, 300, 250, 500))
    found = strongest(picture)
    assert found.index(max(found)) == strongest_part and max(found) == 175


def test_a_colour_comes_from_whatever_picture_there_is():
    art = Art()
    assert art.colour("Jett") == NOBODYS
    art.icons["Omen"] = figure((30, 60, 200)).resize((128, 128))
    assert art.colour("Omen")[2] == 175
    art.icons["Sova"], art.portraits["Sova"] = figure((200, 20, 20)), figure((20, 160, 60))
    assert art.colour("Sova")[1] == 175
    assert strongest(figure((200, 150, 120))) == NOBODYS        # there is nothing but skin


def test_every_head_is_in_the_upper_part_of_a_portrait():
    assert len(HEADS) >= 30 and all(name == name.lower() for name in HEADS)
    for middle, top in (*HEADS.values(), head_of("Somebody new")):
        assert .2 < middle < .8 and 0 <= top <= .2
    assert head_of("KAY/O") == HEADS["kay/o"]


def test_a_face_has_the_shape_and_the_ground_of_the_look():
    art = Art()
    art.icons["Jett"] = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    art.portraits["Jett"] = figure((30, 60, 200))
    round_, square = (face(art, "Jett", 50, look).large for look in (Look(), Navy()))
    assert round_.getpixel((0, 0))[3] == 0 and square.getpixel((0, 0))[3] == 255
    assert square.getpixel((149, 149))[3] == 0          # its corner is cut off
    assert round_.getpixel((75, 75)) == (*Look.rule, 255)
    blue = square.getpixel((75, 75))
    assert blue[2] > 100 > blue[0]


def test_a_face_nobody_could_load_is_an_initial():
    plain, letter = Art(), Art()
    plain.icons["Jett"] = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    assert face(letter, "Jett", 50).tobytes() != face(plain, "Jett", 50).tobytes()
    assert face(letter, "Jett", 50, Navy()).size == (50, 50)


def test_drawing_never_loads_anything_itself():
    assert "assets" not in vars(card_art)
