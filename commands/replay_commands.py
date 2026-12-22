"""``/shootyreplay``: a match's rounds on the minimap, for the whole stack, and
the background job that makes the videos of past matches."""

import asyncio
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import trends
from base_commands import BaseCommandCog
from replay_filler import Filler
from replay_posts import finish
from replay_studio import studio
from replay_view import ReplayState, open_replay
from round_replay import ROUND_MODES
from trend_view import load_player_data, missing_history_text

_SETTLE_SECONDS = 60            # after connecting, before past matches get their videos


class ReplayCommands(BaseCommandCog):
    """Round replays."""

    async def cog_load(self) -> None:
        await super().cog_load()
        self.filler = Filler(self.bot)
        self.fill_library.start()

    async def cog_unload(self) -> None:
        self.fill_library.cancel()
        await studio.close()
        await super().cog_unload()

    @tasks.loop(minutes=20)
    async def fill_library(self) -> None:
        """Make what is missing: older matches, and any a restart cut short."""
        try:
            await finish(self.bot)
            if config.REPLAY_VIDEOS_GB > 0:
                await self.filler.fill()
        except Exception as e:
            self.logger.error(f"Error making missing videos: {e}")

    @fill_library.before_loop
    async def _before_fill(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(_SETTLE_SECONDS)

    @commands.hybrid_command(
        name="shootyreplay",
        description="Watch a match's rounds on the minimap: kills, trades, 1v1s and thrown leads"
    )
    @app_commands.describe(
        member="Whose match to open (default: you)",
        games_ago="0 is the latest match, 1 the one before it, and so on",
    )
    async def round_replay(self, ctx: commands.Context,
                           member: Optional[discord.Member] = None,
                           games_ago: commands.Range[int, 0, 50] = 0) -> None:
        """Post the replay card of a recent match."""
        try:
            await self.defer_if_slash(ctx)
            target = member or ctx.author
            data = await load_player_data(target.id, ctx.guild, self.bot)
            missing = missing_history_text(data)
            if missing:
                await self.send_error_embed(ctx, "No matches", missing)
                return
            matches = list(dict.fromkeys(
                r['match_id'] for r in reversed(data.rows)
                if trends.normalize_mode(r.get('mode')) in ROUND_MODES))
            if games_ago >= len(matches):
                await self.send_error_embed(
                    ctx, "No such match",
                    f"{data.name} has {len(matches)} saved "
                    f"{'match' if len(matches) == 1 else 'matches'} with rounds.")
                return
            await open_replay(ctx.send, ReplayState(matches[games_ago]), ctx.guild, self.bot)
        except Exception as e:
            self.logger.error(f"Error in shootyreplay command: {e}")
            await self.send_error_embed(ctx, "Error Opening Replay", str(e))


async def setup(bot: commands.Bot) -> None:
    """Setup function for the cog."""
    await bot.add_cog(ReplayCommands(bot))
