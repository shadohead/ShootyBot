"""The recap of a night, and the list of a server's nights, of which any can be
opened as the same recap. Everybody knows them as sessions, so that is what the
cards call them.

What is saved is shown at once. For a night that just ended, Henrik is asked
for the last matches and what they did to everybody's rank, and the card is
drawn again with that when it took longer than a moment (``trend_view.post``).
When a recap is posted, and where, is up to ``night_recaps``.

All state is in the controls' custom ids, so they outlive restarts.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

import discord

import coach
import coach_recap
import replay_store
import sessions
from coach_recap import Note
from database import database_manager
from faceoff import NIGHT
from match_card import described, printable
from match_squad import someone_to_link
from menu import FaceoffButton, MenuButton, Place
from player_card import Gallery
from player_view import Built, _drawn, _picture, linked_members
from recap_message import galleries
from replay_assets import assets
from replay_posts import rounds_button, rounds_link
from replay_view import _card, _plain
from session_card import Entry, day, render_session, render_sessions
from sessions import Climb, Game, Member, Night, Played
from trend_view import _timezone, post, show
from trends import parse_started_at
from utils import SEND_ERRORS, log_error
from valorant_client import RANK_TIERS, valorant_client
from valorant_view import LinkButton

ASK_SECONDS = 8                 # for the matches and ranks of a night that just ended
FRESH = timedelta(hours=12)     # after it, there is nothing new to ask for
ROUNDS = 10                     # the most buttons for a match's rounds
PAGE = 8                        # nights in one list


# ---------------------------------------------------------------------------
# Looking a night up
# ---------------------------------------------------------------------------

def nights(guild: Optional[discord.Guild]) -> List[Played]:
    """A server's nights, the newest first. Blocking."""
    return sessions.nights({user: database_manager.get_trend_rows(puuids)
                            for user, puuids in linked_members(guild).items()})


def find(key: str, guild: Optional[discord.Guild]) -> Optional[Played]:
    """The night with this match in it. Blocking."""
    every = nights(guild)
    found = next((night for night in every if key in night.matches), None)
    if found is None:
        # A list from before there were nights has the ids of /st sessions.
        saved = database_manager.get_session(key) or {}
        start = parse_started_at(saved.get("start_time"))
        end = parse_started_at(saved.get("end_time")) or datetime.now(timezone.utc)
        found = next((night for night in reversed(every)
                      if start and start <= night.last_start and night.start <= end), None)
    return found


Updates = Dict[str, List[dict]]         # by PUUID, the newest first


async def ask(users: Iterable[int], since: datetime) -> Updates:
    """Bring these players' matches up to date. Returns what they did to ranks."""
    def linked() -> Dict[str, dict]:
        return {a["puuid"]: a for user in users
                for a in valorant_client.get_all_linked_accounts(user)
                if valorant_client._usable_puuid(a.get("puuid"))}
    accounts = await asyncio.to_thread(linked)
    found = await asyncio.gather(*(valorant_client.get_recent_competitive_updates(
        a["username"], a["tag"], puuid=puuid) for puuid, a in accounts.items()))
    updates = {puuid: rows for puuid, rows in zip(accounts, found) if rows}
    played: Dict[str, List[str]] = {}
    for puuid, rows in updates.items():
        for update in rows:
            if update["started_at"] and update["started_at"] >= since:
                played.setdefault(update["match_id"], []).append(puuid)

    def missing() -> Dict[str, List[str]]:
        known = {(r["puuid"], r["match_id"]) for r in database_manager.get_trend_rows(
            list(accounts)) if r.get("has_rich")}
        return {m: who for m, who in played.items() if not known.issuperset((p, m) for p in who)}
    waiting = await asyncio.to_thread(missing)
    for problem in await asyncio.gather(
            *(valorant_client.analyse_match(m, who) for m, who in waiting.items()),
            return_exceptions=True):
        if isinstance(problem, Exception):
            log_error("looking a night's match up", problem)
    return updates


async def ask_briefly(users: Iterable[int], since: datetime) -> Updates:
    """``ask``, for only so long."""
    try:
        return await asyncio.wait_for(ask(users, since), ASK_SECONDS)
    except asyncio.TimeoutError:
        logging.info("A session's recap goes out with what is saved")
    except Exception as e:
        log_error("bringing a session up to date", e)
    return {}


