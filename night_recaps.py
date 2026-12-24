"""Posts the recap of a night by itself, once play is over.

Nobody ends a queue, so nothing says when a night is over. It is when nobody
who played has the game open, and either they all left voice a little while ago
or nothing happened for a good while. That never ends a queue or takes anyone
out of it: if they go on playing, a new recap takes the old one's place.
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Dict, Iterable, List, NamedTuple, Set

import discord

from database import database_manager
from night_reel import Reels
from recap_posts import channels_for
from session_view import ask_briefly, nights, post_night
from sessions import GAP, Played
from utils import SEND_ERRORS, log_error, once
from valorant_client import valorant_client

MIN_MATCHES = 2                         # one match has a recap of its own
LEFT = timedelta(minutes=15)            # after the last match, once voice is empty
QUIET = timedelta(minutes=90)           # when nobody was seen to leave
LONGEST = timedelta(hours=3)            # even if somebody has the game open all this time
LATE = timedelta(hours=12)              # a recap nobody could post by then isn't news
TRIES = 3


class _Going(NamedTuple):
    """A night without a recap, or with more matches than its recap has."""
    night: Played
    tries: int = 0


class NightRecaps:
    def __init__(self, bot: discord.Client) -> None:
        self.bot = bot
        self._going: Dict[int, List[_Going]] = {}       # by server, until a match is found
        self._in_voice: Dict[int, float] = {}           # when somebody was last seen there
        self._locks: Dict[int, asyncio.Lock] = {}
        self._reels = Reels(bot)
        self._resumed: Set[int] = set()                 # the servers whose reels were looked after

    def _lock(self, guild: discord.Guild) -> asyncio.Lock:
        return self._locks.setdefault(guild.id, asyncio.Lock())

    def match_found(self, guild: discord.Guild) -> None:
        """Look again what is owed a recap, the next time."""
        self._going.pop(guild.id, None)

    @staticmethod
    def _owed(guild: discord.Guild) -> List[Played]:
        """Blocking. Only nights with a match that had a recap here itself: others
        were played without a queue, or before there were any."""
        since = datetime.now(timezone.utc) - LATE
        seen = database_manager.get_posted_recaps(since - GAP).get(guild.id, {})
        done = {recap['last_match_id'] for recap in database_manager.get_night_recaps(guild.id)}
        return [night for night in nights(guild)
                if night.end > since and len(night.matches) >= MIN_MATCHES
                and night.last not in done and not seen.keys().isdisjoint(night.matches)]

    async def check(self, guild: discord.Guild) -> None:
        """Post the recap of every night that is over by now."""
        if guild.id not in self._resumed:
            self._resumed.add(guild.id)
            self._reels.resume(guild, datetime.now(timezone.utc) - LATE)
        async with self._lock(guild):
            if guild.id not in self._going:
                self._going[guild.id] = [
                    _Going(night) for night in await asyncio.to_thread(self._owed, guild)]
            waiting = []
            for going in self._going[guild.id]:
                if not self._is_over(going.night, guild):
                    waiting.append(going)
                elif not await self._post(going.night, guild) and going.tries + 1 < TRIES:
                    waiting.append(going._replace(tries=going.tries + 1))
            self._going[guild.id] = waiting

    def _is_over(self, night: Played, guild: discord.Guild) -> bool:
        members = [m for m in map(guild.get_member, night.players) if m]
        now, passed = time.time(), datetime.now(timezone.utc) - night.end
        talking = [m.id for m in members if m.voice and m.voice.channel]
        self._in_voice.update(dict.fromkeys(talking, now))
        if passed >= LONGEST:
            return True
        if any(valorant_client.is_playing_valorant(m) for m in members):
            return False
        # Somebody who never was in voice says nothing by not being there.
        started = night.start.timestamp()
        left = not talking and any(self._in_voice.get(m.id, 0) > started for m in members)
        return passed >= (LEFT if left else QUIET)

    async def _post(self, night: Played, guild: discord.Guild) -> bool:
        """Post a night's recap where its matches' recaps went. False when that
        failed in a way another try can mend."""
        squad = [{'member': m} for m in map(guild.get_member, night.players) if m]
        channels = channels_for(guild, squad)
        if not channels:
            logging.info(f"No Valorant channel or queue in use for a night in {guild.name}")
            return True
        sent, mendable = [], False
        for channel in channels:
            try:
                sent.append(await self._send(night, guild, channel.id, partial(
                    channel.send, nonce=once('night', night.last, channel.id))))
            except Exception as e:      # doesn't cost the other channels theirs
                log_error(f"posting a night's recap in {channel}", e)
                mendable = mendable or not isinstance(e, discord.Forbidden)
        self._reels.follow(guild, night, sent)
        return bool(sent) or not mendable

    async def _send(self, night: Played, guild: discord.Guild, channel_id: int, send
                    ) -> discord.Message:
        """Post it, and take away the one from before they went on playing."""
        message = await post_night(send, night.last, guild, self.bot)
        logging.info(f"Posted the recap of a night with {len(night.matches)} matches")
        earlier = [recap for recap in await asyncio.to_thread(
            database_manager.get_night_recaps, guild.id)
            if recap['channel_id'] == channel_id and recap['last_match_id'] in night.matches]
        await asyncio.to_thread(database_manager.save_night_recap, guild.id, channel_id,
                                message.id, night.last)
        channel = self.bot.get_channel(channel_id)
        for recap in earlier:
            try:
                await channel.get_partial_message(recap['message_id']).delete()
            except (AttributeError, *SEND_ERRORS) as e:
                logging.info(f"An outdated recap stays: {e}")
        return message

    async def finish(self, guild: discord.Guild, channel, users: Iterable[int], send) -> bool:
        """Somebody ended a queue with these ``users`` in it, so don't wait any
        longer. Returns whether a recap was posted."""
        users, since = set(users), datetime.now(timezone.utc) - GAP
        await ask_briefly(users, since)
        async with self._lock(guild):
            every = await asyncio.to_thread(nights, guild)
            done = {recap['last_match_id'] for recap in await asyncio.to_thread(
                database_manager.get_night_recaps, guild.id)}
            night = next((n for n in every if n.last_start > since and users & set(n.players)), None)
            if (night is None or len(night.matches) < MIN_MATCHES or night.last in done):
                return False
            self._reels.follow(guild, night, [await self._send(night, guild, channel.id, send)])
            self.match_found(guild)
            return True
