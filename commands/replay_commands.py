"""``/shootyreplay``: a match's rounds on the minimap, for the whole stack."""

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import trends
from base_commands import BaseCommandCog
from replay_view import ReplayState, build_replay_message
from round_replay import ROUND_MODES
from trend_view import load_player_data, missing_history_text


class ReplayCommands(BaseCommandCog):
    """Round replays."""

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
            view, files = await build_replay_message(
                ReplayState(matches[games_ago]), ctx.guild, self.bot)
            await ctx.send(view=view, **({'files': files} if files else {}))
        except Exception as e:
            self.logger.error(f"Error in shootyreplay command: {e}")
            await self.send_error_embed(ctx, "Error Opening Replay", str(e))


async def setup(bot: commands.Bot) -> None:
    """Setup function for the cog."""
    await bot.add_cog(ReplayCommands(bot))
