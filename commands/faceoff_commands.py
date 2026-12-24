"""``/faceoff``: two to five people next to each other, for everybody to see."""

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from base_commands import BaseCommandCog
from faceoff import ALWAYS, LAST, MATCH, NIGHT, STATS
from faceoff_lines import EVERYTHING
from faceoff_view import State, build_question, post_faceoff
from player_facts import RECENT
from trend_view import privately


class FaceoffCommands(BaseCommandCog):
    @app_commands.command(
        name="faceoff",
        description="Settle it: two to five of you, in everything or in one stat")
    @app_commands.guild_only()
    @app_commands.describe(
        player="Who you face. Name more people and you're only in it if you name yourself",
        player2="Somebody else", player3="Somebody else", player4="Somebody else",
        player5="Somebody else", stat="Everything, if you leave it out",
        games="The last night you all played, if you leave it out")
    @app_commands.choices(
        stat=[app_commands.Choice(name="Everything", value=EVERYTHING)] + [
            app_commands.Choice(name=stat.label, value=stat.key) for stat in STATS.values()],
        games=[app_commands.Choice(name=name, value=value) for name, value in (
            ("The last night you all played", NIGHT), ("The last match you all played", MATCH),
            (f"Last {RECENT} games", LAST), ("All time", ALWAYS))])
    async def faceoff(self, interaction: discord.Interaction, player: discord.Member,
                      player2: Optional[discord.Member] = None,
                      player3: Optional[discord.Member] = None,
                      player4: Optional[discord.Member] = None,
                      player5: Optional[discord.Member] = None,
                      stat: str = EVERYTHING, games: str = NIGHT) -> None:
        users = {member.id for member in (player, player2, player3, player4, player5) if member}
        if len(users) == 1:
            users.add(interaction.user.id)
        if len(users) == 1:
            await interaction.response.send_message(
                "You against yourself is always a tie. Pick somebody else.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        await post_faceoff(interaction, tuple(users), games, stat)

    async def ask(self, interaction: discord.Interaction, games: str, match_id: str) -> None:
        """The button under a recap was pressed."""
        await privately(interaction, lambda: build_question(
            State(0, games, match_id), interaction.guild, interaction.client, interaction.user.id))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(FaceoffCommands(bot))
