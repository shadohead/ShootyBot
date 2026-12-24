"""The bot's message about a match that just started: the brief of its map, or the
question which map it is."""

from typing import Any, Dict, List

import discord

import live_store


class MapButton(discord.ui.DynamicItem[discord.ui.Button],
                template=r"shooty:live:(?P<live>\d+):(?P<map_name>[\w' -]{1,30})"):
    """Says which map a match is on, for everyone in it."""

    def __init__(self, live_id: int, map_name: str) -> None:
        self.live_id, self.map_name = live_id, map_name
        super().__init__(discord.ui.Button(
            label=map_name, style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:live:{live_id}:{map_name}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'MapButton':
        return cls(int(match['live']), match['map_name'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('LiveMatches').picked(
            interaction, self.live_id, self.map_name)


DYNAMIC_ITEMS = (MapButton,)


def question(live: live_store.Live, pool: List[str]) -> Dict[str, Any]:
    """The arguments that send or edit a message. So are those below."""
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.TextDisplay("**Which map?**"))
    for start in range(0, len(pool), 5):
        view.add_item(discord.ui.ActionRow(
            *(MapButton(live.id, name) for name in pool[start:start + 5])))
    return {'view': view, 'files': []}


def picture(brief) -> Dict[str, Any]:
    view, file = discord.ui.LayoutView(timeout=None), brief.file()
    view.add_item(discord.ui.MediaGallery(discord.MediaGalleryItem(file, description=brief.alt)))
    return {'view': view, 'files': [file]}


def words(brief) -> Dict[str, Any]:
    """The brief for where its picture can't go."""
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.TextDisplay(brief.in_words()))
    return {'view': view, 'files': []}
