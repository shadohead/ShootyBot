import asyncio
import logging
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List, Tuple
import discord
from data_manager import data_manager
from config import HENRIK_API_KEY, VALORANT_REGION, HENRIK_REQUESTS_PER_MINUTE, TRENDS_SYNC_INTERVAL_HOURS
from utils import log_error, parse_henrik_timestamp
from api_clients import BaseAPIClient, RateLimitInfo, APIResponse
from database import database_manager
from trends import ANALYSIS_VERSION, ROUND_MODES, normalize_mode, parse_started_at

# Henrik/Valorant competitive tier numbers -> human readable names.
# Tiers 1 and 2 are unused by Riot. 0 == Unrated.
RANK_TIERS = {
    0: "Unrated",
    3: "Iron 1", 4: "Iron 2", 5: "Iron 3",
    6: "Bronze 1", 7: "Bronze 2", 8: "Bronze 3",
    9: "Silver 1", 10: "Silver 2", 11: "Silver 3",
    12: "Gold 1", 13: "Gold 2", 14: "Gold 3",
    15: "Platinum 1", 16: "Platinum 2", 17: "Platinum 3",
    18: "Diamond 1", 19: "Diamond 2", 20: "Diamond 3",
    21: "Ascendant 1", 22: "Ascendant 2", 23: "Ascendant 3",
    24: "Immortal 1", 25: "Immortal 2", 26: "Immortal 3",
    27: "Radiant",
}

# Emoji flair per rank family (matched on the patched tier name).
RANK_EMOJIS = {
    "Unrated": "❔", "Iron": "🟤", "Bronze": "🥉", "Silver": "⚪",
    "Gold": "🥇", "Platinum": "💧", "Diamond": "💎", "Ascendant": "🟢",
    "Immortal": "🔴", "Radiant": "✨",
}


def tier_name(currenttier: Any) -> str:
    """Resolve a numeric competitive tier to its patched name."""
    try:
        return RANK_TIERS.get(int(currenttier), "Unrated")
    except (TypeError, ValueError):
        return "Unrated"


def rank_emoji(patched_tier: Optional[str]) -> str:
    """Get an emoji for a patched tier name (e.g. 'Diamond 1' -> 💎)."""
    if not patched_tier:
        return "❔"
    family = patched_tier.split(" ")[0]
    return RANK_EMOJIS.get(family, "🎖️")


def get_player_rank(player_data: Dict[str, Any]) -> Optional[str]:
    """Extract a patched rank name from a match player object.

    Henrik match data exposes ``currenttier`` (int) and sometimes
    ``currenttier_patched`` (str). Prefer the patched string, fall back to the
    numeric mapping.
    """
    patched = player_data.get('currenttier_patched')
    if patched:
        return patched
    currenttier = player_data.get('currenttier')
    if currenttier is not None:
        return tier_name(currenttier)
    return None


