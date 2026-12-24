"""Where a match recap goes, and what comes after it."""

import asyncio
import logging
from typing import Any, Dict, List, Set

import discord

import match_recap
import rank_ups
import recap_work
import replay_posts
from channel_game import channel_games
from config import RECAP_ROUNDS
from database import database_manager
from match_squad import MIN_SQUAD, members_in
from utils import SEND_ERRORS, log_error, once
from valorant_client import valorant_client


def channels_for(guild: discord.Guild, members: List[Dict[str, Any]]) -> List[Any]:
    """The channels a recap belongs in, possibly none.

    Only channels for Valorant (``channel_game``): wherever two of the players are
    queued, else the one queue any of them is in, else the server's best.
    """
    queued = []     # how many of the players queue there, when it was last used, the channel
    for channel, context in channel_games.queues(guild):
        count = len({dm['member'].id for dm in members if dm['member'] in context.users})
        if count:
            queued.append((count, context.last_used(), channel))
    queued.sort(key=lambda entry: entry[:2], reverse=True)
    squads = [channel for count, _, channel in queued if count >= MIN_SQUAD]
    # Only one of the players may be queued: the rest joined without a click.
    return (squads or [channel for _, _, channel in queued[:1]]
            or channel_games.valorant_channels(guild)[:1])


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
    """Posts recaps, and in the background what follows them (``recap_work``)."""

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

    async def _ranks(self, messages: List[discord.Message], guild: discord.Guild,
                     recap: match_recap.Recap, untold: bool = False) -> None:
        await rank_ups.follow_up(messages, recap, untold)
        await asyncio.to_thread(recap_work.ranks_done, database_manager, recap.match_id, guild.id)

    async def resume(self) -> None:
        """Go on with what a restart cut short."""
        try:
            for owed in await asyncio.to_thread(recap_work.left, database_manager):
                self._in_background(self._go_on(owed))
        except Exception as e:
            log_error("going on with the last recaps", e)

    async def _go_on(self, owed: recap_work.Owed) -> None:
        try:
            guild, messages = self.bot.get_guild(owed.guild_id), []
            for channel_id, message_id in owed.messages if guild else ():
                channel = guild.get_channel(channel_id)
                try:
                    messages += [await channel.fetch_message(message_id)] if channel else []
                except (discord.NotFound, discord.Forbidden):
                    pass                    # it is gone, or out of reach by now
            if not messages:
                return
            if owed.rounds:
                self._in_background(self._rounds(messages, guild, owed.match_id))
            match = owed.promoted is not None and await valorant_client.get_match_details(owed.match_id)
            members = members_in(guild, match) if match else []
            if members:
                recap = await match_recap.build(match, members, self.bot)
                await self._ranks(messages, guild, recap, not owed.promoted.issuperset(recap.rank_ups))
        except Exception as e:
            log_error(f"going on with the recap of match {owed.match_id}", e)

    async def post(self, guild: discord.Guild, match: Dict[str, Any],
                   members: List[Dict[str, Any]]) -> bool:
        """Post a match in this server, if it has a channel for it. False when
        that failed in a way another try can mend."""
        channels = channels_for(guild, members)
        if not channels:
            logging.info(f"No channel for Valorant to post a recap in: {guild.name}")
            return True
        try:
            recap = await match_recap.build(match, members, self.bot)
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
        if recap.pending or RECAP_ROUNDS:
            try:
                await asyncio.to_thread(
                    recap_work.add, database_manager, recap.match_id, guild.id,
                    [(message.channel.id, message.id) for message in messages],
                    recap.rank_ups if recap.pending else None, RECAP_ROUNDS)
            except Exception as e:      # only a restart would have needed it
                log_error("saving what follows a recap", e)
        if recap.pending:
            self._in_background(self._ranks(messages, guild, recap))
        if RECAP_ROUNDS:
            self._in_background(self._rounds(messages, guild, recap.match_id))
        return True
