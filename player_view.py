"""A player's card, two players next to each other, and the leaderboard: a
picture each, from the games that are already saved.

The saved games are shown at once. Henrik is asked for the rank and the newest
games meanwhile, and the card is drawn again when that took longer than a
moment (``trend_view.post``). So a slow or missing API never holds one up, it
only leaves the rank out.

All state is in the controls' custom ids, so they outlive restarts.
"""

import asyncio
import logging
from collections import Counter
from functools import lru_cache, partial
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple
from urllib.parse import quote

import discord

import chart_runtime
import coach
import player_card
import player_facts as facts
import replay_store
import trends
from config import VALORANT_WEAPONS
from data_manager import data_manager
from database import database_manager
from match_awards import Award, accolades
from match_card import printable
from match_facts import Facts
from menu import Place
from player_card import Entry, Fighter, Gallery, Overview, Rank
from replay_assets import assets
from replay_view import _card, _plain
from trend_view import (Builder, PlayerData, _display_name, load_player_data, missing_history_text,
                        post, show)
from utils import log_error
from valorant_client import valorant_client
from valorant_view import LinkButton

Built = Tuple[discord.ui.LayoutView, List[discord.File]]

PICTURE = "player.jpg"
ART_SECONDS = 3                 # to wait for pictures that aren't saved yet
SYNCS = 5                       # accounts brought up to date at the same time
STRIP = 10                      # games in the row at the top
PLACES = 100                    # games the agents and maps are counted over
AGENTS, MAPS, AWARDS, BOARD = 6, 10, 3, 10      # the most rows of each
VIEWS = {"overview": "Overview", "places": "Agents, maps", "arsenal": "Guns"}


# ---------------------------------------------------------------------------
# A player's games
# ---------------------------------------------------------------------------

class Player(NamedTuple):
    id: int
    data: PlayerData
    games: List[dict]           # full-length competitive ones, oldest first
    main: str                   # the agent played most lately

    @property
    def called(self) -> str:
        """Their name as the font can draw it."""
        return (printable(self.data.name) or printable(self.data.accounts[0]["username"])
                or "Player")


async def _load(user_id: int, guild: Optional[discord.Guild], client: discord.Client,
                live: bool) -> Player:
    """``live`` brings their games up to date first."""
    data = await load_player_data(user_id, guild, client, sync=live)
    games = coach.ranked_games(data.rows)
    main = Counter(g["agent"] for g in games[-facts.RECENT:] if g.get("agent")).most_common(1)
    return Player(user_id, data, games, main[0][0] if main else "")


def _detailed(puuids: Sequence[str], games: Sequence[dict]) -> List[dict]:
    """Blocking. The analysed ones of the newest games, with guns and clutches."""
    rows = [row for puuid in puuids for row in database_manager.get_player_match_stats(
        puuid, coach.MODE, trends.ANALYSED_GAMES)]
    return facts.detailed(games[-trends.ANALYSED_GAMES:], rows)


def _nothing(player: Player) -> Optional[Built]:
    """What to say when there is nothing to draw."""
    words = missing_history_text(player.data)
    if words is None and not player.games:
        words = (f"**{_plain(player.data.name)}** has no finished competitive games yet.\n"
                 "-# **Trends** in the menu shows every other mode.")
    if words is None:
        return None
    link = [discord.ui.ActionRow(LinkButton())] if not player.data.accounts else []
    view = _card(discord.ui.TextDisplay(words), *link)
    view.place = Place('stats', player.id)
    return view, []


async def _rank(account: dict) -> Optional[Rank]:
    found = await valorant_client.get_mmr(account["username"], account["tag"],
                                          puuid=account.get("puuid"))
    if not found or not found.get("tier") or found["tier"] == "Unrated":
        return None
    return Rank(found["tier"], found["rr"], found["rr_change"], found["peak"])


async def _ranks(user_id: int, live: bool) -> Dict[str, Rank]:
    """By account name, the primary account first."""
    if not live:
        return {}
    accounts = sorted(valorant_client.get_all_linked_accounts(user_id),
                      key=lambda a: not a.get("primary"))
    found = await asyncio.gather(*map(_rank, accounts))
    return {_riot_id(a): rank for a, rank in zip(accounts, found) if rank}


