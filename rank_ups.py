"""Who ranked up with a match.

Henrik publishes everyone's rank history on its own, often minutes apart, and
a recap goes out as soon as the first of the squad has the match in theirs.
Whoever doesn't is asked about again, and joins the posted recap if the match
turns out to have promoted them.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

import discord

from match_squad import called
from utils import SEND_ERRORS, log_error
from valorant_client import get_player_rank, rank_emoji, valorant_client

FIELD = "⬆️ Rank up!"
RETRY_SECONDS = 60
RETRIES = 15
FIRST_RANKED_TIER = 3           # Iron 1; anything below is unrated or placements

Ranks = Dict[Any, Optional[str]]        # member id to the new rank, if known


def is_promotion(row: Dict[str, Any], before: Optional[Dict[str, Any]]) -> bool:
    """Whether the match of this row of a rank history promoted the player.

    ``before`` is the row of the match before it. Its tier decides, and coming
    out of placements is no promotion. Without both tiers, a gain of more RR
    than the player has now must have crossed into a new one.
    """
    change = row.get('rr_change')
    if change is None or change <= 0:
        return False
    tier, old = row.get('tier'), (before or {}).get('tier')
    if isinstance(tier, int) and isinstance(old, int):
        return FIRST_RANKED_TIER <= old < tier
    rr = row.get('rr')
    return rr is not None and rr - change < 0


def in_history(history: List[Dict[str, Any]], match_id: str) -> Optional[Tuple[bool, Optional[str]]]:
    """Whether a match promoted the player, and their rank after it. None when
    it isn't in their history, newest first, yet.

    Only the match's own row counts: the newest one, or the current rank, can
    be about an earlier match whose promotion was told already.
    """
    for row, before in zip(history, [*history[1:], None]):
        if row.get('match_id') == match_id:
            return is_promotion(row, before), row.get('tier_name')
    return None


async def _history(player: Dict[str, Any]) -> List[Dict[str, Any]]:
    account = player.get('account') or {}
    try:
        return await valorant_client.get_recent_competitive_updates(
            account.get('username'), account.get('tag'), puuid=account.get('puuid'),
            force_refresh=True) or []
    except Exception as e:
        log_error(f"looking up the rank of {player['member'].display_name}", e)
        return []


async def check(squad: List[Dict[str, Any]],
                match_id: Optional[str]) -> Tuple[Ranks, List[Dict[str, Any]]]:
    """Who of the squad ranked up with a match, and for whom that isn't known
    yet. Teammates without a linked account count too."""
    promoted: Ranks = {}
    pending = []
    askable = [dm for dm in squad if match_id and (dm.get('account') or {}).get('puuid')]
    for dm, history in zip(askable, await asyncio.gather(*map(_history, askable))):
        found = in_history(history, match_id)
        if found is None:
            pending.append(dm)
        elif found[0]:
            promoted[dm['member'].id] = found[1]
    return promoted, pending


def field(squad: List[Dict[str, Any]], promoted: Ranks) -> str:
    """Who ranked up, and from where to where."""
    lines = []
    for dm in squad:
        if dm['member'].id in promoted:
            # A match carries the rank from before it.
            before, after = get_player_rank(dm['player_data']), promoted[dm['member'].id]
            ranks = " → ".join(filter(None, (
                before, after and f"{rank_emoji(after)} **{after}**")))
            lines.append(f"**{called(dm)}**" + (f": {ranks}" if after else ""))
    return "\n".join(lines)


async def _show(message: discord.Message, text: str) -> None:
    """Put the rank-ups above everything else in a posted recap."""
    if not message.embeds:
        return
    embed = message.embeds[0]
    if embed.fields and embed.fields[0].name == FIELD:
        embed.set_field_at(0, name=FIELD, value=text, inline=False)
    else:
        embed.insert_field_at(0, name=FIELD, value=text, inline=False)
    await message.edit(embed=embed)


async def follow_up(messages: List[discord.Message], squad: List[Dict[str, Any]], match_id: str,
                    promoted: Ranks, pending: List[Dict[str, Any]]) -> None:
    """Ask again about whoever's history didn't have the match when the recap
    was posted, and add the rank-ups that turn up to it."""
    promoted = dict(promoted)
    try:
        for _ in range(RETRIES):
            await asyncio.sleep(RETRY_SECONDS)
            found, pending = await check(pending, match_id)
            if found:
                promoted.update(found)
                logging.info(f"{len(found)} late rank-up(s) for match {match_id}")
                for message in messages:
                    try:
                        await _show(message, field(squad, promoted))
                    except SEND_ERRORS as e:
                        log_error(f"adding rank-ups to a recap of match {match_id}", e)
            if not pending:
                return
        logging.info(f"Never learned the new rank of {len(pending)} player(s) for match {match_id}")
    except Exception as e:
        log_error(f"following up rank-ups for match {match_id}", e)
