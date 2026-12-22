"""``/shootytrends``, ``/shootyinsights`` and ``/shootystack``: how a player's
stats move over time, what goes with winning, and how a stack does together.
Also runs the background jobs that keep the history behind them complete."""

import asyncio
from typing import List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import trends
from base_commands import BaseCommandCog
from config import TRENDS_SYNC_INTERVAL_HOURS
from context_manager import context_manager
from database import database_manager
from insight_view import VIEWS, InsightState, build_insight_message
from stack_view import VIEWS as STACK_VIEWS, StackState, build_stack_message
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
            # Past games are analysed whenever nobody is playing.
            valorant_client.backfill.start(
                busy=lambda: not self.bot.is_ready() or self.bot.count_active_sessions() > 0)

    async def cog_unload(self) -> None:
        self.sync_tracked_players.cancel()
        valorant_client.backfill.stop()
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

    @commands.hybrid_command(
        name="shootystack",
        description="How your stack does together: stack sizes, pairs, who swings results"
    )
    @app_commands.describe(
        player1="First stack member (default: this channel's queue plus you)",
        player2="Second stack member",
        player3="Third stack member",
        player4="Fourth stack member",
        player5="Fifth stack member",
        view="What to look at (default: win rate by stack size)",
    )
    @app_commands.choices(
        view=[app_commands.Choice(name=label, value=key)
              for key, (label, _) in STACK_VIEWS.items()],
    )
    async def stat_stack(self, ctx: commands.Context,
                         player1: Optional[discord.Member] = None,
                         player2: Optional[discord.Member] = None,
                         player3: Optional[discord.Member] = None,
                         player4: Optional[discord.Member] = None,
                         player5: Optional[discord.Member] = None,
                         view: str = "together") -> None:
        """Show the interactive stack insights card."""
        try:
            view_key = self._resolve_stack_view(view)
            if view_key is None:
                await self.defer_if_slash(ctx)
                await self.send_error_embed(
                    ctx, "Unknown view",
                    "Pick one of: " + ", ".join(f"`{key}`" for key in STACK_VIEWS))
                return

            member_ids = self._resolve_stack_members(
                ctx, [player1, player2, player3, player4, player5])
            if len(member_ids) < 2:
                hint = ("Name 2 to 5 players to analyse as a stack, for example "
                        "`/shootystack @player1 @player2` - or queue up with "
                        "`/st` first and run it with no names.")
                interaction = getattr(ctx, 'interaction', None)
                if interaction is not None and not interaction.response.is_done():
                    await interaction.response.send_message(hint, ephemeral=True)
                else:
                    await ctx.send(hint)
                return

            await self.defer_if_slash(ctx)
            stack_id = database_manager.get_or_create_stack_id(member_ids)
            state = StackState(stack_id=stack_id, view=view_key)
            layout, files = await build_stack_message(state, ctx.guild, self.bot)
            await ctx.send(view=layout, **({'files': files} if files else {}))
        except Exception as e:
            self.logger.error(f"Error in shootystack command: {e}")
            await self.send_error_embed(ctx, "Error Building Stack Insights", str(e))

    @staticmethod
    def _resolve_stack_members(ctx: commands.Context, players: list) -> List[int]:
        """The stack to analyse: the named players, or this channel's queue.

        One named player means "me and them". With nobody named, the stack
        is whoever is queued in this channel's current session plus the
        author, capped at five (the author is always kept).
        """
        member_ids: List[int] = []
        for player in players:
            if player is not None and player.id not in member_ids:
                member_ids.append(player.id)
        if len(member_ids) == 1 and member_ids[0] != ctx.author.id:
            member_ids.insert(0, ctx.author.id)
        if len(member_ids) >= 2:
            return member_ids[:5]

        channel = getattr(ctx, 'channel', None)
        if channel is not None:
            context = context_manager.get_context(channel.id)
            queued = context.bot_soloq_user_set.union(context.bot_fullstack_user_set)
            for user in sorted(queued, key=lambda u: u.id):
                if not getattr(user, 'bot', False) and user.id not in member_ids:
                    member_ids.append(user.id)
        if ctx.author.id not in member_ids:
            member_ids.insert(0, ctx.author.id)
        if len(member_ids) > 5:
            member_ids = [ctx.author.id] + [m for m in member_ids
                                            if m != ctx.author.id][:4]
        return member_ids

    @staticmethod
    def _resolve_stack_view(value: str) -> Optional[str]:
        """Accept a stack view key or its label (prefix commands type free text)."""
        wanted = (value or '').strip().lower()
        for key, (label, _) in STACK_VIEWS.items():
            if wanted in (key, label.lower()):
                return key
        return None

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