def _riot_id(account: dict) -> str:
    return f"{account['username']}#{account['tag']}"


def _accounts(player: Player, ranks: Dict[str, Rank]) -> str:
    """A link to each account, and the ranks that aren't on the picture."""
    lines = []
    for account in player.data.accounts:
        name = _riot_id(account)
        line = (f"[{_plain(name)}](https://tracker.gg/valorant/profile/riot/"
                f"{quote(name, safe='')}/overview)")
        if name in list(ranks)[1:]:
            rank = ranks[name]
            line += f" {rank.tier}" + (f", {rank.rr} RR" if rank.rr is not None else "")
        lines.append(line)
    return "-# " + "  ·  ".join(lines)


# ---------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------

async def _drawn(key: Optional[tuple], art: Gallery, draw: Callable, *spec: Any) -> Any:
    """What ``draw`` makes of ``spec``, or None when it can't be drawn. The
    ``key`` is what it depends on, or None for one that must not be kept."""
    try:
        await asyncio.wait_for(asyncio.to_thread(art.fetch, assets), ART_SECONDS)
    except asyncio.TimeoutError:
        logging.info("Drawing a player without all of the art")
        key = None              # it is all there next time
    try:
        return await chart_runtime.render_cached(key, draw, *spec, art)
    except Exception as e:
        log_error("drawing a player", e)
        return None


async def _picture(items: list, words: str, key: Optional[tuple], art: Gallery,
                   draw: Callable, *spec: Any) -> List[discord.File]:
    """Put a picture on the card, or what it says when it can't be drawn."""
    picture = await _drawn(key, art, draw, *spec)
    if picture is None:
        items.append(discord.ui.TextDisplay(words))
        return []
    items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(
        f"attachment://{PICTURE}", description=words[:1024])))
    return [discord.File(picture, filename=PICTURE)]


def _version(*players: Player) -> Optional[tuple]:
    """Changes whenever one of the players has other games than before."""
    if not all(isinstance(p.data.rows, trends.TrendRows) for p in players):
        return None
    return tuple((p.called, p.data.rows.generations) for p in players)


def _backdrop(player: Player) -> Optional[str]:
    return player.games[-1].get("map")


# ---------------------------------------------------------------------------
# One player
# ---------------------------------------------------------------------------

@lru_cache(maxsize=512)
def _awards_of(match_id: str) -> Dict[str, Tuple[Award, ...]]:
    """Blocking. What was on a match's card about everyone, by PUUID. Raises LookupError
    without a saved replay, so that one is looked for again next time."""
    replay = replay_store.load(database_manager, match_id)
    if replay is None:
        raise LookupError(match_id)
    match, given = Facts(replay), {}
    for team in set(match.team):
        for i, theirs in accolades(match, team, match.ranked(team), match.agent.__getitem__).items():
            if i is not None:
                given[replay["players"][i][0]] = theirs
    return given


def _tally(games: Sequence[dict]) -> List[Tuple[str, int, str]]:
    """Blocking. The awards a player had most, with what the last one was for."""
    times: Counter = Counter()
    last = {}
    for game in games:
        try:
            theirs = _awards_of(game["match_id"]).get(game["puuid"], ())
        except LookupError:
            continue
        for award in theirs:
            if award.key != "support":              # everyone else's leftovers
                times[award.title] += 1
                last[award.title] = award.text
    return [(title, n, last[title]) for title, n in times.most_common(AWARDS)]


