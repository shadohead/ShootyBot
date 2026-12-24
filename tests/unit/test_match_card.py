"""The match card and the page's views, drawn from made-up matches."""

import inspect
import re
from io import BytesIO

import pytest
from PIL import Image

import match_card
import match_page
from match_awards import accolades
from coach_recap import Note
from match_card import SHOWN, TALLEST, Art, Columns, Scene, in_words, panels, printable, render_card
from match_facts import Facts, flow, support, together
from match_page import VIEWS, Page, render_view
from replay_chart import BG
from round_replay import Cast, build, stories
from tests.drawings import check_words, words_of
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


def scene(page, notes=None, promoted=None):
    facts = page.facts
    return Scene(facts, page.played, page.ours, page.names,
                 accolades(facts, "red", page.ours, page.names.get), notes or {}, page.art,
                 {i: support(facts, i) for i in page.ours}, together(facts, "red"),
                 together(facts, "blue"), "Competitive · 27 min", promoted or {})


def card(page, notes=None, promoted=None):
    return render_card(scene(page, notes, promoted))


def pictures(page, notes=None):
    return [Image.open(BytesIO(panel.picture)) for panel in card(page, notes)]


REACHED = Note('goal', "ADR: 120 → 140", "Goal reached", 'good', 1.0, "about 400 more damage a game")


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
    cut = card(page)
    assert [list(panel.blocks) for panel in cut] == [[0], [1, 2, 3, 4, 5], [6]]
    for panel, image in zip(cut, pictures(page)):
        assert image.width == match_card.WIDTH and 400 < image.height <= TALLEST
        assert len(panel.picture) < 400_000
    for view in VIEWS:
        drawn = Image.open(render_view(view, page))
        assert drawn.width == match_card.WIDTH and 400 < drawn.height < 2000


def test_a_coachs_lines_make_room_for_themselves():
    page = telling(game("rrbrr"))
    _, plain, _ = pictures(page)
    up, down = Note('up', "38% headshots, usually 24%"), Note('down', "To work on: 0.4 K/D")
    _, more, _ = pictures(page, {page.ours[1]: (up, down), page.ours[3]: (REACHED,)})
    assert more.height == plain.height + 2 * match_card.NOTE + match_card.REACHED


def test_a_card_is_never_too_tall_to_be_shown_at_full_width():
    """Discord shrinks a taller picture, and a whole card came out a third of its width."""
    page = telling(game("rb" * 12))
    lines = (Note('up', "a"), Note('down', "b"), REACHED)
    for loud in range(32):
        notes = {page.ours[k]: lines for k in range(5) if loud >> k & 1}
        cut = card(page, notes)
        heights = [Image.open(BytesIO(panel.picture)).height for panel in cut]
        assert all(match_card.WIDTH / tall >= SHOWN[0] / SHOWN[1] for tall in heights), loud
        assert [b for panel in cut for b in panel.blocks] == list(range(7)) and len(cut) <= 5


@pytest.mark.parametrize("blocks, expected", [
    ([(0, 100)], [[0]]), ([(0, 500), (500, 1000)], [[0], [1]]),
    ([(0, 300), (300, 500), (500, 600), (600, 700), (700, 800)], [[0, 1], [2, 3, 4]]),    # even
    ([(0, 500), (520, 700), (700, 900), (900, 1000), (1000, 1180), (1200, 1790)],
     [[0], [1, 2], [3, 4], [5]]),                               # also next to a tall one
    ([(0, 2000), (2010, 2100), (2110, 2200)], [[0], [1, 2]])])                  # nothing helps the first
def test_as_few_panels_as_can_be(blocks, expected):
    image = Image.new("RGB", (match_card.WIDTH, blocks[-1][1]))
    assert [list(panel.blocks) for panel in panels(image, blocks)] == expected


def test_a_panel_has_everything_of_its_blocks_and_nothing_of_the_others():
    colours = [(200, 40, 40), (40, 200, 40), (40, 40, 200)]
    image, blocks = Image.new("RGB", (match_card.WIDTH, 1500), BG), [(0, 500), (520, 1000), (1010, 1490)]
    for colour, (top, bottom) in zip(colours, blocks):
        image.paste(colour, (0, top, match_card.WIDTH, bottom))
    first, *others = [Image.open(BytesIO(p.picture)).convert("RGB") for p in panels(image, blocks)]
    edge = match_card.EDGE

    def at(picture, y):
        colour = picture.getpixel((500, y))
        return next((k for k, c in enumerate(colours)
                     if max(abs(a - b) for a, b in zip(c, colour)) < 12), None)
    assert first.height == 500 + edge and at(first, 0) == at(first, 490) == 0
    assert at(first, 500 + edge - 1) is None
    for k, picture in enumerate(others, 1):
        assert picture.height == 480 + 2 * edge
        assert [at(picture, y) for y in (4, edge + 4, 480 + edge - 5, 480 + 2 * edge - 5)] == [
            None, k, k, None]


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


