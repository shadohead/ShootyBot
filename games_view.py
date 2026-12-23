"""A player's games: the review of one, with the others a choice away, and what
there is to see of the match."""

import asyncio
from typing import List, Optional

import discord

import coach
from coach_view import Built, _missing, _notice, _score, build_review, load_player
from match_view import AdvancedStatsButton
from menu import Place
from replay_posts import rounds_button, rounds_link
from trend_view import _timezone

GAMES = 25                      # to choose from, which is Discord's limit


async def build_game(match_id: str, user_id: int, guild: Optional[discord.Guild],
                     client: discord.Client) -> Built:
    """The review of ``match_id``, or without one of the last game. Private."""
    player = await load_player(user_id, guild, client)
    missing = _missing(player, 'games')
    if missing:
        return missing
    if not match_id and not player.games:
        built = _notice("**No ranked games yet**, so there's nothing to review.")
        built[0].place = Place('games')
        return built
    match_id = match_id or player.games[-1]['match_id']
    view, files = await build_review(match_id, user_id, guild, client)
    card = view.children[0]
    if any(r['match_id'] == match_id for r in player.data.rows):
        link = await asyncio.to_thread(rounds_link, match_id, guild) if guild else None
        card.add_item(discord.ui.ActionRow(AdvancedStatsButton(match_id),
                                           rounds_button(match_id, link)))
    if player.games:
        card.add_item(discord.ui.ActionRow(GameSelect(_options(player.games, match_id))))
    view.place = getattr(view, 'place', None) or Place('games')
    return view, files


def _options(games: List[dict], current: str) -> List[discord.SelectOption]:
    """The newest games first."""
    options = []
    for game in reversed(games[-GAMES:]):
        at = coach.started(game).astimezone(_timezone())
        score = _score(game, None)
        options.append(discord.SelectOption(
            label=f"{game.get('map') or 'A game'}, {score}"[:100], value=game['match_id'],
            description=(f"{at:%a, %b} {at.day} · {game.get('agent') or 'Unknown agent'} · "
                         f"{game['kills']}/{game['deaths']}/{game['assists']}"),
            emoji={1: "🟩", 0: "🟥"}.get(game.get('won'), "⬜"),
            default=game['match_id'] == current))
    return options


class GameSelect(discord.ui.DynamicItem[discord.ui.Select], template=r'shooty:games:pick'):
    """Goes to another game."""

    def __init__(self, options: Optional[List[discord.SelectOption]] = None) -> None:
        super().__init__(discord.ui.Select(
            custom_id="shooty:games:pick", placeholder="Another game",
            options=options or [discord.SelectOption(label="-")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'GameSelect':
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('MenuCommands').turn(
            interaction, Place('games', interaction.user.id, interaction.data['values'][0]))


DYNAMIC_ITEMS = (GameSelect,)
