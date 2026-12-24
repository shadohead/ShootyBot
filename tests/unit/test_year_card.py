"""The pictures of a year: everything fits, whoever they are and however much there is."""

import io

import pytest
import pytz
from PIL import Image

from canvas import real
from match_card import TALLEST, WIDTH
from tests.drawings import check_words, written
from tests.matches import FakeArt
from tests.replays import FakeAssets
from tests.years import Made
from year import Fact, Group, Pair, Person, Record, Squad, Title, Year, look_back
from year_card import (CROWD, player_art, player_in_words, render_player, render_squad, squad_art,
                       squad_in_words)

LONG = ("W" * 16, "WanderingMammoth", "W" * 7 + " " + "W" * 7, "Al")
AGENTS = ("Jett", "Omen", "Sova", "Viper", "Yoru", "Sage", "Raze", "Deadlock", "KAY/O")
TITLES = (Title("gun:New sheriff in town", "New sheriff in town", "12 Sheriff kills a match"),
          Title("bystander", "Innocent bystander", "saw 12 die a match", True))
FACTS = (Fact("multikills", "Most kills", "42 kills", "Fracture, Sep 28", (0,), "Jett"),
         Fact("clutch", "Biggest clutch", "1v5", "Fracture, round 24", (1,), "Omen"),
         Fact("second_wind", "Biggest comeback", "0-12", "won 25-23 on Fracture", map="Fracture"),
         Fact("kobe", "Biggest throw", "12-0", "lost 23-25 on Fracture", map="Fracture", tease=True),
         Fact("team:bedtime", "Past our bedtime", "12:58 am", "one more, Sep 28", map="Icebox"),
         Fact("team:traded", "Partner in crime", "1,210 matches", "1,095-1,115-10 together", (1,), "Sova"),
         Fact("soulmates", "Soulmates", "Classic", "65% of kills", gun="Classic"),
         Fact("back_pain", "Touch grass", "14 matches", "in one day, Sep 28", map="Bind", tease=True))
TIES = (Fact("trades", "Bodyguard", "1,147 avenged", "{0} for {1}", (0, 1)),
        Fact("wingman", "Personal assistant", "1,401 assists", "{0} for {1}", (1, 0)),
        Fact("soulmates", "Good together", "126-121-12", "{0} and {1}", (0, 1)),
        Fact("left_chat", "Better apart", "172-193-12", "{0} and {1}", (1, 0), tease=True))


def person(user, agents=4, facts=FACTS):
    return Person(user, AGENTS[user % 9], 1235, 24829, 22890, Record(608, 617, 10),
                  tuple(Group(agent, 310, Record(1, 2, 0), 1.0, 130.0) for agent in AGENTS[:agents]),
                  (Group("Fracture", 100, Record(60, 40, 0), 1.0, 130.0),), TITLES, facts)


def a_year(people, maps=12, ties=TIES, records=FACTS):
    squad = Squad(tuple(range(people)), 130, 1263, 25439, 115739, {}, tuple(
        Group(name, 100, Record(60, 40, 10), 1.0, 130.0) for name in ("Fracture", "Ascent", "Summit")[:maps] * 4)[:maps],
        Pair((0, 1), Record(600, 600, 10)), ties, records)
    return Year(2025, squad, {user: person(user) for user in range(people)})


def names(count, name):
    return dict.fromkeys(range(count), name)


def sizes(panels):
    return [Image.open(io.BytesIO(panel.picture)).size for panel in panels]


@pytest.mark.parametrize('people', [2, 3, 5, 7, 8, 9, 17])
def test_the_squads_pictures_fit_and_are_never_taller_than_discord_shows(monkeypatch, people):
    year = a_year(people)
    art = squad_art(year).fetch(FakeArt())
    called, drawn = {user: LONG[(user + people) % 4] for user in range(people)}, []
    check_words(monkeypatch, lambda: drawn.extend(render_squad(year, called, art)))
    assert all(wide == real(WIDTH) and tall <= real(TALLEST) for wide, tall in sizes(drawn))
    assert len(drawn) == 4 + -(-people // 8) == len(squad_in_words(year, called)) <= 10


@pytest.mark.parametrize('maps, ties, records', [(1, 0, 1), (2, 1, 2), (5, 2, 3), (7, 3, 7), (11, 4, 8)])
def test_however_little_there_is(monkeypatch, maps, ties, records):
    year = a_year(3, maps, TIES[:ties], FACTS[:records])
    art = squad_art(year).fetch(FakeArt())
    drawn = []
    check_words(monkeypatch, lambda: drawn.extend(render_squad(year, names(3, "Ming"), art)))
    assert max(tall for _, tall in sizes(drawn)) <= real(TALLEST)


@pytest.mark.parametrize('agents, facts', [(1, 1), (2, 3), (3, 5), (9, 8)])
def test_a_players_pictures_fit(monkeypatch, agents, facts):
    one = person(0, agents, FACTS[:facts])
    art = player_art(one).fetch(FakeArt())
    called, drawn = names(2, LONG[facts // 2 % 4]), []
    check_words(monkeypatch, lambda: drawn.extend(render_player(2025, one, called, art)))
    assert len(drawn) == 2 == len(player_in_words(2025, one, called))
    assert max(tall for _, tall in sizes(drawn)) <= real(TALLEST)


def test_it_can_be_drawn_without_any_art():
    """Neither paintings nor portraits, and not even a face or a gun."""
    class Nothing(FakeAssets):
        def agent_icon(self, name):
            return None
        map_splash = agent_portrait = weapon_icon = agent_icon
    year = a_year(CROWD + 1)
    assert len(render_squad(year, names(8, "Ming"), squad_art(year).fetch(Nothing()))) == 5
    assert len(render_player(2025, person(0), names(2, "Ming"), player_art(person(0)).fetch(Nothing()))) == 2


def test_nothing_is_cut_short_or_too_small_to_read(monkeypatch):
    year = a_year(5)
    seen = written(monkeypatch, lambda: render_squad(year, names(5, "Ming"), squad_art(year).fetch(FakeArt())))
    texts = [text.words for text in seen]
    assert not [words for words in texts if "…" in words]
    for wanted in ("2025", "130", "nights", "Records", "Biggest comeback", "won 25-23 on Fracture",
                   "1,210", "matches together", "Ming for Ming", "New sheriff in town"):
        assert wanted in texts, wanted
    assert min(text.size for text in seen) * 600 / WIDTH > 12        # as wide as on a computer


def test_a_real_one_with_every_day_in_it():
    made = Made({1: 'red0', 2: 'red1'}).evenings(2024, 45)
    year = look_back(2024, made.rows, made.replay, pytz.timezone('US/Pacific'))
    called = {1: "Nova", 2: "Mika"}
    drawn = render_squad(year, called, squad_art(year).fetch(FakeArt()))
    assert len(drawn) == 5
    words = "\n".join(squad_in_words(year, called))
    assert "2024: 15 nights, 45 matches" in words and "Nova and Mika: 45 matches together" in words
    words = "\n".join(player_in_words(2024, year.people[1], called))
    assert "Partner in crime: Mika, 45 matches, 30-15 together" in words
    assert "red0" not in words
