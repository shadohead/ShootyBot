"""Who wins a face-off, against sums done by hand, and what is said about it."""

import inspect
import random
import re

import pytest

import faceoff
import faceoff_lines
from faceoff import STATS, bout, bouts, places, winner, wins
from faceoff_lines import EVEN, EVERYTHING, FITS, LINES, listed, verdict
from player_facts import MEASURES


def row(number=0, **over):
    """A game with round numbers in every column."""
    return {**dict(
        puuid="me", match_id=f"m{number}", rounds_played=20, score=4000, kills=20, deaths=10,
        assists=5, headshots=10, bodyshots=28, legshots=2, damage_made=3000, has_rich=1,
        kast_rounds=15, first_bloods=3, first_deaths=1, multikills_2k=3, multikills_3k=1,
        multikills_4k=1, multikills_5k=0, clutches_attempted={"1v1": 2, "1v3": 1},
        clutches_won={"1v1": 1}), **over}


def light(number=0, **over):
    """One whose rounds nobody has looked at."""
    known = {key: value for key, value in row(number).items() if not key.startswith("clutches")}
    return {**known, **dict.fromkeys(("kast_rounds", "first_bloods", "first_deaths", *(
        f"multikills_{n}k" for n in range(2, 6)))), "has_rich": 0, **over}


def texts(key, games, shared=True):
    found = bout(key, games, shared)
    return found and [side.text for side in found.sides]


@pytest.mark.parametrize("key, text, behind", [
    ("acs", "200", "in 40 rounds"), ("kd", "2.00", "40 kills,| 20 deaths"),
    ("adr", "150", "6,000 in| 40 rounds"), ("hs", "25.0%", "20 of 80| hits"),
    ("kast", "75%", "30 of 40| useful rounds"), ("duel", "75%", "6 first kills,| 2 first deaths"),
    ("multi", "10", "in| 40 rounds"), ("clutch", "2", "of| 6 chances"),
    ("assists", "10", "in| 2 games")])
def test_every_stat_over_the_same_games(key, text, behind):
    ours = [row(0), row(1)]
    found = bout(key, [ours, [row(0, puuid="you"), row(1, puuid="you")]], True)
    assert {(side.text, side.behind) for side in found.sides} == {(text, behind)}
    assert winner(found.values) is None


def test_over_games_of_their_own_nobody_wins_by_playing_more():
    often, seldom = [row(n) for n in range(40)], [row(n, assists=6) for n in range(4)]
    assert texts("assists", [often, seldom], False) == ["5.0", "6.0"]
    assert winner(bout("multi", [often, seldom], False).values) is None
    assert [side.behind for side in bout("clutch", [often, seldom], False).sides] == [
        "40 of| 120 chances", "4 of| 12 chances"]


def test_too_few_to_tell_is_left_out():
    few = row(headshots=9, bodyshots=0, legshots=0)
    assert texts("hs", [[row()], [few]]) is None
    assert texts("hs", [[row()], [few], [row()]]) == ["25.0%", "-", "25.0%"]
    assert texts("duel", [[row()], [row(first_bloods=1, first_deaths=1)]]) is None
    # Three chances to clutch are too few for a share, but can be counted.
    assert texts("clutch", [[row()], [row()]], False) is None
    assert texts("clutch", [[row()], [row(clutches_won={})]]) == ["1", "0"]
    # Nobody did it, so nobody is ahead.
    assert texts("clutch", [[row(clutches_won={})], [row(clutches_won={})]]) is None


def test_a_match_counts_for_everybody_or_for_nobody():
    ours, theirs = [row(0), row(1, kast_rounds=1)], [row(0), light(1)]
    assert texts("kast", [ours, theirs]) == ["75%", "75%"]
    assert texts("kast", [ours, theirs], False) == ["40%", "75%"]
    assert texts("kast", [[row()], [light()]]) is None
    assert texts("clutch", [[row()], [light()]]) is None
    assert texts("acs", [[row()], [light()]]) == ["200", "200"]


def test_what_looks_the_same_is_a_tie():
    games = [[row(score=4005)], [row(score=3991)]]          # 200.25 and 199.55
    assert texts("acs", games) == ["200", "200"] and winner(bout("acs", games, True).values) is None
    assert texts("kd", [[row(deaths=0)], [row(kills=19, deaths=1)]]) == ["20.00", "19.00"]


def test_places_and_wins():
    assert places([3, 5, None, 5, 0]) == [3, 1, 5, 1, 4]
    assert winner([3, 5, 5]) is None and winner([None, 0]) == 1 and winner([1, 2, 0]) == 1
    games = [[row(score=5000)], [row(kills=30, assists=9)], [row()]]
    assert wins(bouts(games, True), 3) == [1, 2, 0]


