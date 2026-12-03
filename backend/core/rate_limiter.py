"""
Sliding-window rate limiter for Veridocs API abuse protection.

Supports:
- Distributed atomic Redis ZSET + Lua sliding-window rate limiting across multiple Uvicorn workers.
- Thread-safe in-memory sliding-window fallback when Redis is unavailable or fails mid-request.
- Trusted-proxy-aware client IP extraction (never trusts X-Forwarded-For unless the direct peer
  is in TRUSTED_PROXIES).

Limitations of in-memory fallback:
- State is per-process: if Redis is down or unconfigured in a multi-worker deployment,
  each worker enforces the limit independently (effective limit becomes N_workers * limit)
  and counters reset on process restart.
"""

import ipaddress
import logging
import threading
import time
import uuid
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Sequence

from fastapi import Request

from core.config import get_settings

logger = logging.getLogger(__name__)

# Atomic Redis sliding-window Lua script using ZSET timestamps in milliseconds.
# Returns {allowed (1|0), retry_after_seconds}.
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local max_req = tonumber(ARGV[3])
local member = ARGV[4]

local cutoff = now - window
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= max_req then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local oldest_score = oldest[2] and tonumber(oldest[2]) or now
    local retry_after = math.max(1, math.ceil((oldest_score + window - now) / 1000.0))
    return {0, retry_after}
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window)
return {1, 0}
"""


def _format_rate_limit_message(max_requests: int, retry_after_seconds: int) -> str:
    minutes = max(1, (retry_after_seconds + 59) // 60)
    return (
        f"Rate limit reached ({max_requests} requests per hour). "
        f"Resets in {minutes} minutes. You can supply your own API key in the UI to bypass server limits."
    )


def _ip_in_trusted_proxies(ip_str: str, trusted_entries: Sequence[str]) -> bool:
    """Return True if ip_str matches any configured IP address or CIDR network in trusted_entries."""
    if not ip_str or not trusted_entries:
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return ip_str in trusted_entries

    for entry in trusted_entries:
        if entry == "*":
            return True
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            if ip_str == entry:
                return True
    return False


def get_client_ip(request: Optional[Request]) -> str:
    """
    Resolve the client IP address safely.

    Only parses X-Forwarded-For when the immediate peer IP (`request.client.host`)
    belongs to `Settings.TRUSTED_PROXIES`. Walks X-Forwarded-For right-to-left and
    returns the rightmost non-trusted IP so spoofed left-side headers cannot bypass limits.
    """
    if request is None:
        return "127.0.0.1"

    peer_ip = request.client.host if request.client and request.client.host else "127.0.0.1"
    settings = get_settings()
    trusted = settings.TRUSTED_PROXIES
    if not trusted or not _ip_in_trusted_proxies(peer_ip, trusted):
        return peer_ip

    xff = request.headers.get("x-forwarded-for", "")
    if not xff:
        return peer_ip

    hops = [h.strip() for h in xff.split(",") if h.strip()]
    for hop in reversed(hops):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            continue
        if not _ip_in_trusted_proxies(hop, trusted):
            return hop

    return hops[0] if hops else peer_ip


class SlidingWindowLimiter:
    """Thread-safe in-memory sliding-window rate limiter (local/fallback)."""

    def __init__(self) -> None:
        self._history: Dict[str, List[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def check(self, key: str, max_requests: int, window_seconds: float = 3600.0) -> Optional[str]:
        """Check if request is allowed. Returns an error message if exceeded, or None if permitted."""
        now = time.time()
        cutoff = now - window_seconds

        with self._lock:
            timestamps = [t for t in self._history[key] if t > cutoff]
            self._history[key] = timestamps

            if len(timestamps) >= max_requests:
                remaining = max(1, int(timestamps[0] + window_seconds - now))
                return _format_rate_limit_message(max_requests, remaining)

            timestamps.append(now)
            return None

    def reset(self) -> None:
        with self._lock:
            self._history.clear()


class RedisSlidingWindowLimiter:
    """
    Distributed sliding-window rate limiter backed by Redis ZSET + atomic Lua script,
    with automatic fallback to an in-memory SlidingWindowLimiter if Redis fails.
    """

    def __init__(
        self,
        redis_client_provider: Optional[Callable[[], Any]] = None,
        fallback: Optional[SlidingWindowLimiter] = None,
        key_prefix: str = "veridocs:ratelimit:",
    ) -> None:
        self._redis_client_provider = redis_client_provider
        self._fallback = fallback or SlidingWindowLimiter()
        self._key_prefix = key_prefix
        self._script_lock = threading.Lock()
        self._registered_client_id: Optional[int] = None
        self._script: Any = None

    def _get_client(self) -> Any:
        if self._redis_client_provider is not None:
            return self._redis_client_provider()
        settings = get_settings()
        if not settings.REDIS_RATE_LIMIT_ENABLED:
            return None
        from core.queue_service import get_redis_client

        return get_redis_client()

    def _get_script(self, client: Any) -> Any:
        cid = id(client)
        with self._script_lock:
            if self._script is None or self._registered_client_id != cid:
                self._script = client.register_script(_SLIDING_WINDOW_LUA)
                self._registered_client_id = cid
            return self._script

    def check(self, key: str, max_requests: int, window_seconds: float = 3600.0) -> Optional[str]:
        """
        Check rate limit via Redis atomically. On any Redis failure or unavailability,
        fall back to the in-memory limiter so rate limiting remains enforced.
        """
        client = None
        try:
            client = self._get_client()
        except Exception as exc:
            logger.warning(f"Redis rate limiter lookup failed ({exc}); using in-memory fallback.")
            client = None

        if client is not None:
            try:
                now_ms = int(time.time() * 1000)
                window_ms = max(1, int(window_seconds * 1000))
                member = f"{now_ms}:{uuid.uuid4().hex}"
                redis_key = f"{self._key_prefix}{key}"

                script = self._get_script(client)
                result = script(keys=[redis_key], args=[now_ms, window_ms, max_requests, member])
                allowed = int(result[0]) == 1
                if allowed:
                    return None
                retry_after = int(result[1]) if len(result) > 1 else int(window_seconds)
                return _format_rate_limit_message(max_requests, retry_after)
            except Exception as exc:
                logger.warning(f"Redis rate limiter execution failed ({exc}); enforcing in-memory fallback.")

        return self._fallback.check(key, max_requests=max_requests, window_seconds=window_seconds)

    def reset(self) -> None:
        self._fallback.reset()
        try:
            client = self._get_client()
            if client is not None:
                keys = list(client.scan_iter(match=f"{self._key_prefix}*"))
                if keys:
                    client.delete(*keys)
        except Exception as exc:
            logger.debug(f"Redis rate limiter reset skipped: {exc}")


_limiter = RedisSlidingWindowLimiter()


def check_rate_limit(client_ip: str, action: str = "query", has_custom_key: bool = False) -> Optional[str]:
    """Check rate limit for client IP. Custom user keys bypass query rate limits."""
    if has_custom_key and action == "query":
        return None  # BYOK users are exempt from server query limits

    settings = get_settings()
    if action == "upload":
        limit = settings.RATE_LIMIT_UPLOAD_PER_HOUR
        return _limiter.check(f"upload:{client_ip}", max_requests=limit)
    limit = settings.RATE_LIMIT_QUERY_PER_HOUR
    return _limiter.check(f"query:{client_ip}", max_requests=limit)
