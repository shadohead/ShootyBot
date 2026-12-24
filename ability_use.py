"""Whether a player leaves abilities unused: one line for a review.

How many abilities get used in a round depends on the agent, and everybody's games
say how many are usual (``vstats``). In our games a player's number is much the same
from one game to the next, so it is a habit, and a dozen games are enough to see it.
It isn't known to win rounds: who lives longer uses more. So the line only says how
many they are, to somebody who is clearly below, about a game with even fewer.
"""

import math
from statistics import mean, stdev
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence

import coach
import trends
from database import database_manager
from map_brief import tier
from map_card import SOURCE
from player_facts import detailed
from replay_assets import assets
from vstats import everyone

MIN_GAMES = 8
LOW, SURE = .85, 3              # of what is usual, and standard errors below it


class Use(NamedTuple):
    """Abilities a round, on one agent."""
    here: float
    plain: float                # over all their games
    games: int


def rates(rows: Iterable[Dict[str, Any]]) -> Dict[str, float]:
    """By match, of the games where it is known."""
    return {row["match_id"]: row["extra"]["ability_casts"] / row["rounds_played"] for row in rows
            if row["extra"].get("ability_casts") is not None and row.get("rounds_played")}


def low(found: Dict[str, float], match_id: str, usual: float) -> Optional[Use]:
    """What to say about a match, if they clearly use less than ``usual``."""
    if len(found) < MIN_GAMES or match_id not in found:
        return None
    plain, error = mean(found.values()), stdev(found.values()) / math.sqrt(len(found))
    if plain > LOW * usual or usual - plain < SURE * error or found[match_id] > plain:
        return None
    return Use(found[match_id], plain, len(found))


def line(puuids: Sequence[str], games: List[Dict[str, Any]], game: Dict[str, Any]) -> Optional[str]:
    """About the abilities in ``game``, one of the ``games`` of a player. Blocking."""
    agent = str(game.get("agent") or "")
    usual = everyone.casts(tier(puuids)).get(assets.agent_id(agent) or "")
    if not usual:
        return None
    rows = [row for puuid in puuids for row in database_manager.get_player_match_stats(
        puuid, coach.MODE, trends.ANALYSED_GAMES)]
    use = low(rates(detailed([g for g in games if g.get("agent") == agent], rows)),
              game["match_id"], usual)
    return use and (
        f"-# **{agent}'s abilities:** {use.here:.1f} used a round, {use.plain:.1f} over {use.games} "
        f"games. Everyone at this rank uses {usual:.1f}, says {SOURCE}.")
