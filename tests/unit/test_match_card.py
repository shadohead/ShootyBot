"""The match card and the page's views, drawn from made-up matches."""

import inspect
import re
from io import BytesIO

import pytest
from PIL import Image

import match_card
import match_page
from match_awards import awards
from coach_recap import Note
from match_card import Art, Columns, printable, render_card
from match_facts import Facts, flow
from match_page import VIEWS, Page, render_view
from replay_chart import BG
from round_replay import Cast, build, stories
from tests.matches import FakeArt, game
from tests.replays import PLAYERS, raw_match

ODD = ("\U0001d57f\U0001d58d\U0001d58a King \U0001f451", "影の武者", "عبد الرحمن",
       "W" * 40, "")


def telling(raw, art=True):
    replay = build(raw)
    facts = Facts(replay)
    names = {i: printable(p[3]) or facts.agent[i] for i, p in enumerate(replay["players"])}
    cast = Cast(replay, {"red0": names[0]}, None, dict(zip(PLAYERS, names.values())))
    pictures = Art("Testmap", facts.agent[0], facts.agent)
    if art:
        pictures.fetch(FakeArt())
    return Page(facts, flow(replay, "red"), facts.ranked("red"), facts.ranked("red", ours=False),
                names, stories(replay, cast), pictures)


def card(page, notes=None):
    given = awards(page.facts, page.ours, page.names.get)
    return render_card(page.facts, page.played, page.ours, page.names, given, notes or {}, page.art)


def odd_names(raw):
    for player, name in zip(raw["players"]["all_players"], ODD + ODD[::-1]):
        player["name"] = name
    return raw


def no_numbers(raw):
    for player in raw["players"]["all_players"]:
        for key in ("stats", "damage_made", "damage_received", "economy", "ability_casts"):
            player.pop(key)
    return raw


def no_times(raw):
    for stats in raw["rounds"][0]["player_stats"]:
        for kill in stats["kill_events"]:
            kill["kill_time_in_round"] = None
    return raw


MATCHES = {
    "a win": lambda: game("rrbrrbrrrrbrrrrr"),
    "a stomp": lambda: game("b" * 13),
    "a long overtime": lambda: game("rb" * 21 + "rr"),
    "one round": lambda: game("r"),
    "swiftplay": lambda: game("rbrbrbrbr", mode="Swiftplay"),
    "odd names": lambda: odd_names(game("rrbrrbrrrrbrrrrr")),
    "no scoreboard": lambda: no_numbers(game("rrb")),
    "a round without times": lambda: no_times(game("rrbbbr")),
    "no kills at all": lambda: raw_match(("red",), ("blue",)),
}


@pytest.mark.parametrize("name", MATCHES)
@pytest.mark.parametrize("art", [True, False])
def test_every_match_can_be_drawn(name, art):
    page = telling(MATCHES[name](), art)
    data = card(page).getvalue()
    image = Image.open(BytesIO(data))
    assert image.width == match_card.WIDTH and 900 < image.height < 1500
    assert len(data) < 700_000
    for view in VIEWS:
        drawn = Image.open(render_view(view, page))
        assert drawn.width == match_card.WIDTH and 400 < drawn.height < 2000


def test_a_coachs_lines_make_room_for_themselves():
    page = telling(game("rrbrr"))
    plain = Image.open(card(page))
    up, down = Note('up', "38% headshots, usually 24%"), Note('down', "To work on: 0.4 K/D")
    more = Image.open(card(page, {page.ours[1]: (up, down), page.ours[3]: (down,)}))
    assert more.height == plain.height + 3 * match_card.NOTE


def test_a_line_to_work_on_has_a_mark_of_its_own():
    """Told apart by shape, for who can't tell the colours apart."""
    def widths(mark):
        picture = match_card.note_mark(mark, 'plain', 0.0, False).getchannel("A")
        return [sum(picture.getpixel((x, y)) > 127 for x in range(picture.width))
                for y in (6, picture.height - 7)]
    top, bottom = widths('up')
    assert top < bottom
    top, bottom = widths('down')
    assert top > bottom


def test_a_goal_fills_up_and_is_ticked_off_only_when_reached():
    pictures = [match_card.note_mark('goal', *how).tobytes() for how in (
        ('plain', 0.0, False), ('plain', .5, False), ('plain', 1.0, False), ('good', 1.0, False),
        ('good', 1.0, True))]
    assert len(set(pictures)) == len(pictures)


@pytest.mark.parametrize("name, drawn", [
    ("Müller 123", "Müller 123"),
    ("\U0001d57f\U0001d58d\U0001d58a King \U0001f451", "The King"),
    ("z\u0337a\u0321lgo", "zalgo"),
    ("*_~cool~_*", "*_~cool~_*"),               # it can be drawn, so it stays
    ("\u2605\u3000.x.\u3000\u2605", "x"),
    ("影の武者", None), ("", None), (None, None), ("\U0001f451", None), ("   ", None),
])
def test_names_are_kept_as_far_as_they_can_be_drawn(name, drawn):
    assert printable(name) == drawn


