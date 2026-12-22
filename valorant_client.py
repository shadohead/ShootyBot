import asyncio
import logging
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Collection, Optional, Dict, Any, List, Tuple
import discord
import match_failures
import position_store
import replay_store
from data_manager import data_manager
from config import (HENRIK_API_KEY, VALORANT_REGION, HENRIK_REQUESTS_PER_MINUTE,
                    HENRIK_FOLLOW_SERVER_LIMIT, TRENDS_SYNC_INTERVAL_HOURS)
from round_replay import played_rounds
from utils import log_error, parse_henrik_timestamp
from api_clients import BaseAPIClient, RateLimitInfo, APIResponse
from database import database_manager
from match_backfill import MatchBackfill
from position_geometry import geometry_cache
from trends import (ANALYSIS_VERSION, ROUND_MODES, needs_analysis, normalize_mode,
                    parse_started_at)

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
        # Henrik API rate limits per key tier: Basic = 30 req/min, Advanced = 90.
        # Unless HENRIK_REQUESTS_PER_MINUTE pins it, the cap follows the limit
        # Henrik reports for this key after the first response.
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
        self.follow_server_limit = HENRIK_FOLLOW_SERVER_LIMIT

        # Stat-trend sync bookkeeping (see sync_light_matches)
        self._light_sync_at: Dict[str, float] = {}
        self._light_reconcile_at: Dict[str, float] = {}
        self._light_sync_locks: Dict[str, asyncio.Lock] = {}
        self.backfill = MatchBackfill(self)

        if HENRIK_API_KEY:
            pace = (f"{HENRIK_REQUESTS_PER_MINUTE} req/min until Henrik reports the key's limit"
                    if self.follow_server_limit else f"{HENRIK_REQUESTS_PER_MINUTE} req/min")
            logging.info(f"Using Henrik API with key ({pace}, region {self.region})")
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
                match_history = [played_rounds(m) for m in self._unwrap(response) or []]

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

            match_data = await self.fetch_match(match_id)
            if match_data:
                database_manager.store_match(match_id, match_data)
            return match_data
        except Exception as e:
            log_error(f"fetching match details for {match_id}", e)
            return None

    async def fetch_match(self, match_id: str) -> Optional[Dict[str, Any]]:
        """One full match straight from Henrik, stored nowhere.

        None when Henrik answers that it has no such match. Raises when it
        gives no answer about the match: an outage, the rate limit, the key.
        """
        response = await self.get(f'v2/match/{match_id}', use_cache=False)
        if response.success:
            match_data = self._unwrap(response)
            if isinstance(match_data, dict) and match_data.get('is_available', True):
                return played_rounds(match_data) or None
            return None
        logging.warning(f"Match details fetch failed for {match_id}: {response.status_code}")
        if response.status_code in (401, 403, 408, 429) or response.status_code >= 500:
            raise RuntimeError(f"Henrik answered {response.status_code}")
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
        None when the player isn't in the match. Uses the round analysis
        (KAST/FK/FD/MK checked against tracker.gg) when complete round data
        is present; without it the round-derived fields are None, never
        estimated.
        """
        all_players = match.get('players', {}).get('all_players', [])
        player_data = next((p for p in all_players if p.get('puuid') == player_puuid), None)
        if not player_data:
            return None

        metadata = match.get('metadata', {})
        pstats = player_data.get('stats', {})
        won = self._match_result(match.get('teams'), player_data.get('team'))
        started = parse_henrik_timestamp(metadata.get('game_start'))

        # Unknown stays unknown: a missing or all-null ability block is not
        # "cast nothing", and a partial one would undercount.
        ability = player_data.get('ability_casts') or {}
        casts = [ability.get(k) for k in ('c_cast', 'q_cast', 'e_cast', 'x_cast')]
        ability_total = (sum(casts) if all(
            isinstance(c, (int, float)) and not isinstance(c, bool) for c in casts) else None)

        row = {
            'mode': (metadata.get('mode_id') or metadata.get('mode') or metadata.get('queue') or '').lower() or None,
            'map': metadata.get('map', 'Unknown'),
            'agent': player_data.get('character', 'Unknown'),
            'started_at': started.isoformat() if started else None,
            'won': won,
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
            # Never measured: the payload carries hits (head/body/leg) but no
            # shots fired, so shot accuracy cannot be computed.
            'shots_hit': None,
            'shots_fired': None,
            'clutches_attempted': {'1v1': 0, '1v2': 0, '1v3': 0, '1v4': 0, '1v5': 0},
            'clutches_won': {'1v1': 0, '1v2': 0, '1v3': 0, '1v4': 0, '1v5': 0},
            'weapon_kills': {},
            'extra': {
                'analysis_version': ANALYSIS_VERSION,
                'analysis_valid': False,
                'observed_rounds': 0,
                'only_played_rounds': True,     # see database._trend_row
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
                # Counted from the rounds (damage between teammates, the
                # per-round was_afk flag); None until they are measured. The
                # match-level behavior block is a fractional summary in units
                # the API does not document, so it is not used.
                'friendly_fire_damage': None,
                'friendly_fire_received': None,
                'afk_rounds': None,
                # None (not 0) when the API omitted ability data, so consumers
                # can tell "cast nothing" apart from "unknown"
                'ability_casts': ability_total,
                # Attack / defense split (see _attacking_team_by_round). The
                # key's presence marks a row as carrying side analysis.
                'atk_rounds': 0, 'atk_wins': 0, 'atk_kills': 0, 'atk_deaths': 0,
                'def_rounds': 0, 'def_wins': 0, 'def_kills': 0, 'def_deaths': 0,
            },
        }

        self._compute_round_stats(match, player_data, player_puuid, row)
        return row

    @staticmethod
    def _match_result(teams: Any, team: Any) -> Optional[int]:
        """1 for a win, 0 for a loss, None when the game was not decided.

        Neither side having ``has_won`` is a draw, which is not a loss; an
        unknown team or a missing teams block is undecided too.
        """
        teams = teams if isinstance(teams, dict) else {}
        team_key = str(team or '').lower()
        own = teams.get(team_key) if team_key in ('red', 'blue') else None
        if not isinstance(own, dict) or own.get('has_won') is None:
            return None
        other = teams.get('blue' if team_key == 'red' else 'red') or {}
        if own.get('has_won') or other.get('has_won'):
            return 1 if own.get('has_won') else 0
        return None

    # Extras that only the rounds can measure: None (never 0) when the round
    # data could not be analysed.
    _ROUND_EXTRAS = (
        'plants', 'defuses', 'ninja_defuses', 'money_spent', 'loadout_value_total',
        'rounds_with_economy', 'most_expensive_death', 'fastest_kill_ms',
        'longest_kill_distance', 'friendly_fire_damage', 'friendly_fire_received',
        'afk_rounds',
        'atk_rounds', 'atk_wins', 'atk_kills', 'atk_deaths',
        'def_rounds', 'def_wins', 'def_kills', 'def_deaths',
    )
    # A teammate must kill your killer within this long for the death to
    # count as traded (KAST). A documented definition choice.
    TRADE_WINDOW_MS = 3000

    @staticmethod
    def _normalize_kill_events(round_data: Dict[str, Any],
                               players: Dict[str, Dict]) -> List[Dict[str, Any]]:
        """Every death event of one round, normalized once, in time order.

        ``enemy_kill`` marks the events that count as a kill: the killer is
        someone other than the victim and, where both teams are known, plays
        for the other team. Self-deaths (fall damage, own utility, the spike)
        and team kills stay in the list because they are still deaths, but
        every kill-based metric must read ``enemy_kill`` and never the
        round's own ``kills`` field, which counts self-deaths as kills.

        ``assistants`` holds the official assistant puuids. v2/v3 payloads
        name the key ``assistant_puuid``; v4 and older fixtures use ``puuid``.
        Events with equal timestamps keep their payload order.
        """
        def team_of(puuid: Any, fallback: Any) -> str:
            return str((players.get(puuid) or {}).get('team') or fallback or '').lower()

        events = []
        for player_round in round_data.get('player_stats') or []:
            owner = player_round.get('player_puuid')
            for kill_event in player_round.get('kill_events') or []:
                killer = kill_event.get('killer_puuid') or owner
                victim = kill_event.get('victim_puuid')
                killer_team = team_of(killer, kill_event.get('killer_team'))
                victim_team = team_of(victim, kill_event.get('victim_team'))
                same_team = bool(killer_team) and killer_team == victim_team
                assistants = []
                for assistant in kill_event.get('assistants') or []:
                    if isinstance(assistant, dict):
                        assistant = assistant.get('assistant_puuid') or assistant.get('puuid')
                    if assistant:
                        assistants.append(assistant)
                events.append({
                    'killer_puuid': killer,
                    'victim_puuid': victim,
                    'kill_time': kill_event.get('kill_time_in_round') or 0,
                    'enemy_kill': bool(killer) and killer != victim and not same_team,
                    'assistants': assistants,
                    'event': kill_event,
                })
        events.sort(key=lambda e: e['kill_time'])
        return events

    @classmethod
    def enemy_kills_by_round(cls, match: Dict[str, Any]) -> List[Dict[str, int]]:
        """Per round, how many enemies each player killed ({puuid: kills}).

        The one kill count every multikill figure uses, so the recap and the
        stored rows cannot disagree.
        """
        all_players = (match.get('players') or {}).get('all_players') or []
        players = {p['puuid']: p for p in all_players if p.get('puuid')}
        result = []
        for round_data in match.get('rounds') or []:
            counts: Dict[str, int] = defaultdict(int)
            for event in cls._normalize_kill_events(round_data, players):
                if event['enemy_kill']:
                    counts[event['killer_puuid']] += 1
            result.append(dict(counts))
        return result

    @staticmethod
    def _real_defuse_time(round_data: Dict[str, Any]) -> Optional[float]:
        """Round time (ms) of a confirmed spike defuse, else None.

        Henrik fills every round's ``defuse_events`` with time 0 and no actor
        when nothing happened, so a defuse is real only when ``bomb_defused``
        says so or, without the flag, an actor exists.
        """
        defuse = round_data.get('defuse_events') or {}
        flag = round_data.get('bomb_defused')
        real = flag if isinstance(flag, bool) else bool(defuse.get('defused_by'))
        when = defuse.get('defuse_time_in_round')
        if (not real or isinstance(when, bool) or not isinstance(when, (int, float))
                or when <= 0):
            return None
        return when

    def _compute_round_stats(self, match: Dict[str, Any], player_data: Dict[str, Any],
                             player_puuid: str, row: Dict[str, Any]) -> None:
        """Round-by-round analysis for one match: KAST, FK/FD, multikills,
        survival, clutches, side splits, pistol/eco rounds, kill records,
        weapon kills, friendly fire and AFK rounds.

        Every kill-based metric reads the round's normalized enemy kills (see
        _normalize_kill_events). Deaths and survival read every death event,
        self-deaths included.
        """
        all_players = match.get('players', {}).get('all_players', [])
        players = {p['puuid']: p for p in all_players if p.get('puuid')}

        rounds_data = match.get('rounds') or []
        # Require the complete reported round list with the player in every
        # round. Partial or absent payloads cannot certify zeros or use the
        # full scoreboard rounds as a denominator.
        observed = len(rounds_data)
        extra = row['extra']
        extra['observed_rounds'] = observed
        valid = (normalize_mode(row.get('mode')) in ROUND_MODES
                 and observed > 0 and observed == row.get('rounds_played')
                 and all(any(pr.get('player_puuid') == player_puuid
                             for pr in (r.get('player_stats') or []))
                         for r in rounds_data))
        extra['analysis_valid'] = valid
        if not valid:
            for field in self._ROUND_COUNTERS:
                row[field] = None
            for field in self._ROUND_EXTRAS:
                extra[field] = None
            return
        extra['sides_analysed'] = True
        half = self._HALF_LENGTH.get(normalize_mode(row.get('mode')))
        pistol_indexes = (0, half) if half else ()
        if not pistol_indexes:
            row['pistol_rounds_won'] = row['pistol_rounds_played'] = None

        def team_of(puuid: Any, fallback: Any = None) -> str:
            return str((players.get(puuid) or {}).get('team') or fallback or '').lower()

        player_team = team_of(player_puuid)
        attackers = self._attacking_team_by_round(rounds_data, players, row.get('mode'))
        weapon_kills = row.setdefault('weapon_kills', {})
        friendly_fire_dealt = friendly_fire_received = afk_rounds = 0
        damage_measured = afk_measured = False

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

            # One normalized pass over the round's death events. Kills are
            # enemy kills only; deaths and survival count every event.
            kill_events = self._normalize_kill_events(round_data, players)
            enemy_kills = [e for e in kill_events if e['enemy_kill']]
            round_kills = defaultdict(int)
            round_assists = defaultdict(int)
            round_deaths = defaultdict(int)
            for event in kill_events:
                if event['victim_puuid'] in players:
                    round_deaths[event['victim_puuid']] += 1
                # Official assists count wherever they are recorded, including
                # on a self-death event (they reconcile with the scoreboard).
                for assist_puuid in event['assistants']:
                    if assist_puuid in players:
                        round_assists[assist_puuid] += 1
            for event in enemy_kills:
                round_kills[event['killer_puuid']] += 1
                if event['killer_puuid'] == player_puuid:
                    self._track_kill_records(event['event'], player_puuid, extra)
                    weapon_name = self._extract_weapon_name(event['event'])
                    if weapon_name:
                        weapon_kills[weapon_name] = weapon_kills.get(weapon_name, 0) + 1
            survived = round_deaths[player_puuid] == 0

            if side:
                extra[f'{side}_kills'] += round_kills[player_puuid]
                extra[f'{side}_deaths'] += round_deaths[player_puuid]

            # Multi-kills: enemies killed this round
            kills_in_round = round_kills[player_puuid]
            if kills_in_round >= 5:
                row['multikills_5k'] += 1
            elif kills_in_round == 4:
                row['multikills_4k'] += 1
            elif kills_in_round == 3:
                row['multikills_3k'] += 1
            elif kills_in_round == 2:
                row['multikills_2k'] += 1

            # First kill and first death: the round's first enemy kill
            if enemy_kills:
                if enemy_kills[0]['killer_puuid'] == player_puuid:
                    row['first_bloods'] += 1
                if enemy_kills[0]['victim_puuid'] == player_puuid:
                    row['first_deaths'] += 1

            if survived:
                row['rounds_survived'] += 1

            # KAST: Kill, Assist, Survived, or Traded
            kast_qualified = (kills_in_round > 0 or round_assists[player_puuid] > 0
                              or survived)
            if not kast_qualified and player_team:
                # Trade: a teammate killed our killer shortly after our death
                for death in kill_events:
                    if death['victim_puuid'] != player_puuid:
                        continue
                    if any(event['victim_puuid'] == death['killer_puuid']
                           and team_of(event['killer_puuid']) == player_team
                           and 0 < event['kill_time'] - death['kill_time'] <= self.TRADE_WINDOW_MS
                           for event in enemy_kills):
                        kast_qualified = True
                        break

            if kast_qualified:
                row['kast_rounds'] += 1

            # Clutch detection: did we end up the last one standing on our
            # team with enemies still alive? Counted at the moment the
            # situation starts (teammate deaths only come from kill events,
            # so spike-detonation deaths are approximated), and never after
            # a defuse has already decided the round.
            if player_team and kill_events:
                self._detect_clutch(kill_events, players, player_puuid,
                                    player_team, team_won_round, row,
                                    self._real_defuse_time(round_data))

            # Spike plants / defuses (including "ninja" defuses with enemies alive)
            self._track_spike_events(round_data, players, player_puuid, player_team, extra)

            # Pistol / eco round tracking (queryable extras for fun statlines)
            if round_num in pistol_indexes:
                row['pistol_rounds_played'] += 1
                if team_won_round:
                    row['pistol_rounds_won'] += 1

            for player_round in round_events:
                owner = player_round.get('player_puuid')
                is_self = owner == player_puuid
                if is_self:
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
                    if isinstance(player_round.get('was_afk'), bool):
                        afk_measured = True
                        afk_rounds += 1 if player_round['was_afk'] else 0

                # Friendly fire: damage between teammates, never self-damage
                damage_events = player_round.get('damage_events')
                if not player_team or not isinstance(damage_events, list):
                    continue
                damage_measured = True
                if not is_self and team_of(owner, player_round.get('player_team')) != player_team:
                    continue
                for damage_event in damage_events:
                    receiver = damage_event.get('receiver_puuid')
                    damage = damage_event.get('damage') or 0
                    if is_self:
                        if (receiver != player_puuid and
                                team_of(receiver, damage_event.get('receiver_team')) == player_team):
                            friendly_fire_dealt += damage
                    elif receiver == player_puuid:
                        friendly_fire_received += damage

        extra['friendly_fire_damage'] = friendly_fire_dealt if damage_measured else None
        extra['friendly_fire_received'] = friendly_fire_received if damage_measured else None
        extra['afk_rounds'] = afk_rounds if afk_measured else None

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
        the player's own enemy kills (never a self-death)."""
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
                       row: Dict[str, Any], defuse_time: Optional[float] = None) -> None:
        """Record a 1vN clutch attempt (and win) if the player became the last
        alive on their team during this round.

        Every death counts toward who is alive, self-deaths included. A
        defuse decides the round, so deaths after ``defuse_time`` cannot open
        a clutch (those kills still count in the ordinary kill totals).
        """
        alive = set(players)
        clutch_size = 0
        for event in sorted(all_kill_events, key=lambda e: e['kill_time']):
            if defuse_time is not None and event['kill_time'] > defuse_time:
                break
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

    def aggregate_match_rows(self, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Fold per-match stat rows (newest first) into the aggregate stats dict
        consumed by the stats/leaderboard/comparison commands.

        Every rate comes from summed counts, and a rate with no measured
        denominator is None (rendered as "-"), never 0.
        """
        if not rows:
            return {}

        clutch_keys = ('1v1', '1v2', '1v3', '1v4', '1v5')
        stats = {
            'total_matches': 0,
            'analysed_matches': 0,
            'wins': 0,
            'losses': 0,
            'undecided_matches': 0,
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
            # Per-round stats only pool matches that have a round count (and,
            # for ACS, a recorded score) to divide by.
            'round_score': 0,
            'scored_rounds': 0,
            'round_damage_made': 0,
            'round_damage_received': 0,
            'kast_rounds': 0,
            'maps_played': {},
            'agents_played': {},
            'recent_matches': [],
            'multikills': {'2k': 0, '3k': 0, '4k': 0, '5k': 0},
            'clutches_attempted': {key: 0 for key in clutch_keys},
            'clutches_won': {key: 0 for key in clutch_keys},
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
            # Summed over the matches that measured them; None when none did.
            'plants': None,
            'defuses': None,
            'ninja_defuses': None,
            'money_spent': None,
            'friendly_fire_damage': None,
            'afk_rounds': None,
            'ability_casts': None,
            'fastest_kill_ms': 0,
            'longest_kill_distance': 0,
            'most_expensive_death': 0,
        }

        for row in rows:
            stats['total_matches'] += 1

            kills = row.get('kills', 0) or 0
            deaths = row.get('deaths', 0) or 0
            assists = row.get('assists', 0) or 0
            score = row.get('score')
            damage_made = row.get('damage_made', 0) or 0
            damage_received = row.get('damage_received', 0) or 0
            rounds_played = row.get('rounds_played', 0) or 0

            stats['total_kills'] += kills
            stats['total_deaths'] += deaths
            stats['total_assists'] += assists
            stats['total_headshots'] += row.get('headshots', 0) or 0
            stats['total_bodyshots'] += row.get('bodyshots', 0) or 0
            stats['total_legshots'] += row.get('legshots', 0) or 0
            stats['total_score'] += score or 0
            stats['total_damage_made'] += damage_made
            stats['total_damage_received'] += damage_received
            stats['total_rounds'] += rounds_played
            if rounds_played > 0:
                stats['round_damage_made'] += damage_made
                stats['round_damage_received'] += damage_received
                # A legacy row without a score has no ACS; it is left out
                # rather than estimated from kills and damage.
                if score is not None:
                    stats['round_score'] += score
                    stats['scored_rounds'] += rounds_played
            analysis = row.get('extra') or {}
            current = analysis.get('analysis_version') == ANALYSIS_VERSION
            measured = bool(current and analysis.get('analysis_valid'))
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

            # 1 = win, 0 = loss, anything else (a draw, an unknown team) is
            # undecided and counts for neither.
            won = row.get('won')
            result = True if won == 1 else False if won == 0 else None
            if result is True:
                stats['wins'] += 1
            elif result is False:
                stats['losses'] += 1
            else:
                stats['undecided_matches'] += 1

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

            for clutch_key in clutch_keys:
                stats['clutches_attempted'][clutch_key] += (
                    (row.get('clutches_attempted') or {}).get(clutch_key, 0) or 0)
                stats['clutches_won'][clutch_key] += (
                    (row.get('clutches_won') or {}).get(clutch_key, 0) or 0)

            for weapon, count in (row.get('weapon_kills') or {}).items():
                stats['weapon_kills'][weapon] = stats['weapon_kills'].get(weapon, 0) + count

            # Fold the extra statlines. The round-derived ones only come from
            # measured rows; ability casts are a match-level field, so any row
            # of the current analysis version that knows them counts.
            extra = analysis if measured else {}
            for extra_key in ('plants', 'defuses', 'ninja_defuses', 'money_spent',
                              'friendly_fire_damage', 'afk_rounds'):
                if extra.get(extra_key) is not None:
                    stats[extra_key] = (stats[extra_key] or 0) + extra[extra_key]
            if current and analysis.get('ability_casts') is not None:
                stats['ability_casts'] = (stats['ability_casts'] or 0) + analysis['ability_casts']
            fastest = extra.get('fastest_kill_ms') or 0
            if fastest and (stats['fastest_kill_ms'] == 0 or fastest < stats['fastest_kill_ms']):
                stats['fastest_kill_ms'] = fastest
            stats['longest_kill_distance'] = max(
                stats['longest_kill_distance'], extra.get('longest_kill_distance') or 0)
            stats['most_expensive_death'] = max(
                stats['most_expensive_death'], extra.get('most_expensive_death') or 0)

            # Agent performance tracking ('decided' is the win-rate denominator)
            agent_stats = stats['agent_performance'].setdefault(agent_name, {
                'matches': 0, 'decided': 0, 'wins': 0, 'kills': 0, 'deaths': 0,
                'assists': 0, 'damage': 0, 'score': 0
            })
            agent_stats['matches'] += 1
            if result is not None:
                agent_stats['decided'] += 1
            if result:
                agent_stats['wins'] += 1
            agent_stats['kills'] += kills
            agent_stats['deaths'] += deaths
            agent_stats['assists'] += assists
            agent_stats['damage'] += damage_made
            agent_stats['score'] += score or 0

            # Map performance tracking. 'round_damage' / 'rounds' is the map's
            # ADR: damage only from the matches that have a round count.
            map_stats = stats['map_performance'].setdefault(map_name, {
                'matches': 0, 'decided': 0, 'wins': 0, 'kills': 0, 'deaths': 0,
                'damage': 0, 'rounds': 0, 'round_damage': 0
            })
            map_stats['matches'] += 1
            if result is not None:
                map_stats['decided'] += 1
            if result:
                map_stats['wins'] += 1
            map_stats['kills'] += kills
            map_stats['deaths'] += deaths
            map_stats['damage'] += damage_made
            if rounds_played > 0:
                map_stats['rounds'] += rounds_played
                map_stats['round_damage'] += damage_made

            stats['recent_matches'].append({
                'map': map_name,
                'agent': agent_name,
                'kills': kills,
                'deaths': deaths,
                'assists': assists,
                'score': score or 0,
                'damage_made': damage_made,
                'damage_received': damage_received,
                'rounds_played': rounds_played,
                # True = win, False = loss, None = undecided (a draw)
                'won': result
            })

        # Calculate win/loss streaks
        self._calculate_streaks(stats)

        # Calculate derived stats
        self._finalize_aggregate_stats(stats)

        return stats

    @staticmethod
    def _percentage(part: float, whole: float) -> Optional[float]:
        """``part / whole`` as a percentage, None when nothing was measured."""
        return (part / whole) * 100 if whole else None

    def _finalize_aggregate_stats(self, stats: Dict[str, Any]) -> None:
        """Compute all derived/percentage stats from accumulated totals.

        A stat whose denominator was never measured is None, never 0.
        """
        if stats['total_matches'] <= 0:
            return

        pct = self._percentage
        round_total = stats['total_rounds']
        measured_rounds = stats['total_rounds_played']

        # Win rate over decided games: a draw is neither a win nor a loss.
        stats['decided_matches'] = stats['wins'] + stats['losses']
        stats['win_rate'] = pct(stats['wins'], stats['decided_matches'])
        stats['avg_kills'] = stats['total_kills'] / stats['total_matches']
        stats['avg_deaths'] = stats['total_deaths'] / stats['total_matches']
        stats['avg_assists'] = stats['total_assists'] / stats['total_matches']
        stats['avg_score'] = stats['total_score'] / stats['total_matches']
        stats['avg_damage_made'] = stats['total_damage_made'] / stats['total_matches']
        stats['avg_damage_received'] = stats['total_damage_received'] / stats['total_matches']

        stats['clutch_success_rate'] = self._calculate_clutch_success_rate(stats)

        # Round-analysis rates, over the rounds that were analysed
        stats['first_blood_rate'] = pct(stats['first_bloods'], measured_rounds)
        stats['survival_rate'] = pct(stats['rounds_survived'], measured_rounds)
        stats['kast_percentage'] = pct(stats['kast_rounds'], measured_rounds)
        stats['pistol_win_rate'] = pct(stats['pistol_rounds_won'], stats['pistol_rounds_played'])
        stats['eco_win_rate'] = pct(stats['eco_rounds_won'], stats['eco_rounds_played'])
        # Opening duels won: first kills against first kills plus first deaths
        stats['entry_success_rate'] = pct(stats['first_bloods'],
                                          stats['first_bloods'] + stats['first_deaths'])

        # Accuracy (shots hit / shots fired). The payload has no shots fired,
        # so this stays None until a data source measures it.
        stats['accuracy'] = pct(stats['total_shots_hit'], stats['total_shots_fired'])

        # DD (Damage Delta) - per-round difference between damage dealt and received
        stats['damage_delta_per_round'] = (
            (stats['round_damage_made'] - stats['round_damage_received']) / round_total
            if round_total else None)
        stats['adr'] = stats['round_damage_made'] / round_total if round_total else None

        # ACS (Average Combat Score): combat score per round, the same
        # definition as trends.py and the recap
        stats['acs'] = (stats['round_score'] / stats['scored_rounds']
                        if stats['scored_rounds'] else None)

        if stats['total_deaths'] > 0:
            stats['kd_ratio'] = stats['total_kills'] / stats['total_deaths']
            stats['kda_ratio'] = (stats['total_kills'] + stats['total_assists']) / stats['total_deaths']
        else:
            stats['kd_ratio'] = float(stats['total_kills'])
            stats['kda_ratio'] = float(stats['total_kills'] + stats['total_assists'])

        # Plus/Minus (+/-) - kills minus deaths
        stats['plus_minus'] = stats['total_kills'] - stats['total_deaths']

        total_shots = stats['total_headshots'] + stats['total_bodyshots'] + stats['total_legshots']
        stats['headshot_percentage'] = pct(stats['total_headshots'], total_shots)

        # Ratings read the derived stats above, so they come last.
        stats['performance_ratings'] = self._calculate_performance_ratings(stats)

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
        team_key = str(player.get('team') or '').lower()
        won = self._match_result(match.get('teams'), team_key)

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

    def schedule_rich_backfill(self, rows: List[Dict[str, Any]]) -> None:
        """Have the background analysis of past games (``match_backfill``) take
        the newest of these trend rows first: a card is waiting for them."""
        self.backfill.ask(rows)

    async def analyse_match(self, match_id: str, puuids: Collection[str]) -> bool:
        """Analyse one past match for ``puuids``, keeping everything the stats
        and replays need of it but not the raw payload.

        False when the match can't give all of them a full analysis. That is
        noted in ``match_failures``, so it isn't asked for again soon. Raises
        when Henrik gave no answer, which says nothing about the match.
        """
        match = (await asyncio.to_thread(database_manager.get_stored_match, match_id, touch=False)
                 or await self.fetch_match(match_id))
        return await asyncio.to_thread(self._analyse_payload, match_id, match, puuids)

    def _analyse_payload(self, match_id: str, match: Optional[Dict[str, Any]],
                         puuids: Collection[str]) -> bool:
        complete = False
        if match:
            try:
                geometry_cache.refresh()    # the payload won't be there to do this again
                self.record_match_stats_for_players(match, puuids)
                # One player at a time, to never hold the database for long.
                complete = not any(row['match_id'] == match_id and needs_analysis(row)
                                   for puuid in puuids
                                   for row in database_manager.get_trend_rows([puuid]))
            except Exception as e:
                log_error(f"analysing past match {match_id}", e)
        if not complete:
            match_failures.record(database_manager, match_id)
        return complete

    def _record_positions(self, match_data):
        """Reuse full payloads; geometry refresh is asynchronous and optional."""
        match_id = self._match_id_of(match_data)
        if match_id:
            try:
                geometry_cache.schedule_refresh()
                position_store.record(database_manager, match_id, match_data,
                                      side_resolver=self._attacking_team_by_round)
            except Exception as e:
                log_error(f"recording formations for {match_id}", e)
            try:
                if not replay_store.is_current(database_manager, match_id):
                    replay_store.record(database_manager, match_id, match_data,
                                        self._attacking_team_by_round)
            except Exception as e:
                log_error(f"recording the replay of {match_id}", e)

    async def get_replay(self, match_id: str) -> Optional[Dict[str, Any]]:
        """A match's compact round replay: the saved one, else built from the
        cached payload, else from one detail request. None without rounds."""
        replay = await asyncio.to_thread(replay_store.load, database_manager, match_id)
        if replay is None:
            match = await self.get_match_details(match_id)
            if match:
                replay = await asyncio.to_thread(
                    replay_store.record, database_manager, match_id, match,
                    self._attacking_team_by_round)
        return replay

    @staticmethod
    def _analysed(puuid: str, match_id: str) -> bool:
        row = database_manager.get_player_match_stats_for_ids(puuid, [match_id]).get(match_id)
        return bool(row and row['extra'].get('analysis_valid'))

    def record_match_stats_for_players(self, match_data: Dict[str, Any],
                                       puuids: Collection[str]) -> int:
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
                    # Henrik sometimes answers with less than the time before.
                    if row['extra'].get('analysis_valid') or not self._analysed(puuid, match_id):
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
        """Calculate win/loss streaks from recent matches.

        ``recent_matches`` is newest first and stays that way (it is displayed
        in that order); streaks walk a reversed copy, oldest to newest. An
        undecided game (a draw) ends a streak without starting one.
        """
        recent_matches = stats.get('recent_matches', [])
        if not recent_matches:
            return

        current_streak = 0
        current_streak_type = None  # 'win', 'loss' or None after a draw
        max_win_streak = 0
        max_loss_streak = 0

        for match in reversed(recent_matches):
            won = match.get('won')
            if won is None:
                current_streak = 0
                current_streak_type = None
                continue
            streak_type = 'win' if won else 'loss'
            if current_streak_type == streak_type:
                current_streak += 1
            else:
                current_streak = 1
                current_streak_type = streak_type
            if won:
                max_win_streak = max(max_win_streak, current_streak)
            else:
                max_loss_streak = max(max_loss_streak, current_streak)

        stats['current_win_streak'] = current_streak if current_streak_type == 'win' else 0
        stats['current_loss_streak'] = current_streak if current_streak_type == 'loss' else 0
        stats['max_win_streak'] = max_win_streak
        stats['max_loss_streak'] = max_loss_streak

    def _calculate_clutch_success_rate(self, stats: Dict[str, Any]) -> Optional[float]:
        """Overall clutch success rate (1v1 through 1v5); None with no attempts."""
        total_attempted = sum(stats['clutches_attempted'].values())
        total_won = sum(stats['clutches_won'].values())
        return self._percentage(total_won, total_attempted)

    def _calculate_performance_ratings(self, stats: Dict[str, Any]) -> Dict[str, str]:
        """Calculate fun performance ratings/badges.

        A badge is only awarded from measured inputs: no survival or clutch
        badge without analysed rounds, and no accuracy verdict without shot
        data.
        """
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
        survival_rate = stats.get('survival_rate')
        if survival_rate is None:
            pass
        elif survival_rate >= 80:
            ratings['survival'] = '🛡️ Untouchable'
        elif survival_rate >= 70:
            ratings['survival'] = '🏃 Escape Artist'
        elif survival_rate >= 60:
            ratings['survival'] = '💪 Survivor'
        else:
            ratings['survival'] = '💥 Risk Taker'

        # Accuracy rating. Headshot share is measured (head / all hits); the
        # shot-accuracy tiers need shots fired, which the data does not have,
        # so without it nobody is called precise or a spray master.
        accuracy = stats.get('accuracy')
        headshot_percentage = stats.get('headshot_percentage')
        if headshot_percentage is not None and headshot_percentage >= 35:
            ratings['accuracy'] = '🎯 Headshot Machine'
        elif headshot_percentage is not None and headshot_percentage >= 25:
            ratings['accuracy'] = '🔥 Sharp Shooter'
        elif accuracy is not None and headshot_percentage is not None:
            ratings['accuracy'] = '💯 Precise' if accuracy >= 70 else '🌀 Spray Master'

        # Clutch rating
        if stats.get('analysed_matches', 0) > 0:
            clutch_rate = stats.get('clutch_success_rate') or 0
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