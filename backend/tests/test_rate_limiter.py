"""
Tests for distributed Redis-backed and in-memory sliding-window rate limiting:
- Concurrent request atomicity
- Sliding window expiration
- Redis failure fallback (rate limiting remains enforced during Redis outages)
- Multi-worker shared state via Redis
- Trusted proxy X-Forwarded-For validation (anti-spoofing)
- Real Redis integration check when Redis is reachable
"""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from core import config
from core.rate_limiter import (
    RedisSlidingWindowLimiter,
    SlidingWindowLimiter,
    get_client_ip,
)


class _FakeRedisZSetClient:
    """Thread-safe in-memory simulation of Redis ZSET + Lua sliding-window script."""

    def __init__(self, fail_on_call: bool = False) -> None:
        self._zsets: Dict[str, Dict[str, float]] = {}
        self._lock = threading.Lock()
        self.fail_on_call = fail_on_call
        self.calls = 0

    def register_script(self, _lua: str):
        parent = self

        def _exec(keys: List[str], args: List[Any]):
            with parent._lock:
                parent.calls += 1
                if parent.fail_on_call:
                    raise ConnectionError("Simulated Redis connection failure")

                key = keys[0]
                now = float(args[0])
                window = float(args[1])
                max_req = int(args[2])
                member = str(args[3])

                cutoff = now - window
                bucket = parent._zsets.setdefault(key, {})
                expired = [m for m, score in bucket.items() if score <= cutoff]
                for m in expired:
                    del bucket[m]

                if len(bucket) >= max_req:
                    oldest_score = min(bucket.values()) if bucket else now
                    retry_after = max(1, int((oldest_score + window - now + 999) // 1000))
                    return [0, retry_after]

                bucket[member] = now
                return [1, 0]

        return _exec

    def scan_iter(self, match: str = "*"):
        prefix = match.rstrip("*")
        with self._lock:
            return [k for k in self._zsets.keys() if k.startswith(prefix)]

    def delete(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._zsets.pop(k, None)


def test_in_memory_limiter_concurrent_atomicity_and_expiration():
    limiter = SlidingWindowLimiter()

    def hit(_idx: int) -> Optional[str]:
        return limiter.check("query:1.2.3.4", max_requests=5, window_seconds=0.25)

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(hit, range(20)))

    allowed = [r for r in results if r is None]
    blocked = [r for r in results if r is not None]
    assert len(allowed) == 5
    assert len(blocked) == 15

    # After sliding window expires, requests are allowed again
    time.sleep(0.3)
    assert limiter.check("query:1.2.3.4", max_requests=5, window_seconds=0.25) is None


def test_redis_limiter_shared_across_multiple_workers():
    shared_redis = _FakeRedisZSetClient()
    worker_1 = RedisSlidingWindowLimiter(redis_client_provider=lambda: shared_redis)
    worker_2 = RedisSlidingWindowLimiter(redis_client_provider=lambda: shared_redis)

    # 3 hits split across 2 separate worker instances must share the 3-request limit
    assert worker_1.check("query:10.0.0.5", max_requests=3, window_seconds=60.0) is None
    assert worker_2.check("query:10.0.0.5", max_requests=3, window_seconds=60.0) is None
    assert worker_1.check("query:10.0.0.5", max_requests=3, window_seconds=60.0) is None

    err = worker_2.check("query:10.0.0.5", max_requests=3, window_seconds=60.0)
    assert err is not None
    assert "Rate limit reached (3 requests per hour)" in err
    assert shared_redis.calls == 4


def test_redis_limiter_concurrent_requests_atomic():
    shared_redis = _FakeRedisZSetClient()
    worker_a = RedisSlidingWindowLimiter(redis_client_provider=lambda: shared_redis)
    worker_b = RedisSlidingWindowLimiter(redis_client_provider=lambda: shared_redis)

    def hit(idx: int) -> Optional[str]:
        w = worker_a if idx % 2 == 0 else worker_b
        return w.check("upload:9.9.9.9", max_requests=4, window_seconds=60.0)

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(hit, range(24)))

    assert sum(1 for r in results if r is None) == 4
    assert sum(1 for r in results if r is not None) == 20


def test_redis_failure_falls_back_safely_without_disabling_rate_limiting():
    failing_redis = _FakeRedisZSetClient(fail_on_call=True)
    limiter = RedisSlidingWindowLimiter(redis_client_provider=lambda: failing_redis)

    # Even though Redis raises ConnectionError on every request, fallback still enforces max_requests=2
    assert limiter.check("query:5.6.7.8", max_requests=2, window_seconds=60.0) is None
    assert limiter.check("query:5.6.7.8", max_requests=2, window_seconds=60.0) is None
    blocked_msg = limiter.check("query:5.6.7.8", max_requests=2, window_seconds=60.0)
    assert blocked_msg is not None
    assert "Rate limit reached" in blocked_msg


def test_get_client_ip_ignores_spoofed_headers_without_trusted_proxy(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXIES", "")
    config.reload_settings()

    req = SimpleNamespace(
        client=SimpleNamespace(host="198.51.100.25"),
        headers={"x-forwarded-for": "1.1.1.1"},
    )
    assert get_client_ip(req) == "198.51.100.25"


def test_get_client_ip_respects_trusted_proxy_and_blocks_left_side_spoofing(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.1,10.0.0.0/8")
    config.reload_settings()

    # Attacker sends spoofed left-hand IP "8.8.8.8", real edge proxy appends real IP "203.0.113.9"
    # before internal proxy "10.1.2.3" forwards to backend from 127.0.0.1.
    req = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "8.8.8.8, 203.0.113.9, 10.1.2.3"},
    )
    assert get_client_ip(req) == "203.0.113.9"


def test_real_redis_rate_limiter_integration_when_available():
    """Run against real Redis when reachable (CI or local Redis); skip if offline."""
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    try:
        import redis

        client = redis.from_url(redis_url, socket_timeout=1.5, socket_connect_timeout=1.5)
        client.ping()
    except Exception:
        pytest.skip("Real Redis server not reachable in this environment")

    limiter = RedisSlidingWindowLimiter(
        redis_client_provider=lambda: client,
        key_prefix="veridocs:test_ratelimit:",
    )
    limiter.reset()
    try:
        assert limiter.check("test:ip", max_requests=2, window_seconds=10.0) is None
        assert limiter.check("test:ip", max_requests=2, window_seconds=10.0) is None
        blocked = limiter.check("test:ip", max_requests=2, window_seconds=10.0)
        assert blocked is not None
        assert "Rate limit reached" in blocked
    finally:
        limiter.reset()
