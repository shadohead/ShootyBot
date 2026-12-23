"""The numbers on a player's card, against sums done by hand and against luck."""

import inspect
import re

import pytest

import coach
import player_facts as facts
from player_facts import MEASURES, NOTABLE, RECENT, Record, Streaks
from tests.seasons import season


def row(number=0, **over):
    """A game with round numbers in every column."""
    return {**dict(
        puuid="me", match_id=f"m{number}", mode="competitive", map="Ascent", agent="Jett",
        team="red", won=1, rounds_played=20, score=4000, kills=20, deaths=10, assists=5,
        headshots=10, bodyshots=28, legshots=2, damage_made=3000, damage_received=2400,
        has_rich=1, kast_rounds=15, first_bloods=3, first_deaths=1, rounds_survived=10,
        multikills_2k=3, multikills_3k=1, multikills_4k=1, multikills_5k=0), **over}


def detail(number=0, puuid="me", **over):
    return {**dict(puuid=puuid, match_id=f"m{number}", clutches_attempted={"1v1": 2, "1v3": 1},
                   clutches_won={"1v1": 1}, weapon_kills={"Vandal": 12, "Ghost": 3},
                   extra={"plants": 2, "defuses": 1, "ninja_defuses": 0, "ability_casts": 50,
                          "longest_kill_distance": 4200, "fastest_kill_ms": 6100,
                          "most_expensive_death": 4900}), **over}


def value(key, games):
    return facts.standing(key, games).value


# ---------------------------------------------------------------------------
# One player
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key, expected, note", [
    ("win", 50, "1 won, 1 lost"),
    ("acs", 5000 / 30, "combat score a round"),             # and not (200 + 100) / 2
    ("kd", 25 / 25, "12.5 / 12.5 / 5.0 a game"),
    ("kda", 35 / 25, "12.5 / 12.5 / 5.0 a game"),
    ("adr", 3600 / 30, "130 taken a round"),
    ("hs", 100 * 11 / 50, "share of hits to the head"),
    ("kast", 100 * 18 / 30, "a kill, assist, survival or trade"),
    ("duel", 100 * 3 / 6, "3 first kills, 3 first deaths"),
    ("mk2", 100 * 6 / 30, "rounds with two kills or more"),
    ("surv", 100 * 11 / 30, "alive when the round ends"),
])
def test_a_stat_is_summed_over_games_of_any_length(key, expected, note):
    games = [row(0), row(1, won=0, rounds_played=10, score=1000, kills=5, deaths=15,
                         headshots=1, bodyshots=8, legshots=1, damage_made=600,
                         damage_received=1500, kast_rounds=3, first_bloods=0, first_deaths=2,
                         rounds_survived=1, multikills_2k=1, multikills_3k=0, multikills_4k=0)]
    found = facts.standing(key, games)
    assert found.value == pytest.approx(expected) and found.note == note
    assert found.games == 2 and found.usual is None and found.notable == 0


def test_what_was_not_measured_is_not_known():
    light = [row(n, has_rich=0, kast_rounds=None, first_bloods=None, first_deaths=None,
                 rounds_survived=None, multikills_2k=None, multikills_3k=None,
                 multikills_4k=None, multikills_5k=None) for n in range(3)]
    for key in ("kast", "duel", "mk2", "surv"):
        found = facts.standing(key, light)
        assert found.value is None and found.games == 0
        assert found.measure.text(found.value) == "-"
        # One analysed game counts alone, without the others as zeros.
        assert facts.standing(key, light + [row(9)]).value == value(key, [row(9)])
    assert value("kd", [row(deaths=0)]) is None and value("win", [row(won=None)]) is None


def test_a_game_without_a_death_counts_like_any_other():
    """It has no ratio of its own, and its kills used to be lost with it."""
    games = [row(n, kills=10, deaths=10, assists=5) for n in range(5)]
    games.append(row(5, map="Bind", kills=26, deaths=0, assists=4))
    for key, expected in (("kd", 76 / 50), ("kda", 105 / 50)):
        found = facts.standing(key, games)
        assert found.value == pytest.approx(expected) and found.games == 6
        place, = facts.ranking(facts.MEASURES[key], {"me": games})
        assert place.value == pytest.approx(expected) and place.games == 6
        assert facts.versus(key, [games, games]).values == pytest.approx((expected, expected))
        # Five of them have no ratio either, which is no place on the board.
        assert facts.ranking(facts.MEASURES[key], {"me": games[-1:] * 5}) == []
        assert value(key, games[-1:] * 5) is None
    assert [(g.name, g.kd) for g in facts.grouped("map", games) if g.name == "Bind"] == [("Bind", None)]