def test_rounds_keep_inside_the_picture_whatever_their_number():
    for n in (1, 7, 13, 24, 30, 42):
        columns = Columns(flow(build(game(("rb" * 21)[:n])), "red"))
        assert len(columns.starts) == n
        assert columns.starts[0] == match_card.PAD
        assert columns.starts[-1] + columns.tile <= match_card.WIDTH - match_card.PAD
        assert columns.starts == sorted(columns.starts) and columns.tile > 8


def words_of(monkeypatch, draw):
    """Every text a drawing puts on its picture, with the box it takes."""
    from PIL import ImageDraw
    seen, original = [], ImageDraw.ImageDraw.text

    def text(self, xy, words, *args, **kwargs):
        if self.im.size[0] == match_card.WIDTH:
            seen.append((words, self.textbbox(xy, words, font=kwargs["font"],
                                              anchor=kwargs.get("anchor"))))
        return original(self, xy, words, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", text)
    draw()
    monkeypatch.undo()
    return seen


@pytest.mark.parametrize("name", MATCHES)
def test_no_words_overlap_or_leave_the_picture(monkeypatch, name):
    page = telling(MATCHES[name]())
    notes = {page.ours[0]: (
        Note('up', "2+ kills in 55% of rounds, usually 18%"),
        Note('down', "To work on: -142 damage difference a round, usually +13"),
        Note('goal', "Assists per round: 0.34 so far, goal 0.35", "12 of 40 games", played=.3)),
        page.ours[1]: (Note('goal', "2+ kill rounds %: 17.7% → 21.3%", "No clear change", 'plain', 1),),
        page.ours[2]: (Note('goal', "First death %: 14.5% → 10.2%", "Goal reached", 'good', 1, "x"),)}
    drawings = {"card": lambda: card(page, notes),
                **{view: lambda view=view: render_view(view, page) for view in VIEWS}}
    for what, draw in drawings.items():
        boxes = words_of(monkeypatch, draw)
        assert boxes
        for k, (words, (x0, y0, x1, y1)) in enumerate(boxes):
            assert x0 >= 0 and x1 <= match_card.WIDTH, (what, words)
            for other, (a0, b0, a1, b1) in boxes[:k]:
                assert x1 <= a0 or a1 <= x0 or y1 <= b0 or b1 <= y0, (what, words, other)


def test_what_is_not_known_is_a_dash(monkeypatch):
    page = telling(no_numbers(no_times(game("rrbbbr"))))
    on_card = [words for words, _ in words_of(monkeypatch, lambda: card(page))]
    assert on_card.count("-") >= 5 * 6
    scores = [words for words, _ in words_of(monkeypatch, lambda: render_view("scores", page))]
    assert "0" not in scores and not any("None" in words for words in on_card + scores)
    rounds = [words for words, _ in words_of(monkeypatch, lambda: render_view("rounds", page))]
    assert "1 round has no kill times and is left out." in rounds


def test_the_card_and_the_scores_say_the_same(monkeypatch):
    page = telling(game("rrbrrbrrrrbrrrrr"))
    on_card = " ".join(w for w, _ in words_of(monkeypatch, lambda: card(page)))
    scores = " ".join(w for w, _ in words_of(monkeypatch, lambda: render_view("scores", page)))
    for i in page.ours:
        line = page.facts.lines[i]
        numbers = f"{line.kills} / {line.deaths} / {line.assists}"
        for text in (numbers, str(line.acs), f"{line.hs}%", f"{line.kast}%"):
            assert text in on_card and text in scores


def test_duels_add_up_to_the_kills_on_the_scoreboard(monkeypatch):
    page = telling(game("rrbrrbrrrrbrrrrr"))
    words = [w for w, _ in words_of(monkeypatch, lambda: render_view("duels", page))]
    cells = [tuple(map(int, w.split(" - "))) for w in words if re.fullmatch(r"\d+ - \d+", w)]
    rows = [cells[5 * k:5 * k + 5] for k in range(5)]
    for i, row in zip(page.ours, rows):
        assert sum(won for won, _ in row) == page.facts.lines[i].kills
        assert sum(lost for _, lost in row) == page.facts.lines[i].deaths


def test_pictures_nobody_could_fetch_are_done_without():
    class Down:
        def __getattr__(self, name):
            return lambda *_: None
    page = telling(game("rrb"), art=False)
    page.art.fetch(Down())
    assert page.art.splash is None and Image.open(card(page)).width == match_card.WIDTH


def test_the_painting_and_the_portrait_are_on_the_card():
    page = telling(game("rrb"))
    with_art = Image.open(card(page)).convert("RGB")
    without = Image.open(card(telling(game("rrb"), art=False))).convert("RGB")
    corner = (match_card.WIDTH - 60, 40)
    near = [abs(a - b) for a, b in zip(without.getpixel(corner), BG)]
    assert max(near) < 6 and with_art.getpixel(corner)[1] > without.getpixel(corner)[1] + 10
    assert with_art.getpixel((match_card.WIDTH - match_card.PAD - 150, 120))[0] > 150


def test_drawing_knows_nothing_of_discord_or_the_network():
    for module in (match_card, match_page):
        source = inspect.getsource(module)
        assert not re.search(r"^(import|from) (discord|database|valorant_client|replay_assets)",
                             source, re.M)
