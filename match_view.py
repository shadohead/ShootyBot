"""The match card on a recap, and the match page behind its button.

The card is for the whole channel. The page is private to whoever
opened it: a picture per view and a row of buttons to switch between them. Its
whole state is in the buttons' custom ids, so it survives restarts, and it is
built from the saved replay, so it works on old recaps too.

Pictures are drawn on the chart worker. Game art that isn't saved yet is
fetched on a thread of its own and waited for only so long: a card without its
painting now is better than a recap that is late.
"""

import asyncio
import logging
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

import discord

import chart_runtime
import map_brief
from card_art import Art
from coach_recap import Note
from faceoff import MATCH
from match_awards import accolades
from match_card import Scene, described, in_words, printable, render_card
from match_facts import Facts, Flow, flow, support, together
from match_page import VIEWS as DRAWN, Page, render_view
from match_squad import one_party
from menu import FaceoffButton
from record_history import records
from replay_assets import assets
from replay_view import _card, _plain, _tell
from round_replay import build
from trend_view import _timezone, show
from utils import log_error, parse_henrik_timestamp
from valorant_client import valorant_client
from win_chance import play_of_the_match

VIEWS = {**DRAWN, "map": "Map"}         # the last one is made by map_brief
ART_SECONDS = 3                 # to wait for pictures that aren't saved yet
CARD_SECONDS = 10               # for the whole card, then the recap goes without
_MISSING = ("**No stats for this match.**\n"
            "-# They need the round data of the match, and this one's isn't available.")
_OUTCOME = {True: ("🏆", "Victory"), False: ("💀", "Defeat"), None: ("🤝", "Draw")}


async def _collect(art: Art) -> Art:
    """The art with whatever could be found in time."""
    try:
        await asyncio.wait_for(asyncio.to_thread(art.fetch, assets), ART_SECONDS)
    except asyncio.TimeoutError:
        logging.info("Drawing a match without all of its art")
    return art


# ---------------------------------------------------------------------------
# The card
# ---------------------------------------------------------------------------

Ranks = Dict[str, Optional[str]]        # who ranked up, by PUUID, and to what if it is known


class MatchCard(NamedTuple):
    panels: List[Tuple[bytes, str]]     # its pictures, and each in words for who can't see it
    scene: Scene                        # what is on them
    puuids: List[str]                   # whom each index is

    async def promoting(self, ranks: Ranks) -> "MatchCard":
        """The same card with everyone who ranked up by now."""
        return await _drawn(self.scene, self.puuids, ranks)


async def _drawn(scene: Scene, puuids: List[str], ranks: Ranks) -> MatchCard:
    scene = scene._replace(promoted={
        i: ranks[puuid] for i, puuid in enumerate(puuids) if puuid in ranks})
    panels = await chart_runtime.render(render_card, scene)
    return MatchCard(described(panels, in_words(scene)), scene, puuids)


def result(played: Flow) -> str:
    return f"{_OUTCOME[played.won][1]} {played.us}-{played.them}"


def headline(played: Flow, map_name: str) -> str:
    """The recap in one line, which is all a notification shows."""
    return f"{_OUTCOME[played.won][0]} **{result(played)}** on {_plain(map_name)}"


def kind(metadata: Dict[str, Any]) -> str:
    """The mode of a match, and how long it took."""
    minutes = round((metadata.get("game_length") or 0) / 60)
    return " · ".join(filter(None, (metadata.get("mode"), f"{minutes} min" if minutes else "")))


def _look_up(match: Dict[str, Any]) -> Optional[Tuple[dict, Facts]]:
    replay = build(match, valorant_client._attacking_team_by_round)
    return (replay, Facts(replay)) if replay and replay["players"] else None


async def _make_card(match: Dict[str, Any], names: Dict[str, str],
                     notes: Dict[str, Sequence[Note]], ranks: Ranks,
                     guild: Optional[discord.Guild]) -> Optional[MatchCard]:
    found = await asyncio.to_thread(_look_up, match)
    if found is None:
        return None
    replay, facts = found
    puuids = [p[0] for p in replay["players"]]
    # The first one's team, as in ``match_squad.teammates``: they can be on both.
    team = next((facts.team[puuids.index(puuid)] for puuid in names if puuid in puuids), None)
    if team is None:
        return None
    squad = facts.ranked(team)
    called = {i: printable(names.get(puuid)) or printable(replay["players"][i][3])
              or facts.agent[i] for i, puuid in enumerate(puuids)}
    metadata = match.get("metadata") or {}
    started = parse_henrik_timestamp(metadata.get("game_start"))
    # Which accolades there are decides which icons the art needs.
    broken = await records(metadata.get("matchid"), team, guild)
    earned = accolades(facts, team, squad, called.get, started and started.astimezone(_timezone()),
                       {i: broken[puuid] for i, puuid in [*enumerate(puuids), (None, None)]
                        if puuid in broken})
    agents = [facts.agent[i] for i in squad]
    art = await _collect(Art(replay["map"], agents, agents,
                             [award.key for theirs in earned.values() for award in theirs]))
    return await _drawn(Scene(
        facts, flow(replay, team), squad, called, earned,
        {i: notes[puuids[i]] for i in squad if puuids[i] in notes}, art,
        {i: support(facts, i) for i in squad} if facts.kills_known else {},
        together(facts, team), together(facts, next((t for t in facts.team if t != team), None)),
        kind(metadata), party=one_party(match, [puuids[i] for i in squad])), puuids, ranks)


