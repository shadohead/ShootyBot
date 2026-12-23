"""Keeps the saved match history complete: the newest games of everybody who is
followed, and the analysis of their past ones."""

import asyncio
import logging
from typing import List

from discord.ext import commands, tasks

from config import TRENDS_SYNC_INTERVAL_HOURS
from database import database_manager
from valorant_client import valorant_client

logger = logging.getLogger(__name__)

# Seconds between accounts in the background sync. One history request can
# cost several units of Henrik's per-minute quota (it bills its own background
# fetches from Riot), so the sweep is spread thin enough to never starve the
# match tracker.
_SYNC_SPACING_SECONDS = 45


class HistorySync(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        if TRENDS_SYNC_INTERVAL_HOURS > 0:
            self.sync_tracked_players.change_interval(hours=TRENDS_SYNC_INTERVAL_HOURS)
            self.sync_tracked_players.start()
            # Past games are analysed whenever nobody is playing.
            valorant_client.backfill.start(
                busy=lambda: not self.bot.is_ready() or self.bot.count_active_sessions() > 0)

    async def cog_unload(self) -> None:
        self.sync_tracked_players.cancel()
        valorant_client.backfill.stop()

    @tasks.loop(hours=3)
    async def sync_tracked_players(self) -> None:
        """Keep history flowing for everyone who has any.

        Henrik only holds matches that were requested while still in a
        player's recent list, so without this a week away from the bot
        would leave a hole in someone's deathmatch history.
        """
        try:
            accounts: List[dict] = database_manager.get_trend_tracked_accounts()
            for account in accounts:
                await valorant_client.sync_light_matches(account)
                await asyncio.sleep(_SYNC_SPACING_SECONDS)
        except Exception as e:
            logger.error(f"Error in trend background sync: {e}")

    @sync_tracked_players.before_loop
    async def _before_sync(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(HistorySync(bot))
