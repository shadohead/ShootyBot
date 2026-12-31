"""The match card and the page's views, drawn from made-up matches."""

import inspect
import re
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

import canvas
import card_art
import highlights
import match_card
import match_page
import round_strip
import win_chance
from canvas import Canvas, Look, real
from card_art import Art
from coach_recap import Note
from match_awards import accolades
from match_card import (NARROW, PAD, SHOWN, SMALL, TALLEST, WIDTH, Scene, Table, in_words, names_from, panels,
                        printable, render_card)
from match_facts import Facts, flow, support, together
from match_page import VIEWS, Page, render_view
from replay_chart import TONES
from round_replay import Cast, build, stories
from tests.drawings import check_words, words_of, written
from tests.matches import FakeArt, game, scored, wipe
from tests.replays import PLAYERS, raw_match

ODD = ("\U0001d57f\U0001d58d\U0001d58a King \U0001f451", "影の武者", "عبد الرحمن",
       "W" * 40, "")


def telling(raw, art=True):
    replay = build(raw)
    facts = Facts(replay)
    names = {i: printable(p[3]) or facts.agent[i] for i, p in enumerate(replay["players"])}
    cast = Cast(replay, {"red0": names[0]}, None, dict(zip(PLAYERS, names.values())))
    pictures = Art("Testmap", facts.agent, facts.agent)
    if art:
        pictures.fetch(FakeArt())
    return Page(facts, flow(replay, "red"), facts.ranked("red"), facts.ranked("red", ours=False),
                names, stories(replay, cast), pictures)


def scene(page, notes=None, promoted=None):
    facts = page.facts
    return Scene(facts, page.played, page.ours, page.names,
                 accolades(facts, "red", page.ours, page.names.get), notes or {}, page.art,
                 {i: support(facts, i) for i in page.ours} if facts.kills_known else {},
                 together(facts, "red"),
                 together(facts, "blue"), "Competitive · 27 min", promoted or {})


def card(page, notes=None, promoted=None):
    return render_card(scene(page, notes, promoted))


def pictures(page, notes=None, promoted=None):
    return [Image.open(BytesIO(panel.picture)) for panel in card(page, notes, promoted)]


UP, DOWN = Note('up', "38% headshots, usually 24%"), Note('down', "To work on: 0.4 K/D, usually 1.1")
LONG = Note('down', "To work on: first to die in 25% of rounds, usually 12%")
STANDS = Note('goal', "ADR: 120 so far, goal 131", "4 of 20 games", played=.2)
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


def no_times(raw, rounds=1):
    for played in raw["rounds"][:rounds]:
        for stats in played["player_stats"]:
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
    "no round with times": lambda: no_times(game("rrbbbr"), rounds=6),
    "no kills at all": lambda: raw_match(("red",), ("blue",)),
}


@pytest.mark.parametrize("name", MATCHES)
@pytest.mark.parametrize("art", [True, False])
def test_every_match_can_be_drawn(name, art):
    page = telling(MATCHES[name](), art)
    cut = card(page)
    assert [list(panel.blocks) for panel in cut] == [[0], [1], [2]]
    for panel, image, wide in zip(cut, pictures(page), (NARROW, WIDTH, WIDTH)):
        assert image.width == real(wide) and real(300) < image.height <= real(TALLEST)
        assert len(panel.picture) < 500_000
    for view in VIEWS:
        drawn = Image.open(render_view(view, page))
        assert drawn.width == real(WIDTH) and real(400) < drawn.height < real(2000)


def test_a_coachs_lines_make_room_for_themselves():
    page = telling(game("rrbrr"))
    _, plain, _ = pictures(page)
    _, more, _ = pictures(page, {page.ours[1]: (UP,), page.ours[3]: (DOWN,)})
    assert more.height == plain.height + real(2 * match_card.Spacing().note)


def test_a_card_is_never_too_tall_to_be_shown_at_full_width():
    """Discord shrinks a taller picture, and a whole card came out a third of its width.
    A full squad has three pictures whatever there is to say."""
    page = telling(game("rb" * 12))
    lines = (UP, DOWN, REACHED)
    for loud in range(32):
        who = [page.ours[k] for k in range(5) if loud >> k & 1]
        for promoted in ({}, dict.fromkeys(who, "Ascendant 3")):
            cut = pictures(page, dict.fromkeys(who, lines), promoted)
            assert len(cut) == 3
            assert all(im.width / im.height >= SHOWN[0] / SHOWN[1] for im in cut[1:]), (loud, promoted)
            assert cut[0].width == real(NARROW) and cut[0].height <= real(TALLEST)


