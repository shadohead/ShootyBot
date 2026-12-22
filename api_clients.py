"""Base classes for external API clients."""

import asyncio
import aiohttp
import logging
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional, List, TypeVar, Generic
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass

from utils import log_error, async_retry


T = TypeVar('T')

# Requests of Henrik's minute that work nobody is waiting for leaves alone, so
# the live match tracker and the cards always have room. The stats site's
# exporter and the analysis of past games (match_backfill) both honour it.
RATE_RESERVE = 25


@dataclass
class RateLimitInfo:
    """Information about API rate limits."""
    requests_per_second: float
    requests_per_minute: int
    requests_per_hour: int
    burst_limit: int = 5
    current_requests: int = 0
    reset_time: Optional[datetime] = None


class APIResponse(Generic[T]):
    """Wrapper for API responses with metadata."""
    
    def __init__(self, data: T, status_code: int, headers: Dict[str, str] = None,
                 rate_limit_info: RateLimitInfo = None, cached: bool = False):
        self.data = data
        self.status_code = status_code
        self.headers = headers or {}
        self.rate_limit_info = rate_limit_info
        self.cached = cached
        self.timestamp = datetime.now(timezone.utc)
    
    @property
    def success(self) -> bool:
        """Check if the response was successful."""
        return 200 <= self.status_code < 300
    
    @property
    def rate_limited(self) -> bool:
        """Check if the response indicates rate limiting."""
        return self.status_code == 429


