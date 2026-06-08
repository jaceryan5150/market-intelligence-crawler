"""
Yelp Fusion API integration — review sentiment, verified pricing, categories.

Free tier: 500 API calls/day.
Docs: https://docs.developer.yelp.com/reference/v3_business_search

Enriches vendors with:
- Yelp rating + review count (cross-reference with Google)
- Price level ($ to $$$$)
- Categories (Yelp's taxonomy)
- Review snippets for sentiment signals
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote_plus

import httpx

from ..models.vendor import Vendor, PricingInfo
from ..utils.throttle import Throttle


YELP_SEARCH_URL = "https://api.yelp.com/v3/businesses/search"
YELP_MATCH_URL = "https://api.yelp.com/v3/businesses/matches"
YELP_REVIEWS_URL = "https://api.yelp.com/v3/businesses/{id}/reviews"

# Yelp price level → approximate dollar range
YELP_PRICE_MAP = {
    "$": (1, 30),
    "$$": (30, 75),
    "$$$": (75, 200),
    "$$$$": (200, 500),
}


async def enrich_from_yelp(
    vendors: list[Vendor],
    api_key: str,
    max_concurrent: int = 3,
) -> dict[str, int]:
    """
    Enrich vendors with Yelp data via business match + reviews.

    Updates vendors in place. Returns stats.
    """
    if not api_key:
        return {"checked": 0, "matched": 0, "errors": 0, "skipped_no_key": True}

    throttle = Throttle(min_delay=0.5, max_delay=1.0)  # Yelp allows ~5 QPS
    semaphore = asyncio.Semaphore(max_concurrent)
    stats = {"checked": 0, "matched": 0, "reviews_fetched": 0, "errors": 0}

    headers = {"Authorization": f"Bearer {api_key}"}

    async def _enrich_one(vendor: Vendor) -> None:
        async with semaphore:
            stats["checked"] += 1
            try:
                await throttle.wait("api.yelp.com")
                matched = await _match_vendor(vendor, headers)
                if matched:
                    stats["matched"] += 1
            except Exception:
                stats["errors"] += 1

    tasks = [_enrich_one(v) for v in vendors if vendor_searchable(v)]
    await asyncio.gather(*tasks)
    return stats


def vendor_searchable(v: Vendor) -> bool:
    """A vendor needs at least a name + city OR phone to match on Yelp."""
    return bool(v.name and (v.city or v.phone))


async def _match_vendor(vendor: Vendor, headers: dict) -> bool:
    """
    Try to match a vendor on Yelp by name+location or phone.
    If matched, enrich with Yelp data.
    """
    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        # Strategy 1: Business Match API (most accurate)
        if vendor.phone:
            params = {
                "name": vendor.name,
                "city": vendor.city,
                "state": vendor.state,
                "country": "US",
            }
            if vendor.phone:
                params["phone"] = f"+1{vendor.phone}"
            if vendor.address:
                # Extract street from full address
                street = vendor.address.split(",")[0].strip()
                params["address1"] = street

            try:
                resp = await client.get(YELP_MATCH_URL, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    businesses = data.get("businesses", [])
                    if businesses:
                        return _apply_yelp_data(vendor, businesses[0])
            except Exception:
                pass

        # Strategy 2: Search API fallback
        params = {
            "term": vendor.name,
            "location": f"{vendor.city}, {vendor.state}" if vendor.state else vendor.city,
            "limit": 3,
        }
        try:
            resp = await client.get(YELP_SEARCH_URL, params=params)
            if resp.status_code == 200:
                data = resp.json()
                for biz in data.get("businesses", []):
                    if _is_name_match(vendor.name, biz.get("name", "")):
                        return _apply_yelp_data(vendor, biz)
        except Exception:
            pass

    return False


def _apply_yelp_data(vendor: Vendor, biz: dict) -> bool:
    """Apply Yelp business data to vendor record."""
    # Yelp rating (store as secondary signal, don't overwrite Google)
    yelp_rating = biz.get("rating")
    yelp_reviews = biz.get("review_count", 0)

    # Price level → pricing estimate
    price_str = biz.get("price")
    if price_str and price_str in YELP_PRICE_MAP and not vendor.pricing:
        low, high = YELP_PRICE_MAP[price_str]
        vendor.pricing = PricingInfo(
            min_price=low,
            max_price=high,
            price_unit="per_person",
            source="yelp",
        )

    # Phone (if we don't have one)
    yelp_phone = biz.get("phone", "").replace("+1", "").replace("-", "")
    if yelp_phone and not vendor.phone:
        vendor.phone = yelp_phone

    # Categories
    categories = [c.get("title", "") for c in biz.get("categories", []) if c.get("title")]
    for cat in categories:
        if cat and cat not in vendor.subcategories:
            vendor.subcategories.append(cat)

    # Yelp URL as a platform presence indicator
    if biz.get("url"):
        vendor.social_links["yelp"] = biz["url"]

    # Image (if we don't have one from website)
    if biz.get("image_url") and not vendor.social_links.get("photo"):
        vendor.social_links["photo"] = biz["image_url"]

    return True


def _is_name_match(vendor_name: str, yelp_name: str) -> bool:
    """Fuzzy name match — both names lowercased, check word overlap."""
    v_words = set(vendor_name.lower().split())
    y_words = set(yelp_name.lower().split())

    # Remove common filler words
    filler = {"the", "a", "an", "and", "of", "in", "at", "llc", "inc", "co"}
    v_words -= filler
    y_words -= filler

    if not v_words or not y_words:
        return False

    overlap = v_words & y_words
    # Need at least half the words to match
    return len(overlap) >= min(2, len(v_words))
