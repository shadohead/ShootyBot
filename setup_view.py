"""``/shootysetup``: a channel's settings in one panel, with native pickers.

Every control checks the permission again when used,
since a panel opened with ``$shootysetup`` is visible to the whole channel.
"""

import logging
from typing import Any, Callable, Optional

import discord

from channel_game import GAME_NAMES, VALORANT, channel_games
from config import DEFAULT_PARTY_SIZE
from context_manager import context_manager
from handlers.reaction_handler import ensure_party_recovered, party_lock, refresh_party_message
from queue_view import MAX_PARTY_SIZE
from utils import resolve_role

logger = logging.getLogger(__name__)

_ACCENT = 0xFF4655
# Only Valorant makes a difference. The others say that a channel isn't for it.
GAMES = (VALORANT, 'LEAGUE OF LEGENDS', 'GYM', 'SOMETHING ELSE')
GAME_LABELS = {'LEAGUE OF LEGENDS': 'League of Legends', 'GYM': 'Gym',
               'SOMETHING ELSE': 'Something else'}


def setup_layout(context, guild: discord.Guild) -> discord.ui.LayoutView:
    role = resolve_role(guild, context.role_code)
    voice = guild.get_channel(context.voice_channel_id) if context.voice_channel_id else None
    size = context.get_party_max_size()
    game = (context.game_name or '').strip().upper()
    if game in GAME_NAMES:
        game = VALORANT
    guess = not game and channel_games.is_valorant(guild, context.channel_id)

    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay("## ⚙️ Channel setup\n-# Changes save as you make them."),
        discord.ui.Separator(),
        discord.ui.TextDisplay("**Role to ping** when a session starts"),
        discord.ui.ActionRow(SetupRole(role)),
        discord.ui.TextDisplay("**Voice channel** the bot's status counts"),
        discord.ui.ActionRow(SetupVoice(voice)),
        discord.ui.TextDisplay("**Party size**"),
        discord.ui.ActionRow(SetupSize(size)),
        discord.ui.TextDisplay("**What people queue for**\n"
                               "-# Match recaps only go to VALORANT channels."),
        discord.ui.ActionRow(SetupGame(game, "Looks like VALORANT" if guess else "Pick one")),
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


class SetupGame(discord.ui.DynamicItem[discord.ui.Select], template=r'shooty:setup:plays'):
    def __init__(self, current: str = "", placeholder: str = "Pick one", item: Any = None) -> None:
        # A name typed in before there was a list to pick from is still one.
        games = list(dict.fromkeys(GAMES + ((current,) if current else ())))
        super().__init__(item or discord.ui.Select(
            custom_id="shooty:setup:plays", placeholder=placeholder,
            options=[discord.SelectOption(label=GAME_LABELS.get(game, game), value=game,
                                          default=game == current) for game in games]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'SetupGame':
        return cls(item=item)

    async def callback(self, interaction: discord.Interaction) -> None:
        game = self.item.values[0]
        await _apply(interaction, lambda c: setattr(c, 'game_name', game))


def question_layout() -> discord.ui.LayoutView:
    """Asks what a channel is for, when it could be for Valorant. The answer opens
    the panel."""
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay("**What do people queue for here?**\n"
                               "Some of you played VALORANT after queueing in this channel. "
                               "If that's what it is for, your match recaps can go here."),
        discord.ui.ActionRow(SetupGame()), accent_colour=_ACCENT))
    return view


DYNAMIC_ITEMS = (SetupRole, SetupVoice, SetupSize, SetupGame)