def _saved_replay(match_id: str) -> Optional[dict]:
    try:
        return replay_store.saved(database_manager, match_id,
                                  valorant_client._attacking_team_by_round)
    except Exception as e:
        log_error("reading the replay of a night's match", e)
        return None


def _rank_in(replay: Optional[dict], puuid: str) -> Optional[str]:
    """The rank an account went into a match with."""
    for player, totals in zip((replay or {}).get("players", ()), (replay or {}).get("totals", ())):
        if player[0] == puuid:
            return (totals or {}).get("rank")
    return None


class _Found(NamedTuple):
    night: Night
    playing: Dict[str, Tuple[Any, coach_recap.Games]]   # for the coach, by PUUID


def _climb(rows: Sequence[dict], history: Sequence[dict], replays: Dict[str, dict],
           updates: Updates) -> Optional[Climb]:
    """For the account that played most of the night. Blocking."""
    puuids = [r["puuid"] for r in rows]
    puuid = max(puuids, key=puuids.count)
    played = [r for r in rows if r["puuid"] == puuid]
    after = None
    if puuid not in updates:
        last = coach.started(played[-1])
        following = next((r for r in history if r["puuid"] == puuid
                          and coach.started(r) > last), None)
        after = following and _rank_in(_saved_replay(following["match_id"]), puuid)
    return sessions.climb(updates.get(puuid), [r["match_id"] for r in played],
                          _rank_in(replays.get(played[0]["match_id"]), puuid), after)


def _look_up(night: Played, updates: Updates) -> _Found:
    """Blocking."""
    matches = night.matches
    replays = {m: r for m, r in ((m, _saved_replay(m)) for m in matches) if r}
    games = tuple(sessions.game(m, rows, replays.get(m)) for m, rows in matches.items())

    own: Dict[int, List[dict]] = {}
    for rows in matches.values():
        for user, row in rows.items():
            own.setdefault(user, []).append(row)
    members, playing = [], {}
    for user, rows in own.items():
        puuid = rows[0]["puuid"]
        player = coach_recap.saved_player(user, puuid)
        name = next((a["username"] for a in player.data.accounts if a.get("puuid") == puuid), None)
        members.append(sessions.member(user, puuid, name, rows, player.games, assets.agent_role)
                       ._replace(climb=_climb(rows, player.games, replays, updates)))
        playing[puuid] = player, {(r["puuid"], r["match_id"]) for r in rows}

    others = sessions.teammates(matches, replays)
    # Somebody who linked, but whose games aren't saved yet.
    whose = {a["puuid"]: a["discord_id"]
             for a in reversed(database_manager.get_linked_accounts(list(others)))}
    members += [sessions.member(whose.get(puuid), puuid, seen[-1][1], [row for _, _, row in seen])
                for puuid, seen in others.items()]
    return _Found(Night(night.start, night.end, games, sessions.ranked(members, len(games))),
                  playing)


# ---------------------------------------------------------------------------
# One night
# ---------------------------------------------------------------------------

def _clock(at: datetime) -> str:
    return f"{at.astimezone(_timezone()):%I:%M %p}".lstrip("0")


def _results(games: Sequence[Game]) -> str:
    return ", ".join(f"{n} {one if n == 1 else more}" for n, one, more in zip(
        sessions.tally(games), ("win", "loss", "draw"), ("wins", "losses", "draws")) if n)


def _heading(night: Night) -> str:
    start, end = int(night.start.timestamp()), int(night.end.timestamp())
    return (f"### 📊 Session recap: {_results(night.games)}\n"
            f"-# <t:{start}:D>, <t:{start}:t> to <t:{end}:t>")


def _in_words(night: Night, names: Dict[str, str], notes: Dict[str, Sequence]) -> List[str]:
    """What the pictures show: all the matches, and then a text for each player."""
    lines = []
    for game in night.games:
        result = {True: "Won", False: "Lost"}.get(game.won, "Drew")
        score = f" {game.score[0]}-{game.score[1]}" if game.score else ""
        lines.append(f"{result}{score} on {game.map}")
    texts = ["\n".join(lines)]
    for m in night.members:
        numbers = f"{m.line.kills}/{m.line.deaths}/{m.line.assists}, {m.line.acs} ACS"
        for way, words in ((1, "above"), (-1, "below")):
            stats = [key.upper() for key, moved in m.moved if moved == way]
            if stats:
                numbers += f", {' and '.join(stats)} far {words} their usual"
        if m.games < len(night.games):
            numbers += f", {m.games} of {len(night.games)} games"
        if m.climb:
            numbers += f", {m.climb.tier}"
            if m.climb.rr is not None:
                numbers += f" {m.climb.rr:+d} RR"
        texts.append("\n".join((f"{names[m.puuid]}: {numbers}",
                                *(note.words() for note in notes.get(m.puuid, ())))))
    return texts


