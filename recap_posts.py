"""Where a match recap goes, and what comes after it."""

import asyncio
import logging
import time
from typing import Any, Dict, List, Set, Tuple

import discord

import match_recap
import rank_ups
import replay_posts
from config import RECAP_ROUNDS
from context_manager import context_manager
from database import database_manager
from match_squad import MIN_SQUAD
from utils import SEND_ERRORS, log_error, once

# What makes a channel a Valorant channel: the game set in /shootysetup, or, when a
# server has none of those, a word in the channel's own name, best first.
GAME_NAMES = frozenset({'VALORANT', 'VALO', 'VAL'})
CHANNEL_WORDS = ('shooty', 'valorant')
# Queues stay open until someone ends them, so without a Valorant channel a
# recap only follows one that was used this recently.
QUEUE_HOURS = 24


def _valorant_channels(guild: discord.Guild) -> Tuple[List[Any], Set[int]]:
    """A server's Valorant channels, and the ids of those set to another game."""
    registered, other_games = [], set()
    for settings in database_manager.get_all_channel_settings():
        game = (settings.get('game_name') or '').strip().upper()
        if game in GAME_NAMES:
            channel = guild.get_channel(settings['channel_id'])
            if channel is not None:
                registered.append(channel)
        elif game:
            other_games.add(settings['channel_id'])
    named = [channel for word in CHANNEL_WORDS for channel in guild.text_channels
             if word in channel.name.lower() and channel.id not in other_games]
    return registered or named, other_games


def channels_for(guild: discord.Guild, members: List[Dict[str, Any]]) -> List[Any]:
    """The channels a recap belongs in, possibly none.

    Only a server's Valorant channels, when it has any. Otherwise wherever the
    players are queueing now: the queue with the most of them, but never one
    left open days ago or set to another game. Never an unrelated channel.
    """
    queued = []     # how many of the players queue there, when it was last used, the channel
    for channel, context in context_manager.open_queues(guild):
        count = len({dm['member'].id for dm in members if dm['member'] in context.users})
        if count:
            queued.append((count, context.last_used(), channel))
    queued.sort(key=lambda entry: entry[:2], reverse=True)

    valorant, other_games = _valorant_channels(guild)
    if valorant:
        ids = {channel.id for channel in valorant}
        queued = [entry for entry in queued if entry[2].id in ids]
        squads = [channel for count, _, channel in queued if count >= MIN_SQUAD]
        # Only one of the players may be queued: the rest joined without a click.
        return squads or [entry[2] for entry in queued[:1]] or valorant[:1]
    since = time.time() - QUEUE_HOURS * 3600
    return [channel for _, used, channel in queued
            if used >= since and channel.id not in other_games][:1]


async def _send(channel, recap: match_recap.Recap) -> discord.Message:
    """Post a recap in one channel, without its card where that can't be sent,
    for example without the right to attach files."""
    nonce = once('recap', recap.match_id, channel.id)
    try:
        return await channel.send(**recap.message(), nonce=nonce)
    except SEND_ERRORS as e:
        if not recap.card:
            raise
        log_error(f"sending a match card to {channel}, so it goes out in words", e)
        return await channel.send(**recap.in_words().message(), nonce=nonce)


class RecapPosts:
    """Posts recaps, and in the background what follows them."""

    def __init__(self, bot: discord.Client) -> None:
        self.bot = bot
        self._background_tasks: Set[asyncio.Task] = set()   # or they'd be garbage collected

    def _in_background(self, work) -> None:
        task = asyncio.create_task(work)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _rounds(self, messages: List[discord.Message], guild: discord.Guild,
                      match_id: str) -> None:
        """The rounds worth watching, and a thread with all of them. Making the
        videos takes a while, so the recap never waits for them."""
        try:
            await replay_posts.follow(messages, match_id, guild, self.bot)
        except Exception as e:
            log_error("posting a recap's rounds", e)

    async def post(self, guild: discord.Guild, match: Dict[str, Any],
                   members: List[Dict[str, Any]], game_number: int = 1) -> bool:
        """Post a match in this server, if it has a channel for it. False when
        that failed in a way another try can mend."""
        channels = channels_for(guild, members)
        if not channels:
            logging.info(f"No Valorant channel or queue in use for a recap in {guild.name}")
            return True
        try:
            recap = await match_recap.build(match, members, self.bot, game_number)
        except Exception as e:
            log_error("making a match recap", e)
            return False
        logging.info(f"Posting the recap of match {recap.match_id}: {len(recap.rank_ups)} "
                     f"rank-up(s), {len(recap.pending)} rank(s) not known yet")
        messages, mendable = [], False
        for channel in channels:
            try:
                messages.append(await _send(channel, recap))
            except Exception as e:      # doesn't cost the other channels theirs
                log_error(f"sending a match recap to {channel}", e)
                mendable = mendable or not isinstance(e, discord.Forbidden)
        if not messages:
            return not mendable
        if not recap.match_id:
            return True
        if recap.pending:
            self._in_background(rank_ups.follow_up(
                messages, recap.squad, recap.match_id, recap.rank_ups, recap.pending))
        if RECAP_ROUNDS:
            self._in_background(self._rounds(messages, guild, recap.match_id))
        return True
