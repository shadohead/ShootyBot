"""The year of a server and the year of one player: the messages, and the button that leads
to them. ``handlers/year_recaps.py`` posts the first by itself.

A year is made from every saved match of it (``year.look_back``), which takes a few seconds.
So the last one of each server is kept until somebody plays again.

All state is in the controls' custom ids, so they outlive restarts.
"""

import asyncio
import re
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

import discord

import replay_store
from database import database_manager
from match_card import described, printable
from menu import Built, Place
from player_card import Gallery
from player_view import _drawn, linked_members
from recap_message import galleries
from replay_assets import assets
from replay_view import _card, _plain
from trend_view import _timezone
from utils import SEND_ERRORS, log_error
from valorant_view import LinkButton
from year import MIN_PART, MIN_TOGETHER, Year, look_back
from year_card import (player_art, player_in_words, render_player, render_squad, squad_art,
                       squad_in_words)

ART_SECONDS = 60                # for pictures that aren't saved yet, before a year is posted

_kept: Dict[int, Tuple[tuple, Year]] = {}       # by server, with what it was made from
_making = threading.Lock()                      # so that two who ask at once share one


class Choice(NamedTuple):
    """Whose year a card shows, and which."""
    whose: str                  # "mine" or "squad"
    number: int

    @classmethod
    def read(cls, text: Optional[str]) -> 'Choice':
        """What a place in the menu says, or else one's own year."""
        found = re.fullmatch(r"(mine|squad)-(\d{4})", text or "")
        return cls(found[1], int(found[2])) if found else cls("mine", current())

    def __str__(self) -> str:
        return f"{self.whose}-{self.number}"


def _now() -> datetime:
    return datetime.now(timezone.utc).astimezone(_timezone())


def current() -> int:
    """The year to look back on: this one, but in January the one before."""
    now = _now()
    return now.year - (now.month == 1)


def _called(number: int) -> str:
    return f"{number} so far" if number == _now().year else str(number)


def of(guild: discord.Guild, number: int) -> Year:
    """A year of the linked players in a server. Blocking."""
    with _making:
        rows = {user: database_manager.get_trend_rows(puuids)
                for user, puuids in linked_members(guild).items()}
        made_from = (number, *((user, *own.generations) for user, own in rows.items()))
        if guild.id not in _kept or _kept[guild.id][0] != made_from:
            _kept[guild.id] = made_from, look_back(number, rows, lambda match: replay_store.load(
                database_manager, match), _timezone())
        return _kept[guild.id][1]


def _names(year: Year, guild: discord.Guild) -> Dict[int, str]:
    """Everybody's name as the font can draw it."""
    members = {user: guild.get_member(user) for user in year.people}
    return {user: printable(member.display_name if member else None) or "Player"
            for user, member in members.items()}


# ---------------------------------------------------------------------------
# The messages
# ---------------------------------------------------------------------------

async def _shown(title: str, under: str, words: Sequence[str], art: Gallery, drawn: bool,
                 draw: Callable, *spec: Any) -> Tuple[list, List[discord.File]]:
    """A headline and the pictures, or what those say."""
    panels = drawn and await _drawn(None, art, draw, *spec)
    pictures, files = galleries(described(panels or (), words), "year")
    items = [discord.ui.TextDisplay(f"### 🎆 {_plain(title)}\n-# {under}"), *pictures]
    if not files:
        items.append(discord.ui.TextDisplay(_plain("\n\n".join(words))[:3500]))
    return items, files


def _message(parts: Sequence[discord.ui.Item], files: List[discord.File],
             buttons: Sequence[discord.ui.Item], place: Place) -> Built:
    """Like a match recap's, pictures have no frame, which would make them smaller."""
    parts = [*parts, discord.ui.ActionRow(*buttons)]
    if files:
        view = discord.ui.LayoutView(timeout=None)
        for part in parts:
            view.add_item(part)
    else:
        view = _card(*parts)
    view.place = place
    return view, files


