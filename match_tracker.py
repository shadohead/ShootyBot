import asyncio
import logging
import time
import discord
from collections import Counter
from datetime import datetime, timezone, timedelta
from io import BytesIO
from typing import Dict, Iterable, List, NamedTuple, Optional, Any
from valorant_client import valorant_client, ValorantClient, get_player_rank, rank_emoji
import random
from utils import SEND_ERRORS, log_error, format_time_ago, parse_henrik_timestamp
from context_manager import context_manager
from database import database_manager
from match_stats_display import (
    player_display_stats,
    recap_view,
)
from match_awards import GUNS
from match_view import MatchCard, headline, match_card
from config import RECAP_ROUNDS
import coach_recap
import replay_posts


class Recap(NamedTuple):
    """A match recap, ready to be sent to any number of channels."""
    embed: discord.Embed
    match_id: Optional[str]
    rank_ups: Dict[Any, Optional[str]]  # member id to new tier
    pending: List[Dict]                 # squad members whose new rank isn't known yet
    notes: coach_recap.Notes            # what the coach says about each player
    card: Optional[MatchCard] = None
    headline: Optional[str] = None      # goes with the card, for notifications

    def message(self) -> Dict[str, Any]:
        """The arguments of one send. Views and files can't be sent twice."""
        parts = {'embed': self.embed, 'view': recap_view(self.match_id)}
        if self.card:
            parts.update(content=self.headline, file=discord.File(
                BytesIO(self.card.picture), filename="match.jpg",
                description=self.card.description))
        return parts


class UnlinkedPlayer:
    """Stand-in for a squad teammate who hasn't linked a Discord account.

    Exposes the same ``display_name``/``id`` surface the recap and highlight
    code reads off ``discord.Member``, so everyone in the game flows through
    one pipeline. ``id`` is the player's puuid (a string), which can never
    collide with a real Discord member id (an int).
    """
    __slots__ = ('display_name', 'id')

    def __init__(self, name: str, tag: str, puuid: Optional[str]) -> None:
        self.display_name = f"{name}#{tag}" if tag else name
        self.id = puuid or self.display_name


