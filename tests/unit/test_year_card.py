"""The pictures of a year: everything fits, whoever they are and however much there is."""

import io

import pytest
import pytz
from PIL import Image

import year as year_module
from canvas import real
from match_card import TALLEST, WIDTH
from tests.drawings import check_words, written
from tests.matches import FakeArt
from tests.replays import FakeAssets
from tests.years import Made
from year import Fact, Fun, Group, Pair, Person, Record, Squad, Title, Year, look_back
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
        Fact("army", "Dynamic duo", "102 kills", "{0} and {1}", (1, 0)))
MOMENTS = (Fact("last_second", "Cutting it close", "0.01 s left", "on a defuse, Fracture", (0,), "Jett"),
           Fact("haunting", "Haunting", "121+ kills", "while already dead", (1,), "Omen"),
           Fact("far", "Eagle eye", "163 meters", "a kill from afar, Fracture", (0,), "Deadlock"),
           Fact("blink", "Blink & you miss it", "3 kills", "in 0.3 s, Fracture", (1,), "Yoru"),
           Fact("play", "Miracle", "6% odds", "won a 1v5, Fracture", (0,), "Viper"),
           Fact("damage", "Demolition day", "352 damage", "a round, Fracture", (1,), "Sage"),
           Fact("casts", "Button masher", "133 abilities", "used, Fracture", (0,), "Raze"),
           Fact("unarmoured", "Naked & unafraid", "12 kills", "without a shield, Fracture", (1,), "KAY/O"))
FUN = Fun(146_040_100, False, (
    Fact("complicated", "It's complicated", "11,326-11,431", "against Deadlock, at least", agent="Deadlock"),
    Fact("balanced", "The great debate", "14,591-13,898", "Phantom vs Vandal, at least", gun="Phantom"),
    Fact("commitment", "Variety pack", "27 agents", "but never Deadlock", agent="Deadlock"),
    Fact("ace", "Ace!", "130+ aces", "and everybody has one", map="Fracture"),
    Fact("reliable", "Favorite night", "Wednesday", "1,056 of 1,263 matches", map="Fracture"),
    Fact("team:robbed", "Somehow lost", "5v1", "to one Deadlock, Fracture", agent="Deadlock", tease=True),
    Fact("overtime", "Never enough", "126 overtimes", "102 won, 124 lost", map="Fracture"),
    Fact("headhunter", "Heads up", "111,031", "headshots, 20% of hits", gun="Sheriff")))
# What a player alone is teased with takes the place of one of those.
JOKES = (
    Fact("refund", "I want a refund", "11,054+", "full buys without a kill", agent="Jett", tease=True),
    Fact("vegan", "Went vegan", "17 rounds", "without a kill, Sep 28", agent="Omen", tease=True),
    Fact("chef", "Personal chef", "13 deaths", "to one Deadlock, Fracture", agent="Sova", tease=True),
    Fact("temu", "Temu Deadlock", "15 kills", "the real one had 34", agent="Deadlock", tease=True),
    Fact("beeping", "Didn't hear it beep", "118+ times", "blown up by the spike", agent="Jett", tease=True))


def person(user, agents=4, facts=FACTS, fun=FUN):
    return Person(user, AGENTS[user % 9], 1235, 24829, 22890, Record(608, 617, 10),
                  tuple(Group(agent, 310, Record(1, 2, 0), 1.0, 130.0) for agent in AGENTS[:agents]),
                  (Group("Fracture", 100, Record(60, 40, 0), 1.0, 130.0),), TITLES, facts, fun)


