"""In-memory sliding-window rate limits for the auth endpoints.

Counts live in this process, so they reset on restart and aren't shared between workers;
that's enough for a single uvicorn process. RATE_LIMITS=0 turns limiting off (tests).
"""
from __future__ import annotations

import math
import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

ENABLED = os.environ.get("RATE_LIMITS", "1") != "0"
# Only trust X-Forwarded-For when a reverse proxy you control sets it.
TRUST_PROXY = os.environ.get("TRUST_PROXY") == "1"


class Limiter:
    def __init__(self, limit: int, window_s: int):
        self.limit, self.window = limit, window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, q: deque[float], now: float) -> None:
        while q and q[0] <= now - self.window:
            q.popleft()

    def retry_after(self, key: str) -> int:
        """Seconds until `key` may try again; 0 if it's under the limit."""
        now = time.monotonic()
        with self._lock:
            q = self._hits.get(key)
            if not q:
                return 0
            self._prune(q, now)
            if len(q) < self.limit:
                return 0
            return max(1, math.ceil(q[0] + self.window - now))

    def hit(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            self._prune(q, now)
            q.append(now)
            if len(self._hits) > 50_000:  # keep memory bounded under a flood of distinct keys
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - self.window]:
                    del self._hits[k]

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


def client_ip(request: Request) -> str:
    if TRUST_PROXY and (fwd := request.headers.get("x-forwarded-for")):
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check(*pairs: tuple[Limiter, str]) -> None:
    """Raise 429 if any (limiter, key) is over its limit."""
    if not ENABLED:
        return
    wait = max(lim.retry_after(key) for lim, key in pairs)
    if wait:
        mins = math.ceil(wait / 60)
        raise HTTPException(429, f"Too many attempts. Try again in {mins} minute{'s' if mins != 1 else ''}.",
                            headers={"Retry-After": str(wait)})


def hit(*pairs: tuple[Limiter, str]) -> None:
    if ENABLED:
        for lim, key in pairs:
            lim.hit(key)


# Login: failed attempts per (IP, email) and per email (slows guessing one account from many IPs
# without letting one IP lock someone out), plus all attempts per IP.
login_fail_ip_email = Limiter(5, 15 * 60)
login_fail_email = Limiter(20, 15 * 60)
login_ip = Limiter(30, 15 * 60)
register_ip = Limiter(10, 60 * 60)
forgot_ip = Limiter(5, 15 * 60)
forgot_email = Limiter(3, 60 * 60)
reset_ip = Limiter(10, 15 * 60)
