import contextlib
import copy
import time
from datetime import datetime, timedelta
from typing import List, Optional

import discord
import pytz
from discord import app_commands
from discord.ext import commands

from base_commands import BaseCommandCog
from channel_game import VALORANT, channel_games
from config import MAX_SCHEDULED_HOURS, MESSAGES
from context_manager import context_manager
from data_manager import data_manager
from handlers.message_formatter import get_party_mentions, party_status_message
from handlers.reaction_handler import (offer_reactions, party_lock, refresh_party_message,
                                       retire_party_message, serialized_party_command)
from handlers.schedule import SCHEDULE_TIMEZONE, parse_schedule_time
from recap_posts import channels_for
from setup_view import question_layout


async def schedule_autocomplete(interaction: discord.Interaction, current: str
                                ) -> List[app_commands.Choice[str]]:
    """Suggest the coming quarter hours, or confirm what is being typed."""
    zone = pytz.timezone(SCHEDULE_TIMEZONE)
    now = datetime.now(zone)
    current = (current or "").strip()
    if current:
        try:
            typed = datetime.fromtimestamp(parse_schedule_time(current), zone)
        except ValueError:
            typed = None
        if typed:
            return [_time_choice(typed, now)]
    slot = now + timedelta(minutes=15 - now.minute % 15)
    slot = slot.replace(second=0, microsecond=0)
    slots = [slot + timedelta(minutes=15 * i) for i in range(4 * MAX_SCHEDULED_HOURS - 1)]
    choices = [_time_choice(zone.normalize(when), now) for when in slots]
    return [c for c in choices if c.name.lower().startswith(current.lower())][:25]


def _time_choice(when: datetime, now: datetime) -> app_commands.Choice:
    clock = when.strftime('%I:%M %p').lstrip('0')
    minutes = max(1, round((when - now).total_seconds() / 60))
    away = f"{minutes} min" if minutes < 60 else f"{minutes // 60}h {minutes % 60:02d}m"
    return app_commands.Choice(name=f"{clock} Pacific (in {away})", value=clock)


