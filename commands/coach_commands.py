"""``/shootycoach``: the stat a player works on, and whether it is moving."""

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from base_commands import BaseCommandCog
from coach_view import CHANNEL, POSTED, build_goal


class CoachCommands(BaseCommandCog):
    """Players' goals."""

    @commands.hybrid_command(
        name="shootycoach",
        description="Work on one stat and see whether it's really improving"
    )
    @app_commands.describe(member="Whose goal to show (default: yours)")
    async def coach(self, ctx: commands.Context,
                    member: Optional[discord.Member] = None) -> None:
        """Show a player's goal, or let them pick one."""
        try:
            await self.defer_if_slash(ctx)
            target = member or ctx.author
            place = CHANNEL if target.id == ctx.author.id else POSTED
            view, files = await build_goal(target.id, ctx.guild, self.bot, place=place)
            await ctx.send(view=view, **({'files': files} if files else {}))
        except Exception as e:
            self.logger.error(f"Error in shootycoach command: {e}")
            await self.send_error_embed(ctx, "Error Opening the Goal", str(e))


async def setup(bot: commands.Bot) -> None:
    """Setup function for the cog."""
    await bot.add_cog(CoachCommands(bot))
