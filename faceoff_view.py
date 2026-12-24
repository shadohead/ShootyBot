"""Face-offs: two to five people next to each other, by every stat or by one, over a night, a
match, their last games or everything that is saved.

``/faceoff`` posts one, and so does the button under a session's recap and on the match page,
which first asks in private who is in it. The menu has the same thing about somebody whose
stats are open. The result is the channel's: anybody can switch the stat or the games, which
changes that same message.

Over a night or a match only the matches they were all in count. If there is none, it is about
each one's last games instead, and says so.

All state is in the controls' custom ids, so they outlive restarts. Five Discord ids don't fit
in one, so they have the short id of the group (``insight_stacks``). A night is named by one of
its matches, so yesterday's face-off stays about yesterday.
"""

import asyncio
import re
from collections import Counter
from functools import partial
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

import discord

import coach
import faceoff
import trends
from card_art import Art
from database import database_manager
from faceoff import ALWAYS, LAST, MATCH, MOST, NIGHT, STATS
from faceoff_card import Card, Player, render
from faceoff_lines import EVERYTHING, listed, verdict
from match_card import printable
from menu import Built, Place
from player_facts import RECENT
from player_view import _picture, _update_everyone, linked_members
from replay_view import _card, _plain
from session_card import day
from session_view import nights
from sessions import Played
from trend_view import (Builder, _display_name, _timezone, load_player_data, missing_history_text,
                        post, show)
from utils import log_error
from valorant_client import valorant_client
from valorant_view import LinkButton

GAMES = {NIGHT: "The whole night", MATCH: "One match", LAST: f"Last {RECENT} games",
         ALWAYS: "All time"}
_STATE = r"(?P<games>\w+):(?P<match>[\w-]{0,48}):(?P<stat>\w+)"
_GROUP = r":(?P<group>\d+)"


class State(NamedTuple):
    """What a face-off shows."""
    group: int                  # who is in it
    games: str = NIGHT
    match: str = ""             # one of the night, or the one; the last they all played if empty
    stat: str = EVERYTHING

    def encode(self) -> str:
        return f"{self.games}:{self.match}:{self.stat}:{self.group}"

    @classmethod
    def decode(cls, found: "re.Match") -> "State":
        """Something that isn't there any more becomes what is usual."""
        return cls(int(found["group"]), found["games"] if found["games"] in GAMES else NIGHT,
                   found["match"], found["stat"] if found["stat"] in STATS else EVERYTHING)


# ---------------------------------------------------------------------------
# Looking it up
# ---------------------------------------------------------------------------

class Found(NamedTuple):
    state: State                        # with what was found to be meant
    players: Tuple[int, ...]            # those with games
    games: List[List[dict]]             # each one's, oldest first
    night: Optional[Played]             # that they could look at
    together: Tuple[str, ...]           # its matches with all of them
    apart: bool                         # there was no such match, so it is about something else


def _with_clutches(rows: Dict[int, List[dict]]) -> Dict[int, List[dict]]:
    """Clutches are only in a match's full stats."""
    full = {(puuid, row["match_id"]): row
            for puuid in {row["puuid"] for own in rows.values() for row in own}
            for row in database_manager.get_player_match_stats(puuid, coach.MODE, limit=-1)}

    def joined(row: dict) -> dict:
        found = full.get((row["puuid"], row["match_id"]))
        return {**row, **{key: found[key] or {} for key in ("clutches_attempted", "clutches_won")}
                } if found else row
    return {who: [joined(row) for row in own] for who, own in rows.items()}


def _look_up(state: State, users: Sequence[int], guild: discord.Guild) -> Found:
    """Blocking."""
    accounts = linked_members(guild)
    ranked = {who: coach.ranked_games(database_manager.get_trend_rows(accounts[who]))
              for who in users if who in accounts}
    players = tuple(who for who in users if ranked.get(who))

    def shared(night: Played) -> Tuple[str, ...]:
        return tuple(match for match, rows in night.matches.items() if set(players) <= set(rows))
    every = nights(guild)
    night = next((night for night in every
                  if (state.match in night.matches if state.match else shared(night))), None)
    together = shared(night) if night else ()
    if together and not state.match:
        state = state._replace(match=together[-1])
    chosen = [match for match in together if state.games == NIGHT or match == state.match]
    apart = state.games in (NIGHT, MATCH) and not chosen
    if apart:
        state = state._replace(games=LAST)
    if state.games in (NIGHT, MATCH):
        games = {who: [night.matches[match][who] for match in chosen] for who in players}
    else:
        games = {who: ranked[who][-RECENT:] if state.games == LAST else ranked[who]
                 for who in players}
    return Found(state, players, list(_with_clutches(games).values()), night, together, apart)


