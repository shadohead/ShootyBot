"""The pictures of a player, two players and the leaderboard, from made-up games."""

import inspect
import re
from io import BytesIO

import pytest
from PIL import Image

import match_card
from canvas import real
import player_card
import player_facts as facts
from player_card import Entry, Fighter, Gallery, Overview, Rank
from replay_chart import TONES
from tests.drawings import check_words, words_of
from tests.matches import FakeArt
from tests.seasons import season

LONG = "Bartholomew the Unusually Long 3rd"
RANKS = {"new": None, "usual": Rank("Gold 2", 48, 19, "Platinum 1"),
         "longest": Rank("Ascendant 3", 100, -30, "Ascendant 3"),
         "top": Rank("Radiant", 1012, 0, "Radiant"), "bare": Rank("Iron 1", None, None, None)}


def detail(game, **over):
    return {**dict(puuid=game["puuid"], match_id=game["match_id"],
                   clutches_attempted={"1v1": 3, "1v5": 1}, clutches_won={"1v1": 1},
                   weapon_kills={"Vandal": 9, "Phantom": 4, "Sheriff": 1, "Outlaw": 1, "Ghost": 1,
                                 "Classic": 1, "Ares": 1},
                   extra={"plants": 2, "ninja_defuses": 1, "defuses": 1, "ability_casts": 60,
                          "longest_kill_distance": 6200, "fastest_kill_ms": 1200,
                          "most_expensive_death": 11200}), **over}


def art(agents=("Jett", "Omen", "Sova", "Sage"), down=False):
    gallery = Gallery("Testmap", ["Jett"], agents, ["Vandal", "Phantom"],
                      ["Ascent", "Bind", "Haven"])
    return gallery if down else gallery.fetch(FakeArt())


def overview(games, rank=None, name="Robin", forms=False, down=False):
    recent = min(facts.RECENT, len(games))
    last = [(g, 7 * n if forms else None) for n, g in enumerate(games[-10:])]
    return player_card.render_overview(Overview(
        name, rank, "Jett", last, facts.streaks(games), recent, len(games) - recent,
        facts.overview(games)), art(down=down))


def places(games, name="Robin", down=False):
    return player_card.render_places(name, "Jett", len(games), facts.grouped("agent", games),
                                     facts.grouped("map", games), art(down=down))


def arsenal(games, name="Robin", awards=(), down=False, **over):
    details = facts.arsenal(facts.detailed(games, [detail(g, **over) for g in games]))
    return player_card.render_arsenal(name, "Jett", details, facts.streaks(games), len(games),
                                      1234, awards, art(down=down))


def versus(games, ranks=(None, None), names=("Robin", "Sami"), down=False):
    joined = [facts.detailed(own, map(detail, own)) for own in games]
    duels = [facts.versus(key, joined) for key in facts.VERSUS]
    fighters = [Fighter(name, "Jett", rank) for name, rank in zip(names, ranks)]
    return player_card.render_versus(fighters, duels, facts.together(*games), art(down=down))


def board(measure, players, names=(), down=False):
    places = facts.ranking(measure, players)
    entries = [Entry(place, name, "Jett") for place, name in
               zip(places, [*names, *map(str, players)])]
    average = sum(p.value for p in places) / len(places)
    return player_card.render_board(measure, entries, average, len(places), art(down=down))


GAMES = season(120, seed=3)
HARD = [dict(g, won=0, damage_made=20 * g["rounds_played"], headshots=0) for g in GAMES[-20:]]
AWARDS = [("Clutch gene", 12, "won a 1v3 in round 12"),
          ("Heavy hitter", 3, "212 damage a round, far more than anyone else in the match")]
PEOPLE = {n: season(25, seed=n, puuid=str(n)) for n in range(10)}

PICTURES = {
    "a hundred games": lambda **k: overview(GAMES, RANKS["usual"], forms=True, **k),
    "everything to work on": lambda **k: overview(GAMES[:-20] + HARD, RANKS["longest"], LONG, **k),
    "one game": lambda **k: overview(GAMES[:1], **k),
    "not analysed": lambda **k: overview(season(7, analysed=False), RANKS["bare"], **k),
    "the top": lambda **k: overview(GAMES, RANKS["top"], **k),
    "agents and maps": lambda **k: places(GAMES, LONG, **k),
    "a draw": lambda **k: places([dict(GAMES[0], won=None, deaths=0)], **k),
    "guns": lambda **k: arsenal(GAMES, LONG, AWARDS, **k),
    "no guns at all": lambda **k: arsenal(GAMES[:1], weapon_kills={}, clutches_attempted={},
                                          clutches_won={}, extra={}, **k),
    "two players": lambda **k: versus((GAMES, season(110, seed=8, more_damage=40)),
                                      (RANKS["longest"], RANKS["top"]), (LONG, LONG[::-1]), **k),
    "nothing in common": lambda **k: versus((GAMES[:3], season(3, seed=1, puuid="you", first=300)),
                                            **k),
    "ten players": lambda **k: board(facts.MEASURES["kda"], PEOPLE, (LONG,), **k),
    "one player": lambda **k: board(facts.MEASURES["acs"], {"Robin": GAMES}, **k),
    "a gun": lambda **k: board(facts.gun_measure("Vandal"), {
        who: facts.detailed(own, [detail(g, weapon_kills={"Vandal": who}) for g in own[:12]])
        for who, own in PEOPLE.items()}, **k),
}


