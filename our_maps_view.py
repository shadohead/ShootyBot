"""The squad's maps in the ``/shooty`` menu: for each side of one where to plant, fight
and be careful, and where everybody dies early next to where the squad does. Below
that is what the squad really does differently, and which agents win. The other maps
are a choice away."""

import asyncio
from io import BytesIO
from typing import List, Optional, Sequence

import discord

import chart_runtime
import map_brief
import map_card
import replay_store
from coach_view import Built, _notice
from database import database_manager
from map_brief import Known
from map_facts import ATTACK, DEFENSE, different, percent, picks
from map_card import SOURCE
from menu import MenuButton, Place
from replay_view import _card, _plain

BROUGHT, DIFFERENT = 3, 2       # agents of ours to name, and sentences about us
OPTIONS = 25                    # the most a select can have


def _picture(data: bytes, name: str, alt: str, items: list) -> discord.File:
    file = discord.File(BytesIO(data), name)
    items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(file, description=alt)))
    return file


def _agents(found: Known) -> str:
    """Who wins there and whom the squad brings, both with everybody's wins."""
    wins = found.everybody.agents

    def said(names: Sequence[str]) -> str:
        return ", ".join(f"{_plain(name)} {percent(wins[name][0])}" for name in names)
    best = picks(found.everybody)
    brought = [agent for agent, _ in found.ours.agents if agent in wins][:BROUGHT]
    if not best or not brought:
        return ""
    return (f"**Wins the most:** {said(best)}\n**You bring:** {said(brought)}\n"
            f"-# In everybody's games at your rank, by {SOURCE}")


async def build_map(chosen: str, guild: Optional[discord.Guild], posted: bool = False) -> Built:
    """What the squad should know about the ``chosen`` map, or else the one they played
    last. A ``posted`` one is for everyone, and only to look at."""
    people = await asyncio.to_thread(map_brief.accounts, guild.members if guild else ())
    puuids = sum(people, [])
    maps = {}
    if len(people) > 1:
        for _, name in await asyncio.to_thread(replay_store.played, database_manager, puuids, 2):
            maps[name] = maps.get(name, 0) + 1
    if not maps:
        built = _notice("**No ranked games together yet**, so there's nothing to say about a map.")
        built[0].place = Place('ourmaps')
        return built
    name = chosen if chosen in maps else next(iter(maps))
    found = await asyncio.to_thread(map_brief.known, name, puuids, 2)
    items: list = [discord.ui.TextDisplay(f"### 🧭 {_plain(name)}")]
    files: List[discord.File] = []
    for side in (ATTACK, DEFENSE) if found else ():
        plan = await map_brief.draw_side(found, side)
        if plan:
            files.append(_picture(plan.picture, f"{side}.jpg", plan.alt, items))
        if side in found.heat:
            heat = map_card.Heat(side, found.heat[side],
                                 tuple(fall.at for fall in found.ours.halves[side].falls),
                                 tuple(found.places.sites.items()))
            drawn = await chart_runtime.render_cached(
                ("heat", name, heat), map_card.render_heat, heat, found.ground)
            files.append(_picture(
                drawn.getvalue(), f"{side}-deaths.jpg", f"Where everybody dies in the first ten "
                f"seconds on {side}, next to where you do.", items))
    said = "\n".join(filter(None, (*map(_plain, different(found.ours, found.everybody)[:DIFFERENT]),
                                   _agents(found)))) if found else ""
    if files and said:
        items.append(discord.ui.TextDisplay(said))
    if not files:
        items.append(discord.ui.TextDisplay("Nothing to say about this one yet."))
    options = [discord.SelectOption(
        label=other, default=other == name,
        description=f"{games} game{'' if games == 1 else 's'} together")
        for other, games in maps.items()]
    items.append(discord.ui.ActionRow(MenuButton() if posted else MapSelect(options[:OPTIONS])))
    view = _card(*items)
    view.place = Place('ourmaps', state=name if files else None)
    return view, files


class MapSelect(discord.ui.DynamicItem[discord.ui.Select], template=r'shooty:ourmaps:pick'):
    """Goes to another map."""

    def __init__(self, options: Optional[List[discord.SelectOption]] = None) -> None:
        super().__init__(discord.ui.Select(
            custom_id="shooty:ourmaps:pick", placeholder="Another map",
            options=options or [discord.SelectOption(label="-")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'MapSelect':
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('MenuCommands').turn(
            interaction, Place('ourmaps', interaction.user.id, interaction.data['values'][0]))


DYNAMIC_ITEMS = (MapSelect,)