def _compared(found: Found, names: Sequence[str]) -> Optional[Card]:
    """Blocking. None when there is nothing to compare."""
    state, games = found.state, found.games
    shared, whole = state.games in (NIGHT, MATCH), state.stat == EVERYTHING
    bouts = faceoff.bouts(games, shared) if whole else list(filter(None, [
        faceoff.bout(state.stat, games, shared)]))
    if not bouts:
        return None
    card = Card(tuple(Player(
        name, Counter(row.get("agent") or "?" for row in own).most_common(1)[0][0],
        "" if shared else faceoff.many(len(own), "game"))
        for name, own in zip(names, games)), tuple(bouts), whole, "")
    return card._replace(verdict=verdict(state.stat, names, card.values, "".join(
        (state.encode(), games[0][-1]["match_id"]))))


# ---------------------------------------------------------------------------
# In words
# ---------------------------------------------------------------------------

def _headline(card: Card, names: Sequence[str]) -> str:
    """The result in one line, which is all a notification shows."""
    found = faceoff.places(card.values)
    what = "" if card.whole else f"{card.bouts[0].stat.label}: "
    if faceoff.winner(card.values) is None:
        return f"{what}{listed([n for n, place in zip(names, found) if place == 1])} are even"
    order = [k for k in sorted(range(len(names)), key=found.__getitem__)
             if card.values[k] is not None]
    score = ""
    if len(names) == 2:
        said = card.values if card.whole else [side.text for side in card.bouts[0].sides]
        score = (" {}-{}" if card.whole else ", {} to {}").format(*(said[k] for k in order))
    return f"{what}{names[order[0]]} beats {listed([names[k] for k in order[1:]])}{score}"


def _about(found: Found, names: Sequence[str]) -> str:
    """Which games it is about, and how many each one has unless that is said by then."""
    when, counts = found.state.games, [len(own) for own in found.games]
    each = "" if set(counts) == {RECENT} else ": " + ", ".join(
        f"{name} {count:,}" for name, count in zip(names, counts))
    if found.apart:
        they = f"These {('two', 'three', 'four', 'five')[len(found.players) - 2]}"
        return (f"{they} weren't in a match together that night" if found.state.match else
                f"{they} have no ranked match together on record") + (
                    f", so this is each one's last {RECENT} games{each}")
    if when == LAST:
        return f"Each one's last {RECENT} ranked games{each}"
    if when == ALWAYS:
        return f"Every ranked game that is saved{each}"
    first = found.games[0][0]
    at = int(coach.started(first).timestamp())
    if when == MATCH:
        return f"{_plain(first.get('map') or 'One match')}, <t:{at}:D>"
    return f"<t:{at}:D>, {faceoff.many(len(found.games[0]), 'game')} together"


def _in_words(card: Card, names: Sequence[str]) -> str:
    """What the picture shows."""
    lines = [f"{_headline(card, names)}. {card.verdict}"]
    for bout in card.bouts:
        lines.append(f"{bout.stat.label}: " + ", ".join(
            f"{name} {side.text}" for name, side in zip(names, bout.sides)))
    return "\n".join(lines)


async def _missing(users: Sequence[int], guild: discord.Guild, client: discord.Client) -> list:
    """A line about everybody without games, and a way to link."""
    lines, unlinked = [], False
    for user in users:
        if guild.get_member(user) is None:
            lines.append(f"**{_plain(_display_name(guild, client, user))}** isn't in this server "
                         "any more.")
            continue
        data = await load_player_data(user, guild, client, sync=False)
        unlinked = unlinked or not data.accounts
        name = _plain(data.name)
        lines.append(f"**{name}** has no ranked games on record yet." if data.puuids else
                     missing_history_text(data._replace(name=name)))
    return ([discord.ui.TextDisplay("\n".join(lines))] if lines else []) + (
        [discord.ui.ActionRow(LinkButton())] if unlinked else [])


# ---------------------------------------------------------------------------
# The result
# ---------------------------------------------------------------------------

