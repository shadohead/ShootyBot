"""Posts everybody's year by itself: on the first of January, about the one that just ended."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, Optional

import discord
from discord.ext import commands, tasks

from database import database_manager
from recap_message import custom_ids
from recap_posts import channels_for
from trend_view import _timezone
from utils import SEND_ERRORS, log_error, once
from year_view import Choice, YearButton, post_year

NOON = 12                       # New Year's Eve still counts, and nobody is asleep any more
LATE = timedelta(days=7)        # after that, a year nobody could post is old news


def _opens(number: int) -> datetime:
    """When the year ``number`` can be posted."""
    return _timezone().localize(datetime(number + 1, 1, 1, NOON))


def due(now: datetime) -> Optional[int]:
    """The year to post, in the first days of the next one."""
    number = now.astimezone(_timezone()).year - 1
    return number if _opens(number) <= now < _opens(number) + LATE else None


def _channel(guild: discord.Guild) -> Any:
    """Where match recaps go. A queue that happens to be open can be for anything, so a
    server without a Valorant channel gets it where the last recap of a night went."""
    channels = channels_for(guild, [])
    if channels:
        return channels[0]
    nights = database_manager.get_night_recaps(guild.id)
    return guild.get_channel(nights[0]["channel_id"]) if nights else None


class YearRecaps(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.look.start()

    async def cog_unload(self) -> None:
        self.look.cancel()

    @tasks.loop(minutes=30)
    async def look(self) -> None:
        await self.check(datetime.now(timezone.utc))

    @look.before_loop
    async def _before_look(self) -> None:
        await self.bot.wait_until_ready()

    async def check(self, now: datetime) -> None:
        """Post the year in every server that is owed one. What fails is tried again the
        next time."""
        number = due(now)
        if number is None:
            return
        for guild in self.bot.guilds:
            try:
                await self._post(number, guild)
            except Exception as e:      # doesn't cost the other servers theirs
                log_error(f"posting the year in {guild.name}", e)

    async def _post(self, number: int, guild: discord.Guild) -> None:
        if guild.id in await asyncio.to_thread(database_manager.get_year_recaps, number):
            return
        channel = _channel(guild)
        if channel is None:
            return
        if await self._is_there(number, channel) or await post_year(
                partial(channel.send, nonce=once("year", number, guild.id)), number, guild):
            await asyncio.to_thread(database_manager.save_year_recap, guild.id, number)
            logging.info(f"{guild.name} has its {number}")

    async def _is_there(self, number: int, channel: Any) -> bool:
        """Whether it was posted before, and only the answer or the note of it was lost."""
        button = YearButton.id_of(Choice("mine", number))
        try:
            async for message in channel.history(after=_opens(number), limit=None):
                if message.author == self.bot.user and button in custom_ids(message):
                    return True
        except SEND_ERRORS as e:
            logging.info(f"Can't look for a year in {channel}: {e}")
        return False


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(YearRecaps(bot))
