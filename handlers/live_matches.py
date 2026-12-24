"""Posts what is worth knowing about a map when a match on it starts.

``MAP_BRIEFS=0`` turns it off. A match is noticed by what the players' own
Discord shows (``live_game``). There is one message about it, which never pings:
the map's brief, or the question which map it is when Discord doesn't say. It is
taken away when the match's recap comes, or the next match, or when neither did
and the match must be over. Whatever would come late isn't posted at all.
"""

import asyncio
import time
from typing import Any, Dict, Iterable, List

import discord
from discord.ext import commands, tasks

import live_game
import live_store
import live_view
import map_brief
from channel_game import channel_games
from config import MAP_BRIEFS
from database import database_manager
from handlers.reaction_handler import wait_until_party_ready
from live_store import Live
from match_squad import MIN_SQUAD
from recap_posts import channels_for
from utils import SEND_ERRORS, log_error, once, parse_henrik_timestamp
from valorant_client import valorant_client

SETTLE_SECONDS = 5          # for the others' Discord to show the match too
ASK_SECONDS = 45            # agent select may not show the map yet, so wait before asking
SAME_MATCH_SECONDS = 600    # nobody is in a second match on the same map this soon
FETCH_SECONDS = 10          # for what isn't saved yet about a map
QUESTION_SECONDS = 180      # the first round is being played by then
MATCH_SECONDS = 5400        # no match takes this long, and not every one gets a recap


def _queues(guild: discord.Guild) -> List[Any]:
    """The open queues for Valorant. Nothing else here asks what a queue is for."""
    return [context for _, context in channel_games.queues(guild)]


def _around(member: discord.Member) -> List[discord.Member]:
    """The linked players in the same queue or voice channel. Blocking."""
    ids = set()
    for context in _queues(member.guild):
        queued = {user.id for user in context.users}
        if member.id in queued:
            ids |= queued
    if member.voice and member.voice.channel:
        ids.update(member.voice.channel.voice_states)
    # A queue holds whoever a reaction came with, whose presence is long out of date.
    people = map(member.guild.get_member, ids - {member.id})
    return [p for p in people if p and not p.bot and valorant_client.get_all_linked_accounts(p.id)]


