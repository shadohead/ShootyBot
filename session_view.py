"""The recap ``/stend`` posts, and ``/shootyhistory``: a channel's sessions, of
which any can be opened as the same recap.

What is saved is shown at once. After a session that just ended, Henrik is
asked for the last matches and what they did to everybody's rank, and the card
is drawn again with that when it took longer than a moment (``trend_view.post``).

All state is in the controls' custom ids, so they outlive restarts.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

import discord

import coach
import coach_recap
import replay_store
import sessions
from coach_recap import Note
from context_manager import context_manager
from database import database_manager
from match_card import printable
from player_card import Gallery
from player_view import Built, _picture
from replay_posts import rounds_button, rounds_link
from replay_view import _card, _plain
from session_card import Entry, day, render_session, render_sessions
from sessions import Climb, Diary, Game, Member, Night, Session
from trend_view import _real_puuids, _timezone, post, show
from utils import SEND_ERRORS, log_error
from valorant_client import RANK_TIERS, valorant_client

ASK_SECONDS = 8                 # for the matches and ranks of a session that just ended
FRESH = timedelta(hours=12)     # after it, there is nothing new to ask for
ROUNDS = 10                     # the most buttons for a match's rounds
PAGE = 8                        # sessions in one list


# ---------------------------------------------------------------------------
# Looking a session up
# ---------------------------------------------------------------------------

Updates = Dict[str, List[dict]]         # by PUUID, the newest first


async def _ask(session: Session) -> Updates:
    """Bring the session's matches up to date. Returns what they did to ranks."""
    def linked() -> Dict[str, dict]:
        return {a["puuid"]: a for user in session.players
                for a in valorant_client.get_all_linked_accounts(user)
                if valorant_client._usable_puuid(a.get("puuid"))}
    accounts = await asyncio.to_thread(linked)
    found = await asyncio.gather(*(valorant_client.get_recent_competitive_updates(
        a["username"], a["tag"], puuid=puuid) for puuid, a in accounts.items()))
    updates = {puuid: rows for puuid, rows in zip(accounts, found) if rows}
    end = (session.end or datetime.now(timezone.utc)) + sessions.AFTER
    played: Dict[str, List[str]] = {}
    for puuid, rows in updates.items():
        for update in rows:
            at = update["started_at"]
            if at and session.start - sessions.BEFORE <= at <= end:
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
            log_error("looking a session's match up", problem)
    return updates


async def _updates(session: Session, live: bool) -> Updates:
    if not live or (session.end and datetime.now(timezone.utc) - session.end > FRESH):
        return {}
    try:
        return await asyncio.wait_for(_ask(session), ASK_SECONDS)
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
        log_error("reading the replay of a session's match", e)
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
    """For the account that played most of the session. Blocking."""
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


def _look_up(session: Session, updates: Updates) -> _Found:
    """Blocking."""
    players = {user: coach_recap.saved_player(user) for user in session.players}
    matches = Diary({user: p.data.rows for user, p in players.items()}).played(session)
    replays = {m: r for m, r in ((m, _saved_replay(m)) for m in matches) if r}
    games = tuple(sessions.game(m, rows, replays.get(m)) for m, rows in matches.items())

    own: Dict[int, List[dict]] = {}
    for rows in matches.values():
        for user, row in rows.items():
            own.setdefault(user, []).append(row)
    others = sessions.teammates(matches, replays)
    # Somebody who linked but never queued is a player like any other.
    whose = {a["puuid"]: a["discord_id"]
             for a in reversed(database_manager.get_linked_accounts(list(others)))}
    for puuid, user in whose.items():
        players[user] = coach_recap.saved_player(user, puuid)
        saved = [r for r in players[user].games
                 if r["puuid"] == puuid and r["match_id"] in matches]
        if saved and user not in own:
            own[user] = saved
            del others[puuid]

    members, playing = [], {}
    for user, rows in own.items():
        player = players[user]
        puuid, account = rows[0]["puuid"], player.data.accounts
        name = next((a["username"] for a in account if a.get("puuid") == puuid), None)
        members.append(sessions.member(user, puuid, name, rows, player.games)._replace(
            climb=_climb(rows, player.games, replays, updates)))
        playing[puuid] = player, {(r["puuid"], r["match_id"]) for r in rows}
    members += [sessions.member(whose.get(puuid), puuid, seen[-1][1], [row for _, _, row in seen])
                for puuid, seen in others.items()]
    return _Found(Night(session, games, sessions.ranked(members, len(games))), playing)


