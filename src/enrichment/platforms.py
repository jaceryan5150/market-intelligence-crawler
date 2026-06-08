"""
Competitor platform detection — Viator & GetYourGuide.

Uses Playwright stealth browser to search OTA platforms, since both
block raw HTTP requests (403/captcha). A single browser instance is
shared across all vendors to amortize launch cost.

This is the single biggest scoring factor (no_online_booking = 25 points).
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote_plus

from ..models.vendor import Vendor
from ..utils.stealth import stealth_browser, human_delay, scroll_naturally


# Platform search URL templates
VIATOR_SEARCH = "https://www.viator.com/searchResults/all?text={query}"
GYG_SEARCH = "https://www.getyourguide.com/s/?q={query}"


async def check_competitor_platforms(
    vendors: list[Vendor],
    max_concurrent: int = 1,  # Sequential — one browser, one page
) -> dict[str, int]:
    """
    Check Viator and GetYourGuide for vendor listings using stealth browser.

    Uses a single browser instance, navigating between searches.
    Updates vendor.platforms_present in place.
    """
    stats = {"checked": 0, "found_viator": 0, "found_gyg": 0, "errors": 0}

    # Only check vendors with names substantial enough to search
    searchable = [v for v in vendors if len(v.name.split()) >= 2]
    if not searchable:
        return stats

    try:
        async with stealth_browser() as (browser, context, page):
            # --- Viator pass ---
            for i, vendor in enumerate(searchable):
                stats["checked"] += 1
                try:
                    found = await _check_viator(page, vendor)
                    if found:
                        if "viator" not in vendor.platforms_present:
                            vendor.platforms_present.append("viator")
                        stats["found_viator"] += 1
                except Exception:
                    stats["errors"] += 1

                # Human-like delay between searches
                await human_delay(2000, 4000)

                # Progress every 25
                if (i + 1) % 25 == 0:
                    print(f"    Viator: {i + 1}/{len(searchable)} checked...")

            # --- GetYourGuide pass (new page to reset cookies) ---
            page2 = await context.new_page()
            for i, vendor in enumerate(searchable):
                try:
                    found = await _check_gyg(page2, vendor)
                    if found:
                        if "getyourguide" not in vendor.platforms_present:
                            vendor.platforms_present.append("getyourguide")
                        stats["found_gyg"] += 1
                except Exception:
                    stats["errors"] += 1

                await human_delay(2000, 4000)

                if (i + 1) % 25 == 0:
                    print(f"    GYG: {i + 1}/{len(searchable)} checked...")

            await page2.close()

    except Exception as e:
        stats["errors"] += 1
        print(f"    ⚠️ Browser error: {e}")

    # Update booking presence for any vendor found on platforms
    for v in vendors:
        if v.platforms_present and not v.has_online_booking:
            v.has_online_booking = True
            if not v.booking_platform:
                v.booking_platform = v.platforms_present[0]

    return stats


async def _check_viator(page, vendor: Vendor) -> bool:
    """Search Viator for a vendor using the stealth browser page."""
    query = f"{vendor.name} {vendor.city}"
    url = VIATOR_SEARCH.format(query=quote_plus(query))

    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        if not resp or resp.status >= 400:
            return False

        await human_delay(1000, 2000)

        # Let JS render search results
        await page.wait_for_timeout(2000)

        # Get rendered page text
        html = (await page.content()).lower()

        return _name_found_in_platform(vendor.name, html)

    except Exception:
        return False


async def _check_gyg(page, vendor: Vendor) -> bool:
    """Search GetYourGuide for a vendor using the stealth browser page."""
    query = f"{vendor.name} {vendor.city}"
    url = GYG_SEARCH.format(query=quote_plus(query))

    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        if not resp or resp.status >= 400:
            return False

        await human_delay(1000, 2000)
        await page.wait_for_timeout(2000)

        html = (await page.content()).lower()

        return _name_found_in_platform(vendor.name, html)

    except Exception:
        return False


def _name_found_in_platform(vendor_name: str, html: str) -> bool:
    """
    Check if vendor appears on a platform page.

    Platforms list activities, not businesses. We use strict matching
    to avoid false positives from broad search results.

    Signals (in order of strength):
    1. "provided by" / "operated by" + vendor name word (definitive)
    2. Exact vendor name substring found in page
    3. 3+ significant words matching (high threshold to avoid false positives)
    """
    name_lower = vendor_name.lower()

    # Signal 1: "provided by" context (strongest — definitive match)
    filler = {"the", "a", "an", "and", "of", "in", "at", "for", "with", "from",
              "beach", "state", "park", "county", "city", "tour", "tours",
              "panama", "destin", "gulf", "pier", "adventure", "adventures"}
    name_words = [w for w in name_lower.split() if len(w) > 3 and w not in filler]

    for prefix in ["provided by", "operated by", "offered by", "hosted by", "supplied by"]:
        if prefix in html:
            for word in name_words:
                idx = html.find(prefix)
                while idx != -1:
                    snippet = html[idx:idx + len(prefix) + 80]
                    if word in snippet:
                        return True
                    idx = html.find(prefix, idx + 1)

    # Signal 2: Exact name substring (e.g. "Captain Anderson's" in the page)
    # Only for names with 2+ words to avoid matching "Park" or "Beach"
    if len(name_lower.split()) >= 2 and name_lower in html:
        return True

    # Signal 3: High word overlap — need 3+ unique significant words
    if len(name_words) >= 3:
        matches = sum(1 for w in name_words if w in html)
        return matches >= 3

    return False
