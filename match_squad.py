"""Who of a match is ours: the linked players in a server, and the rest of
their team.

Each of them is a dict of ``member`` (a Discord member, or a stand-in),
``account`` (what is known of their Riot account, at least the PUUID) and
``player_data`` (their entry in the match).
"""

from typing import Any, Dict, Iterable, List, Optional

import discord

from channel_game import channel_games
from database import database_manager
from utils import plain
from valorant_client import valorant_client

MIN_SQUAD = 2       # so many linked players make a match worth a recap


class UnlinkedPlayer:
    """Stands in for a teammate without a linked account.

    ``id`` is the PUUID, a string, so it is never the id of a Discord member.
    """
    __slots__ = ('display_name', 'id')

    def __init__(self, player: Dict[str, Any]) -> None:
        self.display_name = player.get('name') or 'Unknown'
        self.id = player.get('puuid') or self.display_name


def _players(match: Dict[str, Any]) -> List[Dict[str, Any]]:
    return (match.get('players') or {}).get('all_players') or []


def members_in(guild: discord.Guild, match: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The members of this server who played the match with a linked account,
    in the order the match lists its players."""
    players = {p['puuid']: p for p in _players(match) if p.get('puuid')}
    found = []
    for account in database_manager.get_linked_accounts(list(players)):
        member = guild.get_member(account['discord_id'])
        if member is not None and not member.bot:
            found.append({'member': member, 'account': account,
                          'player_data': players[account['puuid']]})
    order = list(players)
    return sorted(found, key=lambda dm: order.index(dm['account']['puuid']))


def one_party(match: Dict[str, Any], puuids: Iterable[str]) -> bool:
    """Whether these players queued together, as far as the match says."""
    puuids = set(puuids)
    parties = {p.get('party_id') for p in _players(match) if p.get('puuid') in puuids}
    return len(parties) == 1 and all(parties)


def puuid_of(player: Dict[str, Any]) -> Optional[str]:
    return ((player.get('account') or {}).get('puuid')
            or (player.get('player_data') or {}).get('puuid'))


def teammates(match: Dict[str, Any], members: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Who else was on the members' team. Nobody if that team isn't known."""
    ours = {puuid_of(dm) for dm in members}
    team = next(filter(None, ((dm.get('player_data') or {}).get('team') for dm in members)), '')
    return [{'member': UnlinkedPlayer(p), 'account': {'puuid': p.get('puuid')}, 'player_data': p}
            for p in _players(match)
            if team and (p.get('team') or '').lower() == team.lower()
            and p.get('puuid') not in ours]


def someone_to_link(guild: Optional[discord.Guild], players: Iterable[int]) -> bool:
    """Whether somebody who is around these players, in their queue for Valorant or
    in voice with them, has no linked account. Strangers on the team are no reason
    to ask, and neither is somebody in voice who plays something else."""
    if guild is None:
        return False
    players, around = set(players), set()
    for _, context in channel_games.queues(guild):
        if any(user.id in players for user in context.users):
            around |= context.users
    for member in map(guild.get_member, players):
        if member and member.voice and member.voice.channel:
            around.update(other for other in member.voice.channel.members
                          if not valorant_client.is_playing_something_else(other))
    return any(not user.bot and not (database_manager.get_user(user.id) or {}).get('valorant_accounts')
               for user in around)


def called(player: Dict[str, Any]) -> str:
    """A player's name, safe to put in a message."""
    return plain(player['member'].display_name)
