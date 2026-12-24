"""Reads what ``records`` compares a match with: the saved games of everybody in
the server, and who won the rounds of the matches they played together.

The games come from the rows the stats pages use, which stay in memory. Rounds
are taken from the saved replays once and then remembered, because unpacking all
of them takes about a millisecond each.
"""

import asyncio
from functools import lru_cache
from typing import Dict, Iterable, Optional

import discord

import coach
import replay_store
from database import database_manager
from match_card import printable
from player_view import linked_members
from records import Broken, History, Rounds, broken, matches_together
from utils import log_error

SECONDS = 5                     # the most a recap waits for its records

Records = Dict[Optional[str], Broken]   # by PUUID, and the squad's under None


@lru_cache(maxsize=replay_store.MAX_REPLAYS)
def _winners(match_id: str) -> Rounds:
    return tuple(rnd["win"] for rnd in replay_store.load(database_manager, match_id)["rounds"])


def _rounds(match_ids: Iterable[str]) -> Dict[str, Rounds]:
    return {match_id: _winners(match_id)
            for match_id in replay_store.saved_ids(database_manager).intersection(match_ids)}


def look(match_id: str, team: str, guild: discord.Guild) -> Records:
    """The records that ``team`` broke in a match whose rows are stored. Blocking."""
    # An account two people linked is whose did it first.
    whose = {link["puuid"]: link["discord_id"] for link in reversed(
        database_manager.get_linked_accounts(list(database_manager.get_linked_puuids())))}
    games, names = {}, {}
    for who, puuids in linked_members(guild).items():
        theirs = [puuid for puuid in puuids if whose[puuid] == who]
        games[who] = coach.ranked_games(database_manager.get_trend_rows(theirs))
        names[who] = printable(guild.get_member(who).display_name) or "someone"
    rounds = _rounds(match.id for match in matches_together(games))
    puuids = {who: game["puuid"] for who, played in games.items() for game in played
              if game["match_id"] == match_id}
    return {None if who is None else puuids[who]: record
            for who, record in broken(match_id, team, History(games, names), rounds).items()}


async def records(match_id: Optional[str], team: str, guild: Optional[discord.Guild]) -> Records:
    """The same for a recap, which goes out without them when that takes long or
    goes wrong."""
    if not match_id or guild is None:
        return {}
    try:
        return await asyncio.wait_for(asyncio.to_thread(look, match_id, team, guild), SECONDS)
    except Exception as e:
        log_error("looking for the records a match broke", e)
        return {}
