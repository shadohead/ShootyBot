"""The pictures of a face-off, from made-up games."""

import inspect
import re
from io import BytesIO

import pytest
from PIL import Image

import faceoff
import faceoff_card
from canvas import real
from card_art import Art
from faceoff_card import Card, Player, render
from faceoff_lines import verdict
from match_card import GOLD, TALLEST, WIDTH
from tests.drawings import check_words, words_of
from tests.matches import FakeArt
from tests.seasons import season

LONG = "Bartholomew the Unusually Long 3rd"
NAMES = ("Robin", "Sami", "Alexis", "Kim", "Noor")
LONGEST = (LONG, LONG[::-1], "W" * 32, "Mississippilandschaftsgärtnerin!", LONG)
AGENTS = ("Jett", "Omen", "Sova", "Sage", "Jett")


def games(count, length):
    joined = {"clutches_attempted": {"1v1": 3 * length}, "clutches_won": {"1v1": length}}
    return [[dict(row, **joined) for row in season(length, seed=seed, puuid=str(seed),
                                                   more_damage=20 * seed)] for seed in range(count)]


def card(count=2, stat="all", length=4, names=NAMES, shared=True):
    own = games(count, length)
    bouts = faceoff.bouts(own, shared) if stat == "all" else [faceoff.bout(stat, own, shared)]
    made = Card(tuple(Player(name, agent, "" if shared else f"{12345:,} games")
                      for name, agent, _ in zip(names, AGENTS, own)), tuple(bouts), stat == "all", "")
    return made._replace(verdict=verdict(stat, names[:count], made.values, "x"))


def art(kind=FakeArt):
    agents = set(AGENTS)
    return Art("Ascent", agents, agents).fetch(kind())


class NoPictures(FakeArt):
    def agent_icon(self, name):
        return None

    agent_portrait = map_splash = agent_icon


CARDS = {f"{count} in {stat}, {length} games": (count, stat, length)
         for count in range(2, 6) for stat in ("all", "hs", "duel", "adr") for length in (3, 400)}


@pytest.mark.parametrize("name", CARDS)
@pytest.mark.parametrize("names", [NAMES, LONGEST], ids=["short", "long"])
def test_no_words_overlap(monkeypatch, name, names):
    count, stat, length = CARDS[name]
    made, pictures = card(count, stat, length, names, shared=length < 10), art()
    check_words(monkeypatch, lambda: render(made, pictures))


@pytest.mark.parametrize("count", range(2, 6))
@pytest.mark.parametrize("stat", ["all", "hs"])
def test_it_is_drawn_without_any_art(count, stat):
    image = Image.open(BytesIO(render(card(count, stat), art(NoPictures))))
    assert image.format == "JPEG" and image.size == real((WIDTH, TALLEST))


def test_a_duel_has_the_score_and_every_stat(monkeypatch):
    made, pictures = card(), art()
    words = [word for word, _ in words_of(monkeypatch, lambda: render(made, pictures))]
    for value in made.values:
        assert str(value) in words
    for bout in made.bouts:
        assert bout.stat.label in words and all(side.text in words for side in bout.sides)
    assert {"Robin", "Sami", made.verdict} <= set(words)


def test_one_stat_is_huge_with_what_is_behind_it(monkeypatch):
    made, pictures = card(stat="hs"), art()
    boxes = dict(words_of(monkeypatch, lambda: render(made, pictures)))
    for side in made.bouts[0].sides:
        x0, y0, x1, y1 = boxes[side.text]
        assert y1 - y0 > 80 and x1 - x0 > 300
        assert re.fullmatch(r"\d+ of \d+ hits", side.behind.replace("|", ""))
        assert side.behind.replace("|", "") in boxes


def test_the_best_stand_highest(monkeypatch):
    made, pictures = card(5, "adr"), art()
    boxes = dict(words_of(monkeypatch, lambda: render(made, pictures)))
    found = faceoff.places(made.values)
    heights = [boxes[name][1] for _, name in sorted(zip(found, NAMES))]
    assert heights == sorted(heights) and len(set(heights)) == 5
    middle = (boxes[NAMES[found.index(1)]][0] + boxes[NAMES[found.index(1)]][2]) / 2
    assert abs(middle - WIDTH / 2) < 2


def test_stats_are_listed_as_shortly_as_possible():
    every = ["ACS", "K/D", "Damage", "KAST", "Assists", "Headshots", "Clutches"]
    assert faceoff_card._won(every, every) == ["Everything"]
    assert faceoff_card._won(every[:-1], every) == ["All but Clutches"]
    assert faceoff_card._won(every[:-2], every) == ["All but Headshots", "Clutches"]
    assert faceoff_card._won(every[:4], every) == every[:4] and faceoff_card._won([], every) == []


def test_a_long_name_is_cut_only_at_its_end(monkeypatch):
    made, pictures = card(4, names=(LONG, *NAMES[1:])), art()
    words = [word for word, _ in words_of(monkeypatch, lambda: render(made, pictures))]
    at = next(k for k, word in enumerate(words) if word.startswith("Bartholomew"))
    assert "…" not in words[at] and words[at + 1].endswith("…")
    assert LONG.startswith(" ".join(words[at:at + 2])[:-1].rstrip())


def crowns(picture):
    """How many pixels of the upper part are as gold as a crown."""
    image = Image.open(BytesIO(picture)).convert("RGB").crop(real((0, 0, 330, 90)))
    return sum(count for count, colour in image.getcolors(1 << 24)
               if all(abs(a - b) < 12 for a, b in zip(colour, GOLD)))


def test_nobody_has_a_crown_after_a_tie():
    made, own = card(stat="hs"), games(1, 4)
    tie = made._replace(bouts=(faceoff.bout("hs", own * 2, True),))
    ahead = made._replace(bouts=(faceoff.bout("hs", own + [[dict(
        row, headshots=0) for row in own[0]]], True),))
    pictures = art(NoPictures)
    assert crowns(render(ahead, pictures)) > 500 and crowns(render(tie, pictures)) == 0


def test_agents_look_at_each_other():
    """The one on the left to the right, whichever way they look in their portrait."""
    class Lopsided(FakeArt):
        def agent_portrait(self, name):
            face = Image.new("RGBA", (200, 400), (0, 0, 0, 0))
            looks_right = name.lower() in faceoff_card.LOOKS_RIGHT
            face.paste((255, 255, 255, 255), (100, 0, 200, 400) if looks_right else (0, 0, 100, 400))
            return face
    pictures = Art("Ascent", {"Jett", "Omen"}, {"Jett", "Omen"}).fetch(Lopsided())
    for agent in ("Jett", "Omen"):
        for right in (True, False):
            drawn = faceoff_card._figure(pictures, agent, (400, 400), 200, 0, 400, right).getchannel("A")
            left, _, far, _ = drawn.getbbox()
            assert ((left + far) / 2 > drawn.width / 2) == right


def test_drawing_knows_nothing_of_discord_or_the_network():
    assert not re.search(r"^(import|from) (discord|database|valorant_client|replay_assets)",
                         inspect.getsource(faceoff_card), re.M)