async def build_squad(number: int, guild: discord.Guild, drawn: bool = True) -> Built:
    """What a server's players did together in a year. One that isn't ``drawn`` is all words."""
    year = await asyncio.to_thread(of, guild, number)
    state, files = None, []
    if year.squad:
        state = str(Choice("squad", number))
        names = _names(year, guild)
        items, files = await _shown(
            f"Our {_called(number)}", "From every ranked match the bot saw two or more of you play",
            squad_in_words(year, names), squad_art(year), drawn, render_squad, year, names)
    else:
        items = [discord.ui.TextDisplay(
            f"### 🎆 Our {_called(number)}\nNot enough to look back on yet. That takes {MIN_TOGETHER} "
            "ranked matches with two or more of you.")]
    return _message(items, files, [YearButton(Choice("mine", number))], Place('year', state=state))


async def build_mine(user: int, number: int, guild: discord.Guild) -> Built:
    """What one player did in a year."""
    year = await asyncio.to_thread(of, guild, number)
    person = year.people.get(user)
    buttons: list = [YearButton(Choice("squad", number))]
    state, files = None, []
    if person and person.matches >= MIN_PART:
        names = _names(year, guild)
        state = str(Choice("mine", number))
        items, files = await _shown(
            f"{names[user]}'s {_called(number)}", "From every ranked match the bot saw",
            player_in_words(number, person, names), player_art(person), True,
            render_player, number, person, names)
    elif user in await asyncio.to_thread(linked_members, guild):
        items = [discord.ui.TextDisplay(
            f"### 🎆 Your {_called(number)}\nNot enough to look back on yet. That takes {MIN_PART} ranked "
            f"matches, and the bot saw {person.matches if person else 'none'} of yours.")]
    else:
        items = [discord.ui.TextDisplay(
            f"### 🎆 Your {_called(number)}\nLink your Riot account to have a year of your own.")]
        buttons.insert(0, LinkButton())
    return _message(items, files, buttons, Place('year', user, state))


async def post_year(send: Callable, number: int, guild: discord.Guild) -> bool:
    """Post a server's year with ``send``, unless there is too little to tell. A channel that
    doesn't take the pictures gets it in words. Returns whether it was posted."""
    year = await asyncio.to_thread(of, guild, number)
    if year.squad is None:
        return False
    try:
        # It comes once a year, so it can wait for all of its art.
        await asyncio.wait_for(asyncio.to_thread(squad_art(year).fetch, assets), ART_SECONDS)
    except asyncio.TimeoutError:
        pass
    view, files = await build_squad(number, guild)
    try:
        await send(view=view, **({"files": files} if files else {}))
    except SEND_ERRORS as e:
        if not files:
            raise
        log_error("sending the pictures of a year, so it goes out in words", e)
        view, _ = await build_squad(number, guild, drawn=False)
        await send(view=view)
    return True


# ---------------------------------------------------------------------------
# The button
# ---------------------------------------------------------------------------

class YearButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"shooty:year:(?P<choice>(?:mine|squad)-\d{4})"):
    """Leads to the year of whoever presses it, or to everybody's."""

    def __init__(self, choice: Choice) -> None:
        self.choice = choice
        label, emoji = ("My year", "🎆") if choice.whose == "mine" else ("Our year", "👥")
        super().__init__(discord.ui.Button(
            label=label, emoji=emoji, style=discord.ButtonStyle.secondary,
            custom_id=self.id_of(choice)))

    @staticmethod
    def id_of(choice: Choice) -> str:
        return f"shooty:year:{choice}"

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'YearButton':
        return cls(Choice.read(match["choice"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        """What everybody sees stays as it is."""
        menu = interaction.client.get_cog('MenuCommands')
        private = interaction.message and interaction.message.flags.ephemeral
        await (menu.turn if private else menu.open)(
            interaction, Place('year', interaction.user.id, str(self.choice)))


DYNAMIC_ITEMS = (YearButton,)
