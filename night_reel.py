"""The reel of a night, in its recap: the best moments as one short video.

The recap is posted without it and gets it as soon as it is made (``NightRecaps``
says when). It is part of that message, so there is never a second one, and it goes
away with the recap when they play on. A recap can be replaced while its reel is still
being made: that one is dropped, and a reel only ever goes to the messages it was made
for. After a restart, a recent recap that has none yet gets another chance (``resume``).

What is in a reel is up to ``reel_moments``, and ``reel_video`` draws it.
"""

import asyncio
import logging
from datetime import datetime
from io import BytesIO
from typing import Dict, List, Sequence, Set, Tuple

import discord

import config
import recap_message
import reel_moments
import sessions
from database import database_manager
from reel_moments import Moment
from replay_studio import studio
from replay_view import cast_for
from session_view import _saved_replay, find
from sessions import Played
from utils import SEND_ERRORS, log_error

FILENAME = "highlights.mp4"
AGAIN_SECONDS = 60              # before a second try, which is the last


def clips(last: str, guild: discord.Guild, client: discord.Client) -> List[Tuple[dict, Moment]]:
    """What is in the reel of the night that ended with this match, each with the replay
    of its own match. Blocking."""
    night = find(last, guild)
    if night is None or night.last != last:         # they played on, so a new recap is due
        return []
    replays = {m: r for m, r in ((m, _saved_replay(m)) for m in night.matches) if r}
    # Friends who never linked an account belong to the squad as well.
    who = {**{puuid: puuid for puuid in sessions.teammates(night.matches, replays)},
           **{row["puuid"]: user for rows in night.matches.values() for user, row in rows.items()}}
    found: List[Moment] = []
    for match_id, replay in replays.items():
        cast = cast_for(replay, guild, client)
        squad = {i: who[player[0]] for i, player in enumerate(replay["players"])
                 if player[0] in who and cast.ours(i)}
        found += reel_moments.find(match_id, replay, cast, squad)
    return [(replays[moment.match], moment) for moment in reel_moments.choose(found)]


def _has_one(layout: discord.ui.LayoutView) -> bool:
    return any(FILENAME in item.media.url for part in layout.walk_children()
               if isinstance(part, discord.ui.MediaGallery) for item in part.items)


async def _lacks_one(recap: discord.PartialMessage) -> bool:
    """Whether a recap from before a restart is still there and has no reel."""
    try:
        layout = discord.ui.LayoutView.from_message(await recap.fetch())
    except SEND_ERRORS as e:
        logging.info(f"The recap of a night can't be read: {e}")
        return False
    layout.stop()
    return not _has_one(layout)


def _show(layout: discord.ui.LayoutView, reel: discord.ui.MediaGallery) -> None:
    """Between what a recap shows and its buttons."""
    card = layout.children[0]
    parts = list(card.children)
    at = next((n for n, part in enumerate(parts) if isinstance(part, discord.ui.ActionRow)),
              len(parts))
    card.clear_items()
    for part in (*parts[:at], reel, *parts[at:]):
        card.add_item(part)


async def _put(recap: discord.PartialMessage, data: bytes, words: str) -> bool:
    """Add the reel to a recap. False when that failed in a way another try can mend."""
    file = discord.File(BytesIO(data), filename=FILENAME)

    def edit(layout: discord.ui.LayoutView) -> List[discord.File]:
        if _has_one(layout):        # only the answer to the first try got lost
            return []
        _show(layout, discord.ui.MediaGallery(
            discord.MediaGalleryItem(file, description=words[:1024])))
        return [file]
    try:
        await recap_message.change(recap, edit, add=True)
        logging.info("Added the reel of a night to its recap")
    except (discord.Forbidden, discord.NotFound) as e:
        logging.info(f"The recap of a night takes no reel: {e}")        # such as a deleted one
    except SEND_ERRORS as e:
        log_error("adding a night's reel to its recap", e)
        return False
    return True


async def _make(last: str, guild: discord.Guild, client: discord.Client,
                recaps: Sequence[discord.PartialMessage]) -> None:
    """Make the reel of the night that ended with this match, if it has one, and put it
    into its ``recaps``."""
    try:
        shown = await asyncio.to_thread(clips, last, guild, client)
        if not shown:
            return
        words = "\n".join(reel_moments.in_words(moment, replay["map"])
                          for replay, moment in shown)
        data, left = None, list(recaps)
        for wait in (AGAIN_SECONDS, 0):
            data = data or await studio.reel(shown)
            if data:
                left = [recap for recap in left if not await _put(recap, data, words)]
            if not left:
                return
            await asyncio.sleep(wait)
        logging.warning("The recap of a night stays without its reel")
    except Exception as e:
        log_error("making the reel of a night", e)


class Reels:
    """Makes reels in the background. Each belongs to the messages of one recap."""

    def __init__(self, bot: discord.Client) -> None:
        self.bot = bot
        self._making: Dict[Tuple[int, str], asyncio.Task] = {}      # by server and last match
        self._resuming: Set[asyncio.Task] = set()                   # or they'd be garbage collected

    def _start(self, guild: discord.Guild, last: str,
               recaps: Sequence[discord.PartialMessage]) -> None:
        key = guild.id, last
        if key not in self._making:
            self._making[key] = asyncio.create_task(_make(last, guild, self.bot, recaps))
            self._making[key].add_done_callback(lambda _: self._making.pop(key))

    def follow(self, guild: discord.Guild, night: Played, recaps: Sequence[discord.Message]
               ) -> None:
        """These ``recaps`` of a night were just posted, so make its reel. What was still
        being made for the ones they replace is dropped."""
        for match_id in night.matches:
            outdated = self._making.get((guild.id, match_id))
            if outdated and recaps and match_id != night.last:
                outdated.cancel()
        if config.RECAP_ROUNDS and recaps:
            # As messages of the channel: the answer to a command can't be edited for long.
            self._start(guild, night.last, [
                recap.channel.get_partial_message(recap.id) for recap in recaps])

    def resume(self, guild: discord.Guild, since: datetime) -> None:
        """Go on with what the last run of the bot didn't get done: the recaps posted
        after ``since`` that have no reel."""
        if config.RECAP_ROUNDS:
            task = asyncio.create_task(self._resume(guild, since))
            self._resuming.add(task)
            task.add_done_callback(self._resuming.discard)

    async def _resume(self, guild: discord.Guild, since: datetime) -> None:
        try:
            recaps: Dict[str, List[discord.PartialMessage]] = {}
            for recap in await asyncio.to_thread(database_manager.get_night_recaps, guild.id):
                channel = self.bot.get_channel(recap['channel_id'])
                if channel and datetime.fromisoformat(recap['posted_at']) > since:
                    message = channel.get_partial_message(recap['message_id'])
                    if await _lacks_one(message):
                        recaps.setdefault(recap['last_match_id'], []).append(message)
            for last, messages in recaps.items():
                self._start(guild, last, messages)
        except Exception as e:
            log_error("going on with the reels of a server", e)