# ---------------------------------------------------------------------------
# One session
# ---------------------------------------------------------------------------

def _clock(at: datetime) -> str:
    return f"{at.astimezone(_timezone()):%I:%M %p}".lstrip("0")


def _players(session: Session) -> str:
    n = len(session.players)
    return f"{n} player{'s' * (n != 1)}"


def _results(games: Sequence[Game]) -> str:
    return ", ".join(f"{n} {one if n == 1 else more}" for n, one, more in zip(
        sessions.tally(games), ("win", "loss", "draw"), ("wins", "losses", "draws")) if n)


def _heading(night: Night) -> str:
    session, games = night.session, night.games
    title = ("Session so far" if session.end is None else
             "Session recap" if games else "Session ended")
    start = int(session.start.timestamp())
    when = f"<t:{start}:D>, <t:{start}:t>"
    # Most sessions are left open for long, and then their end says nothing.
    last = games[-1].started if games else session.start
    if session.end and session.end - last < timedelta(hours=2):
        when += f" to <t:{int(session.end.timestamp())}:t>"
    return (f"### 📊 {title}" + (f": {_results(games)}" if games else "")
            + f"\n-# {_players(session)} · {when}")


def _in_words(night: Night, names: Dict[str, str], notes: Dict[str, Sequence]) -> List[str]:
    lines = []
    for game in night.games:
        result = {True: "Won", False: "Lost"}.get(game.won, "Drew")
        score = f" {game.score[0]}-{game.score[1]}" if game.score else ""
        lines.append(f"{result}{score} on {game.map}")
    for m in night.members:
        numbers = f"{m.line.kills}/{m.line.deaths}/{m.line.assists}, {m.line.acs} ACS"
        if m.usual:
            numbers += f" (usually {m.usual.acs})"
        if m.games < len(night.games):
            numbers += f", {m.games} of {len(night.games)} games"
        if m.climb:
            numbers += f", {m.climb.tier}"
            if m.climb.rr is not None:
                numbers += f" {m.climb.rr:+d} RR"
        lines.append(f"{names[m.puuid]}: {numbers}")
        lines += [note.words() for note in notes.get(m.puuid, ())]
    return lines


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


def _nothing(night: Night) -> str:
    unlinked = sum(not valorant_client.get_all_linked_accounts(user)
                   for user in night.session.players)
    return "No ranked games this time." + (
        "\n-# `/shootylink` makes your games show up here." if unlinked else "")


