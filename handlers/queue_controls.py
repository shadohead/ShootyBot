"""What the queue's buttons and its private settings panel do.

Changes follow the same order as commands and reactions: take the channel's
party lock, change the context, save it, then draw.
"""

import logging
import time
from typing import List, Optional

import discord
from discord.ext import commands

from config import MAX_SCHEDULED_HOURS, MESSAGES
from context_manager import context_manager
from handlers.message_formatter import get_party_mentions
from handlers.reaction_handler import (ensure_party_recovered, party_busy, party_lock,
                                       party_message_lock, refresh_party_message, rendered_queue,
                                       repost_party_message, track_session_participation,
                                       wait_until_party_ready)
from handlers.schedule import parse_schedule_time
from queue_view import MAX_PANEL_GUESTS, MAX_PARTY_SIZE, notice_layout, panel_layout

logger = logging.getLogger(__name__)

_SESSION_OVER = "That session is over. Start a new one with `/st`."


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

    def __init__(self, cog: 'QueueControls', session_id: str) -> None:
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


async def _show(interaction: discord.Interaction, layout: discord.ui.LayoutView) -> None:
    """Redraw the panel the control is on."""
    try:
        if interaction.response.is_done():
            await interaction.edit_original_response(view=layout)
        else:
            await interaction.response.edit_message(view=layout)
    except discord.HTTPException as e:
        # The change itself is saved; only this person's panel is out of date.
        logger.warning("Could not redraw a settings panel: %s", e)


class QueueControls(commands.Cog):
    """Answers the queue's buttons and the settings panel."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _enter(self, interaction: discord.Interaction, **defer):
        """The channel's context, once it can be trusted. None if it can't."""
        context = context_manager.get_context(interaction.channel_id)
        ready = getattr(self.bot, "_party_state_ready", None)
        if (ready is not None and not ready.is_set()) or party_busy(context):
            # Discord drops an interaction that isn't answered in 3 seconds.
            await interaction.response.defer(**defer)
        await wait_until_party_ready(self.bot)
        try:
            await ensure_party_recovered(self.bot, context)
        except RuntimeError:
            await tell(interaction, "Still catching up after a restart. Try again in a few seconds.")
            return None
        context.channel = interaction.channel
        return context

    async def handle_button(self, interaction: discord.Interaction, action: str) -> None:
        """A button under the queue was pressed."""
        if action == 'settings':
            await self.open_panel(interaction)
            return
        context = await self._enter(interaction)
        if context is None:
            return
        user = interaction.user
        async with party_lock(context):
            if not context.current_session_id or interaction.message.id != context.current_st_message_id:
                await tell(interaction, "This queue has moved or ended. Use the newest one, or `/st`.")
                return
            context.touch(user)
            if action == 'mention':
                context_manager.save_context(context.channel_id)
                await self._mention(interaction, context)
            elif action == 'repost':
                if not interaction.response.is_done():
                    await interaction.response.defer()
                await repost_party_message(interaction.message, context)
            elif action in ('join', 'fullstack'):
                joined = self._toggle(context, user, action)
                await self._redraw_queue(interaction, context)
                if joined:
                    await track_session_participation(context, user)
        await self.bot.update_status_with_queue_count()

    @staticmethod
    def _toggle(context, user, action: str) -> bool:
        """Join, switch, or leave when it's the one they already picked."""
        chosen = context.bot_soloq_user_set if action == 'join' else context.bot_fullstack_user_set
        if user in chosen:
            context.remove_user(user)
            return False
        context.bot_soloq_user_set.discard(user)
        context.bot_fullstack_user_set.discard(user)
        chosen.add(user)
        return True

    @staticmethod
    async def _redraw_queue(interaction: discord.Interaction, context) -> None:
        """Save, then answer the press with the updated queue: one request."""
        context_manager.save_context(context.channel_id)
        async with party_message_lock(context):
            rendered = rendered_queue(context)
            try:
                if interaction.response.is_done():
                    await interaction.edit_original_response(**rendered)
                else:
                    await interaction.response.edit_message(**rendered)
            except discord.HTTPException as e:
                # The press expired, but everyone else still needs to see it.
                logger.warning("Could not answer a queue button, editing instead: %s", e)
                await interaction.message.edit(**rendered)

    @staticmethod
    async def _mention(interaction: discord.Interaction, context) -> None:
        mentions = get_party_mentions(context)
        if not mentions:
            await tell(interaction, MESSAGES["NO_MEMBERS"])
            return
        send = (interaction.followup.send if interaction.response.is_done()
                else interaction.response.send_message)
        await send(mentions, allowed_mentions=discord.AllowedMentions(
            everyone=False, roles=False, users=True))

    async def open_panel(self, interaction: discord.Interaction) -> None:
        """⚙️ was pressed: show the settings to that person only."""
        context = await self._enter(interaction, ephemeral=True, thinking=True)
        if context is None:
            return
        if not context.current_session_id:
            await tell(interaction, _SESSION_OVER)
            return
        view = panel_layout(context, interaction.user)
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)

    async def handle_panel(self, interaction: discord.Interaction, action: str,
                           session_id: str, values: List[str]) -> None:
        """A control on the panel was used."""
        if (action == 'schedule' and context_manager.get_context(
                interaction.channel_id).current_session_id == session_id):
            # A form has to be the first response, so it can't wait for a
            # lock. Nothing changes until it is submitted.
            await interaction.response.send_modal(ScheduleModal(self, session_id))
            return
        context = await self._enter(interaction)
        if context is None:
            return
        if action == 'end' and not interaction.response.is_done():
            # The recap reads match history, which can take a while.
            await interaction.response.defer()
        async with party_lock(context):
            if context.current_session_id != session_id:
                await _show(interaction, notice_layout(_SESSION_OVER))
                return
            if action == 'end':
                await _show(interaction, notice_layout("Session ended."))
                await self.bot.get_cog('SessionCommands').close_session(
                    context, interaction.guild, interaction.channel.send)
                return
            await self._apply(interaction, context,
                              self._change(context, interaction.user, action, values))
        await self.bot.update_status_with_queue_count()

    async def submit_schedule(self, interaction: discord.Interaction, session_id: str,
                              exact: Optional[str], quick: Optional[str]) -> None:
        """The "Set a time" form was sent."""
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
            if context.current_session_id != session_id:
                await _show(interaction, notice_layout(_SESSION_OVER))
                return
            context.scheduled_for = when
            await self._apply(interaction, context, f"Set for <t:{when}:t>.")

    @staticmethod
    async def _apply(interaction: discord.Interaction, context, note: str) -> None:
        """Save a change, then show it on the panel and on the queue."""
        context.touch(interaction.user)
        context_manager.save_context(context.channel_id)
        await _show(interaction, panel_layout(context, interaction.user, note))
        await refresh_party_message(interaction.channel, context)

    @staticmethod
    def _change(context, user, action: str, values: List[str]) -> str:
        """Apply a panel change and describe it."""
        members = context.bot_soloq_user_set | context.bot_fullstack_user_set
        if action == 'guests' and values:
            if user not in members:
                return "Join the queue first, then add your guests."
            count = min(int(values[0]), MAX_PANEL_GUESTS)
            context.set_plus_ones(user, count)
            return f"You're bringing {count}." if count else "No guests."
        if action == 'size' and values:
            size = max(1, min(int(values[0]), MAX_PARTY_SIZE))
            context.set_party_max_size(size)
            return f"Party size is now {size}."
        if action == 'kick' and values:
            target = next((m for m in members if m.id == int(values[0])), None)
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


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(QueueControls(bot))
