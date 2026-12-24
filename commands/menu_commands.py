"""``/shooty``: everything there is to see, for whoever asks alone.

This is what the menu under a private card leads to (``menu``), what the buttons
under a recap open, and what **Post** posts for everyone.
"""

import re
from functools import partial
from typing import Any, List, Optional, Set, Tuple

import discord
from discord import app_commands
from discord.ext import commands

import player_facts
from accounts_view import build_accounts, link
from base_commands import BaseCommandCog
from channel_game import channel_games
from coach_view import build_goal, build_review
from context_manager import context_manager
from data_manager import data_manager
from database import database_manager
from faceoff_view import page_builders
from games_view import build_game
from help_view import build_help
from insight_view import _STATE_RE as INSIGHT_RE, InsightState, build_insight_message
from maps_view import build_maps
from our_maps_view import build_map
from menu import Place, menu_opener
from player_view import VIEWS, board_builders, board_key, player_builders
from session_view import build_list, build_night, nights
from stack_view import _STATE_RE as STACK_RE, StackState, build_stack_message
from trend_view import (_STATE_RE as TREND_RE, Builder, TrendState, build_trend_message, post,
                        privately, show)
from utils import log_error
from year_view import Choice, build_mine, build_squad

STACK = 5                       # players the stack card compares


def _saved(state: Any, pattern: str, text: Optional[str], otherwise: Any) -> Any:
    """What was chosen on a card, from its place."""
    found = re.fullmatch(pattern, text or '')
    return state.decode(found) if found else otherwise


def _stack_of(interaction: discord.Interaction) -> StackState:
    """Whoever queues for Valorant with this person now, or else whom they last
    played with. Blocking."""
    me = interaction.user.id
    context = context_manager.contexts.get(interaction.channel_id)
    queued = ([u.id for u in context.users if not u.bot]
              if context and channel_games.is_valorant(interaction.guild, interaction.channel_id)
              else [])
    if me not in queued or len(queued) < 2:
        queued = next((night.players for night in nights(interaction.guild)
                       if me in night.players), ())
    members = [me] + [user for user in sorted(queued) if user != me][:STACK - 1]
    return StackState(database_manager.get_or_create_stack_id(members))


class MenuCommands(BaseCommandCog):
    """The menu and its pages."""

    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self._posting: Set[int] = set()         # private cards whose post is under way
        self._menu = app_commands.ContextMenu(name="Shooty stats", callback=self.look_up)

    async def cog_load(self) -> None:
        await super().cog_load()
        self.bot.tree.add_command(self._menu)

    async def cog_unload(self) -> None:
        self.bot.tree.remove_command(self._menu.name, type=self._menu.type)
        await super().cog_unload()

    @commands.hybrid_command(
        name="shooty",
        description="Your stats, games, goal, trends, the leaderboard and more. Only you see it."
    )
    @commands.guild_only()
    async def menu(self, ctx: commands.Context) -> None:
        if ctx.interaction:
            await self.open(ctx.interaction, Place('stats', ctx.author.id))
        else:
            # Nothing typed can be answered in private, but a button can.
            await ctx.reply(view=menu_opener(
                "Your stats, games, goal, the leaderboard and everything else:"),
                mention_author=False)

    @app_commands.guild_only()
    async def look_up(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self.open(interaction, Place('stats', member.id))

    # -----------------------------------------------------------------------

    def page(self, place: Place, interaction: discord.Interaction, posted: bool = False
             ) -> Tuple[Builder, Optional[Builder]]:
        """What builds a page, and what to show until that is ready. A ``posted``
        one is for everyone."""
        me, guild, client = interaction.user.id, interaction.guild, interaction.client
        who, state = place.player or me, place.state or ''
        if place.page == 'versus' and who != me:
            return page_builders(me, who, state, guild, client)
        if place.page == 'games':
            if posted:
                return lambda: build_review(state, me, guild, client, posted=True), None
            return lambda: build_game(state, me, guild, client), None
        if place.page == 'maps':
            return lambda: build_maps(state, me, guild, client, posted=posted), None
        if place.page == 'goal':
            return lambda: build_goal(me, guild, client, posted=posted), None
        if place.page == 'trends':
            return lambda: build_trend_message(
                _saved(TrendState, TREND_RE, state, TrendState(who)), guild, client), None
        if place.page == 'insights':
            return lambda: build_insight_message(
                _saved(InsightState, INSIGHT_RE, state, InsightState(who)), guild, client), None
        if place.page == 'stack':
            return lambda: build_stack_message(
                _saved(StackState, STACK_RE, state, None) or _stack_of(interaction),
                guild, client), None
        if place.page == 'ourmaps':
            return lambda: build_map(state, guild, posted), None
        if place.page == 'board' and guild:
            return board_builders(board_key(state) or player_facts.BOARD[0], guild, client)
        if place.page == 'sessions':
            if state and not state.isdigit():
                build = partial(build_night, state, guild, client, page=None if posted else 0)
                return build, partial(build, live=False)
            return lambda: build_list(int(state or 0), guild, client), None
        if place.page == 'year' and guild:
            choice = Choice.read(state)
            if choice.whose == 'squad':
                return lambda: build_squad(choice.number, guild), None
            return lambda: build_mine(who, choice.number, guild), None
        if place.page == 'accounts':
            return lambda: build_accounts(me), None
        if place.page == 'help':
            return build_help, None
        return player_builders(who, state if state in VIEWS else next(iter(VIEWS)), guild, client)

    async def open(self, interaction: discord.Interaction, place: Place) -> None:
        """Show a page in a new message only this person sees."""
        await privately(interaction, *self.page(place, interaction))

    async def turn(self, interaction: discord.Interaction, place: Place) -> None:
        """Turn the card whose control was used into another page."""
        await show(interaction, *self.page(place, interaction))

    async def publish(self, interaction: discord.Interaction, place: Place) -> None:
        """Post a private card for everyone. Pressing twice doesn't post it twice."""
        await interaction.response.defer()
        card = interaction.message.id
        if card in self._posting:
            return
        self._posting.add(card)
        try:
            await post(interaction.followup.send, *self.page(place, interaction, posted=True))
        except Exception as e:
            log_error("posting a card", e)
            await interaction.followup.send("Couldn't post it just now. Try again in a moment.",
                                            ephemeral=True)
        finally:
            self._posting.discard(card)

    async def link(self, interaction: discord.Interaction, name: str, tag: str,
                   alternate: bool) -> None:
        """The link form was sent. A first account goes straight to its stats."""
        first = not self._accounts(interaction.user.id)

        async def linked():
            problem = await link(interaction.user.id, name, tag, alternate)
            if problem or not first:
                return await build_accounts(interaction.user.id, problem or "✅ Linked.")
            return await self.page(Place('stats', interaction.user.id), interaction)[0]()
        message = interaction.message
        private = bool(message and message.flags.ephemeral)
        await (show if private else privately)(interaction, linked)

    @staticmethod
    def _accounts(user_id: int) -> List[dict]:
        return data_manager.get_user(user_id).get_all_accounts()


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MenuCommands(bot))