class ValorantClient(BaseAPIClient):
    """Client for interacting with Henrik's Valorant API.

    Endpoint paths carry an explicit version prefix (v1/v2/v3) against a single
    base URL, so concurrent requests to different API versions are safe — the
    base URL is never mutated. Wherever a PUUID is known, the by-puuid endpoint
    variants are used: they skip Henrik's internal Riot-ID resolution and keep
    working when players rename.
    """

    # v3 matchlist endpoints return full match details and cap size at 10
    MATCH_LIST_MAX_SIZE = 10
    # Bound how many single-match detail fetches one stats call may trigger
    MAX_DETAIL_FETCHES = 10
    # If at least this many matches are missing, bulk-fetch via the matchlist
    # endpoint (1 request for up to 10 matches) instead of per-match requests
    BULK_FETCH_THRESHOLD = 3

    def __init__(self):
        # Henrik API rate limits per key tier: Basic = 30 req/min, Advanced = 90
        # (configure HENRIK_REQUESTS_PER_MINUTE to match your key)
        rate_limit = RateLimitInfo(
            requests_per_second=2.0,
            requests_per_minute=HENRIK_REQUESTS_PER_MINUTE,
            requests_per_hour=HENRIK_REQUESTS_PER_MINUTE * 60,
            burst_limit=5
        )

        super().__init__(
            base_url="https://api.henrikdev.xyz/valorant",
            api_key=HENRIK_API_KEY,
            rate_limit=rate_limit,
            timeout=30
        )

        self.region = VALORANT_REGION

        # Stat-trend sync bookkeeping (see sync_light_matches)
        self._light_sync_at: Dict[str, float] = {}
        self._light_reconcile_at: Dict[str, float] = {}
        self._light_sync_locks: Dict[str, asyncio.Lock] = {}
        self._rich_backfill_task: Optional[asyncio.Task] = None
        self._rich_backfill_failed: set = set()

        if HENRIK_API_KEY:
            logging.info(f"Using Henrik API with key ({HENRIK_REQUESTS_PER_MINUTE} req/min, region {self.region})")
        else:
            logging.info("Using Henrik API without key - most endpoints now require one")
    
    @property
    def headers(self) -> Dict[str, str]:
        """Get current headers for backward compatibility with tests."""
        return self._get_default_headers()
    
    def _get_auth_headers(self) -> Dict[str, str]:
        """Get authentication headers for Henrik API."""
        if self.api_key:
            return {'Authorization': self.api_key}
        return {}
    
    async def health_check(self) -> bool:
        """Check if the Henrik API is healthy."""
        try:
            response = await self.get(f'v1/status/{self.region}', use_cache=False, cache_ttl=0)
            if response.success:
                return True
        except Exception:
            pass
        # If the status endpoint is unavailable, try a basic query
        try:
            response = await self.get('v1/account/test/0000', use_cache=False, cache_ttl=0)
            # Even 404 means API is responding
            return response.status_code in [200, 404]
        except Exception:
            return False
    
    async def get_account_info(self, username: str, tag: str) -> Optional[Dict[str, Any]]:
        """Get account information by username and tag"""
        try:
            # Check database storage first
            stored_account = database_manager.get_stored_account(username=username, tag=tag)
            if stored_account:
                logging.debug(f"Using stored account info for {username}#{tag}")
                return stored_account
            
            response = await self.get(f'v1/account/{username}/{tag}', cache_ttl=300)
            
            if response.success:
                account_data = self._unwrap(response)
                
                # Store the account data permanently
                database_manager.store_account(account_data, username=username, tag=tag)
                
                return account_data
            elif response.status_code == 401:
                log_error("Henrik API authentication", Exception("API key needed"))
                return None
            elif response.status_code == 404:
                logging.warning(f"Valorant account not found: {username}#{tag}")
                return None
            else:
                log_error("Valorant API request", Exception(f"Status {response.status_code}"))
                return None
                
        except Exception as e:
            log_error("fetching Valorant account info", e)
            return None
    
    async def link_account(self, discord_id: int, username: str, tag: str) -> Dict[str, Any]:
        """Link a Discord user to a Valorant account"""
        # Remove # if user included it
        if tag.startswith('#'):
            tag = tag[1:]
        
        # Get account info from API
        account_info = await self.get_account_info(username, tag)
        
        if not account_info:
            return {
                'success': False,
                'error': 'Henrik API now requires authentication. Please get an API key from https://docs.henrikdev.xyz and add it to your .env file as HENRIK_API_KEY=your_key_here'
            }
        
        # Extract relevant data
        puuid = account_info.get('puuid')
        name = account_info.get('name', username)
        actual_tag = account_info.get('tag', tag)
        
        if not puuid:
            return {
                'success': False,
                'error': 'Invalid account data from API'
            }
        
        # Save to data manager
        user_data = data_manager.get_user(discord_id)
        user_data.link_valorant_account(name, actual_tag, puuid)
        data_manager.save_user(discord_id)
        
        return {
            'success': True,
            'username': name,
            'tag': actual_tag,
            'puuid': puuid,
            'card': account_info.get('card', {})
        }
    
    async def unlink_account(self, discord_id: int) -> bool:
        """Unlink a Discord user's Valorant account"""
        try:
            user_data = data_manager.get_user(discord_id)

            # Remove all linked accounts from the database
            for account in user_data.get_all_accounts():
                database_manager.remove_valorant_account(
                    discord_id,
                    account.get("username"),
                    account.get("tag"),
                )

            # Clear cached compatibility fields
            user_data.valorant_username = None
            user_data.valorant_tag = None
            user_data.valorant_puuid = None

            data_manager.save_user(discord_id)
            return True
        except Exception as e:
            log_error(f"unlinking account for {discord_id}", e)
            return False
    
    def get_linked_account(self, discord_id: int) -> Optional[Dict[str, str]]:
        """Get primary linked Valorant account for a Discord user"""
        user_data = data_manager.get_user(discord_id)
        return user_data.get_primary_account()
    
    def get_all_linked_accounts(self, discord_id: int) -> List[Dict[str, str]]:
        """Get all linked Valorant accounts for a Discord user"""
        user_data = data_manager.get_user(discord_id)
        return user_data.get_all_accounts()
    
    def is_playing_valorant(self, member: discord.Member) -> bool:
        """Check if a Discord member is currently playing Valorant"""
        # Reaction users can be plain discord.User objects (no presence data)
        if not getattr(member, 'activities', None):
            return False
        
        for activity in member.activities:
            if isinstance(activity, discord.Game):
                if activity.name and 'valorant' in activity.name.lower():
                    return True
            elif isinstance(activity, discord.Activity):
                if activity.name and 'valorant' in activity.name.lower():
                    return True
        
        return False
    
    def get_playing_members(self, guild: discord.Guild) -> list:
        """Get list of members currently playing Valorant"""
        playing_members = []
        
        for member in guild.members:
            if self.is_playing_valorant(member):
                playing_members.append(member)
        
        return playing_members
    
    @staticmethod
    def _unwrap(response: APIResponse) -> Any:
        """Henrik API wraps payloads in a 'data' field."""
        if isinstance(response.data, dict) and 'data' in response.data:
            return response.data['data']
        return response.data

    @staticmethod
    def _usable_puuid(puuid: Optional[str]) -> Optional[str]:
        """Return the puuid unless it's a placeholder from /shootymanuallink."""
        if puuid and not str(puuid).startswith('manual_'):
            return puuid
        return None

    async def get_match_history(self, username: str, tag: str, size: int = 5, mode: str = None, force_refresh: bool = False) -> Optional[List[Dict[str, Any]]]:
        """Get full match details for a player's recent matches (heavy call).

        This hits the v3 matchlist endpoint which returns *complete* match
        objects (all players, all rounds, all kill events) fetched live from
        Riot — payloads are large. Prefer get_player_stats() for stats and
        get_stored_matches_light() / get_recent_competitive_updates() for
        polling; use this only when full match details are actually needed.

        Args:
            username: Valorant username
            tag: Valorant tag
            size: Number of matches to fetch (API max is 10)
            mode: Game mode filter (competitive, unrated, replication, etc.)
        """
        try:
            # First get the account to find PUUID for cache lookup
            account_info = await self.get_account_info(username, tag)
            if not account_info:
                return None

            puuid = account_info.get('puuid')
            if not puuid:
                return None

            size = min(size, self.MATCH_LIST_MAX_SIZE)

            # Check database storage first (unless forcing refresh)
            if not force_refresh:
                stored_data = database_manager.get_stored_player_stats(puuid, mode, size, max_age_minutes=10)
                if stored_data:
                    stats_data, match_history_data = stored_data
                    logging.debug(f"Using stored match history for {username}#{tag}")
                    return match_history_data

            params = {'size': size}
            if mode:
                # Henrik has accepted both names across versions; send both
                params['filter'] = mode
                params['mode'] = mode

            usable_puuid = self._usable_puuid(puuid)
            if usable_puuid:
                endpoint = f'v3/by-puuid/matches/{self.region}/{usable_puuid}'
            else:
                endpoint = f'v3/matches/{self.region}/{username}/{tag}'

            response = await self.get(endpoint, params=params, cache_ttl=180)

            if response.success:
                match_history = self._unwrap(response)

                # Calculate stats and store both together
                stats = self.calculate_player_stats(match_history, puuid, competitive_only=(mode == 'competitive'))
                database_manager.store_player_stats(puuid, mode, size, stats, match_history)

                return match_history
            else:
                log_error("fetching match history", Exception(f"Status {response.status_code}"))
                return None

        except Exception as e:
            log_error("fetching match history", e)
            return None

    async def get_stored_matches_light(self, username: str, tag: str, puuid: str = None,
                                       size: int = 20, mode: str = None,
                                       force_refresh: bool = False) -> Optional[List[Dict[str, Any]]]:
        """Get a lightweight match list from Henrik's stored-matches endpoint.

        Served from Henrik's database (no live Riot fetch): each entry has only
        match metadata, the requested player's own scoreboard line, and team
        scores — a tiny payload compared to full match details, and cheaper
        against the API quota. No round/kill-event data.

        Returns a normalized list (most recent first)::

            [{'match_id', 'started_at' (ISO str or None), 'map', 'mode',
              'stats' (player's own line), 'teams'}, ...]
        """
        try:
            usable_puuid = self._usable_puuid(puuid)
            if usable_puuid:
                endpoint = f'v1/by-puuid/stored-matches/{self.region}/{usable_puuid}'
            else:
                endpoint = f'v1/stored-matches/{self.region}/{username}/{tag}'

            params = {'size': size}
            if mode:
                params['mode'] = mode

            response = await self.get(
                endpoint, params=params,
                use_cache=not force_refresh,
                cache_ttl=60
            )
            if not response.success:
                logging.debug(f"stored-matches fetch failed for {username}#{tag}: {response.status_code}")
                return None

            entries = self._unwrap(response) or []
            normalized = []
            for entry in entries:
                meta = entry.get('meta', {}) or {}
                match_id = meta.get('id')
                if not match_id:
                    continue
                started = parse_henrik_timestamp(meta.get('started_at'))
                map_info = meta.get('map') or {}
                normalized.append({
                    'match_id': match_id,
                    'started_at': started.isoformat() if started else None,
                    'map': map_info.get('name') if isinstance(map_info, dict) else map_info,
                    'mode': (meta.get('mode') or '').lower() or None,
                    'stats': entry.get('stats', {}),
                    'teams': entry.get('teams', {}),
                })

            normalized.sort(key=lambda m: m['started_at'] or '', reverse=True)
            return normalized
        except Exception as e:
            log_error(f"fetching stored matches for {username}#{tag}", e)
            return None

    async def get_recent_competitive_updates(self, username: str, tag: str,
                                             puuid: str = None,
                                             force_refresh: bool = False) -> Optional[List[Dict[str, Any]]]:
        """Get the player's recent competitive updates (lightweight, live data).

        Uses the v1 mmr-history endpoint: a small payload listing recent
        competitive matches with match ids, timestamps and RR changes. This is
        the cheap way to detect "did this player finish a new comp match?" —
        the old approach pulled the full match details every poll.

        Returns a normalized list (most recent first)::

            [{'match_id', 'started_at' (datetime or None), 'rr_change',
              'rr', 'tier', 'tier_name'}, ...]

        ``rr``/``tier``/``tier_name`` are the player's standing *after* that
        match, so comparing a row's tier with the next (older) row's tier tells
        whether that specific game promoted them.
        """
        try:
            usable_puuid = self._usable_puuid(puuid)
            if usable_puuid:
                endpoint = f'v1/by-puuid/mmr-history/{self.region}/{usable_puuid}'
            else:
                endpoint = f'v1/mmr-history/{self.region}/{username}/{tag}'

            response = await self.get(endpoint, use_cache=not force_refresh, cache_ttl=60)
            if not response.success:
                logging.debug(f"mmr-history fetch failed for {username}#{tag}: {response.status_code}")
                return None

            entries = self._unwrap(response) or []
            normalized = []
            for entry in entries:
                match_id = entry.get('match_id')
                if not match_id:
                    continue
                started = None
                if entry.get('date_raw'):
                    started = parse_henrik_timestamp(entry.get('date_raw'))
                if started is None:
                    started = parse_henrik_timestamp(entry.get('date'))
                tier = entry.get('currenttier')
                normalized.append({
                    'match_id': match_id,
                    'started_at': started,
                    'rr_change': entry.get('mmr_change_to_last_game'),
                    # Post-game standing for this specific match (used for rank-up detection)
                    'rr': entry.get('ranking_in_tier'),
                    'tier': tier,
                    'tier_name': entry.get('currenttierpatched') or (
                        tier_name(tier) if tier is not None else None),
                })
            return normalized
        except Exception as e:
            log_error(f"fetching competitive updates for {username}#{tag}", e)
            return None

    async def get_match_details(self, match_id: str) -> Optional[Dict[str, Any]]:
        """Get full details for a single match, using the bounded SQLite cache.

        Cached matches need no API call; evicted matches are fetched again.
        Skips the in-memory response cache - payloads are large and the
        database is the cache.
        """
        if not match_id:
            return None
        try:
            stored = database_manager.get_stored_match(match_id)
            if stored:
                return stored

            response = await self.get(f'v2/match/{match_id}', use_cache=False)
            if not response.success:
                logging.warning(f"Match details fetch failed for {match_id}: {response.status_code}")
                return None

            match_data = self._unwrap(response)
            if match_data:
                database_manager.store_match(match_id, match_data)
            return match_data
        except Exception as e:
            log_error(f"fetching match details for {match_id}", e)
            return None

    async def get_mmr(self, username: str, tag: str, region: str = None,
                      force_refresh: bool = False, puuid: str = None) -> Optional[Dict[str, Any]]:
        """Fetch a player's current rank / RR info from Henrik's MMR endpoint.

        Returns a normalized dict::

            {
                'tier': 'Diamond 1',          # patched current tier
                'rr': 45,                     # ranking_in_tier (0-100)
                'rr_change': 18,              # mmr_change_to_last_game (+/-)
                'elo': 1845,
                'peak': 'Diamond 2',          # highest rank achieved (best-effort)
                'emoji': '💎',
            }

        Returns ``None`` if the account is private, not found, or the API is
        unavailable. This is intentionally best-effort so callers can degrade
        gracefully.
        """
        try:
            region = region or self.region
            usable_puuid = self._usable_puuid(puuid)
            if usable_puuid:
                endpoint = f'v2/by-puuid/mmr/{region}/{usable_puuid}'
            else:
                endpoint = f'v2/mmr/{region}/{username}/{tag}'

            response = await self.get(
                endpoint,
                use_cache=not force_refresh,
                cache_ttl=120  # Cache rank for 2 minutes
            )

            if not response.success:
                logging.warning(f"MMR fetch failed for {username}#{tag}: {response.status_code}")
                return None

            data = self._unwrap(response)
            if not data:
                return None

            current = data.get('current_data', {}) or {}
            highest = data.get('highest_rank', {}) or {}

            patched = current.get('currenttierpatched') or tier_name(current.get('currenttier'))
            return {
                'tier': patched,
                'rr': current.get('ranking_in_tier'),
                'rr_change': current.get('mmr_change_to_last_game'),
                'elo': current.get('elo'),
                'peak': highest.get('patched_tier'),
                'emoji': rank_emoji(patched),
            }

        except Exception as e:
            log_error(f"fetching MMR for {username}#{tag}", e)
            return None

    # ------------------------------------------------------------------
    # Stats pipeline
    #
    # Architecture: completed matches are immutable, so each (player, match)
    # stat line is computed exactly once (build_match_stats_row), persisted to
    # the queryable player_match_stats table, and aggregate stats are built by
    # folding rows together (aggregate_match_rows). New statlines can be added
    # by extending the row dict / 'extra' JSON column without re-fetching
    # anything from the API.
    # ------------------------------------------------------------------

    @staticmethod
    def _is_competitive_match(match: Dict[str, Any]) -> bool:
        """Check whether a match was played in the competitive queue."""
        metadata = match.get('metadata', {})
        fields = [
            (metadata.get('mode') or '').lower(),
            (metadata.get('mode_id') or '').lower(),
            (metadata.get('queue') or '').lower(),
        ]
        return any('competitive' in field for field in fields)

    @staticmethod
    def _match_id_of(match: Dict[str, Any]) -> Optional[str]:
        """Extract the match id from a full match object."""
        metadata = match.get('metadata', {})
        return metadata.get('matchid') or metadata.get('match_id')

    def calculate_player_stats(self, matches: List[Dict[str, Any]], player_puuid: str, competitive_only: bool = True) -> Dict[str, Any]:
        """Calculate comprehensive player statistics from full match objects.

        Pure computation (no API or database access): builds one stat row per
        match and aggregates them. Prefer get_player_stats() in command code —
        it reuses previously computed rows from the database.

        Args:
            matches: List of full match data from the API
            player_puuid: Player's PUUID to find in matches
            competitive_only: If True, only calculate stats from competitive matches
        """
        if not matches:
            return {}

        rows = []
        for match in matches:
            if not match.get('is_available', True):
                continue
            if competitive_only and not self._is_competitive_match(match):
                continue
            row = self.build_match_stats_row(match, player_puuid)
            if row:
                rows.append(row)

        return self.aggregate_match_rows(rows)

    def build_match_stats_row(self, match: Dict[str, Any], player_puuid: str) -> Optional[Dict[str, Any]]:
        """Compute one player's full stat line for a single match.

        Returns a flat dict matching the player_match_stats table columns, or
        None when the player isn't in the match. Uses the tournament-grade
        round analysis (KAST/FK/FD/MK verified against tracker.gg) when round
        data is present, falling back to estimates otherwise.
        """
        all_players = match.get('players', {}).get('all_players', [])
        player_data = next((p for p in all_players if p.get('puuid') == player_puuid), None)
        if not player_data:
            return None

        metadata = match.get('metadata', {})
        pstats = player_data.get('stats', {})
        teams = match.get('teams', {})
        team_key = (player_data.get('team') or 'Red').lower()
        won = teams[team_key].get('has_won', False) if team_key in teams else None
        started = parse_henrik_timestamp(metadata.get('game_start'))

        behavior = player_data.get('behavior') or {}
        friendly_fire = behavior.get('friendly_fire') or {}
        ability = player_data.get('ability_casts') or {}
        ability_total = sum((ability.get(k) or 0)
                            for k in ('c_cast', 'q_cast', 'e_cast', 'x_cast'))

        row = {
            'mode': (metadata.get('mode_id') or metadata.get('mode') or metadata.get('queue') or '').lower() or None,
            'map': metadata.get('map', 'Unknown'),
            'agent': player_data.get('character', 'Unknown'),
            'started_at': started.isoformat() if started else None,
            'won': None if won is None else (1 if won else 0),
            'rounds_played': metadata.get('rounds_played', 0),
            'kills': pstats.get('kills', 0),
            'deaths': pstats.get('deaths', 0),
            'assists': pstats.get('assists', 0),
            'headshots': pstats.get('headshots', 0),
            'bodyshots': pstats.get('bodyshots', 0),
            'legshots': pstats.get('legshots', 0),
            'score': pstats.get('score', 0),
            'damage_made': player_data.get('damage_made', 0),
            'damage_received': player_data.get('damage_received', 0),
            'kast_rounds': 0,
            'first_bloods': 0,
            'first_deaths': 0,
            'multikills_2k': 0,
            'multikills_3k': 0,
            'multikills_4k': 0,
            'multikills_5k': 0,
            'rounds_survived': 0,
            'pistol_rounds_won': 0,
            'pistol_rounds_played': 0,
            'eco_rounds_won': 0,
            'eco_rounds_played': 0,
            'shots_hit': 0,
            'shots_fired': 0,
            'clutches_attempted': {'1v1': 0, '1v2': 0, '1v3': 0, '1v4': 0, '1v5': 0},
            'clutches_won': {'1v1': 0, '1v2': 0, '1v3': 0, '1v4': 0, '1v5': 0},
            'weapon_kills': {},
            'extra': {
                'analysis_version': ANALYSIS_VERSION,
                'analysis_valid': False,
                'observed_rounds': 0,
                'sides_analysed': False,
                'plants': 0,
                'defuses': 0,
                'ninja_defuses': 0,
                'money_spent': 0,
                'loadout_value_total': 0,
                'rounds_with_economy': 0,
                'most_expensive_death': 0,
                'fastest_kill_ms': 0,
                'longest_kill_distance': 0,
                'friendly_fire_damage': friendly_fire.get('outgoing', 0) or 0,
                'friendly_fire_received': friendly_fire.get('incoming', 0) or 0,
                'afk_rounds': behavior.get('afk_rounds', 0) or 0,
                # None (not 0) when the API omitted ability data entirely, so
                # consumers can tell "cast nothing" apart from "unknown"
                'ability_casts': ability_total if ability else None,
                # Attack / defense split (see _attacking_team_by_round). The
                # key's presence marks a row as carrying side analysis.
                'atk_rounds': 0, 'atk_wins': 0, 'atk_kills': 0, 'atk_deaths': 0,
                'def_rounds': 0, 'def_wins': 0, 'def_kills': 0, 'def_deaths': 0,
            },
        }

        self._compute_round_stats(match, player_data, player_puuid, row)
        if row['extra']['analysis_valid']:
            self._collect_weapon_kills(match, player_puuid, row)
        return row

    def _compute_round_stats(self, match: Dict[str, Any], player_data: Dict[str, Any],
                             player_puuid: str, row: Dict[str, Any]) -> None:
        """Round-by-round analysis for one match: KAST, FK/FD, multikills,
        survival and pistol/eco rounds.

        This is the proven algorithm that matches tracker.gg with 100% accuracy
        for KAST, FK, FD and MK (validated by unit tests against real data).
        """
        all_players = match.get('players', {}).get('all_players', [])
        players = {p['puuid']: p for p in all_players if p.get('puuid')}

        rounds_data = match.get('rounds') or []
        # Require the complete reported round list. Partial or absent payloads
        # cannot certify zeros or use the full scoreboard rounds as a denominator.
        observed = len(rounds_data)
        extra = row['extra']
        extra['observed_rounds'] = observed
        valid = (normalize_mode(row.get('mode')) in ROUND_MODES
                 and observed > 0 and observed == row.get('rounds_played')
                 and all(r.get('player_stats') for r in rounds_data))
        extra['analysis_valid'] = valid
        if not valid:
            for field in self._ROUND_COUNTERS:
                row[field] = None
            for field in ('atk_rounds', 'atk_wins', 'atk_kills', 'atk_deaths',
                          'def_rounds', 'def_wins', 'def_kills', 'def_deaths'):
                extra[field] = None
            return
        extra['sides_analysed'] = True
        half = self._HALF_LENGTH.get(normalize_mode(row.get('mode')))
        pistol_indexes = (0, half) if half else ()
        if not pistol_indexes:
            row['pistol_rounds_won'] = row['pistol_rounds_played'] = None

        player_team = (players.get(player_puuid, {}).get('team') or '').lower()
        extra = row['extra']
        attackers = self._attacking_team_by_round(rounds_data, players, row.get('mode'))

        for round_num, round_data in enumerate(rounds_data):
            round_events = round_data.get('player_stats', [])
            winning_team = (round_data.get('winning_team') or '').lower()
            team_won_round = bool(winning_team) and winning_team == player_team
            side = None
            if player_team and winning_team and attackers[round_num]:
                side = 'atk' if attackers[round_num] == player_team else 'def'
                extra[f'{side}_rounds'] += 1
                if team_won_round:
                    extra[f'{side}_wins'] += 1

            # Track kills/deaths/assists in this round for each player
            round_kills = defaultdict(int)
            round_assists = defaultdict(int)
            round_deaths = defaultdict(int)
            round_survivors = set(players)

            # Get kills from player_stats and deaths from events
            for player_round in round_events:
                puuid = player_round.get('player_puuid')
                if puuid in players:
                    round_kills[puuid] = player_round.get('kills', 0)

            # Collect all kill events and determine deaths/assists
            all_kill_events = []
            for player_round in round_events:
                puuid = player_round.get('player_puuid')
                for kill_event in player_round.get('kill_events', []):
                    all_kill_events.append({
                        'killer_puuid': puuid,
                        'victim_puuid': kill_event.get('victim_puuid'),
                        'kill_time': kill_event.get('kill_time_in_round', 0),
                    })

                    if puuid == player_puuid:
                        self._track_kill_records(kill_event, player_puuid, extra)

                    victim_puuid = kill_event.get('victim_puuid')
                    if victim_puuid in players:
                        round_deaths[victim_puuid] += 1
                        round_survivors.discard(victim_puuid)

                    for assistant in kill_event.get('assistants', []):
                        assist_puuid = assistant.get('puuid')
                        if assist_puuid in players:
                            round_assists[assist_puuid] += 1

            # Additional assists from damage events (50+ damage to a player who died)
            for player_round in round_events:
                puuid = player_round.get('player_puuid')
                if puuid in players and round_assists[puuid] == 0:
                    for damage_event in player_round.get('damage_events', []):
                        receiver_puuid = damage_event.get('receiver_puuid')
                        damage = damage_event.get('damage', 0)
                        if (receiver_puuid in round_deaths and
                                round_deaths[receiver_puuid] > 0 and
                                damage >= 50):
                            round_assists[puuid] += 1
                            break

            if side:
                extra[f'{side}_kills'] += round_kills[player_puuid]
                extra[f'{side}_deaths'] += round_deaths[player_puuid]

            # Multi-kills - exact kill counts from round data
            kills_in_round = round_kills[player_puuid]
            if kills_in_round >= 5:
                row['multikills_5k'] += 1
            elif kills_in_round == 4:
                row['multikills_4k'] += 1
            elif kills_in_round == 3:
                row['multikills_3k'] += 1
            elif kills_in_round == 2:
                row['multikills_2k'] += 1

            # First kill and first death (chronological)
            if all_kill_events:
                all_kill_events.sort(key=lambda x: x['kill_time'])
                first_kill_event = all_kill_events[0]
                if first_kill_event['killer_puuid'] == player_puuid:
                    row['first_bloods'] += 1
                if first_kill_event['victim_puuid'] == player_puuid:
                    row['first_deaths'] += 1

            if player_puuid in round_survivors:
                row['rounds_survived'] += 1

            # KAST: Kill, Assist, Survived, or Traded
            kast_qualified = False
            if round_kills[player_puuid] > 0:
                kast_qualified = True
            elif round_assists[player_puuid] > 0:
                kast_qualified = True
            elif player_puuid in round_survivors:
                kast_qualified = True
            elif round_deaths[player_puuid] > 0:
                # Conservative trade detection: a teammate killed our killer
                # within 3 seconds of our death
                death_times = [e['kill_time'] for e in all_kill_events
                               if e['victim_puuid'] == player_puuid]
                for death_time in death_times:
                    our_killer = next(
                        (e['killer_puuid'] for e in all_kill_events
                         if e['victim_puuid'] == player_puuid and e['kill_time'] == death_time),
                        None
                    )
                    for event in all_kill_events:
                        killer_team = (players.get(event['killer_puuid'], {}).get('team') or '').lower()
                        time_diff = event['kill_time'] - death_time
                        if (killer_team == player_team and
                                0 < time_diff <= 3000 and
                                event['victim_puuid'] == our_killer):
                            kast_qualified = True
                            break
                    if kast_qualified:
                        break

            if kast_qualified:
                row['kast_rounds'] += 1

            # Clutch detection: did we end up the last one standing on our
            # team with enemies still alive? Counted at the moment the
            # situation starts (teammate deaths only come from kill events,
            # so spike-detonation deaths are approximated).
            if player_team and all_kill_events:
                self._detect_clutch(all_kill_events, players, player_puuid,
                                    player_team, team_won_round, row)

            # Spike plants / defuses (including "ninja" defuses with enemies alive)
            self._track_spike_events(round_data, players, player_puuid, player_team, extra)

            # Pistol / eco round tracking (queryable extras for fun statlines)
            if round_num in pistol_indexes:
                row['pistol_rounds_played'] += 1
                if team_won_round:
                    row['pistol_rounds_won'] += 1

            for player_round in round_events:
                if player_round.get('player_puuid') == player_puuid:
                    economy = player_round.get('economy') or {}
                    loadout_value = economy.get('loadout_value', 0) or 0
                    extra['money_spent'] += economy.get('spent', 0) or 0
                    extra['loadout_value_total'] += loadout_value
                    extra['rounds_with_economy'] += 1
                    if round_deaths[player_puuid] > 0 and loadout_value > extra['most_expensive_death']:
                        extra['most_expensive_death'] = loadout_value
                    if loadout_value and loadout_value < 2000:
                        row['eco_rounds_played'] += 1
                        if team_won_round:
                            row['eco_rounds_won'] += 1
                    break

    # Rounds per half in modes that swap sides. Other modes get no side stats.
    _HALF_LENGTH = {'competitive': 12, 'unrated': 12, 'premier': 12, 'custom': 12,
                    'swiftplay': 4}

    @staticmethod
    def _attacking_team_by_round(rounds_data: List[Dict[str, Any]], players: Dict[str, Dict],
                                 mode: Optional[str]) -> List[Optional[str]]:
        """Which team ('red'/'blue') attacked in each round; None when unknown.

        Nothing in the payload names the sides, so they are read off the spike:
        only attackers can plant. The team that plants in the first half
        attacked it, and the halves swap. Overtime alternates in an order the
        data doesn't state, so an overtime round only gets a side when the
        spike was planted in it.
        """
        def planter_team(round_data: Dict[str, Any]) -> Optional[str]:
            planted_by = (round_data.get('plant_events') or {}).get('planted_by') or {}
            team = (players.get(planted_by.get('puuid'), {}).get('team')
                    or planted_by.get('team') or '')
            team = str(team).lower()
            return team if team in ('red', 'blue') else None

        half = ValorantClient._HALF_LENGTH.get(normalize_mode(mode))
        result: List[Optional[str]] = [None] * len(rounds_data)
        if not half:
            return result

        first_half_attackers = next(
            (team for team in map(planter_team, rounds_data[:half]) if team), None)
        if first_half_attackers is None:
            # No plant in the whole first half: the second half tells us just as well.
            second = next((team for team in map(planter_team, rounds_data[half:2 * half])
                           if team), None)
            if second:
                first_half_attackers = 'blue' if second == 'red' else 'red'
        other = {'red': 'blue', 'blue': 'red'}.get(first_half_attackers)

        for i, round_data in enumerate(rounds_data):
            if i < half:
                result[i] = first_half_attackers
            elif i < 2 * half:
                result[i] = other
            else:
                result[i] = planter_team(round_data)
        return result

    @staticmethod
    def _track_kill_records(kill_event: Dict[str, Any], player_puuid: str,
                            extra: Dict[str, Any]) -> None:
        """Update fastest-kill and longest-distance-kill records from one of
        the player's own kill events."""
        kill_time = kill_event.get('kill_time_in_round', 0) or 0
        if kill_time > 0 and (extra['fastest_kill_ms'] == 0 or kill_time < extra['fastest_kill_ms']):
            extra['fastest_kill_ms'] = kill_time

        victim_loc = kill_event.get('victim_death_location') or {}
        if not victim_loc:
            return
        for loc in kill_event.get('player_locations_on_kill') or []:
            if loc.get('player_puuid') != player_puuid:
                continue
            spot = loc.get('location') or {}
            if spot:
                dx = (spot.get('x', 0) or 0) - (victim_loc.get('x', 0) or 0)
                dy = (spot.get('y', 0) or 0) - (victim_loc.get('y', 0) or 0)
                distance = int((dx * dx + dy * dy) ** 0.5)
                if distance > extra['longest_kill_distance']:
                    extra['longest_kill_distance'] = distance
            break

    @staticmethod
    def _detect_clutch(all_kill_events: List[Dict[str, Any]], players: Dict[str, Dict],
                       player_puuid: str, player_team: str, team_won_round: bool,
                       row: Dict[str, Any]) -> None:
        """Record a 1vN clutch attempt (and win) if the player became the last
        alive on their team during this round."""
        alive = set(players)
        clutch_size = 0
        for event in sorted(all_kill_events, key=lambda e: e['kill_time']):
            alive.discard(event['victim_puuid'])
            if player_puuid not in alive:
                break
            teammates = [p for p in alive
                         if p != player_puuid and (players[p].get('team') or '').lower() == player_team]
            enemies = [p for p in alive
                       if (players[p].get('team') or '').lower() != player_team]
            if not teammates and enemies:
                clutch_size = len(enemies)
                break

        if clutch_size:
            key = f"1v{min(clutch_size, 5)}"
            row['clutches_attempted'][key] = row['clutches_attempted'].get(key, 0) + 1
            if team_won_round:
                row['clutches_won'][key] = row['clutches_won'].get(key, 0) + 1

    @staticmethod
    def _track_spike_events(round_data: Dict[str, Any], players: Dict[str, Dict],
                            player_puuid: str, player_team: str,
                            extra: Dict[str, Any]) -> None:
        """Count the player's spike plants and defuses for one round. A defuse
        with at least one enemy still alive is also counted as a ninja defuse."""
        plant = round_data.get('plant_events') or {}
        if (plant.get('planted_by') or {}).get('puuid') == player_puuid:
            extra['plants'] += 1

        defuse = round_data.get('defuse_events') or {}
        if (defuse.get('defused_by') or {}).get('puuid') == player_puuid:
            extra['defuses'] += 1
            enemies_alive = 0
            for loc in defuse.get('player_locations_on_defuse') or []:
                loc_puuid = loc.get('player_puuid')
                loc_team = (players.get(loc_puuid, {}).get('team')
                            or loc.get('player_team') or '').lower()
                if loc_puuid != player_puuid and loc_team and loc_team != player_team:
                    enemies_alive += 1
            if enemies_alive:
                extra['ninja_defuses'] += 1

    _ROUND_COUNTERS = (
        'kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
        'multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k',
        'pistol_rounds_won', 'pistol_rounds_played', 'eco_rounds_won',
        'eco_rounds_played', 'shots_hit', 'shots_fired',
    )

    @staticmethod
    def _extract_weapon_name(kill_event: Dict[str, Any]) -> Optional[str]:
        """Extract a human-readable weapon name from a kill event.

        Henrik API kill events expose the weapon via ``damage_weapon_name`` and/or
        ``damage_weapon_assets.display_name``. We try the most reliable fields first
        and fall back to the raw id so unknown weapons are still grouped consistently.
        """
        assets = kill_event.get("damage_weapon_assets") or {}
        name = (
            kill_event.get("damage_weapon_name")
            or assets.get("display_name")
            or kill_event.get("damage_weapon_id")
        )
        if not name:
            return None
        name = str(name).strip()
        return name or None

    def _collect_weapon_kills(self, match: Dict[str, Any], player_puuid: str, row: Dict[str, Any]) -> None:
        """Tally the player's kills per weapon across all rounds of a match.

        Note: the Henrik API only tags weapons on kill events, not on damage
        events, so only per-weapon kill counts can be derived (not per-weapon
        headshot/bodyshot/legshot accuracy).
        """
        weapon_kills = row.setdefault('weapon_kills', {})

        for round_data in match.get('rounds', []):
            for player_round in round_data.get('player_stats', []):
                if player_round.get('player_puuid') != player_puuid:
                    continue

                for kill_event in player_round.get('kill_events', []):
                    weapon_name = self._extract_weapon_name(kill_event)
                    if not weapon_name:
                        continue
                    weapon_kills[weapon_name] = weapon_kills.get(weapon_name, 0) + 1

    def aggregate_match_rows(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Fold per-match stat rows (newest first) into the aggregate stats dict
        consumed by the stats/leaderboard/comparison commands."""
        if not rows:
            return {}

        stats = {
            'total_matches': 0,
            'analysed_matches': 0,
            'wins': 0,
            'losses': 0,
            'total_kills': 0,
            'total_deaths': 0,
            'total_assists': 0,
            'total_headshots': 0,
            'total_bodyshots': 0,
            'total_legshots': 0,
            'total_score': 0,
            'total_rounds': 0,
            'total_damage_made': 0,
            'total_damage_received': 0,
            'kast_rounds': 0,
            'maps_played': {},
            'agents_played': {},
            'recent_matches': [],
            'multikills': {'2k': 0, '3k': 0, '4k': 0, '5k': 0},
            'clutches_attempted': {'1v2': 0, '1v3': 0, '1v4': 0, '1v5': 0},
            'clutches_won': {'1v2': 0, '1v3': 0, '1v4': 0, '1v5': 0},
            'first_bloods': 0,
            'first_deaths': 0,
            'total_rounds_played': 0,
            'rounds_survived': 0,
            'mvp_count': 0,
            'match_mvp_count': 0,
            'pistol_rounds_won': 0,
            'pistol_rounds_played': 0,
            'eco_rounds_won': 0,
            'eco_rounds_played': 0,
            'current_win_streak': 0,
            'current_loss_streak': 0,
            'max_win_streak': 0,
            'max_loss_streak': 0,
            'agent_performance': {},
            'map_performance': {},
            'total_shots_fired': 0,
            'total_shots_hit': 0,
            'weapon_kills': {},
            'plants': 0,
            'defuses': 0,
            'ninja_defuses': 0,
            'money_spent': 0,
            'friendly_fire_damage': 0,
            'afk_rounds': 0,
            'ability_casts': 0,
            'fastest_kill_ms': 0,
            'longest_kill_distance': 0,
            'most_expensive_death': 0,
        }

        for row in rows:
            stats['total_matches'] += 1

            kills = row.get('kills', 0) or 0
            deaths = row.get('deaths', 0) or 0
            assists = row.get('assists', 0) or 0
            score = row.get('score', 0) or 0
            damage_made = row.get('damage_made', 0) or 0
            damage_received = row.get('damage_received', 0) or 0
            rounds_played = row.get('rounds_played', 0) or 0

            stats['total_kills'] += kills
            stats['total_deaths'] += deaths
            stats['total_assists'] += assists
            stats['total_headshots'] += row.get('headshots', 0) or 0
            stats['total_bodyshots'] += row.get('bodyshots', 0) or 0
            stats['total_legshots'] += row.get('legshots', 0) or 0
            stats['total_score'] += score
            stats['total_damage_made'] += damage_made
            stats['total_damage_received'] += damage_received
            stats['total_rounds'] += rounds_played
            analysis = row.get('extra') or {}
            measured = (analysis.get('analysis_version') == ANALYSIS_VERSION
                        and analysis.get('analysis_valid'))
            if measured:
                stats['total_rounds_played'] += rounds_played
                stats['analysed_matches'] += 1
            else:
                # Keep scoreboard totals while excluding legacy estimates.
                row = dict(row)
                for field in self._ROUND_COUNTERS:
                    row[field] = None
                row['clutches_attempted'] = row['clutches_won'] = {}
                row['weapon_kills'] = {}

            won = row.get('won')
            match_won = won == 1
            if won == 1:
                stats['wins'] += 1
            elif won == 0:
                stats['losses'] += 1

            map_name = row.get('map') or 'Unknown'
            agent_name = row.get('agent') or 'Unknown'
            stats['maps_played'][map_name] = stats['maps_played'].get(map_name, 0) + 1
            stats['agents_played'][agent_name] = stats['agents_played'].get(agent_name, 0) + 1

            stats['kast_rounds'] += row.get('kast_rounds', 0) or 0
            stats['first_bloods'] += row.get('first_bloods', 0) or 0
            stats['first_deaths'] += row.get('first_deaths', 0) or 0
            stats['rounds_survived'] += row.get('rounds_survived', 0) or 0
            stats['pistol_rounds_won'] += row.get('pistol_rounds_won', 0) or 0
            stats['pistol_rounds_played'] += row.get('pistol_rounds_played', 0) or 0
            stats['eco_rounds_won'] += row.get('eco_rounds_won', 0) or 0
            stats['eco_rounds_played'] += row.get('eco_rounds_played', 0) or 0
            stats['total_shots_hit'] += row.get('shots_hit', 0) or 0
            stats['total_shots_fired'] += row.get('shots_fired', 0) or 0

            for mk_key in ('2k', '3k', '4k', '5k'):
                stats['multikills'][mk_key] += row.get(f'multikills_{mk_key}', 0) or 0

            for clutch_key in ('1v2', '1v3', '1v4', '1v5'):
                stats['clutches_attempted'][clutch_key] += (row.get('clutches_attempted') or {}).get(clutch_key, 0)
                stats['clutches_won'][clutch_key] += (row.get('clutches_won') or {}).get(clutch_key, 0)

            for weapon, count in (row.get('weapon_kills') or {}).items():
                stats['weapon_kills'][weapon] = stats['weapon_kills'].get(weapon, 0) + count

            # Fold the extra statlines (older rows may not have them)
            extra = row.get('extra') or {}
            for extra_key in ('plants', 'defuses', 'ninja_defuses', 'money_spent',
                              'friendly_fire_damage', 'afk_rounds', 'ability_casts'):
                stats[extra_key] += extra.get(extra_key) or 0
            fastest = extra.get('fastest_kill_ms') or 0
            if fastest and (stats['fastest_kill_ms'] == 0 or fastest < stats['fastest_kill_ms']):
                stats['fastest_kill_ms'] = fastest
            stats['longest_kill_distance'] = max(
                stats['longest_kill_distance'], extra.get('longest_kill_distance') or 0)
            stats['most_expensive_death'] = max(
                stats['most_expensive_death'], extra.get('most_expensive_death') or 0)

            # Agent performance tracking
            agent_stats = stats['agent_performance'].setdefault(agent_name, {
                'matches': 0, 'wins': 0, 'kills': 0, 'deaths': 0, 'assists': 0,
                'damage': 0, 'score': 0
            })
            agent_stats['matches'] += 1
            if match_won:
                agent_stats['wins'] += 1
            agent_stats['kills'] += kills
            agent_stats['deaths'] += deaths
            agent_stats['assists'] += assists
            agent_stats['damage'] += damage_made
            agent_stats['score'] += score

            # Map performance tracking
            map_stats = stats['map_performance'].setdefault(map_name, {
                'matches': 0, 'wins': 0, 'kills': 0, 'deaths': 0, 'damage': 0
            })
            map_stats['matches'] += 1
            if match_won:
                map_stats['wins'] += 1
            map_stats['kills'] += kills
            map_stats['deaths'] += deaths
            map_stats['damage'] += damage_made

            stats['recent_matches'].append({
                'map': map_name,
                'agent': agent_name,
                'kills': kills,
                'deaths': deaths,
                'assists': assists,
                'score': score,
                'damage_made': damage_made,
                'damage_received': damage_received,
                'rounds_played': rounds_played,
                'won': match_won
            })

        # Calculate win/loss streaks
        self._calculate_streaks(stats)

        # Calculate derived stats
        self._finalize_aggregate_stats(stats)

        return stats

    def _finalize_aggregate_stats(self, stats: Dict[str, Any]) -> None:
        """Compute all derived/percentage stats from accumulated totals."""
        if stats['total_matches'] <= 0:
            return

        actual_match_rounds = stats['total_rounds']

        stats['win_rate'] = (stats['wins'] / stats['total_matches']) * 100
        stats['avg_kills'] = stats['total_kills'] / stats['total_matches']
        stats['avg_deaths'] = stats['total_deaths'] / stats['total_matches']
        stats['avg_assists'] = stats['total_assists'] / stats['total_matches']
        stats['avg_score'] = stats['total_score'] / stats['total_matches']
        stats['avg_damage_made'] = stats['total_damage_made'] / stats['total_matches']
        stats['avg_damage_received'] = stats['total_damage_received'] / stats['total_matches']

        stats['clutch_success_rate'] = self._calculate_clutch_success_rate(stats)

        # First blood rate: percentage of rounds where player got first blood
        if stats['total_rounds_played'] > 0:
            stats['first_blood_rate'] = (stats['first_bloods'] / stats['total_rounds_played']) * 100
        else:
            stats['first_blood_rate'] = 0

        measured_rounds = stats['total_rounds_played']
        stats['survival_rate'] = (100 * stats['rounds_survived'] / measured_rounds
                                  if measured_rounds else 0)

        if stats['pistol_rounds_played'] > 0:
            stats['pistol_win_rate'] = (stats['pistol_rounds_won'] / stats['pistol_rounds_played']) * 100
        else:
            stats['pistol_win_rate'] = 0

        if stats['eco_rounds_played'] > 0:
            stats['eco_win_rate'] = (stats['eco_rounds_won'] / stats['eco_rounds_played']) * 100
        else:
            stats['eco_win_rate'] = 0

        # Accuracy (shots hit / shots fired)
        if stats['total_shots_fired'] > 0:
            stats['accuracy'] = (stats['total_shots_hit'] / stats['total_shots_fired']) * 100
        else:
            stats['accuracy'] = 0

        stats['performance_ratings'] = self._calculate_performance_ratings(stats)
        if not measured_rounds:
            stats['performance_ratings'].pop('survival', None)

        # DD (Damage Delta) - per-round difference between damage dealt and received
        if actual_match_rounds > 0:
            stats['damage_delta_per_round'] = (stats['total_damage_made'] - stats['total_damage_received']) / actual_match_rounds
        else:
            stats['damage_delta_per_round'] = 0

        # ACS (Average Combat Score) - simplified Valorant formula
        if actual_match_rounds > 0:
            adr = stats['total_damage_made'] / actual_match_rounds
            kill_contribution = (stats['total_kills'] / actual_match_rounds) * 70
            assist_contribution = (stats['total_assists'] / actual_match_rounds) * 25
            stats['acs'] = adr + kill_contribution + assist_contribution
        else:
            stats['acs'] = 0

        if stats['total_deaths'] > 0:
            stats['kd_ratio'] = stats['total_kills'] / stats['total_deaths']
            stats['kda_ratio'] = (stats['total_kills'] + stats['total_assists']) / stats['total_deaths']
        else:
            stats['kd_ratio'] = float(stats['total_kills'])
            stats['kda_ratio'] = float(stats['total_kills'] + stats['total_assists'])

        # Plus/Minus (+/-) - kills minus deaths
        stats['plus_minus'] = stats['total_kills'] - stats['total_deaths']

        total_shots = stats['total_headshots'] + stats['total_bodyshots'] + stats['total_legshots']
        if total_shots > 0:
            stats['headshot_percentage'] = (stats['total_headshots'] / total_shots) * 100
        else:
            stats['headshot_percentage'] = 0

        stats['kast_percentage'] = (100 * stats['kast_rounds'] / measured_rounds
                                    if measured_rounds else 0)
        if actual_match_rounds > 0:
            stats['adr'] = stats['total_damage_made'] / actual_match_rounds
        else:
            stats['adr'] = 0

    # ------------------------------------------------------------------
    # High-level stats orchestration (incremental fetch + SQLite rows)
    # ------------------------------------------------------------------

    async def get_player_stats(self, username: str, tag: str, size: int = 20,
                               mode: str = 'competitive',
                               force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        """Get aggregate stats over a player's last `size` matches, cheaply.

        Strategy:
        1. Discover recent match ids via lightweight endpoints (stored-matches
           and, for competitive, mmr-history) - tiny payloads.
        2. Reuse per-match stat rows already in SQLite. Versioned round analysis
           is refreshed by the bounded rich backfill when viewing rich stats.
        3. Fetch full details only for unseen matches: one bulk matchlist call
           when several are missing, otherwise per-match requests (bounded).
        4. Aggregate rows into the same stats dict calculate_player_stats
           produces.

        Returns None when the account/API is unavailable; {} when no matches.
        """
        try:
            account_info = await self.get_account_info(username, tag)
            if not account_info:
                return None

            puuid = account_info.get('puuid')
            if not puuid:
                return None

            mode_norm = mode.lower() if mode else None

            ordered_ids = await self._discover_recent_match_ids(
                username, tag, puuid, size, mode_norm, force_refresh
            )

            if ordered_ids:
                known = database_manager.get_player_match_stats_for_ids(puuid, ordered_ids)
                missing = [mid for mid in ordered_ids if mid not in known]
                new_rows = []  # (puuid, match_id, row) persisted in one batch

                # Fill from cached match data (no API cost)
                still_missing = []
                for mid in missing:
                    stored = database_manager.get_stored_match(mid)
                    if stored:
                        self._record_positions(stored)
                    row = self.build_match_stats_row(stored, puuid) if stored else None
                    if row:
                        new_rows.append((puuid, mid, row))
                        known[mid] = row
                    else:
                        still_missing.append(mid)

                # Several gaps: one bulk matchlist call covers up to 10 matches
                if len(still_missing) >= self.BULK_FETCH_THRESHOLD:
                    matches = await self.get_match_history(
                        username, tag, size=self.MATCH_LIST_MAX_SIZE,
                        mode=mode_norm, force_refresh=force_refresh
                    )
                    for match in matches or []:
                        mid = self._match_id_of(match)
                        if not mid:
                            continue
                        database_manager.store_match(mid, match)
                        if mid in still_missing:
                            self._record_positions(match)
                            row = self.build_match_stats_row(match, puuid)
                            if row:
                                new_rows.append((puuid, mid, row))
                                known[mid] = row
                    still_missing = [mid for mid in still_missing if mid not in known]

                # Fetch the remainder individually (bounded per call)
                for mid in still_missing[:self.MAX_DETAIL_FETCHES]:
                    match = await self.get_match_details(mid)
                    if match:
                        self._record_positions(match)
                    row = self.build_match_stats_row(match, puuid) if match else None
                    if row:
                        new_rows.append((puuid, mid, row))
                        known[mid] = row

                database_manager.store_player_match_stats_bulk(new_rows)

                rows = [known[mid] for mid in ordered_ids if mid in known]
                if mode_norm:
                    rows = [r for r in rows if not r.get('mode') or r.get('mode') == mode_norm]
                if rows:
                    return self.aggregate_match_rows(rows[:size])

            # Fallback: lightweight discovery unavailable - use the matchlist
            matches = await self.get_match_history(
                username, tag, size=min(size, self.MATCH_LIST_MAX_SIZE),
                mode=mode_norm, force_refresh=force_refresh
            )
            if matches is None:
                return None

            # Compute rows once: persist them for future incremental calls and
            # aggregate the same rows for the response
            rows = []
            new_rows = []
            for match in matches:
                if not match.get('is_available', True):
                    continue
                mid = self._match_id_of(match)
                if mid:
                    database_manager.store_match(mid, match)
                if mode_norm == 'competitive' and not self._is_competitive_match(match):
                    continue
                self._record_positions(match)
                row = self.build_match_stats_row(match, puuid)
                if not row:
                    continue
                rows.append(row)
                if mid:
                    new_rows.append((puuid, mid, row))
            database_manager.store_player_match_stats_bulk(new_rows)

            return self.aggregate_match_rows(rows)
        except Exception as e:
            log_error(f"getting player stats for {username}#{tag}", e)
            return None

    async def _discover_recent_match_ids(self, username: str, tag: str, puuid: str,
                                         size: int, mode: Optional[str],
                                         force_refresh: bool) -> List[str]:
        """Discover a player's recent match ids using only lightweight calls.

        Combines Henrik's stored-matches (database-backed, deep history) with
        mmr-history (live competitive updates) so brand-new competitive matches
        are not missed. Returns ids ordered most recent first.
        """
        entries = []

        light = await self.get_stored_matches_light(
            username, tag, puuid=puuid, size=size, mode=mode, force_refresh=force_refresh
        )
        for match in light or []:
            entries.append((match.get('started_at') or '', match['match_id']))

        if mode == 'competitive':
            updates = await self.get_recent_competitive_updates(username, tag, puuid=puuid)
            for update in updates or []:
                started = update.get('started_at')
                entries.append((started.isoformat() if started else '', update['match_id']))

        seen = set()
        ordered = []
        for _, match_id in sorted(entries, key=lambda e: e[0], reverse=True):
            if match_id not in seen:
                seen.add(match_id)
                ordered.append(match_id)
        return ordered[:size]

    # ------------------------------------------------------------------
    # Stat trends: lightweight per-match history in every game mode
    # ------------------------------------------------------------------

    # A sync within this many seconds of the last one is skipped: the controls
    # of a trends message re-render constantly and must not each hit the API.
    LIGHT_SYNC_MIN_INTERVAL = 600
    # Even an explicit refresh is not repeated faster than this.
    LIGHT_SYNC_FORCE_MIN_INTERVAL = 60
    LIGHT_SYNC_PAGE_SIZE = 100
    # Upper bound on history pulled for one account (pages * page size matches).
    LIGHT_SYNC_MAX_PAGES = 10
    # Recent practice is fetched at the background cadence, or on refresh.
    PRACTICE_SYNC_SECONDS = max(TRENDS_SYNC_INTERVAL_HOURS, 1) * 3600
    LIGHT_RECONCILE_SECONDS = 24 * 3600
    LIGHT_RECONCILE_PAGES = 3
    PRACTICE_MODES = ('deathmatch', 'teamdeathmatch')
    # Full matches analysed per backfill run for round-analysis trend stats.
    RICH_BACKFILL_BATCH = 5

    @staticmethod
    def light_row_from_stored_entry(entry: Dict[str, Any]) -> Optional[Tuple[str, Dict[str, Any]]]:
        """``(match_id, row)`` for one raw stored-matches entry, or None when
        it lacks the id, mode or start time a trend point needs."""
        meta = entry.get('meta') or {}
        stats = entry.get('stats') or {}
        match_id = meta.get('id')
        mode = normalize_mode(meta.get('mode'))
        started = parse_henrik_timestamp(meta.get('started_at'))
        if not match_id or not mode or started is None:
            return None

        shots = stats.get('shots') or {}
        damage = stats.get('damage') or {}
        character = stats.get('character') or {}
        map_info = meta.get('map') or {}
        teams = entry.get('teams') or {}
        red, blue = teams.get('red'), teams.get('blue')
        team = str(stats.get('team') or '').lower()

        rounds = None
        won = None
        if isinstance(red, int) and isinstance(blue, int):
            if mode in ROUND_MODES and red + blue > 0:
                rounds = red + blue
            # Free-for-all deathmatch has no sides; a level score is a draw.
            if team in ('red', 'blue') and red != blue:
                own, other = (red, blue) if team == 'red' else (blue, red)
                won = 1 if own > other else 0

        return match_id, {
            'mode': mode,
            'map': map_info.get('name') if isinstance(map_info, dict) else map_info,
            'agent': character.get('name') if isinstance(character, dict) else character,
            'started_at': started.isoformat(),
            'kills': stats.get('kills') or 0,
            'deaths': stats.get('deaths') or 0,
            'assists': stats.get('assists') or 0,
            'score': stats.get('score') or 0,
            'headshots': shots.get('head') or 0,
            'bodyshots': shots.get('body') or 0,
            'legshots': shots.get('leg') or 0,
            'damage_made': damage.get('made') or 0,
            'damage_received': damage.get('received') or 0,
            'rounds_played': rounds,
            'won': won,
            'team': team if team in ('red', 'blue') else None,
        }

    def light_row_from_match(self, match: Dict[str, Any], player_puuid: str) -> Optional[Dict[str, Any]]:
        """The same lightweight row built from a full (v2/v3) match object."""
        if not match:
            return None
        metadata = match.get('metadata') or {}
        all_players = (match.get('players') or {}).get('all_players') or []
        player = next((p for p in all_players if p.get('puuid') == player_puuid), None)
        mode = normalize_mode(metadata.get('mode_id') or metadata.get('mode')
                              or metadata.get('queue'))
        started = parse_henrik_timestamp(metadata.get('game_start'))
        if not player or not mode or started is None:
            return None

        pstats = player.get('stats') or {}
        teams = match.get('teams') or {}
        team_key = str(player.get('team') or '').lower()
        team = teams.get(team_key) if team_key in ('red', 'blue') else None
        won = None
        if isinstance(team, dict) and team.get('has_won') is not None:
            other = teams.get('blue' if team_key == 'red' else 'red') or {}
            # Both sides "not won" is a draw, which is not a loss.
            if team.get('has_won') or other.get('has_won'):
                won = 1 if team.get('has_won') else 0

        rounds = metadata.get('rounds_played') or 0
        return {
            'mode': mode,
            'map': metadata.get('map'),
            'agent': player.get('character'),
            'started_at': started.isoformat(),
            'kills': pstats.get('kills') or 0,
            'deaths': pstats.get('deaths') or 0,
            'assists': pstats.get('assists') or 0,
            'score': pstats.get('score') or 0,
            'headshots': pstats.get('headshots') or 0,
            'bodyshots': pstats.get('bodyshots') or 0,
            'legshots': pstats.get('legshots') or 0,
            'damage_made': player.get('damage_made') or 0,
            'damage_received': player.get('damage_received') or 0,
            'rounds_played': rounds if (mode in ROUND_MODES and rounds > 0) else None,
            'won': won,
            'team': team_key if team_key in ('red', 'blue') else None,
        }

    async def _fetch_stored_page(self, username: str, tag: str, puuid: str,
                                 page: int) -> Optional[List[Dict[str, Any]]]:
        """One raw page of stored-matches entries (newest first); None on failure."""
        endpoint = f'v1/by-puuid/stored-matches/{self.region}/{puuid}'
        response = await self.get(
            endpoint, params={'size': self.LIGHT_SYNC_PAGE_SIZE, 'page': page},
            use_cache=False)
        if not response.success:
            logging.warning(f"Trend sync: stored-matches page {page} failed for "
                            f"{username}#{tag}: {response.status_code}")
            return None
        entries = self._unwrap(response)
        return entries if isinstance(entries, list) else []

    async def _ingest_practice_matches(self, username: str, tag: str, puuid: str) -> Optional[int]:
        """Pull the latest deathmatch / team deathmatch games straight from Riot.

        The match-list endpoint is the authoritative source for recent games,
        so this catches practice games even if Henrik's stored history hasn't
        picked them up. Calls use the shared Henrik rate limiter.
        """
        stored = 0
        failed = False
        started = datetime.now(timezone.utc)
        previous = database_manager.get_practice_coverage(puuid)
        bridge = bool(previous and (started - parse_started_at(previous['through'])).total_seconds()
                      <= 2 * self.PRACTICE_SYNC_SECONDS)
        # The newest practice games of each mode, as returned, prove that no
        # game of that mode is missing after the oldest one. A new coverage
        # interval starts there instead of now, so recent history counts at
        # once. A mode with no games at all does not narrow the interval.
        proven_since = []
        for mode in self.PRACTICE_MODES:
            try:
                response = await self.get(
                    f'v3/by-puuid/matches/{self.region}/{puuid}',
                    params={'size': self.MATCH_LIST_MAX_SIZE, 'mode': mode},
                    use_cache=False)
                if not response.success:
                    logging.debug(f"Trend sync: {mode} matchlist failed for "
                                  f"{username}#{tag}: {response.status_code}")
                    failed = True
                    continue
                payload = self._unwrap(response)
                if not isinstance(payload, list):
                    failed = True
                    continue
                entries = []
                for match in payload:
                    if not isinstance(match, dict) or not match.get('is_available', True):
                        failed = True
                        continue
                    match_id = self._match_id_of(match)
                    row = self.light_row_from_match(match, puuid)
                    if match_id and row:
                        entries.append((puuid, match_id, row))
                    else:
                        failed = True
                if len(payload) >= self.MATCH_LIST_MAX_SIZE and previous:
                    oldest = min((parse_started_at(r['started_at']) for _, _, r in entries),
                                 default=started)
                    if oldest > parse_started_at(previous['through']):
                        bridge = False
                if entries:
                    proven_since.append(min(parse_started_at(r['started_at'])
                                            for _, _, r in entries))
                written = database_manager.store_player_match_light_bulk(entries)
                failed = failed or written != len(entries)
                stored += written
            except Exception as e:
                failed = True
                log_error(f"ingesting {mode} matches for {username}#{tag}", e)
        if failed:
            return None
        database_manager.record_practice_coverage(
            puuid, started, bridge, since=max(proven_since) if proven_since else None)
        return stored

    async def sync_light_matches(self, account: Dict[str, Any], force: bool = False) -> Optional[int]:
        """Bring one linked account's lightweight match history up to date.

        Practice is ingested at the background cadence and on forced refresh.
        Routine stored history stops at known pages; daily/forced reconciliation
        walks up to three pages past known history to repair delayed entries.

        Returns the number of new matches stored (0 when throttled or already
        current) or None when the API could not be reached.
        """
        puuid = self._usable_puuid(account.get('puuid'))
        if not puuid:
            return 0
        username, tag = account.get('username', ''), account.get('tag', '')

        lock = self._light_sync_locks.setdefault(puuid, asyncio.Lock())
        async with lock:
            min_gap = self.LIGHT_SYNC_FORCE_MIN_INTERVAL if force else self.LIGHT_SYNC_MIN_INTERVAL
            last = self._light_sync_at.get(puuid)
            if last is not None and time.monotonic() - last < min_gap:
                return 0

            try:
                new_total = 0
                coverage = database_manager.get_practice_coverage(puuid)
                practice_due = (force or not coverage or
                                (datetime.now(timezone.utc) - parse_started_at(coverage['through']))
                                .total_seconds() >= self.PRACTICE_SYNC_SECONDS)
                if practice_due:
                    practice_count = await self._ingest_practice_matches(username, tag, puuid)
                    if practice_count is None:
                        return None
                    new_total += practice_count
                reconcile = (force or puuid not in self._light_reconcile_at or
                             time.monotonic() - self._light_reconcile_at[puuid]
                             >= self.LIGHT_RECONCILE_SECONDS)

                for page in range(1, self.LIGHT_SYNC_MAX_PAGES + 1):
                    entries = await self._fetch_stored_page(username, tag, puuid, page)
                    if entries is None:
                        # Keep whatever earlier pages stored, but report the
                        # failure and leave the throttle open for a retry.
                        return None
                    parsed = [r for r in (self.light_row_from_stored_entry(e) for e in entries) if r]
                    known = database_manager.get_known_light_match_ids(
                        puuid, [match_id for match_id, _ in parsed])
                    fresh = [(puuid, match_id, row) for match_id, row in parsed
                             if match_id not in known]
                    written = database_manager.store_player_match_light_bulk(
                        [(puuid, mid, row) for mid, row in parsed])
                    if written != len(parsed):
                        return None
                    new_total += len(fresh)
                    if (len(entries) < self.LIGHT_SYNC_PAGE_SIZE
                            or (not fresh and (not reconcile or page >= self.LIGHT_RECONCILE_PAGES))):
                        break

                if reconcile:
                    self._light_reconcile_at[puuid] = time.monotonic()
                self._light_sync_at[puuid] = time.monotonic()
                if new_total:
                    logging.info(f"Trend sync: stored {new_total} new matches for {username}#{tag}")
                return new_total
            except Exception as e:
                log_error(f"syncing match history for {username}#{tag}", e)
                return None

    def schedule_rich_backfill(self, rows: List[Dict[str, Any]]) -> bool:
        """Analyse a few full matches in the background for trend stats that
        need round data (KAST, first bloods, ...).

        ``rows`` are trend rows lacking round analysis. The newest
        ``RICH_BACKFILL_BATCH`` are fetched (using the bounded SQLite cache) and their stat
        rows recorded; one run at a time, so repeated views can't pile up
        heavy requests. Returns True when a run was started.
        """
        if self._rich_backfill_task and not self._rich_backfill_task.done():
            return False
        candidates = [r for r in rows
                      if r.get('match_id') and r.get('puuid')
                      and r['match_id'] not in self._rich_backfill_failed]
        candidates.sort(key=lambda r: r.get('started_at') or '', reverse=True)
        batch = candidates[:self.RICH_BACKFILL_BATCH]
        if not batch:
            return False
        try:
            self._rich_backfill_task = asyncio.get_running_loop().create_task(
                self._run_rich_backfill(batch))
        except RuntimeError:
            return False
        return True

    async def _run_rich_backfill(self, batch: List[Dict[str, Any]]) -> None:
        linked = database_manager.get_linked_puuids()
        for row in batch:
            match_id = row['match_id']
            try:
                match = await self.get_match_details(match_id)
                stored = 0
                if match:
                    # One fetched match fills in every linked player who was in it.
                    stored = self.record_match_stats_for_players(
                        match, list(linked | {row['puuid']}))
                updated = (database_manager.get_player_match_stats_for_ids(
                    row['puuid'], [match_id]) if stored else {})
                analysis = (updated.get(match_id) or {}).get('extra') or {}
                if (analysis.get('analysis_version') != ANALYSIS_VERSION
                        or not analysis.get('analysis_valid')):
                    # Missing rounds must not monopolize every bounded batch.
                    self._rich_backfill_failed.add(match_id)
            except Exception as e:
                self._rich_backfill_failed.add(match_id)
                log_error(f"backfilling match analysis for {match_id}", e)

    def _record_positions(self, match_data):
        """Reuse full payloads; geometry refresh is asynchronous and optional."""
        from position_geometry import geometry_cache
        from position_store import record
        match_id = self._match_id_of(match_data)
        if match_id:
            try:
                geometry_cache.schedule_refresh()
                record(database_manager, match_id, match_data,
                       side_resolver=self._attacking_team_by_round)
            except Exception as e:
                log_error(f"recording formations for {match_id}", e)

    def record_match_stats_for_players(self, match_data: Dict[str, Any],
                                       puuids: List[str]) -> int:
        """Compute and persist per-match stat rows for the given players.

        Used by the match tracker so one fetched match warms the stats rows of
        every linked player who was in it. Returns the number of rows stored.
        """
        match_id = self._match_id_of(match_data)
        if not match_id:
            return 0

        self._record_positions(match_data)
        entries = []
        light_entries = []
        for puuid in {p for p in puuids if p}:
            try:
                row = self.build_match_stats_row(match_data, puuid)
                if row:
                    entries.append((puuid, match_id, row))
                    # Keep the trend history in step: a match the tracker just
                    # processed shows on /shootytrends without waiting for a sync.
                    light = self.light_row_from_match(match_data, puuid)
                    if light:
                        light_entries.append((puuid, match_id, light))
            except Exception as e:
                log_error(f"recording match stats for {puuid} in {match_id}", e)
        database_manager.store_player_match_light_bulk(light_entries)
        return database_manager.store_player_match_stats_bulk(entries)

    def _calculate_streaks(self, stats: Dict[str, Any]):
        """Calculate win/loss streaks from recent matches"""
        recent_matches = stats.get('recent_matches', [])
        if not recent_matches:
            return
        
        # Sort by most recent first (reverse order since we append chronologically)
        recent_matches.reverse()
        
        current_streak = 0
        current_streak_type = None  # 'win' or 'loss'
        max_win_streak = 0
        max_loss_streak = 0
        temp_win_streak = 0
        temp_loss_streak = 0
        
        for match in recent_matches:
            if match['won']:
                if current_streak_type == 'win':
                    current_streak += 1
                else:
                    current_streak = 1
                    current_streak_type = 'win'
                temp_win_streak += 1
                temp_loss_streak = 0
                max_win_streak = max(max_win_streak, temp_win_streak)
            else:
                if current_streak_type == 'loss':
                    current_streak += 1
                else:
                    current_streak = 1
                    current_streak_type = 'loss'
                temp_loss_streak += 1
                temp_win_streak = 0
                max_loss_streak = max(max_loss_streak, temp_loss_streak)
        
        if current_streak_type == 'win':
            stats['current_win_streak'] = current_streak
            stats['current_loss_streak'] = 0
        else:
            stats['current_loss_streak'] = current_streak
            stats['current_win_streak'] = 0
        
        stats['max_win_streak'] = max_win_streak
        stats['max_loss_streak'] = max_loss_streak
    
    def _calculate_clutch_success_rate(self, stats: Dict[str, Any]) -> float:
        """Calculate overall clutch success rate"""
        total_attempted = sum(stats['clutches_attempted'].values())
        total_won = sum(stats['clutches_won'].values())
        
        if total_attempted > 0:
            return (total_won / total_attempted) * 100
        return 0
    
    def _calculate_performance_ratings(self, stats: Dict[str, Any]) -> Dict[str, str]:
        """Calculate fun performance ratings/badges"""
        ratings = {}
        
        # Fragger rating
        avg_kills = stats.get('avg_kills', 0)
        if avg_kills >= 20:
            ratings['fragger'] = '🔥 Demon Fragger'
        elif avg_kills >= 15:
            ratings['fragger'] = '💀 Elite Fragger'
        elif avg_kills >= 12:
            ratings['fragger'] = '⚡ Solid Fragger'
        else:
            ratings['fragger'] = '🎯 Entry Fragger'
        
        # Support rating
        avg_assists = stats.get('avg_assists', 0)
        if avg_assists >= 8:
            ratings['support'] = '👑 Support King'
        elif avg_assists >= 6:
            ratings['support'] = '🤝 Team Player'
        elif avg_assists >= 4:
            ratings['support'] = '✨ Helper'
        else:
            ratings['support'] = '🔫 Solo Player'
        
        # Survival rating
        survival_rate = stats.get('survival_rate', 0)
        if survival_rate >= 80:
            ratings['survival'] = '🛡️ Untouchable'
        elif survival_rate >= 70:
            ratings['survival'] = '🏃 Escape Artist'
        elif survival_rate >= 60:
            ratings['survival'] = '💪 Survivor'
        else:
            ratings['survival'] = '💥 Risk Taker'
        
        # Accuracy rating
        accuracy = stats.get('accuracy', 0)
        headshot_percentage = stats.get('headshot_percentage', 0)
        if headshot_percentage >= 35:
            ratings['accuracy'] = '🎯 Headshot Machine'
        elif headshot_percentage >= 25:
            ratings['accuracy'] = '🔥 Sharp Shooter'
        elif accuracy >= 70:
            ratings['accuracy'] = '💯 Precise'
        else:
            ratings['accuracy'] = '🌀 Spray Master'
        
        # Clutch rating
        clutch_rate = stats.get('clutch_success_rate', 0)
        total_clutches = sum(stats.get('clutches_won', {}).values())
        if total_clutches >= 5 and clutch_rate >= 60:
            ratings['clutch'] = '🏆 Clutch God'
        elif total_clutches >= 3 and clutch_rate >= 50:
            ratings['clutch'] = '⭐ Clutch King'
        elif total_clutches >= 1:
            ratings['clutch'] = '💎 Clutch Player'
        else:
            ratings['clutch'] = '🎲 Learning Clutches'
        
        return ratings
    
    def get_storage_stats(self) -> Dict[str, Any]:
        """Get storage usage statistics"""
        try:
            henrik_stats = database_manager.get_henrik_storage_stats()

            return {
                'stored_matches': henrik_stats.get('stored_matches', 0),
                'stored_player_stats': henrik_stats.get('stored_player_stats', 0),
                'stored_accounts': henrik_stats.get('stored_accounts', 0),
                'matches_size_mb': henrik_stats.get('matches_size_mb', 0),
                'player_stats_size_mb': henrik_stats.get('player_stats_size_mb', 0),
                'accounts_size_mb': henrik_stats.get('accounts_size_mb', 0),
                'total_size_mb': sum([
                    henrik_stats.get('matches_size_mb', 0),
                    henrik_stats.get('player_stats_size_mb', 0),
                    henrik_stats.get('accounts_size_mb', 0)
                ])
            }
        except Exception as e:
            logging.error(f"Error getting storage stats: {e}")
            return {
                'stored_matches': 0, 'stored_player_stats': 0, 'stored_accounts': 0,
                'matches_size_mb': 0, 'player_stats_size_mb': 0, 'accounts_size_mb': 0,
                'total_size_mb': 0
            }

# Global Valorant client instance
_valorant_client_instance: Optional[ValorantClient] = None

def get_valorant_client() -> ValorantClient:
    """Get the global Valorant client instance."""
    global _valorant_client_instance
    if _valorant_client_instance is None:
        _valorant_client_instance = ValorantClient()
    return _valorant_client_instance

async def close_valorant_client() -> None:
    """Close the global Valorant client session."""
    global _valorant_client_instance
    if _valorant_client_instance is not None:
        await _valorant_client_instance.close()
        _valorant_client_instance = None

# Maintain backward compatibility
valorant_client = get_valorant_client()