async def build_faceoff(state: State, guild: discord.Guild, client: discord.Client,
                        live: bool = False, viewer: int = 0) -> Built:
    """Only a ``live`` one asks Henrik for new games. ``viewer`` is whoever looks at it alone."""
    users = await asyncio.to_thread(database_manager.get_stack_members, state.group)
    if live:
        await _update_everyone(users)
    found = await asyncio.to_thread(_look_up, state, users, guild)
    missing = await _missing([who for who in users if who not in found.players], guild, client)
    items: list = []
    files: List[discord.File] = []
    place = Place("versus", next((who for who in users if who != viewer), 0))
    if len(found.players) > 1:
        names = [_display_name(guild, client, who) for who in found.players]
        plain = [_plain(name) for name in names]
        card = await asyncio.to_thread(
            _compared, found, [printable(name) or f"Player {k}" for k, name in enumerate(names, 1)])
        if card:
            items.append(discord.ui.TextDisplay(
                f"### ⚔️ {_headline(card, plain)}\n-# {_about(found, plain)}"))
            last = found.games[0][-1].get("map")
            agents = [player.agent for player in card.players]
            files = await _picture(items, _in_words(card, names), ("faceoff", card, last),
                                   Art(last, agents, agents), render, card)
        else:
            what = "" if found.state.stat == EVERYTHING else f" {STATS[found.state.stat].label}"
            items.append(discord.ui.TextDisplay(
                f"### ⚔️ Not enough{what} to compare\n-# {_about(found, plain)}. "
                "Try another stat or more games."))
        if live:
            waiting = [row for own in found.games for row in own[-RECENT:]
                       if trends.needs_analysis(row)]
            valorant_client.schedule_rich_backfill(waiting)
        place = place._replace(state=found.state.encode())
        missing += [discord.ui.ActionRow(StatSelect(found.state)),
                    discord.ui.ActionRow(GamesSelect(found.state, found))]
    view = _card(*items, *missing)
    view.place = place
    return view, files


def _group(users: Sequence[int], **chosen: str) -> State:
    """Blocking."""
    return State(database_manager.get_or_create_stack_id(list(users)), **chosen)


def page_builders(me: int, other: int, saved: str, guild: discord.Guild, client: discord.Client
                  ) -> Tuple[Builder, Builder]:
    """The menu's page about somebody else and whoever looks at it, as it was ``saved``."""
    known = re.fullmatch(_STATE + _GROUP, saved)

    async def build(live: bool) -> Built:
        state = State.decode(known) if known else await asyncio.to_thread(_group, (me, other))
        return await build_faceoff(state, guild, client, live, viewer=me)
    return partial(build, True), partial(build, False)


async def post_faceoff(interaction: discord.Interaction, users: Sequence[int], games: str,
                       stat: str, match: str = "", live: bool = True) -> None:
    """Post one for everybody. The interaction has been deferred already."""
    try:
        state = await asyncio.to_thread(partial(
            _group, users, games=games, match=match, stat=stat))
        build = partial(build_faceoff, state, interaction.guild, interaction.client)
        await post(interaction.followup.send, partial(build, live=live), build if live else None)
    except Exception as e:
        log_error("posting a face-off", e)
        await interaction.followup.send("Couldn't draw that just now. Try again in a moment.",
                                        ephemeral=True)


class _Control:
    """What the selects under a face-off have in common."""

    def __init__(self, state: State, select: discord.ui.Select) -> None:
        self.state = state
        super().__init__(select)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(State.decode(match))

    def chosen(self, value: str) -> State:
        raise NotImplementedError

    async def callback(self, interaction: discord.Interaction) -> None:
        await show(interaction, partial(
            build_faceoff, self.chosen(interaction.data["values"][0]), interaction.guild,
            interaction.client, viewer=interaction.user.id), shared=True)


def _stat_options(current: str) -> List[discord.SelectOption]:
    return [discord.SelectOption(label="Everything", value=EVERYTHING, default=current == EVERYTHING,
                                 description="Whoever wins the most stats")] + [
        discord.SelectOption(label=stat.label, value=stat.key, description=stat.rate.meaning,
                             default=stat.key == current) for stat in STATS.values()]


