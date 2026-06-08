"""
Website finder — Google search for vendors missing a website.

Yelp-discovered vendors have no website (we deliberately don't use
the yelp.com URL). This module uses Google search to find their
actual website: "vendor name city" -yelp.com -facebook.com

Free, no API key — uses Google's public search.
"""

from __future__ import annotations

import asyncio
import re
from urllib.parse import quote_plus, urlparse

import httpx
from bs4 import BeautifulSoup

from ..models.vendor import Vendor
from ..utils.headers import get_headers
from ..utils.throttle import Throttle


GOOGLE_SEARCH = "https://www.google.com/search?q={query}&num=5"

# Domains to exclude from results (not real vendor websites)
EXCLUDED_DOMAINS = {
    "yelp.com", "facebook.com", "instagram.com", "google.com",
    "tripadvisor.com", "yellowpages.com", "bbb.org", "mapquest.com",
    "foursquare.com", "linkedin.com", "twitter.com", "x.com",
    "youtube.com", "tiktok.com", "pinterest.com", "indeed.com",
    "glassdoor.com", "wikipedia.org", "reddit.com",
}


async def find_missing_websites(
    vendors: list[Vendor],
    max_concurrent: int = 3,
) -> dict[str, int]:
    """Find websites for vendors that don't have one."""
    needs_website = [v for v in vendors if not v.website and v.name and len(v.name.split()) >= 2]
    if not needs_website:
        return {"checked": 0, "found": 0, "errors": 0}

    # Cap at 100 to avoid Google rate limiting — prioritize by review count
    needs_website.sort(key=lambda v: -(v.review_count or 0))
    needs_website = needs_website[:100]

    throttle = Throttle(min_delay=4.0, max_delay=7.0)  # Conservative rate limit
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "errors": 0, "blocked": False}
    consecutive_errors = 0

    async def _find_one(vendor: Vendor) -> None:
        nonlocal consecutive_errors
        if stats["blocked"]:
            return  # Stop if Google started blocking

        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("google.com")
                found = await _search_website(vendor)
                if found:
                    stats["found"] += 1
                    consecutive_errors = 0
                else:
                    consecutive_errors += 1
                    if consecutive_errors >= 10:
                        stats["blocked"] = True
                        print(f"    ⚠️ Google search rate limited, stopping ({stats['found']} found so far)")
            except Exception:
                stats["errors"] += 1
                consecutive_errors += 1
                if consecutive_errors >= 10:
                    stats["blocked"] = True

    tasks = [_find_one(v) for v in needs_website]
    await asyncio.gather(*tasks)
    return stats


DUCKDUCKGO_SEARCH = "https://html.duckduckgo.com/html/?q={query}"


async def _search_website(vendor: Vendor) -> bool:
    """Search for a vendor's website. Tries DuckDuckGo first (no rate limit), Google as fallback."""
    query = f"{vendor.name} {vendor.city}"

    # Try DuckDuckGo first (more permissive with automated access)
    if await _search_ddg(vendor, query):
        return True

    # Fallback to Google
    excluded = " ".join(f"-site:{d}" for d in list(EXCLUDED_DOMAINS)[:5])
    full_query = f'"{vendor.name}" {vendor.city} {excluded}'
    url = GOOGLE_SEARCH.format(query=quote_plus(full_query))

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            headers=get_headers(),
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return False

            soup = BeautifulSoup(resp.text, "lxml")

            # Extract URLs from search results
            for a in soup.find_all("a", href=True):
                href = a["href"]

                # Google wraps results in /url?q=... format
                if "/url?q=" in href:
                    actual_url = href.split("/url?q=")[1].split("&")[0]
                else:
                    actual_url = href

                if not actual_url.startswith("http"):
                    continue

                parsed = urlparse(actual_url)
                domain = parsed.netloc.replace("www.", "")

                # Skip excluded domains
                if any(domain.endswith(ex) for ex in EXCLUDED_DOMAINS):
                    continue

                # Skip Google's own URLs
                if "google" in domain:
                    continue

                # Found a real website
                vendor.website = actual_url
                vendor.social_links["website_source"] = "google_search"
                return True

    except Exception:
        pass

    return False


async def _search_ddg(vendor: Vendor, query: str) -> bool:
    """Search DuckDuckGo for a vendor's website. More permissive than Google."""
    url = DUCKDUCKGO_SEARCH.format(query=quote_plus(query))

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            headers=get_headers(),
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return False

            soup = BeautifulSoup(resp.text, "lxml")

            # DDG HTML results have class "result__url"
            for result in soup.select(".result__url, .result__a"):
                href = result.get("href", "")
                if not href.startswith("http"):
                    # DDG sometimes wraps URLs
                    text = result.get_text(strip=True)
                    if text.startswith("http"):
                        href = text
                    elif "." in text and " " not in text:
                        href = f"https://{text}"
                    else:
                        continue

                parsed = urlparse(href)
                domain = parsed.netloc.replace("www.", "")

                if any(domain.endswith(ex) for ex in EXCLUDED_DOMAINS):
                    continue
                if "duckduckgo" in domain:
                    continue

                vendor.website = href
                vendor.social_links["website_source"] = "ddg_search"
                return True

    except Exception:
        pass

    return False
