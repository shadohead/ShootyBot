"""``/shootytrends`` and ``/shootyinsights``: how a player's stats move over
time, and what goes with winning."""

import asyncio
from typing import List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import trends
from base_commands import BaseCommandCog
from config import TRENDS_SYNC_INTERVAL_HOURS
from database import database_manager
from insight_view import VIEWS, InsightState, build_insight_message
from trend_view import TrendState, build_trend_message
from valorant_client import valorant_client

# Seconds between accounts in the background sync. One history request can
# cost several units of Henrik's per-minute quota (it bills its own background
# fetches from Riot), so the sweep is spread thin enough to never starve the
# match tracker.
_SYNC_SPACING_SECONDS = 45

_MODE_CHOICES = (
    [app_commands.Choice(name="Competitive + Deathmatch + Team Deathmatch", value="practice"),
     app_commands.Choice(name="All modes", value="all")]
    + [app_commands.Choice(name=label, value=key) for key, label in trends.MODES.items()]
)


class TrendCommands(BaseCommandCog):
    """Stat trend charts and the background sync that feeds them."""

    async def cog_load(self) -> None:
        await super().cog_load()
        if TRENDS_SYNC_INTERVAL_HOURS > 0:
            self.sync_tracked_players.change_interval(hours=TRENDS_SYNC_INTERVAL_HOURS)
            self.sync_tracked_players.start()

    async def cog_unload(self) -> None:
        self.sync_tracked_players.cancel()
        await super().cog_unload()

    @commands.hybrid_command(
        name="shootytrends",
        description="Chart how a stat (headshot %, K/D, ACS...) is trending, per game mode"
    )
    @app_commands.describe(
        member="Whose trends to show (default: you)",
        stat="Stat to chart (default: headshot %)",
        mode="Game modes to include (default: competitive, deathmatch and team deathmatch)",
    )
    @app_commands.choices(
        stat=[app_commands.Choice(name=s.label, value=s.key) for s in trends.STATS.values()],
        mode=_MODE_CHOICES,
    )
    async def stat_trends(self, ctx: commands.Context,
                          member: Optional[discord.Member] = None,
                          stat: str = trends.DEFAULT_STAT,
                          mode: str = "practice") -> None:
        """Show an interactive stat trend chart."""
        try:
            await self.defer_if_slash(ctx)
            target = member or ctx.author
            stat_key = self._resolve_stat(stat)
            if stat_key is None:
                await self.send_error_embed(
                    ctx, "Unknown stat",
                    "Pick one of: " + ", ".join(f"`{key}`" for key in trends.STATS))
                return

            state = TrendState(target_id=target.id, stat=stat_key,
                               modes=self._resolve_modes(mode))
            view, files = await build_trend_message(state, ctx.guild, self.bot)
            await ctx.send(view=view, **({'files': files} if files else {}))
        except Exception as e:
            self.logger.error(f"Error in shootytrends command: {e}")
            await self.send_error_embed(ctx, "Error Building Trends", str(e))

    @commands.hybrid_command(
        name="shootyinsights",
        description="See what goes with winning: win factors, stat links, warm-up effect, map splits"
    )
    @app_commands.describe(
        member="Whose insights to show (default: you)",
        view="What to look at (default: what separates wins from losses)",
    )
    @app_commands.choices(
        view=[app_commands.Choice(name=label, value=key)
              for key, (label, _) in VIEWS.items()],
    )
    async def stat_insights(self, ctx: commands.Context,
                            member: Optional[discord.Member] = None,
                            view: str = "factors") -> None:
        """Show the interactive insights card."""
        try:
            await self.defer_if_slash(ctx)
            target = member or ctx.author
            view_key = self._resolve_view(view)
            if view_key is None:
                await self.send_error_embed(
                    ctx, "Unknown view",
                    "Pick one of: " + ", ".join(f"`{key}`" for key in VIEWS))
                return

            state = InsightState(target_id=target.id, view=view_key)
            layout, files = await build_insight_message(state, ctx.guild, self.bot)
            await ctx.send(view=layout, **({'files': files} if files else {}))
        except Exception as e:
            self.logger.error(f"Error in shootyinsights command: {e}")
            await self.send_error_embed(ctx, "Error Building Insights", str(e))

    @staticmethod
    def _resolve_view(value: str) -> Optional[str]:
        """Accept a view key or its label (prefix commands type free text)."""
        wanted = (value or '').strip().lower()
        for key, (label, _) in VIEWS.items():
            if wanted in (key, label.lower()):
                return key
        return None

    @staticmethod
    def _resolve_stat(value: str) -> Optional[str]:
        """Accept a stat key or its label (prefix commands type free text)."""
        wanted = (value or '').strip().lower()
        for stat in trends.STATS.values():
            if wanted in (stat.key, stat.label.lower()):
                return stat.key
        return None

    @staticmethod
    def _resolve_modes(value: str) -> tuple:
        wanted = (value or '').strip().lower()
        if wanted == 'all':
            return tuple(trends.MODES)
        mode = trends.normalize_mode(wanted)
        if mode in trends.MODES:
            return (mode,)
        return trends.DEFAULT_MODES

    @tasks.loop(hours=3)
    async def sync_tracked_players(self) -> None:
        """Keep history flowing for everyone who has used trends.

        Henrik only holds matches that were requested while still in a
        player's recent list, so without this a week away from the command
        would leave a hole in someone's deathmatch history.
        """
        try:
            accounts: List[dict] = database_manager.get_trend_tracked_accounts()
            for account in accounts:
                await valorant_client.sync_light_matches(account)
                await asyncio.sleep(_SYNC_SPACING_SECONDS)
        except Exception as e:
            self.logger.error(f"Error in trend background sync: {e}")

    @sync_tracked_players.before_loop
    async def _before_sync(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(TrendCommands(bot))