def arranged(notes, promoted=None, room=500):
    return match_card._arranged(Canvas(WIDTH, 10).d, room, dict(enumerate(notes)), promoted or {})


def test_rows_move_closer_before_anything_is_left_out():
    roomy, kept = arranged([(UP,), (), (), (), ()])
    assert roomy == match_card.Spacing() and kept[0] == [UP]
    tight, kept = arranged([(UP,), (DOWN,), (LONG,), (STANDS,), (UP, DOWN)])
    assert tight.row < roomy.row and tight.note < roomy.note
    assert list(kept.values()) == [[UP], [DOWN], [LONG], [STANDS], [UP, DOWN]]
    # What a goal came to is said for as long as there is a line for it.
    assert arranged([(REACHED,), (), (), (), ()])[0].cheer
    assert not arranged([(REACHED,)] * 5)[0].cheer


def test_the_least_important_lines_are_the_first_to_go():
    _, kept = arranged([(UP, DOWN, STANDS)] * 5)
    assert all(own for own in kept.values()) and sum(map(len, kept.values())) >= 7
    assert not any(STANDS in own for own in kept.values() if len(own) < 3)
    _, kept = arranged([(UP, DOWN, REACHED)] * 5, room=460)
    assert all(REACHED in own for own in kept.values())
    assert any(DOWN in own for own in kept.values()) or all(len(own) == 1 for own in kept.values())


@pytest.mark.parametrize("blocks, expected", [
    ([(0, 100)], [[0]]), ([(0, 500), (500, 1000)], [[0], [1]]),
    ([(0, 300), (300, 500), (500, 600), (600, 700), (700, 800)], [[0, 1], [2, 3, 4]]),    # even
    ([(0, 500), (520, 700), (700, 900), (900, 1000), (1000, 1180), (1200, 1790)],
     [[0], [1, 2], [3, 4], [5]]),                               # also next to a tall one
    ([(0, 2000), (2010, 2100), (2110, 2200)], [[0], [1, 2]])])                  # nothing helps the first
def test_as_few_panels_as_can_be(blocks, expected):
    image = Canvas(WIDTH, blocks[-1][1])
    assert [list(panel.blocks) for panel in panels(image, blocks)] == expected


def test_a_panel_has_everything_of_its_blocks_and_nothing_of_the_others():
    colours = [(200, 40, 40), (40, 200, 40), (40, 40, 200)]
    image, blocks = Canvas(WIDTH, 1500), [(0, 500), (520, 1000), (1010, 1490)]
    for colour, (top, bottom) in zip(colours, blocks):
        image.d.cut_rectangle((0, top, WIDTH, bottom - 1), 0, colour)
    first, *others = [Image.open(BytesIO(p.picture)).convert("RGB") for p in panels(image, blocks)]
    edge = match_card.EDGE

    def at(picture, y):
        colour = picture.getpixel((500, real(y)))
        return next((k for k, c in enumerate(colours)
                     if max(abs(a - b) for a, b in zip(c, colour)) < 12), None)
    assert first.height == real(500 + edge) and at(first, 0) == at(first, 490) == 0
    assert at(first, 500 + edge - 1) is None
    for k, picture in enumerate(others, 1):
        assert picture.height == real(480 + 2 * edge)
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


@pytest.mark.parametrize("name", MATCHES)
def test_no_words_overlap_or_leave_the_picture(monkeypatch, name):
    page = telling(MATCHES[name]())
    notes = {page.ours[0]: (
        Note('up', "2+ kills in 55% of rounds, usually 18%"),
        Note('down', "To work on: -142 damage difference a round, usually +13"),
        Note('goal', "Assists per round: 0.34 so far, goal 0.35", "12 of 40 games", played=.3)),
        page.ours[1]: (Note('goal', "2+ kill rounds %: 17.7% → 21.3%", "No clear change", 'plain', 1),),
        page.ours[2]: (Note('goal', "First death %: 14.5% → 10.2%", "Goal reached", 'good', 1, "x"),)}
    ranks = {page.ours[0]: "Ascendant 3", page.ours[3]: None}
    few = {page.ours[0]: notes[page.ours[0]][:1], page.ours[2]: notes[page.ours[2]]}
    drawings = {"crowded card": lambda: card(page, notes, ranks), "card": lambda: card(page, few, ranks),
                **{view: lambda view=view: render_view(view, page) for view in VIEWS}}
    for draw in drawings.values():
        check_words(monkeypatch, draw)


