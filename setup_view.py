"""``/shootysetup``: a channel's settings in one panel, with native pickers.

The single-purpose commands (``/shootysetrole`` and friends) stay; this edits
the same context fields. Every control checks the permission again when used,
since a panel opened with ``$shootysetup`` is visible to the whole channel.
"""

import logging
from typing import Any, Callable, Optional

import discord

from config import DEFAULT_PARTY_SIZE
from context_manager import context_manager
from handlers.reaction_handler import ensure_party_recovered, party_lock, refresh_party_message
from party_view import MAX_PARTY_SIZE
from utils import resolve_role

logger = logging.getLogger(__name__)

_ACCENT = 0xFF4655
GAME_NAME_LIMITS = (2, 50)


def setup_layout(context, guild: discord.Guild) -> discord.ui.LayoutView:
    role = resolve_role(guild, context.role_code)
    voice = guild.get_channel(context.voice_channel_id) if context.voice_channel_id else None
    size = context.get_party_max_size()
    game = discord.utils.escape_markdown(context.game_name) if context.game_name else "Not set"

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay("## ⚙️ Channel setup\n-# Changes save as you make them."),
        discord.ui.Separator(),
        discord.ui.TextDisplay("**Role to ping** when a session starts"),
        discord.ui.ActionRow(SetupRole(role)),
        discord.ui.TextDisplay("**Voice channel** for the card's Join button"),
        discord.ui.ActionRow(SetupVoice(voice)),
        discord.ui.TextDisplay("**Party size**"),
        discord.ui.ActionRow(SetupSize(size)),
        discord.ui.Section(f"**Game** for cross-server LFG\n{game}", accessory=SetupGame()),
        accent_colour=_ACCENT))
    return view


async def _apply(interaction: discord.Interaction, change: Callable[[Any], None],
                 redraw_queue: bool = False) -> None:
    """Check permission, make the change, save it, and redraw the panel."""
    if not interaction.permissions.manage_channels:
        await interaction.response.send_message(
            "You need the Manage Channels permission to change this.", ephemeral=True)
        return
    # The queue may be mid-change, and Discord only waits three seconds.
    await interaction.response.defer()
    context = context_manager.get_context(interaction.channel_id)
    try:
        await ensure_party_recovered(interaction.client, context)
    except RuntimeError:
        await interaction.followup.send(
            "Still catching up after a restart. Try again in a few seconds.", ephemeral=True)
        return
    async with party_lock(context):
        context.channel = interaction.channel
        change(context)
        context_manager.save_context(context.channel_id)
        logger.info("%s changed the setup of channel %s", interaction.user.id, context.channel_id)
        await interaction.edit_original_response(
            view=setup_layout(context, interaction.guild),
            allowed_mentions=discord.AllowedMentions.none())
        if redraw_queue:
            await refresh_party_message(interaction.channel, context)


class SetupRole(discord.ui.DynamicItem[discord.ui.RoleSelect], template=r'shooty:setup:role'):
    def __init__(self, role: Optional[discord.Role] = None, item: Any = None) -> None:
        super().__init__(item or discord.ui.RoleSelect(
            custom_id="shooty:setup:role", placeholder="Pick a role",
            default_values=[role] if role else []))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'SetupRole':
        return cls(item=item)

    async def callback(self, interaction: discord.Interaction) -> None:
        role = self.item.values[0]
        await _apply(interaction, lambda c: setattr(c, 'role_code', role.mention),
                     redraw_queue=True)


class SetupVoice(discord.ui.DynamicItem[discord.ui.ChannelSelect], template=r'shooty:setup:voice'):
    def __init__(self, channel: Any = None, item: Any = None) -> None:
        super().__init__(item or discord.ui.ChannelSelect(
            custom_id="shooty:setup:voice", placeholder="None", min_values=0,
            channel_types=[discord.ChannelType.voice],
            default_values=[channel] if channel else []))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'SetupVoice':
        return cls(item=item)

    async def callback(self, interaction: discord.Interaction) -> None:
        chosen = self.item.values[0].id if self.item.values else None
        await _apply(interaction, lambda c: setattr(c, 'voice_channel_id', chosen),
                     redraw_queue=True)


class SetupSize(discord.ui.DynamicItem[discord.ui.Select], template=r'shooty:setup:size'):
    def __init__(self, size: int = DEFAULT_PARTY_SIZE, item: Any = None) -> None:
        super().__init__(item or discord.ui.Select(
            custom_id="shooty:setup:size", placeholder=f"{size} players",
            options=[discord.SelectOption(label=f"{n} player{'s' if n > 1 else ''}",
                                          value=str(n), default=(n == size))
                     for n in range(1, MAX_PARTY_SIZE + 1)]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'SetupSize':
        return cls(item=item)

    async def callback(self, interaction: discord.Interaction) -> None:
        size = int(self.item.values[0])
        await _apply(interaction, lambda c: c.set_party_max_size(size), redraw_queue=True)


class SetupGame(discord.ui.DynamicItem[discord.ui.Button], template=r'shooty:setup:game'):
    def __init__(self) -> None:
        super().__init__(discord.ui.Button(label="Change", custom_id="shooty:setup:game"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'SetupGame':
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        if not interaction.permissions.manage_channels:
            await interaction.response.send_message(
                "You need the Manage Channels permission to change this.", ephemeral=True)
            return
        context = context_manager.get_context(interaction.channel_id)
        await interaction.response.send_modal(GameModal(context.game_name))


class GameModal(discord.ui.Modal, title="Which game is this channel for?"):
    def __init__(self, current: Optional[str]) -> None:
        super().__init__(timeout=600)
        low, high = GAME_NAME_LIMITS
        self.game = discord.ui.TextInput(default=current, min_length=low, max_length=high,
                                         placeholder="VALORANT")
        self.add_item(discord.ui.Label(
            text="Game name", component=self.game,
            description="Channels with the same name share /shootylfg and /shootybeacon."))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        name = self.game.value.strip().upper()
        if len(name) < GAME_NAME_LIMITS[0]:
            await interaction.response.send_message(
                "Game name must be at least 2 characters long.", ephemeral=True)
            return
        await _apply(interaction, lambda c: setattr(c, 'game_name', name))


DYNAMIC_ITEMS = (SetupRole, SetupVoice, SetupSize, SetupGame)