@pytest.mark.parametrize("name", MATCHES)
def test_no_words_overlap_or_leave_the_picture(monkeypatch, name):
    page = telling(MATCHES[name]())
    notes = {page.ours[0]: (
        Note('up', "2+ kills in 55% of rounds, usually 18%"),
        Note('down', "To work on: -142 damage difference a round, usually +13"),
        Note('goal', "Assists per round: 0.34 so far, goal 0.35", "12 of 40 games", played=.3)),
        page.ours[1]: (Note('goal', "2+ kill rounds %: 17.7% → 21.3%", "No clear change", 'plain', 1),),
        page.ours[2]: (Note('goal', "First death %: 14.5% → 10.2%", "Goal reached", 'good', 1, "x"),)}
    drawings = {"card": lambda: card(page, notes, {page.ours[0]: "Ascendant 3", page.ours[3]: None}),
                **{view: lambda view=view: render_view(view, page) for view in VIEWS}}
    for draw in drawings.values():
        check_words(monkeypatch, draw)


@pytest.mark.parametrize("squad", range(1, 6))
def test_a_squad_of_any_size_has_a_wall(monkeypatch, squad):
    page = telling(game("rrbrrbrrrrbrrrrr"))
    small = page._replace(ours=page.ours[:squad])
    check_words(monkeypatch, lambda: card(small))
    drawn = [words for words, _ in words_of(monkeypatch, lambda: card(small))]
    given = scene(small).accolades
    assert sorted(i for i in given if i is not None) == sorted(small.ours)
    for theirs in given.values():
        assert len(theirs) == 2 and all(award.title in drawn for award in theirs)
    assert drawn.count("The whole squad") == 1


def test_a_card_does_without_accolades():
    page = telling(game("rrb"))
    bare = scene(page)._replace(accolades={})
    cut = render_card(bare)
    assert [b for panel in cut for b in panel.blocks] == list(range(6)) and len(in_words(bare)) == 6


def test_a_long_text_is_shortened_by_whole_words(monkeypatch):
    """Only a very long word is cut itself, and that is somebody's name."""
    page = telling(game("rrb"))
    who = page.ours[0]

    def shown(text):
        award = scene(page).accolades[who][0]._replace(text=text)
        with_it = scene(page)._replace(accolades={who: (award,), page.ours[1]: (award,)})
        words = [w for w, _ in words_of(monkeypatch, lambda: render_card(with_it))]
        return next(w for w in words if w.startswith(text[:8]))
    assert shown("9 kills with abilities") == "9 kills with abilities"
    assert re.fullmatch(r"died with 7,300( credits( of( gear( in)?)?)?)?…",
                        shown("died with 7,300 credits of gear in round 23"))
    assert re.fullmatch(r"set up 6 kills for W+…", shown("set up 6 kills for " + "W" * 32))


@pytest.mark.parametrize("name", MATCHES)
def test_the_words_say_everything_the_card_does(name):
    """For who can't see it. There is a text for each block."""
    page = telling(MATCHES[name]())
    down = Note('down', "To work on: 0.4 K/D", "of late")
    told = scene(page, {page.ours[1]: (down, REACHED)}, {page.ours[0]: "Gold 2", page.ours[2]: None})
    words, cut = in_words(told), render_card(told)
    assert [b for panel in cut for b in panel.blocks] == list(range(len(words)))
    played = page.played
    assert words[0].startswith(("Victory", "Defeat", "Draw")) and "27 min" in words[0]
    assert f"{played.us}-{played.them} on Testmap" in words[0] and played.story in words[0]
    for i, text in zip(page.ours, words[1:6]):
        line = page.facts.lines[i]
        assert page.names[i] in text and ("None" in text) is False
        assert line.acs is None or f"{line.acs} ACS" in text
    assert "ranked up to Gold 2" in words[1] and words[3].count("ranked up") == 1
    assert "To work on: 0.4 K/D (of late)" in words[2] and "400 more damage" in words[2]
    for theirs in told.accolades.values():
        assert all(f"{award.title}, {award.text}" in words[6] for award in theirs)
    # Discord takes 1,024 characters with a picture.
    assert all(len("\n".join(words[b] for b in panel.blocks)) <= 1024 for panel in cut)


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
    assert page.art.splash is None and pictures(page)[0].width == match_card.WIDTH


def test_the_painting_and_the_portrait_are_on_the_card():
    page = telling(game("rrb"))
    with_art = pictures(page)[0].convert("RGB")
    without = pictures(telling(game("rrb"), art=False))[0].convert("RGB")
    corner = (match_card.WIDTH - 60, 40)
    near = [abs(a - b) for a, b in zip(without.getpixel(corner), BG)]
    assert max(near) < 6 and with_art.getpixel(corner)[1] > without.getpixel(corner)[1] + 10
    assert with_art.getpixel((match_card.WIDTH - match_card.PAD - 150, 120))[0] > 150


def test_drawing_knows_nothing_of_discord_or_the_network():
    for module in (match_card, match_page):
        source = inspect.getsource(module)
        assert not re.search(r"^(import|from) (discord|database|valorant_client|replay_assets)",
                             source, re.M)
