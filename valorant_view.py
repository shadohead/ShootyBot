"""Linking a Riot account from a form, for messages about someone without one."""

from typing import Optional

import discord


class LinkModal(discord.ui.Modal, title="Link your Riot account"):
    riot_id = discord.ui.Label(
        text="Riot ID", description="Your in-game name with the tag, like Player#NA1",
        component=discord.ui.TextInput(placeholder="Player#NA1", min_length=3, max_length=30))
    is_alt = discord.ui.Label(
        text="This is an alternate account",
        description="Keeps your current account as the main one",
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
        await interaction.client.get_cog('MenuCommands').link(
            interaction, name, tag, self.is_alt.component.value)


class LinkButton(discord.ui.DynamicItem[discord.ui.Button], template=r'shooty:link'):
    """Opens the link form for whoever presses it."""
    ID = "shooty:link"

    def __init__(self, style: discord.ButtonStyle = discord.ButtonStyle.primary,
                 label: Optional[str] = None) -> None:
        super().__init__(discord.ui.Button(
            label=label or "Link my Riot account", emoji="🔗", style=style,
            custom_id=self.ID))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'LinkButton':
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(LinkModal())


DYNAMIC_ITEMS = (LinkButton,)
