"""
Google Autocomplete — customer demand signals.

Free, no API key. Queries Google's autocomplete API to see what people
search for about each vendor:

- "vendor name booking" = customers trying to book online (demand signal)
- "vendor name phone number" = can't find contact info (opportunity)
- "vendor name reviews" = researching before buying
- "vendor name scam/complaints" = reputation risk
- "vendor name price/cost" = price shopping

One lightweight HTTP call per vendor.
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote_plus

import httpx

from ..models.vendor import Vendor
from ..utils.throttle import Throttle


AUTOCOMPLETE_URL = "https://suggestqueries.google.com/complete/search"

# Signal categories from autocomplete suggestions
DEMAND_SIGNALS = ["booking", "book", "reserve", "reservation", "schedule", "tickets", "buy"]
CONTACT_SIGNALS = ["phone", "number", "address", "location", "hours", "directions", "email"]
RESEARCH_SIGNALS = ["reviews", "review", "rating", "worth it", "legit", "good"]
PRICE_SIGNALS = ["price", "cost", "how much", "rates", "deals", "discount", "coupon", "groupon"]
NEGATIVE_SIGNALS = ["scam", "complaint", "bad", "worst", "avoid", "rip off", "cancel"]


async def check_autocomplete_signals(
    vendors: list[Vendor],
    max_concurrent: int = 5,
) -> dict[str, int]:
    """Check Google Autocomplete for demand signals about each vendor."""
    throttle = Throttle(min_delay=0.5, max_delay=1.5)
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "has_signals": 0, "booking_demand": 0,
             "price_shopping": 0, "negative": 0, "errors": 0}

    searchable = [v for v in vendors if len(v.name.split()) >= 2]

    async def _check_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("google.com")
                signals = await _get_signals(vendor)
                if signals:
                    stats["has_signals"] += 1
                    if signals.get("booking_demand"):
                        stats["booking_demand"] += 1
                    if signals.get("price_shopping"):
                        stats["price_shopping"] += 1
                    if signals.get("negative"):
                        stats["negative"] += 1
            except Exception:
                stats["errors"] += 1

    tasks = [_check_one(v) for v in searchable]
    await asyncio.gather(*tasks)
    return stats


async def _get_signals(vendor: Vendor) -> dict | None:
    """Query Google Autocomplete for vendor name and classify suggestions."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(AUTOCOMPLETE_URL, params={
                "client": "firefox",  # Returns JSON
                "q": vendor.name,
            })
            if resp.status_code != 200:
                return None

            data = resp.json()
            suggestions = data[1] if len(data) > 1 else []
            if not suggestions:
                return None

            # Classify suggestions
            all_text = " ".join(s.lower() for s in suggestions)
            signals = {}

            has_booking = any(s in all_text for s in DEMAND_SIGNALS)
            has_contact = any(s in all_text for s in CONTACT_SIGNALS)
            has_research = any(s in all_text for s in RESEARCH_SIGNALS)
            has_price = any(s in all_text for s in PRICE_SIGNALS)
            has_negative = any(s in all_text for s in NEGATIVE_SIGNALS)

            if has_booking:
                signals["booking_demand"] = True
                if "autocomplete:booking_demand" not in vendor.tech_stack:
                    vendor.tech_stack.append("autocomplete:booking_demand")

            if has_contact:
                signals["contact_seeking"] = True

            if has_price:
                signals["price_shopping"] = True
                if "autocomplete:price_shopping" not in vendor.tech_stack:
                    vendor.tech_stack.append("autocomplete:price_shopping")

            if has_negative:
                signals["negative"] = True
                if "autocomplete:negative" not in vendor.tech_stack:
                    vendor.tech_stack.append("autocomplete:negative")

            if has_research:
                signals["research"] = True

            # Store raw suggestions for the dashboard
            vendor.social_links["autocomplete"] = " | ".join(suggestions[:5])

            return signals if signals else None

    except Exception:
        return None
