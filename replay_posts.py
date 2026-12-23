"""What follows a match recap: the rounds worth watching, and a thread with all
of them to scroll through.

The two rounds come first, as a silent reply under the recap. Then every round
is posted in playing order in a public thread on the recap, several to a
message. The videos are made once, however many channels the recap went to, and
all of them end up in the library, so whatever anyone opens later is there.

After a restart in the middle the thread stays as far as it got: nothing here
is taken up again, only the videos are (``replay_filler``).
"""

import asyncio
import logging
from io import BytesIO
from typing import AsyncIterator, Dict, List, NamedTuple, Optional, Set

import discord

import replay_store
import replay_video
from database import database_manager
from replay_studio import MATCH, RECAP, studio
from replay_view import (STARRED, AnyRoundSelect, ReplayButton, _card, _options, _plain, _result, _tell, _title,
                         still)
from round_replay import HALF, Cast, Story, key_rounds, recap_rounds
from utils import SEND_ERRORS, log_error

PAGE_BYTES = replay_video.MAX_BYTES     # Discord takes 10 MB, and counts more than the videos
PAGE_ROUNDS = 10                # files in one message; also far below 40 components
LONGEST = 150                   # letters of a headline
_no_threads: Set[int] = set()   # channels it has been said about


class Shown(NamedTuple):
    story: Story
    data: bytes
    kind: str = 'mp4'

    @property
    def filename(self) -> str:
        return f"round-{self.story.number}.{self.kind}"


def _files(rounds: List[Shown]) -> List[discord.File]:
    return [discord.File(BytesIO(r.data), filename=r.filename) for r in rounds]


def _url(guild_id: int, thread_id: int) -> str:
    return f"https://discord.com/channels/{guild_id}/{thread_id}"


def rounds_link(match_id: str, guild: discord.Guild) -> Optional[str]:
    """Where this server can watch a match's rounds, if it can. Blocking."""
    thread = replay_store.thread_of(database_manager, match_id, guild.id)
    return thread and _url(guild.id, thread.thread_id)


def rounds_button(match_id: str, link: Optional[str], label: str = "All rounds"
                  ) -> discord.ui.Item:
    """Leads to a match's rounds. ``link`` is what ``rounds_link`` says; without
    one, pressing it opens them."""
    if link:
        return discord.ui.Button(label=label, emoji="🎬", url=link)
    button = ReplayButton(match_id)
    button.item.label = label
    return button


def _picture(shown: Shown, map_name: str) -> discord.ui.MediaGallery:
    return discord.ui.MediaGallery(discord.MediaGalleryItem(
        f"attachment://{shown.filename}",
        description=f"{_title(shown.story)} on the {map_name} map"[:1024]))


# ---------------------------------------------------------------------------
# The rounds to watch
# ---------------------------------------------------------------------------

def _watch_card(match_id: str, replay: dict, cast: Cast, told: List[Story], rounds: List[Shown],
                thread: Optional[discord.Thread]) -> discord.ui.LayoutView:
    items = [discord.ui.TextDisplay(
        f"### Rounds to watch: {_plain(str(replay['map']))}, {_result(replay, cast)}")]
    for shown in rounds:
        story = shown.story
        label = "🏅 Best round we won" if story.won else "🔍 Worth a rewatch"
        more = ' · '.join(_plain(h) for h in story.headlines[1:3])
        items += [discord.ui.TextDisplay(
            f"{label}\n**{_title(story)}: {_plain(story.headlines[0])}**"
            + (f"\n-# {more}" if more else '')), _picture(shown, replay['map'])]
    stars = {s.number for s in key_rounds(told, STARRED)}
    items.append(discord.ui.ActionRow(AnyRoundSelect(match_id, _options(told, None, stars))))
    if thread:
        items.append(discord.ui.ActionRow(discord.ui.Button(
            label="All rounds", emoji="🎞️", url=thread.jump_url)))
    return _card(*items)


# ---------------------------------------------------------------------------
# The thread
# ---------------------------------------------------------------------------

def _part(replay: dict, number: int) -> int:
    """0 in the first half, 1 in the second and 2 in overtime."""
    half = replay.get('half')
    if not half or number <= half:
        return 0
    # Only a mode with halves of twelve goes on after both.
    return 2 if half == HALF['competitive'] and number > 2 * half else 1


def _heading(replay: dict, told: List[Story], number: int) -> Optional[str]:
    """What to call the part of the match that starts with this round."""
    if not replay.get('half'):
        return None
    part = _part(replay, number)
    name = ("First half", "Second half", "Overtime")[part]
    sides = {s.side for s in told if _part(replay, s.number) == part}
    side = sides.pop() if len(sides) == 1 else None
    return f"### {name}" + (f", {side}" if side else "")


def fits(page: List[Shown], shown: Shown, replay: dict) -> bool:
    """Whether a round can join those already in a message."""
    return not page or (
        len(page) < PAGE_ROUNDS
        and sum(len(r.data) for r in page) + len(shown.data) <= PAGE_BYTES
        and _part(replay, page[-1].story.number) == _part(replay, shown.story.number))


