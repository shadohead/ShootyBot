"""Scheduled sessions: reading the time typed for ``/shootytime``, and
announcing "shooty time" when it comes."""

import logging
import time
from datetime import datetime, timedelta

import discord
import pytz
from dateutil import parser
from discord.ext import commands, tasks

from config import MAX_SCHEDULED_HOURS, MESSAGES
from context_manager import context_manager
from handlers.message_formatter import get_party_mentions
from handlers.reaction_handler import party_lock, refresh_party_message, wait_until_party_ready

logger = logging.getLogger(__name__)

SCHEDULE_TIMEZONE = "US/Pacific"
# A reminder that came due while the bot was down is still worth sending for a
# while; after this it would only be confusing.
SCHEDULE_GRACE_SECONDS = 30 * 60


def parse_schedule_time(text: str) -> int:
    """Epoch seconds for a typed time such as "8:30 PM" or "20:30".

    A clock time that has already passed today means tomorrow when that is
    within reach, so "12:15 AM" works just before midnight. Raises
    ``ValueError`` carrying the message to show.
    """
    zone = pytz.timezone(SCHEDULE_TIMEZONE)
    now = datetime.now(zone)
    try:
        # Parsed against Pacific "today", wherever the host's clock is set.
        typed = parser.parse(text, default=now.replace(
            tzinfo=None, hour=0, minute=0, second=0, microsecond=0))
    except (ValueError, OverflowError):
        raise ValueError(MESSAGES["INVALID_TIME"])
    limit = timedelta(hours=MAX_SCHEDULED_HOURS)

    def localized(value: datetime) -> datetime:
        return zone.localize(value) if value.tzinfo is None else value

    when = localized(typed)
    if when < now:
        tomorrow = localized(typed + timedelta(days=1))
        if not now <= tomorrow <= now + limit:
            raise ValueError(MESSAGES["PAST_TIME"])
        when = tomorrow
    if when > now + limit:
        raise ValueError(MESSAGES["TOO_FAR_FUTURE"])
    return int(when.timestamp())


class ScheduledSessions(commands.Cog):
    """Announces sessions opened with ``/shootytime``."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.announce_scheduled.start()

    async def cog_unload(self) -> None:
        self.announce_scheduled.cancel()

    @tasks.loop(seconds=5)
    async def announce_scheduled(self) -> None:
        """Announce sessions whose time has come.

        The time lives in the saved queue rather than in a sleeping task, so a
        restart (updates land every 15 minutes) doesn't lose it.
        """
        now = time.time()
        for context in list(context_manager.contexts.values()):
            if not context.scheduled_for or context.scheduled_for > now:
                continue
            try:
                await self._announce(context)
            except Exception:
                logger.exception("Could not announce the session in channel %s", context.channel_id)

    @announce_scheduled.before_loop
    async def _before_announcing(self) -> None:
        await self.bot.wait_until_ready()
        await wait_until_party_ready(self.bot)

    async def _announce(self, context) -> None:
        async with party_lock(context):
            due = context.scheduled_for
            if not due or due > time.time():
                return
            # Cleared and saved before sending: announcing twice is worse than
            # losing one to a crash in between.
            context.scheduled_for = None
            context_manager.save_context(context.channel_id)
            channel = self.bot.get_channel(context.channel_id) or context.channel
            if channel is None or not context.current_session_id:
                return
            if time.time() - due <= SCHEDULE_GRACE_SECONDS:
                await channel.send(
                    f"Shooty time now! - <t:{due}:t>\n{get_party_mentions(context)}".strip(),
                    allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True))
            await refresh_party_message(channel, context)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ScheduledSessions(bot))