def a_year(people, maps=12, ties=TIES, records=FACTS, fun=FUN, moments=MOMENTS):
    squad = Squad(tuple(range(people)), 130, 1263, 25439, 115739, {}, tuple(
        Group(name, 100, Record(60, 40, 10), 1.0, 130.0) for name in ("Fracture", "Ascent", "Summit")[:maps] * 4)[:maps],
        Pair((0, 1), Record(600, 600, 10)), ties, records, moments[:people], fun)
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
    assert len(drawn) == 6 + -(-people // 8) == len(squad_in_words(year, called)) <= 10


def fun(*kept):
    return FUN._replace(facts=FUN.facts[slice(*kept)])


@pytest.mark.parametrize('maps, ties, records, some', [
    (1, 0, 1, None), (2, 1, 2, fun(1)), (5, 2, 3, fun(3)), (7, 3, 7, fun(-2, None)), (11, 4, 8, fun(2, None))])
def test_however_little_there_is(monkeypatch, maps, ties, records, some):
    year = a_year(3, maps, TIES[:ties], FACTS[:records], some, MOMENTS[:maps - 1])
    art = squad_art(year).fetch(FakeArt())
    drawn = []
    check_words(monkeypatch, lambda: drawn.extend(render_squad(year, names(3, "Ming"), art)))
    assert len(drawn) == 5 + bool(some) + (maps > 1) == len(squad_in_words(year, names(3, "Ming")))
    assert max(tall for _, tall in sizes(drawn)) <= real(TALLEST)


@pytest.mark.parametrize('agents, facts, some', [
    (1, 1, None), (2, 3, fun(1)), (3, 5, fun(5)), (9, 8, FUN), (4, 8, FUN._replace(facts=JOKES))])
def test_a_players_pictures_fit(monkeypatch, agents, facts, some):
    one = person(0, agents, FACTS[:facts], some)
    art = player_art(one).fetch(FakeArt())
    called, drawn = names(2, LONG[facts // 2 % 4]), []
    check_words(monkeypatch, lambda: drawn.extend(render_player(2025, one, called, art)))
    assert len(drawn) == 2 + bool(some) == len(player_in_words(2025, one, called))
    assert max(tall for _, tall in sizes(drawn)) <= real(TALLEST)


def test_it_can_be_drawn_without_any_art():
    """Neither paintings nor portraits, and not even a face or a gun."""
    class Nothing(FakeAssets):
        def agent_icon(self, name):
            return None
        map_splash = agent_portrait = weapon_icon = agent_icon
    year = a_year(CROWD + 1)
    assert len(render_squad(year, names(8, "Ming"), squad_art(year).fetch(Nothing()))) == 7
    assert len(render_player(2025, person(0), names(2, "Ming"), player_art(person(0)).fetch(Nothing()))) == 3


def test_nothing_is_cut_short_or_too_small_to_read(monkeypatch):
    year = a_year(5)
    seen = written(monkeypatch, lambda: render_squad(year, names(5, "Ming"), squad_art(year).fetch(FakeArt())))
    texts = [text.words for text in seen]
    assert not [words for words in texts if "…" in words]
    for wanted in ("2025", "130", "nights", "Records", "Biggest comeback", "won 25-23 on Fracture",
                   "1,210", "matches together", "Ming for Ming", "New sheriff in town", "Nobody asked, but",
                   "We spent at least", "146,040,100", "That's 50,358 Vandals", "to one Deadlock, Fracture",
                   "Moments of the year", "0.01 s left", "on a defuse, Fracture"):
        assert wanted in texts, wanted
    assert min(text.size for text in seen) * 600 / WIDTH > 12        # as wide as on a computer


@pytest.mark.parametrize('people, pages', [(8, 1), (9, 2), (16, 2), (17, 2), (30, 1)])
def test_everybodys_moment_is_shown_as_far_as_the_message_has_room(people, pages):
    moments = tuple(MOMENTS[k % 8]._replace(text=f"number {k}", users=(k,)) for k in range(min(people, 16)))
    year = a_year(people, moments=moments)
    year = year._replace(squad=year.squad._replace(moments=moments))
    words = squad_in_words(year, names(people, "Ming"))
    told = [page for page in words if page.startswith("Moments of the year")]
    assert len(told) == pages and len(words) <= 10
    assert sum(page.count("number ") for page in told) == min(len(moments), 8 * pages)
    assert len(render_squad(year, names(people, "Ming"), squad_art(year).fetch(FakeArt()))) == len(words)


def test_no_title_of_a_moment_is_cut_short(monkeypatch):
    """All of them, as it is up to the year which ones are told."""
    for k in range(0, len(year_module.MOMENTS), 8):
        some = tuple(Fact(one.key, one.title, "1", "once", (0,), "Jett") for one in year_module.MOMENTS[k:k + 8])
        year = a_year(8, moments=some)
        seen = written(monkeypatch, lambda: render_squad(year, names(8, "Ming"), squad_art(year).fetch(FakeArt())))
        cut = {one.title for one in some} - {text.words for text in seen}
        assert not cut


def test_a_real_one_with_every_day_in_it():
    made = Made({1: 'red0', 2: 'red1'}).evenings(2024, 45)
    year = look_back(2024, made.rows, made.replay, pytz.timezone('US/Pacific'))
    called = {1: "Nova", 2: "Mika"}
    drawn = render_squad(year, called, squad_art(year).fetch(FakeArt()))
    assert len(drawn) == 7
    words = "\n".join(squad_in_words(year, called))
    assert "2024: 15 nights, 45 matches" in words and "Nova and Mika: 45 matches together" in words
    assert "Nobody asked, but\nWe spent 5,400,000 credits. That's 1,862 Vandals.\nIt's complicated: " in words
    assert "\nFavorite night: " in words and "\n\nMoments" not in words and "\nMoments of the year\n" in words
    words = "\n".join(player_in_words(2024, year.people[1], called))
    assert "Partner in crime: Mika, 45 matches, 30-15 together" in words
    assert "\nSpent 2,700,000 credits. That's 931 Vandals.\n" in words
    assert "red0" not in words
