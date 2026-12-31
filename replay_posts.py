"""The rounds of a match, under its recap: the two worth watching, and a thread
with all of them to scroll through.

A match has one such thread in a server, and everything that offers its rounds
leads there: the recap's button, the card with the two rounds, the recap of a
night and everyone's own list of games. After a match all of it is posted by
itself. On a recap that has none yet, the button opens it.

Rounds go into the thread in playing order, several to a message, and how far it
got is saved with every message, so after a restart it goes on where it stopped
(``finish``). The videos all end up in the library, so whatever anyone opens
later is there.
"""

import asyncio
import logging
from datetime import timedelta
from functools import partial
from io import BytesIO
from typing import AsyncIterator, Dict, List, NamedTuple, Optional, Set, Tuple

import discord
from discord.utils import snowflake_time, utcnow

import recap_message
import recap_work
import replay_store
import replay_video
from coach_view import ReviewButton
from database import database_manager
from match_view import AdvancedStatsButton
from replay_studio import MATCH, RECAP, studio
from replay_view import (MISSING, ReplayState, _card, _plain, _result, _tell, _title, open_replay,
                         picked, stars, video_item)
from replay_view import DYNAMIC_ITEMS as CARD_ITEMS
from round_picks import to_watch
from round_replay import HALF, Cast, Story
from utils import SEND_ERRORS, log_error, once
from valorant_client import valorant_client
from valorant_view import LinkButton

PAGE_BYTES = replay_video.MAX_BYTES     # Discord takes 10 MB, and counts more than the videos
PAGE_ROUNDS = 10                # files in one message; also far below 40 components
TRACKER = "https://tracker.gg/valorant/match/{}"
LONGEST = 150                   # letters of a headline
AGAIN_SECONDS = 30              # before a second try with the rounds to watch
GIVE_UP = timedelta(days=1)     # how old a thread may get before a failed try is the last
_HAS_THREAD = 160004            # Discord's code for a message that has a thread already
_no_threads: Set[int] = set()   # channels it has been said about

# (match, server) -> its thread, while one is being opened and filled
_posting: Dict[Tuple[str, int], 'asyncio.Future[Optional[discord.Thread]]'] = {}


class Shown(NamedTuple):
    story: Story
    data: bytes

    @property
    def filename(self) -> str:
        return f"round-{self.story.number}.mp4"


def _files(rounds: List[Shown]) -> List[discord.File]:
    return [discord.File(BytesIO(r.data), filename=r.filename) for r in rounds]


def _url(guild_id: int, thread_id: int) -> str:
    return f"https://discord.com/channels/{guild_id}/{thread_id}"


def rounds_link(match_id: str, guild: discord.Guild) -> Optional[str]:
    """Where this server can watch a match's rounds, if it can. Blocking."""
    thread = replay_store.thread_of(database_manager, match_id, guild.id)
    return thread and _url(guild.id, thread.thread_id)


# ---------------------------------------------------------------------------
# Buttons
# ---------------------------------------------------------------------------

class ReplayButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r'shooty:replay:(?P<match_id>[\w-]{1,48})'):
    """Leads to the match's rounds, and opens their thread if there is none."""

    def __init__(self, match_id: str) -> None:
        self.match_id = match_id
        super().__init__(discord.ui.Button(
            label="All rounds", emoji="🎬", style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:replay:{match_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['match_id'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await _answer(interaction, self.match_id)


def rounds_button(match_id: str, link: Optional[str], label: str = "All rounds"
                  ) -> discord.ui.Item:
    """Leads to a match's rounds. ``link`` is what ``rounds_link`` says; without
    one, pressing it opens them."""
    if link:
        return discord.ui.Button(label=label, emoji="🎬", url=link)
    button = ReplayButton(match_id)
    button.item.label = label
    return button


def recap_buttons(match_id: Optional[str], link: Optional[str] = None,
                  invite: bool = False) -> List[discord.ui.Item]:
    """What is under a recap, nothing without a match id. ``link`` is where its
    rounds are. An ``invite`` adds a button to link a Riot account, and then the
    row is full."""
    if not match_id:
        return []
    buttons = [AdvancedStatsButton(match_id), ReviewButton(match_id), rounds_button(match_id, link),
               discord.ui.Button(label="Tracker.gg", url=TRACKER.format(match_id))]
    return buttons + [LinkButton(discord.ButtonStyle.secondary)] * invite


def is_recap(message: discord.Message) -> bool:
    """Whether a message is about one match for everyone. Someone's own review of
    a match has the same buttons."""
    return not message.flags.ephemeral and any(
        custom_id.startswith("shooty:advstats:") for custom_id in recap_message.custom_ids(message))


# ---------------------------------------------------------------------------
# The rounds to watch
# ---------------------------------------------------------------------------

def _watch_card(match_id: str, replay: dict, cast: Cast, rounds: List[Shown],
                link: Optional[str]) -> discord.ui.LayoutView:
    """The headlines, and under them the videos. Discord puts two that share a
    gallery next to each other, and each in its own below the other."""
    lines = [f"### Rounds to watch: {_plain(str(replay['map']))}, {_result(replay, cast)}"]
    lines += [f"{'🏅' if story.won else '🔍'} **{_title(story)}: {_plain(story.headlines[0][:LONGEST])}**"
              for story in (shown.story for shown in rounds)]
    return _card(
        discord.ui.TextDisplay('\n'.join(lines)),
        discord.ui.MediaGallery(*(
            video_item(shown.filename, shown.story, replay['map']) for shown in rounds)),
        discord.ui.ActionRow(rounds_button(match_id, link)))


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
    starred, items = stars(told), []
    heading = _heading(replay, told, page[0].story.number) if opens else None
    if heading:
        items.append(discord.ui.TextDisplay(heading))
    for shown in page:
        story = shown.story
        mark = {True: "🟩", False: "🟥", None: "⬜"}[story.won]
        star = " ⭐" if story.number in starred else ""
        items += [discord.ui.TextDisplay(
            f"{mark} **Round {story.number}: {_plain(story.headlines[0][:LONGEST])}**{star}"),
            discord.ui.MediaGallery(video_item(shown.filename, story, replay['map']))]
    return _card(*items)


def _may_open(recap: discord.abc.Snowflake) -> bool:
    channel = recap.channel
    if not isinstance(channel, discord.TextChannel):
        return False
    may = channel.permissions_for(channel.guild.me)
    return may.create_public_threads and may.send_messages_in_threads and may.attach_files


async def _open_thread(recap: discord.Message, name: str) -> Optional[discord.Thread]:
    """A thread on the recap, or the one it has already."""
    try:
        if _may_open(recap):
            return await recap.create_thread(name=name[:100], auto_archive_duration=1440)
        reason = "not allowed here"
    except SEND_ERRORS as e:
        if getattr(e, 'code', None) == _HAS_THREAD:
            return await recap.guild.fetch_channel(recap.id)
        reason = str(e)
    if recap.channel.id not in _no_threads:
        _no_threads.add(recap.channel.id)
        logging.info(f"No thread for all rounds in {recap.channel}: {reason}")
    return None


async def _fill(thread: Optional[discord.Thread], replay: dict, told: List[Story],
                videos: Dict[int, asyncio.Task], saved: Optional[replay_store.Thread]
                ) -> Optional[replay_store.Thread]:
    """Put the rounds in the thread, and wait for all videos also without one.
    Returns how far it got when the rest has to be tried again (``finish``)."""
    owed = None
    before = saved.posted if saved else 0
    last = _part(replay, before) if before else None
    async for page in _pages(replay, [s for s in told if s.number > before], videos):
        part = _part(replay, page[0].story.number)
        opens, last = part != last, part
        if thread:
            try:
                await thread.send(view=_page_card(replay, told, page, opens), files=_files(page),
                                  silent=True, allowed_mentions=discord.AllowedMentions.none())
                saved = saved._replace(posted=page[-1].story.number)
                await asyncio.to_thread(replay_store.save_thread, database_manager, saved)
            except discord.NotFound:        # somebody deleted it
                await asyncio.to_thread(replay_store.forget_thread, database_manager, saved)
                thread = None
            except SEND_ERRORS as e:
                log_error("posting rounds in a match's thread", e)
                if isinstance(e, discord.Forbidden):
                    await _close(saved)
                else:
                    owed = saved
                thread = None
    if thread:
        await _close(saved)
    return owed


async def _close(saved: replay_store.Thread) -> None:
    """Nothing more goes in this thread. One that got nothing is forgotten, or
    the match's buttons would lead to an empty thread for good."""
    if saved.posted:
        await asyncio.to_thread(replay_store.save_thread, database_manager,
                                saved._replace(done=True))
    else:
        await asyncio.to_thread(replay_store.forget_thread, database_manager, saved)


# ---------------------------------------------------------------------------
# Posting
# ---------------------------------------------------------------------------

async def _made(match_id: str, replay: dict, story: Story, cast: Cast, priority: int
                ) -> Optional[bytes]:
    """The round's video. One that can't be made is left out, whatever happened."""
    try:
        return await studio.video(match_id, replay, story, cast, priority)
    except Exception as e:
        log_error(f"making the video of round {story.number}", e)
        return None


def _ask(match_id: str, replay: dict, cast: Cast, told: List[Story], first: Set[int]
         ) -> Dict[int, asyncio.Task]:
    """All the videos at once; the studio decides the order. Each leaves the
    result as it is posted, so they are never all in memory for long."""
    order = sorted((s for s in told if s.beats), key=lambda s: s.number not in first)
    return {s.number: asyncio.create_task(_made(
        match_id, replay, s, cast, RECAP if s.number in first else MATCH)) for s in order}


async def _any(videos: List[asyncio.Task]) -> bool:
    for video in videos:
        if await video:
            return True
    return False


async def _show_best(recap: discord.Message, match_id: str, replay: dict, cast: Cast,
                     rounds: List[Shown], link: Optional[str]) -> None:
    """The rounds to watch, under a recap. Nothing comes back to them later, so
    a broken connection gets a second chance here."""
    nonce = once('best', match_id, recap.id)
    for wait in (AGAIN_SECONDS, None):
        try:
            card = await recap.reply(view=_watch_card(match_id, replay, cast, rounds, link),
                                     files=_files(rounds), nonce=nonce, silent=True, mention_author=False)
            await asyncio.to_thread(replay_store.save_card, database_manager, match_id, recap.guild.id,
                                    replay_store.Card(card.channel.id, card.id))
            return
        except SEND_ERRORS as e:
            log_error("posting a recap's rounds", e)
            if wait is None or isinstance(e, (discord.Forbidden, discord.NotFound)):
                return
            await asyncio.sleep(wait)


async def follow(recaps: List[discord.Message], match_id: str, guild: discord.Guild,
                 client: discord.Client, highlights: bool = True) -> None:
    """Post a match's rounds: all of them in a thread on the first recap that can
    have one, and with ``highlights`` the ones to watch under every recap. After a
    restart it goes on with what is missing (``recap_work``)."""
    key = (match_id, guild.id)
    if key in _posting:
        return
    opened = _posting[key] = asyncio.get_running_loop().create_future()
    videos: Dict[int, asyncio.Task] = {}
    try:
        found = await _tell(match_id, guild, client)
        if found is None:
            logging.info(f"No round of match {match_id} can be shown")
            return
        replay, cast, told = found
        best = await asyncio.to_thread(to_watch, replay, cast, told) if highlights else []
        videos = _ask(match_id, replay, cast, told, {s.number for s in best})
        # Only once there is a video to put in it.
        thread = saved = None
        if await _any(list(videos.values())):
            name = f"All rounds: {replay['map']}, {_result(replay, cast)}"
            for recap in recaps:
                thread = thread or await _open_thread(recap, name)
        if thread:
            saved = await asyncio.to_thread(replay_store.thread_of, database_manager, match_id, guild.id)
            if not saved or saved.thread_id != thread.id:
                # One of ours that isn't saved is from before they were, and is full.
                # Anybody else's is for talking about the match, so the rounds fit in.
                full = thread.owner_id == client.user.id and thread.message_count > 0
                saved = replay_store.Thread(match_id, guild.id, thread.id, 0, full)
                await asyncio.to_thread(replay_store.save_thread, database_manager, saved)
        opened.set_result(thread)

        link = _url(guild.id, thread.id) if thread else None
        rounds = [Shown(s, data) for s, data in [(s, await videos[s.number]) for s in best] if data]
        for recap in recaps if highlights else ():
            if link:
                await _lead_there(recap, match_id, link)
            if rounds:
                await _show_best(recap, match_id, replay, cast, rounds, link)
        del rounds
        if highlights:
            await asyncio.to_thread(recap_work.rounds_done, database_manager, match_id, guild.id)
        if not (saved and saved.done):
            await _fill(thread, replay, told, videos, saved)
    except Exception as e:
        log_error("posting the rounds of a match", e)
    finally:
        _end(key, opened, videos)


def _end(key: Tuple[str, int], opened: asyncio.Future, videos: Dict[int, asyncio.Task]) -> None:
    del _posting[key]
    if not opened.done():
        opened.set_result(None)
    for video in videos.values():
        video.cancel()


async def _lead_there(recap: discord.Message, match_id: str, link: Optional[str]) -> None:
    """Make the recap's button a plain link, one tap instead of two, or without
    a link the button that opens a thread."""
    buttons = recap_buttons(match_id, link, LinkButton.ID in recap_message.custom_ids(recap))
    try:
        if recap.flags.components_v2:
            await recap_message.change(recap, partial(recap_message.put_buttons, buttons=buttons))
        else:       # from when a recap was an embed
            view = discord.ui.View(timeout=None)
            for button in buttons:
                view.add_item(button)
            await recap.edit(view=view)
    except SEND_ERRORS as e:
        log_error("linking a recap to its rounds", e)


async def thread_deleted(thread_id: int, channel: Optional[discord.TextChannel]) -> None:
    """Forget a thread somebody deleted, so its recap can open another."""
    saved = await asyncio.to_thread(replay_store.thread_by_id, database_manager, thread_id)
    if saved is None:
        return
    await asyncio.to_thread(replay_store.forget_thread, database_manager, saved)
    if channel is not None:             # a thread has the id of the message it is on
        try:
            recap = await channel.fetch_message(thread_id)
        except SEND_ERRORS:             # deleted as well, or out of reach
            return
        await _lead_there(recap, saved.match_id, None)


async def finish(client: discord.Client) -> None:
    """Go on with the threads that a restart or an error cut short. After a day
    the first try that fails is the last, as each makes and uploads the rounds."""
    for saved in await asyncio.to_thread(replay_store.unfinished_threads, database_manager):
        guild, key = client.get_guild(saved.guild_id), (saved.match_id, saved.guild_id)
        if guild is None or key in _posting:
            continue
        opened = _posting[key] = asyncio.get_running_loop().create_future()
        videos: Dict[int, asyncio.Task] = {}
        try:
            thread = await _existing(saved, guild)
            opened.set_result(thread)
            found = thread and await _tell(saved.match_id, guild, client)
            if thread and not found:
                await _close(saved)
            if found:
                replay, cast, told = found
                left = [s for s in told if s.number > saved.posted]
                videos = _ask(saved.match_id, replay, cast, left, set())
                owed = await _fill(thread, replay, told, videos, saved)
                if owed and utcnow() - snowflake_time(owed.thread_id) > GIVE_UP:
                    await _close(owed)
        except Exception as e:
            log_error("finishing the thread of a match", e)
        finally:
            _end(key, opened, videos)


async def _existing(saved: replay_store.Thread, guild: discord.Guild) -> Optional[discord.Thread]:
    """The thread itself, or None when it is gone."""
    try:
        return guild.get_thread(saved.thread_id) or await guild.fetch_channel(saved.thread_id)
    except (discord.NotFound, discord.Forbidden):
        await asyncio.to_thread(replay_store.forget_thread, database_manager, saved)
        return None


async def find_rounds(match_id: str, guild: Optional[discord.Guild]) -> Optional[str]:
    """Where a match's rounds are, or will be in a moment."""
    if guild is None:
        return None
    if (match_id, guild.id) in _posting:
        thread = await asyncio.shield(_posting[match_id, guild.id])
    else:
        saved = await asyncio.to_thread(replay_store.thread_of, database_manager, match_id, guild.id)
        thread = saved and await _existing(saved, guild)
    return _url(guild.id, thread.id) if thread else None


# ---------------------------------------------------------------------------
# Answering
# ---------------------------------------------------------------------------

async def _answer(interaction: discord.Interaction, match_id: str, number: int = 0) -> None:
    """Take whoever asked to the match's rounds. Where there can't be a thread,
    show one round with the way to the others, to everyone who sees the button."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    message, guild, client = interaction.message, interaction.guild, interaction.client
    say, work = partial(interaction.followup.send, ephemeral=True), None
    # A card can be about many matches, and a message can have only one thread.
    on_recap = is_recap(message)
    try:
        link = None if number else await find_rounds(match_id, guild)
        if link is None:
            if await valorant_client.get_replay(match_id) is None:
                await say(MISSING)
                return
            if not replay_video.available():
                await say("Videos can't be made right now.")
                return
            if on_recap and not number and _may_open(message):
                work = asyncio.create_task(
                    follow([message], match_id, guild, client, highlights=False))
                await asyncio.sleep(0)          # it has begun after this
                link = await find_rounds(match_id, guild)
        if link:
            view = discord.ui.View()
            view.add_item(rounds_button(match_id, link))
            await say("Every round of this match is in its thread.", view=view)
            if on_recap:
                await _lead_there(message, match_id, link)
        elif message.flags.ephemeral:
            await open_replay(say, ReplayState(match_id, number), guild, client)
        else:
            async def send(**card):
                sent = await message.reply(silent=True, mention_author=False, **card)
                await interaction.delete_original_response()    # the private "thinking"
                return sent
            await open_replay(send, ReplayState(match_id, number), guild, client)
    except Exception as e:
        log_error("opening a match's rounds", e)
        await say("Couldn't open the rounds. Try again in a moment.")
    finally:
        if work:
            await work


class AnyRoundSelect(discord.ui.DynamicItem[discord.ui.Select],
                     template=r'shooty:replay-any:(?P<match_id>[\w-]{1,48})'):
    """The menu on rounds to watch posted before there were threads."""

    def __init__(self, match_id: str) -> None:
        self.match_id = match_id
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:replay-any:{match_id}",
            options=[discord.SelectOption(label="Round", value="0")]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['match_id'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await _answer(interaction, self.match_id, picked(interaction))


DYNAMIC_ITEMS = (*CARD_ITEMS, ReplayButton, AnyRoundSelect)