@pytest.mark.parametrize("squad, stack", enumerate(("Team", "Duo", "Trio", "4 stack", "5 stack"), 1))
def test_a_squad_of_any_size_has_its_highlights(monkeypatch, squad, stack):
    page = telling(game("rrbrrbrrrrbrrrrr"))
    small = page._replace(ours=page.ours[:squad])
    for party in (False, True):
        told = scene(small)._replace(party=party)
        check_words(monkeypatch, lambda: render_card(told))
        texts = written(monkeypatch, lambda: render_card(told))
        drawn = [text.words for text in texts if text.picture is texts[-1].picture]
        assert sorted(i for i in told.accolades if i is not None) == sorted(small.ours)
        for theirs in told.accolades.values():
            assert len(theirs) == 2
            assert all(award.title in drawn and award.text in drawn for award in theirs)
        # Only those who queued together are a stack.
        assert all(word in drawn for word in (stack if party else "Team").split())
        assert ("Team" in drawn) == (not party or squad == 1)


@pytest.mark.parametrize("name", ["Bo", "Bohe Losez", "WanderingMammoth", "W" * 12])
def test_the_best_player_is_named_as_the_mvp(monkeypatch, name):
    page = telling(game("rb" * 12 + "bb"))
    page.names[page.ours[0]] = name
    told = scene(page)
    check_words(monkeypatch, lambda: render_card(told))
    texts = written(monkeypatch, lambda: render_card(told))
    tag = next(k for k, text in enumerate(texts) if text.words == "MVP")
    assert texts[tag + 1].words == name and texts[tag + 1].picture is texts[0].picture
    assert f"MVP: {name} ({page.facts.agent[page.ours[0]]})" in in_words(told)[0]


def test_nobody_is_the_mvp_without_a_scoreboard(monkeypatch):
    page = telling(no_numbers(game("rrb")))
    texts = written(monkeypatch, lambda: card(page))
    assert "MVP" not in {text.words for text in texts} and "MVP" not in in_words(scene(page))[0]


def test_a_card_does_without_accolades():
    page = telling(game("rrb"))
    bare = scene(page)._replace(accolades={})
    cut = render_card(bare)
    assert [list(panel.blocks) for panel in cut] == [[0], [1]] and len(in_words(bare)) == 2


def test_no_card_explains_its_colours(monkeypatch):
    page = telling(game("rrbrrbrrrrbrrrrr"))
    said = " ".join(words for words, _ in words_of(monkeypatch, lambda: card(page)))
    assert not re.search("gold|best of|usual ", said, re.I)


@pytest.mark.parametrize("name", MATCHES)
def test_the_words_say_everything_the_card_does(name):
    """For who can't see it. There is a text for each picture."""
    page = telling(MATCHES[name]())
    down = Note('down', "To work on: 0.4 K/D", "of late")
    told = scene(page, {page.ours[1]: (down, REACHED)}, {page.ours[0]: "Gold 2", page.ours[2]: None})
    words, cut = in_words(told), render_card(told)
    assert [list(panel.blocks) for panel in cut] == [[k] for k in range(len(words))]
    result, squad, praise = words
    played = page.played
    assert result.startswith(("Victory", "Defeat", "Draw")) and "27 min" in result
    assert f"{played.us}-{played.them} on Testmap" in result and played.story in result
    # Each player's own lines, from their name to the next one's.
    starts = [squad.index(f"{page.names[i]} ({page.facts.agent[i]})") for i in page.ours]
    assert starts == sorted(starts) and "None" not in squad
    own = [squad[a:b] for a, b in zip(starts, [*starts[1:], None])]
    for i, text in zip(page.ours, own):
        line, helped = page.facts.lines[i], told.support.get(i)
        assert line.acs is None or f"{line.acs} ACS" in text
        assert ("openings" in text) == bool(helped)
        if helped:
            assert f"openings {helped.openings_won}-{helped.openings_lost}" in text
            assert re.search(rf"\b{helped.trades} trades?\b", text)
    assert "ranked up to Gold 2" in own[0] and own[2].count("ranked up") == 1
    assert "To work on: 0.4 K/D (of late)" in own[1] and "400 more damage" in own[1]
    if told.support:
        assert f"Openings {told.us.openings}-{told.them.openings}" in squad[:starts[0]]
    for theirs in told.accolades.values():
        assert all(f"{award.title}, {award.text}" in praise for award in theirs)
    assert all(len(text) <= 1024 for text in words)     # what Discord takes with a picture