def test_lately_is_compared_with_the_same_usual_as_everywhere():
    games = season(80, seed=4)
    found = facts.standing("adr", games)

    def adr(rows):
        return sum(r["damage_made"] for r in rows) / sum(r["rounds_played"] for r in rows)
    assert found.value == pytest.approx(adr(games[-RECENT:]))
    assert found.usual == pytest.approx(adr(games))
    assert (found.spreads > 0) == (found.value > found.usual)
    longer = season(60, seed=9) + games                     # more than a hundred
    assert facts.standing("adr", longer).usual == pytest.approx(
        adr(longer[-coach.BASELINE_GAMES:]))
    coached = next(s for s in coach.standings(longer) if s.stat == "adr")
    assert (found.value, facts.standing("adr", longer).usual) == pytest.approx(
        (coached.recent, coached.usual.value))


@pytest.mark.parametrize("before, usual", [(coach.MIN_USUAL_GAMES - 1, False),
                                           (coach.MIN_USUAL_GAMES, True)])
def test_a_usual_needs_games_behind_it(before, usual):
    assert (facts.standing("acs", season(before + RECENT)).usual is not None) is usual


def test_better_and_worse_are_pointed_out_both_ways():
    before = season(100, seed=2)
    up = facts.standing("adr", before + season(RECENT, seed=3, first=100, more_damage=40))
    down = facts.standing("adr", before + season(RECENT, seed=3, first=100, more_damage=-40))
    assert (up.notable, down.notable) == (1, -1)


def test_luck_is_rarely_pointed_out():
    """Nothing about these players changes, so every mark is a false one."""
    marks = tried = 0
    for seed in range(60):
        games = season(120, seed=seed)
        for key in ("acs", "kd", "adr", "hs"):
            marks += facts.standing(key, games).notable != 0
            tried += 1
    assert marks / tried < .10, f"{marks} of {tried}"


def test_streaks_and_the_record():
    def games(results):
        return [row(n, won={"w": 1, "l": 0, "d": None}[r]) for n, r in enumerate(results)]
    assert facts.streaks(games("wwwllwl")) == Streaks(-1, 3, 2)
    assert facts.streaks(games("lwwdww")) == Streaks(2, 2, 1)       # a draw ends it
    assert facts.streaks(games("wwd")) == Streaks(0, 2, 0) and facts.streaks([]) == Streaks(0, 0, 0)
    drawn = facts.record(games("wwld"))
    assert drawn == Record(2, 1, 1) and str(drawn) == "2-1-1"
    assert drawn.rate == pytest.approx(200 / 3) and facts.record(games("d")).rate is None


def test_agents_and_maps_come_most_played_first():
    games = [row(0), row(1, map="Bind", agent="Sage", won=0, kills=5),
             row(2, map="Bind", agent="Sage", deaths=0), row(3, map=None)]
    bind, ascent = facts.grouped("map", games)
    assert (bind.name, bind.games, str(bind.record)) == ("Bind", 2, "1-1")
    assert bind.kd == pytest.approx(25 / 10) and bind.adr == pytest.approx(150)
    assert ascent.name == "Ascent" and ascent.games == 1       # the one without a map is no group
    assert [g.name for g in facts.grouped("agent", games)] == ["Jett", "Sage"]      # by name in a tie


# ---------------------------------------------------------------------------
# Guns, clutches and records
# ---------------------------------------------------------------------------

def test_guns_clutches_and_records_are_added_up():
    games = facts.detailed(
        [row(0), row(1), row(2, has_rich=0), row(3)],
        [detail(0), detail(1, weapon_kills={"Vandal": 1, "Phantom": 13}, extra={
            "plants": 1, "longest_kill_distance": 900, "fastest_kill_ms": 2500}),
         detail(2), detail(3, puuid="alt")])
    assert [g["match_id"] for g in games] == ["m0", "m1"]
    found = facts.arsenal(games)
    assert found.guns == [("Phantom", 13), ("Vandal", 13), ("Ghost", 3)]
    assert found.multikills == (6, 2, 2, 0) and found.rounds == 40
    assert found.clutches == ((2, 4), (0, 0), (0, 2), (0, 0), (0, 0))
    assert (found.plants, found.defuses, found.ninjas) == (3, 1, 0)
    assert (found.farthest, found.earliest, found.dearest) == (42, 2.5, 4900)
    assert found.abilities == pytest.approx(50 / 40)
    assert facts.arsenal([]) is None