class SessionCommands(BaseCommandCog):
    """Starting and ending a queue. Only ``/st`` is in the slash menu. The others
    only work when typed, for whoever is used to them: the queue's reactions and
    ``/stsettings`` do the same."""

    @commands.hybrid_command(
        name="st",
        description="Starts a Fresh Shooty Session (FSS™)"
    )
    @app_commands.rename(game_time="time")
    @app_commands.describe(game_time="For later: Pacific time, like 8:30 PM. Everyone in is pinged then")
    @app_commands.autocomplete(game_time=schedule_autocomplete)
    @serialized_party_command
    async def start_session(self, ctx: commands.Context, *, game_time: Optional[str] = None) -> None:
        when = None
        # "$st anyone?" is no time, and never kept a queue from opening.
        if game_time and (ctx.interaction or any(c.isdigit() for c in game_time)):
            try:
                when = parse_schedule_time(game_time)
            except ValueError as e:
                await self.send_error_embed(ctx, "Check the Time", str(e))
                return
        try:
            await self.defer_if_slash(ctx)
            await self._open_session(ctx, scheduled_for=when)
        except Exception as e:
            self.logger.error(f"Error starting session: {e}")
            await self.send_error_embed(ctx, "Session Start Failed", "Failed to start session. Please try again.")
            return
        # Only somebody who can answer is asked, and only they see it.
        if (ctx.interaction and ctx.interaction.permissions.manage_channels
                and channel_games.should_ask(ctx.guild, ctx.channel.id)):
            with contextlib.suppress(discord.HTTPException):
                await ctx.interaction.followup.send(view=question_layout(), ephemeral=True)

    async def _open_session(self, ctx: commands.Context, scheduled_for: Optional[int] = None) -> None:
        """Post a new queue with its starter in it. The caller holds the party lock."""
        self.logger.info("Starting new shooty session")
        channel_id = ctx.channel.id
        shooty_context = context_manager.get_context(channel_id)
        # Keep a live channel reference so voice-channel presence can be resolved
        shooty_context.channel = ctx.channel

        # Write the finished text from a draft: it takes one request, and a
        # failed send leaves the old queue and session intact.
        draft = copy.copy(shooty_context)
        draft.bot_soloq_user_set = {ctx.author}
        draft.bot_fullstack_user_set = set()
        draft.plus_ones = {}
        draft.last_active = {ctx.author.id: int(time.time())}
        draft.scheduled_for = scheduled_for
        text = party_status_message(True, draft)
        if not (shooty_context.role_code or "").strip():
            text += f"\n{MESSAGES['NO_ROLE']}"
        message = await ctx.send(text)
        shooty_context.backup_state()

        # End previous session if one exists
        if shooty_context.current_session_id:
            await self._end_current_session(shooty_context)

        # Create new session in data manager
        valorant = channel_games.is_valorant(ctx.guild, channel_id)
        session = data_manager.create_session(
            channel_id=channel_id,
            started_by=ctx.author.id,
            game_name=VALORANT if valorant else shooty_context.game_name,
            party_size=shooty_context.party_max_size
        )
        shooty_context.current_session_id = session.session_id

        # A new session starts with a clean slate in the match tracker -
        # activity from an earlier session must not auto-end this one
        match_tracker = getattr(self.bot, 'match_tracker', None)
        if match_tracker is not None:
            match_tracker.reset_stack_tracking(channel_id)

        # The new post owns a fresh reaction baseline.
        shooty_context.reaction_users = {}
        shooty_context.reset_users()
        shooty_context.add_soloq_user(ctx.author)
        shooty_context.last_active = draft.last_active
        shooty_context.current_st_message_id = message.id
        shooty_context.scheduled_for = scheduled_for
        context_manager.save_context(channel_id)
        offer_reactions(message, shooty_context)
        if valorant:        # it is shown among their Valorant stats
            data_manager.get_user(ctx.author.id).increment_session_count()

        await self.bot.update_status_with_queue_count()

    @commands.command(name="sts")
    async def session_status(self, ctx: commands.Context) -> None:
        try:
            self.logger.info("Printing Status")

            channel_id = ctx.channel.id
            shooty_context = context_manager.get_context(channel_id)
            # Keep a live channel reference so voice-channel presence can be resolved
            shooty_context.channel = ctx.channel

            status_message = party_status_message(False, shooty_context)
            await ctx.reply(status_message)
        except Exception as e:
            self.logger.error(f"Error getting session status: {e}")
            await self.send_error_embed(ctx, "Status Error", "Failed to get party status.")
    
    @commands.command(name="stm")
    async def mention_session(self, ctx: commands.Context) -> None:
        self.logger.info("Mentioning everyone in the party.")
        
        channel_id = ctx.channel.id
        shooty_context = context_manager.get_context(channel_id)
        
        mentions = get_party_mentions(shooty_context)
        if not mentions:
            await self.send_error_embed(ctx, "No Members", MESSAGES["NO_MEMBERS"])
            return

        await ctx.send(mentions)
    
    @commands.command(name="shootyrestore")
    @serialized_party_command
    async def restore_session(self, ctx: commands.Context) -> None:
        try:
            channel_id = ctx.channel.id
            shooty_context = context_manager.get_context(channel_id)

            # Restore backup
            restored = shooty_context.restore_state()

            if not restored:
                await self.send_error_embed(ctx, "No Backup", "No previous session state available to restore.")
                return

            self.logger.info(
                "Restoring shooty_context: " +
                str([user.name for user in shooty_context.bot_soloq_user_set.union(shooty_context.bot_fullstack_user_set)])
            )

            await refresh_party_message(ctx.channel, shooty_context)

            # Update bot status after restoring users
            await self.bot.update_status_with_queue_count()

            await self.send_success_embed(ctx, "Session Restored", MESSAGES["RESTORED_SESSION"])
            await ctx.send(party_status_message(False, shooty_context))
        except Exception as e:
            self.logger.error(f"Error restoring session: {e}")
            await self.send_error_embed(ctx, "Restore Failed", "Failed to restore session state.")
    
    @commands.command(name="shootytime")
    async def scheduled_session(self, ctx: commands.Context, *, game_time: str) -> None:
        """What ``/st`` with a time does."""
        await self.start_session(ctx, game_time=game_time)

    @commands.command(name="stend")
    @serialized_party_command
    async def end_session(self, ctx: commands.Context) -> None:
        """End the current session"""
        try:
            channel_id = ctx.channel.id
            shooty_context = context_manager.get_context(channel_id)

            if not shooty_context.current_session_id:
                await self.send_error_embed(ctx, "No Active Session", "No active session to end.")
            elif not await self.close_session(shooty_context, ctx.channel, ctx.send):
                await ctx.send("✅ Session ended.")
        except Exception as e:
            self.logger.error(f"Error ending session: {e}")
            await self.send_error_embed(ctx, "End Session Failed", "Failed to end session.")

    async def close_session(self, shooty_context, channel, send) -> bool:
        """End the running session. The recap of what was played goes out through
        ``send`` when it hasn't been posted yet. Returns whether it did.

        The caller holds the channel's party lock.
        """
        users = [user for user in shooty_context.users if not user.bot]
        welcome = channel in channels_for(channel.guild, [{'member': user} for user in users])
        await self._end_current_session(shooty_context)
        # Update bot status after ending session
        await self.bot.update_status_with_queue_count()
        if not welcome:
            return False
        try:
            return await self.bot.nights.finish(
                channel.guild, channel, [user.id for user in users], send)
        except Exception as e:
            self.logger.error(f"Error posting a session recap: {e}")
            return False

    async def _end_current_session(self, shooty_context) -> None:
        async with party_lock(shooty_context):
            await self._end_current_session_locked(shooty_context)

    async def _end_current_session_locked(self, shooty_context) -> None:
        """Helper method to end the current session"""
        if not hasattr(shooty_context, 'current_session_id') or not shooty_context.current_session_id:
            return

        session_id = shooty_context.current_session_id
        session = data_manager.get_session(session_id)

        if session:
            # Add all current participants to the session
            all_users = shooty_context.bot_soloq_user_set.union(shooty_context.bot_fullstack_user_set)
            for user in all_users:
                session.add_participant(user.id)
            session.end_session(shooty_context.party_max_size)
            self.logger.info(f"Ended session {session_id} with {len(all_users)} participants")

        # Clear session reference and reset users
        shooty_context.current_session_id = None
        shooty_context.reset_users()
        await retire_party_message(shooty_context.channel, shooty_context)

    @commands.command(name="stplus")
    @serialized_party_command
    async def set_plus_ones(self, ctx: commands.Context, count: int) -> None:
        """Set the number of plus ones (guests) you're bringing"""
        try:
            channel_id = ctx.channel.id
            shooty_context = context_manager.get_context(channel_id)

            # Check if user is in the party
            user_in_party = (
                ctx.author in shooty_context.bot_soloq_user_set or
                ctx.author in shooty_context.bot_fullstack_user_set
            )

            if not user_in_party:
                await self.send_error_embed(
                    ctx,
                    "Not in Party",
                    "You must join the party first (react with 👍 or 5️⃣ on the queue) before adding plus ones."
                )
                return

            # Validate count
            if count < 0:
                await self.send_error_embed(
                    ctx,
                    "Invalid Count",
                    "Plus ones count must be 0 or greater."
                )
                return

            # Set plus ones
            shooty_context.set_plus_ones(ctx.author, count)
            shooty_context.touch(ctx.author)

            await refresh_party_message(ctx.channel, shooty_context)
            await self.bot.update_status_with_queue_count()

            # Send confirmation
            if count == 0:
                await ctx.send(f"{ctx.author.name} removed their plus ones")
            else:
                await ctx.send(f"{ctx.author.name} is bringing +{count}")

        except Exception as e:
            self.logger.error(f"Error setting plus ones: {e}")
            await self.send_error_embed(ctx, "Plus Ones Failed", "Failed to set plus ones. Please try again.")

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SessionCommands(bot))