async def _overview(player: Player, rank: Optional[Rank], items: list) -> List[discord.File]:
    games = player.games
    forms = {id(game): form for game, form in coach.recent_form(games, STRIP)}
    last = [(game, forms.get(id(game))) for game in games[-STRIP:]]
    stats = facts.overview(games)
    recent = min(facts.RECENT, len(games))
    behind = min(len(games), coach.BASELINE_GAMES)
    card = Overview(player.called, rank, player.main, last, facts.streaks(games), recent,
                    behind if behind - recent >= coach.MIN_USUAL_GAMES else 0, stats)
    words = [f"{player.data.name}, last {recent} games"]
    if rank:
        words[0] += f", {rank.tier}" + (f" {rank.rr} RR" if rank.rr is not None else "")
    for stat in stats:
        line = f"{stat.measure.label}: {stat.measure.text(stat.value)}"
        if stat.usual is not None:
            line += f", usually {stat.measure.text(stat.usual)}"
        words.append(line + {1: " (up)", -1: " (to work on)"}.get(stat.notable, ""))
    version = _version(player)
    return await _picture(
        items, "\n".join(words), version and ("overview", version, rank),
        Gallery(_backdrop(player), [player.main], [g.get("agent") for g in games[-STRIP:]]),
        player_card.render_overview, card)


async def _places(player: Player, rank: Optional[Rank], items: list) -> List[discord.File]:
    games = player.games[-PLACES:]
    agents = facts.grouped("agent", games)[:AGENTS]
    maps = facts.grouped("map", games)[:MAPS]
    words = [f"{player.data.name}, last {len(games)} games"]
    words += [f"{g.name}: won {g.record}" for g in agents + maps]
    version = _version(player)
    return await _picture(
        items, "\n".join(words), version and ("places", version),
        Gallery(_backdrop(player), [player.main], [g.name for g in agents],
                maps=[g.name for g in maps]),
        player_card.render_places, player.called, player.main, len(games), agents, maps)


async def _arsenal(player: Player, rank: Optional[Rank], items: list) -> List[discord.File]:
    arsenal = facts.arsenal(await asyncio.to_thread(_detailed, player.data.puuids, player.games))
    if arsenal is None:
        items.append(discord.ui.TextDisplay(
            f"**No guns to show for {_plain(player.data.name)} yet.**\n"
            "-# Their games are being looked at round by round. Try again in a few minutes."))
        return []
    given = await asyncio.to_thread(_tally, player.games[-facts.RECENT:])
    sessions = data_manager.get_user(player.id).total_sessions
    words = [f"{player.data.name}, {arsenal.games} games"]
    words += [f"{gun}: {kills} kills" for gun, kills in arsenal.guns[:player_card.GUNS]]
    version = _version(player)
    return await _picture(
        items, "\n".join(words), version and ("arsenal", version, tuple(given), sessions),
        Gallery(_backdrop(player), [player.main],
                guns=[gun for gun, _ in arsenal.guns[:player_card.GUNS]]),
        player_card.render_arsenal, player.called, player.main, arsenal,
        facts.streaks(player.games), len(player.games), sessions, given)


_DRAW = {"overview": _overview, "places": _places, "arsenal": _arsenal}


async def build_player(user_id: int, view: str, guild: Optional[discord.Guild],
                       client: discord.Client, live: bool = True) -> Built:
    """One view of a player's card. Only a ``live`` one asks Henrik."""
    player, ranks = await asyncio.gather(_load(user_id, guild, client, live),
                                         _ranks(user_id, live))
    nothing = _nothing(player)
    if nothing:
        return nothing
    items: list = []
    files = await _DRAW[view](player, next(iter(ranks.values()), None), items)
    under = [_accounts(player, ranks)]
    waiting = [g for g in player.games[-facts.RECENT:] if trends.needs_analysis(g)]
    if waiting and live:
        valorant_client.schedule_rich_backfill(waiting)
        under.append(f"-# {len(waiting)} of the last {facts.RECENT} games are still being analysed.")
    if player.data.sync_failed:
        under.append("-# Couldn't reach the Valorant API, so the newest games may be missing.")
    items.append(discord.ui.TextDisplay("\n".join(under)))
    items.append(discord.ui.ActionRow(*(
        PlayerButton(user_id, name, current=name == view) for name in VIEWS)))
    card = _card(*items)
    card.place = Place('stats', user_id, view)
    return card, files


def player_builders(user_id: int, view: str, guild: Optional[discord.Guild],
                    client: discord.Client) -> Tuple[Builder, Builder]:
    """The card, and the one from saved games to show until it is ready."""
    return (lambda: build_player(user_id, view, guild, client),
            lambda: build_player(user_id, view, guild, client, live=False))


class PlayerButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"shooty:player:(?P<view>\w+):(?P<user>\d+)"):
    """Switches a player's card to another view."""

    def __init__(self, user_id: int, view: str, current: bool = False) -> None:
        self.user_id, self.shown = user_id, view
        super().__init__(discord.ui.Button(
            label=VIEWS[view], disabled=current,
            style=discord.ButtonStyle.primary if current else discord.ButtonStyle.secondary,
            custom_id=f"shooty:player:{view}:{user_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        view = match["view"]
        return cls(int(match["user"]), view if view in VIEWS else next(iter(VIEWS)))

    async def callback(self, interaction: discord.Interaction) -> None:
        await show(interaction, *player_builders(self.user_id, self.shown, interaction.guild,
                                                 interaction.client))


# ---------------------------------------------------------------------------
# Two of them
# ---------------------------------------------------------------------------

async def build_compare(user_ids: Tuple[int, int], guild: Optional[discord.Guild],
                        client: discord.Client, live: bool = True) -> Built:
    loaded = await asyncio.gather(*(_load(i, guild, client, live) for i in user_ids),
                                  *(_ranks(i, live) for i in user_ids))
    players, ranks = loaded[:2], [next(iter(r.values()), None) for r in loaded[2:]]
    for player in players:
        nothing = _nothing(player)
        if nothing:
            return nothing
    games = [p.games for p in players]
    analysed = [await asyncio.to_thread(_detailed, p.data.puuids, p.games) for p in players]
    duels = [facts.versus(key, analysed if key == "clutch" else games) for key in facts.VERSUS]
    fighters = [Fighter(p.called, p.main, rank) for p, rank in zip(players, ranks)]
    names = [p.data.name for p in players]
    words = [f"{names[0]} against {names[1]}. {player_card.verdict(names, duels)}"]
    words += [f"{duel.measure.label}: {duel.measure.text(duel.values[0])} against "
              f"{duel.measure.text(duel.values[1])}" for duel in duels]
    version = _version(*players)
    items: list = []
    files = await _picture(
        items, "\n".join(words), version and ("compare", version, tuple(ranks)),
        Gallery(_backdrop(players[0]), [p.main for p in players]),
        player_card.render_versus, fighters, duels, facts.together(*games))
    card = _card(*items)
    card.place = Place('versus', user_ids[1], '')
    return card, files


def compare_builders(user_ids: Tuple[int, int], guild: Optional[discord.Guild],
                     client: discord.Client) -> Tuple[Builder, Builder]:
    return (lambda: build_compare(user_ids, guild, client),
            lambda: build_compare(user_ids, guild, client, live=False))


# ---------------------------------------------------------------------------
# The leaderboard
# ---------------------------------------------------------------------------

# What a stat was called on leaderboards posted before the picture.
_RENAMED = {"winrate": "win", "headshot": "hs", "multikill": "mk2"}


def board_key(text: str) -> Optional[str]:
    """The stat or gun somebody means, or None."""
    wanted = text.strip().lower()
    wanted = _RENAMED.get(wanted, wanted)
    for key in facts.BOARD:
        if wanted in (key, facts.MEASURES[key].label.lower()):
            return key
    return next((gun for gun in VALORANT_WEAPONS if gun.lower() == wanted), None)


async def _update_everyone(user_ids: Sequence[int]) -> None:
    room = asyncio.Semaphore(SYNCS)

    async def update(account):
        async with room:
            await valorant_client.sync_light_matches(account)
    await asyncio.gather(*(update(account) for user_id in user_ids
                           for account in valorant_client.get_all_linked_accounts(user_id)),
                         return_exceptions=True)


def _everyone(accounts: Dict[int, List[str]], details: bool
              ) -> Tuple[Dict[int, List[dict]], Dict[int, List[dict]]]:
    """Blocking. Everybody's games, and the ones to rank them by."""
    games = {who: coach.ranked_games(database_manager.get_trend_rows(puuids))
             for who, puuids in accounts.items()}
    if not details:
        return games, games
    return games, {who: _detailed(accounts[who], own) for who, own in games.items()}


def linked_members(guild: Optional[discord.Guild]) -> Dict[int, List[str]]:
    """The PUUIDs of everybody in a server who linked an account, by Discord id."""
    found: Dict[int, List[str]] = {}
    for link in database_manager.get_linked_accounts(list(database_manager.get_linked_puuids())):
        member = guild and guild.get_member(int(link["discord_id"]))
        if member and not member.bot:
            found.setdefault(member.id, []).append(link["puuid"])
    return found


async def build_board(key: str, guild: discord.Guild, client: discord.Client,
                      live: bool = True) -> Built:
    """The server's ranking by a stat of ``player_facts.BOARD`` or a gun."""
    measure = facts.MEASURES.get(key) or facts.gun_measure(key)
    accounts = linked_members(guild)
    if live:
        await _update_everyone(list(accounts))
    games, counted = await asyncio.to_thread(
        _everyone, accounts, key == "clutch" or key not in facts.MEASURES)
    places = [p for p in facts.ranking(measure, counted) if p.value or key in facts.MEASURES]

    items: list = []
    files: List[discord.File] = []
    if places:
        entries = []
        for place in places[:BOARD]:
            name = _display_name(guild, client, place.who)
            agents = Counter(g.get("agent") or "?" for g in games[place.who][-facts.RECENT:])
            entries.append(Entry(place, name, agents.most_common(1)[0][0]))
        average = sum(p.value for p in places) / len(places)
        words = [f"{measure.label} ({measure.meaning})"] + [
            f"{n}. {e.name}: {measure.text(e.place.value)}" for n, e in enumerate(entries, 1)]
        backdrop = games[places[0].who][-1].get("map")
        shown = [e._replace(name=printable(e.name) or "Player") for e in entries]
        files = await _picture(
            items, "\n".join(words), ("board", key, backdrop, tuple(shown), average, len(places)),
            Gallery(backdrop, [entries[0].main], [e.main for e in entries]),
            player_card.render_board, measure, shown, average, len(places))
    else:
        items.append(discord.ui.TextDisplay(
            f"### {measure.label}\nNobody here has {facts.MIN_BOARD_GAMES} competitive games "
            "with this yet.\n-# Link your Riot account to be on it: `/shooty`, **My accounts**."))
    items += [discord.ui.ActionRow(BoardSelect(key)), discord.ui.ActionRow(GunSelect(key))]
    card = _card(*items)
    card.place = Place('board', state=key)
    return card, files


def board_builders(key: str, guild: discord.Guild, client: discord.Client
                   ) -> Tuple[Builder, Builder]:
    return (lambda: build_board(key, guild, client),
            lambda: build_board(key, guild, client, live=False))


class _Ranked:
    """What the two selects under a leaderboard have in common."""

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls("")

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get("values") or [""]
        builders = board_builders(board_key(values[0]) or facts.BOARD[0], interaction.guild,
                                  interaction.client)
        if interaction.message and not interaction.message.flags.components_v2:
            # An embed from before the picture. It can't become one of these.
            await interaction.response.defer(ephemeral=True, thinking=True)
            await post(partial(interaction.followup.send, ephemeral=True), *builders)
        else:
            await show(interaction, *builders, shared=True)


class BoardSelect(_Ranked, discord.ui.DynamicItem[discord.ui.Select],
                  template=r"shooty:leaderboard"):
    def __init__(self, current: str) -> None:
        super().__init__(discord.ui.Select(
            custom_id="shooty:leaderboard", placeholder="Rank by a stat",
            options=[discord.SelectOption(label=m.label, value=m.key, description=m.meaning,
                                          default=m.key == current)
                     for m in map(facts.MEASURES.__getitem__, facts.BOARD)]))


class GunSelect(_Ranked, discord.ui.DynamicItem[discord.ui.Select],
                template=r"shooty:leaderboard:gun"):
    def __init__(self, current: str) -> None:
        super().__init__(discord.ui.Select(
            custom_id="shooty:leaderboard:gun", placeholder="Rank by kills with a gun",
            options=[discord.SelectOption(label=gun, value=gun, default=gun == current)
                     for gun in VALORANT_WEAPONS]))


DYNAMIC_ITEMS = (PlayerButton, BoardSelect, GunSelect)