def test_records_nobody_measured_are_not_known():
    found = facts.arsenal(facts.detailed([row()], [detail(extra=None, weapon_kills=None,
                                                          clutches_attempted=None)]))
    assert found.guns == [] and found.farthest is found.earliest is found.dearest is None
    assert found.abilities is None and sum(tried for _, tried in found.clutches) == 0


# ---------------------------------------------------------------------------
# Two players
# ---------------------------------------------------------------------------

def test_a_lead_has_to_be_more_than_luck():
    mine, theirs = season(100, seed=1), season(100, seed=2, puuid="you", more_damage=45)
    duel = facts.versus("adr", (mine, theirs))
    assert duel.winner == 1 and duel.lead < -NOTABLE
    assert facts.versus("adr", (theirs, mine)).winner == 0
    assert facts.versus("adr", (mine, mine)).winner is None
    few = facts.versus("adr", (mine, theirs[:facts.MIN_RECENT - 1]))
    assert few.values[1] is not None and few.lead is few.winner is None
    nobody = facts.versus("adr", (mine, []))
    assert nobody.values[1] is None and nobody.winner is None


def test_two_even_players_seldom_have_a_leader():
    called = sum(facts.versus(key, (season(100, seed=s), season(100, seed=s + 500))).winner
                 is not None for s in range(50) for key in ("acs", "kd", "hs"))
    assert called / 150 < .12


def test_games_on_the_same_team():
    mine = [row(0), row(1, won=0), row(2), row(3, won=None), row(4)]
    theirs = [row(0, puuid="you", score=100), row(1, puuid="you", won=0, score=9000),
              row(2, puuid="you", team="blue"), row(3, puuid="you", won=None),
              row(9, puuid="you")]
    shared = facts.together(mine, theirs)
    assert shared.record == Record(1, 1, 1) and shared.ahead == (1, 1)


# ---------------------------------------------------------------------------
# Everybody
# ---------------------------------------------------------------------------

def test_the_ranking():
    players = {"new": [row(n, kills=99) for n in range(facts.MIN_BOARD_GAMES - 1)],
               "good": [row(n, kills=30) for n in range(6)],
               "steady": [row(n, kills=1) for n in range(10)] + [row(n) for n in range(RECENT)]}
    first, second = facts.ranking(MEASURES["kd"], players)
    assert (first.who, first.value, first.games) == ("good", 3, 6)
    assert first.note == "30.0 / 10.0 / 5.0 a game in 6 games"
    # Only the last games count, and how many that is needs no mention.
    assert (second.who, second.value) == ("steady", 2)
    assert second.note == "20.0 / 10.0 / 5.0 a game"
    assert [p.note for p in facts.ranking(MEASURES["hs"], players)] == ["6 games", "20 games"]


def test_guns_are_ranked_by_kills_a_game():
    def player(kills, games):
        return facts.detailed([row(n) for n in range(games)],
                              [detail(n, weapon_kills={"Vandal": kills}) for n in range(games)])
    ranked = facts.ranking(facts.gun_measure("Vandal"), {"a": player(4, 20), "b": player(9, 5)})
    assert [(p.who, p.value, p.note) for p in ranked] == [
        ("b", 9, "45 kills in 5 games"), ("a", 4, "80 kills")]
    assert facts.ranking(facts.gun_measure("Ares"), {"a": player(4, 20)})[0].value == 0


def test_every_stat_can_be_shown_everywhere():
    games = facts.detailed(season(40),
                           [detail(n) for n in range(40)])
    for key, measure in MEASURES.items():
        assert key == measure.key and measure.label and len(measure.meaning) <= 40
        assert re.fullmatch(r"\d+(\.\d+)?%?", measure.text(value(key, games)))
        assert facts.versus(key, (games, games)).values[0] is not None
    assert set(facts.OVERVIEW + facts.VERSUS + facts.BOARD) == set(MEASURES)


def test_the_maths_knows_nothing_of_discord_or_the_network():
    source = inspect.getsource(facts)
    assert not re.search(r"^(import|from) (discord|database|valorant_client|PIL)", source, re.M)