_TIERS = {name: tier for tier, name in RANK_TIERS.items()}


def _moved(climb: Optional[Climb]) -> List[Note]:
    """A line for a rank that is another one now."""
    if climb is None or climb.before is None or climb.before == climb.tier:
        return []
    if _TIERS.get(climb.tier, 0) > _TIERS.get(climb.before, 0):
        return [Note("up", f"Ranked up: {climb.before} → {climb.tier}")]
    return [Note("down", f"Down to {climb.tier} from {climb.before}")]


def _called(m: Member, guild: Optional[discord.Guild], client: discord.Client) -> str:
    """A name the font can draw. Somebody from another server goes by their Riot name."""
    user = m.user and (guild.get_member if guild else client.get_user)(m.user)
    return printable(user.display_name if user else None) or printable(m.name) or m.agent


async def build_night(key: str, guild: Optional[discord.Guild], client: discord.Client,
                      live: bool = True, drawn: bool = True,
                      page: Optional[int] = None) -> Built:
    """The recap of the night with the match ``key`` in it. Only a ``live`` one asks
    Henrik, and one that isn't ``drawn`` is all words. ``page`` is of the list it
    was opened from."""
    played = await asyncio.to_thread(find, key, guild)
    if played is None:
        return _card(discord.ui.TextDisplay("These matches aren't saved any more.")), []
    updates: Updates = {}
    if live and datetime.now(timezone.utc) - played.last_start < FRESH:
        updates = await ask_briefly(played.players, played.start)
        played = await asyncio.to_thread(find, key, guild) or played
    night, playing = await asyncio.to_thread(_look_up, played, updates)
    told = await coach_recap.about(playing, client if live else None)
    notes = {m.puuid: tuple(_moved(m.climb)) + told.get(m.puuid, ()) for m in night.members}
    names = {m.puuid: _called(m, guild, client) for m in night.members}
    words = _in_words(night, names, notes)
    panels = drawn and await _drawn(
        ("session", night, *names.items(), *notes.items()),
        Gallery(night.games[-1].map, [night.members[0].agent],
                [m.agent for m in night.members], maps=[g.map for g in night.games]),
        render_session, night, names, notes, night.start.astimezone(_timezone()))
    pictures, files = galleries(described(panels or (), words), "session")
    items = [discord.ui.TextDisplay(_heading(night)), *pictures]
    if not files:
        items.append(discord.ui.TextDisplay(_plain("\n".join(words))[:3500]))
    buttons = await asyncio.to_thread(_rounds, night, guild)
    items += [discord.ui.ActionRow(*buttons[k:k + 5]) for k in range(0, len(buttons), 5)]
    if page is None:
        more = [MenuButton(), FaceoffButton(NIGHT, played.last)]
        if any(m.user is None for m in night.members) and await asyncio.to_thread(
                someone_to_link, guild, played.players):
            more.append(LinkButton(discord.ButtonStyle.secondary))
        items.append(discord.ui.ActionRow(*more))
    else:
        items.append(discord.ui.ActionRow(
            SessionsButton(page, label="All sessions", emoji="↩️"),
            FaceoffButton(NIGHT, played.last)))
    view = _card(*items)
    view.place = Place('sessions', state=played.last)
    return view, files


def _rounds(night: Night, guild: Optional[discord.Guild]) -> List[discord.ui.Item]:
    """A button to each match's rounds, numbered as on the picture. Blocking."""
    found = []
    for number, game in enumerate(night.games[:ROUNDS], 1):
        link = rounds_link(game.match_id, guild) if guild else None
        if link or game.score:          # the score is from a saved replay
            found.append(rounds_button(game.match_id, link, f"{number}. {game.map}"))
    return found


