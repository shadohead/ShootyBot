"""``/shootycoach``: the stat you are working on, and whether it is moving."""

import discord
from discord.ext import commands

from base_commands import BaseCommandCog
from coach_view import CoachButton, build_goal


class CoachCommands(BaseCommandCog):
    """Personal goals."""

    @commands.hybrid_command(
        name="shootycoach",
        description="Pick a stat to work on and see, privately, whether it's really improving"
    )
    async def coach(self, ctx: commands.Context) -> None:
        """Open the player's own goal card."""
        try:
            if getattr(ctx, 'interaction', None) is None:
                # A typed command can't be answered privately, but a button can.
                view = discord.ui.LayoutView(timeout=None)
                view.add_item(discord.ui.ActionRow(CoachButton('open')))
                await ctx.send(view=view)
                return
            await ctx.defer(ephemeral=True)
            view, files = await build_goal(ctx.author.id, ctx.guild, self.bot)
            await ctx.send(view=view, ephemeral=True, **({'files': files} if files else {}))
        except Exception as e:
            self.logger.error(f"Error in shootycoach command: {e}")
            await self.send_error_embed(ctx, "Error Opening Your Coach", str(e))


async def setup(bot: commands.Bot) -> None:
    """Setup function for the cog."""
    await bot.add_cog(CoachCommands(bot))
