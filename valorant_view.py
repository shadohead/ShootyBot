"""Controls attached to the Valorant commands' messages: linking an account
from a form, and switching the leaderboard's stat."""

from typing import Dict

import discord


class LinkModal(discord.ui.Modal, title="Link your Riot account"):
    riot_id = discord.ui.Label(
        text="Riot ID", description="Your in-game name with the tag, like Player#NA1",
        component=discord.ui.TextInput(placeholder="Player#NA1", min_length=3, max_length=30))
    is_alt = discord.ui.Label(
        text="This is an alternate account",
        description="Keeps your current account as the primary one",
        component=discord.ui.Checkbox())

    def __init__(self) -> None:
        super().__init__(timeout=600)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        name, _, tag = self.riot_id.component.value.strip().rpartition('#')
        name, tag = name.strip(), tag.strip()
        if not name or not tag:
            await interaction.response.send_message(
                "Include the tag as well, like `Player#NA1`.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        cog = interaction.client.get_cog('ValorantCommands')
        link = cog.link_alt_account if self.is_alt.component.value else cog.link_account
        await link(interaction, interaction.user, name, tag)


class LinkButton(discord.ui.DynamicItem[discord.ui.Button], template=r'shooty:link'):
    """Opens the link form for whoever presses it."""

    def __init__(self) -> None:
        super().__init__(discord.ui.Button(
            label="Link my Riot account", emoji="🔗", style=discord.ButtonStyle.primary,
            custom_id="shooty:link"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'LinkButton':
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(LinkModal())


class LeaderboardSelect(discord.ui.DynamicItem[discord.ui.Select], template=r'shooty:leaderboard'):
    """Switches a posted leaderboard to another stat."""

    def __init__(self, current: str = '', stats: Dict[str, str] = None, item=None) -> None:
        super().__init__(item or discord.ui.Select(
            custom_id="shooty:leaderboard", placeholder="Rank by another stat",
            options=[discord.SelectOption(label=label, value=key, default=(key == current))
                     for key, label in stats.items()]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'LeaderboardSelect':
        return cls(item=item)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('ValorantCommands').switch_leaderboard(
            interaction, self.item.values[0])


def link_view() -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(LinkButton())
    return view


def leaderboard_view(current: str, stats: Dict[str, str]) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(LeaderboardSelect(current, stats))
    return view


DYNAMIC_ITEMS = (LinkButton, LeaderboardSelect)
