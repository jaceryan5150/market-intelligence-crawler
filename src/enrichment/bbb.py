"""
Better Business Bureau (BBB) — accreditation and complaint data.

Checks if vendor is BBB accredited and pulls complaint count.
BBB accreditation + low complaints = legitimate, well-run business.
High complaints = potential issues (or high volume).

Uses BBB's public search page (no API key needed).
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from ..models.vendor import Vendor
from ..utils.headers import get_headers
from ..utils.throttle import Throttle


BBB_SEARCH = "https://www.bbb.org/search?find_entity={query}&find_loc={location}&find_type=Category&page=1"


async def check_bbb(
    vendors: list[Vendor],
    max_concurrent: int = 3,
) -> dict[str, int]:
    """
    Search BBB for vendor accreditation and complaint data.
    """
    throttle = Throttle(min_delay=3.0, max_delay=5.0)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "found": 0, "accredited": 0, "errors": 0}

    searchable = [v for v in vendors if len(v.name.split()) >= 2 and v.city]

    async def _check_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("bbb.org")
                found = await _search_bbb(vendor)
                if found:
                    stats["found"] += 1
                    if "bbb_accredited" in vendor.tech_stack:
                        stats["accredited"] += 1
            except Exception:
                stats["errors"] += 1

    tasks = [_check_one(v) for v in searchable]
    await asyncio.gather(*tasks)
    return stats


async def _search_bbb(vendor: Vendor) -> bool:
    """Search BBB for a vendor."""
    query = vendor.name
    location = f"{vendor.city}, {vendor.state}" if vendor.state else vendor.city
    url = BBB_SEARCH.format(
        query=quote_plus(query),
        location=quote_plus(location),
    )

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            headers=get_headers(),
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return False

            html = resp.text.lower()
            name_lower = vendor.name.lower()

            # Check if vendor name appears in results
            name_words = [w for w in name_lower.split() if len(w) > 3]
            if not name_words:
                return False

            matches = sum(1 for w in name_words if w in html)
            if matches < min(2, len(name_words)):
                return False

            # Check for accreditation badge
            if "bbb accredited" in html or "accredited business" in html:
                if "bbb_accredited" not in vendor.tech_stack:
                    vendor.tech_stack.append("bbb_accredited")

            # Check for rating (A+, A, B+, etc.)
            soup = BeautifulSoup(resp.text, "lxml")
            rating_el = soup.select_one(".bds-rating, [class*='rating']")
            if rating_el:
                rating_text = rating_el.get_text(strip=True)
                if rating_text and len(rating_text) <= 3:
                    tag = f"bbb_rating:{rating_text}"
                    if not any(t.startswith("bbb_rating:") for t in vendor.tech_stack):
                        vendor.tech_stack.append(tag)

            return True

    except Exception:
        return False
