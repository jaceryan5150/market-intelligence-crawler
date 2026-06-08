"""
Phase 1 — Market Scan

Google Places API scan for a market + category.
Returns normalized vendor records with contact info, ratings, and coordinates.

Cost: ~$1.50-3.00 per market (Nearby Search + Place Details)
Runtime: ~30 seconds
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import httpx

from ..config import Config
from ..models.vendor import Vendor, PricingInfo
from ..utils.normalizer import normalize_phone, normalize_name


PLACES_NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"
PLACES_TEXT_URL = "https://places.googleapis.com/v1/places:searchText"
GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"


@dataclass
class Phase1Result:
    """Result of a Phase 1 market scan."""
    vendors: list[Vendor]
    market_coordinates: tuple[float, float]
    county: str | None
    api_calls: int
    errors: list[str]


async def scan_market(
    market: str,
    category: str,
    config: Config,
) -> Phase1Result:
    """
    Scan a market for vendors in a category.

    1. Geocode market name → coordinates
    2. Google Places Nearby Search with category keyword
    3. Fetch place details for each result
    4. Normalize and return vendor records
    """
    api_key = config.google.api_key
    if not api_key:
        return Phase1Result([], (0, 0), None, 0, ["Google API key not configured"])

    api_calls = 0
    errors: list[str] = []

    # Step 1: Geocode the market
    coords, county = await _geocode_market(market, api_key)
    api_calls += 1
    if not coords:
        return Phase1Result([], (0, 0), None, api_calls, [f"Could not geocode market: {market}"])

    print(f"  📍 {market} → {coords[0]:.4f}, {coords[1]:.4f} ({county or 'county unknown'})")

    # Step 2: Search for places
    places = await _search_nearby(
        coords, category, config.google.search_radius_meters, api_key,
    )
    api_calls += 1
    print(f"  🔍 Found {len(places)} places for '{category}'")

    if not places:
        return Phase1Result([], coords, county, api_calls, errors)

    # Step 3: Convert Google Places to vendor records
    vendors: list[Vendor] = []
    for place in places:
        try:
            vendor = _place_to_vendor(place, category, market, county)
            vendors.append(vendor)
        except Exception as e:
            errors.append(f"Error processing place {place.get('displayName', {}).get('text', '?')}: {e}")

    # Step 3b: Yelp discovery — find vendors Google missed
    import os
    yelp_key = os.getenv("YELP_API_KEY", "")
    if yelp_key:
        yelp_vendors = await _discover_from_yelp(
            coords, category, market, county, yelp_key
        )
        if yelp_vendors:
            vendors.extend(yelp_vendors)
            print(f"  🔍 Yelp discovery: +{len(yelp_vendors)} additional vendors")

    # Step 3c: OpenStreetMap discovery — completely free, different POI database
    from ..enrichment.osm import discover_from_osm
    osm_vendors = await discover_from_osm(coords[0], coords[1], config.google.search_radius_meters)
    if osm_vendors:
        vendors.extend(osm_vendors)
        print(f"  🗺️  OSM discovery: +{len(osm_vendors)} additional vendors")

    # Step 4: Dedup by google_place_id / phone / name
    seen: set[str] = set()
    deduped: list[Vendor] = []
    for v in vendors:
        key = v.dedup_key
        if key not in seen:
            seen.add(key)
            deduped.append(v)

    print(f"  ✅ {len(deduped)} vendors after dedup (removed {len(vendors) - len(deduped)} duplicates)")

    return Phase1Result(deduped, coords, county, api_calls, errors)


async def _geocode_market(market: str, api_key: str) -> tuple[tuple[float, float] | None, str | None]:
    """Geocode a market name to coordinates and county."""
    async with httpx.AsyncClient() as client:
        resp = await client.get(GEOCODE_URL, params={
            "address": market,
            "components": "country:US",
            "key": api_key,
        })
        data = resp.json()

    if data.get("status") != "OK" or not data.get("results"):
        return None, None

    result = data["results"][0]
    loc = result["geometry"]["location"]
    coords = (loc["lat"], loc["lng"])

    # Extract county from address components
    county = None
    for comp in result.get("address_components", []):
        if "administrative_area_level_2" in comp.get("types", []):
            county = comp["long_name"]
            break

    return coords, county


async def _search_nearby(
    coords: tuple[float, float],
    category: str,
    radius_meters: int,
    api_key: str,
) -> list[dict]:
    """Search Google Places (New) for nearby businesses."""
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "places.id,places.displayName,places.formattedAddress,"
            "places.nationalPhoneNumber,places.internationalPhoneNumber,"
            "places.websiteUri,places.rating,places.userRatingCount,"
            "places.priceLevel,places.businessStatus,places.types,"
            "places.location,places.regularOpeningHours,"
            "places.primaryTypeDisplayName"
        ),
    }

    body = {
        "includedTypes": _category_to_place_types(category),
        "maxResultCount": 20,
        "locationRestriction": {
            "circle": {
                "center": {"latitude": coords[0], "longitude": coords[1]},
                "radius": min(radius_meters, 50000),  # Google max 50km
            }
        },
        "languageCode": "en",
    }

    # Multiple text search queries for broader coverage (3x more results)
    market_city = category.replace("_", " ")
    text_queries = [
        f"{category.replace('_', ' ')} near {coords[0]},{coords[1]}",
        f"{category.replace('_', ' ')} in {market_city}",
        f"best {category.replace('_', ' ')} near me",
    ]

    async with httpx.AsyncClient(timeout=15.0) as client:
        results: list[dict] = []

        # Nearby search (type-based)
        try:
            resp = await client.post(PLACES_NEARBY_URL, headers=headers, json=body)
            if resp.status_code == 200:
                data = resp.json()
                results.extend(data.get("places", []))
        except Exception as e:
            print(f"  ⚠️ Nearby search error: {e}")

        # Multiple text searches for broader coverage
        for query in text_queries:
            try:
                text_body = {
                    "textQuery": query,
                    "maxResultCount": 20,
                    "locationBias": {
                        "circle": {
                            "center": {"latitude": coords[0], "longitude": coords[1]},
                            "radius": min(radius_meters, 50000),
                        }
                    },
                    "languageCode": "en",
                }
                resp = await client.post(PLACES_TEXT_URL, headers=headers, json=text_body)
                if resp.status_code == 200:
                    data = resp.json()
                    results.extend(data.get("places", []))
            except Exception:
                continue

    return results


def _place_to_vendor(place: dict, category: str, market: str, county: str | None) -> Vendor:
    """Convert a Google Places result to a Vendor record."""
    name = place.get("displayName", {}).get("text", "")
    loc = place.get("location", {})

    phone_raw = place.get("nationalPhoneNumber") or place.get("internationalPhoneNumber")

    # Price level mapping
    price_level = place.get("priceLevel")
    pricing = None
    if price_level:
        level_map = {
            "PRICE_LEVEL_FREE": (0, 0),
            "PRICE_LEVEL_INEXPENSIVE": (10, 50),
            "PRICE_LEVEL_MODERATE": (50, 150),
            "PRICE_LEVEL_EXPENSIVE": (150, 500),
            "PRICE_LEVEL_VERY_EXPENSIVE": (500, 2000),
        }
        if price_level in level_map:
            low, high = level_map[price_level]
            pricing = PricingInfo(min_price=low, max_price=high, source="google")

    # Extract city/state from formatted address
    address = place.get("formattedAddress", "")
    city_state = _extract_city_state(address)

    return Vendor(
        name=name,
        google_place_id=place.get("id"),
        phone=normalize_phone(phone_raw),
        website=place.get("websiteUri"),
        address=address,
        city=city_state[0] or market.split(",")[0].strip(),
        state=city_state[1] or "",
        county=county,
        coordinates=(loc.get("latitude", 0), loc.get("longitude", 0)) if loc else None,
        primary_category=category,
        pricing=pricing,
        google_rating=place.get("rating"),
        review_count=place.get("userRatingCount"),
        business_hours=_format_hours(place.get("regularOpeningHours")),
        source="google_places",
        phases_completed=[1],
    )


def _category_to_place_types(category: str) -> list[str]:
    """Map our categories to Google Places types."""
    mapping: dict[str, list[str]] = {
        "fishing": ["tourist_attraction", "travel_agency"],
        "golf": ["golf_course"],
        "kayak": ["tourist_attraction"],
        "paddleboard": ["tourist_attraction"],
        "sunset_cruise": ["tourist_attraction", "travel_agency"],
        "dolphin_tour": ["tourist_attraction", "travel_agency"],
        "jet_ski": ["tourist_attraction"],
        "snorkeling": ["tourist_attraction"],
        "mini_golf": ["amusement_center"],
        "restaurant": ["restaurant"],
        "seafood": ["restaurant"],
        "spa": ["spa"],
        "boat_rental": ["boat_rental"],
    }
    return mapping.get(category, ["tourist_attraction", "travel_agency"])


def _extract_city_state(address: str) -> tuple[str, str]:
    """Best-effort city/state from formatted address."""
    parts = [p.strip() for p in address.split(",")]
    if len(parts) >= 3:
        city = parts[-3]
        state_zip = parts[-2].strip()
        state = state_zip.split()[0] if state_zip else ""
        return city, state
    return "", ""


def _format_hours(hours: dict | None) -> str | None:
    """Format opening hours into a readable string."""
    if not hours or "weekdayDescriptions" not in hours:
        return None
    return "; ".join(hours["weekdayDescriptions"][:3]) + "..."


async def _discover_from_yelp(
    coords: tuple[float, float],
    category: str,
    market: str,
    county: str | None,
    api_key: str,
) -> list[Vendor]:
    """
    Search Yelp for vendors Google Places missed.

    Yelp's business database overlaps ~70% with Google but has unique
    listings, especially for smaller/newer businesses.
    """
    YELP_SEARCH_URL = "https://api.yelp.com/v3/businesses/search"

    # Map our categories to Yelp categories
    yelp_category_map = {
        "fishing": "fishing",
        "fishing_charter": "fishing",
        "boat_tour": "boattours",
        "dolphin_tour": "boattours",
        "sunset_cruise": "boattours",
        "kayak": "kayaking",
        "kayak_rental": "kayaking",
        "paddleboard": "paddleboarding",
        "jet_ski": "jetskis",
        "jet_ski_rental": "jetskis",
        "snorkeling": "snorkeling",
        "parasailing": "parasailing",
        "mini_golf": "mini_golf",
        "golf": "golf",
        "seafood_restaurant": "seafood",
        "restaurant": "restaurants",
    }

    yelp_cat = yelp_category_map.get(category, "tours")
    headers = {"Authorization": f"Bearer {api_key}"}

    try:
        async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
            params = {
                "term": category.replace("_", " "),
                "latitude": coords[0],
                "longitude": coords[1],
                "radius": 40000,  # ~25 miles in meters
                "limit": 50,
                "categories": yelp_cat,
                "sort_by": "rating",
            }

            resp = await client.get(YELP_SEARCH_URL, params=params)
            if resp.status_code != 200:
                return []

            data = resp.json()
            vendors: list[Vendor] = []

            for biz in data.get("businesses", []):
                phone_raw = biz.get("phone", "").replace("+1", "").replace("-", "")
                loc = biz.get("coordinates", {})
                addr_parts = biz.get("location", {})

                vendors.append(Vendor(
                    name=biz.get("name", ""),
                    phone=normalize_phone(phone_raw),
                    website=None,  # Don't use Yelp URL — real website found in Phase 3
                    address=", ".join(addr_parts.get("display_address", [])),
                    city=addr_parts.get("city", market.split(",")[0].strip()),
                    state=addr_parts.get("state", ""),
                    county=county,
                    coordinates=(loc.get("latitude", 0), loc.get("longitude", 0)) if loc else None,
                    primary_category=category,
                    google_rating=biz.get("rating"),
                    review_count=biz.get("review_count"),
                    source="yelp",
                    phases_completed=[1],
                ))

            return vendors

    except Exception:
        return []
