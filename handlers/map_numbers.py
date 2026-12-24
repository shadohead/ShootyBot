"""Keeps what everybody's games say about the maps being played, a few files a day."""

import asyncio

from discord.ext import commands, tasks

import map_brief
from utils import log_error

_SETTLE_SECONDS = 120           # after connecting, when there is more important work


class MapNumbers(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.keep_fresh.start()

    async def cog_unload(self) -> None:
        self.keep_fresh.cancel()

    @tasks.loop(hours=24)
    async def keep_fresh(self) -> None:
        try:
            await map_brief.keep_fresh()
        except Exception as e:
            log_error("getting everybody's numbers for the maps", e)

    @keep_fresh.before_loop
    async def _settle(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(_SETTLE_SECONDS)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MapNumbers(bot))
