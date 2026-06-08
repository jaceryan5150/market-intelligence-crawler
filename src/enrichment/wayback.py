"""
Wayback Machine — website history via Internet Archive.

Free API, no key needed. Reveals:
- When the website first appeared (business longevity)
- How many snapshots (actively maintained vs abandoned)
- Whether they had booking before (and removed/changed it)

API: https://archive.org/wayback/available?url=example.com
"""

from __future__ import annotations

import asyncio

import httpx

from ..models.vendor import Vendor
from ..utils.throttle import Throttle


WAYBACK_API = "https://archive.org/wayback/available"
WAYBACK_CDX = "https://web.archive.org/cdx/search/cdx"


async def check_wayback_history(
    vendors: list[Vendor],
    max_concurrent: int = 5,
) -> dict[str, int]:
    """Check Wayback Machine for vendor website history."""
    crawlable = [v for v in vendors if v.website]
    if not crawlable:
        return {"checked": 0, "found": 0, "errors": 0}

    throttle = Throttle(min_delay=0.5, max_delay=1.0)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "avg_age_years": 0, "errors": 0}
    ages: list[float] = []

    async def _check_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("archive.org")
                found = await _lookup_wayback(vendor)
                if found:
                    stats["found"] += 1
                    age = vendor.social_links.get("wayback_age_years")
                    if age:
                        ages.append(float(age))
            except Exception:
                stats["errors"] += 1

    tasks = [_check_one(v) for v in crawlable]
    await asyncio.gather(*tasks)

    if ages:
        stats["avg_age_years"] = round(sum(ages) / len(ages), 1)
    return stats


async def _lookup_wayback(vendor: Vendor) -> bool:
    """Look up a vendor's website in the Wayback Machine."""
    raw_url = vendor.website
    if not raw_url:
        return False

    # Try multiple URL variants — Wayback is picky about exact format
    from urllib.parse import urlparse
    parsed = urlparse(raw_url if raw_url.startswith("http") else f"https://{raw_url}")
    host = parsed.netloc or parsed.path
    if host.startswith("www."):
        host_no_www = host[4:]
    else:
        host_no_www = host

    # Skip platform URLs
    skip = {"yelp.com", "facebook.com", "instagram.com", "google.com", "tripadvisor.com"}
    if any(host_no_www.endswith(s) for s in skip):
        return False

    url_variants = [
        host_no_www,              # domain.com
        f"www.{host_no_www}",     # www.domain.com
        f"https://{host_no_www}", # https://domain.com
    ]

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            data = None
            for url_try in url_variants:
                resp = await client.get(WAYBACK_CDX, params={
                    "url": url_try,
                    "output": "json",
                    "limit": 1,
                    "fl": "timestamp",
                    "sort": "asc",
                    "matchType": "domain" if "://" not in url_try else "prefix",
                })
                if resp.status_code == 200:
                    try:
                        candidate = resp.json()
                        if len(candidate) >= 2:
                            data = candidate
                            break
                    except Exception:
                        continue

            if not data or len(data) < 2:
                return False

            first_snapshot = data[1][0]  # Timestamp like "20150301120000"
            first_year = int(first_snapshot[:4])
            first_date = f"{first_snapshot[:4]}-{first_snapshot[4:6]}-{first_snapshot[6:8]}"

            from datetime import datetime
            age_years = round((datetime.now().year - first_year) +
                            (datetime.now().month - int(first_snapshot[4:6])) / 12, 1)

            vendor.social_links["wayback_first_seen"] = first_date
            vendor.social_links["wayback_age_years"] = f"{age_years:.1f}"

            return True

    except Exception:
        return False
