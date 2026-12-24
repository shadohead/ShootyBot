"""One round of a match as a video, on a card that goes to any other round.

A match's rounds are watched in the thread on its recap (``replay_posts``). This
card is for where that doesn't reach, like channels that can't have a thread. A
private review plays its rounds itself and takes only the video (``build_round``).

One card fits everyone. It names every linked player in the match, tells the
round from their team's side and marks the moments that mattered. The video holds
everything there is to say about the round, so the card adds only a title and
the way to the others.

It follows the trend card's rules: a Components V2 layout whose whole state
lives in its components' custom ids, so it survives restarts. Unlike a stats
card it belongs to the channel: whoever uses a control moves it for everyone.
"""

import asyncio
from io import BytesIO
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

import discord

import replay_chart
import replay_video
from database import database_manager
from replay_studio import studio
from round_picks import retold
from round_replay import Cast, Story, key_rounds
from trend_view import _ACCENT, post, show
from utils import log_error, plain as _plain
from valorant_client import valorant_client

STARRED = 5                     # standout rounds marked in the menu
_MAX_OPTIONS = 25               # Discord's limit for one select menu
MISSING = ("**No rounds to watch for this match.**\n"
           "-# Videos need the round data of a competitive, unrated, premier, swiftplay or "
           "spike rush match, and this one's isn't available.")
MAKING = "🎬 Making the video."
FAILED = "The video couldn't be made just now."


class ReplayState(NamedTuple):
    """Which round a card shows. Round 0 is the match's most telling one."""
    match_id: str
    round: int = 0


# Cards from before there were only videos have a moment and a mode behind the
# round in their ids, and buttons for them. Those now lead to the round's video.
_STATE_RE = r'(?P<match_id>[\w-]{1,48}):(?P<round>\d{1,3})(?::\d{1,3}:[01])?'


# ---------------------------------------------------------------------------
# The card
# ---------------------------------------------------------------------------

def squad_names(replay: dict, guild: Optional[discord.Guild],
                client: discord.Client) -> Dict[str, str]:
    """PUUID -> name for everyone in the match who linked their account and is
    in this server. Names the font can't draw fall back to the Riot name."""
    names: Dict[str, str] = {}
    for account in database_manager.get_linked_accounts([p[0] for p in replay['players']]):
        user = (guild.get_member if guild else client.get_user)(account['discord_id'])
        if user is None or account['puuid'] in names:
            continue
        name = next((n for n in (user.display_name, account['username'])
                     if replay_chart.drawable(n)), None)
        if name:
            names[account['puuid']] = name.strip()
    return names


def _result(replay: dict, cast: Cast) -> str:
    ours = replay['score'][cast.us]
    theirs = sum(replay['score'].values()) - ours
    word = 'won' if ours > theirs else 'lost' if ours < theirs else 'drew'
    return f"{word} {ours}-{theirs}"


def _title(story: Story) -> str:
    return f"Round {story.number}" + (f", {story.side}" if story.side else "")


def _card(*items) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    container = discord.ui.Container(accent_colour=_ACCENT)
    for item in items:
        container.add_item(item)
    view.add_item(container)
    return view


def cast_for(replay: dict, guild: Optional[discord.Guild], client: discord.Client) -> Cast:
    """Who is who in a match, as the people in this server know them."""
    linked = {a['puuid'] for a in database_manager.get_linked_accounts(
        [p[0] for p in replay['players']])}
    ingame = {p[0]: p[3].strip() for p in replay['players'] if p[3] and replay_chart.drawable(p[3])}
    return Cast(replay, squad_names(replay, guild, client), linked, ingame)


async def _tell(match_id: str, guild: Optional[discord.Guild], client: discord.Client
                ) -> Optional[Tuple[dict, Cast, List[Story]]]:
    """A match's replay, who is in it and its rounds, or None without one."""
    replay = await valorant_client.get_replay(match_id)
    if replay is None:
        return None
    cast = cast_for(replay, guild, client)
    return replay, cast, await asyncio.to_thread(retold, replay, cast)


async def _play(match_id: str, replay: dict, cast: Cast, story: Story, making: bool
                ) -> Tuple[discord.ui.Item, List[discord.File]]:
    """A round's video, or why there is none, and the file to send along."""
    data, note = None, "This round has no kill times to replay."
    if story.beats:
        note = MAKING if making else FAILED
        if not making:
            data = await studio.video(match_id, replay, story, cast)
    if not data:
        return discord.ui.TextDisplay(f"-# {note}"), []
    filename = f"round-{story.number}.mp4"
    return (discord.ui.MediaGallery(video_item(filename, story, replay['map'])),
            [discord.File(BytesIO(data), filename=filename)])


async def build_round(state: ReplayState, guild: Optional[discord.Guild],
                      client: discord.Client, making: bool = False
                      ) -> Tuple[discord.ui.Item, List[discord.File]]:
    """Only the video of a round, for a card that has the rest to say. Whatever goes
    wrong is said in its place, because that card is worth keeping without it."""
    try:
        found = await _tell(state.match_id, guild, client)
        if found is None:
            return discord.ui.TextDisplay(MISSING), []
        replay, cast, told = found
        return await _play(state.match_id, replay, cast, _asked_for(state, told), making)
    except Exception as e:
        log_error("putting a round on a card", e)
        return discord.ui.TextDisplay(f"-# {FAILED}"), []


