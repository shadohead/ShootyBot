"""``/shootysetup``: what a channel's queue and the bot need to know about it."""

import discord
from discord import app_commands
from discord.ext import commands

from base_commands import BaseCommandCog
from context_manager import context_manager
from setup_view import setup_layout


class AdminCommands(BaseCommandCog):
    @commands.hybrid_command(
        name="shootysetup",
        description="Set this channel's ping role, voice channel, party size and game"
    )
    @app_commands.default_permissions(manage_channels=True)     # nobody else has it in the menu
    @commands.has_permissions(manage_channels=True)
    @commands.guild_only()
    async def channel_setup(self, ctx: commands.Context) -> None:
        """Open the channel settings panel."""
        await ctx.send(view=setup_layout(context_manager.get_context(ctx.channel.id), ctx.guild),
                       allowed_mentions=discord.AllowedMentions.none(),
                       **({'ephemeral': True} if ctx.interaction else {}))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AdminCommands(bot))