def shown(monkeypatch, page, notes=None, promoted=None):
    """The words of the scoreboard, by how far down they are."""
    texts = written(monkeypatch, lambda: match_card._scoreboard(
        *(lambda canvas: (canvas, canvas.d))(Canvas(WIDTH, TALLEST)), scene(page, notes, promoted)))
    lines = {}
    for text in texts:
        middle = (text.box[1] + text.box[3]) / 2
        near = next((y for y in lines if abs(y - middle) < 12), middle)
        lines.setdefault(near, []).append(text)
    return [" ".join(t.words for t in sorted(line, key=lambda t: t.box[0]) if t.words)
            for _, line in sorted(lines.items())]


def test_the_scoreboard_has_the_teams_numbers_as_well(monkeypatch):
    page = telling(game("rrbrrbrrrrbrrrrr"))
    told = scene(page)
    us, them, (won, of) = told.us, told.them, told.us.after_first
    lines = shown(monkeypatch, page)
    assert lines[0].startswith(f"Openings {us.openings} - {them.openings} Traded ")
    assert lines[0].endswith(f"Assists {us.assists} - {them.assists} "
                             f"After our first kill {won}-{of - won}")
    assert re.fullmatch("K / D / A ACS HS KAST Open(ing)?s Trades", lines[1])
    for i in page.ours:
        helped, line = told.support[i], page.facts.lines[i]
        row = next(text for text in lines if page.names[i] in text)
        assert row.endswith(
            f" {line.kills} / {line.deaths} / {line.assists} {line.acs} {line.hs}% {line.kast}% "
            f"{helped.openings_won}-{helped.openings_lost} {helped.trades}")


def test_the_teams_numbers_are_left_out_when_no_kills_are_known(monkeypatch):
    page = telling(no_times(game("rrbbbr"), rounds=6))
    assert not page.facts.kills_known
    lines = shown(monkeypatch, page)
    assert lines[0] == "K / D / A ACS HS"
    assert not re.search("Open|Trade|After", " ".join(lines))


def table(names, numbers, support=True, moved={}):
    line = SimpleNamespace(**dict(zip(("kills", "deaths", "assists", "acs", "hs", "kast"), numbers)))
    helped = SimpleNamespace(openings_won=5, openings_lost=11, trades=6) if support else None
    d = Canvas(WIDTH, 100).d
    return d, Table(d, names_from(d.look, 50), [match_card.cells(line, {}, helped, moved)] * len(names),
                    names)


@pytest.mark.parametrize("names", [("Al", "Bo"), ("Al", "WanderingMammoth")])
@pytest.mark.parametrize("numbers", [(7, 8, 6, 98, 2, 55), (34, 18, 14, 426, 31, 100)])
@pytest.mark.parametrize("support, moved", [(True, {}), (False, {}), (False, {"acs": 1, "kast": -1})])
def test_columns_keep_the_same_distance_and_names_their_room(names, numbers, support, moved):
    d, made = table(names, numbers, support, moved)
    ends = [names_from(d.look, 50) + made.room, *(end for _, end in made.boxes)]
    gaps = [start - end for end, (start, _) in zip(ends, made.boxes)]
    assert max(gaps) - min(gaps) < .01 and min(gaps) > match_card.LEAST - .01
    assert made.boxes[-1][1] == WIDTH - PAD
    assert all(d.textlength(name, font=match_card._font(SMALL, True)) <= made.room for name in names)
    assert len(made.boxes) == (6 if support else 4)


def test_a_name_that_is_too_long_is_thin_before_it_is_cut(monkeypatch):
    def drawn(name):
        page = telling(game("rrbrr"))
        page.names[page.ours[0]] = name
        return any(name in line for line in shown(monkeypatch, page))
    d, made = table(["W" * 32], (18, 13, 4, 212, 18, 73))
    assert all(b[0] - a[1] >= match_card.LEAST - .01 for a, b in zip(made.boxes, made.boxes[1:]))
    thin = "mmmmmmmmmmmmmmM"
    assert d.textlength(thin, font=match_card._font(SMALL, True)) > made.room
    assert drawn(thin) and not drawn("W" * 32)