def _asked_for(state: ReplayState, told: List[Story]) -> Story:
    if 1 <= state.round <= len(told):
        return told[state.round - 1]
    return max(told, key=lambda s: (bool(s.beats), s.weight, s.number))


async def build_replay_message(state: ReplayState, guild: Optional[discord.Guild],
                               client: discord.Client, making: bool = False
                               ) -> Tuple[discord.ui.LayoutView, List[discord.File]]:
    """Build the card for ``state``, or with ``making`` the one to show while
    its video is being made. The caller has already deferred."""
    found = await _tell(state.match_id, guild, client)
    if found is None:
        return _card(discord.ui.TextDisplay(MISSING)), []

    replay, cast, told = found
    story = _asked_for(state, told)
    shown, files = await _play(state.match_id, replay, cast, story, making)
    more = ' · '.join(_plain(h) for h in story.headlines[1:4])
    items = [discord.ui.TextDisplay(
        f"### {_plain(str(replay['map']))}, {_result(replay, cast)}\n"
        f"**{_title(story)}: {_plain(story.headlines[0])}**"
        + (f"\n-# {more}" if more else '')), shown]
    items.append(discord.ui.ActionRow(RoundSelect(state, _options(told, story))))
    items.append(discord.ui.ActionRow(
        RoundButton('pr', ReplayState(state.match_id, max(story.number - 1, 1)),
                    emoji='⏮️', label='Previous', disabled=story.number <= 1),
        RoundButton('nr', ReplayState(state.match_id, story.number + 1),
                    emoji='⏭️', label='Next', disabled=story.number >= len(told))))
    return _card(*items), files


def video_item(filename: str, story: Story, map_name: str) -> discord.MediaGalleryItem:
    return discord.MediaGalleryItem(
        f"attachment://{filename}", description=f"{_title(story)} on the {map_name} map"[:1024])


def stars(told: List[Story]) -> Set[int]:
    """The rounds that stand out, by number."""
    return {s.number for s in key_rounds(told, STARRED)}


def _options(told: List[Story], current: Story) -> List[discord.SelectOption]:
    """Every round, or in long matches the ones that stand out most."""
    shown, starred = told, stars(told)
    if len(told) > _MAX_OPTIONS:
        ranked = sorted(told, key=lambda s: (s is not current, -s.weight, s.number))
        shown = sorted(ranked[:_MAX_OPTIONS], key=lambda s: s.number)
    result = {True: 'Won', False: 'Lost', None: 'No result'}
    return [discord.SelectOption(
        label=f"{s.number}. {s.headlines[0]}"[:100], value=str(s.number),
        description=result[s.won] + (f" on {s.side}" if s.side else ''),
        emoji='⭐' if s.number in starred else None, default=s is current) for s in shown]


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

def _builders(state: ReplayState, guild: Optional[discord.Guild], client: discord.Client):
    """What builds the card, and what builds the one to show in the meantime."""
    def build(making=False):
        return build_replay_message(state, guild, client, making)
    return build, (lambda: build(making=True)) if replay_video.available() else None


async def open_replay(send, state: ReplayState, guild: Optional[discord.Guild],
                      client: discord.Client) -> None:
    """Post a new card with ``send``."""
    await post(send, *_builders(state, guild, client))


async def _go(interaction: discord.Interaction, state: ReplayState) -> None:
    await show(interaction, *_builders(state, interaction.guild, interaction.client), shared=True)


def picked(interaction: discord.Interaction, otherwise: int = 0) -> int:
    """The round chosen in a menu."""
    values = (interaction.data or {}).get('values') or []
    return int(values[0]) if values and str(values[0]).isdigit() else otherwise


class RoundSelect(discord.ui.DynamicItem[discord.ui.Select],
                  template=r'shooty:rep:round:' + _STATE_RE):
    def __init__(self, state: ReplayState,
                 options: Optional[List[discord.SelectOption]] = None) -> None:
        self.state = state
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:rep:round:{state.match_id}:{state.round}", placeholder="Round",
            options=options or [discord.SelectOption(label="Round", value="0")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(ReplayState(match['match_id'], int(match['round'])))

    async def callback(self, interaction: discord.Interaction) -> None:
        await _go(interaction, self.state._replace(round=picked(interaction, self.state.round)))


class RoundButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:rep:go-(?P<slot>\w+):' + _STATE_RE):
    """Goes to the round in its custom id. ``slot`` keeps ids apart when two
    buttons lead to the same one."""

    def __init__(self, slot: str, state: ReplayState, **button) -> None:
        self.state = state
        super().__init__(discord.ui.Button(
            custom_id=f"shooty:rep:go-{slot}:{state.match_id}:{state.round}", **button))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['slot'], ReplayState(match['match_id'], int(match['round'])))

    async def callback(self, interaction: discord.Interaction) -> None:
        await _go(interaction, self.state)


DYNAMIC_ITEMS = (RoundSelect, RoundButton)
