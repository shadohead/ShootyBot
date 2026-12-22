"""The round replay card: any round of a match as a video, for the whole stack.

One card fits everyone. It names every linked player in the match, tells the
round from their team's side and marks the moments that mattered. Because
nobody is singled out, each picture is drawn once and shared by all viewers.

It opens on a still of the round's biggest moment, which is quick to draw, and
turns into the video on request. The video skips quickly through the quiet
parts, so beside it the card lists the video's times, the ones to scrub to,
and beside a still the round's.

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
from replay_pace import Pace
from database import database_manager
from replay_assets import assets
from round_replay import Cast, Story, clock, key_rounds, recap_rounds, stories
from trend_view import _ACCENT, show
from utils import log_error
from valorant_client import valorant_client

AUTO = 99                       # "the most telling one" for a step
STARRED = 5                     # standout rounds marked in the menu
_MAX_OPTIONS = 25               # Discord's limit for one select menu
_MISSING = ("**No replay for this match.**\n"
            "-# Replays need the round data of a competitive, unrated, premier, swiftplay or "
            "spike rush match, and this one's isn't available.")
_PICTURE_ONLY = ('help', 'plant', 'defuse')     # tags the sentence beside them already says

# Replays get their own workers, so they never hold up a stats chart and a
# video being made never holds up a still, and their own small cache, so
# videos never push charts out.
_stills = ThreadPoolExecutor(max_workers=1, thread_name_prefix='replay-still')
_videos = ThreadPoolExecutor(max_workers=1, thread_name_prefix='replay-video')
_cache_lock = threading.Lock()
_MAX_CACHE_BYTES = 16 * 1024 * 1024
_cache: "OrderedDict[Tuple, bytes]" = OrderedDict()


class ReplayState(NamedTuple):
    """What a card shows. Round 0 is the match's most telling round."""
    match_id: str
    round: int = 0
    step: int = AUTO
    play: bool = False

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


async def picture(match_id: str, replay: dict, story: Story, cast: Cast,
                  step: Optional[int]) -> Optional[bytes]:
    """One of the round's moments as a PNG, or with no ``step`` its video."""
    key = (match_id, story.number, step, cast.us, tuple(sorted(cast.names.items())))
    if step is None:
        worker, fn, args = _videos, replay_video.render_round, (replay, story, cast, assets)
    else:
        worker, fn, args = _stills, replay_chart.render_moment, (replay, story, cast, step, assets)
    return await asyncio.get_running_loop().run_in_executor(worker, _draw, key, fn, args)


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


def _events(story: Story, step: Optional[int]) -> str:
    """The round in words, with key moments in bold and ``step`` pointed at.

    With no ``step`` it stands beside the video and gives the video's times."""
    times = Pace(story).beats if step is None else [beat.t for beat in story.beats]
    lines = []
    for i, beat in enumerate(story.beats):
        tags = ', '.join(tag.text for tag in beat.tags if tag.key not in _PICTURE_ONLY)
        tags = f" · {_plain(tags)}" if tags else ''
        if beat.key:
            tags = f" · **{tags[3:]}**"
        pointer = '▸ ' if i == step else ''
        lines.append(f"{pointer}`{clock(times[i])}` `{beat.us}v{beat.them}` "
                     f"{_plain(beat.text)}{tags}")
    return '\n'.join(lines)


def _card(*items) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    container = discord.ui.Container(accent_colour=_ACCENT)
    for item in items:
        container.add_item(item)
    view.add_item(container)
    return view


async def _tell(match_id: str, guild: Optional[discord.Guild], client: discord.Client
                ) -> Optional[Tuple[dict, Cast, List[Story]]]:
    """A match's replay, who is in it and its rounds, or None without one."""
    replay = await valorant_client.get_replay(match_id)
    if replay is None:
        return None
    linked = {a['puuid'] for a in database_manager.get_linked_accounts(
        [p[0] for p in replay['players']])}
    ingame = {p[0]: p[3].strip() for p in replay['players'] if p[3] and replay_chart.drawable(p[3])}
    cast = Cast(replay, squad_names(replay, guild, client), linked, ingame)
    return replay, cast, stories(replay, cast)


