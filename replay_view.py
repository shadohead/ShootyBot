"""The round replay card: any round of a match as a video, for the whole stack.

One card fits everyone. It names every linked player in the match, tells the
round from their team's side and marks the moments that mattered. Because
nobody is singled out, each picture is drawn once and shared by all viewers.

It opens on the round's video. While that is still being made it shows a still
of the round's biggest moment, which is quick to draw. Whoever prefers stills
steps through them, and the card stays on stills until somebody plays a round.
The picture holds everything there is to say about the round, so the card adds
only a title and the controls.

It follows the trend card's rules: a Components V2 layout whose whole state
lives in its components' custom ids, so it survives restarts. Unlike a stats
card it belongs to the channel: whoever uses a control moves it for everyone.
"""

import asyncio
import re
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from typing import Dict, List, NamedTuple, Optional, Tuple

import discord

import replay_chart
import replay_video
from database import database_manager
from replay_assets import assets
from replay_studio import studio
from round_replay import Cast, Story, clock, key_rounds, stories
from trend_view import _ACCENT, post, show
from utils import log_error
from valorant_client import valorant_client

AUTO = 99                       # "the most telling one" for a step
STARRED = 5                     # standout rounds marked in the menu
_MAX_OPTIONS = 25               # Discord's limit for one select menu
_MISSING = ("**No replay for this match.**\n"
            "-# Replays need the round data of a competitive, unrated, premier, swiftplay or "
            "spike rush match, and this one's isn't available.")

# Stills get their own worker and small cache, so they never hold up a stats
# chart or push one out. Videos come from ``replay_studio``.
_stills = ThreadPoolExecutor(max_workers=1, thread_name_prefix='replay-still')
_cache_lock = threading.Lock()
_MAX_CACHE_BYTES = 8 * 1024 * 1024
_cache: "OrderedDict[Tuple, bytes]" = OrderedDict()


class ReplayState(NamedTuple):
    """What a card shows. Round 0 is the match's most telling round. ``play``
    is what was chosen, videos or stills, also on a round that has no video."""
    match_id: str
    round: int = 0
    step: int = AUTO
    play: bool = True

    def encode(self) -> str:
        return f"{self.match_id}:{self.round}:{self.step}:{int(self.play)}"

    @classmethod
    def decode(cls, match: 're.Match') -> 'ReplayState':
        return cls(match['match_id'], int(match['round']), int(match['step']),
                   match['play'] == '1')


_STATE_RE = r'(?P<match_id>[\w-]{1,48}):(?P<round>\d{1,3}):(?P<step>\d{1,3}):(?P<play>[01])'


# ---------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------

def _draw(key: Tuple, fn, args) -> Optional[bytes]:
    """Runs on a worker, lookup included, so two people asking for the same
    picture at once still draw it once."""
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    picture = fn(*args)
    if picture is None:
        return None
    data = picture.getvalue()
    with _cache_lock:
        _cache[key] = data
        while sum(map(len, _cache.values())) > _MAX_CACHE_BYTES:
            _cache.popitem(last=False)
    return data


async def still(match_id: str, replay: dict, story: Story, cast: Cast,
                step: int) -> Optional[bytes]:
    """One of the round's moments as a PNG."""
    key = (match_id, story.number, step, cast.us, tuple(sorted(cast.names.items())))
    return await asyncio.get_running_loop().run_in_executor(
        _stills, _draw, key, replay_chart.render_moment, (replay, story, cast, step, assets))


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


def _plain(text: str) -> str:
    """Text holding player names, made safe to put in a message."""
    return discord.utils.escape_mentions(discord.utils.escape_markdown(text))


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
    return replay, cast, stories(replay, cast)


