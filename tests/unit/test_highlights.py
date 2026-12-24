"""The highlights of a recap: a tile for each player, and one for the squad."""

import pytest
from PIL import Image

import highlights
from canvas import SCALE, Canvas, Navy, real
from card_art import Art
from highlights import FACE, NAME, NAME_ROOM, PINK, TILE, Tile, bust, draw, in_lines
from match_awards import LINE, ROOM, TITLE, Award
from match_card import EDGE, RECAP, TALLEST, WIDTH, printable
from replay_chart import _font
from tests.drawings import check_words, written
from tests.matches import FakeArt

AGENTS = ["Jett", "Omen", "Sova", "Viper", "Yoru"]
GOOD, TEASE = Award("first_kills", "Door kicker", "5 first kills"), Award("temu", "Temu Sova", "9 kills")


def tiles(names, called="Team"):
    return [*(Tile(name, (GOOD, TEASE), agent) for name, agent in zip(names, AGENTS)),
            Tile(called, (GOOD, GOOD))]


def drawn(names=("Al",) * 5, called="5 stack", art=None):
    canvas = Canvas(WIDTH, TALLEST, RECAP)
    return canvas, draw(canvas, tiles(names, called), art or Art(None, AGENTS, AGENTS).fetch(FakeArt()))


@pytest.mark.parametrize("name, lines", [
    ("Ming", ["Ming"]),
    ("two short words", ["two short", "words"]),            # where the longer line is shortest
    ("WanderingMammoth", ["Wandering", "Mammoth"]),
    ("midnightrider77", None),
    ("W" * 16, ["WWWWW…"]),
    ("abcdefghijklmnop", ["abcdefghij…"]),
    ("ЖеняИзСибириСнова", None), ("Ünïcödé Nâmé Lóng", None), ("\U0001f451King of Kings\U0001f451", None),
    ("影の武者", None), ("a", None), ("x y", None), ("A" * 5 + " " + "W" * 12, None),
])
def test_a_name_is_broken_before_it_is_cut(name, lines):
    d = Canvas(WIDTH, 10, RECAP).d
    shown = printable(name) or "Jett"
    found, font = in_lines(d, shown)
    assert lines is None or found == lines
    assert 1 <= len(found) <= 2 and all(line and line == line.strip() for line in found)
    assert NAME[1] <= font.size <= NAME[0]
    assert all(d.textlength(line, font=font) <= NAME_ROOM for line in found)
    whole, wanted = "".join(found).replace(" ", ""), shown.replace(" ", "")
    assert whole == wanted or len(found) == 1 and whole[-1] == "…" and wanted.startswith(whole[:-1])


@pytest.mark.parametrize("players", range(1, 6))
@pytest.mark.parametrize("called", ["Team", "5 stack"])
def test_everything_keeps_its_place_whatever_the_names(monkeypatch, players, called):
    for name in ("W" * 16, "WanderingMammoth", "W" * 7 + " " + "W" * 7, "Al"):
        check_words(monkeypatch, lambda: drawn([name] * players, called))
    canvas, bottom = drawn(["Al"] * players, called)
    assert bottom + EDGE <= TALLEST
    # The squad's tile is as wide as the picture when it would be alone in its row.
    y = real(bottom - 40)
    edges = [x for x in range(canvas.image.width) if canvas.image.getpixel((x, y)) == highlights.GOLD]
    assert (min(edges) < real(30)) == (players % 2 == 0) and max(edges) > real(WIDTH - 30)


@pytest.mark.parametrize("size, bold, field", [(*TITLE, "title"), (*LINE, "text")])
def test_accolades_have_the_room_they_were_written_for(monkeypatch, size, bold, field):
    """``match_awards`` picks a wording that fits at the smallest size, and that is drawn whole."""
    words = "to"
    while _font(size, bold).getlength(words + " to") <= ROOM:
        words += " to"
    award, canvas = GOOD._replace(**{field: words}), Canvas(WIDTH, TALLEST, RECAP)
    texts = written(monkeypatch, lambda: draw(canvas, [Tile("Al", (award,), "Jett")], Art()))
    shown = next(text for text in texts if text.words == words)
    assert shown.size >= size - 1
    assert shown.box[2] <= Navy.margin + (WIDTH - 2 * Navy.margin - highlights.GAP) / 2


def test_only_what_teases_is_pink():
    canvas, _ = drawn(["Al"])
    x, y = Navy.margin + FACE + highlights.WORDS, highlights.TOP + highlights.AIR
    first, second = (
        {colour for _, colour in canvas.crop((x, y + down, x + 200, y + down + 30)).getcolors(9999)}
        for down in (0, highlights.ICON + highlights.AIR))
    assert Navy.ink in first and PINK not in first
    assert PINK in second and Navy.ink not in second


def test_a_portrait_nobody_could_load_leaves_a_tile_in_their_colour():
    look, blue = Navy(), Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    blue.paste((30, 60, 200, 255), (30, 10, 98, 128))
    small_face, nothing = Art(), Art()
    small_face.icons["Jett"] = blue
    pictures = [bust(art, "Jett", look, 1) for art in (small_face, nothing)]
    assert {picture.size for picture in pictures} == {(FACE + highlights.FADE, TILE)}
    with_face, plain = (picture.large for picture in pictures)
    assert with_face.getpixel((3, 3))[2] > 130 and with_face.getpixel(real((77, 40))) == (30, 60, 200)
    assert plain.getpixel(real((77, 40))) != look.card
    for art in (small_face, nothing):
        assert drawn(art=art)[1] == drawn()[1]


@pytest.mark.parametrize("agent", ["Reyna", "Deadlock", "Astra", "Somebody new"])
def test_a_face_is_above_the_name_wherever_it_is_in_the_portrait(agent):
    middle, top = highlights.head_of(agent)
    portrait = Image.new("RGBA", (500, 900), (90, 90, 90, 255))
    x, y = round(500 * middle), round(900 * top)
    portrait.paste((250, 250, 250, 255), (x - 30, y, x + 30, y + 100))
    art = Art()
    art.portraits[agent] = portrait
    lit = bust(art, agent, Navy(), 2).large.convert("L").point(lambda level: 255 * (level > 200))
    left, above, right, below = (side / SCALE for side in lit.getbbox())
    assert abs((left + right) / 2 - highlights.HEAD_AT) < 2 and 5 < above < 12
    assert below < TILE - highlights.ABOVE - highlights.NAME_STEP - 13


def test_the_sheet_shows_every_agent_and_those_without_a_portrait():
    art = Art(None, AGENTS[:4]).fetch(FakeArt())
    assert highlights.sheet(art, AGENTS).size == (5 * 620, 330)
    assert highlights.sheet(art, AGENTS, across=2).size == (2 * 620, 3 * 330)
