"""
Facebook Ad Library — detect businesses running paid ads.

Meta's Ad Library is completely public. A business spending money on
Facebook/Instagram ads but with no online booking system is actively
paying to acquire customers it can't efficiently convert — this is
the single hottest intent signal for Market Intelligence Crawler.

Uses the public Ad Library search page via stealth browser (no API key
needed, but Meta does require authentication for the full API).

We check: is this business running ads? If yes → high opportunity score.
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote_plus

from ..models.vendor import Vendor
from ..utils.stealth import stealth_browser, human_delay
from ..utils.throttle import Throttle


AD_LIBRARY_URL = "https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=US&q={query}"


async def check_facebook_ads(
    vendors: list[Vendor],
    max_concurrent: int = 1,
) -> dict[str, int]:
    """
    Check Facebook Ad Library for vendors running active ads.

    Uses stealth browser to search the public Ad Library page.
    Stores 'running_fb_ads' in tech_stack if ads are found.
    """
    searchable = [v for v in vendors if len(v.name.split()) >= 2]
    if not searchable:
        return {"checked": 0, "running_ads": 0, "errors": 0}

    stats = {"checked": 0, "running_ads": 0, "errors": 0}

    try:
        async with stealth_browser() as (browser, context, page):
            for i, vendor in enumerate(searchable):
                stats["checked"] += 1
                try:
                    found = await _check_ads(page, vendor)
                    if found:
                        stats["running_ads"] += 1
                        if "running_fb_ads" not in vendor.tech_stack:
                            vendor.tech_stack.append("running_fb_ads")
                except Exception:
                    stats["errors"] += 1

                await human_delay(2000, 4000)

                if (i + 1) % 25 == 0:
                    print(f"    FB Ads: {i + 1}/{len(searchable)} checked...")

    except Exception as e:
        stats["errors"] += 1
        print(f"    FB Ads browser error: {e}")

    return stats


async def _check_ads(page, vendor: Vendor) -> bool:
    """Search Facebook Ad Library for a vendor's active ads."""
    query = vendor.name
    url = AD_LIBRARY_URL.format(query=quote_plus(query))

    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        if not resp or resp.status >= 400:
            return False

        await page.wait_for_timeout(3000)

        # Strategy: count distinct ad results in the rendered page.
        # Facebook's Ad Library renders each ad as a card with a "Library ID"
        # and "Started running on [date]" text. These only appear inside
        # actual result cards, not in page navigation/chrome.
        #
        # We count instances of "Started running on" with a specific date
        # pattern (e.g., "Started running on Mar 15, 2024") — this is
        # unambiguous and only appears in real ad cards.

        result = await page.evaluate("""() => {
            const body = document.body ? document.body.innerText : '';

            // Count "Started running on [date]" — only in actual ad cards
            const datePattern = /started running on\\s+\\w+\\s+\\d/gi;
            const dateMatches = body.match(datePattern) || [];

            // Count "Library ID:" entries
            const libPattern = /library id/gi;
            const libMatches = body.match(libPattern) || [];

            // Check for explicit "no results" message
            const noResults = /no ads match|didn't find any|0 results/i.test(body);

            return {
                adDates: dateMatches.length,
                libraryIds: libMatches.length,
                noResults: noResults,
                bodyLength: body.length,
            };
        }""")

        # Explicit no results
        if result.get("noResults"):
            return False

        # Must have actual ad date stamps or library IDs
        ad_dates = result.get("adDates", 0)
        lib_ids = result.get("libraryIds", 0)

        if ad_dates > 0:
            return True
        if lib_ids > 0:
            return True

        return False

    except Exception:
        return False