async def _pages(replay: dict, told: List[Story], videos: Dict[int, asyncio.Task]
                 ) -> AsyncIterator[List[Shown]]:
    """The rounds in playing order, as many to a message as it takes. Each
    message is ready as soon as its last round is."""
    page: List[Shown] = []
    for story in told:
        data = await videos.pop(story.number) if story.number in videos else None
        if not data:
            continue
        shown = Shown(story, data)
        if not fits(page, shown, replay):
            yield page
            page = []
        page.append(shown)
    if page:
        yield page


def _page_card(replay: dict, told: List[Story], page: List[Shown], opens: bool
               ) -> discord.ui.LayoutView:
    stars = {s.number for s in key_rounds(told, STARRED)}
    items = []
    heading = _heading(replay, told, page[0].story.number) if opens else None
    if heading:
        items.append(discord.ui.TextDisplay(heading))
    for shown in page:
        story = shown.story
        mark = {True: "🟩", False: "🟥", None: "⬜"}[story.won]
        star = " ⭐" if story.number in stars else ""
        items += [discord.ui.TextDisplay(
            f"{mark} **Round {story.number}: {_plain(story.headlines[0][:LONGEST])}**{star}"),
            _picture(shown, replay['map'])]
    return _card(*items)


def _may_open(recap: discord.Message) -> bool:
    channel = recap.channel
    if not isinstance(channel, discord.TextChannel):
        return False
    may = channel.permissions_for(channel.guild.me)
    return may.create_public_threads and may.send_messages_in_threads and may.attach_files


async def _open_thread(recap: discord.Message, name: str) -> Optional[discord.Thread]:
    try:
        if _may_open(recap):
            return await recap.create_thread(name=name[:100], auto_archive_duration=1440)
        reason = "not allowed here"
    except SEND_ERRORS as e:
        reason = str(e)
    if recap.channel.id not in _no_threads:
        _no_threads.add(recap.channel.id)
        logging.info(f"No thread for all rounds in {recap.channel}: {reason}")
    return None


# ---------------------------------------------------------------------------
# Both
# ---------------------------------------------------------------------------

async def _made(match_id: str, replay: dict, story: Story, cast: Cast, priority: int
                ) -> Optional[bytes]:
    """The round's video. One that can't be made is left out, whatever happened."""
    try:
        return await studio.video(match_id, replay, story, cast, priority)
    except Exception as e:
        log_error(f"making the video of round {story.number}", e)
        return None


async def _any(videos: List[asyncio.Task]) -> bool:
    for video in videos:
        if await video:
            return True
    return False


async def follow(recaps: List[discord.Message], match_id: str, guild: discord.Guild,
                 client: discord.Client) -> None:
    """Post a match's rounds under its recaps and in their threads."""
    found = await _tell(match_id, guild, client)
    if found is None:
        logging.info(f"No round of match {match_id} can be shown")
        return
    replay, cast, told = found
    picked = recap_rounds(told)
    first = {story.number for story in picked}

    # Asked for all at once; the studio decides the order. A video leaves this as
    # soon as it is posted, so they are never all in memory for long.
    videos = {s.number: asyncio.create_task(_made(
        match_id, replay, s, cast, RECAP if s.number in first else MATCH)) for s in (
            *picked, *(s for s in told if s.beats and s.number not in first))}
    try:
        rounds = []
        for story in picked:
            data, kind = await videos[story.number], 'mp4'
            if not data:                # without ffmpeg it is a still of the big moment
                data, kind = await still(match_id, replay, story, cast, story.best), 'png'
            if data:
                rounds.append(Shown(story, data, kind))

        # A thread for a recap only once there is a video to put in it.
        threads: List[Optional[discord.Thread]] = [None] * len(recaps)
        if await _any(list(videos.values())):
            name = f"All rounds: {replay['map']}, {_result(replay, cast)}"
            threads = [await _open_thread(recap, name) for recap in recaps]
        for recap, thread in zip(recaps, threads) if rounds else ():
            try:
                await recap.reply(view=_watch_card(match_id, replay, cast, told, rounds, thread),
                                  files=_files(rounds), silent=True, mention_author=False)
            except SEND_ERRORS as e:
                log_error("posting a recap's rounds", e)
        del rounds

        last = None
        async for page in _pages(replay, told, videos):
            part = _part(replay, page[0].story.number)
            opens, last = part != last, part
            for i, thread in enumerate(threads):
                try:
                    if thread:
                        await thread.send(view=_page_card(replay, told, page, opens),
                                          files=_files(page), silent=True,
                                          allowed_mentions=discord.AllowedMentions.none())
                except (discord.NotFound, discord.Forbidden) as e:      # deleted, or locked
                    log_error("posting all rounds of a match, so the rest is left out", e)
                    threads[i] = None
                except SEND_ERRORS as e:
                    log_error("posting some rounds of a match", e)
    finally:
        for video in videos.values():
            video.cancel()
