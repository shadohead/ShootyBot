"""What the party card's buttons, panel and schedule actually do.

Every change follows the same order as commands and reactions do: take the
channel's party lock, change the context, save it, then draw. A click is
normally answered by redrawing the clicked card in the interaction response
itself, which is one round trip and isn't subject to the message-edit rate
limit. Only a click that would have to wait (another change in flight, or
startup recovery) is acknowledged first and drawn afterwards.
"""

import logging
import random
import time
from datetime import datetime, timedelta
from typing import Any, List, Optional

import discord
import pytz
from dateutil import parser
from discord.ext import commands, tasks

from config import MAX_SCHEDULED_HOURS, MESSAGES
from context_manager import context_manager
from handlers.reaction_handler import (ensure_party_recovered, party_busy, party_lock,
                                       party_message_lock, refresh_party_message,
                                       repost_party_message, track_session_participation,
                                       wait_until_party_ready)
from party_view import (MAX_BUTTON_GUESTS, MAX_PARTY_SIZE, ended_layout, message_url,
                        notice_layout, panel_layout, party_layout, party_mentions)

logger = logging.getLogger(__name__)

SCHEDULE_TIMEZONE = "US/Pacific"
# A reminder that came due while the bot was down is still worth sending for a
# while; after this it would only be confusing.
SCHEDULE_GRACE_SECONDS = 30 * 60
PING_COOLDOWN_SECONDS = 20

_NO_PINGS = discord.AllowedMentions.none()
_PING_USERS = discord.AllowedMentions(everyone=False, roles=False, users=True)

_PING_LINES = (
    "{who} is rounding everyone up.",
    "{who} says get in here.",
    "{who} is in the lobby, tapping their foot.",
    "{who} has the queue button hovered.",
    "{who} called. You know what for.",
)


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


class ScheduleModal(discord.ui.Modal, title="When are we playing?"):
    """Pick a quick delay, or type a time."""

    quick = discord.ui.Label(
        text="Quick pick",
        component=discord.ui.RadioGroup(required=False, options=[
            discord.RadioGroupOption(label="In 15 minutes", value="15"),
            discord.RadioGroupOption(label="In 30 minutes", value="30"),
            discord.RadioGroupOption(label="In 1 hour", value="60"),
            discord.RadioGroupOption(label="In 2 hours", value="120"),
        ]))
    exact = discord.ui.Label(
        text="Or a specific time",
        description=f"Pacific time, up to {MAX_SCHEDULED_HOURS} hours ahead. Wins over the quick pick.",
        component=discord.ui.TextInput(required=False, max_length=20,
                                       placeholder="8:30 PM or 20:30"))

    def __init__(self, cog: 'PartyControls', session_id: str) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.session_id = session_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.submit_schedule(
            interaction, self.session_id, self.exact.component.value, self.quick.component.value)


async def tell(interaction: discord.Interaction, text: str) -> None:
    """Say something only the person who clicked can see."""
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