async def build_replay_message(state: ReplayState, guild: Optional[discord.Guild],
                               client: discord.Client, making: bool = False
                               ) -> Tuple[discord.ui.LayoutView, List[discord.File]]:
    """Build the card for ``state``. The caller has already deferred.

    ``making`` is the card to show while ``state``'s video is being made. Only
    ``state.play`` decides what the controls lead to, so a round without a
    video in between doesn't switch anyone to stills."""
    found = await _tell(state.match_id, guild, client)
    if found is None:
        return _card(discord.ui.TextDisplay(_MISSING)), []

    replay, cast, told = found
    stars = {s.number for s in key_rounds(told, STARRED)}
    if 1 <= state.round <= len(told):
        story = told[state.round - 1]
    else:
        story = max(told, key=lambda s: (bool(s.beats), s.weight, s.number))
    last = len(story.beats) - 1
    step = max(0, story.best if state.step == AUTO else min(state.step, last))
    state = state._replace(round=story.number, step=step)

    # The picture tells the round by itself, so words under it are only for trouble.
    data, note, playing = None, '', False
    if story.beats:
        try:
            if state.play and not making and replay_video.available():
                data = await studio.video(state.match_id, replay, story, cast)
                playing = data is not None
                if not playing:
                    note = "The video couldn't be made just now."
            if not playing:
                data = await still(state.match_id, replay, story, cast, step)
        except Exception as e:
            log_error("drawing a round replay", e)
        if data is None:
            note = "The map couldn't be drawn just now."
        elif making:
            note = "🎬 Making the video."

    more = ' · '.join(_plain(h) for h in story.headlines[1:4])
    items = [discord.ui.TextDisplay(
        f"### {_plain(str(replay['map']))}, {_result(replay, cast)}\n"
        f"**{_title(story)}: {_plain(story.headlines[0])}**"
        + (f"\n-# {more}" if more else ''))]
    files = []
    if data:
        filename = f"round-{story.number}.{'mp4' if playing else 'png'}"
        files.append(discord.File(BytesIO(data), filename=filename))
        what = (f"{_title(story)} played back on the {replay['map']} map" if playing
                else f"{clock(story.beats[step].t)}: {story.beats[step].text}")
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(
            f"attachment://{filename}", description=what[:1024])))
    else:
        note = note or "This round has no kill times to replay."
    if note:
        items.append(discord.ui.TextDisplay(f"-# {note}"))
    items.append(discord.ui.ActionRow(RoundSelect(state, _options(told, story, stars))))
    items.append(discord.ui.ActionRow(*_buttons(state, len(told), last, playing, making)))
    return _card(*items), files


def _options(told: List[Story], current: Optional[Story], stars) -> List[discord.SelectOption]:
    """Every round, or in long matches the ones that stand out most."""
    shown = told
    if len(told) > _MAX_OPTIONS:
        ranked = sorted(told, key=lambda s: (s is not current, -s.weight, s.number))
        shown = sorted(ranked[:_MAX_OPTIONS], key=lambda s: s.number)
    result = {True: 'Won', False: 'Lost', None: 'No result'}
    return [discord.SelectOption(
        label=f"{s.number}. {s.headlines[0]}"[:100], value=str(s.number),
        description=result[s.won] + (f" on {s.side}" if s.side else ''),
        emoji='⭐' if s.number in stars else None, default=s is current) for s in shown]


def _buttons(state: ReplayState, rounds: int, last: int, playing: bool = False,
             making: bool = False) -> List['ReplayControl']:
    n, step = state.round, state.step
    playable = last >= 0 and not making and replay_video.available()
    return [
        ReplayControl('pr', state._replace(round=max(n - 1, 1), step=AUTO),
                      emoji='⏮️', label='Round', disabled=n <= 1),
        ReplayControl('ps', state._replace(step=max(step - 1, 0), play=False),
                      emoji='◀️', label='Back', disabled=playing or step <= 0),
        ReplayControl('pl', state._replace(play=not playing),
                      emoji='🖼️' if playing else '🎬',
                      label='Stills' if playing else 'Play round',
                      style=discord.ButtonStyle.primary, disabled=not playable),
        ReplayControl('ns', state._replace(step=step + 1, play=False),
                      emoji='▶️', label='Next', disabled=playing or step >= last),
        ReplayControl('nr', state._replace(round=n + 1, step=AUTO),
                      emoji='⏭️', label='Round', disabled=n >= rounds),
    ]


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