def test_an_arrow_hangs_behind_its_number(monkeypatch):
    """A number is in the middle of its column with or without one, and nothing
    is in the way of the arrow."""
    names, numbers = ("Al", "WanderingMammoth"), (134, 118, 114, 426, 31, 100)
    for moved, up in (({"acs": 1, "hs": 1, "kast": 1}, True), ({"acs": -1, "hs": -1, "kast": -1}, False)):
        d, made = table(names, numbers, False, moved)
        drawn = []
        monkeypatch.setattr(type(d), "polygon", lambda self, places, fill: drawn.append((places, fill)))
        row = match_card.cells(SimpleNamespace(**dict(zip(
            ("kills", "deaths", "assists", "acs", "hs", "kast"), numbers))), {}, None, moved)
        made.numbers(50, row)
        assert len(drawn) == 3
        for (places, colour), cell, (start, end) in zip(drawn, row[1:], made.boxes[1:]):
            (x, tip), *foot = places
            assert (tip < foot[0][1]) == up and colour == (TONES["good"] if up else match_card.WORK)
            number = (start + end + made._wide(cell)) / 2
            assert number + 4 < min(x for x, _ in places)
            assert max(x for x, _ in places) <= end + match_card.LEAST / 2


def test_openings_is_only_shortened_when_the_names_need_the_room():
    numbers = (18, 13, 4, 212, 18, 73)
    assert table(("Al", "Bo"), numbers)[1].headings[4] == "Openings"
    assert table(("Al", "M" * 16), numbers)[1].headings[4] == "Opens"


def test_a_rank_goes_in_front_of_a_coachs_line_that_leaves_room_for_it(monkeypatch):
    page = telling(game("rrbrr"))
    who, height = page.ours[0], lambda *how: pictures(page, *how)[1].height
    assert f"Diamond 2 {UP.text}" in shown(monkeypatch, page, {who: (UP,)}, {who: "Diamond 2"})
    assert height({who: (UP,)}, {who: "Diamond 2"}) == height({who: (UP,)})
    lines = shown(monkeypatch, page, {who: (LONG,)}, {who: "Diamond 2"})
    assert "Diamond 2" in lines and LONG.text in lines
    assert "Rank up" in shown(monkeypatch, page, {}, {who: None})


def test_nothing_on_the_result_and_the_scoreboard_is_too_small_to_read(monkeypatch):
    page = telling(odd_names(game("rb" * 14 + "rr")))
    everything = scene(page, dict.fromkeys(page.ours, (UP, STANDS, REACHED)),
                       dict.fromkeys(page.ours, "Ascendant 3"))._replace(accolades={})
    texts = written(monkeypatch, lambda: render_card(everything))
    assert len(texts) > 50 and min(text.size for text in texts if text.words) >= SMALL


def test_a_recap_is_drawn_with_the_look_of_its_canvas(monkeypatch):
    class Other(Look):
        ground, margin = (15, 25, 60), 30
        boxes, headings, faces = [], [], []

        def box(self, d, place, colour, kind="row", more=0, upper=False):
            self.boxes.append(kind)
            assert place[0] >= self.margin - 2 and place[2] <= WIDTH - self.margin + 2

        def behind(self, art, agent):
            self.faces.append(agent)
            return self.rule

        def heading(self, d, at, words, *args, **kwargs):
            self.headings.append(words)
            return super().heading(d, at, words, *args, **kwargs)
    page = telling(game("rrbrrb"))
    monkeypatch.setattr(match_card, "Canvas", lambda wide, tall, look=Other(): Canvas(wide, tall, look))
    for picture in (picture.convert("RGB") for picture in pictures(page)):
        near = picture.getpixel((5, picture.height - 5))
        assert max(abs(a - b) for a, b in zip(near, Other.ground)) < 6
    # The rounds, the MVP's name and tag, the rows with a bar each, and the tiles with a line around the squad's.
    assert {kind: Other.boxes.count(kind) for kind in Other.boxes} == {
        "round": 6 + 1, "row": 5, "bar": 5 + 1, "tile": 5 + 2}
    assert Other.faces == [page.facts.agent[i] for i in page.ours]
    assert {"TESTMAP", "VICTORY", "KAST", "Openings", "Highlights"} <= set(Other.headings)


def test_only_a_column_without_any_number_is_left_out():
    d = Canvas(WIDTH, 100).d
    known, unknown = ([match_card.cells(SimpleNamespace(
        kills=9, deaths=8, assists=7, acs=200, hs=hs, kast=None), {})] for hs in (25, None))
    made = Table(d, names_from(d.look, 50), known + unknown, ["Al", "Bo"])
    assert made.headings == ["K / D / A", "ACS", "HS"] and len(made.boxes) == 3