@pytest.mark.parametrize("name", PICTURES)
@pytest.mark.parametrize("down", [False, True])
def test_every_player_can_be_drawn(name, down):
    data = PICTURES[name](down=down).getvalue()
    image = Image.open(BytesIO(data))
    assert image.width == real(match_card.WIDTH) and real(300) < image.height < real(2600)
    assert image.format == "JPEG" and len(data) < 900_000


@pytest.mark.parametrize("name", PICTURES)
def test_no_words_overlap_or_leave_the_picture(monkeypatch, name):
    check_words(monkeypatch, PICTURES[name])


def said(monkeypatch, draw):
    return [words for words, _ in words_of(monkeypatch, draw)]


def test_what_went_down_is_said_as_openly_as_what_went_up(monkeypatch):
    before = GAMES[:-21] + [dict(GAMES[-21], won=None)]     # a draw, so the streak is known
    down = said(monkeypatch, lambda: overview(before + HARD))
    assert down.count("to work on") >= 2 and "20 losses in a row" in down
    high = [dict(g, won=1, damage_made=300 * g["rounds_played"]) for g in GAMES[-20:]]
    up = said(monkeypatch, lambda: overview(before + high))
    assert up.count("up") >= 2 and "20 wins in a row" in up


def test_the_track_marks_where_a_stat_is():
    def tones(games):
        picture = Image.open(overview(games)).convert("RGB")
        left, right = player_card.TRACK
        track = picture.crop((real(left), real(700), real(right), picture.height))

        def near(tone):
            return sum(max(abs(a - b) for a, b in zip(p, TONES[tone])) < 12
                       for p in track.getdata())
        return near("good"), near("bad")
    good, bad = tones(GAMES[:-20] + HARD)
    assert bad > 700 and good < 100


def test_too_few_games_are_no_comparison(monkeypatch):
    words = said(monkeypatch, lambda: overview(GAMES[:7]))
    assert "from 7 games" in words
    assert not {"usual", "better", "worse"} & set(words)
    light = said(monkeypatch, lambda: overview(season(7, analysed=False)))
    assert light.count("not known yet") == 4 and light.count("-") == 4
    assert "None" not in " ".join(words + light)
    # Scoreboards go further back than the round analysis does.
    older = [dict(g, has_rich=0) for g in GAMES[:100]] + GAMES[100:]
    assert said(monkeypatch, lambda: overview(older)).count("no usual yet") == 4


def test_every_stat_comes_with_what_it_means(monkeypatch):
    words = said(monkeypatch, PICTURES["two players"])
    for key in facts.VERSUS:
        measure = facts.MEASURES[key]
        assert measure.label in words and measure.meaning in words
    assert "damage" in " ".join(said(monkeypatch, PICTURES["a hundred games"])).lower()


def test_who_leads():
    def duels(*winners):
        lead = {0: 9, 1: -9, None: .1, "?": None}
        return [facts.Duel(facts.MEASURES["kd"], (1, 1), lead[w]) for w in winners]
    names = ("Robin", "Sami")
    assert player_card.verdict(names, duels(0, 0, 1, None)) == "Robin leads 2 to 1, 1 too close to call"
    assert player_card.verdict(names, duels(1, "?")) == "Sami leads 1 to 0"
    assert player_card.verdict(names, duels(0, 1)) == "Even: 1 each"
    assert player_card.verdict(names, duels(None, None)) == "Too close to call"


def test_ranks_look_different():
    badges = [player_card.rank_badge(tier, 60).tobytes() for tier in
              ("Gold 1", "Gold 2", "Gold 3", "Silver 1", "Radiant", "Something new")]
    assert len(set(badges)) == len(badges)


def test_drawing_knows_nothing_of_discord_or_the_network():
    source = inspect.getsource(player_card)
    assert not re.search(r"^(import|from) (discord|database|valorant_client|replay_assets)",
                         source, re.M)