async def build_session(session_id: str, guild: Optional[discord.Guild], client: discord.Client,
                        live: bool = True, drawn: bool = True,
                        page: Optional[int] = None) -> Built:
    """A session's recap. Only a ``live`` one asks Henrik, and one that isn't
    ``drawn`` is all words. ``page`` is of the list it was opened from."""
    session = await asyncio.to_thread(sessions.find, database_manager, session_id)
    if session is None:
        return _card(discord.ui.TextDisplay("This session isn't saved any more.")), []
    session = _with_queue(session)
    updates = await _updates(session, live)
    night, playing = await asyncio.to_thread(_look_up, session, updates)
    items: list = [discord.ui.TextDisplay(_heading(night))]
    files: List[discord.File] = []
    if night.games:
        told = await coach_recap.about(playing, client if live else None)
        notes = {m.puuid: tuple(_moved(m.climb)) + told.get(m.puuid, ()) for m in night.members}
        names = {m.puuid: _called(m, guild, client) for m in night.members}
        words = "\n".join(_in_words(night, names, notes))
        if drawn:
            files = await _picture(
                items, _plain(words), ("session", night, *names.items(), *notes.items()),
                Gallery(night.games[-1].map, [night.members[0].agent],
                        [m.agent for m in night.members], maps=[g.map for g in night.games]),
                render_session, night, names, notes, session.start.astimezone(_timezone()))
        else:
            items.append(discord.ui.TextDisplay(_plain(words)[:3500]))
        buttons = await asyncio.to_thread(_rounds, night, guild)
        items += [discord.ui.ActionRow(*buttons[k:k + 5]) for k in range(0, len(buttons), 5)]
        if any(m.user is None for m in night.members):
            items.append(discord.ui.TextDisplay("-# Missing your usual and your rank? `/shootylink`"))
    else:
        items.append(discord.ui.TextDisplay(await asyncio.to_thread(_nothing, night)))
    if page is not None:
        items.append(discord.ui.ActionRow(
            SessionsButton(session.channel_id, page, label="All sessions", emoji="↩️")))
    return _card(*items), files


def _rounds(night: Night, guild: Optional[discord.Guild]) -> List[discord.ui.Item]:
    """A button to each match's rounds, numbered as on the picture. Blocking."""
    found = []
    for number, game in enumerate(night.games[:ROUNDS], 1):
        link = rounds_link(game.match_id, guild) if guild else None
        if link or game.score:          # the score is from a saved replay
            found.append(rounds_button(game.match_id, link, f"{number}. {game.map}"))
    return found


def _with_queue(session: Session) -> Session:
    """Who plays in a running session is only written down when it ends."""
    context = context_manager.contexts.get(session.channel_id)
    if session.end or not context or context.current_session_id != session.id:
        return session
    queued = {user.id for user in context.bot_soloq_user_set | context.bot_fullstack_user_set
              if not getattr(user, "bot", False)}
    return session._replace(players=tuple(sorted(queued.union(session.players))))


async def post_recap(send, session_id: str, guild: Optional[discord.Guild],
                     client: discord.Client) -> None:
    """Post the recap of a session that just ended with ``send``. A channel that
    doesn't take the picture gets it in words."""
    build = partial(build_session, session_id, guild, client)

    async def sent(**message):
        try:
            return await send(**message)
        except SEND_ERRORS as e:
            if "files" not in message:
                raise
            log_error("sending a session's picture, so its recap goes out in words", e)
            view, _ = await build(drawn=False)
            return await send(view=view)
    await post(sent, build, partial(build, live=False))


# ---------------------------------------------------------------------------
# A channel's sessions
# ---------------------------------------------------------------------------

class _Listed(NamedTuple):
    session: Session
    games: Tuple[Game, ...]
    agent: str                          # the best player's


def _list(channel_id: int) -> Tuple[List[_Listed], List[Session]]:
    """The sessions with matches and those without, newest first. Blocking."""
    every = [_with_queue(s) for s in sessions.of_channel(database_manager, channel_id)]
    diary = Diary({user: database_manager.get_trend_rows(
        _real_puuids(valorant_client.get_all_linked_accounts(user)))
        for user in {user for s in every for user in s.players}})
    listed, empty = [], []
    for session in every:
        matches = diary.played(session)
        if not matches:
            empty.append(session)
            continue
        own: Dict[int, List[dict]] = {}
        for rows in matches.values():
            for user, row in rows.items():
                own.setdefault(user, []).append(row)
        best = sessions.ranked((sessions.member(user, "", None, rows)
                                for user, rows in own.items()), len(matches))
        listed.append(_Listed(session, tuple(sessions.game(m, rows) for m, rows in matches.items()),
                              best[0].agent))
    return listed, empty


