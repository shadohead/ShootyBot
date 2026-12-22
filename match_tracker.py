"""Notices when people in a queue finish a match, and has its recap posted.

Everyone queued with a linked account is asked about through Henrik's small
rank history. Only a match that is new there is looked up in full, once.
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

import discord

import match_recap
from context_manager import ShootyContext, context_manager
from database import database_manager
from match_squad import MIN_SQUAD, members_in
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
    # For the updater, which must not restart between two games. Never a limit
    # on how long a session may stay open.
    RESTART_ACTIVITY_WINDOW_HOURS = 1.5

    def __init__(self, bot: discord.Client) -> None:
        self.bot = bot
        self.posts = RecapPosts(bot)
        self.tracked_members: Dict[int, Optional[str]] = {}         # member id to last match id
        self.recent_matches: Dict[int, Dict[str, datetime]] = {}    # server id, match id, when found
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
        if not self._state_loaded:
            self._load_state_from_database()
            self._state_loaded = True
        self.running = True
        logging.info(f"Checking the queues for finished matches every {self.check_interval}s")
        while self.running:
            try:
                await self._check_all_servers()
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
        for channel, context in context_manager.open_queues(guild):
            if not self._is_due(channel.id, context):
                continue
            for user in context.users:
                if user.bot or not valorant_client.get_all_linked_accounts(user.id):
                    continue
                if valorant_client.is_playing_valorant(user):
                    self._any_tracked_playing = True
                self.tracked_members.setdefault(user.id, None)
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
                        or self.tracked_members.get(member.id) == match_id):
                    continue
                if (match_id not in server_matches and started and started >= cutoff
                        and not await self._found_match(guild, match_id)):
                    unreadable.add(match_id)        # not seen yet, so the next check tries again
                    continue
                self.tracked_members[member.id] = match_id
                self._state_dirty = True
            except Exception as e:
                log_error(f"checking matches for {member.display_name}", e)

        for match_id, found in list(server_matches.items()):
            if found < cutoff:
                del server_matches[match_id]

    async def _found_match(self, guild: discord.Guild, match_id: str) -> bool:
        """Keep a new match's stats, and post its recap if enough of us played.
        False when Henrik can't say what happened in it yet."""
        match = await valorant_client.get_match_details(match_id)
        if not match or not (match.get('metadata') or {}).get('game_length'):
            return False
        members = members_in(guild, match)
        valorant_client.record_match_stats_for_players(
            match, [dm['account']['puuid'] for dm in members])
        if len(members) >= MIN_SQUAD:
            server_matches = self.recent_matches[guild.id]
            server_matches[match_id] = datetime.now(timezone.utc)
            await self.posts.post(guild, match, members, game_number=len(server_matches))
            self._note_activity(guild, match, members)
        return True

    # -----------------------------------------------------------------------
    # What the queues are up to
    # -----------------------------------------------------------------------

    def _note_activity(self, guild: discord.Guild, match: Dict[str, Any],
                       members: List[Dict[str, Any]]) -> None:
        """Remember that the queues these players are in have played."""
        started = parse_henrik_timestamp((match.get('metadata') or {}).get('game_start', ''))
        for channel, context in context_manager.open_queues(guild):
            if sum(dm['member'] in context.users for dm in members) >= MIN_SQUAD:
                self.stack_last_activity[channel.id] = started or datetime.now(timezone.utc)
                self.stack_has_played[channel.id] = True
                self._state_dirty = True

    def _forget_empty_queues(self) -> None:
        """Forget what was noted about queues users have emptied.

        Only that. A queue has no age or presence limit, and nothing but the
        commands may end a session or take people out of it.
        """
        for channel_id, context in list(context_manager.contexts.items()):
            if not context.users and (channel_id in self.stack_has_played
                                      or channel_id in self.stack_last_activity):
                self.reset_stack_tracking(channel_id)

    @staticmethod
    def _anyone_playing(users) -> bool:
        return any(valorant_client.is_playing_valorant(user) for user in users if not user.bot)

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
        """Whether a queue is in the middle of playing, so that a restart should
        wait: someone has the game open, or a match was found not long ago."""
        if not stack_users:
            return False
        if self._anyone_playing(stack_users):
            return True
        played = self.stack_last_activity.get(channel_id)
        return played is not None and (datetime.now(timezone.utc) - played) <= timedelta(
            hours=self.RESTART_ACTIVITY_WINDOW_HOURS)

    async def build_session_recap(self, guild: discord.Guild, participants: List[discord.Member], session) -> discord.Embed:
        """Build an end-of-session recap embed.

        Ties the session (``/st`` -> ``/stend``) to the competitive matches the
        participants actually played during the session window. Always returns a
        usable embed, degrading gracefully when no Valorant data is available.

        Args:
            guild: The guild the session ran in.
            participants: Discord members who were in the stack at end time.
            session: The ended ``SessionData`` (provides the time window).
        """
        # Resolve the session time window
        start_dt = parse_henrik_timestamp(getattr(session, 'start_time', None))
        end_dt = parse_henrik_timestamp(getattr(session, 'end_time', None)) or datetime.now(timezone.utc)
        # Grace before start to catch a match already in progress when /st ran
        window_start = (start_dt - timedelta(minutes=10)) if start_dt else None
        window_end = end_dt + timedelta(minutes=5)

        # Collect matches played in-window across all participant accounts.
        # Discovery uses the lightweight competitive-updates endpoint (few KB);
        # full details come from the permanent SQLite cache - the tracker has
        # usually already stored them while the session was running.
        matches_by_id: Dict[str, Dict[str, Any]] = {}
        member_puuids: Dict[str, discord.Member] = {}

        recap_accounts = []
        for member in participants:
            if getattr(member, 'bot', False):
                continue
            for account in valorant_client.get_all_linked_accounts(member.id):
                puuid = account.get('puuid')
                if puuid:
                    member_puuids[puuid] = member
                recap_accounts.append(account)

        async def fetch_updates(account):
            try:
                return await valorant_client.get_recent_competitive_updates(
                    account['username'], account['tag'], puuid=account.get('puuid')
                )
            except Exception as e:
                log_error(f"fetching session matches for {account.get('username')}", e)
                return None

        # Discover every account's recent matches concurrently; detail lookups
        # below are mostly SQLite cache hits (the tracker stored them live).
        all_updates = await asyncio.gather(*(fetch_updates(a) for a in recap_accounts))

        for updates in all_updates:
            for update in updates or []:
                mid = update.get('match_id')
                if not mid or mid in matches_by_id:
                    continue
                started = update.get('started_at')
                if started is None:
                    continue
                if window_start and started < window_start:
                    continue
                if started > window_end:
                    continue
                match = await valorant_client.get_match_details(mid)
                if match:
                    matches_by_id[mid] = match

        # Warm the per-match stat rows for everyone we fetched details for
        for match in matches_by_id.values():
            valorant_client.record_match_stats_for_players(match, list(member_puuids.keys()))

        # Aggregate per-player stats and W/L across in-window matches.
        # Unlinked players on the stack's team count too — friends without
        # /shootylink still show up, keyed by puuid and named by riot id.
        player_totals: Dict[Any, Dict[str, Any]] = {}
        wins = losses = 0
        for match in matches_by_id.values():
            all_players = match.get('players', {}).get('all_players', [])
            teams = match.get('teams', {})
            stack_team = None
            for player in all_players:
                if player.get('puuid') in member_puuids:
                    stack_team = (player.get('team') or '').lower()
                    break
            for player in all_players:
                puuid = player.get('puuid')
                member = member_puuids.get(puuid)
                if member is not None:
                    key = member.id
                    name = member.display_name
                else:
                    # Unlinked: only teammates, identified by in-game name#tag
                    if not stack_team or (player.get('team') or '').lower() != stack_team:
                        continue
                    riot_name = player.get('name', 'Unknown')
                    tag = player.get('tag', '')
                    name = f"{riot_name}#{tag}" if tag else riot_name
                    key = puuid or name
                pstats = player.get('stats', {})
                totals = player_totals.setdefault(key, {
                    'name': name, 'kills': 0, 'deaths': 0, 'assists': 0, 'games': 0
                })
                totals['kills'] += pstats.get('kills', 0)
                totals['deaths'] += pstats.get('deaths', 0)
                totals['assists'] += pstats.get('assists', 0)
                totals['games'] += 1
            if stack_team and stack_team in teams:
                if teams[stack_team].get('has_won', False):
                    wins += 1
                else:
                    losses += 1

        # Header
        games = len(matches_by_id)
        duration_min = getattr(session, 'duration_minutes', 0) or 0
        if duration_min >= 60:
            duration_str = f"{duration_min // 60}h {duration_min % 60}m"
        else:
            duration_str = f"{duration_min}m"

        if games == 0:
            color = 0x808080
        elif wins > losses:
            color = 0x00ff66
        elif losses > wins:
            color = 0xff4655
        else:
            color = 0xffaa00

        desc_parts = [f"🗓️ {len(participants)} player{'s' if len(participants) != 1 else ''}", f"⏱️ {duration_str}"]
        if games:
            desc_parts.append(f"🎮 {games} game{'s' if games != 1 else ''} · {wins}W-{losses}L")
        embed = discord.Embed(
            title="📊 Session Recap",
            description=" • ".join(desc_parts),
            color=color,
            timestamp=end_dt
        )

        if games == 0:
            embed.add_field(
                name="No tracked games this session",
                value=(
                    "No competitive matches were detected for the squad.\n"
                    "Use `/shootylink <username> <tag>` so your games show up in recaps!"
                ),
                inline=False
            )
            embed.set_footer(text="GG, see you next session!")
            return embed

        # Per-player session scoreboard, sorted by KDA, MVP crowned
        ranked = sorted(
            player_totals.values(),
            key=lambda t: (t['kills'] + t['assists']) / max(t['deaths'], 1),
            reverse=True
        )
        scoreboard = []
        for i, t in enumerate(ranked):
            kda = (t['kills'] + t['assists']) / max(t['deaths'], 1)
            crown = "👑 " if i == 0 and len(ranked) > 1 else ""
            scoreboard.append(
                f"{crown}**{t['name']}**: {t['kills']}/{t['deaths']}/{t['assists']} "
                f"({kda:.2f} KDA, {t['games']}G)"
            )
        embed.add_field(
            name="🏅 Squad Scoreboard",
            value="\n".join(scoreboard) or "No player data",
            inline=False
        )

        if len(ranked) > 1:
            embed.add_field(
                name="🌟 MVP of the Night",
                value=f"**{ranked[0]['name']}** carried the squad! 🔥",
                inline=False
            )

        # End-of-night ranks (best-effort), fetched concurrently
        rank_lines = []
        rank_targets = []
        for member in participants:
            account = valorant_client.get_linked_account(member.id)
            if account:
                rank_targets.append((member, account))

        async def fetch_mmr(account):
            try:
                return await valorant_client.get_mmr(account['username'], account['tag'],
                                                     puuid=account.get('puuid'))
            except Exception:
                return None

        mmrs = await asyncio.gather(*(fetch_mmr(account) for _member, account in rank_targets))
        for (member, _account), mmr in zip(rank_targets, mmrs):
            if mmr and mmr.get('tier'):
                rr = mmr.get('rr')
                rr_str = f" · {rr} RR" if rr is not None else ""
                rank_lines.append(f"• **{member.display_name}**: {mmr.get('emoji', '')} {mmr['tier']}{rr_str}")
        if rank_lines:
            embed.add_field(name="📈 Where You Landed", value="\n".join(rank_lines), inline=False)

        # Closing flavor
        if wins > losses:
            flavor = "🔥 Winning night, GG WP!"
        elif losses > wins:
            flavor = "😅 Rough night. Run it back next time! 💪"
        else:
            flavor = "⚖️ Even night, the grind continues."
        embed.set_footer(text=flavor)
        return embed

    async def manual_check_recent_match(self, guild: discord.Guild, member: discord.Member = None, force_fresh: bool = False) -> Optional[match_recap.Recap]:
        """The recap of a recent match with someone from this server, if there is one."""
        if member:
            members_to_check = [member]
        else:
            # Check all members with linked accounts
            members_to_check = []
            for m in guild.members:
                if not m.bot and valorant_client.get_all_linked_accounts(m.id):
                    members_to_check.append(m)
        
        if not members_to_check:
            return None
        
        # Check the most recent matches for each member: discover match ids via
        # the lightweight competitive-updates endpoint, then pull full details
        # from the permanent SQLite cache (API only for genuinely new matches)
        for member in members_to_check:
            try:
                # Get all linked accounts for this user, not just primary
                all_accounts = valorant_client.get_all_linked_accounts(member.id)
                if not all_accounts:
                    continue

                # Check matches for all linked accounts to get better coverage
                for account in all_accounts:
                    updates = await valorant_client.get_recent_competitive_updates(
                        account['username'],
                        account['tag'],
                        puuid=account.get('puuid'),
                        force_refresh=force_fresh
                    )

                    if not updates:
                        continue

                    # Check the most recent matches to find one with Discord members
                    for update in updates[:5]:
                        match_id = update.get('match_id')
                        if not match_id:
                            continue

                        was_stored = database_manager.get_stored_match(match_id) is not None
                        match = await valorant_client.get_match_details(match_id)
                        if not match:
                            continue

                        # Find Discord members in this match
                        discord_members_in_match = members_in(guild, match)

                        if len(discord_members_in_match) >= 1:
                            recap = await match_recap.build(match, discord_members_in_match, self.bot)
                            # Add manual check indicator
                            recap.embed.set_footer(
                                text=f"🔍 Manual match lookup ({'cached' if was_stored else 'fresh'})"
                                     " • ShootyBot")
                            return recap

            except Exception as e:
                log_error(f"in manual check for {member.display_name}", e)

        return None

    # -----------------------------------------------------------------------
    # Across restarts
    # -----------------------------------------------------------------------

    def _load_state_from_database(self) -> None:
        """Take up where the last run left off."""
        try:
            for guild in self.bot.guilds:
                for user_id, saved in database_manager.get_all_tracked_users(guild.id).items():
                    self.tracked_members[user_id] = saved.get('last_match_id')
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
            for guild in self.bot.guilds:
                for user_id, match_id in self.tracked_members.items():
                    if guild.get_member(user_id):
                        database_manager.save_match_tracker_state(
                            user_id, guild.id, {'last_match_id': match_id})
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


# Global match tracker instance
match_tracker = None


def get_match_tracker(bot: discord.Client) -> MatchTracker:
    """Get or create the global match tracker instance"""
    global match_tracker
    if match_tracker is None:
        match_tracker = MatchTracker(bot)
    return match_tracker