class MatchTracker:
    """Tracks Discord members' Valorant matches by polling for newly completed games in active shooty stacks"""
    
    # Configuration constants
    CHECK_INTERVAL_SECONDS = 60  # 1 minute
    # Faster cadence while someone in a stack has Valorant open (Discord
    # presence, free to check) — this is when a match can actually finish, so
    # it's the only time the extra polling spend buys lower detection latency.
    FAST_CHECK_INTERVAL_SECONDS = 30
    # Tracker state barely changes; scrub old rows daily, not every poll cycle
    STATE_CLEANUP_INTERVAL_HOURS = 24
    MATCH_CUTOFF_HOURS = 2
    MIN_DISCORD_MEMBERS = 2
    # What makes a channel a Valorant channel: its /shootysetgame name, or
    # failing any of those in the guild, a word in the channel's own name.
    VALORANT_GAME_NAMES = frozenset({'VALORANT', 'VALO', 'VAL'})
    VALORANT_CHANNEL_WORDS = ('shooty', 'valorant')
    # Queues stay open until someone ends them, so without a Valorant channel
    # a recap only follows one that was used this recently.
    RECAP_QUEUE_HOURS = 24
    LEG_SHOT_THRESHOLD_PERCENT = 15
    HEADSHOT_THRESHOLD_PERCENT = 30
    HIGH_DAMAGE_THRESHOLD = 3000
    # Only used by the updater to avoid restarting between games. This is
    # an activity window, never a limit on how long a session may stay open.
    RESTART_ACTIVITY_WINDOW_HOURS = 1.5
    # Henrik publishes each player's mmr-history row for a match independently,
    # often minutes apart, and the recap posts as soon as the FIRST squad
    # member's row appears. Members whose row hasn't landed yet are re-checked
    # on this cadence and the recap is edited in place if they ranked up.
    RANK_UP_RETRY_INTERVAL_SECONDS = 60
    RANK_UP_RETRY_ATTEMPTS = 15
    # Lowest ranked tier (Iron 1); anything below is Unrated/placements.
    FIRST_RANKED_TIER = 3
    # Name prefix of the recap's squad field (located again to edit it in place)
    SQUAD_FIELD_PREFIX = "👥 Squad"
    RANK_FIELD = "⬆️ Rank up!"
    # Under a match card only the best highlights are worth the words, and none
    # that the card tells already: in its columns, in its line about the match
    # or in the award of the same player.
    CARD_HIGHLIGHTS = 3
    NOTES_SECONDS = 5  # the most a recap waits for what the coach says about it
    CARD_HIGHLIGHT_SCORE = 50
    ON_CARD = frozenset({
        'top_fragger', 'feeder', 'survivor', 'assists', 'kda', 'kd', 'acs', 'headshots',
        'kast_high', 'kast_low', 'comeback', 'overtime', 'stomp'})
    AWARD_HIGHLIGHTS = {
        'ace': 'multikill', 'army': 'multikill', 'hat_trick': 'multikill', 'knife': 'knife',
        'ninja': 'ninja', 'clutch': 'clutch', 'first_kills': 'first_bloods',
        'openings': 'first_bloods', 'damage': 'damage', 'taken': 'damage_tank',
        'spent': 'spender', 'casts': 'util_max', 'plants': 'plants', 'defuses': 'defuses',
        'far': 'long_range', 'early': 'fastest_kill'}

    # Weapon-personality recap highlights, as
    # (category, weapon names, min kills, interest score, message template).
    # Weapon names are lowercased Henrik `damage_weapon_name` values; grouping
    # several under one entry sums them (the LMGs share a highlight). Only the
    # squad's leader for each weapon gets the callout, so one gun can't fill the
    # whole recap. Scores stay in the filler-to-mid band - the joke is the gun
    # choice, so these should never outrank an ace or a ninja defuse.
    # Vandal/Phantom are deliberately absent: nearly everyone gets rifle kills
    # every match, so a rifle highlight either never fires or never stops.
    WEAPON_HIGHLIGHTS = (
        ('sheriff', ('sheriff',), 3, 60,
         "🇨🇳 **CHINESE VANDAL**: {name} one-tapped {kills} people with the Sheriff"),
        ('judge', ('judge',), 4, 58,
         "⚖️ **JUDGE DEMON**: {name} held W into {kills} Judge kills"),
        ('lmg', ('odin', 'ares'), 4, 58,
         "🎯 **PRECISE GUNPLAY**: {name} carefully placed {kills} LMG kills"),
        ('classic', ('classic',), 3, 56,
         "🇪🇸 **EL CLASSICO**: {name} got {kills} kills with the free pistol"),
        ('bucky', ('bucky',), 3, 56,
         "🤠 **BUCKEROO**: {name} bought a Bucky on purpose and got {kills} kills"),
        ('operator', ('operator',), 5, 56,
         "🩼 **OP CRUTCH**: {name} leaned on the Operator for {kills} kills"),
        ('shorty', ('shorty',), 2, 54,
         "🩳 **TWO PUMP CHUMP**: {name} got {kills} Shorty kills"),
        ('bulldog', ('bulldog',), 4, 54,
         "🍜 **BULDAK ENJOYER**: {name} still believes in the Bulldog ({kills} kills)"),
        ('stinger', ('stinger',), 4, 52,
         "🐝 **STINGER GENIUS**: {name} out-thought the lobby for {kills} Stinger kills"),
        ('frenzy', ('frenzy',), 3, 50,
         "🎰 **KILLING FRENZY**: {name} sprayed down {kills} with the Frenzy"),
        ('guardian', ('guardian',), 5, 50,
         "🟢 **HALO 5**: {name} clicked {kills} heads with the Guardian"),
        ('outlaw', ('outlaw',), 3, 50,
         "🐎 **RENEGADE**: {name} got {kills} kills with the Outlaw"),
        ('marshal', ('marshal',), 3, 48,
         "🔨 **MARSHAL LAW**: {name} laid down the law {kills} times"),
        ('ghost', ('ghost',), 4, 44,
         "👻 **GHOST IN THE SHELL**: {name} got {kills} Ghost kills"),
        ('spectre', ('spectre',), 6, 42,
         "🎮 **COD PLAYER**: {name} ran and gunned {kills} Spectre kills"),
    )


    def __init__(self, bot: discord.Client) -> None:
        self.bot = bot
        # State is now persisted to database - these are kept as memory caches for performance
        self.tracked_members: Dict[int, Dict[str, Any]] = {}  # {member_id: {'last_checked': datetime, 'last_match_id': str}}
        self.recent_matches: Dict[int, Dict[str, Dict[str, Any]]] = {}   # {server_id: {match_id: {'timestamp': datetime, 'members': []}}}
        self.stack_last_activity: Dict[int, datetime] = {}  # {channel_id: last_match_timestamp}
        self.stack_has_played: Dict[int, bool] = {}  # {channel_id: has_had_games}
        self.check_interval: int = self.CHECK_INTERVAL_SECONDS
        self.running: bool = False
        self._state_loaded: bool = False
        # Set each poll cycle: True when any tracked stack member currently has
        # Valorant open, which switches the loop to the fast interval.
        self._any_tracked_playing: bool = False
        # Persist state only when it actually changed (last_match_id / stack
        # activity), so an idle bot does zero SD-card writes per cycle.
        self._state_dirty: bool = False
        self._last_state_cleanup: Optional[datetime] = None
        # Strong refs to fire-and-forget tasks (rank-up follow-ups) so they
        # aren't garbage-collected mid-flight.
        self._background_tasks: set = set()
        # Channels whose persisted stack_state row must be deleted on the next
        # save - the save loop only upserts channels still in memory.
        self._stack_states_to_delete: set = set()

    async def start_tracking(self) -> None:
        """Start the background match tracking task"""
        if self.running:
            return
        
        # Load state from database on startup
        if not self._state_loaded:
            await self._load_state_from_database()
            self._state_loaded = True
        
        self.running = True
        logging.info(
            "Starting match tracker: polling active shooty stacks every "
            f"{self.check_interval}s ({self.FAST_CHECK_INTERVAL_SECONDS}s while members are in-game)..."
        )

        while self.running:
            try:
                await self._check_all_servers()
                await self._check_inactive_stacks()
                # Persist state when it changed this cycle (no-op otherwise)
                await self._save_state_to_database()
                await asyncio.sleep(self._current_check_interval())
            except Exception as e:
                log_error("in match tracker", e)
                await asyncio.sleep(60)  # Wait 1 minute before retrying

    def _current_check_interval(self) -> int:
        """Poll faster while a tracked stack member has Valorant open.

        Presence comes from the Discord gateway, so checking it is free — the
        extra API polling only happens in the window where a match can actually
        finish, and detection latency is roughly halved right when it matters.
        """
        if self._any_tracked_playing:
            return self.FAST_CHECK_INTERVAL_SECONDS
        return self.check_interval
    
    def stop_tracking(self) -> None:
        """Stop the background match tracking"""
        self.running = False
        # Save final state to database before stopping
        asyncio.create_task(self._save_state_to_database(force=True))
        logging.info("Stopped match tracker")
    
    async def _check_all_servers(self) -> None:
        """Check all servers for recently finished matches"""
        self._any_tracked_playing = False
        for guild in self.bot.guilds:
            try:
                await self._check_server_matches(guild)
            except Exception as e:
                log_error(f"checking server {guild.id}", e)

    @staticmethod
    def _iter_active_stacks(guild: discord.Guild):
        """Yield (channel, context, stack_users) for this guild's channels with
        anyone currently queued.

        Iterates only contexts that already exist in memory — any channel with
        an active stack has one (created by the command/reaction that filled
        it). The old approach called get_context() on every text channel in the
        guild, instantiating a context object (plus a database read) per
        channel per poll cycle.
        """
        for channel_id, context in list(context_manager.contexts.items()):
            stack_users = context.bot_soloq_user_set.union(context.bot_fullstack_user_set)
            if not stack_users:
                continue
            channel = guild.get_channel(channel_id)
            if channel is None:
                continue
            yield channel, context, stack_users

    async def _check_server_matches(self, guild: discord.Guild) -> None:
        """Check a specific server for finished matches by polling members in active shooty stacks"""
        current_time = datetime.now(timezone.utc)
        members_to_check = {}

        # Find channels with active shooty sessions in this guild
        for _channel, _context, all_stack_users in self._iter_active_stacks(guild):
            # Convert Discord user objects to member objects and check if they have linked accounts
            for user in all_stack_users:
                # user is a Discord Member object
                if user.bot:
                    continue

                accounts = valorant_client.get_all_linked_accounts(user.id)
                if not accounts:
                    continue

                # A queued member with the game open means a match could finish
                # soon — switch the loop to the fast poll interval.
                if valorant_client.is_playing_valorant(user):
                    self._any_tracked_playing = True

                # Update last checked time
                if user.id not in self.tracked_members:
                    self.tracked_members[user.id] = {
                        'last_checked': current_time,
                        'last_match_id': None
                    }
                else:
                    self.tracked_members[user.id]['last_checked'] = current_time

                members_to_check.setdefault(user.id, user)

        if members_to_check:
            logging.debug(f"Checking {len(members_to_check)} stack members for new matches in {guild.name}")
            await self._check_recent_matches(guild, list(members_to_check.values()))
        else:
            logging.debug(f"No active stack members with linked Valorant accounts in {guild.name}")
    
    async def _check_recent_matches(self, guild: discord.Guild, members: List[discord.Member]) -> None:
        """Check recent matches for specific members.

        Polls the lightweight competitive-updates endpoint (a few KB) to detect
        new matches; full match details (multi-MB) are fetched at most once per
        new match id and permanently cached in SQLite.
        """
        server_matches = self.recent_matches.setdefault(guild.id, {})
        cutoff_time = datetime.now(timezone.utc) - timedelta(hours=self.MATCH_CUTOFF_HOURS)

        # Resolve accounts first, then poll every member concurrently: cycle
        # time stays ~one API round-trip instead of stack_size round-trips.
        # force_refresh bypasses the 60s response cache — the poll itself is
        # the freshness driver, and a cached hit would only delay detection.
        polled = []
        for member in members:
            primary_account = valorant_client.get_linked_account(member.id)
            if primary_account:
                polled.append((member, primary_account))

        results = await asyncio.gather(
            *(
                valorant_client.get_recent_competitive_updates(
                    account['username'],
                    account['tag'],
                    puuid=account.get('puuid'),
                    force_refresh=True,
                )
                for _member, account in polled
            ),
            return_exceptions=True,
        )

        for (member, _account), updates in zip(polled, results):
            try:
                if isinstance(updates, BaseException):
                    raise updates

                if not updates:
                    continue

                latest_update = updates[0]  # Most recent match
                latest_match_id = latest_update.get('match_id')

                if not latest_match_id:
                    continue

                # Check if this is a new match for this member
                last_known_match = self.tracked_members.get(member.id, {}).get('last_match_id')

                if last_known_match != latest_match_id:
                    # Update the last known match for this member
                    entry = self.tracked_members.setdefault(member.id, {'last_checked': None})
                    entry['last_match_id'] = latest_match_id
                    self._state_dirty = True

                    # Skip if we've already processed this match globally
                    if latest_match_id in server_matches:
                        continue

                    # Skip old matches (before paying for the full details)
                    match_time = latest_update.get('started_at')
                    if not match_time or match_time < cutoff_time:
                        continue

                    # New recent match: fetch full details once (SQLite-cached)
                    latest_match = await valorant_client.get_match_details(latest_match_id)
                    if not latest_match:
                        continue

                    # Skip if match is not completed
                    if not latest_match.get('metadata', {}).get('game_length', 0):
                        continue

                    # Find all Discord members in this match
                    discord_members_in_match = await self._find_discord_members_in_match(guild, latest_match)

                    # Persist per-match stat rows for every linked player in the
                    # match, so stats commands have warm data without API calls
                    valorant_client.record_match_stats_for_players(
                        latest_match,
                        [dm['account'].get('puuid') for dm in discord_members_in_match]
                    )

                    # Only process if minimum Discord members were in the match
                    if len(discord_members_in_match) >= self.MIN_DISCORD_MEMBERS:
                        server_matches[latest_match_id] = {
                            'timestamp': datetime.now(timezone.utc),
                            'members': discord_members_in_match,
                            'match_data': latest_match
                        }

                        # How many games this stack has run back-to-back today
                        # (recent_matches only retains the last MATCH_CUTOFF_HOURS)
                        game_number = len(server_matches)

                        # Send match results to appropriate channel
                        await self._send_match_results(
                            guild, latest_match, discord_members_in_match, game_number)

                        # Update stack activity tracking
                        await self._update_stack_activity(guild, discord_members_in_match, latest_match)

            except Exception as e:
                log_error(f"checking matches for {member.display_name}", e)

        # Clean up old matches
        for match_id in list(server_matches.keys()):
            if server_matches[match_id]['timestamp'] < cutoff_time:
                del server_matches[match_id]
    
    async def _find_discord_members_in_match(self, guild: discord.Guild, match: dict) -> List[Dict]:
        """Find which Discord members were in a specific match"""
        discord_members = []
        # Index the match's 10 players once, then a single pass over guild
        # members' linked accounts — instead of scanning the player list per
        # account per member.
        players_by_puuid = {
            player.get('puuid'): player
            for player in match.get('players', {}).get('all_players', [])
            if player.get('puuid')
        }

        for member in guild.members:
            if member.bot:
                continue

            for account in valorant_client.get_all_linked_accounts(member.id):
                player = players_by_puuid.get(account.get('puuid', ''))
                if player is not None:
                    discord_members.append({
                        'member': member,
                        'account': account,
                        'player_data': player
                    })

        return discord_members

    @staticmethod
    def _unlinked_teammates(match: dict, discord_members: List[Dict]) -> List[Dict]:
        """Same-team players who aren't linked via /shootylink, in the same
        dict shape as ``discord_members`` entries (member/account/player_data)
        so recaps and highlights treat everyone in the game uniformly. The
        squad's team comes from the linked members' player data."""
        tracked_puuids = set()
        team_color = None
        for dm in discord_members:
            puuid = dm.get('account', {}).get('puuid') or (dm.get('player_data') or {}).get('puuid')
            if puuid:
                tracked_puuids.add(puuid)
            if not team_color:
                team_color = ((dm.get('player_data') or {}).get('team') or '').lower()

        if not team_color:
            return []

        unlinked = []
        for player in match.get('players', {}).get('all_players', []):
            if (player.get('team') or '').lower() != team_color:
                continue
            if player.get('puuid') in tracked_puuids:
                continue
            shim = UnlinkedPlayer(player.get('name', 'Unknown'), player.get('tag', ''),
                                  player.get('puuid'))
            unlinked.append({
                'member': shim,
                'account': {'puuid': player.get('puuid')},
                'player_data': player
            })
        return unlinked

    @classmethod
    def _valorant_channels(cls, guild: discord.Guild) -> tuple:
        """(this guild's Valorant channels, ids of channels set to another game).

        Channels registered with ``/shootysetgame valorant`` win; without any,
        text channels named after the bot or the game, best first.
        """
        registered, other_games = [], set()
        for settings in database_manager.get_all_channel_settings():
            game = (settings.get('game_name') or '').strip().upper()
            if game in cls.VALORANT_GAME_NAMES:
                channel = guild.get_channel(settings['channel_id'])
                if channel is not None:
                    registered.append(channel)
            elif game:
                other_games.add(settings['channel_id'])
        named = [
            channel
            for word in cls.VALORANT_CHANNEL_WORDS
            for channel in guild.text_channels
            if word in channel.name.lower() and channel.id not in other_games
        ]
        return registered or named, other_games

    @staticmethod
    def _queue_last_used(context) -> float:
        """When anyone last touched this channel's queue, in epoch seconds."""
        times = list(context.last_active.values())
        if context.current_st_message_id:       # queues saved before last_active existed
            times.append(discord.utils.snowflake_time(context.current_st_message_id).timestamp())
        return max(times, default=0)

    def _recap_channels(self, guild: discord.Guild, discord_members: List[Dict[str, Any]]) -> List[Any]:
        """Channels a match recap belongs in, possibly none.

        A guild's Valorant channels are the only candidates when it has any.
        Otherwise the recap goes where the players are queueing now: the queue
        holding the most of them, and never one left open from days ago or one
        set to another game. It never falls back to an unrelated channel.
        """
        queued = []  # (number of this match's players queued there, last used, channel)
        for channel, context, stack_users in self._iter_active_stacks(guild):
            count = len({dm['member'].id for dm in discord_members if dm['member'] in stack_users})
            if count:
                queued.append((count, self._queue_last_used(context), channel))
        queued.sort(key=lambda entry: entry[:2], reverse=True)

        valorant_channels, other_games = self._valorant_channels(guild)
        if valorant_channels:
            valorant_ids = {channel.id for channel in valorant_channels}
            queued = [entry for entry in queued if entry[2].id in valorant_ids]
            stacks = [channel for count, _used, channel in queued if count >= self.MIN_DISCORD_MEMBERS]
            # Only one of the players may be queued (the rest joined without reacting)
            return stacks or [entry[2] for entry in queued[:1]] or valorant_channels[:1]

        cutoff = time.time() - self.RECAP_QUEUE_HOURS * 3600
        return [channel for _count, used, channel in queued
                if used >= cutoff and channel.id not in other_games][:1]

    async def _send_match_results(self, guild: discord.Guild, match: Dict[str, Any], discord_members: List[Dict[str, Any]], game_number: int = 1) -> None:
        """Send match results to this guild's Valorant channel(s)"""

        target_channels = self._recap_channels(guild, discord_members)
        if not target_channels:
            logging.info(f"No Valorant channel or queue in use for a recap in {guild.name}; not posting")
            return

        try:
            recap = await self._build_recap(match, discord_members, game_number)
            match_id = recap.match_id
            squad = discord_members + self._unlinked_teammates(match, discord_members)
            logging.info(
                f"Posting recap for match {match_id}: rank-ups="
                f"{[dm['member'].display_name for dm in squad if dm['member'].id in recap.rank_ups]}, "
                f"awaiting mmr-history={[dm['member'].display_name for dm in recap.pending]}")

            messages = []
            for channel in target_channels:
                message = await self._post_recap(channel, recap, match, discord_members, game_number)
                if message:
                    messages.append(message)

            if recap.pending and messages and match_id:
                self._in_background(self._follow_up_rank_ups(
                    messages, match, discord_members, match_id, recap.rank_ups, recap.pending))
            if messages and match_id and RECAP_ROUNDS:
                self._in_background(self._post_rounds(messages, guild, match_id))

        except Exception as e:
            log_error("sending match results", e)

    async def _post_recap(self, channel, recap: Recap, match: Dict[str, Any],
                          discord_members: List[Dict], game_number: int
                          ) -> Optional[discord.Message]:
        """Post the recap in one channel, all in words where the card can't be sent,
        for example without the right to attach files. A channel that takes neither
        doesn't cost the others theirs."""
        try:
            try:
                return await channel.send(**recap.message())
            except SEND_ERRORS as e:
                if not recap.card:
                    raise
                log_error(f"sending a match card to {channel}, so it goes out in words", e)
                embed = await self._in_words(match, discord_members, game_number,
                                             recap.rank_ups, recap.notes)
                return await channel.send(
                    **recap._replace(embed=embed, card=None, headline=None).message())
        except Exception as e:
            log_error(f"sending match results to {channel}", e)
            return None

    def _in_background(self, work) -> None:
        task = asyncio.create_task(work)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _post_rounds(self, recaps: List[discord.Message], guild: discord.Guild,
                           match_id: str) -> None:
        """Follow each recap with the rounds worth watching and a thread with all
        of them. Making the videos takes a while, so the recap never waits."""
        try:
            await replay_posts.follow(recaps, match_id, guild, self.bot)
        except Exception as e:
            log_error("posting a recap's rounds", e)

    async def _build_recap(self, match: dict, discord_members: List[Dict],
                           game_number: int = 1) -> Recap:
        """The recap of a match: its card with a few words under it, or all of
        it in words when the card can't be made."""
        match_id = match.get('metadata', {}).get('matchid')
        squad = discord_members + self._unlinked_teammates(match, discord_members)
        names = {self._puuid_of(dm): dm['member'].display_name for dm in discord_members}

        async def drawn() -> tuple:
            notes = await self._notes(match_id, names)
            return notes, await match_card(match, names, notes)
        # Both can wait for the network, so neither waits for the other.
        (notes, card), (rank_ups, pending) = await asyncio.gather(
            drawn(), self._check_rank_ups(squad, match_id))
        if card:
            try:
                embed = self._card_embed(match, squad, card, game_number, rank_ups, notes)
                return Recap(embed, match_id, rank_ups, pending, notes, card,
                             headline(card.played, card.facts.replay['map'] or "an unknown map"))
            except Exception as e:
                log_error("writing the words under a match card", e)
        embed = await self._in_words(match, discord_members, game_number, rank_ups, notes)
        return Recap(embed, match_id, rank_ups, pending, notes)

    async def _in_words(self, match: dict, discord_members: List[Dict], game_number: int,
                        rank_ups: Dict[Any, Optional[str]], notes: coach_recap.Notes
                        ) -> discord.Embed:
        """The whole recap for when there is no card."""
        embed = await self._create_match_embed(match, discord_members, game_number,
                                               rank_ups=rank_ups)
        self._add_notes(embed, discord_members + self._unlinked_teammates(match, discord_members),
                        notes, drawn=False)
        return embed

    async def _notes(self, match_id: Optional[str], puuids: Iterable[str]) -> coach_recap.Notes:
        """What the coach says about each player, by PUUID. The recap goes out
        without it when that takes long or goes wrong."""
        try:
            return await asyncio.wait_for(coach_recap.notes(
                match_id, [p for p in puuids if p], self.bot), self.NOTES_SECONDS)
        except Exception as e:
            log_error("looking for the coach's lines on a recap", e)
            return {}

    def _add_notes(self, embed: discord.Embed, squad: List[Dict], notes: coach_recap.Notes,
                   drawn: bool) -> None:
        """Celebrate goals that were reached, and say the rest of the coach's
        lines too when they are not ``drawn`` on a card."""
        said, cheers = [], []
        for dm in squad:
            for note in notes.get(self._puuid_of(dm), ()):
                said.append(f"**{self._called(dm)}** {note.words()}")
                if note.cheer:
                    cheers.append(f"**{self._called(dm)}**: {note.cheer}")
        if cheers:
            embed.add_field(name="🎯 Goal reached!", value="\n".join(cheers), inline=False)
        if said and not drawn:
            embed.add_field(name="📈 Against their usual", value="\n".join(said)[:1024],
                            inline=False)

    @staticmethod
    def _puuid_of(dm: Dict) -> Optional[str]:
        return (dm.get('account') or {}).get('puuid') or (dm.get('player_data') or {}).get('puuid')

    @staticmethod
    def _called(dm: Dict) -> str:
        """A squad member's name under a match card, which shows no tags either."""
        member = dm['member']
        name = dm['player_data'].get('name') if isinstance(member, UnlinkedPlayer) else None
        return discord.utils.escape_markdown(name or member.display_name)

    def _card_embed(self, match: dict, squad: List[Dict], card: MatchCard, game_number: int,
                    rank_ups: Dict[Any, Optional[str]], notes: coach_recap.Notes) -> discord.Embed:
        """What goes under the match card: only what it doesn't say."""
        metadata = match.get('metadata', {})
        played = card.played
        facts = [metadata.get('mode')]
        if metadata.get('game_length'):
            facts.append(self._duration(metadata['game_length']))
        started = parse_henrik_timestamp(metadata.get('game_start', ''))
        if started:
            facts.append(discord.utils.format_dt(started, 'R'))
        if metadata.get('matchid'):
            facts.append(f"[Tracker.gg](https://tracker.gg/valorant/match/{metadata['matchid']})")
        embed = discord.Embed(
            description=" • ".join(filter(None, facts)),
            color={True: 0x3ba55d, False: 0xed4245, None: 0xff4655}[played.won])
        if rank_ups:
            name, value = self._rank_up_field(squad, rank_ups)
            embed.add_field(name=name, value=value, inline=False)
        self._add_notes(embed, squad, notes, drawn=True)
        called = [{**dm, 'member': UnlinkedPlayer(self._called(dm), '', dm['member'].id)}
                  for dm in squad]
        highlights = self._calculate_fun_match_stats(match, called, card)['highlights']
        if highlights:
            embed.add_field(name="🎆 Highlights", inline=False,
                            value="\n".join(highlights[:self.CARD_HIGHLIGHTS]))
        if played.won is not None:
            comment = self._build_win_comment if played.won else self._build_loss_comment
            name, value = comment(played.us, played.them, game_number)
            embed.add_field(name=name, value=value, inline=False)
        if any(isinstance(dm['member'], UnlinkedPlayer) for dm in squad):
            embed.set_footer(text="Use /shootylink to go by your own name here")
        return embed

    @classmethod
    def _rank_up_field(cls, squad: List[Dict], rank_ups: Dict[Any, Optional[str]]) -> tuple:
        """Who ranked up, and from where to where, as ``(name, value)``."""
        lines = []
        for dm in squad:
            if dm['member'].id in rank_ups:
                before, after = get_player_rank(dm['player_data']), rank_ups[dm['member'].id]
                # Match data carries the rank from before the game.
                ranks = " → ".join(filter(None, (
                    before, after and f"{rank_emoji(after)} **{after}**")))
                lines.append(f"**{cls._called(dm)}**" + (f": {ranks}" if after else ""))
        return cls.RANK_FIELD, "\n".join(lines)

    @staticmethod
    def _duration(seconds: Any) -> str:
        minutes, seconds = divmod(int(seconds), 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}h {minutes}m" if hours else f"{minutes}m {seconds}s"

    async def _create_match_embed(self, match: dict, discord_members: List[Dict], game_number: int = 1,
                                  rank_ups: Optional[Dict[Any, Optional[str]]] = None) -> discord.Embed:
        """The whole recap in words, for when there is no match card.

        ``rank_ups`` ({member id: new tier name}) comes from
        ``_check_rank_ups``; when omitted it is computed here, without the
        follow-up for members whose mmr-history row hasn't landed yet.
        """
        metadata = match.get('metadata', {})
        map_name = metadata.get('map', 'Unknown')
        rounds_played = metadata.get('rounds_played', 0)
        game_length = metadata.get('game_length', 0)
        game_start = metadata.get('game_start', '')
        match_id = metadata.get('matchid', '')
        
        # Calculate match duration
        duration_str = self._duration(game_length) if game_length else "Unknown"
        
        # Parse match start time
        match_timestamp = parse_henrik_timestamp(game_start)
        if match_timestamp is None:
            match_timestamp = datetime.now(timezone.utc)
        
        # Calculate relative time
        if match_timestamp:
            time_ago_str = format_time_ago(match_timestamp)
        else:
            time_ago_str = "Recently"
        
        # Create tracker.gg link if match ID is available
        tracker_link = ""
        if match_id:
            tracker_link = f"[📊 View on Tracker.gg](https://tracker.gg/valorant/match/{match_id})"

        # Unlinked teammates (same team, no /shootylink) join the linked
        # members everywhere below - squad list, roll-up and highlights - so
        # the recap covers everyone who actually played with the stack.
        unlinked_members = self._unlinked_teammates(match, discord_members)

        # Calculate fun stats across the whole squad, not just linked members
        fun_stats = self._calculate_fun_match_stats(match, discord_members + unlinked_members)

        # Figure out which side the stack played on (all squad members are
        # together) so the whole recap can be framed from their perspective.
        # This drives the headline, the embed color, and the closing comment -
        # avoiding the old layout that repeated the score and win/loss state in
        # three different places.
        teams = match.get('teams', {})
        team_color = None
        for dm in discord_members:
            tc = (dm.get('player_data') or {}).get('team', '').lower()
            if tc:
                team_color = tc
                break

        team_won = False
        my_rounds = 0
        opponent_rounds = 0
        have_result = bool(teams and team_color in teams)
        if have_result:
            team_won = teams[team_color].get('has_won', False)
            my_rounds = teams[team_color].get('rounds_won', 0)
            for color, data in teams.items():
                if color != team_color:
                    opponent_rounds = data.get('rounds_won', 0)
                    break

        # Single, prominent result line: outcome + scoreline shown exactly once.
        meta_line = f"**{map_name}** • {rounds_played} rounds • {duration_str} • {time_ago_str}"
        description_parts = []
        if have_result:
            outcome = "🏆 **VICTORY**" if team_won else "💀 **DEFEAT**"
            description_parts.append(f"{outcome}　`{my_rounds} – {opponent_rounds}`")
            embed_color = 0x3ba55d if team_won else 0xed4245
        else:
            embed_color = 0xff4655
        description_parts.append(meta_line)
        if tracker_link:
            description_parts.append(tracker_link)

        embed = discord.Embed(
            title="🎯 Match Results",
            description="\n".join(description_parts),
            color=embed_color,
            timestamp=match_timestamp
        )

        # If we couldn't tie the squad to a team, fall back to a neutral
        # scoreboard so the result is still visible.
        if not have_result and teams:
            team_info = []
            for color, team_data in teams.items():
                rounds_won = team_data.get('rounds_won', 0)
                marker = "🏆" if team_data.get('has_won', False) else "▫️"
                team_info.append(f"{marker} {color.title()}: {rounds_won}")
            embed.add_field(
                name="🏆 Match Result",
                value="\n".join(team_info),
                inline=False
            )

        # Members who crossed up a full tier this game (shown inline)
        if rank_ups is None:
            rank_ups, _pending = await self._check_rank_ups(
                discord_members + unlinked_members, match_id or None)

        squad_name, squad_value = self._build_squad_field(
            match, discord_members + unlinked_members, rank_ups)
        embed.add_field(name=squad_name, value=squad_value, inline=False)

        # Add enhanced fun highlights
        if fun_stats['highlights']:
            # Limit to top 6 highlights to avoid embed limits
            top_highlights = fun_stats['highlights'][:6]
            highlights_text = "\n".join([f"{highlight}" for highlight in top_highlights])
            embed.add_field(
                name="🎆 Match Highlights",
                value=highlights_text,
                inline=False
            )

        # Add a post-match comment that reacts to the result, the margin, and
        # how many games deep the stack is into the session. The scoreline is
        # already in the headline, so the comment is pure flavor.
        if not team_won:
            name, value = self._build_loss_comment(my_rounds, opponent_rounds, game_number)
        else:
            name, value = self._build_win_comment(my_rounds, opponent_rounds, game_number)

        if value:
            embed.add_field(name=name, value=value, inline=False)

        embed.set_footer(text="Use /shootylink to show up in post-match recaps!")
        return embed

    @classmethod
    def _build_squad_field(cls, match: dict, squad: List[Dict],
                           rank_ups: Dict[Any, Optional[str]]) -> tuple:
        """Render the squad field as ``(name, value)``.

        ``squad`` is linked members first (by Discord name), then unlinked
        teammates (by in-game name#tag) - everyone gets the same stat line.
        Kept separate from the rest of the embed (and free of random flavor
        text) so a late rank-up can re-render just this field in place.
        """
        entries = []  # (display_name, stats, rank_str)
        for dm in squad:
            member = dm['member']
            player_data = dm['player_data']
            puuid = dm.get('account', {}).get('puuid') or player_data.get('puuid')

            pstats = player_display_stats(match, player_data, puuid)
            if member.id in rank_ups:
                # Match data carries the rank from before the game; a promoted
                # player's line shows where they landed instead.
                rank = rank_ups[member.id] or get_player_rank(player_data)
                rank_str = f" • {rank_emoji(rank)} {rank} ⬆️ **Rank Up!**" if rank else " ⬆️ **Rank Up!**"
            else:
                rank = get_player_rank(player_data)
                rank_str = f" • {rank_emoji(rank)} {rank}" if rank else ""
            entries.append((member.display_name, pstats, rank_str))

        member_list = []
        for display_name, s, rank_str in entries:
            kda = f"{s['kills']}/{s['deaths']}/{s['assists']}"
            # Show the agent each player ran, omitting it when unknown so the
            # line stays clean for untracked/sparse data.
            agent = s.get('agent', '')
            agent_str = f" ({agent})" if agent and agent.lower() != 'unknown' else ""
            member_list.append(f"• **{display_name}**{agent_str}: {kda}{rank_str}")

        # One-line squad roll-up above the per-player lines.
        if entries:
            tot_k = sum(s['kills'] for _, s, _ in entries)
            tot_d = sum(s['deaths'] for _, s, _ in entries)
            tot_a = sum(s['assists'] for _, s, _ in entries)
            avg_acs = round(sum(s['acs'] for _, s, _ in entries) / len(entries))
            entries_measured = all(s['fk'] is not None and s['fd'] is not None
                                   for _, s, _ in entries)
            tot_fk = sum(s['fk'] for _, s, _ in entries) if entries_measured else 0
            tot_fd = sum(s['fd'] for _, s, _ in entries) if entries_measured else 0
            summary = f"**Squad:** {tot_k}/{tot_d}/{tot_a}"
            if avg_acs:
                summary += f" · {avg_acs} avg ACS"
            if tot_fk or tot_fd:
                summary += f" · {tot_fk} FK / {tot_fd} FD"
            member_list.insert(0, summary)

        return (f"{cls.SQUAD_FIELD_PREFIX} ({len(squad)})",
                "\n".join(member_list) if member_list else "No squad members found")

    @staticmethod
    def _build_loss_comment(my_rounds: int, opponent_rounds: int, game_number: int) -> tuple:
        """Build the post-match comment shown after a loss.

        Reacts to the margin (heartbreaker vs. blowout) and how deep into the
        session the stack is: game 1 is a warm-up, but after a few back-to-back
        games that excuse runs out and we just have to keep running it back.
        """
        margin = opponent_rounds - my_rounds
        lines = []

        if margin <= 2:
            lines.append(random.choice([
                "So close 😤 came right down to the wire.",
                "Coin-flip game, could've gone either way.",
                "One round away. We run it back.",
                "Heartbreaker. That one stings.",
            ]))
        elif margin >= 8:
            lines.append(random.choice([
                "Yeah... we don't talk about that one 💀",
                "Got stomped. Shake it off.",
                "That was a beatdown. Reset and refocus.",
                "Wrong server. Requeue. 🫠",
            ]))
        else:
            lines.append(random.choice([
                "Tough loss. On to the next one.",
                "Not our round. Let's run it back.",
                "We move. 🫡",
                "Lost the match, not the war.",
            ]))

        if game_number <= 1:
            lines.append(random.choice([
                "Warm up game 🔥",
                "Just shaking off the rust 🔥",
                "Doesn't count, we were warming up 😤",
            ]))
        elif game_number >= 3:
            lines.append(random.choice([
                f"{game_number} games deep and we are NOT ending on that one 😤",
                f"That's {game_number} in a row, one more to end on a W? 🙏",
                f"{game_number} games in and we can't end on that one 😅",
            ]))
        else:
            lines.append(random.choice([
                "Can't end it on that one 😅",
                "Run it back, we get the next one.",
            ]))

        return "😅 Tough Loss", "\n".join(lines)

    @staticmethod
    def _build_win_comment(my_rounds: int, opponent_rounds: int, game_number: int) -> tuple:
        """Build the post-match comment shown after a win, nudging the stack to
        end on a high note once they've played a few games."""
        margin = my_rounds - opponent_rounds
        lines = []

        if margin <= 2:
            lines.append(random.choice([
                "Clutched it out 😮‍💨 nail-biter.",
                "Down to the wire, but it's a dub 🏆",
                "We do not miss when it's close 😤",
            ]))
        elif margin >= 8:
            lines.append(random.choice([
                "Absolute domination 🧹",
                "Easy work 😎",
                "Sent them to the lobby 💀",
            ]))
        else:
            lines.append(random.choice([
                "GG, that's a dub 🏆",
                "Clean win 💪",
                "Business as usual 😎",
            ]))

        if game_number >= 3:
            lines.append(random.choice([
                f"{game_number} games in, end it on that one? 😏",
                "End on a high note? 🎉",
                "Perfect note to log off on 😌",
            ]))

        return "🏆 GG", "\n".join(lines)

    @classmethod
    def _is_promotion(cls, row: Dict[str, Any], prev_row: Optional[Dict[str, Any]]) -> bool:
        """True when the game behind this mmr-history row promoted the player.

        Tiers are authoritative: a win that lands the player in a higher tier
        than their previous game. Coming out of placements (previous tier
        Unrated) isn't a promotion. When either tier is unknown, fall back to
        RR arithmetic: a positive gain whose pre-game RR-in-tier
        (``rr - rr_change``) was negative crossed a tier boundary.
        """
        change = row.get('rr_change')
        if change is None or change <= 0:
            return False

        tier = row.get('tier')
        prev_tier = (prev_row or {}).get('tier')
        if isinstance(tier, int) and isinstance(prev_tier, int):
            return prev_tier >= cls.FIRST_RANKED_TIER and tier > prev_tier

        rr = row.get('rr')
        return rr is not None and (rr - change) < 0

    @classmethod
    def _rank_up_from_history(cls, updates: List[Dict[str, Any]], match_id: str) -> Optional[tuple]:
        """Look up ``match_id`` in a player's mmr-history (most recent first).

        Returns ``None`` when the match isn't in the history yet, otherwise
        ``(promoted, new_tier_name)``. Only this match's own row is trusted -
        the player's latest row or current MMR can describe an earlier game
        (e.g. last game's promotion) and would be re-reported.
        """
        for i, row in enumerate(updates):
            if row.get('match_id') != match_id:
                continue
            prev_row = updates[i + 1] if i + 1 < len(updates) else None
            return cls._is_promotion(row, prev_row), row.get('tier_name')
        return None

    async def _check_rank_ups(self, squad: List[Dict], match_id: Optional[str]) -> tuple:
        """Find squad members promoted by ``match_id``.

        Returns ``(rank_ups, pending)``: ``rank_ups`` maps member id -> new tier
        name (``None`` if unknown) for promoted players; ``pending`` lists the
        squad entries whose mmr-history doesn't show this match yet (Henrik
        lag, or a failed fetch) so the caller can re-check them later.

        Unlinked teammates are checked too - by-puuid lookups need no
        Riot ID. Entries with neither a puuid nor a Riot ID are skipped.
        """
        rank_ups: Dict[Any, Optional[str]] = {}
        pending: List[Dict] = []
        if not match_id:
            return rank_ups, pending

        def can_look_up(dm) -> bool:
            account = dm.get('account', {}) or {}
            return bool(account.get('puuid') or (account.get('username') and account.get('tag')))

        async def fetch_history(dm):
            account = dm.get('account', {}) or {}
            try:
                return await valorant_client.get_recent_competitive_updates(
                    account.get('username'), account.get('tag'),
                    puuid=account.get('puuid'), force_refresh=True
                )
            except Exception as e:
                log_error(f"fetching mmr-history for {dm['member'].display_name}", e)
                return None

        # These fetches sit between match detection and the recap being
        # posted — run them concurrently so the announcement isn't delayed by
        # squad_size sequential round-trips.
        checkable = [dm for dm in squad if can_look_up(dm)]
        histories = await asyncio.gather(*(fetch_history(dm) for dm in checkable))
        for dm, updates in zip(checkable, histories):
            result = self._rank_up_from_history(updates or [], match_id)
            if result is None:
                pending.append(dm)
                continue
            promoted, new_tier = result
            if promoted:
                rank_ups[dm['member'].id] = new_tier

        return rank_ups, pending

    async def _follow_up_rank_ups(self, messages: List[discord.Message], match: dict,
                                  discord_members: List[Dict], match_id: str,
                                  rank_ups: Dict[Any, Optional[str]],
                                  pending: List[Dict]) -> None:
        """Re-check squad members whose mmr-history row for ``match_id`` wasn't
        published when the recap posted, and add to the recap whoever turns out
        to have ranked up."""
        rank_ups = dict(rank_ups)
        squad = discord_members + self._unlinked_teammates(match, discord_members)
        try:
            for _attempt in range(self.RANK_UP_RETRY_ATTEMPTS):
                await asyncio.sleep(self.RANK_UP_RETRY_INTERVAL_SECONDS)
                found, pending = await self._check_rank_ups(pending, match_id)
                if found:
                    rank_ups.update(found)
                    for message in messages:
                        await self._show_rank_ups(message, match, squad, rank_ups)
                    logging.info(
                        f"Late rank-up for match {match_id}: "
                        + ", ".join(dm['member'].display_name for dm in squad
                                    if dm['member'].id in found))
                if not pending:
                    return
            logging.info(
                f"Gave up on rank-up check for match {match_id}: no mmr-history row for "
                + ", ".join(dm['member'].display_name for dm in pending))
        except Exception as e:
            log_error(f"following up rank-ups for match {match_id}", e)

    async def _show_rank_ups(self, message: discord.Message, match: dict, squad: List[Dict],
                             rank_ups: Dict[Any, Optional[str]]) -> None:
        """Put rank-ups into a posted recap: in its squad list if it has one,
        else in a field of their own above the rest."""
        if not message.embeds:
            return
        embed = message.embeds[0]
        names = [field.name or '' for field in embed.fields]
        for i, name in enumerate(names):
            if name.startswith(self.SQUAD_FIELD_PREFIX):
                name, value = self._build_squad_field(match, squad, rank_ups)
                embed.set_field_at(i, name=name, value=value, inline=False)
                break
        else:
            name, value = self._rank_up_field(squad, rank_ups)
            if self.RANK_FIELD in names:
                embed.set_field_at(names.index(self.RANK_FIELD), name=name, value=value,
                                   inline=False)
            else:
                embed.insert_field_at(0, name=name, value=value, inline=False)
        await message.edit(embed=embed)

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

    def _calculate_fun_match_stats(self, match_data: dict, discord_members: List[Dict],
                                   card: Optional[MatchCard] = None) -> Dict:
        """Compute every candidate highlight for the match, score each by how
        interesting it is, then pick a varied set of the best ones.

        Every stat we can derive (scoreboard, round analysis, clutches, spike
        plays, economy, behavior, match flow) becomes a scored candidate;
        _select_highlights decides post-game which ones are actually worth
        showing instead of always leading with kills/damage. With a match
        ``card``, what that shows already is left out.
        """
        stats = {
            'highlights': [],
            'top_performers': {},
            'funny_stats': {}
        }

        if not discord_members:
            return stats

        candidates: List[Dict[str, Any]] = []
        player_stats, mk_counts = self._collect_player_stats(match_data, discord_members)

        if len(player_stats) >= 2:
            self._add_scoreboard_candidates(candidates, player_stats, mk_counts)
            self._add_team_fact_candidates(candidates, player_stats, match_data)

        self._add_advanced_candidates(candidates, match_data, discord_members, card)
        self._add_match_flow_candidates(candidates, match_data, discord_members)
        if card:
            candidates = self._not_on_card(candidates, discord_members, card)

        stats['highlights'] = self._select_highlights(candidates)
        return stats

    @classmethod
    def _not_on_card(cls, candidates: List[Dict[str, Any]], squad: List[Dict],
                     card: MatchCard) -> List[Dict[str, Any]]:
        """The candidates worth words under a match card (see ``ON_CARD``)."""
        told = set()
        awarded = {card.puuids[i]: award.key for i, award in card.given.items()}
        for dm in squad:
            key = awarded.get(cls._puuid_of(dm))
            told.add((dm['member'].id, cls.AWARD_HIGHLIGHTS.get(key)))
            guns = {gun.lower() for gun, title in GUNS.items() if key == f"gun:{title}"}
            told.update((dm['member'].id, category)
                        for category, weapons, *_ in cls.WEAPON_HIGHLIGHTS if guns & set(weapons))
        return [c for c in candidates
                if c['score'] >= cls.CARD_HIGHLIGHT_SCORE and c['category'] not in cls.ON_CARD
                and (c['member_id'], c['category'].split(':')[0]) not in told]

    @staticmethod
    def _add_candidate(candidates: List[Dict[str, Any]], score: float, category: str,
                       text: str, member_id: Optional[int] = None) -> None:
        candidates.append({'score': score, 'category': category,
                           'text': text, 'member_id': member_id})

    @staticmethod
    def _select_highlights(candidates: List[Dict[str, Any]], max_per_member: int = 2) -> List[str]:
        """Pick the most interesting highlights with some variety: highest
        score first, one highlight per category, and at most max_per_member
        highlights about any single squad member (team-wide ones are exempt)."""
        selected = []
        used_categories = set()
        member_counts: Dict[int, int] = {}
        for cand in sorted(candidates, key=lambda c: c['score'], reverse=True):
            if cand['category'] in used_categories:
                continue
            member_id = cand.get('member_id')
            if member_id is not None and member_counts.get(member_id, 0) >= max_per_member:
                continue
            used_categories.add(cand['category'])
            if member_id is not None:
                member_counts[member_id] = member_counts.get(member_id, 0) + 1
            selected.append(cand['text'])
        return selected

    @staticmethod
    def _collect_player_stats(match_data: dict, discord_members: List[Dict]):
        """Flatten scoreboard stats for each tracked member and count their
        multikill rounds from round data."""
        player_stats = []
        puuid_to_member = {}
        # ACS is the per-round average of combat score, not the raw match total.
        rounds_played = match_data.get('metadata', {}).get('rounds_played', 0) \
            or len(match_data.get('rounds', []))
        for dm in discord_members:
            member = dm['member']
            player_data = dm['player_data']
            pstats = player_data.get('stats', {})
            puuid = dm.get('account', {}).get('puuid') or player_data.get('puuid')

            puuid_to_member[puuid] = member

            score = pstats.get('score', 0)
            acs = round(score / rounds_played) if rounds_played else score
            player_stats.append({
                'member': member,
                'puuid': puuid,
                'kills': pstats.get('kills', 0),
                'deaths': pstats.get('deaths', 0),
                'assists': pstats.get('assists', 0),
                'headshots': pstats.get('headshots', 0),
                'bodyshots': pstats.get('bodyshots', 0),
                'legshots': pstats.get('legshots', 0),
                'score': score,
                'acs': acs,
                'damage_made': player_data.get('damage_made', 0),
                'damage_received': player_data.get('damage_received', 0),
                'agent': player_data.get('character', 'Unknown')
            })

        # Multikills count enemies killed in a round, from the same normalized
        # kill list the stored rows use: a self-death (fall, own utility, the
        # spike) is a kill event in the payload but not a kill.
        mk_counts = {puuid: {'2k': 0, '3k': 0, '4k': 0, '5k': 0} for puuid in puuid_to_member}
        for round_kills in ValorantClient.enemy_kills_by_round(match_data):
            for puuid, kills_in_round in round_kills.items():
                if puuid in mk_counts:
                    if kills_in_round >= 5:
                        mk_counts[puuid]['5k'] += 1
                    elif kills_in_round >= 4:
                        mk_counts[puuid]['4k'] += 1
                    elif kills_in_round >= 3:
                        mk_counts[puuid]['3k'] += 1
                    elif kills_in_round >= 2:
                        mk_counts[puuid]['2k'] += 1

        return player_stats, mk_counts

    def _add_scoreboard_candidates(self, candidates: List[Dict[str, Any]],
                                   player_stats: List[Dict], mk_counts: Dict) -> None:
        """Scored highlight candidates from basic scoreboard stats."""
        add = self._add_candidate

        # Top Fragger with more flair
        top_fragger = max(player_stats, key=lambda x: x['kills'])
        if top_fragger['kills'] >= 25:
            add(candidates, 78, 'top_fragger',
                f"🔥🔥 **DEMON MODE**: {top_fragger['member'].display_name} ({top_fragger['kills']} kills) - GOING NUCLEAR!",
                top_fragger['member'].id)
        elif top_fragger['kills'] >= 20:
            add(candidates, 62, 'top_fragger',
                f"🔥 **Top Fragger**: {top_fragger['member'].display_name} ({top_fragger['kills']} kills) - ON FIRE!",
                top_fragger['member'].id)
        elif top_fragger['kills'] > 0:
            add(candidates, 40, 'top_fragger',
                f"🎯 **Top Fragger**: {top_fragger['member'].display_name} ({top_fragger['kills']} kills)",
                top_fragger['member'].id)

        # Most Damage with context
        top_damage = max(player_stats, key=lambda x: x['damage_made'])
        if top_damage['damage_made'] >= 4000:
            add(candidates, 64, 'damage',
                f"💥 **DAMAGE MONSTER**: {top_damage['member'].display_name} ({top_damage['damage_made']:,} damage) - ANNIHILATION!",
                top_damage['member'].id)
        elif top_damage['damage_made'] >= 3000:
            add(candidates, 50, 'damage',
                f"💥 **Damage Dealer**: {top_damage['member'].display_name} ({top_damage['damage_made']:,} damage)",
                top_damage['member'].id)
        elif top_damage['damage_made'] > 0:
            add(candidates, 35, 'damage',
                f"💪 **Damage Leader**: {top_damage['member'].display_name} ({top_damage['damage_made']:,} damage)",
                top_damage['member'].id)

        # Best KDA with performance tiers
        kda_players = [(p, (p['kills'] + p['assists']) / max(p['deaths'], 1)) for p in player_stats]
        best_kda = max(kda_players, key=lambda x: x[1])
        if best_kda[1] >= 3.0:
            add(candidates, 60, 'kda',
                f"👑 **KDA KING**: {best_kda[0]['member'].display_name} ({best_kda[1]:.2f} KDA) - UNTOUCHABLE!",
                best_kda[0]['member'].id)
        elif best_kda[1] >= 2.0:
            add(candidates, 48, 'kda',
                f"⭐ **KDA Master**: {best_kda[0]['member'].display_name} ({best_kda[1]:.2f} KDA)",
                best_kda[0]['member'].id)
        else:
            add(candidates, 35, 'kda',
                f"💪 **Best KDA**: {best_kda[0]['member'].display_name} ({best_kda[1]:.2f} KDA)",
                best_kda[0]['member'].id)

        total_shots = sum(p['headshots'] + p['bodyshots'] + p['legshots'] for p in player_stats)
        if total_shots > 0:
            # Most leg shots with humor
            leg_shot_king = max(player_stats, key=lambda x: x['legshots'])
            if leg_shot_king['legshots'] > 0:
                leg_percentage = (leg_shot_king['legshots'] / max(leg_shot_king['headshots'] + leg_shot_king['bodyshots'] + leg_shot_king['legshots'], 1)) * 100
                if leg_percentage > self.LEG_SHOT_THRESHOLD_PERCENT:
                    if leg_percentage > 25:
                        add(candidates, 66, 'legshots',
                            f"🦵 **LEG DESTROYER**: {leg_shot_king['member'].display_name} ({leg_shot_king['legshots']} leg shots, {leg_percentage:.1f}%) - Ankle Biter!",
                            leg_shot_king['member'].id)
                    else:
                        add(candidates, 52, 'legshots',
                            f"🦵 **Leg Shot Specialist**: {leg_shot_king['member'].display_name} ({leg_shot_king['legshots']} leg shots, {leg_percentage:.1f}%)",
                            leg_shot_king['member'].id)

            # Headshot accuracy
            headshot_ace = max(player_stats, key=lambda x: x['headshots'] / max(x['headshots'] + x['bodyshots'] + x['legshots'], 1))
            total_shots_player = headshot_ace['headshots'] + headshot_ace['bodyshots'] + headshot_ace['legshots']
            if total_shots_player > 20:  # Only if they took enough shots
                hs_percentage = (headshot_ace['headshots'] / total_shots_player) * 100
                if hs_percentage > 40:
                    add(candidates, 70, 'headshots',
                        f"🎯 **HEADSHOT DEMON**: {headshot_ace['member'].display_name} ({hs_percentage:.1f}% HS) - INSANE AIM!",
                        headshot_ace['member'].id)
                elif hs_percentage > self.HEADSHOT_THRESHOLD_PERCENT:
                    add(candidates, 56, 'headshots',
                        f"🎯 **Headshot Machine**: {headshot_ace['member'].display_name} ({hs_percentage:.1f}% HS accuracy)",
                        headshot_ace['member'].id)

            # Support player recognition
            assist_king = max(player_stats, key=lambda x: x['assists'])
            if assist_king['assists'] >= 10:
                add(candidates, 54, 'assists',
                    f"🤝 **SUPPORT HERO**: {assist_king['member'].display_name} ({assist_king['assists']} assists) - Team Player!",
                    assist_king['member'].id)
            elif assist_king['assists'] >= 7:
                add(candidates, 42, 'assists',
                    f"🤝 **Team Player**: {assist_king['member'].display_name} ({assist_king['assists']} assists)",
                    assist_king['member'].id)

            # Multi-kill highlights using round data
            for p in player_stats:
                counts = mk_counts.get(p['puuid'], {})
                if counts.get('5k', 0) > 0:
                    aces = counts['5k']
                    add(candidates, 95, f"multikill:{p['member'].id}",
                        f"🔥 **ACE ALERT**: {p['member'].display_name} scored {'an ACE' if aces == 1 else f'{aces} ACEs'}!",
                        p['member'].id)
                elif counts.get('4k', 0) > 0:
                    fours = counts['4k']
                    add(candidates, 80, f"multikill:{p['member'].id}",
                        f"⚡ **MULTIKILL MASTER**: {p['member'].display_name} landed {'a 4K' if fours == 1 else f'{fours} 4Ks'}!",
                        p['member'].id)
                elif counts.get('3k', 0) >= 2:
                    threek = counts['3k']
                    plural = 's' if threek > 1 else ''
                    add(candidates, 58, f"multikill:{p['member'].id}",
                        f"💥 {p['member'].display_name} racked up {threek} 3K{plural}!",
                        p['member'].id)

        # Damage tanking analysis
        tank_player = max(player_stats, key=lambda x: x['damage_received'])
        glass_cannon = None
        for p in player_stats:
            if p['damage_made'] > 3000 and p['damage_received'] > self.HIGH_DAMAGE_THRESHOLD:
                glass_cannon = p
                break

        if glass_cannon:
            add(candidates, 55, 'damage_tank',
                f"💎 **GLASS CANNON**: {glass_cannon['member'].display_name} ({glass_cannon['damage_made']:,}D dealt, {glass_cannon['damage_received']:,}D taken)",
                glass_cannon['member'].id)
        elif tank_player['damage_received'] > self.HIGH_DAMAGE_THRESHOLD:
            if tank_player['damage_received'] > 4000:
                add(candidates, 53, 'damage_tank',
                    f"🛡️ **HUMAN FORTRESS**: {tank_player['member'].display_name} ({tank_player['damage_received']:,} damage tanked) - UNMOVABLE!",
                    tank_player['member'].id)
            else:
                add(candidates, 44, 'damage_tank',
                    f"🛡️ **Human Shield**: {tank_player['member'].display_name} ({tank_player['damage_received']:,} damage taken)",
                    tank_player['member'].id)

        # Economic efficiency (low deaths with good damage)
        efficient_player = min(player_stats, key=lambda x: x['deaths'] / max(x['damage_made'], 1))
        if efficient_player['deaths'] <= 12 and efficient_player['damage_made'] >= 2500:
            efficiency = efficient_player['damage_made'] / max(efficient_player['deaths'], 1)
            add(candidates, 45, 'efficiency',
                f"💰 **ECONOMY MASTER**: {efficient_player['member'].display_name} ({efficiency:.0f} damage per death) - Efficient!",
                efficient_player['member'].id)

        # The Survivor (lowest deaths)
        survivor = min(player_stats, key=lambda x: x['deaths'])
        if survivor['deaths'] <= 8 and len(player_stats) >= 3:
            if survivor['deaths'] <= 5:
                add(candidates, 56, 'survivor',
                    f"🛡️ **IMMORTAL**: {survivor['member'].display_name} ({survivor['deaths']} deaths) - Untouchable!",
                    survivor['member'].id)
            else:
                add(candidates, 44, 'survivor',
                    f"💚 **Survivor**: {survivor['member'].display_name} ({survivor['deaths']} deaths) - Hard to kill!",
                    survivor['member'].id)

        # The Feeder (highest deaths with humor)
        feeder = max(player_stats, key=lambda x: x['deaths'])
        if feeder['deaths'] >= 20 and len(player_stats) >= 3:
            if feeder['deaths'] >= 25:
                add(candidates, 60, 'feeder',
                    f"💀 **SACRIFICE**: {feeder['member'].display_name} ({feeder['deaths']} deaths) - Taking one for the team!",
                    feeder['member'].id)
            else:
                add(candidates, 50, 'feeder',
                    f"😵 **Brave Soul**: {feeder['member'].display_name} ({feeder['deaths']} deaths) - No fear!",
                    feeder['member'].id)

        # Score Leader (highest average combat score per round)
        score_leader = max(player_stats, key=lambda x: x['acs'])
        if score_leader['acs'] >= 250:
            if score_leader['acs'] >= 350:
                add(candidates, 66, 'acs',
                    f"🌟 **MVP PERFORMANCE**: {score_leader['member'].display_name} ({score_leader['acs']} ACS) - LEGENDARY!",
                    score_leader['member'].id)
            else:
                add(candidates, 50, 'acs',
                    f"⭐ **Score Leader**: {score_leader['member'].display_name} ({score_leader['acs']} ACS)",
                    score_leader['member'].id)

        # Kill/Death ratio extremes
        kd_ratios = [(p, p['kills'] / max(p['deaths'], 1)) for p in player_stats]
        best_kd = max(kd_ratios, key=lambda x: x[1])
        if best_kd[1] >= 2.5 and best_kd[0]['kills'] >= 15:
            add(candidates, 58, 'kd',
                f"🔥 **K/D MONSTER**: {best_kd[0]['member'].display_name} ({best_kd[1]:.2f} K/D) - Unstoppable!",
                best_kd[0]['member'].id)

        # The Spray Master (most bodyshots)
        spray_master = max(player_stats, key=lambda x: x['bodyshots'])
        total_shots_spray = spray_master['headshots'] + spray_master['bodyshots'] + spray_master['legshots']
        if total_shots_spray > 30:
            body_percentage = (spray_master['bodyshots'] / total_shots_spray) * 100
            if body_percentage > 60:
                add(candidates, 40, 'spray',
                    f"🎯 **SPRAY CONTROL**: {spray_master['member'].display_name} ({body_percentage:.1f}% body shots) - Consistent aim!",
                    spray_master['member'].id)

        # Damage vs Score efficiency
        for p in player_stats:
            if p['damage_made'] > 0 and p['score'] > 0:
                damage_per_score = p['damage_made'] / p['score']
                if damage_per_score > 12:  # High damage per score point
                    add(candidates, 38, 'dmg_per_score',
                        f"💥 **DAMAGE EFFICIENT**: {p['member'].display_name} (High damage-to-score ratio) - Pure DPS!",
                        p['member'].id)
                    break

        # The Clutch Factor (low assists but high kills - potential clutch player)
        for p in player_stats:
            if p['kills'] >= 15 and p['assists'] <= 5 and p['kills'] > p['assists'] * 2:
                add(candidates, 46, 'lone_wolf',
                    f"🎭 **LONE WOLF**: {p['member'].display_name} ({p['kills']} kills, {p['assists']} assists) - Solo carry!",
                    p['member'].id)
                break

        # Role-based callouts
        duelist_agents = ['Jett', 'Reyna', 'Phoenix', 'Raze', 'Yoru', 'Neon', 'Iso']
        duelists = [p for p in player_stats if p['agent'] in duelist_agents]
        if duelists:
            top_duelist = max(duelists, key=lambda x: x['kills'])
            if top_duelist['kills'] >= 20:
                add(candidates, 44, 'role_duelist',
                    f"⚔️ **DUELIST DIFF**: {top_duelist['member'].display_name} ({top_duelist['agent']}) - Entry fragging king!",
                    top_duelist['member'].id)

        controller_agents = ['Brimstone', 'Omen', 'Viper', 'Astra', 'Harbor', 'Clove']
        controllers = [p for p in player_stats if p['agent'] in controller_agents]
        if controllers:
            top_controller = max(controllers, key=lambda x: x['assists'])
            if top_controller['assists'] >= 12:
                add(candidates, 44, 'role_controller',
                    f"🧠 **BIG BRAIN**: {top_controller['member'].display_name} ({top_controller['agent']}) - Tactical genius!",
                    top_controller['member'].id)

        sentinel_agents = ['Killjoy', 'Cypher', 'Sage', 'Chamber', 'Deadlock', 'Vyse']
        sentinels = [p for p in player_stats if p['agent'] in sentinel_agents]
        if sentinels:
            top_sentinel = max(sentinels, key=lambda x: x['acs'])
            if top_sentinel['acs'] >= 250:
                add(candidates, 42, 'role_sentinel',
                    f"🔒 **SITE ANCHOR**: {top_sentinel['member'].display_name} ({top_sentinel['agent']}) - Holding it down!",
                    top_sentinel['member'].id)

        # The Balanced Player (good at everything)
        for p in player_stats:
            if (p['kills'] >= 15 and p['assists'] >= 8 and p['deaths'] <= 15 and
                    p['damage_made'] >= 2500):
                add(candidates, 47, 'complete',
                    f"⚖️ **COMPLETE PLAYER**: {p['member'].display_name} - Excels in all areas!",
                    p['member'].id)
                break

        # The Damage Dealer with Low Impact (high damage, low kills)
        for p in player_stats:
            if p['damage_made'] >= 3000 and p['kills'] <= 12:
                add(candidates, 40, 'dmg_low_kills',
                    f"💢 **DAMAGE DEALER**: {p['member'].display_name} ({p['damage_made']:,} damage, {p['kills']} kills) - Setting up teammates!",
                    p['member'].id)
                break

        # The Finisher (low damage but high kills - good at finishing)
        for p in player_stats:
            if p['kills'] >= 18 and p['damage_made'] <= 2500:
                add(candidates, 39, 'finisher',
                    f"🎯 **THE FINISHER**: {p['member'].display_name} - Efficient eliminations!",
                    p['member'].id)
                break

    def _add_team_fact_candidates(self, candidates: List[Dict[str, Any]],
                                  player_stats: List[Dict], match_data: dict) -> None:
        """Low-priority team-wide fun facts; two are sampled in as filler when
        nothing more interesting claims the slots."""
        total_team_damage = sum(p['damage_made'] for p in player_stats)
        total_team_kills = sum(p['kills'] for p in player_stats)
        total_team_deaths = sum(p['deaths'] for p in player_stats)
        total_team_assists = sum(p['assists'] for p in player_stats)
        total_team_headshots = sum(p['headshots'] for p in player_stats)
        total_team_score = sum(p['score'] for p in player_stats)
        total_shots = sum(p['headshots'] + p['bodyshots'] + p['legshots'] for p in player_stats)

        fun_facts = [
            f"💥 **Team Devastation**: {total_team_damage:,} total damage dealt!",
            f"⚔️ **Combined Scoreline**: {total_team_kills}/{total_team_deaths} K/D",
            f"🦸 **Agent Squad**: {', '.join(set(p['agent'] for p in player_stats))}"
        ]

        team_kda = (total_team_kills + total_team_assists) / max(total_team_deaths, 1)
        if team_kda >= 2.0:
            fun_facts.append(f"👑 **Team KDA**: {team_kda:.2f} - Dominant performance!")
        elif team_kda >= 1.5:
            fun_facts.append(f"💪 **Team KDA**: {team_kda:.2f} - Solid teamwork!")
        else:
            fun_facts.append(f"⚔️ **Team KDA**: {team_kda:.2f} - Hard fought!")

        if total_shots > 0:
            team_hs_rate = (total_team_headshots / total_shots) * 100
            if team_hs_rate >= 25:
                team_accuracy_type = "🎯 **LASER PRECISION**"
            elif team_hs_rate >= 20:
                team_accuracy_type = "🔥 **Sharp Shooting**"
            elif team_hs_rate >= 15:
                team_accuracy_type = "💪 **Decent Aim**"
            else:
                team_accuracy_type = "🎲 **Spray & Pray**"
            fun_facts.append(f"{team_accuracy_type}: {team_hs_rate:.1f}% headshot rate")

        avg_damage = total_team_damage / len(player_stats)
        if avg_damage >= 3500:
            fun_facts.append("💀 **DAMAGE GODS**: Everyone hitting hard!")
        elif avg_damage >= 2500:
            fun_facts.append("💥 **Balanced Attack**: Even damage spread!")

        rounds_played = match_data.get('metadata', {}).get('rounds_played', 0) \
            or len(match_data.get('rounds', []))
        avg_acs = (total_team_score / len(player_stats) / rounds_played) if rounds_played else 0
        if avg_acs >= 250:
            fun_facts.append("🌟 **ALL-STAR LINEUP**: High scoring across the board!")
        elif avg_acs >= 200:
            fun_facts.append("⭐ **Solid Squad**: Consistent performance!")

        kill_spread = max(p['kills'] for p in player_stats) - min(p['kills'] for p in player_stats)
        if kill_spread <= 5:
            fun_facts.append("🤝 **TEAM EFFORT**: Kills spread evenly!")
        elif kill_spread >= 15:
            fun_facts.append("🎭 **CARRY MODE**: Someone's doing the heavy lifting!")

        total_team_damage_taken = sum(p['damage_received'] for p in player_stats)
        if total_team_damage_taken > 20000:
            fun_facts.append("🛡️ **BULLET SPONGES**: Tank squad activated!")

        if total_team_damage > 15000:
            fun_facts.append("🔥 **INTENSITY**: OFF THE CHARTS!")
        elif total_team_damage > 10000:
            fun_facts.append("⚡ **INTENSITY**: High-octane match!")

        rounds_played = match_data.get('metadata', {}).get('rounds_played', 0)
        if rounds_played > 0:
            avg_kills_per_round = total_team_kills / rounds_played
            if avg_kills_per_round >= 3.0:
                fun_facts.append(f"🔥 **ROUND DOMINATION**: {avg_kills_per_round:.1f} kills/round!")
            elif avg_kills_per_round >= 2.0:
                fun_facts.append(f"💪 **STEADY PRESSURE**: {avg_kills_per_round:.1f} kills/round")

        if total_team_deaths <= 60:
            fun_facts.append("💰 **ECONOMY KINGS**: Minimal losses!")
        elif total_team_deaths >= 100:
            fun_facts.append("💸 **HIGH RISK, HIGH REWARD**: Going for broke!")

        for idx, fact in enumerate(random.sample(fun_facts, min(2, len(fun_facts)))):
            self._add_candidate(candidates, 22 - idx * 2, f'fun_fact_{idx}', fact)

    def _add_advanced_candidates(self, candidates: List[Dict[str, Any]], match_data: dict,
                                 discord_members: List[Dict],
                                 card: Optional[MatchCard] = None) -> None:
        """Candidates from the full per-player round analysis (clutches, entry
        duels, KAST, pistols, weapons, spike plays, economy, behavior)."""
        add = self._add_candidate

        rows = []
        for dm in discord_members:
            member = dm['member']
            puuid = dm.get('account', {}).get('puuid') or dm['player_data'].get('puuid')
            if not puuid:
                continue
            try:
                row = valorant_client.build_match_stats_row(match_data, puuid)
            except Exception as e:
                log_error("computing advanced match stats", e)
                row = None
            if row and (row.get('extra') or {}).get('analysis_valid'):
                if card:        # its clutches and the match page's have to be the same
                    row = {**row, 'clutches_won': Counter(
                        f"1v{s.size}" for s in card.facts.stands
                        if s.won and card.puuids[s.player] == puuid)}
                rows.append((member, row))

        if not rows:
            return

        # Clutches: each member's biggest clutch win (near-misses aren't a
        # highlight - nobody wants to be reminded they choked the 1v3)
        clutch_scores = {'1v1': 55, '1v2': 75, '1v3': 88, '1v4': 93, '1v5': 97}
        for member, row in rows:
            clutches_won = row.get('clutches_won') or {}
            for key in ('1v5', '1v4', '1v3', '1v2', '1v1'):
                won = clutches_won.get(key, 0)
                if won:
                    times = f" {won} times" if won > 1 else ""
                    add(candidates, clutch_scores[key], f'clutch:{member.id}',
                        f"🧊 **CLUTCH MASTER**: {member.display_name} won a {key} clutch{times}!",
                        member.id)
                    break

        # Entry duels: first bloods and first deaths
        entry_king = max(rows, key=lambda mr: mr[1].get('first_bloods', 0) or 0)
        first_bloods = entry_king[1].get('first_bloods', 0) or 0
        if first_bloods >= 4:
            add(candidates, min(70, 45 + 4 * first_bloods), 'first_bloods',
                f"⚔️ **OPENING DUELIST**: {entry_king[0].display_name} drew first blood {first_bloods} times!",
                entry_king[0].id)

        first_to_fall = max(rows, key=lambda mr: mr[1].get('first_deaths', 0) or 0)
        first_deaths = first_to_fall[1].get('first_deaths', 0) or 0
        if first_deaths >= 6:
            add(candidates, 54, 'first_deaths',
                f"🪦 **FIRST TO FALL**: {first_to_fall[0].display_name} died first {first_deaths} times... someone has to go in",
                first_to_fall[0].id)

        # KAST: most (and least) useful round-over-round
        rounds_played = rows[0][1].get('rounds_played', 0) or 0
        if rounds_played >= 12:
            kast_sorted = sorted(rows, key=lambda mr: mr[1].get('kast_rounds', 0) or 0, reverse=True)
            top_member, top_row = kast_sorted[0]
            top_kast = ((top_row.get('kast_rounds', 0) or 0) / rounds_played) * 100
            if top_kast >= 75:
                add(candidates, 50, 'kast_high',
                    f"🤝 **MOST VALUABLE TEAMMATE**: {top_member.display_name} contributed in {top_kast:.0f}% of rounds (KAST)",
                    top_member.id)
            if len(kast_sorted) >= 2:
                low_member, low_row = kast_sorted[-1]
                low_kast = ((low_row.get('kast_rounds', 0) or 0) / rounds_played) * 100
                if low_kast < 45:
                    add(candidates, 52, 'kast_low',
                        f"👻 **SPECTATOR MODE**: {low_member.display_name} impacted only {low_kast:.0f}% of rounds",
                        low_member.id)

        # Pistol rounds (team-wide, same for everyone in the stack)
        pistols_played = rows[0][1].get('pistol_rounds_played', 0) or 0
        pistols_won = rows[0][1].get('pistol_rounds_won', 0) or 0
        if pistols_played == 2:
            if pistols_won == 2:
                add(candidates, 58, 'pistols', "🔫 **PISTOL SWEEP**: Won both pistol rounds!")
            elif pistols_won == 0:
                add(candidates, 50, 'pistols', "💸 **PISTOL PROBLEMS**: Lost both pistol rounds 😬")

        # Eco round wins
        eco_hero = max(rows, key=lambda mr: mr[1].get('eco_rounds_won', 0) or 0)
        eco_wins = eco_hero[1].get('eco_rounds_won', 0) or 0
        if eco_wins >= 2:
            add(candidates, 52, 'eco',
                f"🥄 **BUDGET WARRIOR**: {eco_hero[0].display_name} won {eco_wins} rounds on eco buys",
                eco_hero[0].id)

        # Weapon personality. Knife kills stay per-member because they're rare
        # enough that everyone who lands one has earned the callout; every other
        # weapon is table-driven off WEAPON_HIGHLIGHTS and awarded to the squad's
        # leader for that gun.
        weapon_tallies = []
        for member, row in rows:
            weapon_kills = {str(k).lower(): v for k, v in (row.get('weapon_kills') or {}).items()}
            weapon_tallies.append((member, weapon_kills))

            knife_kills = sum(v for k, v in weapon_kills.items() if 'melee' in k or 'knife' in k)
            if knife_kills:
                plural = 's' if knife_kills > 1 else ''
                # Knife kills are rare and always worth showing - score them up
                # there with aces/ninja defuses, and reward stacking them.
                add(candidates, min(96, 90 + 2 * knife_kills), f'knife:{member.id}',
                    f"🗡️ **EZIO AUDITORE**: {member.display_name} got {knife_kills} knife kill{plural}!",
                    member.id)

        for category, weapons, min_kills, score, template in self.WEAPON_HIGHLIGHTS:
            leader, kills = max(
                ((member, sum(wk.get(w, 0) for w in weapons)) for member, wk in weapon_tallies),
                key=lambda mk: mk[1])
            if kills >= min_kills:
                add(candidates, score, category,
                    template.format(name=leader.display_name, kills=kills),
                    leader.id)

        # Spike plays
        for member, row in rows:
            extra = row.get('extra') or {}
            ninja_defuses = extra.get('ninja_defuses', 0) or 0
            if ninja_defuses:
                add(candidates, 94, f'ninja:{member.id}',
                    f"🥷 **NINJA DEFUSE**: {member.display_name} defused with enemies still alive!",
                    member.id)

        plant_leader = max(rows, key=lambda mr: (mr[1].get('extra') or {}).get('plants', 0) or 0)
        plants = (plant_leader[1].get('extra') or {}).get('plants', 0) or 0
        if plants >= 3:
            add(candidates, min(55, 44 + plants), 'plants',
                f"💣 **DEMOLITION CREW**: {plant_leader[0].display_name} planted the spike {plants} times",
                plant_leader[0].id)

        defuse_leader = max(rows, key=lambda mr: (mr[1].get('extra') or {}).get('defuses', 0) or 0)
        defuses = (defuse_leader[1].get('extra') or {}).get('defuses', 0) or 0
        if defuses >= 2:
            add(candidates, 50, 'defuses',
                f"✂️ **WIRE CUTTER**: {defuse_leader[0].display_name} defused {defuses} spikes",
                defuse_leader[0].id)

        # Behavior roasts
        for member, row in rows:
            extra = row.get('extra') or {}
            friendly_fire = extra.get('friendly_fire_damage', 0) or 0
            if friendly_fire >= 100:
                add(candidates, 72, f'friendly_fire:{member.id}',
                    f"🤡 **FRIENDLY FIRE**: {member.display_name} dealt {friendly_fire:.0f} damage to their OWN team",
                    member.id)
            afk_rounds = extra.get('afk_rounds', 0) or 0
            if afk_rounds >= 2:
                add(candidates, 68, f'afk:{member.id}',
                    f"😴 **AFK MOMENT**: {member.display_name} sat out {afk_rounds:.0f} rounds",
                    member.id)

        # Record book: fastest kill and longest-range kill in the squad
        fastest = None
        for member, row in rows:
            fastest_kill_ms = (row.get('extra') or {}).get('fastest_kill_ms', 0) or 0
            if fastest_kill_ms > 0 and (fastest is None or fastest_kill_ms < fastest[1]):
                fastest = (member, fastest_kill_ms)
        if fastest and fastest[1] <= 5000:
            add(candidates, 55, 'fastest_kill',
                f"⚡ **INSTANT AGGRESSION**: {fastest[0].display_name}'s fastest kill came {fastest[1] / 1000:.1f}s into a round",
                fastest[0].id)

        long_shot = max(rows, key=lambda mr: (mr[1].get('extra') or {}).get('longest_kill_distance', 0) or 0)
        distance = (long_shot[1].get('extra') or {}).get('longest_kill_distance', 0) or 0
        if distance >= 4000:  # game units; ~100 units per meter
            add(candidates, 54 if distance >= 4500 else 50, 'long_range',
                f"📏 **LONG RANGE**: {long_shot[0].display_name} landed a kill from ~{distance / 100:.0f}m away",
                long_shot[0].id)

        # Economy extremes
        pricey = max(rows, key=lambda mr: (mr[1].get('extra') or {}).get('most_expensive_death', 0) or 0)
        loadout_lost = (pricey[1].get('extra') or {}).get('most_expensive_death', 0) or 0
        if loadout_lost >= 5500:
            add(candidates, 48, 'expensive_death',
                f"💎 **MOST EXPENSIVE DEATH**: {pricey[0].display_name} donated a {loadout_lost:,}-credit loadout",
                pricey[0].id)

        spender = max(rows, key=lambda mr: (mr[1].get('extra') or {}).get('money_spent', 0) or 0)
        money_spent = (spender[1].get('extra') or {}).get('money_spent', 0) or 0
        if money_spent >= 25000:
            add(candidates, 30, 'spender',
                f"🤑 **BIG SPENDER**: {spender[0].display_name} burned through {money_spent:,} credits",
                spender[0].id)

        # Ability usage extremes (None means the API omitted ability data)
        ability_rows = [(m, r, (r.get('extra') or {}).get('ability_casts'))
                        for m, r in rows]
        ability_rows = [(m, r, c) for m, r, c in ability_rows if c is not None]
        if ability_rows:
            util_wizard = max(ability_rows, key=lambda mrc: mrc[2])
            if util_wizard[2] >= 50:
                add(candidates, 40, 'util_max',
                    f"🧙 **UTILITY WIZARD**: {util_wizard[0].display_name} threw out {util_wizard[2]} abilities",
                    util_wizard[0].id)
            util_minimalist = min(ability_rows, key=lambda mrc: mrc[2])
            if util_minimalist[2] <= 8 and (util_minimalist[1].get('rounds_played', 0) or 0) >= 18:
                add(candidates, 46, 'util_min',
                    f"🔫 **AIM IS MY UTILITY**: {util_minimalist[0].display_name} cast only {util_minimalist[2]} abilities all match",
                    util_minimalist[0].id)

    def _add_match_flow_candidates(self, candidates: List[Dict[str, Any]], match_data: dict,
                                   discord_members: List[Dict]) -> None:
        """Match-level storylines: comebacks, throws, overtime, stomps and
        economy swing rounds."""
        add = self._add_candidate

        stack_team = None
        for dm in discord_members:
            team = (dm['player_data'].get('team') or '').lower()
            if team:
                stack_team = team
                break

        if stack_team:
            our_rounds = their_rounds = 0
            max_deficit = max_lead = 0
            for round_data in match_data.get('rounds', []):
                winner = (round_data.get('winning_team') or '').lower()
                if not winner:
                    continue
                if winner == stack_team:
                    our_rounds += 1
                else:
                    their_rounds += 1
                max_deficit = max(max_deficit, their_rounds - our_rounds)
                max_lead = max(max_lead, our_rounds - their_rounds)

            teams = match_data.get('teams', {})
            team_won = teams.get(stack_team, {}).get('has_won', False)

            if team_won and max_deficit >= 4:
                add(candidates, 86, 'comeback',
                    f"🔥 **COMEBACK KINGS**: Won after trailing by {max_deficit} rounds!")
            elif not team_won and max_lead >= 4:
                add(candidates, 80, 'comeback',
                    f"📉 **THE THROW**: Lost after leading by {max_lead} rounds 💀")

            if our_rounds >= 12 and their_rounds >= 12:
                add(candidates, 70, 'overtime',
                    f"⏱️ **OVERTIME THRILLER**: This one went the distance at {our_rounds}-{their_rounds}!")
            elif team_won and our_rounds >= 13 and their_rounds <= 3:
                add(candidates, 60, 'stomp',
                    f"🧹 **CLEAN SWEEP**: {our_rounds}-{their_rounds} stomp!")

        # Swing round analysis (lower-economy team stealing rounds)
        swing_rounds = self._identify_swing_rounds(match_data)
        if swing_rounds and stack_team:
            stack_swing = None
            enemy_swing = None
            for sr in swing_rounds:
                if sr['winner'] == stack_team:
                    if not stack_swing or sr['diff'] > stack_swing['diff']:
                        stack_swing = sr
                else:
                    if not enemy_swing or sr['diff'] > enemy_swing['diff']:
                        enemy_swing = sr

            if stack_swing:
                add(candidates, 62, 'swing',
                    f"💸 **ROBBERY**: We robbed Round {stack_swing['round']} despite a {stack_swing['diff']:,} credit disadvantage!")
            if enemy_swing:
                add(candidates, 56, 'enemy_swing',
                    f"😱 **ROBBED**: Opponents robbed Round {enemy_swing['round']} despite a {enemy_swing['diff']:,} credit disadvantage!")

    def _identify_swing_rounds(self, match_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Identify rounds where the lower economy team won."""
        swing_rounds = []
        for idx, round_data in enumerate(match_data.get('rounds', []), start=1):
            team_totals = {'red': 0, 'blue': 0}
            for ps in round_data.get('player_stats', []):
                team = (ps.get('team') or ps.get('player_team') or '').lower()
                if team in team_totals:
                    loadout = ps.get('economy', {}).get('loadout_value', 0)
                    team_totals[team] += loadout

            diff = abs(team_totals['red'] - team_totals['blue'])
            if diff >= 6000:
                winner = round_data.get('winning_team', '').lower()
                if not winner:
                    continue
                underdog = 'red' if team_totals['red'] < team_totals['blue'] else 'blue'
                if winner == underdog:
                    swing_rounds.append({'round': idx, 'diff': diff, 'winner': winner})

        swing_rounds.sort(key=lambda r: r['diff'], reverse=True)
        return swing_rounds
    
    async def _update_stack_activity(self, guild: discord.Guild, discord_members_in_match: List[Dict], match_data: Dict[str, Any]) -> None:
        """Update stack activity tracking when matches are found"""
        # Get match timestamp
        started_at = match_data.get('metadata', {}).get('game_start', '')
        match_timestamp = parse_henrik_timestamp(started_at)
        if match_timestamp is None:
            match_timestamp = datetime.now(timezone.utc)
        
        # Find which channels have these members in their stacks
        for channel, _context, all_stack_users in self._iter_active_stacks(guild):
            # Check if any of the match participants are in this channel's stack
            stack_members_in_match = []
            for dm in discord_members_in_match:
                if dm['member'] in all_stack_users:
                    stack_members_in_match.append(dm['member'])

            # If stack members were in this match, update activity
            if len(stack_members_in_match) >= self.MIN_DISCORD_MEMBERS:
                self.stack_last_activity[channel.id] = match_timestamp
                self.stack_has_played[channel.id] = True
                self._state_dirty = True
                logging.info(f"Updated activity for stack in channel {channel.id} - {len(stack_members_in_match)} members played")
    
    async def _check_inactive_stacks(self) -> None:
        """Discard tracking metadata only for queues users have emptied.

        Open sessions and their queues have no age or presence expiry. Only
        explicit session/party commands may end them or clear their members.
        """
        for channel_id, context in list(context_manager.contexts.items()):
            if context.bot_soloq_user_set or context.bot_fullstack_user_set:
                continue
            if channel_id in self.stack_has_played or channel_id in self.stack_last_activity:
                self.reset_stack_tracking(channel_id)

    @staticmethod
    def _stack_started_at(context) -> Optional[datetime]:
        """When /st started the stack, unchanged by later refresh reposts."""
        message_id = getattr(context, 'party_started_message_id', None)
        if not isinstance(message_id, int):
            message_id = getattr(context, 'current_st_message_id', None)
        if not message_id:
            return None
        try:
            return discord.utils.snowflake_time(int(message_id))
        except (TypeError, ValueError):
            return None

    def _anyone_playing(self, stack_users) -> bool:
        return any(
            valorant_client.is_playing_valorant(user)
            for user in stack_users
            if not getattr(user, 'bot', False)
        )

    def reset_stack_tracking(self, channel_id: int) -> None:
        """Forget a channel's per-session tracking state, in memory and in the
        database.

        Called when a new session starts and when a stack ends or empties.
        Activity from an earlier session must never carry over: a leftover
        ``has_played``/``last_activity`` from last night made the inactivity
        fallback end a brand-new /st 44 seconds after it was posted.
        """
        self.stack_last_activity.pop(channel_id, None)
        self.stack_has_played.pop(channel_id, None)
        self._stack_states_to_delete.add(channel_id)
        self._state_dirty = True

    def is_stack_in_progress(self, channel_id: int, stack_users) -> bool:
        """Whether a queued stack is actually mid-session (worth not restarting).

        True while someone queued has Valorant open, or a game was detected
        within RESTART_ACTIVITY_WINDOW_HOURS (covers the gap between games and hidden
        presence). A stack that is only gathering, or was abandoned without
        playing, is not in progress - a restart restores its saved queue.
        """
        if not stack_users:
            return False
        if self._anyone_playing(stack_users):
            return True
        last_activity = self.stack_last_activity.get(channel_id)
        if last_activity is None:
            return False
        return (datetime.now(timezone.utc) - last_activity) <= timedelta(
            hours=self.RESTART_ACTIVITY_WINDOW_HOURS)

    async def manual_check_recent_match(self, guild: discord.Guild, member: discord.Member = None, force_fresh: bool = False) -> Optional[Recap]:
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
                        discord_members_in_match = await self._find_discord_members_in_match(guild, match)

                        if len(discord_members_in_match) >= 1:
                            recap = await self._build_recap(match, discord_members_in_match)
                            # Add manual check indicator
                            recap.embed.set_footer(
                                text=f"🔍 Manual match lookup ({'cached' if was_stored else 'fresh'})"
                                     " • ShootyBot")
                            return recap

            except Exception as e:
                log_error(f"in manual check for {member.display_name}", e)

        return None

    async def _load_state_from_database(self) -> None:
        """Load match tracker state from database on startup"""
        try:
            # Load tracked members for all servers
            for guild in self.bot.guilds:
                tracked_users = database_manager.get_all_tracked_users(guild.id)
                for user_id, tracking_data in tracked_users.items():
                    # Convert stored datetime strings back to datetime objects
                    if 'last_checked' in tracking_data and tracking_data['last_checked']:
                        try:
                            tracking_data['last_checked'] = datetime.fromisoformat(tracking_data['last_checked'])
                        except (ValueError, TypeError):
                            tracking_data['last_checked'] = datetime.now(timezone.utc)
                    
                    self.tracked_members[user_id] = tracking_data
            
            # Load stack states. Only a stack that is live again after the
            # restart (rebuilt from its session message's reactions) can still
            # own its activity; any other row is from a finished session and
            # would otherwise be applied to the channel's next /st.
            stack_states = database_manager.get_all_stack_states()
            for channel_id, state_data in stack_states.items():
                context = context_manager.contexts.get(channel_id)
                if context is None or not (context.bot_soloq_user_set or context.bot_fullstack_user_set):
                    self._stack_states_to_delete.add(channel_id)
                    self._state_dirty = True
                    continue
                self.stack_has_played[channel_id] = state_data['has_played']
                if state_data['last_activity']:
                    self.stack_last_activity[channel_id] = state_data['last_activity']
            
            logging.info(f"Loaded match tracker state: {len(self.tracked_members)} tracked users, {len(self.stack_has_played)} stack states")
            
        except Exception as e:
            log_error("loading match tracker state from database", e)
    
    async def _save_state_to_database(self, force: bool = False) -> None:
        """Save match tracker state to database when it has changed.

        The poll loop calls this every cycle, but writes only happen after a
        real state change (new match id, stack activity, explicit reset) — an idle
        cycle costs zero SQLite writes, which matters on the Pi's SD card.
        ``force=True`` (shutdown path) writes unconditionally.
        """
        if not (self._state_dirty or force):
            return
        try:
            # Save tracked members by server
            servers_processed = set()
            for guild in self.bot.guilds:
                server_id = guild.id
                if server_id in servers_processed:
                    continue
                servers_processed.add(server_id)
                
                # Collect tracking data for users in this server
                for user_id, tracking_data in self.tracked_members.items():
                    # Check if user is in this guild
                    member = guild.get_member(user_id)
                    if member:
                        # Convert datetime objects to strings for JSON storage
                        tracking_data_copy = tracking_data.copy()
                        if 'last_checked' in tracking_data_copy and isinstance(tracking_data_copy['last_checked'], datetime):
                            tracking_data_copy['last_checked'] = tracking_data_copy['last_checked'].isoformat()
                        
                        database_manager.save_match_tracker_state(user_id, server_id, tracking_data_copy)
            
            # Drop rows for stacks that ended/reset (unless re-created since)
            for channel_id in list(self._stack_states_to_delete):
                if channel_id not in self.stack_has_played:
                    database_manager.remove_stack_state(channel_id)
                self._stack_states_to_delete.discard(channel_id)

            # Save stack states
            for channel_id, has_played in self.stack_has_played.items():
                last_activity = self.stack_last_activity.get(channel_id)
                # Get participant count from an already-loaded context; don't
                # instantiate one (plus a DB read) just to report a count
                context = context_manager.contexts.get(channel_id)
                if context is not None:
                    participant_count = len(context.bot_soloq_user_set.union(context.bot_fullstack_user_set))
                else:
                    participant_count = 0
                
                database_manager.save_stack_state(
                    channel_id=channel_id,
                    has_played=has_played,
                    last_activity=last_activity,
                    participant_count=participant_count
                )
            
            self._state_dirty = False

            # Clean up old state data (older than 30 days), at most once a day
            # instead of running a DELETE scan every poll cycle
            now = datetime.now(timezone.utc)
            if (self._last_state_cleanup is None
                    or (now - self._last_state_cleanup) > timedelta(hours=self.STATE_CLEANUP_INTERVAL_HOURS)):
                self._last_state_cleanup = now
                database_manager.cleanup_old_tracker_state(days=30)

        except Exception as e:
            log_error("saving match tracker state to database", e)
    
    def get_persistence_stats(self) -> Dict[str, int]:
        """Get statistics about persisted state"""
        try:
            stats = database_manager.get_database_stats()
            return {
                'tracked_users_persisted': stats.get('match_tracker_state', 0),
                'stack_states_persisted': stats.get('stack_state', 0),
                'tracked_users_memory': len(self.tracked_members),
                'stack_states_memory': len(self.stack_has_played)
            }
        except Exception as e:
            log_error("getting persistence stats", e)
            return {}

# Global match tracker instance
match_tracker = None

def get_match_tracker(bot: discord.Client) -> MatchTracker:
    """Get or create the global match tracker instance"""
    global match_tracker
    if match_tracker is None:
        match_tracker = MatchTracker(bot)
    return match_tracker