def test_every_stat_can_be_shown():
    assert list(STATS) == [found.stat.key for found in bouts([[row(), row(1)]] * 2, True)]
    for key, stat in STATS.items():
        assert stat.key == key and stat.label
        # How it is counted next to somebody is how it is counted everywhere else.
        assert stat.rate is MEASURES.get(stat.rate.key, stat.rate)
        assert LINES[key], key


# ---------------------------------------------------------------------------
# The last word
# ---------------------------------------------------------------------------

LONG = ("Bartholomew the Unusually Long 3rd", "Maximiliana von und zu Hohenstein")
PAIRS = {EVERYTHING: ((9, 0), (6, 3), (5, 4)), "acs": ((250, 180),), "kd": ((1.6, .7), (1.2, 1.1)),
         "adr": ((170, 120),), "hs": ((31.2, 12.0), (40.0, 30.0)), "kast": ((80, 50), (80, 70)),
         "duel": ((70, 30), (60, 55)), "multi": ((9, 2),), "clutch": ((3, 0), (3, 1)),
         "assists": ((12, 4),)}


@pytest.mark.parametrize("key", LINES)
def test_every_line_gets_its_turn_and_fits(key):
    for names in (("Robin", "Sami"), LONG):
        said = {verdict(key, names, values, str(seed)) for values in PAIRS[key] for seed in range(400)}
        assert all(len(line) <= FITS and "{" not in line for line in said)
        assert len(said) == len(LINES[key]) if names != LONG else len(said) > 1


def test_a_line_is_true_of_the_numbers():
    def said(key, values):
        return " / ".join({verdict(key, ("Robin", "Sami"), values, str(seed)) for seed in range(400)})
    assert "donor" in said("kd", (1.2, .9)) and "donor" not in said("kd", (1.4, 1.2))
    assert "nothing" in said("all", (4, 0)) and "nothing" not in said("all", (6, 2))
    assert "whisker" in said("all", (5, 4)) and "whisker" not in said("all", (7, 2))
    assert "Sami needs glasses" in said("hs", (30, 20)) and "Robin needs" not in said("hs", (30, 20))


def test_only_one_who_came_last_is_teased():
    names = ("Robin", "Sami", "Alexis")
    for values in ((9, 0, 0), (30.0, 20.0, None)):
        key = "all" if None not in values else "hs"
        for seed in range(200):
            line = verdict(key, names, values, str(seed))
            assert "Robin" in line and "Sami" not in line and "Alexis" not in line
    assert any("Alexis" in verdict("all", names, (5, 3, 1), str(seed)) for seed in range(50))
    # And there is more than one thing to say about whoever won.
    for key in LINES:
        assert len({verdict(key, names, (5, 1, 1), str(seed)) for seed in range(200)}) > 2, key


def test_a_tie_is_a_tie():
    assert {verdict("hs", ("Robin", "Sami"), (20, 20), str(seed)) for seed in range(99)} == set(EVEN)
    shared = verdict("all", ("Robin", "Sami", "Alexis"), (3, 1, 3), "x")
    assert shared.startswith("Robin and Alexis ")
    everybody = verdict("all", [f"{n} {LONG[0]}" for n in range(5)], (3, 3, 3, 3, 1), "x")
    assert everybody.count("…") == 4


def test_the_same_face_off_keeps_its_line():
    assert len({verdict("all", ("Robin", "Sami"), (5, 1), "m1") for _ in range(5)}) == 1
    assert listed(["A"]) == "A" and listed(["A", "B", "C"]) == "A, B and C"


def test_no_line_says_who_is_better():
    """It is about these games, and somebody can have a good night."""
    every = " ".join(line.text for lines in LINES.values() for line in lines).lower()
    assert not re.search(r"better player|best player|worse|more skill", every)


def test_the_maths_knows_nothing_of_discord_or_the_network():
    for module in (faceoff, faceoff_lines):
        assert not re.search(r"^(import|from) (discord|database|valorant_client|PIL)",
                             inspect.getsource(module), re.M)


def test_numbers_add_up_on_made_up_nights():
    rnd = random.Random(4)
    for _ in range(50):
        count, matches = rnd.randint(2, 5), rnd.randint(1, 6)
        games = [[row(n, score=rnd.randint(0, 9000), kills=rnd.randint(0, 40),
                      headshots=rnd.randint(0, 30)) for n in range(matches)] for _ in range(count)]
        found = bouts(games, True)
        assert sum(wins(found, count)) == sum(winner(one.values) is not None for one in found)