class StatSelect(_Control, discord.ui.DynamicItem[discord.ui.Select],
                 template="shooty:faceoff:stat:" + _STATE + _GROUP):
    KIND = "stat"

    def __init__(self, state: State) -> None:
        super().__init__(state, discord.ui.Select(
            custom_id=f"shooty:faceoff:{self.KIND}:{state.encode()}", placeholder="Stat",
            options=_stat_options(state.stat)))

    def chosen(self, value: str) -> State:
        return self.state._replace(stat=value if value in STATS else EVERYTHING)


class GamesSelect(_Control, discord.ui.DynamicItem[discord.ui.Select],
                  template="shooty:faceoff:games:" + _STATE + _GROUP):
    def __init__(self, state: State, found: Optional[Found] = None) -> None:
        about = {LAST: "Each one's own, together or not", ALWAYS: "Every ranked game that is saved"}
        if found and found.together:
            night = found.night
            one = (next(iter(night.matches[state.match].values()))
                   if state.match in found.together else None)
            when = day(night.start.astimezone(_timezone()))
            about = {NIGHT: f"{when}, {faceoff.many(len(found.together), 'game')} together",
                     **({MATCH: f"{when}, {one.get('map') or 'one of them'}"} if one else {}),
                     **about}
        super().__init__(state, discord.ui.Select(
            custom_id=f"shooty:faceoff:games:{state.encode()}", placeholder="Games",
            options=[discord.SelectOption(label=GAMES[key], value=key, description=words,
                                          default=key == state.games)
                     for key, words in about.items()]))

    def chosen(self, value: str) -> State:
        return self.state._replace(games=value if value in GAMES else NIGHT)


# ---------------------------------------------------------------------------
# Who is in it, asked under a recap
# ---------------------------------------------------------------------------

def _people(state: State, guild: discord.Guild) -> Tuple[int, ...]:
    """Everybody linked who was in the match or on the night. Blocking."""
    night = next((night for night in nights(guild) if state.match in night.matches), None)
    if night is None:
        return ()
    return tuple(sorted(night.matches[state.match])) if state.games == MATCH else night.players


async def build_question(state: State, guild: discord.Guild, client: discord.Client,
                         viewer: int) -> Built:
    """What the button under a recap opens for whoever pressed it."""
    people = await asyncio.to_thread(_people, state, guild)
    if not people:
        return _card(discord.ui.TextDisplay(
            "There is nobody to compare here. It takes two of you with linked accounts.")), []
    names = {who: _display_name(guild, client, who) for who in people}
    return _card(
        discord.ui.TextDisplay("### ⚔️ Face-off\n-# Pick who is in it, and it is posted for everybody."),
        discord.ui.ActionRow(QuestionSelect(state)),
        discord.ui.ActionRow(PeopleSelect(state, names, viewer))), []


class QuestionSelect(StatSelect, template="shooty:faceoff:about:" + _STATE + _GROUP):
    """Which stat it will be about."""
    KIND = "about"

    async def callback(self, interaction: discord.Interaction) -> None:
        await show(interaction, partial(
            build_question, self.chosen(interaction.data["values"][0]), interaction.guild,
            interaction.client, interaction.user.id))


class PeopleSelect(_Control, discord.ui.DynamicItem[discord.ui.Select],
                   template="shooty:faceoff:who:" + _STATE + _GROUP):
    """Posts it for everybody. Whoever was there themselves is always in it."""

    def __init__(self, state: State, names: Optional[Dict[int, str]] = None, viewer: int = 0) -> None:
        others = {who: name for who, name in (names or {0: "-"}).items() if who != viewer}
        there = len(others) < len(names or others)
        super().__init__(state, discord.ui.Select(
            custom_id=f"shooty:faceoff:who:{state.encode()}",
            placeholder="Who do you want to face?" if there else "Who faces whom?",
            min_values=1 if there else min(2, len(others)),
            max_values=min(MOST - there, len(others)),
            options=[discord.SelectOption(label=name[:100], value=str(who))
                     for who, name in others.items()][:25]))        # Discord's limit

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        people = await asyncio.to_thread(_people, self.state, interaction.guild)
        users = {int(who) for who in interaction.data["values"]} | (
            {interaction.user.id} & set(people))
        await post_faceoff(interaction, tuple(users), self.state.games, self.state.stat,
                           self.state.match, live=False)


DYNAMIC_ITEMS = (StatSelect, GamesSelect, QuestionSelect, PeopleSelect)