class LiveMatches(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._maps: List[str] = []
        self._locks: Dict[int, asyncio.Lock] = {}       # by server

    async def cog_load(self) -> None:
        self._maps, _ = await asyncio.to_thread(live_store.maps, database_manager)
        self.tidy.start()

    async def cog_unload(self) -> None:
        self.tidy.cancel()

    def _lock(self, guild_id: int) -> asyncio.Lock:
        return self._locks.setdefault(guild_id, asyncio.Lock())

    # -----------------------------------------------------------------------
    # A match starts
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member) -> None:
        if not MAP_BRIEFS or after.bot or not live_game.just_started(before, after, self._maps):
            return
        try:
            await asyncio.sleep(SETTLE_SECONDS)
            match = live_game.read(after, self._maps)
            if match and not match.map_name:
                await asyncio.sleep(ASK_SECONDS)
            async with self._lock(after.guild.id):
                await self._started(after)
        except Exception as e:
            log_error("telling about a match that starts", e)

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        """A match may have started while the bot didn't look, as during a restart."""
        if not MAP_BRIEFS:
            return
        await wait_until_party_ready(self.bot)
        for member in [member for guild in self.bot.guilds for member in guild.members]:
            match = None if member.bot else live_game.read(member, self._maps)
            if match and match.rounds == 0:
                try:
                    async with self._lock(member.guild.id):
                        await self._started(member)
                except Exception as e:
                    log_error("telling about a match that started meanwhile", e)

    async def _started(self, member: discord.Member) -> None:
        match, guild = live_game.read(member, self._maps), member.guild
        if match is None or match.rounds or not await asyncio.to_thread(
                valorant_client.get_all_linked_accounts, member.id):
            return
        squad = live_game.squad(member, await asyncio.to_thread(_around, member), self._maps)
        if len(squad) < MIN_SQUAD:
            return
        ids = {m.id for m in squad}
        earlier = [live for live in await asyncio.to_thread(
            live_store.tonight, database_manager, guild.id) if live.players & ids]
        live = next((live for live in earlier if time.time() - live.began < SAME_MATCH_SECONDS
                     and (live.map_name == match.map_name or None in (live.map_name, match.map_name))),
                    None)
        if live is None:
            await self._take_away(earlier)
            channels = channels_for(guild, [{'member': m} for m in squad])
            if not channels:
                return
            live = await asyncio.to_thread(live_store.add, database_manager, guild.id,
                                           channels[0].id, match.map_name, ids)
            if not match.map_name:
                _, pool = await asyncio.to_thread(live_store.maps, database_manager)
                if pool:
                    await self._put(live, live_view.question(live, pool))
                return
        elif live.map_name or not match.map_name:
            return                      # it has been told about already
        live = live._replace(map_name=match.map_name)
        if any(match.map_name == other.map_name for other in earlier):
            await self._take_away([live])       # they have seen this one tonight
        else:
            await self._tell(live)

    # -----------------------------------------------------------------------
    # The message
    # -----------------------------------------------------------------------

    async def _tell(self, live: Live) -> bool:
        """Turn the message about a match into its map's brief, or post that. False
        when there is nothing to say about the map."""
        await asyncio.to_thread(live_store.save, database_manager, live)
        members = [m for m in map(self.bot.get_guild(live.guild_id).get_member, live.players) if m]
        try:
            try:
                await asyncio.wait_for(map_brief.warm([live.map_name]), FETCH_SECONDS)
            except asyncio.TimeoutError:
                pass                    # it goes out with what there is
            brief = await map_brief.build(live.map_name, members, self.bot)
        except Exception as e:
            log_error(f"making the brief of {live.map_name}", e)
            brief = None
        if brief is None:
            await self._take_away([live])
            return False
        try:
            await self._put(live, live_view.picture(brief))
        except SEND_ERRORS as e:
            log_error("sending a map's brief, so it goes out in words", e)
            await self._put(live, live_view.words(brief))
        return True

    async def _put(self, live: Live, content: Dict[str, Any]) -> None:
        """Post the message about a match, or change the one there is."""
        channel = self.bot.get_channel(live.channel_id)
        nobody = discord.AllowedMentions.none()
        if live.message_id:
            await channel.get_partial_message(live.message_id).edit(
                view=content['view'], attachments=content['files'], allowed_mentions=nobody)
            return
        message = await channel.send(**content, silent=True, allowed_mentions=nobody,
                                     nonce=once('live', live.id))
        await asyncio.to_thread(live_store.save, database_manager,
                                live._replace(message_id=message.id))

    async def _take_away(self, matches: Iterable[Live]) -> None:
        for live in matches:
            if not live.message_id:
                continue
            channel = self.bot.get_channel(live.channel_id)
            if channel is not None:
                try:
                    await channel.get_partial_message(live.message_id).delete()
                except (discord.NotFound, discord.Forbidden):
                    pass
                except SEND_ERRORS as e:
                    log_error("taking the message about a match away, which is tried again", e)
                    continue
            await asyncio.to_thread(live_store.save, database_manager, live._replace(message_id=None))

    def _late(self, guild: discord.Guild, live: Live) -> bool:
        """Whether the message about a match is of no use any more."""
        age = time.time() - live.began
        if live.map_name:
            return age > MATCH_SECONDS
        shown = (live_game.read(m, self._maps) for m in map(guild.get_member, live.players) if m)
        return age > QUESTION_SECONDS or any(match and match.rounds for match in shown)

    @tasks.loop(minutes=1)
    async def tidy(self) -> None:
        """Take away what neither a recap nor the next match did."""
        for guild in self.bot.guilds:
            try:
                async with self._lock(guild.id):
                    await self._take_away([live for live in await asyncio.to_thread(
                        live_store.posted, database_manager, guild.id) if self._late(guild, live)])
            except Exception as e:
                log_error("taking away what is said about matches that are over", e)

    @tidy.before_loop
    async def _connected(self) -> None:
        await self.bot.wait_until_ready()

    async def picked(self, interaction: discord.Interaction, live_id: int, map_name: str) -> None:
        """Somebody says which map it is."""
        await interaction.response.defer()
        async with self._lock(interaction.guild_id):
            live = next((live for live in await asyncio.to_thread(
                live_store.tonight, database_manager, interaction.guild_id) if live.id == live_id), None)
            if live and live.map_name:
                return                  # somebody else was faster
            late = live is None or self._late(interaction.guild, live)
            if live is None:
                await interaction.delete_original_response()
            elif late:
                await self._take_away([live])
            elif await self._tell(live._replace(map_name=map_name)):
                return
        await interaction.followup.send(
            "It's too late for that match." if late else f"Nothing to say about {map_name} yet.",
            ephemeral=True)

    # -----------------------------------------------------------------------
    # A match is over
    # -----------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_match_recap(self, guild: discord.Guild, match: Dict[str, Any],
                             players: Iterable[int]) -> None:
        """The recap of a match is there. By then they may be in the next one."""
        about, players = match['metadata'], set(players)
        started = parse_henrik_timestamp(about.get('game_start'))
        ended = started.timestamp() + about['game_length'] if started else time.time()
        async with self._lock(guild.id):
            await self._take_away(
                live for live in await asyncio.to_thread(live_store.tonight, database_manager, guild.id)
                if live.players & players and live.began < ended)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LiveMatches(bot))
