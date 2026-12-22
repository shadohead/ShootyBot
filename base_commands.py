"""Base command classes for ShootyBot."""

import logging
from typing import List, Dict, Any, Union
import discord
from discord.ext import commands

from utils import log_error, safe_embed_field


class BaseCommandCog(commands.Cog):
    """Base class for all command cogs with common functionality."""
    
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.logger = logging.getLogger(self.__class__.__name__)
    
    async def cog_load(self) -> None:
        """Called when the cog is loaded."""
        self.logger.info(f"Loading {self.__class__.__name__}")
    
    async def cog_unload(self) -> None:
        """Called when the cog is unloaded."""
        self.logger.info(f"Unloading {self.__class__.__name__}")
    
    async def cog_command_error(self, ctx: commands.Context, error: Exception) -> None:
        """Handle errors for commands in this cog."""
        # Let specific errors bubble up to global handler
        if isinstance(error, (commands.CommandNotFound, commands.MissingPermissions,
                            commands.MissingRequiredArgument, commands.BadArgument)):
            raise error
        
        # Log unexpected errors
        command_name = ctx.command.qualified_name if ctx.command else 'Unknown'
        log_error(f"in {self.__class__.__name__}.{command_name}", error)
        
        # Only send error message if interaction hasn't been responded to
        try:
            if hasattr(ctx, 'interaction') and ctx.interaction:
                if not ctx.interaction.response.is_done():
                    await self.send_error_embed(ctx, "An unexpected error occurred", str(error))
            else:
                await self.send_error_embed(ctx, "An unexpected error occurred", str(error))
        except discord.HTTPException:
            # Interaction already handled, skip response
            pass
    
    async def send_embed(self, ctx: Union[commands.Context, discord.Interaction],
                        title: str, description: str = None, color: int = 0x00ff00,
                        fields: List[Dict[str, Any]] = None, thumbnail: str = None,
                        footer: str = None, view: discord.ui.View = None,
                        ephemeral: bool = False) -> discord.Message:
        """Send a standardized embed message."""
        embed = discord.Embed(title=title, description=description, color=color)
        
        if fields:
            for field in fields:
                safe_embed_field(
                    embed,
                    field.get('name', 'Field'),
                    field.get('value', 'No value'),
                    field.get('inline', True)
                )
        
        if thumbnail:
            embed.set_thumbnail(url=thumbnail)
        
        if footer:
            embed.set_footer(text=footer)
        
        options = {'embed': embed}
        if view is not None:
            options['view'] = view

        # Handle both Context and Interaction
        if isinstance(ctx, discord.Interaction):
            if ephemeral:
                options['ephemeral'] = True
            if ctx.response.is_done():
                return await ctx.followup.send(**options)
            else:
                return await ctx.response.send_message(**options)
        else:
            # Typed commands have no private replies
            if ephemeral and getattr(ctx, 'interaction', None):
                options['ephemeral'] = True
            return await ctx.send(**options)
    
    async def send_error_embed(self, ctx: Union[commands.Context, discord.Interaction],
                              title: str, description: str = None,
                              view: discord.ui.View = None) -> discord.Message:
        """Send a standardized error embed, privately when Discord allows it."""
        return await self.send_embed(ctx, f"❌ {title}", description, color=0xff0000,
                                     view=view, ephemeral=True)
    
    async def send_success_embed(self, ctx: Union[commands.Context, discord.Interaction],
                                title: str, description: str = None) -> discord.Message:
        """Send a standardized success embed."""
        return await self.send_embed(ctx, f"✅ {title}", description, color=0x00ff00)
    
    async def send_info_embed(self, ctx: Union[commands.Context, discord.Interaction],
                             title: str, description: str = None) -> discord.Message:
        """Send a standardized info embed."""
        return await self.send_embed(ctx, f"📊 {title}", description, color=0x3498db)
    
    async def defer_if_slash(self, ctx: commands.Context) -> None:
        """Defer response if this is a slash command."""
        if hasattr(ctx, 'interaction') and ctx.interaction and not ctx.interaction.response.is_done():
            await ctx.defer()
    
