"""Shows a match as it really was in what was posted before its replay file came.

A recap's videos are made right after a match, with a guess at how everybody moved
between the kills. Whoever then downloads the match in the game sends its file
(``replay_inbox``), and all of those videos are made again and take the place of the
old ones, in the same messages. Nobody is notified.

A match waits in ``late_recordings`` until that is done, so a restart or an error only
puts it off.
"""

import asyncio
import contextlib
import logging
import re
import time
from typing import Dict, List, NamedTuple, Optional

import discord

import replay_posts
import replay_store
import stage_video
from database import database_manager
from replay_posts import PAGE_BYTES, Shown
from replay_view import _tell
from utils import SEND_ERRORS, log_error

GIVE_UP_SECONDS = 86_400        # after its file came
SCANNED = 200                   # messages of a thread, which people talk in as well

_one = asyncio.Lock()


class Page(NamedTuple):
    message: discord.Message
    numbers: List[int]          # the rounds in it


def _rounds_in(message: discord.Message) -> List[int]:
    """By the names of its videos. A message like ours has its files in galleries and an
    empty list of attachments."""
    found = [re.search(r"/round-(\d+)\.mp4(?:\?|$)", item.media.url)
             for top in message.components for part in (top, *getattr(top, "children", ()))
             if isinstance(part, discord.MediaGalleryComponent) for item in part.items]
    return [int(name[1]) for name in found if name]


async def _pages(thread: discord.Thread, me: int) -> List[Page]:
    """Our messages with rounds, in playing order."""
    return [Page(message, _rounds_in(message)) async for message in thread.history(limit=SCANNED, oldest_first=True)
            if message.author.id == me and _rounds_in(message)]


async def _again(message, view: discord.ui.LayoutView, rounds: List[Shown]) -> None:
    await message.edit(view=view, attachments=replay_posts._files(rounds),
                       allowed_mentions=discord.AllowedMentions.none())


class _Renewal:
    """One match in one server."""

    def __init__(self, match_id: str, replay: dict, cast, told, videos: Dict[int, asyncio.Task]) -> None:
        self.match_id, self.replay, self.cast, self.told = match_id, replay, cast, told
        self.videos = videos

    async def _shown(self, numbers: List[int]) -> List[Shown]:
        made = [(n, await self.videos[n]) for n in numbers if n in self.videos]
        if len(made) < len(numbers) or not all(data for _, data in made):
            raise RuntimeError("a round could not be made again")
        return [Shown(self.told[n - 1], data) for n, data in made]

    async def card(self, message, link: Optional[str], numbers: List[int]) -> None:
        rounds = await self._shown(numbers)
        await _again(message, replay_posts._watch_card(self.match_id, self.replay, self.cast, rounds, link), rounds)

    async def thread(self, thread: discord.Thread, saved: replay_store.Thread, pages: List[Page]) -> None:
        if thread.archived:             # or its messages can't be changed
            await thread.edit(archived=False)
        rounds = [await self._shown(page.numbers) for page in pages]
        if any(sum(len(r.data) for r in page) > PAGE_BYTES for page in rounds):
            # These were posted as smaller videos, so they have to go into more messages.
            saved = saved._replace(posted=0, done=False)
            await asyncio.to_thread(replay_store.save_thread, database_manager, saved)
            for page in pages:
                with contextlib.suppress(discord.NotFound):
                    await page.message.delete()
            await replay_posts._fill(thread, self.replay, self.told, self.videos, saved)
            return
        last = None
        for page, shown in zip(pages, rounds):
            part = replay_posts._part(self.replay, page.numbers[0])
            await _again(page.message, replay_posts._page_card(self.replay, self.told, shown, part != last), shown)
            last = part


async def _renew(match_id: str, guild: discord.Guild, client: discord.Client) -> bool:
    """Whether everything of a match in a server is as new now."""
    key = (match_id, guild.id)
    saved = await asyncio.to_thread(replay_store.thread_of, database_manager, match_id, guild.id)
    if key in replay_posts._posting or saved and not saved.done:
        return False                    # it is still being posted, with old videos and new ones
    opened = replay_posts._posting[key] = asyncio.get_running_loop().create_future()
    videos: Dict[int, asyncio.Task] = {}
    try:
        thread = saved and await replay_posts._existing(saved, guild)
        opened.set_result(thread)
        found = await _tell(match_id, guild, client)
        if found is None or not stage_video.available(found[0]["map"]):
            return True
        cards = []
        for card in await asyncio.to_thread(replay_store.cards_of, database_manager, match_id, guild.id):
            channel = guild.get_channel_or_thread(card.channel_id)
            try:
                message = channel and await channel.fetch_message(card.message_id)
            except (discord.NotFound, discord.Forbidden):
                continue                # somebody deleted it
            if message and _rounds_in(message):
                cards.append(message)
        pages = await _pages(thread, client.user.id) if thread else []
        first = {n for message in cards for n in _rounds_in(message)}
        wanted = first | {n for page in pages for n in page.numbers}
        replay, cast, told = found
        videos = replay_posts._ask(match_id, replay, cast, [s for s in told if s.number in wanted], first)
        renewal = _Renewal(match_id, replay, cast, told, videos)
        link = replay_posts._url(guild.id, thread.id) if thread else None
        for message in cards:
            await renewal.card(message, link, _rounds_in(message))
        if pages:
            await renewal.thread(thread, saved, pages)
        return True
    finally:
        replay_posts._end(key, opened, videos)


async def renew(client: discord.Client) -> None:
    """Go through all matches whose file came since they were posted."""
    async with _one:
        for match_id, received in await asyncio.to_thread(replay_store.late_recordings, database_manager):
            done = True
            guilds = await asyncio.to_thread(replay_store.guilds_with, database_manager, match_id)
            for guild_id in guilds | {guild for match, guild in replay_posts._posting if match == match_id}:
                guild = client.get_guild(guild_id)
                try:
                    done &= guild is None or await _renew(match_id, guild, client)
                except (*SEND_ERRORS, RuntimeError) as e:
                    log_error("showing a match as it really was", e)
                    done = False
            if done or time.time() - received > GIVE_UP_SECONDS:
                await asyncio.to_thread(replay_store.recording_shown, database_manager, match_id)
            if done:
                logging.info("Match %s is shown as it really was", match_id)

