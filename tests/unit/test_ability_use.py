"""The line about unused abilities: only for a habit, and only about a game that shows it."""

from types import SimpleNamespace

import pytest

import ability_use
from ability_use import low, rates


def spread(plain, games=10, by=.2):
    return {f'm{n}': plain + by * (-1) ** n for n in range(games)}


def test_games_where_it_is_not_known_do_not_count():
    rows = [{'match_id': 'a', 'extra': {'ability_casts': 40}, 'rounds_played': 20},
            {'match_id': 'b', 'extra': {}, 'rounds_played': 20},
            {'match_id': 'c', 'extra': {'ability_casts': 0}, 'rounds_played': 20},
            {'match_id': 'd', 'extra': {'ability_casts': 9}, 'rounds_played': 0}]
    assert rates(rows) == {'a': 2, 'c': 0}


def test_a_habit_is_said_about_a_game_that_shows_it():
    assert low(spread(1.5), 'm1', 2) == pytest.approx((1.3, 1.5, 10))
    assert low(spread(1.5), 'm0', 2) is None                # better than they usually do


@pytest.mark.parametrize('found, usual', [
    (spread(1.5, games=7), 2), (spread(1.8), 2), (spread(2.5), 2), (spread(1.6, by=1.5), 2), ({}, 2)])
def test_a_few_games_or_a_small_gap_or_luck_are_no_habit(found, usual):
    assert low(found, 'm1', usual) is None


def test_the_line_has_the_numbers_and_their_source(monkeypatch):
    games = [{'puuid': 'me', 'match_id': f'm{n}', 'agent': 'Omen' if n < 10 else 'Jett', 'has_rich': 1,
              'rounds_played': 20} for n in range(12)]
    saved = [{**game, 'extra': {'ability_casts': 26 + 8 * (n % 2 == 0)}} for n, game in enumerate(games)]
    for name, value in dict(
            tier=lambda puuids: 'mid', assets=SimpleNamespace(agent_id=lambda agent: agent.lower()),
            everyone=SimpleNamespace(casts=lambda tier: {'omen': 2.67} if tier == 'mid' else {}),
            database_manager=SimpleNamespace(get_player_match_stats=lambda *args: saved)).items():
        monkeypatch.setattr(ability_use, name, value)
    assert ability_use.line(['me'], games, games[1]) == (
        "-# **Omen's abilities:** 1.3 used a round, 1.5 over 10 games. Everyone at this rank uses 2.7, "
        "says vstats.gg.")
    assert ability_use.line(['me'], games, games[0]) is None
    assert ability_use.line(['me'], games, games[11]) is None           # nothing is known about Jett