async def build_list(channel_id: int, page: int, guild: Optional[discord.Guild],
                     client: discord.Client) -> Built:
    """One page of a channel's sessions."""
    listed, empty = await asyncio.to_thread(_list, channel_id)
    if not listed:
        return _card(discord.ui.TextDisplay(
            "### 📊 Sessions\n" + ("No session in this channel had ranked games yet." if empty else
                                   "None in this channel yet. `/st` starts one."))), []
    pages = -(-len(listed) // PAGE)
    page = max(0, min(page, pages - 1))
    shown = listed[page * PAGE:(page + 1) * PAGE]
    entries = [Entry(day(s.start.astimezone(_timezone())), f"{_clock(s.start)} · {_players(s)}",
                     tuple(g.won for g in games), agent) for s, games, agent in shown]
    words = "\n".join(f"{e.day}, {e.under}: {_results(s.games)}" for e, s in zip(entries, shown))
    items: list = [discord.ui.TextDisplay(
        "### 📊 Sessions" + (f"\n-# Page {page + 1} of {pages}" if pages > 1 else ""))]
    files = await _picture(items, words, ("sessions", *entries),
                           Gallery(agents=[e.agent for e in entries]), render_sessions, entries)
    items.append(discord.ui.ActionRow(SessionSelect(
        channel_id, page, [_option(entry, s, guild) for entry, s in zip(entries, shown)])))
    if pages > 1:
        items.append(discord.ui.ActionRow(
            SessionsButton(channel_id, page - 1, label="Newer", disabled=page == 0),
            SessionsButton(channel_id, page + 1, label="Older", disabled=page == pages - 1)))
    newest = listed[page * PAGE - 1].session.start if page else None
    quiet = sum(s.start > shown[-1].session.start and (newest is None or s.start < newest)
                for s in empty)
    if quiet:
        items.append(discord.ui.TextDisplay(
            f"-# {quiet} more in that time had no ranked games"))
    return _card(*items), files


def _option(entry: Entry, listed: _Listed, guild: Optional[discord.Guild]) -> discord.SelectOption:
    session, games, _ = listed
    starter = guild.get_member(session.started_by) if guild else None
    about = ", ".join(dict.fromkeys(g.map for g in games))
    if starter:
        about += f" · started by {starter.display_name}"
    return discord.SelectOption(label=f"{entry.day}, {_clock(session.start)}: {_results(games)}",
                                value=session.id, description=about[:100])


class SessionSelect(discord.ui.DynamicItem[discord.ui.Select],
                    template=r"shooty:session:open:(?P<channel>\d+):(?P<page>\d+)"):
    """Opens one of the sessions in a list."""

    def __init__(self, channel_id: int, page: int,
                 options: Sequence[discord.SelectOption] = ()) -> None:
        self.channel_id, self.page = channel_id, page
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:session:open:{channel_id}:{page}", placeholder="Open a session",
            options=list(options) or [discord.SelectOption(label="-")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["channel"]), int(match["page"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        build = partial(build_session, interaction.data["values"][0], interaction.guild,
                        interaction.client, page=self.page)
        await show(interaction, build, partial(build, live=False))


class SessionsButton(discord.ui.DynamicItem[discord.ui.Button],
                     template=r"shooty:session:list:(?P<channel>\d+):(?P<page>-?\d+)"):
    """Goes to a page of the list."""

    def __init__(self, channel_id: int, page: int, **button: Any) -> None:
        self.channel_id, self.page = channel_id, page
        super().__init__(discord.ui.Button(
            custom_id=f"shooty:session:list:{channel_id}:{page}", **button))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["channel"]), int(match["page"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await show(interaction, lambda: build_list(
            self.channel_id, self.page, interaction.guild, interaction.client))


DYNAMIC_ITEMS = (SessionSelect, SessionsButton)