def _builders(state: ReplayState, guild: Optional[discord.Guild], client: discord.Client):
    """What builds the card, and what builds the one to show in the meantime."""
    def build(making=False):
        return build_replay_message(state, guild, client, making)
    waits = state.play and replay_video.available()
    return build, (lambda: build(making=True)) if waits else None


async def apply_state(interaction: discord.Interaction, state: ReplayState) -> None:
    await show(interaction, *_builders(state, interaction.guild, interaction.client), shared=True)


async def open_replay(send, state: ReplayState, guild: Optional[discord.Guild],
                      client: discord.Client) -> None:
    """Post a new card with ``send``, on the video if there is one already."""
    await post(send, *_builders(state, guild, client))


class RoundSelect(discord.ui.DynamicItem[discord.ui.Select],
                  template=r'shooty:rep:round:' + _STATE_RE):
    def __init__(self, state: ReplayState,
                 options: Optional[List[discord.SelectOption]] = None) -> None:
        self.state = state
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:rep:round:{state.encode()}", placeholder="Round",
            options=options or [discord.SelectOption(label="Round", value="0")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(ReplayState.decode(match))

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        number = int(values[0]) if values and str(values[0]).isdigit() else self.state.round
        await apply_state(interaction, self.state._replace(round=number, step=AUTO))


class ReplayControl(discord.ui.DynamicItem[discord.ui.Button],
                    template=r'shooty:rep:go-(?P<slot>\w+):' + _STATE_RE):
    """A button that goes to the state in its custom id. ``slot`` keeps ids
    apart when two buttons lead to the same place."""

    def __init__(self, slot: str, state: ReplayState, **button) -> None:
        self.state = state
        super().__init__(discord.ui.Button(
            custom_id=f"shooty:rep:go-{slot}:{state.encode()}", **button))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['slot'], ReplayState.decode(match))

    async def callback(self, interaction: discord.Interaction) -> None:
        await apply_state(interaction, self.state)


async def _post(interaction: discord.Interaction, state: ReplayState) -> None:
    """Answer with a card for the whole channel. Only whoever asked hears why
    there is none."""
    await interaction.response.defer(thinking=True)
    try:
        if await valorant_client.get_replay(state.match_id) is None:
            problem = _MISSING
        else:
            await open_replay(interaction.followup.send, state, interaction.guild,
                              interaction.client)
            return
    except Exception as e:
        log_error("opening a round replay", e)
        problem = "Couldn't open the replay. Try again in a moment."
    await interaction.delete_original_response()        # the public "thinking"
    await interaction.followup.send(problem, ephemeral=True)


class AnyRoundSelect(discord.ui.DynamicItem[discord.ui.Select],
                     template=r'shooty:replay-any:(?P<match_id>[\w-]{1,48})'):
    """Sits under a recap's rounds and posts whichever one is picked."""

    def __init__(self, match_id: str,
                 options: Optional[List[discord.SelectOption]] = None) -> None:
        self.match_id = match_id
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:replay-any:{match_id}", placeholder="Watch any other round",
            options=options or [discord.SelectOption(label="Round", value="0")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['match_id'])

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        number = int(values[0]) if values and str(values[0]).isdigit() else 0
        await _post(interaction, ReplayState(self.match_id, number))


class ReplayButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r'shooty:replay:(?P<match_id>[\w-]{1,48})'):
    """Sits under a match recap and posts its replay."""

    def __init__(self, match_id: str) -> None:
        self.match_id = match_id
        super().__init__(discord.ui.Button(
            label="Replay", emoji="🎬", style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:replay:{match_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['match_id'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await _post(interaction, ReplayState(self.match_id))


DYNAMIC_ITEMS = (RoundSelect, ReplayControl, AnyRoundSelect, ReplayButton)