def test_what_is_not_known_is_a_dash(monkeypatch):
    page = telling(no_numbers(no_times(game("rrbbbr"))))
    on_card = [words for words, _ in words_of(monkeypatch, lambda: card(page))]
    assert on_card.count("-") >= 5 * 3 and not {"ACS", "HS", "KAST"} & set(on_card)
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
        for text in (numbers, f" {line.acs} ", f"{line.hs}%", f"{line.kast}%"):
            assert text in on_card and text in scores


def test_the_rounds_say_what_turned_them(monkeypatch):
    alone = [(5 + i, f"blue{i}", f"red{i + 1}") for i in range(4)]
    clutch = ("red", *alone, *((60 + i, "red0", f"blue{i}") for i in range(5)))
    stolen = ("blue", *((5 + i, f"red{i}", f"blue{i + 1}") for i in range(4)),
              *((60 + i, "blue0", f"red{i}") for i in range(5)))
    page = telling(scored(raw_match(*[("red", *wipe("blue"))] * 5, clutch, stolen,
                                    ("blue", *wipe("red")))))
    words = [w for w, _ in words_of(monkeypatch, lambda: render_view("rounds", page))]
    names = page.names
    red0, blue0 = page.ours[0], next(i for i in page.theirs if names[i].endswith("blue0"))
    at = words.index("Play of the match")
    assert words[at + 1:at + 5] == ["round 6", names[red0], "won a 1v5", "won from 1%"]
    # The round they took from us, with the best chance we had of it, and no quiet ones.
    at = words.index("Rounds that mattered")
    assert words[at + 1:] == ["7", f"{names[blue0]} won a 1v5", "lost from 99%"]


def test_a_long_name_gives_way_to_what_somebody_did(monkeypatch):
    raw = scored(raw_match(("blue", (5, "red0", "blue0"), (30, "plant", "red0"), *(
        (40 + 4 * i, "blue4", f"red{i}") for i in range(4)), (62, "defuse", "blue4")),
        ("red", *wipe("blue"))))
    raw["players"]["all_players"][9]["name"] = "Wide " * 3 + "W"
    page = telling(raw)
    words = [w for w, _ in words_of(monkeypatch, lambda: render_view("rounds", page))]
    row = words[words.index("Rounds that mattered") + 2]
    assert re.fullmatch(r"Wide[Wide ]*… got 4 kills and defused", row)


def test_a_match_only_they_turned_has_no_play_of_ours(monkeypatch):
    stolen = ("blue", *((5 + i, f"red{i}", f"blue{i + 1}") for i in range(4)),
              *((60 + i, "blue0", f"red{i}") for i in range(5)))
    page = telling(scored(raw_match(("red", *wipe("blue")), stolen, ("blue", *wipe("red")))))
    words = [w for w, _ in words_of(monkeypatch, lambda: render_view("rounds", page))]
    assert "Play of the match" not in words and "lost from 99%" in words


def test_the_chance_to_win_shows_what_got_away_or_was_turned(monkeypatch):
    def percents(results):
        words = [w for w, _ in words_of(
            monkeypatch, lambda: render_view("rounds", telling(game(results))))]
        between = words[words.index("Chance to win the match") + 1:]
        return [w for w in between[:2] if w.endswith("%")]
    lost, turned = percents("r" * 10 + "b" * 13), percents("b" * 10 + "r" * 13)
    assert len(lost) == len(turned) == 1 and int(lost[0][:-1]) > 90 and int(turned[0][:-1]) < 10
    assert percents("r" * 13) == []                 # never in doubt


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
    assert page.art.splash is None and pictures(page)[0].width == real(NARROW)


def test_the_painting_and_the_portrait_are_on_the_card():
    page = telling(game("rrb"))
    with_art = pictures(page)[0].convert("RGB")
    without = pictures(telling(game("rrb"), art=False))[0].convert("RGB")
    corner = real((NARROW - 20, 40))
    near = [abs(a - b) for a, b in zip(without.getpixel(corner), Look.ground)]
    assert max(near) < 6 and with_art.getpixel(corner)[1] > without.getpixel(corner)[1] + 10
    assert with_art.getpixel(real((NARROW - 112, 120)))[0] > 150


def test_drawing_knows_nothing_of_discord_or_the_network():
    for module in (match_card, match_page, round_strip, highlights, card_art, canvas, win_chance):
        source = inspect.getsource(module)
        assert not re.search(r"^(import|from) (discord|database|valorant_client|replay_assets)",
                             source, re.M)