async def match_card(match: Dict[str, Any], names: Dict[str, str],
                     notes: Dict[str, Sequence[Note]], ranks: Ranks,
                     guild: Optional[discord.Guild]) -> Optional[MatchCard]:
    """The card for a match that just ended, or None when it can't be made.

    ``names`` are the squad's linked players, PUUID to name. Everyone else on
    the first one's team is on it too. ``notes`` are the coach's lines, by PUUID, and
    ``guild`` the server whose records it can break."""
    try:
        return await asyncio.wait_for(_make_card(match, names, notes, ranks, guild), CARD_SECONDS)
    except asyncio.TimeoutError:
        logging.warning("The match card took too long; posting the recap without it")
    except Exception as e:
        log_error("drawing a match card", e)
    return None


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

def _in_words(view: str, page: Page) -> str:
    """What a view's picture shows, for who can't see it."""
    if view != "scores":
        best = (play_of_the_match(page.facts, page.facts.team[page.ours[0]]) if view == "rounds"
                else None)
        return f"{VIEWS[view]} of this match" + (
            f". Play of the match: {page.names[best.player]} {best.words}" if best else "")
    rows = []
    for i in page.ours + page.theirs:
        line = page.facts.lines[i]
        numbers = ["-" if n is None else str(n) for n in line[:4]]
        rows.append(f"{page.names[i]}: {'/'.join(numbers[:3])}, {numbers[3]} ACS")
    return "\n".join(rows)[:1024]


async def build_page(match_id: str, view: str, guild: Optional[discord.Guild],
                     client: discord.Client
                     ) -> Tuple[discord.ui.LayoutView, List[discord.File]]:
    """One view of the match page. The caller has already deferred."""
    found = await _tell(match_id, guild, client)
    if found is None:
        return _card(discord.ui.TextDisplay(_MISSING)), []
    replay, cast, told = found
    facts = await asyncio.to_thread(Facts, replay)
    names = {i: cast.linked.get(i) or printable(p[3]) or facts.agent[i]
             for i, p in enumerate(replay["players"])}
    played = flow(replay, cast.us)
    page = Page(facts, played, facts.ranked(cast.us), facts.ranked(cast.us, ours=False), names,
                told, await _collect(Art(agents=facts.agent)))

    items = [discord.ui.TextDisplay(f"### {_plain(str(replay['map']))}: {result(played)}")]
    files = []
    try:
        # Drawn without all of the art, it is drawn again next time.
        whole = all(page.art.icons.get(agent) for agent in facts.agent)
        key = ("match", match_id, view, cast.us, tuple(names.values())) if whole else None
        picture = (await map_brief.look_back(replay, cast.us) if view == "map" else
                   await chart_runtime.render_cached(key, render_view, view, page))
        files.append(discord.File(picture, filename=f"match-{view}.png"))
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(
            f"attachment://match-{view}.png",
            description=await asyncio.to_thread(_in_words, view, page))))
    except Exception as e:
        log_error("drawing a match page", e)
        files = []
        items.append(discord.ui.TextDisplay("-# This view couldn't be drawn just now."))
    items.append(discord.ui.ActionRow(*(
        MatchViewButton(match_id, name, current=name == view) for name in VIEWS)))
    if sum(map(cast.ours, cast.linked)) > 1:
        items.append(discord.ui.ActionRow(FaceoffButton(MATCH, match_id)))
    return _card(*items), files


class MatchViewButton(discord.ui.DynamicItem[discord.ui.Button],
                      template=r'shooty:match:(?P<view>\w+):(?P<match_id>[\w-]{1,48})'):
    """Switches the page to another view."""

    def __init__(self, match_id: str, view: str, current: bool = False) -> None:
        self.match_id, self.shown = match_id, view
        super().__init__(discord.ui.Button(
            label=VIEWS[view], disabled=current,
            style=discord.ButtonStyle.primary if current else discord.ButtonStyle.secondary,
            custom_id=f"shooty:match:{view}:{match_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        view = match["view"]
        return cls(match["match_id"], view if view in VIEWS else next(iter(VIEWS)))

    async def callback(self, interaction: discord.Interaction) -> None:
        await show(interaction, lambda: build_page(
            self.match_id, self.shown, interaction.guild, interaction.client))


class AdvancedStatsButton(
        discord.ui.DynamicItem[discord.ui.Button],
        template=r'shooty:advstats:(?P<match_id>[\w-]+)'):
    """Sits under a match recap and opens its page, for whoever pressed it.
    Recaps from before the page had the same button for a table of stats."""

    def __init__(self, match_id: str) -> None:
        self.match_id = match_id
        super().__init__(discord.ui.Button(
            label="Match stats", emoji="📊", style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:advstats:{match_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["match_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            view, files = await build_page(self.match_id, next(iter(VIEWS)),
                                           interaction.guild, interaction.client)
            await interaction.followup.send(
                view=view, ephemeral=True, **({"files": files} if files else {}))
        except Exception as e:
            log_error("opening a match page", e)
            await interaction.followup.send(
                "Couldn't open the match stats. Try again in a moment.", ephemeral=True)


DYNAMIC_ITEMS = (AdvancedStatsButton, MatchViewButton)