async def build_replay_message(state: ReplayState, guild: Optional[discord.Guild],
                               client: discord.Client, making: bool = False
                               ) -> Tuple[discord.ui.LayoutView, List[discord.File]]:
    """Build the card for ``state``. The caller has already deferred.

    ``making`` is the card to show while ``state``'s video is being made."""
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
    play = state.play and not making and last >= 0

    data, note = None, ''
    if story.beats:
        try:
            if play:
                data = await picture(state.match_id, replay, story, cast, None)
                big = clock(Pace(story).beats[story.best])
                note = f"These are the video's times, so scrub to {big} for the big moment. " \
                       "The clock in the picture is the round's."
                if data is None:
                    play, note = False, "The video couldn't be made just now."
            if not play:
                data = await picture(state.match_id, replay, story, cast, step)
        except Exception as e:
            log_error("drawing a round replay", e)
        if data is None:
            note = "The map couldn't be drawn just now, so here is the round in words."
        elif making:
            note = "🎬 Making the video. It can take a minute."
    state = ReplayState(state.match_id, story.number, step, play)

    more = ' · '.join(_plain(h) for h in story.headlines[1:4])
    items = [discord.ui.TextDisplay(
        f"### {_plain(str(replay['map']))}, {_result(replay, cast)}\n"
        f"**{_title(story)}: {_plain(story.headlines[0])}**"
        + (f"\n-# {more}" if more else ''))]
    files = []
    if data:
        filename = f"round-{story.number}.{'mp4' if play else 'png'}"
        files.append(discord.File(BytesIO(data), filename=filename))
        what = (f"{_title(story)} played back on the {replay['map']} map" if play
                else f"{clock(story.beats[step].t)}: {story.beats[step].text}")
        items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(
            f"attachment://{filename}", description=what[:1024])))
    if story.beats:
        items.append(discord.ui.TextDisplay(
            _events(story, None if play else step) + (f"\n-# {note}" if note else '')))
    else:
        items.append(discord.ui.TextDisplay("-# This round has no kill times to replay."))
    items.append(discord.ui.ActionRow(RoundSelect(state, _options(told, story, stars))))
    items.append(discord.ui.ActionRow(*_buttons(state, len(told), last, making)))
    return _card(*items), files


async def build_recap_rounds(match_id: str, guild: Optional[discord.Guild],
                             client: discord.Client
                             ) -> Optional[Tuple[discord.ui.LayoutView, List[discord.File]]]:
    """The rounds worth watching, to post with a match recap, or None when no
    round stands out. Without ``ffmpeg`` they are stills of the big moment.

    The videos are made one after the other, so someone who asks for a round
    of their own in the meantime waits for one of them at most."""
    found = await _tell(match_id, guild, client)
    if found is None:
        return None
    replay, cast, told = found
    items, files = [], []
    for story in recap_rounds(told):
        data = await picture(match_id, replay, story, cast, None)
        kind = 'mp4' if data else 'png'
        data = data or await picture(match_id, replay, story, cast, story.best)
        if not data:
            continue
        filename = f"round-{story.number}.{kind}"
        files.append(discord.File(BytesIO(data), filename=filename))
        label = "🏅 Best round we won" if story.won else "🔍 Worth a rewatch"
        more = ' · '.join(_plain(h) for h in story.headlines[1:3])
        items += [
            discord.ui.TextDisplay(f"{label}\n**{_title(story)}: {_plain(story.headlines[0])}**"
                                   + (f"\n-# {more}" if more else '')),
            discord.ui.MediaGallery(discord.MediaGalleryItem(
                f"attachment://{filename}",
                description=f"{_title(story)} on the {replay['map']} map"[:1024]))]
    if not files:
        return None
    stars = {s.number for s in key_rounds(told, STARRED)}
    return _card(
        discord.ui.TextDisplay(
            f"### Rounds to watch: {_plain(str(replay['map']))}, {_result(replay, cast)}"),
        *items, discord.ui.ActionRow(AnyRoundSelect(match_id, _options(told, None, stars)))), files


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


def _buttons(state: ReplayState, rounds: int, last: int,
             making: bool = False) -> List['ReplayControl']:
    n, step = state.round, state.step
    playable = last >= 0 and not making and replay_video.available()
    return [
        ReplayControl('pr', state._replace(round=max(n - 1, 1), step=AUTO),
                      emoji='⏮️', label='Round', disabled=n <= 1),
        ReplayControl('ps', state._replace(step=max(step - 1, 0), play=False),
                      emoji='◀️', label='Back', disabled=state.play or step <= 0),
        ReplayControl('pl', state._replace(play=not state.play),
                      emoji='🖼️' if state.play else '🎬',
                      label='Stills' if state.play else 'Play round',
                      style=discord.ButtonStyle.primary, disabled=not (state.play or playable)),
        ReplayControl('ns', state._replace(step=step + 1, play=False),
                      emoji='▶️', label='Next', disabled=state.play or step >= last),
        ReplayControl('nr', state._replace(round=n + 1, step=AUTO),
                      emoji='⏭️', label='Round', disabled=n >= rounds),
    ]


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

async def apply_state(interaction: discord.Interaction, state: ReplayState) -> None:
    def build(making=False):
        return build_replay_message(state, interaction.guild, interaction.client, making)
    await show(interaction, build, (lambda: build(making=True)) if state.play else None,
               shared=True)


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
            view, files = await build_replay_message(state, interaction.guild, interaction.client)
            await interaction.followup.send(view=view, **({'files': files} if files else {}))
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