async def post_night(send, key: str, guild: discord.Guild, client: discord.Client
                     ) -> discord.Message:
    """Post a night's recap with ``send``. A channel that doesn't take the picture
    gets it in words."""
    build = partial(build_night, key, guild, client)

    async def sent(**message):
        try:
            return await send(**message)
        except SEND_ERRORS as e:
            if "files" not in message:
                raise
            log_error("sending a session's picture, so its recap goes out in words", e)
            view, _ = await build(drawn=False)
            return await send(view=view)
    return await post(sent, build, partial(build, live=False))


# ---------------------------------------------------------------------------
# All of them
# ---------------------------------------------------------------------------

def _best(night: Played) -> str:
    """The agent of the best player. Blocking."""
    own: Dict[int, List[dict]] = {}
    for rows in night.matches.values():
        for user, row in rows.items():
            own.setdefault(user, []).append(row)
    return sessions.ranked((sessions.member(user, "", None, rows) for user, rows in own.items()),
                           len(night.matches))[0].agent


async def build_list(page: int, guild: Optional[discord.Guild], client: discord.Client) -> Built:
    """One page of a server's nights."""
    every = await asyncio.to_thread(nights, guild)
    if not every:
        view = _card(discord.ui.TextDisplay(
            "### 📊 Sessions\nNone yet. As soon as two of you with a linked Riot account play "
            "ranked together, it shows up here by itself."))
        view.place = Place('sessions')
        return view, []
    pages = -(-len(every) // PAGE)
    page = max(0, min(page, pages - 1))
    shown = every[page * PAGE:(page + 1) * PAGE]
    games = [[sessions.game(m, rows) for m, rows in night.matches.items()] for night in shown]
    entries = [Entry(day(night.start.astimezone(_timezone())),
                     f"{_clock(night.start)} to {_clock(night.end)}",
                     tuple(g.won for g in played), _best(night))
               for night, played in zip(shown, games)]
    words = "\n".join(f"{e.day}, {e.under}: {_results(g)}" for e, g in zip(entries, games))
    items: list = [discord.ui.TextDisplay(
        "### 📊 Sessions" + (f"\n-# Page {page + 1} of {pages}" if pages > 1 else ""))]
    files = await _picture(items, words, ("sessions", *entries),
                           Gallery(agents=[e.agent for e in entries]), render_sessions, entries)
    items.append(discord.ui.ActionRow(SessionSelect(
        page, [_option(*each, guild) for each in zip(entries, shown, games)])))
    if pages > 1:
        items.append(discord.ui.ActionRow(
            SessionsButton(page - 1, label="Newer", disabled=page == 0),
            SessionsButton(page + 1, label="Older", disabled=page == pages - 1)))
    view = _card(*items)
    view.place = Place('sessions', state=str(page))
    return view, files


def _option(entry: Entry, night: Played, games: Sequence[Game],
            guild: Optional[discord.Guild]) -> discord.SelectOption:
    who = [guild.get_member(user) for user in night.players] if guild else []
    about = " · ".join(filter(None, (", ".join(dict.fromkeys(g.map for g in games)),
                                     ", ".join(m.display_name for m in who if m))))
    return discord.SelectOption(label=f"{entry.day}, {_clock(night.start)}: {_results(games)}",
                                value=night.last, description=about[:100])


class SessionSelect(discord.ui.DynamicItem[discord.ui.Select],
                    template=r"shooty:session:open:(?:\d+:)?(?P<page>\d+)"):  # the channel, once
    """Opens one of the nights in a list."""

    def __init__(self, page: int, options: Sequence[discord.SelectOption] = ()) -> None:
        self.page = page
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:session:open:{page}", placeholder="Open a session",
            options=list(options) or [discord.SelectOption(label="-")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["page"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        build = partial(build_night, interaction.data["values"][0], interaction.guild,
                        interaction.client, page=self.page)
        await show(interaction, build, partial(build, live=False))


class SessionsButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"shooty:session:list:(?:\d+:)?(?P<page>-?\d+)"):
    """Goes to a page of the list."""

    def __init__(self, page: int, **button: Any) -> None:
        self.page = page
        super().__init__(discord.ui.Button(custom_id=f"shooty:session:list:{page}", **button))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["page"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await show(interaction, lambda: build_list(
            self.page, interaction.guild, interaction.client))


DYNAMIC_ITEMS = (SessionSelect, SessionsButton)
