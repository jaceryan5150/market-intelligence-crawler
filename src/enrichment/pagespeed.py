"""
Google PageSpeed Insights — website performance scoring.

Free API, one call per vendor. Returns:
- Performance score (0-100)
- First Contentful Paint, Largest Contentful Paint
- Mobile vs Desktop scores

Low score = low digital maturity = high opportunity for Market Intelligence Crawler.
A vendor with a 30/100 website score is unlikely to have a modern
booking system and is a prime candidate for the platform.

Uses the Google API key already configured for Places.
"""

from __future__ import annotations

import asyncio

import httpx

from ..models.vendor import Vendor
from ..utils.throttle import Throttle


PAGESPEED_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


async def check_pagespeed(
    vendors: list[Vendor],
    api_key: str,
    max_concurrent: int = 3,
) -> dict[str, int]:
    """
    Score vendor websites via PageSpeed Insights API.

    Stores performance_score (0-100) in vendor.tech_stack as 'pagespeed:XX'.
    """
    if not api_key:
        return {"checked": 0, "scored": 0, "errors": 0, "skipped_no_key": True}

    crawlable = [v for v in vendors if v.website]
    if not crawlable:
        return {"checked": 0, "scored": 0, "errors": 0}

    throttle = Throttle(min_delay=1.0, max_delay=2.0)  # API allows ~25 QPS
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "scored": 0, "avg_score": 0.0, "errors": 0}
    scores: list[float] = []

    async def _check_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("googleapis.com")
                score = await _get_score(vendor.website, api_key)
                if score is not None:
                    stats["scored"] += 1
                    scores.append(score)
                    # Store as tech_stack tag for visibility
                    tag = f"pagespeed:{score}"
                    if not any(t.startswith("pagespeed:") for t in vendor.tech_stack):
                        vendor.tech_stack.append(tag)
            except Exception:
                stats["errors"] += 1

    tasks = [_check_one(v) for v in crawlable]
    await asyncio.gather(*tasks)

    if scores:
        stats["avg_score"] = round(sum(scores) / len(scores), 1)

    return stats


async def _get_score(website: str, api_key: str) -> float | None:
    """Get PageSpeed performance score for a URL."""
    url = website if website.startswith("http") else f"https://{website}"

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(PAGESPEED_URL, params={
                "url": url,
                "key": api_key,
                "strategy": "mobile",  # Mobile score — more telling for tourism
                "category": "performance",
            })
            if resp.status_code != 200:
                return None

            data = resp.json()
            score = data.get("lighthouseResult", {}).get("categories", {}).get(
                "performance", {}
            ).get("score")

            if score is not None:
                return round(score * 100)  # 0.0-1.0 → 0-100

    except Exception:
        pass

    return None
