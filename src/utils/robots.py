"""
robots.txt checker — respects the Robots Exclusion Standard.

Check before crawling any domain. Cache results per domain.
"""

from __future__ import annotations

from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

_cache: dict[str, RobotFileParser] = {}


async def can_crawl(url: str, user_agent: str = "*") -> bool:
    """Check if we're allowed to crawl this URL per robots.txt."""
    parsed = urlparse(url)
    domain = f"{parsed.scheme}://{parsed.netloc}"

    if domain not in _cache:
        robots_url = f"{domain}/robots.txt"
        parser = RobotFileParser()
        try:
            async with httpx.AsyncClient() as client:
                resp = await client.get(robots_url, timeout=5.0)
                if resp.status_code == 200:
                    parser.parse(resp.text.splitlines())
                else:
                    # No robots.txt or error — assume allowed
                    parser.allow_all = True
        except Exception:
            # Network error fetching robots.txt — assume allowed
            parser.allow_all = True
        _cache[domain] = parser

    parser = _cache[domain]
    if hasattr(parser, "allow_all") and parser.allow_all:
        return True
    return parser.can_fetch(user_agent, url)


def clear_cache() -> None:
    """Clear the robots.txt cache."""
    _cache.clear()
