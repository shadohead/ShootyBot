"""Notices when people in a queue finish a match, and has its recap posted.

Only queues for Valorant count here (``channel_game``), so nobody is asked about for
being at the gym. Everyone queued with a linked account is asked about through
Henrik's small rank history. Only a match that is new there is looked up in full, once.
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import discord

from channel_game import channel_games
from context_manager import ShootyContext, context_manager
from database import database_manager
from handlers.reaction_handler import party_busy, party_lock, refresh_party_message
from match_squad import MIN_SQUAD, members_in
from night_recaps import NightRecaps
from recap_posts import RecapPosts
from utils import log_error, parse_henrik_timestamp
from valorant_client import valorant_client


class MatchTracker:
    """Follows the queues of every server, and remembers what it has seen."""

    CHECK_INTERVAL_SECONDS = 60
    # While someone queued has the game open, which Discord tells for free: only
    # then can a match end, so only then is asking twice as often worth it.
    FAST_CHECK_INTERVAL_SECONDS = 30
    # Queues stay open until someone ends them, often for days. One that nobody
    # clicked, played or was seen playing in for this long is asked about less.
    # Presence can be hidden, so it is never left out altogether.
    QUIET_AFTER_HOURS = 2
    QUIET_INTERVAL_SECONDS = 300
    STATE_CLEANUP_INTERVAL_HOURS = 24
    MATCH_CUTOFF_HOURS = 2
    # A break between two games is still playing. Never a limit on how long a
    # session may stay open.
    ACTIVITY_WINDOW_HOURS = 1.5
    # After the start of a queue's last match and the last tap on it. Nobody ever
    # came back to one after that: the next evening starts with a new /st.
    EMPTY_AFTER_HOURS = 4

    def __init__(self, bot: discord.Client, nights: Optional[NightRecaps] = None) -> None:
        self.bot = bot
        self.posts = RecapPosts(bot)
        self.nights = nights or NightRecaps(bot)
        # Server and member id to last match id. A match is news in each server.
        self.tracked_members: Dict[Tuple[int, int], Optional[str]] = {}
        self.recent_matches: Dict[int, Dict[str, datetime]] = {}    # server id, match id, when posted
        self.stack_last_activity: Dict[int, datetime] = {}          # channel id to last match
        self.stack_has_played: Dict[int, bool] = {}
        self.check_interval: int = self.CHECK_INTERVAL_SECONDS
        self.running: bool = False
        self._state_loaded: bool = False
        self._any_tracked_playing: bool = False         # anyone, in the last check
        self._last_playing: Dict[int, float] = {}       # channel id to when someone was seen
        self._last_check: Dict[int, float] = {}         # channel id to when it was asked about
        # Only a real change is written, so a bot with nothing to do writes nothing.
        self._state_dirty: bool = False
        self._last_state_cleanup: Optional[datetime] = None
        self._stack_states_to_delete: Set[int] = set()

    async def start_tracking(self) -> None:
        """Check for finished matches until told to stop."""
        if self.running:
            return
        self.running = True
        if not self._state_loaded:
            self._load_state_from_database()
            self._state_loaded = True
            await self.posts.resume()
        logging.info(f"Checking the queues for finished matches every {self.check_interval}s")
        while self.running:
            try:
                await channel_games.learn()
                await self._check_all_servers()
                await self._empty_finished_queues()
                self._forget_empty_queues()
                self._save_state_to_database()
                await asyncio.sleep(self._current_check_interval())
            except Exception as e:
                log_error("in match tracker", e)
                await asyncio.sleep(60)

    def _current_check_interval(self) -> int:
        return self.FAST_CHECK_INTERVAL_SECONDS if self._any_tracked_playing else self.check_interval

    def stop_tracking(self) -> None:
        self.running = False
        self._save_state_to_database(force=True)
        logging.info("Stopped match tracker")

    # -----------------------------------------------------------------------
    # Finding matches
    # -----------------------------------------------------------------------

    async def _check_all_servers(self) -> None:
        self._any_tracked_playing = False
        for guild in self.bot.guilds:
            try:
                await self._check_server_matches(guild)
                await self.nights.check(guild)
            except Exception as e:
                log_error(f"checking server {guild.id}", e)

    def _is_due(self, channel_id: int, context: ShootyContext) -> bool:
        """Whether to ask about a queue in this round of checks."""
        now = time.time()
        if self._anyone_playing(context.users):
            self._last_playing[channel_id] = now
        played = self.stack_last_activity.get(channel_id)
        last_sign = max(context.last_used(), self._last_playing.get(channel_id, 0),
                        played.timestamp() if played else 0)
        if (now - last_sign > self.QUIET_AFTER_HOURS * 3600
                and now - self._last_check.get(channel_id, 0) < self.QUIET_INTERVAL_SECONDS):
            return False
        self._last_check[channel_id] = now
        return True

    async def _check_server_matches(self, guild: discord.Guild) -> None:
        """Ask about everyone queued in a server who has a linked account."""
        members = {}
        for channel, context in channel_games.queues(guild):
            if not self._is_due(channel.id, context):
                continue
            for user in context.users:
                if user.bot or not valorant_client.get_all_linked_accounts(user.id):
                    continue
                if self._anyone_playing([user]):
                    self._any_tracked_playing = True
                self.tracked_members.setdefault((guild.id, user.id), None)
                members.setdefault(user.id, user)
        if members:
            await self._check_recent_matches(guild, list(members.values()))

    async def _check_recent_matches(self, guild: discord.Guild, members: List[discord.Member]) -> None:
        """Find the matches these members finished since the last check."""
        server_matches = self.recent_matches.setdefault(guild.id, {})
        cutoff = datetime.now(timezone.utc) - timedelta(hours=self.MATCH_CUTOFF_HOURS)
        polled = [(member, account) for member in members
                  for account in [valorant_client.get_linked_account(member.id)] if account]
        # A saved answer would only be a late one, so none of these come from the cache.
        histories = await asyncio.gather(*(
            valorant_client.get_recent_competitive_updates(
                account['username'], account['tag'], puuid=account.get('puuid'), force_refresh=True)
            for _, account in polled), return_exceptions=True)

        unreadable = set()
        for (member, _), history in zip(polled, histories):
            try:
                if isinstance(history, BaseException):
                    raise history
                latest = history[0] if history else {}
                match_id, started = latest.get('match_id'), latest.get('started_at')
                if (not match_id or match_id in unreadable
                        or self.tracked_members.get((guild.id, member.id)) == match_id):
                    continue
                if (match_id not in server_matches and started and started >= cutoff
                        and not await self._found_match(guild, match_id)):
                    unreadable.add(match_id)        # not seen yet, so the next check tries again
                    continue
                self.tracked_members[guild.id, member.id] = match_id
                self._state_dirty = True
            except Exception as e:
                log_error(f"checking matches for {member.display_name}", e)

        for match_id, found in list(server_matches.items()):
            if found < cutoff:
                del server_matches[match_id]

    async def _found_match(self, guild: discord.Guild, match_id: str) -> bool:
        """Keep a new match's stats, and post its recap if enough of us played.
        False when Henrik can't say what happened in it yet, or Discord didn't
        take the recap."""
        match = await valorant_client.get_match_details(match_id)
        if not match or not (match.get('metadata') or {}).get('game_length'):
            return False
        members = members_in(guild, match)
        valorant_client.record_match_stats_for_players(
            match, [dm['account']['puuid'] for dm in members])
        if len(members) >= MIN_SQUAD:
            if not await self.posts.post(guild, match, members):
                return False
            self.recent_matches[guild.id][match_id] = datetime.now(timezone.utc)
            database_manager.save_posted_recap(guild.id, match_id)
            self.bot.dispatch('match_recap', guild, match, [dm['member'].id for dm in members])
            self._note_activity(guild, match, members)
            self.nights.match_found(guild)
        return True

    # -----------------------------------------------------------------------
    # What the queues are up to
    # -----------------------------------------------------------------------

    def _note_activity(self, guild: discord.Guild, match: Dict[str, Any],
                       members: List[Dict[str, Any]]) -> None:
        """Remember that the queues these players are in have played."""
        started = parse_henrik_timestamp((match.get('metadata') or {}).get('game_start', ''))
        for channel, context in channel_games.queues(guild):
            if sum(dm['member'] in context.users for dm in members) >= MIN_SQUAD:
                self.stack_last_activity[channel.id] = started or datetime.now(timezone.utc)
                self.stack_has_played[channel.id] = True
                self._state_dirty = True

    def _is_finished(self, channel_id: int, context: ShootyContext) -> bool:
        """Whether a queue's people have played, and stopped long ago."""
        played = self.stack_last_activity.get(channel_id)
        return (played is not None and bool(context.users) and context.scheduled_for is None
                and time.time() - max(played.timestamp(), context.last_used())
                > self.EMPTY_AFTER_HOURS * 3600 and not self._anyone_playing(context.users))

    async def _empty_finished_queues(self) -> None:
        """Take everyone out of the queues that have played and are done, so that
        nobody is counted who went to bed.

        Only those: a queue that never played has no age limit, and the session goes
        on either way. Undo clear in the settings brings everyone back.
        """
        for guild in self.bot.guilds:
            for channel, context in list(channel_games.queues(guild)):
                if party_busy(context) or not self._is_finished(channel.id, context):
                    continue
                try:
                    async with party_lock(context):
                        logging.info(f"Emptying the queue in channel {channel.id}: "
                                     f"{len(context.users)} people, done playing")
                        context.backup_state()
                        context.reset_users()
                        await refresh_party_message(channel, context)
                except Exception as e:
                    log_error(f"emptying the queue in channel {channel.id}", e)
                await self.bot.update_status_with_queue_count()

    def _forget_empty_queues(self) -> None:
        """Forget what was noted about queues with nobody in them."""
        for channel_id, context in list(context_manager.contexts.items()):
            if not context.users and (channel_id in self.stack_has_played
                                      or channel_id in self.stack_last_activity):
                self.reset_stack_tracking(channel_id)

    def _anyone_playing(self, users: Iterable[Any]) -> bool:
        """Whether any of them has the game open. What a queue holds is whoever a
        reaction came with, who never hears of a game again, so ask the server's
        own members."""
        ids = {user.id for user in users if not user.bot}
        return any(valorant_client.is_playing_valorant(member) for guild in self.bot.guilds
                   for member in map(guild.get_member, ids) if member)

    def reset_stack_tracking(self, channel_id: int) -> None:
        """Forget what a channel's queue has played, in the database too.

        For a new session, or one that ended: last night's games must never
        count for today's queue.
        """
        self.stack_last_activity.pop(channel_id, None)
        self.stack_has_played.pop(channel_id, None)
        self._stack_states_to_delete.add(channel_id)
        self._state_dirty = True

    def is_stack_in_progress(self, channel_id: int, stack_users) -> bool:
        """Whether a queue is in the middle of playing, so that work in the
        background should wait: someone has the game open, or a match was found
        not long ago."""
        if not stack_users:
            return False
        if self._anyone_playing(stack_users):
            return True
        played = self.stack_last_activity.get(channel_id)
        return played is not None and (datetime.now(timezone.utc) - played) <= timedelta(
            hours=self.ACTIVITY_WINDOW_HOURS)

    # -----------------------------------------------------------------------
    # Across restarts
    # -----------------------------------------------------------------------

    def _load_state_from_database(self) -> None:
        """Take up where the last run left off."""
        try:
            self.recent_matches.update(database_manager.get_posted_recaps(
                datetime.now(timezone.utc) - timedelta(hours=self.MATCH_CUTOFF_HOURS)))
            for guild in self.bot.guilds:
                for user_id, saved in database_manager.get_all_tracked_users(guild.id).items():
                    self.tracked_members[guild.id, user_id] = saved.get('last_match_id')
            for channel_id, saved in database_manager.get_all_stack_states().items():
                context = context_manager.contexts.get(channel_id)
                if context is None or not context.users:
                    # From a session that ended, so it says nothing about the next one.
                    self._stack_states_to_delete.add(channel_id)
                    self._state_dirty = True
                    continue
                self.stack_has_played[channel_id] = saved['has_played']
                if saved['last_activity']:
                    self.stack_last_activity[channel_id] = saved['last_activity']
            logging.info(f"Loaded match tracker state: {len(self.tracked_members)} tracked users, "
                         f"{len(self.stack_has_played)} stack states")
        except Exception as e:
            log_error("loading match tracker state from database", e)

    def _save_state_to_database(self, force: bool = False) -> None:
        """Save what changed since the last time, or all of it with ``force``."""
        if not (self._state_dirty or force):
            return
        try:
            for (guild_id, user_id), match_id in self.tracked_members.items():
                guild = self.bot.get_guild(guild_id)
                if guild and guild.get_member(user_id):
                    database_manager.save_match_tracker_state(
                        user_id, guild_id, {'last_match_id': match_id})
            for channel_id in self._stack_states_to_delete - set(self.stack_has_played):
                database_manager.remove_stack_state(channel_id)
            self._stack_states_to_delete.clear()
            for channel_id, has_played in self.stack_has_played.items():
                context = context_manager.contexts.get(channel_id)
                database_manager.save_stack_state(
                    channel_id=channel_id, has_played=has_played,
                    last_activity=self.stack_last_activity.get(channel_id),
                    participant_count=len(context.users) if context else 0)
            self._state_dirty = False

            now = datetime.now(timezone.utc)
            if (self._last_state_cleanup is None or now - self._last_state_cleanup
                    > timedelta(hours=self.STATE_CLEANUP_INTERVAL_HOURS)):
                self._last_state_cleanup = now
                database_manager.cleanup_old_tracker_state(days=30)
        except Exception as e:
            log_error("saving match tracker state to database", e)