class BaseAPIClient(ABC):
    """Abstract base class for external API clients."""
    
    def __init__(self, base_url: str, api_key: Optional[str] = None,
                 rate_limit: RateLimitInfo = None, timeout: int = 30):
        self.base_url = base_url.rstrip('/')
        self.api_key = api_key
        self.rate_limit = rate_limit or RateLimitInfo(1.0, 60, 3600)
        self.timeout = timeout
        self.logger = logging.getLogger(self.__class__.__name__)
        
        # Session and caching
        self._session: Optional[aiohttp.ClientSession] = None
        self._cache: Dict[str, Any] = {}
        self._cache_ttl: Dict[str, datetime] = {}
        self._request_times: List[datetime] = []
        self._requests_since_cache_sweep = 0

        # Server-reported rate limit state (from response headers)
        self._server_requests_remaining: Optional[int] = None
        self._server_limit_resets_at: Optional[datetime] = None
        # When set, the per-minute cap follows the limit the server reports
        # for this key instead of staying at the configured guess.
        self.follow_server_limit = False
        # Requests left untouched in the server's window, so another client
        # sharing the key (the bot, while the site export runs) always has room.
        self.rate_reserve = 0
        
    async def __aenter__(self):
        """Async context manager entry."""
        await self._ensure_session()
        return self
    
    async def __aexit__(self, _exc_type, _exc_val, _exc_tb):
        """Async context manager exit."""
        await self.close()
    
    async def _ensure_session(self) -> None:
        """Ensure aiohttp session is created."""
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(
                limit=100,
                limit_per_host=30,
                keepalive_timeout=30
            )
            
            timeout = aiohttp.ClientTimeout(total=self.timeout)
            
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=timeout,
                headers=self._get_default_headers()
            )
    
    async def close(self) -> None:
        """Close the HTTP session."""
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
    
    def _get_default_headers(self) -> Dict[str, str]:
        """Get default headers for requests."""
        headers = {
            'User-Agent': 'ShootyBot/2.1.0',
            'Accept': 'application/json',
            'Content-Type': 'application/json'
        }
        
        if self.api_key:
            headers.update(self._get_auth_headers())
        
        return headers
    
    @abstractmethod
    def _get_auth_headers(self) -> Dict[str, str]:
        """Get authentication headers (implement in subclass)."""
        pass
    
    def _get_cache_key(self, endpoint: str, params: Dict[str, Any] = None) -> str:
        """Generate cache key for request."""
        param_str = ''
        if params:
            sorted_params = sorted(params.items())
            param_str = '&'.join(f"{k}={v}" for k, v in sorted_params)
        
        return f"{endpoint}?{param_str}" if param_str else endpoint
    
    def _is_cache_valid(self, cache_key: str, ttl_seconds: int = 300) -> bool:
        """Check if cached data is still valid."""
        if cache_key not in self._cache_ttl:
            return False
        
        expiry = self._cache_ttl[cache_key] + timedelta(seconds=ttl_seconds)
        return datetime.now(timezone.utc) < expiry
    
    def _set_cache(self, cache_key: str, data: Any) -> None:
        """Set data in cache."""
        self._cache[cache_key] = data
        self._cache_ttl[cache_key] = datetime.now(timezone.utc)
    
    def _get_cache(self, cache_key: str) -> Optional[Any]:
        """Get data from cache."""
        return self._cache.get(cache_key)
    
    def _clear_expired_cache(self) -> None:
        """Clear expired cache entries."""
        now = datetime.now(timezone.utc)
        expired_keys = []
        
        for key, timestamp in self._cache_ttl.items():
            if now - timestamp > timedelta(minutes=30):  # 30 min max cache
                expired_keys.append(key)
        
        for key in expired_keys:
            self._cache.pop(key, None)
            self._cache_ttl.pop(key, None)
    
    def seconds_until_room(self, reserve: int = 0) -> float:
        """How long until a request can go out and leave ``reserve`` requests
        of the minute for others; 0 when it can go now."""
        now = datetime.now(timezone.utc)
        wait = 0.0

        # The window the server reports covers everyone who shares the key.
        if (self._server_requests_remaining is not None
                and self._server_limit_resets_at is not None):
            left = (self._server_limit_resets_at - now).total_seconds()
            if left <= 0:       # that window is over, nothing is known of the next
                self._server_requests_remaining = None
                self._server_limit_resets_at = None
            elif self._server_requests_remaining <= reserve:
                wait = left

        # Our own count of the last 60 seconds.
        cutoff = now - timedelta(seconds=60)
        self._request_times = [t for t in self._request_times if t > cutoff]
        allowed = max(1, self.rate_limit.requests_per_minute - reserve)
        if len(self._request_times) >= allowed:
            frees_one = self._request_times[-allowed]
            wait = max(wait, 60 - (now - frees_one).total_seconds())
        return wait

    async def _check_rate_limit(self) -> None:
        """Wait for room under the rate limit, then count this request."""
        # Look again after waiting: others waited too, and may have gone first.
        while True:
            wait_time = self.seconds_until_room(self.rate_reserve)
            if wait_time <= 0:
                break
            self.logger.warning(f"Rate limit reached, waiting {wait_time:.1f}s")
            await asyncio.sleep(wait_time)
        self._request_times.append(datetime.now(timezone.utc))
    
    @async_retry(max_retries=3, delay=1.0, backoff=2.0)
    async def _make_request(self, method: str, endpoint: str,
                          params: Dict[str, Any] = None,
                          data: Dict[str, Any] = None,
                          use_cache: bool = True,
                          cache_ttl: int = 300) -> APIResponse[Dict[str, Any]]:
        """Make HTTP request with rate limiting and caching."""
        await self._ensure_session()
        
        # Check cache first
        cache_key = self._get_cache_key(endpoint, params)
        if use_cache and self._is_cache_valid(cache_key, cache_ttl):
            cached_data = self._get_cache(cache_key)
            if cached_data is not None:
                return APIResponse(
                    data=cached_data,
                    status_code=200,
                    cached=True
                )
        
        # Check rate limit
        await self._check_rate_limit()

        # Periodically evict stale cache entries so memory stays bounded
        self._requests_since_cache_sweep += 1
        if self._requests_since_cache_sweep >= 50:
            self._requests_since_cache_sweep = 0
            self._clear_expired_cache()

        # Make request
        url = f"{self.base_url}/{endpoint.lstrip('/')}"
        
        try:
            async with self._session.request(
                method=method,
                url=url,
                params=params,
                json=data
            ) as response:
                
                headers = dict(response.headers)
                status_code = response.status

                # Parse rate limit info from headers
                rate_limit_info = self._parse_rate_limit_headers(headers)

                # Handle different content types
                if 'application/json' in response.headers.get('content-type', ''):
                    response_data = await response.json()
                else:
                    response_data = {'text': await response.text()}

                # Handle rate limiting
                if status_code == 429:
                    retry_after = self._get_retry_after_seconds(headers)
                    self.logger.warning(f"Rate limited, retry after {retry_after}s")
                    await asyncio.sleep(retry_after)
                    raise aiohttp.ClientResponseError(
                        request_info=response.request_info,
                        history=response.history,
                        status=status_code,
                        message="Rate limited"
                    )

                # Other client errors (404 not found, 401 unauthorized, ...) are
                # not transient: return them so callers can branch on status_code
                # instead of burning retries with backoff on a guaranteed failure.
                if 400 <= status_code < 500:
                    return APIResponse(
                        data=response_data,
                        status_code=status_code,
                        headers=headers,
                        rate_limit_info=rate_limit_info
                    )

                # Handle server errors
                if status_code >= 500:
                    error_msg = f"Server error: {status_code}"
                    raise aiohttp.ClientResponseError(
                        request_info=response.request_info,
                        history=response.history,
                        status=status_code,
                        message=error_msg
                    )
                
                # Cache successful responses
                if use_cache and 200 <= status_code < 300:
                    self._set_cache(cache_key, response_data)
                
                return APIResponse(
                    data=response_data,
                    status_code=status_code,
                    headers=headers,
                    rate_limit_info=rate_limit_info
                )
                
        except aiohttp.ClientError as e:
            log_error(f"making {method} request to {endpoint}", e)
            raise
        except Exception as e:
            log_error(f"unexpected error in {method} request to {endpoint}", e)
            raise
    
    @staticmethod
    def _header_lookup(headers: Dict[str, str], name: str) -> Optional[str]:
        """Case-insensitive header lookup on a plain dict."""
        lowered = name.lower()
        for key, value in headers.items():
            if key.lower() == lowered:
                return value
        return None

    def _get_retry_after_seconds(self, headers: Dict[str, str], default: int = 30) -> int:
        """Determine how long to wait after a 429, capped to avoid stalling callers."""
        for header in ('retry-after', 'x-ratelimit-reset'):
            value = self._header_lookup(headers, header)
            if value is not None:
                try:
                    return max(1, min(int(float(value)), 60))
                except (TypeError, ValueError):
                    continue
        return default

    def _parse_rate_limit_headers(self, headers: Dict[str, str]) -> Optional[RateLimitInfo]:
        """Parse standard x-ratelimit-* headers and track the server-side window."""
        remaining = self._header_lookup(headers, 'x-ratelimit-remaining')
        reset = self._header_lookup(headers, 'x-ratelimit-reset')
        limit = self._header_lookup(headers, 'x-ratelimit-limit')
        if self.follow_server_limit and limit is not None:
            try:
                reported = int(float(limit))
            except (TypeError, ValueError, OverflowError):
                reported = 0
            if reported > 0:    # anything else is not a limit to pace against
                self.rate_limit.requests_per_minute = reported
        if remaining is None:
            return None
        try:
            self._server_requests_remaining = int(remaining)
            if reset is not None:
                # Henrik reports seconds until the window resets
                reset_seconds = min(int(float(reset)), 120)
                self._server_limit_resets_at = datetime.now(timezone.utc) + timedelta(seconds=reset_seconds)
        except (TypeError, ValueError):
            return None
        return self.rate_limit
    
    async def get(self, endpoint: str, params: Dict[str, Any] = None,
                 use_cache: bool = True, cache_ttl: int = 300) -> APIResponse[Dict[str, Any]]:
        """Make GET request."""
        return await self._make_request('GET', endpoint, params=params,
                                       use_cache=use_cache, cache_ttl=cache_ttl)

    @abstractmethod
    async def health_check(self) -> bool:
        """Check if the API is healthy."""
        pass
    
    def clear_cache(self) -> None:
        """Clear all cached data."""
        self._cache.clear()
        self._cache_ttl.clear()
        self.logger.info("API cache cleared")
    
    def get_cache_stats(self) -> Dict[str, Any]:
        """Get cache statistics."""
        total_entries = len(self._cache)
        now = datetime.now(timezone.utc)
        
        fresh_entries = sum(
            1 for timestamp in self._cache_ttl.values()
            if now - timestamp < timedelta(minutes=5)
        )
        
        return {
            'total_entries': total_entries,
            'fresh_entries': fresh_entries,
            'hit_rate': fresh_entries / max(total_entries, 1),
            'oldest_entry': min(self._cache_ttl.values()) if self._cache_ttl else None
        }