class PartyControls(commands.Cog):
    """Answers the party card's controls and announces scheduled sessions."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._last_ping = {}

    async def cog_load(self) -> None:
        self.announce_scheduled.start()

    async def cog_unload(self) -> None:
        self.announce_scheduled.cancel()

    # --- entry points ------------------------------------------------------

    async def _enter(self, interaction: discord.Interaction) -> Any:
        """The channel's context, once it can be trusted. None if it can't."""
        context = context_manager.get_context(interaction.channel_id)
        ready = getattr(self.bot, "_party_state_ready", None)
        must_wait = (ready is not None and not ready.is_set()) or party_busy(context)
        if must_wait and not interaction.response.is_done():
            await interaction.response.defer()
        await wait_until_party_ready(self.bot)
        try:
            await ensure_party_recovered(self.bot, context)
        except RuntimeError:
            await tell(interaction, "Still catching up after a restart. Try again in a few seconds.")
            return None
        context.channel = interaction.channel
        return context

    async def handle_button(self, interaction: discord.Interaction, action: str,
                            session_id: str) -> None:
        """A control on a party card was pressed."""
        if action == 'start':
            await self._start(interaction)
            return
        context = await self._enter(interaction)
        if context is None:
            return
        async with party_lock(context):
            if not self._is_live(context, session_id):
                await self._answer_stale(interaction, context)
                return
            if action == 'ping':
                await self._ping(interaction, context)
                return
            if action == 'more':
                await interaction_send_panel(interaction, context)
                return
            if action == 'bump':
                if not interaction.response.is_done():
                    await interaction.response.defer()
                await repost_party_message(interaction.channel, context)
                return
            was_in = self._queued(context, interaction.user)
            refusal = self._change_queue(context, interaction.user, action)
            if refusal:
                await tell(interaction, refusal)
                return
            await self._redraw_clicked(interaction, context)
        await self.bot.update_status_with_queue_count()
        if not was_in and self._queued(context, interaction.user):
            await track_session_participation(context, interaction.user)

    async def handle_panel(self, interaction: discord.Interaction, action: str,
                           session_id: str, values: List[str]) -> None:
        """A control on the private settings panel was used."""
        if action == 'schedule' and self._is_live(
                context_manager.get_context(interaction.channel_id), session_id):
            # A modal has to be the first response, so it can't wait for a
            # lock. Nothing changes until it is submitted.
            await interaction.response.send_modal(ScheduleModal(self, session_id))
            return
        context = await self._enter(interaction)
        if context is None:
            return
        if action == 'end':
            await self._end(interaction, context, session_id)
            return
        async with party_lock(context):
            if not self._is_live(context, session_id):
                await self._answer_stale(interaction, context)
                return
            note = self._change_settings(context, interaction.user, action, values)
            await self._redraw_panel(interaction, context, note)
            await refresh_party_message(interaction.channel, context)
        await self.bot.update_status_with_queue_count()

    async def submit_schedule(self, interaction: discord.Interaction, session_id: str,
                              exact: Optional[str], quick: Optional[str]) -> None:
        """The schedule modal was sent."""
        try:
            if exact and exact.strip():
                when = parse_schedule_time(exact.strip())
            elif quick:
                when = int(time.time()) + int(quick) * 60
            else:
                await tell(interaction, "Pick a delay or type a time first.")
                return
        except ValueError as e:
            await tell(interaction, str(e))
            return
        context = await self._enter(interaction)
        if context is None:
            return
        async with party_lock(context):
            if not self._is_live(context, session_id):
                await self._answer_stale(interaction, context)
                return
            context.scheduled_for = when
            await self._redraw_panel(interaction, context, f"Set for <t:{when}:t>.")
            await refresh_party_message(interaction.channel, context)

    # --- queue changes -----------------------------------------------------

    @staticmethod
    def _is_live(context, session_id: str) -> bool:
        return bool(context.current_session_id) and context.current_session_id == session_id

    @staticmethod
    def _queued(context, user) -> bool:
        return user in context.bot_soloq_user_set or user in context.bot_fullstack_user_set

    def _change_queue(self, context, user, action: str) -> Optional[str]:
        """Apply a one-tap change. Returns why not, if it didn't apply."""
        queued = self._queued(context, user)
        if action == 'join':
            if context.is_soloq_user(user):
                return "You're already in. Hit **Leave** if you can't make it."
            context.add_soloq_user(user)
        elif action == 'stack':
            if user in context.bot_fullstack_user_set:
                return "You're already down for a full stack. Hit **Leave** if you can't make it."
            context.remove_soloq_user(user)
            context.add_fullstack_user(user)
        elif action == 'ready':
            if user in context.bot_ready_user_set and queued:
                context.bot_ready_user_set.discard(user)
            else:
                if not queued:
                    context.add_soloq_user(user)
                context.bot_ready_user_set.add(user)
        elif action == 'leave':
            if not queued:
                return "You're not in this queue."
            context.remove_user(user)
        elif action == 'guest':
            if not queued:
                return "Join the queue first, then add your guests."
            guests = context.get_plus_ones(user)
            if guests >= MAX_BUTTON_GUESTS:
                return f"That's {guests} guests already. Use `/stplus` if you really mean it."
            context.set_plus_ones(user, guests + 1)
        else:
            return "That button isn't available anymore."
        return None

    def _change_settings(self, context, user, action: str, values: List[str]) -> str:
        """Apply a panel change and describe it."""
        if action == 'guests' and values:
            if not self._queued(context, user):
                return "Join the queue first, then add your guests."
            count = min(int(values[0]), MAX_BUTTON_GUESTS)
            context.set_plus_ones(user, count)
            return f"You're bringing {count}." if count else "No guests."
        if action == 'size' and values:
            size = max(1, min(int(values[0]), MAX_PARTY_SIZE))
            context.set_party_max_size(size)
            return f"Party size is now {size}."
        if action == 'kick' and values:
            target = next((m for m in context.bot_soloq_user_set | context.bot_fullstack_user_set
                           if m.id == int(values[0])), None)
            if target is None:
                return "They already left."
            context.remove_user(target)
            logger.info("%s removed %s from the queue in channel %s",
                        user.id, target.id, context.channel_id)
            return "Removed from the queue."
        if action == 'clear':
            context.backup_state()
            context.reset_users()
            return "Queue cleared. **Undo clear** brings everyone back."
        if action == 'restore':
            return ("Everyone's back." if context.restore_state()
                    else "There's nothing to bring back.")
        if action == 'unschedule':
            context.scheduled_for = None
            return "Time removed."
        return "That didn't work. Try again."

    async def _ping(self, interaction: discord.Interaction, context) -> None:
        mentions = party_mentions(context)
        if not mentions:
            await tell(interaction, MESSAGES["NO_MEMBERS"])
            return
        now = time.monotonic()
        if now - self._last_ping.get(context.channel_id, float('-inf')) < PING_COOLDOWN_SECONDS:
            await tell(interaction, "They were just pinged. Give them a second.")
            return
        self._last_ping[context.channel_id] = now
        line = random.choice(_PING_LINES).format(
            who=discord.utils.escape_markdown(interaction.user.display_name))
        text = f"{mentions}\n-# {line}"
        if interaction.response.is_done():
            await interaction.followup.send(text, allowed_mentions=_PING_USERS)
        else:
            await interaction.response.send_message(text, allowed_mentions=_PING_USERS)

    # --- sessions ----------------------------------------------------------

    async def _start(self, interaction: discord.Interaction) -> None:
        """Open a session from a button, unless one is already running."""
        # Opening posts a new card and may retire an old one: acknowledge now.
        await interaction.response.defer()
        context = await self._enter(interaction)
        if context is None:
            return
        async with party_lock(context):
            if context.current_session_id and context.current_st_message_id:
                url = message_url(interaction.channel, context.current_st_message_id)
                await tell(interaction, "There's already a queue going" + (f": {url}" if url else "."))
                return
            await self.bot.get_cog('SessionCommands').open_session(
                context, interaction.channel, interaction.user, interaction.channel.send)

    async def _end(self, interaction: discord.Interaction, context, session_id: str) -> None:
        # The recap reads match history, which can take a while.
        if not interaction.response.is_done():
            await interaction.response.defer()
        async with party_lock(context):
            if not self._is_live(context, session_id):
                await self._answer_stale(interaction, context)
                return
            await interaction.edit_original_response(view=notice_layout("Session ended."))
            await self.bot.get_cog('SessionCommands').close_session(
                context, interaction.guild, interaction.channel.send)

    # --- drawing -----------------------------------------------------------

    async def _redraw_clicked(self, interaction: discord.Interaction, context) -> None:
        """Save, then show the change on the clicked card and on the queue's
        own post when those differ (a ``/sts`` copy was clicked)."""
        context_manager.save_context(context.channel_id)
        is_queue_post = interaction.message.id == context.current_st_message_id
        try:
            await self._respond_with(interaction, context,
                                     lambda: party_layout(context, announce=is_queue_post))
        except discord.HTTPException as e:
            # The change is saved. Fall back to an ordinary edit of the post.
            logger.warning("Could not answer a party click in %s: %s", context.channel_id, e)
            is_queue_post = False
        if not is_queue_post:
            await refresh_party_message(interaction.channel, context)

    async def _redraw_panel(self, interaction: discord.Interaction, context, note: str) -> None:
        context_manager.save_context(context.channel_id)
        try:
            await self._respond_with(interaction, context, lambda: panel_layout(
                context, interaction.user, can_restore=context.has_backup(), note=note))
        except discord.HTTPException as e:
            logger.warning("Could not redraw the party panel in %s: %s", context.channel_id, e)

    @staticmethod
    async def _respond_with(interaction: discord.Interaction, context, build) -> None:
        """Replace the message the control is on, ordered with other edits."""
        lock = party_message_lock(context)
        if lock.locked() and not interaction.response.is_done():
            await interaction.response.defer()
        async with lock:
            if interaction.response.is_done():
                await interaction.edit_original_response(view=build(), allowed_mentions=_NO_PINGS)
            else:
                await interaction.response.edit_message(view=build(), allowed_mentions=_NO_PINGS)

    async def _answer_stale(self, interaction: discord.Interaction, context) -> None:
        """A control outlived its session: retire its card and say what's live."""
        layout = (notice_layout("That session is over.")
                  if interaction.message and interaction.message.flags.ephemeral
                  else ended_layout())
        try:
            if interaction.response.is_done():
                await interaction.edit_original_response(view=layout, allowed_mentions=_NO_PINGS)
            else:
                await interaction.response.edit_message(view=layout, allowed_mentions=_NO_PINGS)
        except discord.HTTPException as e:
            logger.info("Could not retire a stale card in %s: %s", context.channel_id, e)
        url = (message_url(interaction.channel, context.current_st_message_id)
               if context.current_session_id else None)
        await tell(interaction, f"That queue is over. The live one is here: {url}" if url
                   else "That queue is over. Start a new one with `/st`.")

    # --- schedule ----------------------------------------------------------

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
            if time.time() - due > SCHEDULE_GRACE_SECONDS:
                await refresh_party_message(channel, context)
                return
            mentions = party_mentions(context)
            await channel.send(f"🔔 **Shooty time now!** <t:{due}:t>" + (f"\n{mentions}" if mentions else ""),
                               allowed_mentions=_PING_USERS)
            await repost_party_message(channel, context)


async def interaction_send_panel(interaction: discord.Interaction, context) -> None:
    """Open the private settings panel."""
    view = panel_layout(context, interaction.user, can_restore=context.has_backup())
    if interaction.response.is_done():
        await interaction.followup.send(view=view, ephemeral=True)
    else:
        await interaction.response.send_message(view=view, ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PartyControls(bot))
