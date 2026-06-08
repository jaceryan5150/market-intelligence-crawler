"""
Rate limiting and request throttling.

Domain-aware: tracks per-domain request timing.
Uses jitter to avoid pattern detection.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import defaultdict
from urllib.parse import urlparse


class Throttle:
    """Domain-aware rate limiter with jitter."""

    def __init__(self, min_delay: float = 2.0, max_delay: float = 4.0):
        self.min_delay = min_delay
        self.max_delay = max_delay
        self._last_request: dict[str, float] = defaultdict(float)

    def _domain(self, url: str) -> str:
        parsed = urlparse(url)
        return parsed.netloc or "unknown"

    async def wait(self, url: str) -> None:
        """Wait appropriate time before requesting this URL."""
        domain = self._domain(url)
        now = time.time()
        elapsed = now - self._last_request[domain]
        delay = random.uniform(self.min_delay, self.max_delay)

        if elapsed < delay:
            wait_time = delay - elapsed
            await asyncio.sleep(wait_time)

        self._last_request[domain] = time.time()

    def record(self, url: str) -> None:
        """Record a request to a domain (for sync usage)."""
        domain = self._domain(url)
        self._last_request[domain] = time.time()
