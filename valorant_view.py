"""Linking a Riot account from a form, for messages about someone without one."""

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


def link_view() -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(LinkButton())
    return view


DYNAMIC_ITEMS = (LinkButton,)
