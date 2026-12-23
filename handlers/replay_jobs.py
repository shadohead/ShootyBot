"""The background jobs behind the videos: finishing the threads of matches, and
making the videos of older ones."""

import asyncio
import logging

import discord
from discord.ext import commands, tasks

import config
from replay_filler import Filler
from replay_posts import finish, thread_deleted
from replay_studio import studio

logger = logging.getLogger(__name__)

_SETTLE_SECONDS = 60            # after connecting, before going back to older matches


class ReplayJobs(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.filler = Filler(self.bot)
        self.finish_threads.start()
        self.fill_library.start()

    async def cog_unload(self) -> None:
        self.finish_threads.cancel()
        self.fill_library.cancel()
        await studio.close()

    @tasks.loop(minutes=10)
    async def finish_threads(self) -> None:
        """Go on with what a restart or a lost connection cut short. Apart from
        the library, which can take hours to fill."""
        try:
            await finish(self.bot)
        except Exception as e:
            logger.error(f"Error finishing the threads of matches: {e}")

    @tasks.loop(minutes=20)
    async def fill_library(self) -> None:
        """Make the videos of older matches."""
        try:
            if config.REPLAY_VIDEOS_GB > 0:
                await self.filler.fill()
        except Exception as e:
            logger.error(f"Error making missing videos: {e}")

    @finish_threads.before_loop
    @fill_library.before_loop
    async def _settle(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(_SETTLE_SECONDS)

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) -> None:
        await thread_deleted(payload.thread_id, self.bot.get_channel(payload.parent_id))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ReplayJobs(bot))
