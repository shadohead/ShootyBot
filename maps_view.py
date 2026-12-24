"""A player's maps: where they keep dying on one, and where their kills come from,
with the others a choice away."""

import asyncio
from typing import Dict, List, Optional, Tuple

import discord

import coach
import death_view
import replay_store
from coach_view import Built, _missing, _notice, load_player, watch_section
from database import database_manager
from death_spots import ENOUGH, GAMES
from insight_view import _plural
from menu import MenuButton, Place
from replay_view import _card, _plain

ROUNDS = 3                      # to watch


def _standing_out(maps: Dict[str, int], puuids: List[str], chosen: str
                  ) -> Tuple[str, Optional[death_view.Habits]]:
    """(map, what was found there): the ``chosen`` one, or else the one with the most
    games where something stands out, or the one with the most. Blocking."""
    names = [chosen] if chosen else [name for name, games in maps.items() if games >= ENOUGH]
    looked = {}
    for name in names:
        looked[name] = death_view.habits(name, puuids)
        if looked[name] and looked[name].any:
            return name, looked[name]
    first = (names or list(maps))[0]
    return first, looked.get(first)


async def build_maps(chosen: str, user_id: int, guild: Optional[discord.Guild],
                     client: discord.Client, posted: bool = False) -> Built:
    """What stands out about ``user_id`` on the ``chosen`` map, or without one on the
    first where something does. A ``posted`` one is for everyone, and only to look at."""
    player = await load_player(user_id, guild, client)
    missing = _missing(player, 'maps')
    if missing:
        return missing
    puuids = player.data.puuids
    maps = await asyncio.to_thread(replay_store.maps_of, database_manager, puuids)
    if not maps:
        built = _notice("**No ranked games yet**, so there's no map to look at.")
        built[0].place = Place('maps')
        return built
    name, shown = await asyncio.to_thread(
        _standing_out, maps, puuids, chosen if chosen in maps else '')
    title = f"### 🗺️ {_plain(player.data.name)} on {_plain(name)}"
    files = []
    if shown and shown.any:
        gallery, file = await death_view.picture(shown, player.data.name)
        items = [discord.ui.TextDisplay(title), gallery]
        files.append(file)
        deaths = [] if posted else death_view.rounds(shown, '', ROUNDS)
        if deaths:
            played = {r['match_id']: coach.started(r) for r in player.data.rows}
            items += [discord.ui.Separator(),
                      discord.ui.TextDisplay(f"-# {death_view.question(shown.found)}")]
            items += [watch_section(d.match, d.round, death_view.about(shown, d, played))
                      for d in deaths]
    else:
        items = [discord.ui.TextDisplay(f"{title}\n{_nothing(maps[name], shown)}")]
    items.append(discord.ui.ActionRow(
        MenuButton() if posted else MapSelect(_options(maps, name))))
    view = _card(*items)
    view.place = Place('maps', state=name if files else None)
    return view, files


def _nothing(games: int, looked: Optional[death_view.Habits]) -> str:
    """Why there is no picture."""
    if games < ENOUGH:
        return (f"{_plural(games, 'ranked game')} so far. After {ENOUGH} a habit can be told "
                "from bad luck.")
    if looked is None:
        return "There's no picture of this map yet. Try again later."
    return (f"Nothing stands out in {min(games, GAMES)} games: no place takes clearly more "
            "deaths than it does from everybody else.")


def _options(maps: Dict[str, int], current: str) -> List[discord.SelectOption]:
    return [discord.SelectOption(label=name, description=_plural(min(games, GAMES), 'game'),
                                 default=name == current) for name, games in maps.items()][:25]


class MapSelect(discord.ui.DynamicItem[discord.ui.Select], template=r'shooty:maps:pick'):
    """Goes to another map."""

    def __init__(self, options: Optional[List[discord.SelectOption]] = None) -> None:
        super().__init__(discord.ui.Select(
            custom_id="shooty:maps:pick", placeholder="Another map",
            options=options or [discord.SelectOption(label="-")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'MapSelect':
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('MenuCommands').turn(
            interaction, Place('maps', interaction.user.id, interaction.data['values'][0]))


DYNAMIC_ITEMS = (MapSelect,)
